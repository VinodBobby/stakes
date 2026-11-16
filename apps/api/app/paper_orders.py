from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from threading import RLock, local
from typing import Protocol

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_execution_policy import (
    ExecutionPolicyContext,
    evaluate_execution_policy,
)
from stakes_runtime.database import PostgresConnectionPool

from app.account_alpaca_gateways import AccountPaperOrdersGateway
from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaPaperOrdersGateway,
)
from app.audit_events import AuditEventRepository, record_audit_event
from app.config import settings
from app.identity import get_platform_account
from app.notification_producers import (
    SystemNotificationProducer,
    emit_user_system_notification,
)
from app.order_previews import sample_paper_order_preview
from app.portfolio import get_current_portfolio
from app.schemas import (
    PaperOrderActionRequest,
    PaperOrderApprovalRequest,
    PaperOrderApprovalResponse,
    PaperOrderFillResponse,
    PaperOrderPreviewResponse,
    PaperOrderRecoveryActionRecord,
    PaperOrderRecoveryResponse,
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
        platform_account_id: str,
        paper_order_id: str,
    ) -> PaperOrderResponse | None: ...

    def upsert(self, order: PaperOrderResponse) -> None: ...

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PaperOrderResponse]: ...

    def account_lock(self, platform_account_id: str) -> Iterator[None]: ...

    def checkpoint(self) -> None: ...


class PaperOrderRecoveryRepository(Protocol):
    def append(self, recovery: PaperOrderRecoveryResponse) -> None: ...

    def get_for_account(
        self,
        platform_account_id: str,
        recovery_id: str,
    ) -> PaperOrderRecoveryResponse | None: ...

    def get_for_paper_order(
        self,
        platform_account_id: str,
        paper_order_id: str,
    ) -> PaperOrderRecoveryResponse | None: ...

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PaperOrderRecoveryResponse]: ...

    def has_unresolved_for_account(self, platform_account_id: str) -> bool: ...


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _ensure_paper_order_kill_switch(
    *,
    platform_account_id: str,
    object_id: str,
    audit_store: AuditEventRepository | None,
    audit_action: str = "paper_order.approved",
) -> str:
    kill_switch_error: str | None = None
    try:
        kill_switch = get_platform_account(platform_account_id).kill_switch
    except Exception as error:
        kill_switch = "unknown"
        kill_switch_error = str(error)
    decision = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="manual_order",
            platform_account_id=platform_account_id,
            kill_switch=kill_switch,
            permission_granted=True,
            environment="paper",
            risk_allowed=True,
            require_strategy_lifecycle=False,
            require_freshness=False,
            require_execution_mode=False,
            audit_context={
                "source": audit_action,
                "object_id": object_id,
                **(
                    {"kill_switch_error": kill_switch_error}
                    if kill_switch_error is not None
                    else {}
                ),
            },
        )
    )
    if decision.allowed:
        return kill_switch
    try:
        record_audit_event(
            platform_account_id=platform_account_id,
            action=audit_action,
            object_type="paper_order",
            object_id=object_id,
            outcome="blocked",
            reason_codes=list(decision.reason_codes),
            policy_version=decision.policy_version,
            policy_evaluated_inputs=decision.evaluated_inputs,
            policy_audit_evidence=decision.audit_evidence,
            evidence_fingerprint=decision.audit_evidence_fingerprint,
            store=audit_store,
        )
    except Exception as error:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "AUDIT_PERSISTENCE_FAILED",
                "policy_reason_code": decision.reason_code,
                "reason_codes": [
                    *decision.reason_codes,
                    "AUDIT_PERSISTENCE_FAILED",
                ],
                "policy_version": decision.policy_version,
                "evaluated_inputs": dict(decision.evaluated_inputs),
                "audit_evidence": [dict(item) for item in decision.audit_evidence],
                "audit_evidence_fingerprint": decision.audit_evidence_fingerprint,
            },
        ) from error
    raise HTTPException(
        status_code=(
            423
            if decision.reason_code
            in {"KILL_SWITCH_ACTIVE", "KILL_SWITCH_STATE_INVALID"}
            else 409
        ),
        detail={
            "code": decision.reason_code,
            "reason_codes": list(decision.reason_codes),
            "policy_version": decision.policy_version,
            "evaluated_inputs": dict(decision.evaluated_inputs),
            "audit_evidence": [dict(item) for item in decision.audit_evidence],
            "audit_evidence_fingerprint": decision.audit_evidence_fingerprint,
        },
    )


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

    def get_by_paper_order_id(
        self,
        platform_account_id: str,
        paper_order_id: str,
    ) -> PaperOrderResponse | None:
        return next(
            (
                order
                for order in self._orders.values()
                if order.platform_account_id == platform_account_id
                and order.paper_order_id == paper_order_id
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


class MemoryPaperOrderRecoveryStore:
    """Append-only recovery event store for tests and local auth mode."""

    def __init__(self) -> None:
        self._events: dict[str, list[PaperOrderRecoveryResponse]] = {}

    @property
    def event_count(self) -> int:
        return sum(len(events) for events in self._events.values())

    def append(self, recovery: PaperOrderRecoveryResponse) -> None:
        self._events.setdefault(recovery.recovery_id, []).append(recovery)

    def _latest(
        self,
        platform_account_id: str,
        recovery_id: str,
    ) -> PaperOrderRecoveryResponse | None:
        events = self._events.get(recovery_id, [])
        for recovery in reversed(events):
            if recovery.platform_account_id == platform_account_id:
                return recovery
        return None

    def get_for_account(
        self,
        platform_account_id: str,
        recovery_id: str,
    ) -> PaperOrderRecoveryResponse | None:
        return self._latest(platform_account_id, recovery_id)

    def get_for_paper_order(
        self,
        platform_account_id: str,
        paper_order_id: str,
    ) -> PaperOrderRecoveryResponse | None:
        return next(
            (
                recovery
                for recovery in self.list_for_account(platform_account_id)
                if recovery.paper_order_id == paper_order_id
            ),
            None,
        )

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PaperOrderRecoveryResponse]:
        latest = [
            recovery
            for recovery_id in self._events
            if (recovery := self._latest(platform_account_id, recovery_id)) is not None
        ]
        return sorted(
            latest,
            key=lambda recovery: (recovery.updated_at, recovery.recovery_id),
        )

    def has_unresolved_for_account(self, platform_account_id: str) -> bool:
        return any(
            recovery.status == "open"
            for recovery in self.list_for_account(platform_account_id)
        )


class PostgresPaperOrderRecoveryStore:
    """Append-only Postgres event store for paper-order recovery."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def append(self, recovery: PaperOrderRecoveryResponse) -> None:
        payload = Jsonb(recovery.model_dump(mode="json"))
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into paper_order_recovery_events (
                      id,
                      recovery_id,
                      platform_account_id,
                      paper_order_id,
                      client_order_id,
                      provider_order_id,
                      submitted_at,
                      provider_status,
                      status,
                      failure_reason,
                      source_id,
                      source_timestamp,
                      event_sequence,
                      payload,
                      created_at
                    )
                    select
                      %(id)s,
                      %(recovery_id)s,
                      %(platform_account_id)s,
                      %(paper_order_id)s,
                      %(client_order_id)s,
                      %(provider_order_id)s,
                      %(submitted_at)s,
                      %(provider_status)s,
                      %(status)s,
                      %(failure_reason)s,
                      %(source_id)s,
                      %(source_timestamp)s,
                      coalesce(max(event_sequence), 0) + 1,
                      %(payload)s,
                      %(created_at)s
                    from paper_order_recovery_events
                    where platform_account_id = %(platform_account_id)s
                      and recovery_id = %(recovery_id)s
                    on conflict (id) do nothing
                    """,
                    {
                        "id": _recovery_event_id(recovery),
                        "recovery_id": recovery.recovery_id,
                        "platform_account_id": recovery.platform_account_id,
                        "paper_order_id": recovery.paper_order_id,
                        "client_order_id": recovery.client_order_id,
                        "provider_order_id": recovery.provider_order_id,
                        "submitted_at": _parse_timestamp(recovery.submitted_at),
                        "provider_status": recovery.provider_status,
                        "status": recovery.status,
                        "failure_reason": recovery.failure_reason,
                        "source_id": recovery.source_id,
                        "source_timestamp": _parse_timestamp(recovery.source_timestamp),
                        "payload": payload,
                        "created_at": _parse_timestamp(recovery.updated_at),
                    },
                )

    def get_for_account(
        self,
        platform_account_id: str,
        recovery_id: str,
    ) -> PaperOrderRecoveryResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select payload
                    from paper_order_recovery_events
                    where platform_account_id = %s
                      and recovery_id = %s
                    order by event_sequence desc
                    limit 1
                    """,
                    (platform_account_id, recovery_id),
                )
                row = cursor.fetchone()
        return _recovery_from_row(row)

    def get_for_paper_order(
        self,
        platform_account_id: str,
        paper_order_id: str,
    ) -> PaperOrderRecoveryResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select payload
                    from paper_order_recovery_events
                    where platform_account_id = %s
                      and paper_order_id = %s
                    order by event_sequence desc
                    limit 1
                    """,
                    (platform_account_id, paper_order_id),
                )
                row = cursor.fetchone()
        return _recovery_from_row(row)

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PaperOrderRecoveryResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct on (recovery_id) payload
                    from paper_order_recovery_events
                    where platform_account_id = %s
                    order by recovery_id, event_sequence desc
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        recoveries = [
            recovery
            for row in rows
            if (recovery := _recovery_from_row(row)) is not None
        ]
        return sorted(
            recoveries,
            key=lambda recovery: (recovery.updated_at, recovery.recovery_id),
        )

    def has_unresolved_for_account(self, platform_account_id: str) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select exists(
                      select 1
                      from paper_order_recovery_events latest
                      where latest.platform_account_id = %s
                        and latest.event_sequence = (
                          select max(candidate.event_sequence)
                          from paper_order_recovery_events candidate
                          where candidate.recovery_id = latest.recovery_id
                            and candidate.platform_account_id =
                                latest.platform_account_id
                        )
                        and latest.status = 'open'
                    )
                    """,
                    (platform_account_id,),
                )
                row = cursor.fetchone()
        return bool(row and row[0])

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class PostgresPaperOrderStore:
    """Postgres-backed paper order store keyed by account and client ID."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool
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

    def get_by_paper_order_id(
        self,
        platform_account_id: str,
        paper_order_id: str,
    ) -> PaperOrderResponse | None:
        with self._connection_scope() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select order_payload
                    from paper_orders
                    where platform_account_id = %s
                      and id = %s
                    """,
                    (platform_account_id, paper_order_id),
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

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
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
_memory_recovery_store = MemoryPaperOrderRecoveryStore()
_postgres_recovery_store: PostgresPaperOrderRecoveryStore | None = None
def default_paper_order_store() -> PaperOrderRepository:
    if settings.paper_order_store == "memory":
        return _memory_store
    if settings.paper_order_store != "postgres":
        raise RuntimeError("STAKES_PAPER_ORDER_STORE must be memory or postgres")

    global _postgres_store
    if _postgres_store is None:
        from app.database import database_pool

        _postgres_store = PostgresPaperOrderStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_store


def default_paper_order_recovery_store() -> PaperOrderRecoveryRepository:
    if settings.paper_order_store == "memory":
        return _memory_recovery_store
    if settings.paper_order_store != "postgres":
        raise RuntimeError("STAKES_PAPER_ORDER_STORE must be memory or postgres")

    global _postgres_recovery_store
    if _postgres_recovery_store is None:
        from app.database import database_pool

        _postgres_recovery_store = PostgresPaperOrderRecoveryStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_recovery_store


def _active_store(store: PaperOrderRepository | None) -> PaperOrderRepository:
    return store or default_paper_order_store()


def _active_recovery_store(
    store: PaperOrderRecoveryRepository | None,
) -> PaperOrderRecoveryRepository:
    return store or default_paper_order_recovery_store()


def _account_lock(store: PaperOrderRepository, platform_account_id: str):
    if hasattr(store, "account_lock"):
        return store.account_lock(platform_account_id)
    return nullcontext()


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


def _recovery_event_id(recovery: PaperOrderRecoveryResponse) -> str:
    digest = hashlib.sha256(
        (
            f"{recovery.recovery_id}|{recovery.updated_at}|"
            f"{recovery.status}|{len(recovery.action_history)}"
        ).encode()
    ).hexdigest()[:24]
    return f"pre-{digest}"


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


def _recovery_from_row(
    row: tuple[object] | None,
) -> PaperOrderRecoveryResponse | None:
    if row is None:
        return None
    return PaperOrderRecoveryResponse.model_validate(row[0])


def _build_recovery(
    order: PaperOrderResponse,
    *,
    failure_reason: str,
    reason_codes: list[str],
    source_id: str,
    source_timestamp: str,
) -> PaperOrderRecoveryResponse:
    now = _timestamp()
    return PaperOrderRecoveryResponse(
        recovery_id=(
            "recovery-"
            + hashlib.sha256(
                f"{order.platform_account_id}|{order.paper_order_id}".encode()
            ).hexdigest()[:24]
        ),
        platform_account_id=order.platform_account_id,
        paper_order_id=order.paper_order_id,
        client_order_id=order.client_order_id,
        provider_order_id=order.provider_order_id,
        submitted_at=order.submitted_at,
        status="open",
        provider_status=order.status,
        failure_reason=failure_reason,
        source_id=source_id,
        source_timestamp=source_timestamp,
        reason_codes=list(dict.fromkeys(reason_codes)),
        created_at=now,
        updated_at=now,
    )


def _append_recovery(
    recovery_store: PaperOrderRecoveryRepository,
    recovery: PaperOrderRecoveryResponse,
) -> PaperOrderRecoveryResponse:
    try:
        recovery_store.append(recovery)
    except Exception as error:
        try:
            recovery_store.append(recovery)
        except Exception as retry_error:
            raise retry_error from error
    return recovery


def create_paper_order_recovery(
    order: PaperOrderResponse,
    *,
    failure_reason: str,
    reason_codes: list[str],
    source_id: str,
    source_timestamp: str,
    recovery_store: PaperOrderRecoveryRepository | None = None,
) -> PaperOrderRecoveryResponse:
    return _append_recovery(
        _active_recovery_store(recovery_store),
        _build_recovery(
            order,
            failure_reason=failure_reason,
            reason_codes=reason_codes,
            source_id=source_id,
            source_timestamp=source_timestamp,
        ),
    )


def _recovery_action_record(
    recovery: PaperOrderRecoveryResponse,
    *,
    action: str,
    idempotency_key: str,
) -> PaperOrderRecoveryActionRecord | None:
    return next(
        (
            record
            for record in reversed(recovery.action_history)
            if record.action == action and record.idempotency_key == idempotency_key
        ),
        None,
    )


def _with_recovery_action(
    recovery: PaperOrderRecoveryResponse,
    action_record: PaperOrderRecoveryActionRecord,
) -> PaperOrderRecoveryResponse:
    return recovery.model_copy(
        update={
            "action_history": [*recovery.action_history, action_record]
        }
    )


def _recovery_action_result(
    recovery: PaperOrderRecoveryResponse,
    *,
    action: str,
    idempotency_key: str,
) -> bool:
    record = _recovery_action_record(
        recovery,
        action=action,
        idempotency_key=idempotency_key,
    )
    return record is not None and record.phase in {"completed", "failed"}


def _provider_recovery_mismatches(
    order: PaperOrderResponse,
    provider_order: object,
) -> list[str]:
    mismatches: list[str] = []
    if provider_order.client_order_id != order.client_order_id:
        mismatches.append("PROVIDER_CLIENT_ORDER_ID_MISMATCHED")
    if (
        order.provider_order_id is not None
        and provider_order.provider_order_id != order.provider_order_id
    ):
        mismatches.append("PROVIDER_ORDER_ID_MISMATCHED")
    if provider_order.symbol != order.symbol:
        mismatches.append("PROVIDER_SYMBOL_MISMATCHED")
    if provider_order.side != order.side:
        mismatches.append("PROVIDER_SIDE_MISMATCHED")
    if abs(provider_order.notional - order.notional) > 0.01:
        mismatches.append("PROVIDER_NOTIONAL_MISMATCHED")
    return mismatches


def _account_scoped_order_token(platform_account_id: str, preview_id: str) -> str:
    return hashlib.sha256(
        f"{platform_account_id}|{preview_id}".encode()
    ).hexdigest()[:24]


def _is_provider_order_mismatch_reason_code(reason_code: str) -> bool:
    return reason_code == "PROVIDER_ORDER_MISMATCHED" or (
        reason_code.startswith("PROVIDER_") and reason_code.endswith("_MISMATCHED")
    )


def _recovery_source(metadata: object) -> tuple[str, str]:
    return metadata.request_id, metadata.requested_at


def submit_paper_order(
    *,
    platform_account_id: str,
    strategy_id: str,
    request: PaperOrderApprovalRequest,
    actor_user_id: str,
    connected_financial_account_id: str | None = None,
    preview_builder: PreviewBuilder | None = None,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
    notification_producer: SystemNotificationProducer | None = None,
) -> PaperOrderResponse:
    active_store = _active_store(store)
    with _account_lock(active_store, platform_account_id):
        return _submit_paper_order_unlocked(
            platform_account_id=platform_account_id,
            strategy_id=strategy_id,
            request=request,
            actor_user_id=actor_user_id,
            connected_financial_account_id=connected_financial_account_id,
            preview_builder=preview_builder,
            store=active_store,
            recovery_store=recovery_store,
            audit_store=audit_store,
            gateway=gateway,
            notification_producer=notification_producer,
        )


def _submit_paper_order_unlocked(
    *,
    platform_account_id: str,
    strategy_id: str,
    request: PaperOrderApprovalRequest,
    actor_user_id: str,
    connected_financial_account_id: str | None = None,
    preview_builder: PreviewBuilder | None = None,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
    notification_producer: SystemNotificationProducer | None = None,
) -> PaperOrderResponse:
    kill_switch = _ensure_paper_order_kill_switch(
        platform_account_id=platform_account_id,
        object_id=request.preview_id,
        audit_store=audit_store,
    )
    builder = preview_builder or sample_paper_order_preview
    active_store = _active_store(store)
    active_recovery_store = _active_recovery_store(recovery_store)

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
    active_gateway = gateway or AccountPaperOrdersGateway(
        platform_account_id,
        preview.connected_financial_account_id,
    )

    strategy_policy = ensure_strategy_can_execute(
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

    gate_by_name = {gate.gate: gate for gate in preview.gates}
    risk_gate = gate_by_name.get("risk")
    portfolio_gate = gate_by_name.get("portfolio")
    portfolio = get_current_portfolio(
        platform_account_id,
        preview.connected_financial_account_id,
    )
    policy_decision = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="manual_order",
            platform_account_id=platform_account_id,
            kill_switch=kill_switch,
            lifecycle=strategy_policy.lifecycle,
            available_capabilities=tuple(portfolio.broker_capabilities),
            required_capabilities=("order_submit", "paper_trading"),
            freshness_status=(
                "fresh"
                if portfolio_gate and portfolio_gate.status == "passed"
                else "stale"
            ),
            reconciliation_status=(
                "reconciled"
                if portfolio_gate and portfolio_gate.status == "passed"
                else "unreconciled"
            ),
            sync_status=(
                "succeeded"
                if portfolio_gate and portfolio_gate.status == "passed"
                else "failed"
            ),
            permission_granted=True,
            environment="paper",
            risk_allowed=bool(risk_gate and risk_gate.status == "passed"),
            risk_reason_codes=(
                tuple(risk_gate.reason_codes) if risk_gate is not None else ()
            ),
            audit_context={
                "strategy_id": strategy_id,
                "preview_id": preview.preview_id,
            },
        )
    )
    if not policy_decision.allowed:
        try:
            record_audit_event(
                platform_account_id=platform_account_id,
                action="paper_order.approved",
                object_type="paper_order",
                object_id=preview.preview_id,
                outcome="blocked",
                reason_codes=list(policy_decision.reason_codes),
                policy_version=policy_decision.policy_version,
                policy_evaluated_inputs=policy_decision.evaluated_inputs,
                policy_audit_evidence=policy_decision.audit_evidence,
                evidence_fingerprint=policy_decision.audit_evidence_fingerprint,
                store=audit_store,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=409,
            detail={
                "code": policy_decision.reason_code,
                "reason_codes": list(policy_decision.reason_codes),
                "policy_version": policy_decision.policy_version,
                "evaluated_inputs": dict(policy_decision.evaluated_inputs),
                "audit_evidence": [
                    dict(item) for item in policy_decision.audit_evidence
                ],
                "audit_evidence_fingerprint": (
                    policy_decision.audit_evidence_fingerprint
                ),
            },
        )

    order_token = _account_scoped_order_token(
        platform_account_id,
        preview.preview_id,
    )
    client_order_id = f"co-{order_token}"
    existing = active_store.get_by_client_order_id(
        platform_account_id,
        client_order_id,
    )
    if existing is None:
        legacy_client_order_id = f"co-{preview.preview_id}"
        if legacy_client_order_id != client_order_id:
            existing = active_store.get_by_client_order_id(
                platform_account_id,
                legacy_client_order_id,
            )
    if existing is not None:
        return existing

    approved_at = _timestamp()
    paper_order_id = f"po-{order_token}"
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
        evidence_fingerprint=policy_decision.audit_evidence_fingerprint,
        policy_version=policy_decision.policy_version,
        policy_evaluated_inputs=policy_decision.evaluated_inputs,
        policy_audit_evidence=policy_decision.audit_evidence,
        occurred_at=approved_at,
        store=audit_store,
    )

    _ensure_paper_order_kill_switch(
        platform_account_id=platform_account_id,
        object_id=paper_order_id,
        audit_store=audit_store,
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
            create_paper_order_recovery(
                order,
                failure_reason=(
                    "AUDIT_PERSISTENCE_FAILED_AND_PROVIDER_CANCELLATION_FAILED"
                ),
                reason_codes=[
                    "AUDIT_PERSISTENCE_FAILED",
                    "PAPER_ORDER_CANCELLATION_FAILED",
                ],
                source_id=metadata.request_id,
                source_timestamp=metadata.requested_at,
                recovery_store=active_recovery_store,
            )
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
    _emit_paper_order_status_notification(order, producer=notification_producer)
    return order


def reconcile_paper_order(
    *,
    platform_account_id: str,
    paper_order_id: str,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
    notification_producer: SystemNotificationProducer | None = None,
) -> PaperOrderResponse:
    active_store = _active_store(store)
    active_recovery_store = _active_recovery_store(recovery_store)

    order = active_store.get_by_paper_order_id(
        platform_account_id,
        paper_order_id,
    )
    if order is None or order.platform_account_id != platform_account_id:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_NOT_FOUND")
    active_gateway = gateway or AccountPaperOrdersGateway(
        platform_account_id,
        order.connected_financial_account_id,
    )

    reconciliation_policy = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="reconciliation",
            platform_account_id=platform_account_id,
            kill_switch=get_platform_account(platform_account_id).kill_switch,
            permission_granted=True,
            environment="paper",
            risk_allowed=True,
            require_kill_switch_inactive=False,
            require_freshness=False,
            audit_context={"paper_order_id": paper_order_id},
        )
    )
    if not reconciliation_policy.allowed:
        try:
            record_audit_event(
                platform_account_id=platform_account_id,
                action="paper_order.reconciled",
                object_type="paper_order",
                object_id=paper_order_id,
                outcome="blocked",
                reason_codes=list(reconciliation_policy.reason_codes),
                policy_version=reconciliation_policy.policy_version,
                policy_evaluated_inputs=reconciliation_policy.evaluated_inputs,
                policy_audit_evidence=reconciliation_policy.audit_evidence,
                evidence_fingerprint=reconciliation_policy.audit_evidence_fingerprint,
                store=audit_store,
            )
        except Exception:
            pass
        raise HTTPException(
            status_code=409,
            detail={
                "code": reconciliation_policy.reason_code,
                "reason_codes": list(reconciliation_policy.reason_codes),
                "policy_version": reconciliation_policy.policy_version,
                "evaluated_inputs": dict(reconciliation_policy.evaluated_inputs),
                "audit_evidence": [
                    dict(item) for item in reconciliation_policy.audit_evidence
                ],
            },
        )

    recovery = active_recovery_store.get_for_paper_order(
        platform_account_id,
        paper_order_id,
    )
    if recovery is not None and recovery.status == "open":
        retry_paper_order_recovery(
            platform_account_id=platform_account_id,
            recovery_id=recovery.recovery_id,
            request=PaperOrderActionRequest(
                reason="Reconcile paper-order recovery",
                confirmed=True,
                idempotency_key=(
                    f"reconcile-{paper_order_id}-{recovery.updated_at}"
                ),
            ),
            actor_user_id="stakes-reconciliation",
            store=active_store,
            recovery_store=active_recovery_store,
            audit_store=audit_store,
            gateway=active_gateway,
        )
        refreshed = active_store.get_by_paper_order_id(
            platform_account_id,
            paper_order_id,
        )
        if refreshed is not None:
            return refreshed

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
        evidence_fingerprint=reconciliation_policy.audit_evidence_fingerprint,
        policy_version=reconciliation_policy.policy_version,
        policy_evaluated_inputs=reconciliation_policy.evaluated_inputs,
        policy_audit_evidence=reconciliation_policy.audit_evidence,
        occurred_at=updated.reconciled_at,
        store=audit_store,
    )
    active_store.upsert(updated)
    if updated.status != order.status:
        _emit_paper_order_status_notification(updated, producer=notification_producer)
    return updated


def _emit_paper_order_status_notification(
    order: PaperOrderResponse,
    *,
    producer: SystemNotificationProducer | None,
) -> None:
    if order.status not in {"filled", "rejected"}:
        return
    status = order.status.capitalize()
    emit_user_system_notification(
        platform_account_id=order.platform_account_id,
        recipient_user_id=order.approval.approver_user_id,
        category="trading_activity",
        notification_type=f"paper_order.{order.status}",
        dedupe_key=f"paper-order:{order.paper_order_id}:{order.status}",
        title=f"Paper order {status}: {order.side.upper()} {order.symbol}",
        body=(
            f"Your paper order to {order.side} {order.symbol} is {order.status}."
        ),
        producer=producer,
    )


def _get_recovery_for_account(
    platform_account_id: str,
    recovery_id: str,
    recovery_store: PaperOrderRecoveryRepository,
) -> PaperOrderRecoveryResponse:
    recovery = recovery_store.get_for_account(platform_account_id, recovery_id)
    if recovery is None:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_RECOVERY_NOT_FOUND")
    return recovery


def _append_recovery_audit(
    *,
    platform_account_id: str,
    actor_user_id: str,
    action: str,
    recovery: PaperOrderRecoveryResponse,
    reason: str,
    reason_codes: list[str],
    outcome: str,
    occurred_at: str | None = None,
    audit_store: AuditEventRepository | None,
) -> bool:
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user" if actor_user_id != "stakes-reconciliation" else "system",
        actor_id=actor_user_id,
        action=action,  # type: ignore[arg-type]
        object_type="paper_order",
        object_id=recovery.paper_order_id,
        outcome=outcome,  # type: ignore[arg-type]
        reason=reason,
        reason_codes=reason_codes,
        occurred_at=occurred_at or recovery.updated_at,
        store=audit_store,
    )
    return True


def _append_recovery_action_audit(
    *,
    platform_account_id: str,
    actor_user_id: str,
    action: str,
    request: PaperOrderActionRequest,
    recovery: PaperOrderRecoveryResponse,
    audit_store: AuditEventRepository | None,
) -> None:
    action_record = _recovery_action_record(
        recovery,
        action=action,
        idempotency_key=request.idempotency_key,
    )
    if action_record is None:
        raise RuntimeError("recovery action audit record is missing")
    _append_recovery_audit(
        platform_account_id=platform_account_id,
        actor_user_id=actor_user_id,
        action={
            "retry": "paper_order.recovery_retried",
            "confirm": "paper_order.recovery_confirmed",
            "cancel": "paper_order.recovery_cancelled",
            "resolve": "paper_order.recovery_resolved",
        }[action],
        recovery=recovery,
        reason=action_record.reason or request.reason,
        reason_codes=action_record.reason_codes,
        outcome=(
            "failed" if action_record.phase == "failed" else "succeeded"
        ),
        occurred_at=action_record.occurred_at,
        audit_store=audit_store,
    )


def _start_recovery_action(
    recovery: PaperOrderRecoveryResponse,
    *,
    action: str,
    request: PaperOrderActionRequest,
    recovery_store: PaperOrderRecoveryRepository,
) -> tuple[PaperOrderRecoveryResponse, PaperOrderRecoveryActionRecord | None]:
    existing = _recovery_action_record(
        recovery,
        action=action,
        idempotency_key=request.idempotency_key,
    )
    if existing is not None and existing.phase == "completed":
        return recovery, existing
    if existing is not None and existing.phase == "started":
        return recovery, None
    started = PaperOrderRecoveryActionRecord(
        action=action,  # type: ignore[arg-type]
        idempotency_key=request.idempotency_key,
        phase="started",
        reason=request.reason,
        reason_codes=["RECOVERY_ACTION_STARTED"],
        occurred_at=_timestamp(),
    )
    started_recovery = _with_recovery_action(recovery, started).model_copy(
        update={"updated_at": started.occurred_at}
    )
    _append_recovery(recovery_store, started_recovery)
    return started_recovery, None


def _complete_recovery_action(
    recovery: PaperOrderRecoveryResponse,
    *,
    action: str,
    request: PaperOrderActionRequest,
    phase: str = "completed",
    reason: str | None = None,
    reason_codes: list[str] | None = None,
    source_id: str | None = None,
    source_timestamp: str | None = None,
    provider_status: str | None = None,
    status: str | None = None,
    resolved_by: str | None = None,
    reason_codes_override: list[str] | None = None,
    recovery_store: PaperOrderRecoveryRepository,
) -> PaperOrderRecoveryResponse:
    occurred_at = _timestamp()
    action_record = PaperOrderRecoveryActionRecord(
        action=action,  # type: ignore[arg-type]
        idempotency_key=request.idempotency_key,
        phase=phase,  # type: ignore[arg-type]
        reason=reason or request.reason,
        reason_codes=reason_codes or [],
        source_id=source_id,
        source_timestamp=source_timestamp,
        occurred_at=occurred_at,
    )
    updates: dict[str, object] = {
        "updated_at": occurred_at,
        "failure_reason": reason or recovery.failure_reason,
        "reason_codes": list(
            dict.fromkeys(
                reason_codes_override
                if reason_codes_override is not None
                else [*recovery.reason_codes, *(reason_codes or [])]
            )
        ),
    }
    if status is not None:
        updates["status"] = status
    if source_id is not None:
        updates["source_id"] = source_id
    if source_timestamp is not None:
        updates["source_timestamp"] = source_timestamp
    if provider_status is not None:
        updates["provider_status"] = provider_status
    if status in {"confirmed", "cancelled", "resolved"}:
        updates["resolved_at"] = occurred_at
        updates["resolved_by"] = resolved_by
    completed = _with_recovery_action(
        recovery.model_copy(update=updates),
        action_record,
    )
    return _append_recovery(recovery_store, completed)


def retry_paper_order_recovery(
    *,
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
) -> PaperOrderRecoveryResponse:
    active_store = _active_store(store)
    active_recovery_store = _active_recovery_store(recovery_store)
    with _account_lock(active_store, platform_account_id):
        recovery = _get_recovery_for_account(
            platform_account_id,
            recovery_id,
            active_recovery_store,
        )
        if _recovery_action_result(
            recovery,
            action="retry",
            idempotency_key=request.idempotency_key,
        ):
            _append_recovery_action_audit(
                platform_account_id=platform_account_id,
                actor_user_id=actor_user_id,
                action="retry",
                request=request,
                recovery=recovery,
                audit_store=audit_store,
            )
            return recovery
        if recovery.status != "open":
            return recovery
        recovery, _ = _start_recovery_action(
            recovery,
            action="retry",
            request=request,
            recovery_store=active_recovery_store,
        )
        _append_recovery_action_audit(
            platform_account_id=platform_account_id,
            actor_user_id=actor_user_id,
            action="retry",
            request=request,
            recovery=recovery,
            audit_store=audit_store,
        )
        order = active_store.get_by_paper_order_id(
            platform_account_id,
            recovery.paper_order_id,
        )
        if order is None or order.platform_account_id != platform_account_id:
            failed = _complete_recovery_action(
                recovery,
                action="retry",
                request=request,
                phase="failed",
                reason="PAPER_ORDER_NOT_FOUND",
                reason_codes=["PAPER_ORDER_NOT_FOUND"],
                recovery_store=active_recovery_store,
            )
            _append_recovery_action_audit(
                platform_account_id=platform_account_id,
                actor_user_id=actor_user_id,
                action="retry",
                request=request,
                recovery=failed,
                audit_store=audit_store,
            )
            return failed
        active_gateway = gateway or AccountPaperOrdersGateway(
            platform_account_id,
            order.connected_financial_account_id,
        )
        try:
            provider_order, metadata = active_gateway.fetch_order(
                order.client_order_id,
                mode="paper",
            )
        except Exception as error:
            failed = _complete_recovery_action(
                recovery,
                action="retry",
                request=request,
                phase="failed",
                reason="PROVIDER_RECONCILIATION_FAILED",
                reason_codes=["PROVIDER_RECONCILIATION_FAILED"],
                recovery_store=active_recovery_store,
            )
            _append_recovery_action_audit(
                platform_account_id=platform_account_id,
                actor_user_id=actor_user_id,
                action="retry",
                request=request,
                recovery=failed,
                audit_store=audit_store,
            )
            if isinstance(error, HTTPException):
                return failed
            return failed

        mismatch_codes = _provider_recovery_mismatches(order, provider_order)
        source_id, source_timestamp = _recovery_source(metadata)
        updated_order = order.model_copy(
            update={
                "status": provider_order.status,
                "filled": PaperOrderFillResponse(
                    filled_quantity=provider_order.filled_quantity,
                    average_fill_price=provider_order.filled_average_price,
                    filled_at=provider_order.filled_at,
                ),
                "provider_request_metadata": [
                    *order.provider_request_metadata,
                    metadata,
                ],
                "reconciled_at": _timestamp(),
            }
        )
        if not mismatch_codes:
            active_store.upsert(updated_order)
        current_reason_codes = [
            code
            for code in recovery.reason_codes
            if not _is_provider_order_mismatch_reason_code(code)
            and code != "PROVIDER_ORDER_RECONCILED"
        ]
        current_reason_codes.extend(
            ["PROVIDER_ORDER_MISMATCHED", *mismatch_codes]
            if mismatch_codes
            else ["PROVIDER_ORDER_RECONCILED"]
        )
        result = _complete_recovery_action(
            recovery,
            action="retry",
            request=request,
            reason=(
                "PROVIDER_ORDER_MISMATCHED"
                if mismatch_codes
                else "PROVIDER_ORDER_RECONCILED"
            ),
            reason_codes=(
                ["PROVIDER_ORDER_MISMATCHED", *mismatch_codes]
                if mismatch_codes
                else ["PROVIDER_ORDER_RECONCILED"]
            ),
            source_id=source_id,
            source_timestamp=source_timestamp,
            provider_status=provider_order.status,
            reason_codes_override=current_reason_codes,
            recovery_store=active_recovery_store,
        )
        _append_recovery_action_audit(
            platform_account_id=platform_account_id,
            actor_user_id=actor_user_id,
            action="retry",
            request=request,
            recovery=result,
            audit_store=audit_store,
        )
        return result


def confirm_paper_order_recovery(
    *,
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PaperOrderRecoveryResponse:
    active_store = _active_store(store)
    with _account_lock(active_store, platform_account_id):
        return _confirm_paper_order_recovery_unlocked(
            platform_account_id=platform_account_id,
            recovery_id=recovery_id,
            request=request,
            actor_user_id=actor_user_id,
            recovery_store=recovery_store,
            audit_store=audit_store,
        )


def _confirm_paper_order_recovery_unlocked(
    *,
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
    actor_user_id: str,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PaperOrderRecoveryResponse:
    active_recovery_store = _active_recovery_store(recovery_store)
    recovery = _get_recovery_for_account(
        platform_account_id,
        recovery_id,
        active_recovery_store,
    )
    if _recovery_action_result(
        recovery,
        action="confirm",
        idempotency_key=request.idempotency_key,
    ):
        _append_recovery_action_audit(
            platform_account_id=platform_account_id,
            actor_user_id=actor_user_id,
            action="confirm",
            request=request,
            recovery=recovery,
            audit_store=audit_store,
        )
        return recovery
    if recovery.status != "open":
        return recovery
    if not recovery.source_id.startswith("alpaca-orders-fetch"):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PROVIDER_RECONCILIATION_REQUIRED",
                "recovery_id": recovery_id,
            },
        )
    if "PROVIDER_ORDER_MISMATCHED" in recovery.reason_codes:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "PROVIDER_ORDER_MISMATCHED",
                "recovery_id": recovery_id,
            },
        )
    result = _complete_recovery_action(
        recovery,
        action="confirm",
        request=request,
        status="confirmed",
        reason="OPERATOR_CONFIRMED_PROVIDER_ORDER",
        reason_codes=["OPERATOR_CONFIRMED_PROVIDER_ORDER"],
        resolved_by=actor_user_id,
        recovery_store=active_recovery_store,
    )
    _append_recovery_action_audit(
        platform_account_id=platform_account_id,
        actor_user_id=actor_user_id,
        action="confirm",
        request=request,
        recovery=result,
        audit_store=audit_store,
    )
    return result


def cancel_paper_order_recovery(
    *,
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
) -> PaperOrderRecoveryResponse:
    active_store = _active_store(store)
    active_recovery_store = _active_recovery_store(recovery_store)
    with _account_lock(active_store, platform_account_id):
        recovery = _get_recovery_for_account(
            platform_account_id,
            recovery_id,
            active_recovery_store,
        )
        if _recovery_action_result(
            recovery,
            action="cancel",
            idempotency_key=request.idempotency_key,
        ):
            _append_recovery_action_audit(
                platform_account_id=platform_account_id,
                actor_user_id=actor_user_id,
                action="cancel",
                request=request,
                recovery=recovery,
                audit_store=audit_store,
            )
            return recovery
        if recovery.status != "open":
            return recovery
        recovery, _ = _start_recovery_action(
            recovery,
            action="cancel",
            request=request,
            recovery_store=active_recovery_store,
        )
        _append_recovery_action_audit(
            platform_account_id=platform_account_id,
            actor_user_id=actor_user_id,
            action="cancel",
            request=request,
            recovery=recovery,
            audit_store=audit_store,
        )
        order = active_store.get_by_paper_order_id(
            platform_account_id,
            recovery.paper_order_id,
        )
        if order is None or order.platform_account_id != platform_account_id:
            failed = _complete_recovery_action(
                recovery,
                action="cancel",
                request=request,
                phase="failed",
                reason="PAPER_ORDER_NOT_FOUND",
                reason_codes=["PAPER_ORDER_NOT_FOUND"],
                recovery_store=active_recovery_store,
            )
            _append_recovery_action_audit(
                platform_account_id=platform_account_id,
                actor_user_id=actor_user_id,
                action="cancel",
                request=request,
                recovery=failed,
                audit_store=audit_store,
            )
            return failed
        active_gateway = gateway or AccountPaperOrdersGateway(
            platform_account_id,
            order.connected_financial_account_id,
        )
        try:
            provider_order, fetch_metadata = active_gateway.fetch_order(
                order.client_order_id,
                mode="paper",
            )
            metadata_items = [fetch_metadata]
            if provider_order.status not in {"cancelled", "rejected", "filled"}:
                _ensure_paper_order_kill_switch(
                    platform_account_id=platform_account_id,
                    object_id=recovery.paper_order_id,
                    audit_store=audit_store,
                    audit_action="paper_order.recovery_cancelled",
                )
                provider_order, cancel_metadata = active_gateway.cancel_order(
                    order.client_order_id,
                    mode="paper",
                )
                metadata_items.append(cancel_metadata)
            if provider_order.status == "filled":
                failed = _complete_recovery_action(
                    recovery,
                    action="cancel",
                    request=request,
                    phase="failed",
                    reason="PAPER_ORDER_NOT_CANCELLABLE",
                    reason_codes=["PAPER_ORDER_NOT_CANCELLABLE"],
                    provider_status=provider_order.status,
                    recovery_store=active_recovery_store,
                )
                _append_recovery_action_audit(
                    platform_account_id=platform_account_id,
                    actor_user_id=actor_user_id,
                    action="cancel",
                    request=request,
                    recovery=failed,
                    audit_store=audit_store,
                )
                return failed
            updated_order = order.model_copy(
                update={
                    "status": provider_order.status,
                    "filled": PaperOrderFillResponse(
                        filled_quantity=provider_order.filled_quantity,
                        average_fill_price=provider_order.filled_average_price,
                        filled_at=provider_order.filled_at,
                    ),
                    "provider_request_metadata": [
                        *order.provider_request_metadata,
                        *metadata_items,
                    ],
                    "reconciled_at": _timestamp(),
                }
            )
            active_store.upsert(updated_order)
            result = _complete_recovery_action(
                recovery,
                action="cancel",
                request=request,
                status="cancelled",
                reason="PAPER_ORDER_CANCELLED",
                reason_codes=["PAPER_ORDER_CANCELLED"],
                source_id=metadata_items[-1].request_id,
                source_timestamp=metadata_items[-1].requested_at,
                provider_status=provider_order.status,
                resolved_by=actor_user_id,
                recovery_store=active_recovery_store,
            )
        except Exception as error:
            if (
                isinstance(error, HTTPException)
                and isinstance(error.detail, Mapping)
                and error.detail.get("code")
                in {
                    "KILL_SWITCH_ACTIVE",
                    "KILL_SWITCH_STATE_INVALID",
                    "AUDIT_PERSISTENCE_FAILED",
                }
            ):
                raise
            result = _complete_recovery_action(
                recovery,
                action="cancel",
                request=request,
                phase="failed",
                reason="PAPER_ORDER_CANCELLATION_FAILED",
                reason_codes=["PAPER_ORDER_CANCELLATION_FAILED"],
                recovery_store=active_recovery_store,
            )
        _append_recovery_action_audit(
            platform_account_id=platform_account_id,
            actor_user_id=actor_user_id,
            action="cancel",
            request=request,
            recovery=result,
            audit_store=audit_store,
        )
        return result


def resolve_paper_order_recovery(
    *,
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PaperOrderRecoveryResponse:
    active_store = _active_store(store)
    with _account_lock(active_store, platform_account_id):
        return _resolve_paper_order_recovery_unlocked(
            platform_account_id=platform_account_id,
            recovery_id=recovery_id,
            request=request,
            actor_user_id=actor_user_id,
            recovery_store=recovery_store,
            audit_store=audit_store,
        )


def _resolve_paper_order_recovery_unlocked(
    *,
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
    actor_user_id: str,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PaperOrderRecoveryResponse:
    active_recovery_store = _active_recovery_store(recovery_store)
    recovery = _get_recovery_for_account(
        platform_account_id,
        recovery_id,
        active_recovery_store,
    )
    if _recovery_action_result(
        recovery,
        action="resolve",
        idempotency_key=request.idempotency_key,
    ):
        _append_recovery_action_audit(
            platform_account_id=platform_account_id,
            actor_user_id=actor_user_id,
            action="resolve",
            request=request,
            recovery=recovery,
            audit_store=audit_store,
        )
        return recovery
    if recovery.status != "open":
        return recovery
    result = _complete_recovery_action(
        recovery,
        action="resolve",
        request=request,
        status="resolved",
        reason="OPERATOR_RESOLVED_RECOVERY",
        reason_codes=["OPERATOR_RESOLVED_RECOVERY"],
        resolved_by=actor_user_id,
        recovery_store=active_recovery_store,
    )
    _append_recovery_action_audit(
        platform_account_id=platform_account_id,
        actor_user_id=actor_user_id,
        action="resolve",
        request=request,
        recovery=result,
        audit_store=audit_store,
    )
    return result


def list_paper_orders(
    platform_account_id: str,
    *,
    store: PaperOrderRepository | None = None,
) -> list[PaperOrderResponse]:
    active_store = _active_store(store)
    return active_store.list_for_account(platform_account_id)


def list_paper_order_recoveries(
    platform_account_id: str,
    *,
    recovery_store: PaperOrderRecoveryRepository | None = None,
) -> list[PaperOrderRecoveryResponse]:
    return _active_recovery_store(recovery_store).list_for_account(platform_account_id)


def get_paper_order_recovery(
    platform_account_id: str,
    recovery_id: str,
    *,
    recovery_store: PaperOrderRecoveryRepository | None = None,
) -> PaperOrderRecoveryResponse:
    return _get_recovery_for_account(
        platform_account_id,
        recovery_id,
        _active_recovery_store(recovery_store),
    )


def get_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    *,
    store: PaperOrderRepository | None = None,
) -> PaperOrderResponse:
    active_store = _active_store(store)
    order = active_store.get_by_paper_order_id(
        platform_account_id,
        paper_order_id,
    )
    if order is None or order.platform_account_id != platform_account_id:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_NOT_FOUND")
    return order
