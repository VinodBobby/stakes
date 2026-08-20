from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import RLock, local
from typing import Protocol

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaPaperOrdersGateway,
    default_alpaca_paper_orders_gateway,
)
from app.audit_events import AuditEventRepository, record_audit_event
from app.config import settings
from app.kill_switch import require_kill_switch_inactive
from app.order_previews import sample_paper_order_preview
from app.schemas import (
    PaperOrderApprovalRequest,
    PaperOrderApprovalResponse,
    PaperOrderFillResponse,
    PaperOrderPreviewResponse,
    PaperOrderResponse,
)
from app.strategy_lifecycle import ensure_strategy_can_execute

PreviewBuilder = Callable[[str, str], PaperOrderPreviewResponse]


class PaperOrderRepository(Protocol):
    def get_by_client_order_id(
        self,
        platform_account_id: str,
        client_order_id: str,
    ) -> PaperOrderResponse | None: ...

    def get_by_paper_order_id(
        self,
        paper_order_id: str,
    ) -> PaperOrderResponse | None: ...

    def upsert(self, order: PaperOrderResponse) -> None: ...

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PaperOrderResponse]: ...

    def account_lock(self, platform_account_id: str) -> Iterator[None]: ...

    def checkpoint(self) -> None: ...


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class PaperOrderStore:
    """In-process paper order store for unit tests and local auth mode."""

    def __init__(self) -> None:
        self._orders: dict[tuple[str, str], PaperOrderResponse] = {}
        self._account_locks: dict[str, RLock] = {}
        self._account_locks_guard = RLock()

    def get_by_client_order_id(
        self,
        platform_account_id: str,
        client_order_id: str,
    ) -> PaperOrderResponse | None:
        return self._orders.get((platform_account_id, client_order_id))

    def get_by_paper_order_id(self, paper_order_id: str) -> PaperOrderResponse | None:
        return next(
            (
                order
                for order in self._orders.values()
                if order.paper_order_id == paper_order_id
            ),
            None,
        )

    def upsert(self, order: PaperOrderResponse) -> None:
        self._orders[(order.platform_account_id, order.client_order_id)] = order

    def list_for_account(self, platform_account_id: str) -> list[PaperOrderResponse]:
        return sorted(
            (
                order
                for order in self._orders.values()
                if order.platform_account_id == platform_account_id
            ),
            key=lambda order: order.submitted_at,
        )

    @contextmanager
    def account_lock(self, platform_account_id: str) -> Iterator[None]:
        with self._account_locks_guard:
            lock = self._account_locks.setdefault(platform_account_id, RLock())
        with lock:
            yield

    def checkpoint(self) -> None:
        return None


class PostgresPaperOrderStore:
    """Postgres-backed paper order store keyed by account and client ID."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._connection_state = local()

    def get_by_client_order_id(
        self,
        platform_account_id: str,
        client_order_id: str,
    ) -> PaperOrderResponse | None:
        with self._connection_scope() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select order_payload
                    from paper_orders
                    where platform_account_id = %s
                      and client_order_id = %s
                    """,
                    (platform_account_id, client_order_id),
                )
                row = cursor.fetchone()
        return _order_from_row(row)

    def get_by_paper_order_id(self, paper_order_id: str) -> PaperOrderResponse | None:
        with self._connection_scope() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select order_payload
                    from paper_orders
                    where id = %s
                    """,
                    (paper_order_id,),
                )
                row = cursor.fetchone()
        return _order_from_row(row)

    def upsert(self, order: PaperOrderResponse) -> None:
        row = _paper_order_row(order)
        with self._connection_scope() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into paper_orders (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      connected_broker_account_id,
                      broker_credential_id,
                      credential_source,
                      order_preview_id,
                      client_order_id,
                      provider,
                      provider_order_id,
                      strategy_id,
                      strategy_version_id,
                      decision_id,
                      preview_id,
                      confidence_id,
                      connected_financial_account_id,
                      symbol,
                      side,
                      notional,
                      quantity,
                      status,
                      submitted_at,
                      filled_at,
                      provider_response,
                      order_payload,
                      risk_check_status,
                      reconciled_at
                    )
                    values (
                      %(id)s,
                      %(platform_account_id)s,
                      %(supabase_user_id)s,
                      %(supabase_profile_id)s,
                      %(connected_broker_account_id)s,
                      %(broker_credential_id)s,
                      %(credential_source)s,
                      %(order_preview_id)s,
                      %(client_order_id)s,
                      %(provider)s,
                      %(provider_order_id)s,
                      %(strategy_id)s,
                      %(strategy_version_id)s,
                      %(decision_id)s,
                      %(preview_id)s,
                      %(confidence_id)s,
                      %(connected_financial_account_id)s,
                      %(symbol)s,
                      %(side)s,
                      %(notional)s,
                      %(quantity)s,
                      %(status)s,
                      %(submitted_at)s,
                      %(filled_at)s,
                      %(provider_response)s,
                      %(order_payload)s,
                      %(risk_check_status)s,
                      %(reconciled_at)s
                    )
                    on conflict (platform_account_id, client_order_id) do update
                    set provider_order_id = excluded.provider_order_id,
                        quantity = excluded.quantity,
                        status = excluded.status,
                        filled_at = excluded.filled_at,
                        provider_response = excluded.provider_response,
                        order_payload = excluded.order_payload,
                        reconciled_at = excluded.reconciled_at
                    """,
                    row,
                )

    def list_for_account(self, platform_account_id: str) -> list[PaperOrderResponse]:
        with self._connection_scope() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select order_payload
                    from paper_orders
                    where platform_account_id = %s
                    order by submitted_at, id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [PaperOrderResponse.model_validate(row[0]) for row in rows]

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, connect_timeout=2)

    @contextmanager
    def _connection_scope(self) -> Iterator[psycopg.Connection]:
        connection = getattr(self._connection_state, "connection", None)
        if connection is not None:
            yield connection
            return
        with self._connect() as owned_connection:
            yield owned_connection

    @contextmanager
    def account_lock(self, platform_account_id: str) -> Iterator[None]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select pg_advisory_lock(hashtextextended(%s, 0))",
                    (platform_account_id,),
                )
            self._connection_state.connection = connection
            try:
                yield
            except Exception:
                connection.rollback()
                raise
            else:
                connection.commit()
            finally:
                try:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "select pg_advisory_unlock(hashtextextended(%s, 0))",
                            (platform_account_id,),
                        )
                    connection.commit()
                finally:
                    del self._connection_state.connection

    def checkpoint(self) -> None:
        connection = getattr(self._connection_state, "connection", None)
        if connection is not None:
            connection.commit()


_memory_store = PaperOrderStore()
_postgres_store: PostgresPaperOrderStore | None = None
_default_gateway = default_alpaca_paper_orders_gateway()


def default_paper_order_store() -> PaperOrderRepository:
    if settings.paper_order_store == "memory":
        return _memory_store
    if settings.paper_order_store != "postgres":
        raise RuntimeError("STAKES_PAPER_ORDER_STORE must be memory or postgres")

    global _postgres_store
    if _postgres_store is None:
        _postgres_store = PostgresPaperOrderStore(settings.database_url)
    return _postgres_store


def _active_store(store: PaperOrderRepository | None) -> PaperOrderRepository:
    return store or default_paper_order_store()


def _parse_timestamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _provider_response(order: PaperOrderResponse) -> dict[str, object]:
    return {
        "provider_order_id": order.provider_order_id,
        "provider_request_metadata": [
            metadata.model_dump(mode="json")
            for metadata in order.provider_request_metadata
        ],
    }


def _paper_order_row(order: PaperOrderResponse) -> dict[str, object]:
    payload = order.model_dump(mode="json")
    return {
        "id": order.paper_order_id,
        "platform_account_id": order.platform_account_id,
        "supabase_user_id": None,
        "supabase_profile_id": None,
        "connected_broker_account_id": None,
        "broker_credential_id": None,
        "credential_source": "none",
        "order_preview_id": None,
        "client_order_id": order.client_order_id,
        "provider": "alpaca",
        "provider_order_id": order.provider_order_id,
        "strategy_id": order.strategy_id,
        "strategy_version_id": order.strategy_version_id,
        "decision_id": order.decision_id,
        "preview_id": order.preview_id,
        "confidence_id": order.confidence_id,
        "connected_financial_account_id": order.connected_financial_account_id,
        "symbol": order.symbol,
        "side": order.side,
        "notional": order.notional,
        "quantity": order.filled.filled_quantity or None,
        "status": order.status,
        "submitted_at": _parse_timestamp(order.submitted_at),
        "filled_at": _parse_timestamp(order.filled.filled_at),
        "provider_response": Jsonb(_provider_response(order)),
        "order_payload": Jsonb(payload),
        "risk_check_status": order.risk_check_status,
        "reconciled_at": _parse_timestamp(order.reconciled_at),
    }


def _order_from_row(row: tuple[object] | None) -> PaperOrderResponse | None:
    if row is None:
        return None
    return PaperOrderResponse.model_validate(row[0])


def submit_paper_order(
    *,
    platform_account_id: str,
    strategy_id: str,
    request: PaperOrderApprovalRequest,
    actor_user_id: str,
    connected_financial_account_id: str | None = None,
    preview_builder: PreviewBuilder | None = None,
    store: PaperOrderRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
) -> PaperOrderResponse:
    require_kill_switch_inactive(
        platform_account_id,
        blocked_action="paper_order.submit",
    )
    builder = preview_builder or sample_paper_order_preview
    active_store = _active_store(store)
    active_gateway = gateway or _default_gateway

    preview = (
        builder(platform_account_id, strategy_id)
        if preview_builder is not None
        else sample_paper_order_preview(
            platform_account_id,
            strategy_id,
            connected_financial_account_id,
        )
    )

    if preview.preview_id != request.preview_id:
        raise HTTPException(
            status_code=409,
            detail={"code": "PREVIEW_STALE_OR_MISMATCHED"},
        )

    ensure_strategy_can_execute(
        platform_account_id,
        strategy_id,
        policy_version=preview.strategy_policy_version,
    )

    if preview.status != "approved" or preview.side is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "PREVIEW_NOT_APPROVED",
                "rejection_reasons": preview.rejection_reasons,
            },
        )

    client_order_id = f"co-{preview.preview_id}"
    existing = active_store.get_by_client_order_id(
        platform_account_id,
        client_order_id,
    )
    if existing is not None:
        return existing

    approved_at = _timestamp()
    paper_order_id = f"po-{preview.preview_id}"
    risk_reason_codes = [
        reason_code
        for gate in preview.gates
        if gate.gate == "risk"
        for reason_code in gate.reason_codes
    ]
    risk_was_overridden = "RISK_OVERRIDE_ACTIVE" in risk_reason_codes
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="paper_order.approved",
        object_type="paper_order",
        object_id=paper_order_id,
        reason_codes=[
            "PAPER_ORDER_APPROVED",
            "RISK_LIMIT_OVERRIDDEN" if risk_was_overridden else "RISK_CHECK_PASSED",
            *risk_reason_codes,
        ],
        occurred_at=approved_at,
        store=audit_store,
    )

    record, metadata = active_gateway.submit_order(
        client_order_id=client_order_id,
        symbol=preview.symbol,
        side=preview.side,
        notional=preview.estimated_notional,
    )

    order = PaperOrderResponse(
        paper_order_id=paper_order_id,
        client_order_id=client_order_id,
        provider_order_id=record.provider_order_id,
        platform_account_id=platform_account_id,
        strategy_id=preview.strategy_id,
        strategy_version_id=preview.strategy_version_id,
        decision_id=preview.decision_id,
        preview_id=preview.preview_id,
        confidence_id=preview.confidence_id,
        connected_financial_account_id=preview.connected_financial_account_id,
        symbol=preview.symbol,
        side=preview.side,
        notional=preview.estimated_notional,
        status=record.status,
        filled=PaperOrderFillResponse(
            filled_quantity=record.filled_quantity,
            average_fill_price=record.filled_average_price,
            filled_at=record.filled_at,
        ),
        risk_check_status="passed",
        gate_summary=preview.gates,
        approval=PaperOrderApprovalResponse(
            approval_id=f"appr-{preview.preview_id}",
            approver_user_id=actor_user_id,
            approved_at=approved_at,
        ),
        provider_request_metadata=[metadata],
        submitted_at=record.submitted_at,
        reconciled_at=None,
    )
    try:
        record_audit_event(
            platform_account_id=platform_account_id,
            actor_type="user",
            actor_id=actor_user_id,
            action="paper_order.submitted",
            object_type="paper_order",
            object_id=order.paper_order_id,
            reason_codes=["CLIENT_ORDER_ID_RECORDED"],
            occurred_at=order.submitted_at,
            store=audit_store,
        )
    except Exception:
        try:
            active_gateway.cancel_order(order.client_order_id)
        except Exception as cancel_error:
            active_store.upsert(order)
            try:
                record_audit_event(
                    platform_account_id=platform_account_id,
                    action="paper_order.submitted",
                    object_type="paper_order",
                    object_id=order.paper_order_id,
                    outcome="failed",
                    reason_codes=[
                        "AUDIT_PERSISTENCE_FAILED",
                        "PAPER_ORDER_CANCELLATION_FAILED",
                    ],
                    occurred_at=order.submitted_at,
                    store=audit_store,
                )
            except Exception:
                pass
            raise RuntimeError(
                "paper order audit failed and provider cancellation failed"
            ) from cancel_error
        raise
    active_store.upsert(order)
    return order


def reconcile_paper_order(
    *,
    platform_account_id: str,
    paper_order_id: str,
    store: PaperOrderRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
) -> PaperOrderResponse:
    active_store = _active_store(store)
    active_gateway = gateway or _default_gateway

    order = active_store.get_by_paper_order_id(paper_order_id)
    if order is None or order.platform_account_id != platform_account_id:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_NOT_FOUND")

    record, metadata = active_gateway.fetch_order(order.client_order_id)
    updated = order.model_copy(
        update={
            "status": record.status,
            "filled": PaperOrderFillResponse(
                filled_quantity=record.filled_quantity,
                average_fill_price=record.filled_average_price,
                filled_at=record.filled_at,
            ),
            "provider_request_metadata": [*order.provider_request_metadata, metadata],
            "reconciled_at": _timestamp(),
        }
    )
    reconciliation_outcome = "failed" if updated.status == "rejected" else "succeeded"
    record_audit_event(
        platform_account_id=platform_account_id,
        action="paper_order.reconciled",
        object_type="paper_order",
        object_id=updated.paper_order_id,
        outcome=reconciliation_outcome,  # type: ignore[arg-type]
        reason_codes=[
            "PAPER_ORDER_RECONCILED",
            f"PAPER_ORDER_STATUS_{updated.status.upper()}",
        ],
        occurred_at=updated.reconciled_at,
        store=audit_store,
    )
    active_store.upsert(updated)
    return updated


def list_paper_orders(
    platform_account_id: str,
    *,
    store: PaperOrderRepository | None = None,
) -> list[PaperOrderResponse]:
    active_store = _active_store(store)
    return active_store.list_for_account(platform_account_id)


def get_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    *,
    store: PaperOrderRepository | None = None,
) -> PaperOrderResponse:
    active_store = _active_store(store)
    order = active_store.get_by_paper_order_id(paper_order_id)
    if order is None or order.platform_account_id != platform_account_id:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_NOT_FOUND")
    return order
