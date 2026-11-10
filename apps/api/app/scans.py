"""Account-scoped market scan runs: manual queued requests and reads.

The worker's ``market_scan`` job computes and completes each run. The API
records a queued row under the same deterministic scan run ID, so the run can
be read back before the worker finishes. No function here places, stages, or
modifies orders.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Protocol

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_market_signals.scan import (
    MARKET_SCAN_JOB_NAME,
    MARKET_SCAN_QUEUE,
    is_default_scan_request,
    market_scan_job_id,
    market_scan_request_key,
    market_scan_run_id,
)
from stakes_market_signals.trade_call import iso_timestamp
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import AccountContext, require_current_account_context
from app.audit_events import AuditEventRepository, record_audit_event
from app.config import settings
from app.market_features import trade_call_session_clock
from app.schemas import CreateScanRequest, ScanRunQueuedResponse, ScanRunResponse
from app.trade_calls import TradeCallQueueProducer, default_trade_call_queue_producer

SCAN_LIST_LIMIT = 50
SCAN_RUN_COLUMNS = (
    "id",
    "platform_account_id",
    "session_date",
    "universe_id",
    "universe_size",
    "universe_sources",
    "feed",
    "regime",
    "regime_inputs_hash",
    "max_finalists",
    "filter_overrides",
    "filters",
    "match_count",
    "exclusions",
    "candidates",
    "finalists",
    "fan_out",
    "status",
    "error_code",
    "started_at",
    "completed_at",
    "created_at",
)


class ScanRunRepository(Protocol):
    def create_queued(
        self,
        run: ScanRunResponse,
        *,
        requested_by_user_id: str,
        job_id: str,
        request_key: str,
    ) -> ScanRunResponse: ...

    def list(self, platform_account_id: str) -> list[ScanRunResponse]: ...

    def get(
        self, platform_account_id: str, scan_run_id: str
    ) -> ScanRunResponse | None: ...


class MemoryScanRunStore:
    def __init__(self) -> None:
        self.runs: dict[str, ScanRunResponse] = {}

    def create_queued(
        self,
        run: ScanRunResponse,
        *,
        requested_by_user_id: str,
        job_id: str,
        request_key: str,
    ) -> ScanRunResponse:
        return self.runs.setdefault(run.scan_run_id, run)

    def save(self, run: ScanRunResponse) -> None:
        self.runs[run.scan_run_id] = run

    def list(self, platform_account_id: str) -> list[ScanRunResponse]:
        return sorted(
            (
                run
                for run in self.runs.values()
                if run.platform_account_id == platform_account_id
            ),
            key=lambda run: (run.session_date, run.created_at, run.scan_run_id),
            reverse=True,
        )[:SCAN_LIST_LIMIT]

    def get(self, platform_account_id: str, scan_run_id: str) -> ScanRunResponse | None:
        run = self.runs.get(scan_run_id)
        if run is None or run.platform_account_id != platform_account_id:
            return None
        return run

    def clear(self) -> None:
        self.runs.clear()


class PostgresScanRunStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def create_queued(
        self,
        run: ScanRunResponse,
        *,
        requested_by_user_id: str,
        job_id: str,
        request_key: str,
    ) -> ScanRunResponse:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    insert into scan_runs (
                      id, platform_account_id, session_date, universe_id,
                      max_finalists, filter_overrides, status,
                      requested_by_user_id, job_id, request_key, created_at
                    )
                    values (%s, %s, %s, %s, %s, %s, 'queued', %s, %s, %s, %s)
                    on conflict (id) do nothing
                    """,
                    (
                        run.scan_run_id,
                        run.platform_account_id,
                        date.fromisoformat(run.session_date),
                        run.universe_id,
                        run.max_finalists,
                        Jsonb(run.filter_overrides),
                        requested_by_user_id,
                        job_id,
                        request_key,
                        _parse_timestamp(run.created_at),
                    ),
                )
                cursor.execute(
                    f"""
                    select {", ".join(SCAN_RUN_COLUMNS)}
                    from scan_runs
                    where platform_account_id = %s and id = %s
                    """,
                    (run.platform_account_id, run.scan_run_id),
                )
                row = cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=409, detail="SCAN_RUN_ACCOUNT_CONFLICT")
        return scan_run_from_row(row)

    def list(self, platform_account_id: str) -> list[ScanRunResponse]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select {", ".join(SCAN_RUN_COLUMNS)}
                    from scan_runs
                    where platform_account_id = %s
                    order by session_date desc, created_at desc, id desc
                    limit %s
                    """,
                    (platform_account_id, SCAN_LIST_LIMIT),
                )
                rows = cursor.fetchall()
        return [scan_run_from_row(row) for row in rows]

    def get(self, platform_account_id: str, scan_run_id: str) -> ScanRunResponse | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select {", ".join(SCAN_RUN_COLUMNS)}
                    from scan_runs
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, scan_run_id),
                )
                row = cursor.fetchone()
        return scan_run_from_row(row) if row is not None else None

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_scan_run_store = MemoryScanRunStore()
_postgres_scan_run_store: PostgresScanRunStore | None = None


def default_scan_run_store() -> ScanRunRepository:
    """Scan runs live beside the trade calls, so they share the store setting."""

    if settings.trade_call_store == "memory":
        return _memory_scan_run_store
    if settings.trade_call_store != "postgres":
        raise RuntimeError("STAKES_TRADE_CALL_STORE must be memory or postgres")

    global _postgres_scan_run_store
    if _postgres_scan_run_store is None:
        from app.database import database_pool

        _postgres_scan_run_store = PostgresScanRunStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_scan_run_store


def reset_scan_run_store() -> None:
    _memory_scan_run_store.clear()


def create_scan_submission(
    platform_account_id: str,
    request: CreateScanRequest,
    *,
    store: ScanRunRepository | None = None,
    queue_producer: TradeCallQueueProducer | None = None,
    audit_store: AuditEventRepository | None = None,
    account_context: AccountContext | None = None,
    now: Callable[[], datetime] | None = None,
    regime_reader: Callable[[str], object] | None = None,
) -> ScanRunQueuedResponse:
    """Record a queued scan run and enqueue the worker ``market_scan`` job."""

    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    platform_account_id = context.platform_account_id
    clock = (now or (lambda: datetime.now(UTC)))()
    session_date = _scan_session_date(request.session_date, clock)
    latest = trade_call_session_clock(clock).expected_session_date
    if session_date == latest:
        from app.market_regime import default_regime_reader

        reader = regime_reader or default_regime_reader()
        if reader(session_date) is None:
            raise HTTPException(status_code=409, detail="MARKET_DATA_NOT_READY")
    overrides = (
        request.filter_overrides.model_dump(exclude_none=True)
        if request.filter_overrides is not None
        else {}
    )
    scan_run_id = market_scan_run_id(
        platform_account_id,
        session_date=session_date,
        universe_id=request.universe_id,
        max_finalists=request.max_finalists,
        filter_overrides=overrides,
    )
    default_request = is_default_scan_request(
        universe_id=request.universe_id,
        max_finalists=request.max_finalists,
        filter_overrides=overrides,
    )
    request_key = market_scan_request_key(
        platform_account_id,
        session_date,
        None if default_request else scan_run_id,
    )
    job_id = market_scan_job_id(request_key)
    trace_id = f"trace-{uuid.uuid4().hex}"
    created_at = iso_timestamp(clock)
    user_id = context.actor.user_id
    run = (store or default_scan_run_store()).create_queued(
        ScanRunResponse(
            scan_run_id=scan_run_id,
            platform_account_id=platform_account_id,
            session_date=session_date,
            universe_id=request.universe_id,
            universe_size=None,
            universe_sources={},
            feed=None,
            regime=None,
            regime_inputs_hash=None,
            max_finalists=request.max_finalists,
            filter_overrides={name: float(value) for name, value in overrides.items()},
            filters={},
            match_count=None,
            exclusions=[],
            candidates=[],
            finalists=[],
            fan_out=[],
            status="queued",
            error_code=None,
            started_at=None,
            completed_at=None,
            created_at=created_at,
        ),
        requested_by_user_id=user_id,
        job_id=job_id,
        request_key=request_key,
    )
    job_context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": user_id,
        "trace_id": trace_id,
        "correlation_id": context.correlation_id,
        "environment": context.environment,
    }
    (queue_producer or default_trade_call_queue_producer()).enqueue(
        MARKET_SCAN_QUEUE,
        {
            "schema_version": 1,
            "attempts": 0,
            "id": job_id,
            "job_id": job_id,
            "job_name": MARKET_SCAN_JOB_NAME,
            "queue_name": MARKET_SCAN_QUEUE,
            **job_context,
            "context": job_context,
            "request_key": request_key,
            "payload": {
                "session_date": session_date,
                "universe_id": request.universe_id,
                "max_finalists": request.max_finalists,
                **({"filter_overrides": overrides} if overrides else {}),
            },
        },
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="market_scan.requested",
        object_type="scan_run",
        object_id=scan_run_id,
        actor_type="user",
        actor_id=user_id,
        reason_codes=["MARKET_SCAN_QUEUED", f"MARKET_SCAN_{run.status.upper()}"],
        occurred_at=created_at,
        store=audit_store,
    )
    return ScanRunQueuedResponse(
        scan_run_id=scan_run_id,
        platform_account_id=platform_account_id,
        session_date=session_date,
        universe_id=request.universe_id,
        max_finalists=request.max_finalists,
        filter_overrides=run.filter_overrides,
        status=run.status,
        job_id=job_id,
        queue_name=MARKET_SCAN_QUEUE,
        request_key=request_key,
        trace_id=trace_id,
        created_at=created_at,
    )


def list_scan_runs(
    platform_account_id: str,
    *,
    store: ScanRunRepository | None = None,
) -> list[ScanRunResponse]:
    return (store or default_scan_run_store()).list(platform_account_id)


def get_scan_run(
    platform_account_id: str,
    scan_run_id: str,
    *,
    store: ScanRunRepository | None = None,
) -> ScanRunResponse:
    run = (store or default_scan_run_store()).get(platform_account_id, scan_run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="SCAN_RUN_NOT_FOUND")
    return run


def _scan_session_date(requested: str | None, now: datetime) -> str:
    latest = trade_call_session_clock(now).expected_session_date
    if latest is None:
        raise HTTPException(status_code=422, detail="MARKET_SESSION_UNKNOWN")
    if requested is None:
        return latest
    try:
        date.fromisoformat(requested)
    except ValueError as error:
        raise HTTPException(
            status_code=422, detail="SCAN_SESSION_DATE_INVALID"
        ) from error
    if requested > latest:
        raise HTTPException(status_code=422, detail="MARKET_SESSION_NOT_COMPLETED")
    return requested


def scan_run_from_row(row: dict[str, Any]) -> ScanRunResponse:
    values = dict(row)
    values["scan_run_id"] = values.pop("id")
    values["session_date"] = _text_time(values["session_date"])
    for name in ("started_at", "completed_at", "created_at"):
        if values.get(name) is not None:
            values[name] = _text_time(values[name])
    values["finalists"] = list(values.get("finalists") or [])
    for name in ("universe_sources", "filter_overrides", "filters"):
        values[name] = values.get(name) or {}
    for name in ("exclusions", "candidates", "fan_out"):
        values[name] = values.get(name) or []
    return ScanRunResponse.model_validate(values)


def _text_time(value: object) -> str:
    if isinstance(value, datetime):
        return iso_timestamp(value)
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
