"""Trade-plan persistence and state transitions for verified BUY_CALL runs.

Plans are created from the trade-call payload in the same unit of work as the
decision run. Every state change is appended to ``trade_plan_events`` and
audited. No function here places, stages, or modifies orders.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import date, datetime
from typing import Any, Protocol

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_market_signals.setups import (
    OPEN_PLAN_STATES,
    PAPER_PREVIEW_CREATED,
    TRADE_PLAN_TRANSITION_INVALID,
    plan_creation_event,
    require_transition,
    trade_plan_event,
    trade_plan_record,
)
from stakes_runtime.database import PostgresConnectionPool

from app.audit_events import (
    AuditEventRepository,
    PostgresAuditEventStore,
    default_audit_event_store,
    record_audit_event,
)
from app.config import settings
from app.schemas import (
    TradeCallResponse,
    TradePlanEventResponse,
    TradePlanResponse,
)

TRADE_PLAN_COLUMNS = (
    "id",
    "platform_account_id",
    "decision_run_id",
    "scan_run_id",
    "symbol",
    "setup_type",
    "trigger",
    "entry_low",
    "entry_high",
    "invalidation_price",
    "invalidation_basis",
    "targets",
    "size_hint",
    "event_check",
    "state",
    "valid_until",
    "parameters_version",
    "created_at",
    "updated_at",
)
TRADE_PLAN_EVENT_COLUMNS = (
    "id",
    "plan_id",
    "platform_account_id",
    "from_state",
    "to_state",
    "reason_code",
    "observed_price",
    "observed_at",
)
JSON_COLUMNS = frozenset({"trigger", "targets", "size_hint"})


class TradePlanRepository(Protocol):
    def create(
        self,
        plan: TradePlanResponse,
        event: TradePlanEventResponse,
        *,
        connection: Any | None = None,
    ) -> bool: ...

    def get(
        self, platform_account_id: str, plan_id: str
    ) -> TradePlanResponse | None: ...

    def list(
        self,
        platform_account_id: str,
        *,
        state: str | None = None,
        scan_run_id: str | None = None,
    ) -> list[TradePlanResponse]: ...

    def events(
        self, platform_account_id: str, plan_id: str
    ) -> list[TradePlanEventResponse]: ...

    def transition(
        self,
        plan: TradePlanResponse,
        event: TradePlanEventResponse,
        *,
        connection: Any | None = None,
    ) -> bool: ...


class MemoryTradePlanStore:
    def __init__(self) -> None:
        self.plans: dict[str, TradePlanResponse] = {}
        self.plan_events: dict[str, TradePlanEventResponse] = {}

    def create(
        self,
        plan: TradePlanResponse,
        event: TradePlanEventResponse,
        *,
        connection: Any | None = None,
    ) -> bool:
        if plan.id in self.plans:
            return False
        self.plans[plan.id] = plan
        self.plan_events.setdefault(event.id, event)
        return True

    def get(self, platform_account_id: str, plan_id: str) -> TradePlanResponse | None:
        plan = self.plans.get(plan_id)
        if plan is None or plan.platform_account_id != platform_account_id:
            return None
        return plan

    def list(
        self,
        platform_account_id: str,
        *,
        state: str | None = None,
        scan_run_id: str | None = None,
    ) -> list[TradePlanResponse]:
        plans = [
            plan
            for plan in self.plans.values()
            if plan.platform_account_id == platform_account_id
        ]
        if state is not None:
            plans = [plan for plan in plans if plan.state == state]
        if scan_run_id is not None:
            plans = [plan for plan in plans if plan.scan_run_id == scan_run_id]
        return sorted(plans, key=lambda plan: (plan.created_at, plan.id))

    def events(
        self, platform_account_id: str, plan_id: str
    ) -> list[TradePlanEventResponse]:
        return sorted(
            (
                event
                for event in self.plan_events.values()
                if event.plan_id == plan_id
                and event.platform_account_id == platform_account_id
            ),
            key=lambda event: (event.observed_at, event.id),
        )

    def transition(
        self,
        plan: TradePlanResponse,
        event: TradePlanEventResponse,
        *,
        connection: Any | None = None,
    ) -> bool:
        current = self.plans.get(plan.id)
        if current is None or current.state != event.from_state:
            return False
        self.plans[plan.id] = plan
        self.plan_events.setdefault(event.id, event)
        return True

    def clear(self) -> None:
        self.plans.clear()
        self.plan_events.clear()


class PostgresTradePlanStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def create(
        self,
        plan: TradePlanResponse,
        event: TradePlanEventResponse,
        *,
        connection: Any | None = None,
    ) -> bool:
        with self._scope(connection) as active_connection:
            with active_connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    insert into trade_plans ({", ".join(TRADE_PLAN_COLUMNS)})
                    values ({", ".join(f"%({name})s" for name in TRADE_PLAN_COLUMNS)})
                    on conflict (id) do nothing
                    returning id
                    """,
                    _plan_row(plan),
                )
                if cursor.fetchone() is None:
                    return False
                _insert_event(cursor, event)
        return True

    def get(self, platform_account_id: str, plan_id: str) -> TradePlanResponse | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select {", ".join(TRADE_PLAN_COLUMNS)}
                    from trade_plans
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, plan_id),
                )
                row = cursor.fetchone()
        return _plan_from_row(row) if row is not None else None

    def list(
        self,
        platform_account_id: str,
        *,
        state: str | None = None,
        scan_run_id: str | None = None,
    ) -> list[TradePlanResponse]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                conditions = ["platform_account_id = %s"]
                params: list[object] = [platform_account_id]
                if state is not None:
                    conditions.append("state = %s")
                    params.append(state)
                if scan_run_id is not None:
                    conditions.append("scan_run_id = %s")
                    params.append(scan_run_id)
                cursor.execute(
                    f"""
                    select {", ".join(TRADE_PLAN_COLUMNS)}
                    from trade_plans
                    where {" and ".join(conditions)}
                    order by created_at desc, id
                    """,
                    tuple(params),
                )
                rows = cursor.fetchall()
        return [_plan_from_row(row) for row in rows]

    def events(
        self, platform_account_id: str, plan_id: str
    ) -> list[TradePlanEventResponse]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select {", ".join(TRADE_PLAN_EVENT_COLUMNS)}
                    from trade_plan_events
                    where platform_account_id = %s and plan_id = %s
                    order by observed_at, id
                    """,
                    (platform_account_id, plan_id),
                )
                rows = cursor.fetchall()
        return [_event_from_row(row) for row in rows]

    def transition(
        self,
        plan: TradePlanResponse,
        event: TradePlanEventResponse,
        *,
        connection: Any | None = None,
    ) -> bool:
        with self._scope(connection) as active_connection:
            with active_connection.cursor() as cursor:
                cursor.execute(
                    """
                    update trade_plans
                    set state = %s, updated_at = %s
                    where platform_account_id = %s and id = %s and state = %s
                    returning id
                    """,
                    (
                        plan.state,
                        _parse_timestamp(plan.updated_at),
                        plan.platform_account_id,
                        plan.id,
                        event.from_state,
                    ),
                )
                if cursor.fetchone() is None:
                    return False
                _insert_event(cursor, event)
        return True

    def _scope(self, connection: Any | None):
        return nullcontext(connection) if connection is not None else self._connect()

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_trade_plan_store = MemoryTradePlanStore()
_postgres_trade_plan_store: PostgresTradePlanStore | None = None


def default_trade_plan_store() -> TradePlanRepository:
    """Plans live beside the trade calls, so they share the store setting."""

    if settings.trade_call_store == "memory":
        return _memory_trade_plan_store
    if settings.trade_call_store != "postgres":
        raise RuntimeError("STAKES_TRADE_CALL_STORE must be memory or postgres")

    global _postgres_trade_plan_store
    if _postgres_trade_plan_store is None:
        from app.database import database_pool

        _postgres_trade_plan_store = PostgresTradePlanStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_trade_plan_store


def reset_trade_plan_store() -> None:
    _memory_trade_plan_store.clear()


def get_trade_plan(
    platform_account_id: str, plan_id: str
) -> TradePlanResponse:
    """Read a single trade plan by ID."""
    store = default_trade_plan_store()
    plan = store.get(platform_account_id, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    return plan


def list_trade_plans(
    platform_account_id: str,
    *,
    state: str | None = None,
    scan_run_id: str | None = None,
) -> list[TradePlanResponse]:
    """List trade plans, optionally filtered by state or scan run."""
    store = default_trade_plan_store()
    return store.list(
        platform_account_id,
        state=state,
        scan_run_id=scan_run_id,
    )


def get_trade_plan_events(
    platform_account_id: str, plan_id: str
) -> list[TradePlanEventResponse]:
    """Get state history for a trade plan."""
    store = default_trade_plan_store()
    plan = store.get(platform_account_id, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    return store.events(platform_account_id, plan_id)


def record_trade_plan(
    response: TradeCallResponse,
    *,
    store: TradePlanRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    connection: Any | None = None,
) -> TradePlanResponse | None:
    """Persist the plan for a BUY_CALL with its creation event and audit."""

    record = trade_plan_record(response.model_dump(mode="json"))
    if record is None:
        return None
    plan = TradePlanResponse.model_validate(record)
    event = TradePlanEventResponse.model_validate(
        plan_creation_event(record, response.current_price)
    )
    active_store = store or default_trade_plan_store()
    active_audit_store = audit_store or default_audit_event_store()
    with _plan_unit_of_work(
        active_store, active_audit_store, connection
    ) as active_connection:
        created = active_store.create(plan, event, connection=active_connection)
        if created:
            record_audit_event(
                platform_account_id=plan.platform_account_id,
                action="trade_plan.created",
                object_type="trade_plan",
                object_id=plan.id,
                reason_codes=[
                    event.reason_code,
                    f"TRADE_PLAN_{plan.state}",
                    f"SETUP_{plan.setup_type.upper()}",
                    f"EVENT_CHECK_{plan.event_check}",
                ],
                occurred_at=plan.created_at,
                store=active_audit_store,
                connection=active_connection,
            )
    return plan


def transition_trade_plan(
    platform_account_id: str,
    plan_id: str,
    *,
    to_state: str,
    reason_code: str,
    observed_price: float | None,
    observed_at: str,
    store: TradePlanRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    connection: Any | None = None,
) -> TradePlanResponse:
    active_store = store or default_trade_plan_store()
    active_audit_store = audit_store or default_audit_event_store()
    plan = active_store.get(platform_account_id, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="TRADE_PLAN_NOT_FOUND")
    try:
        require_transition(plan.state, to_state)
    except ValueError as error:
        raise HTTPException(
            status_code=409, detail=TRADE_PLAN_TRANSITION_INVALID
        ) from error
    event = TradePlanEventResponse.model_validate(
        trade_plan_event(
            plan_id=plan.id,
            platform_account_id=platform_account_id,
            from_state=plan.state,
            to_state=to_state,
            reason_code=reason_code,
            observed_price=observed_price,
            observed_at=observed_at,
        )
    )
    updated = plan.model_copy(update={"state": to_state, "updated_at": observed_at})
    with _plan_unit_of_work(
        active_store, active_audit_store, connection
    ) as active_connection:
        if not active_store.transition(updated, event, connection=active_connection):
            raise HTTPException(status_code=409, detail=TRADE_PLAN_TRANSITION_INVALID)
        record_audit_event(
            platform_account_id=platform_account_id,
            action="trade_plan.state_changed",
            object_type="trade_plan",
            object_id=plan.id,
            reason_codes=[
                reason_code,
                f"TRADE_PLAN_{plan.state}_TO_{to_state}",
            ],
            occurred_at=observed_at,
            store=active_audit_store,
            connection=active_connection,
        )
    return updated


def convert_trade_plan_for_call(
    trade_call: TradeCallResponse,
    *,
    observed_at: str,
    store: TradePlanRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    connection: Any | None = None,
) -> TradePlanResponse | None:
    """Mark the call's open plan CONVERTED after its buy preview succeeds.

    A plan that another request already closed is left as it is, so a
    concurrent preview never fails after its preview was built.
    """

    if trade_call.plan_id is None:
        return None
    active_store = store or default_trade_plan_store()
    plan = active_store.get(trade_call.platform_account_id, trade_call.plan_id)
    if plan is None or plan.state not in OPEN_PLAN_STATES:
        return None
    try:
        return transition_trade_plan(
            trade_call.platform_account_id,
            plan.id,
            to_state="CONVERTED",
            reason_code=PAPER_PREVIEW_CREATED,
            observed_price=trade_call.current_price,
            observed_at=observed_at,
            store=active_store,
            audit_store=audit_store,
            connection=connection,
        )
    except HTTPException as error:
        if error.status_code != 409:
            raise
        current = active_store.get(trade_call.platform_account_id, plan.id)
        if current is None or current.state not in OPEN_PLAN_STATES:
            return None
        raise


@contextmanager
def _plan_unit_of_work(
    store: TradePlanRepository,
    audit_store: AuditEventRepository,
    connection: Any | None,
) -> Iterator[Any | None]:
    """The caller's connection, else one transaction when both stores share a
    pool, else ``None`` so each store writes on its own."""

    if connection is not None:
        yield connection
        return
    if (
        isinstance(store, PostgresTradePlanStore)
        and isinstance(audit_store, PostgresAuditEventStore)
        and store.pool is not None
        and store.pool is audit_store.pool
    ):
        with store.pool.unit_of_work() as unit_of_work:
            yield unit_of_work.connection
        return
    yield None


def _insert_event(cursor: Any, event: TradePlanEventResponse) -> None:
    row = event.model_dump()
    row["observed_at"] = _parse_timestamp(event.observed_at)
    cursor.execute(
        f"""
        insert into trade_plan_events ({", ".join(TRADE_PLAN_EVENT_COLUMNS)})
        values ({", ".join(f"%({name})s" for name in TRADE_PLAN_EVENT_COLUMNS)})
        on conflict (id) do nothing
        """,
        row,
    )


def _plan_row(plan: TradePlanResponse) -> dict[str, Any]:
    row = plan.model_dump()
    for name in JSON_COLUMNS:
        row[name] = Jsonb(row[name])
    row["valid_until"] = date.fromisoformat(plan.valid_until)
    row["created_at"] = _parse_timestamp(plan.created_at)
    row["updated_at"] = _parse_timestamp(plan.updated_at)
    return row


def _plan_from_row(row: dict[str, Any]) -> TradePlanResponse:
    values = dict(row)
    for name in ("entry_low", "entry_high", "invalidation_price"):
        values[name] = float(values[name])
    for name in ("valid_until", "created_at", "updated_at"):
        values[name] = _text_time(values[name])
    # Provide defaults for fields not yet in database
    values.setdefault("confidence_label", None)
    values.setdefault("risk_label", None)
    values.setdefault("role_records", [])
    values.setdefault("sources", [])
    values.setdefault("feed", None)
    values.setdefault("as_of", None)
    return TradePlanResponse.model_validate(values)


def _event_from_row(row: dict[str, Any]) -> TradePlanEventResponse:
    values = dict(row)
    if values.get("observed_price") is not None:
        values["observed_price"] = float(values["observed_price"])
    values["observed_at"] = _text_time(values["observed_at"])
    return TradePlanEventResponse.model_validate(values)


def _text_time(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
