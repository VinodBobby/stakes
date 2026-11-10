"""Queue the plan outcome tracker and read setup calibration.

The tracker itself runs in the worker (``plan_outcomes`` job). Reads return the
account's live rows and the shared backtest rows side by side; a row carries a
display string only at the minimum sample. No function here places, stages,
or modifies orders.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal, Protocol

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row
from stakes_market_signals.outcomes import (
    MINIMUM_CALIBRATION_SAMPLE,
    CalibrationAggregate,
    calibration_display,
)
from stakes_market_signals.trade_call import iso_timestamp
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import AccountContext, require_current_account_context
from app.config import settings
from app.schemas import (
    PlanOutcomeRunQueuedResponse,
    PlanOutcomeRunRequest,
    SetupCalibrationListResponse,
    SetupCalibrationResponse,
)
from app.trade_calls import TradeCallQueueProducer, default_trade_call_queue_producer

PLAN_OUTCOMES_JOB_NAME = "plan_outcomes"
PLAN_OUTCOMES_QUEUE_NAME = "stakes:plan_outcomes"


class SetupCalibrationRepository(Protocol):
    def list(self, platform_account_id: str) -> list[dict[str, Any]]: ...


class MemorySetupCalibrationStore:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def list(self, platform_account_id: str) -> list[dict[str, Any]]:
        return [
            row
            for row in self.rows
            if row["source"] == "backtest"
            or row.get("platform_account_id") == platform_account_id
        ]

    def clear(self) -> None:
        self.rows.clear()


class PostgresSetupCalibrationStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def list(self, platform_account_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select source, setup_type, regime_at_entry, parameters_version,
                      n, t1_before_stop_rate, stop_rate, expiry_rate,
                      abandoned_rate, median_mfe_pct, median_mae_pct,
                      median_mfe_r, median_mae_r, outcome_counts, window_days,
                      window_start, window_end, backtest_reference, computed_at
                    from setup_calibration
                    where (source = 'live' and platform_account_id = %s)
                       or (source = 'backtest' and platform_account_id is null)
                    """,
                    (platform_account_id,),
                )
                return [dict(row) for row in cursor.fetchall()]

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_setup_calibration_store = MemorySetupCalibrationStore()
_postgres_setup_calibration_store: PostgresSetupCalibrationStore | None = None


class PlanOutcomeRunSummaryRepository(Protocol):
    def latest_skip_counts(self, platform_account_id: str) -> dict[str, int]: ...


class MemoryPlanOutcomeRunSummaryStore:
    def __init__(self) -> None:
        self.by_account: dict[str, dict[str, int]] = {}

    def latest_skip_counts(self, platform_account_id: str) -> dict[str, int]:
        return dict(self.by_account.get(platform_account_id, {}))


class PostgresPlanOutcomeRunSummaryStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def latest_skip_counts(self, platform_account_id: str) -> dict[str, int]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select result
                    from worker_jobs
                    where platform_account_id = %s
                      and job_type = %s
                      and status = 'succeeded'
                    order by completed_at desc nulls last
                    limit 1
                    """,
                    (platform_account_id, PLAN_OUTCOMES_JOB_NAME),
                )
                row = cursor.fetchone()
        return _skip_counts_from_job_result(row["result"] if row else None)

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_plan_outcome_run_summary_store = MemoryPlanOutcomeRunSummaryStore()
_postgres_plan_outcome_run_summary_store: PostgresPlanOutcomeRunSummaryStore | None = (
    None
)


def default_plan_outcome_run_summary_store() -> PlanOutcomeRunSummaryRepository:
    if settings.trade_call_store == "memory":
        return _memory_plan_outcome_run_summary_store
    if settings.trade_call_store != "postgres":
        raise RuntimeError("STAKES_TRADE_CALL_STORE must be memory or postgres")

    global _postgres_plan_outcome_run_summary_store
    if _postgres_plan_outcome_run_summary_store is None:
        from app.database import database_pool

        _postgres_plan_outcome_run_summary_store = PostgresPlanOutcomeRunSummaryStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_plan_outcome_run_summary_store


def reset_plan_outcome_run_summary_store() -> None:
    _memory_plan_outcome_run_summary_store.by_account.clear()


def default_setup_calibration_store() -> SetupCalibrationRepository:
    """Calibration lives beside the trade calls, so it shares their setting."""

    if settings.trade_call_store == "memory":
        return _memory_setup_calibration_store
    if settings.trade_call_store != "postgres":
        raise RuntimeError("STAKES_TRADE_CALL_STORE must be memory or postgres")

    global _postgres_setup_calibration_store
    if _postgres_setup_calibration_store is None:
        from app.database import database_pool

        _postgres_setup_calibration_store = PostgresSetupCalibrationStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_setup_calibration_store


def reset_setup_calibration_store() -> None:
    _memory_setup_calibration_store.clear()


def enqueue_plan_outcome_run(
    platform_account_id: str,
    request: PlanOutcomeRunRequest | None = None,
    *,
    queue_producer: TradeCallQueueProducer | None = None,
    account_context: AccountContext | None = None,
    now: Callable[[], datetime] | None = None,
) -> PlanOutcomeRunQueuedResponse:
    """Queue one on-demand tracker run for the account."""

    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    session_date = request.session_date if request is not None else None
    if session_date is not None:
        try:
            date.fromisoformat(session_date)
        except ValueError as error:
            raise HTTPException(
                status_code=422, detail="PLAN_OUTCOMES_SESSION_DATE_INVALID"
            ) from error
    created_at = iso_timestamp((now or (lambda: datetime.now(UTC)))())
    run_id = f"po-{uuid.uuid4().hex[:16]}"
    job_id = f"job-{run_id}"
    request_key = f"{platform_account_id}:{run_id}:{PLAN_OUTCOMES_JOB_NAME}"
    trace_id = f"trace-{uuid.uuid4().hex}"
    envelope_context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": context.actor.user_id,
        "trace_id": trace_id,
        "correlation_id": context.correlation_id,
        "environment": context.environment,
    }
    envelope = {
        "schema_version": 1,
        "attempts": 0,
        "id": job_id,
        "job_id": job_id,
        "job_name": PLAN_OUTCOMES_JOB_NAME,
        "queue_name": PLAN_OUTCOMES_QUEUE_NAME,
        **envelope_context,
        "context": envelope_context,
        "request_key": request_key,
        "payload": {"session_date": session_date} if session_date else {},
    }
    (queue_producer or default_trade_call_queue_producer()).enqueue(
        PLAN_OUTCOMES_QUEUE_NAME, envelope
    )
    return PlanOutcomeRunQueuedResponse(
        run_id=run_id,
        platform_account_id=platform_account_id,
        status="queued",
        session_date=session_date,
        job_id=job_id,
        queue_name=PLAN_OUTCOMES_QUEUE_NAME,
        request_key=request_key,
        trace_id=trace_id,
        created_at=created_at,
    )


def list_setup_calibration(
    platform_account_id: str,
    *,
    store: SetupCalibrationRepository | None = None,
    run_summary_store: PlanOutcomeRunSummaryRepository | None = None,
) -> SetupCalibrationListResponse:
    rows = (store or default_setup_calibration_store()).list(platform_account_id)
    backtest_prior, backtest_prior_reason = _backtest_prior(rows)
    responses = sorted(
        (_calibration_response(row) for row in rows),
        key=lambda row: (
            row.setup_type,
            row.regime_at_entry,
            row.parameters_version,
            row.source != "live",
        ),
    )
    return SetupCalibrationListResponse(
        platform_account_id=platform_account_id,
        minimum_sample=MINIMUM_CALIBRATION_SAMPLE,
        backtest_prior=backtest_prior,
        backtest_prior_reason=backtest_prior_reason,
        plans_skipped_by_reason=(
            run_summary_store or default_plan_outcome_run_summary_store()
        ).latest_skip_counts(platform_account_id),
        rows=responses,
    )


def _backtest_prior(
    rows: list[dict[str, Any]],
) -> tuple[Literal["AVAILABLE", "NOT_CONFIGURED"], str | None]:
    backtest_rows = [row for row in rows if row["source"] == "backtest"]
    if not backtest_rows:
        return "NOT_CONFIGURED", "BACKTEST_EXECUTOR_NOT_CONFIGURED"
    if any(
        int(row["entered_n"]) >= MINIMUM_CALIBRATION_SAMPLE for row in backtest_rows
    ):
        return "AVAILABLE", None
    return "NOT_CONFIGURED", "BACKTEST_SAMPLE_BELOW_MINIMUM"


def _skip_counts_from_job_result(result: object) -> dict[str, int]:
    if not isinstance(result, dict):
        return {}
    raw = result.get("plans_skipped_by_reason")
    if not isinstance(raw, dict):
        return {}
    counts: dict[str, int] = {}
    for reason, count in raw.items():
        if isinstance(count, bool) or not isinstance(count, int):
            continue
        counts[str(reason)] = count
    return dict(sorted(counts.items()))


def _calibration_response(row: dict[str, Any]) -> SetupCalibrationResponse:
    values = {
        name: _number(row.get(name))
        for name in (
            "fill_rate",
            "t1_before_stop_rate",
            "stop_rate",
            "expired_unfilled_rate",
            "horizon_expiry_rate",
            "abandoned_rate",
            "median_mfe_pct",
            "median_mae_pct",
            "median_mfe_r",
            "median_mae_r",
        )
    }
    aggregate = CalibrationAggregate(
        source=row["source"],
        setup_type=row["setup_type"],
        regime_at_entry=row["regime_at_entry"],
        parameters_version=int(row["parameters_version"]),
        n=int(row["n"]),
        entered_n=int(row["entered_n"]),
        window_start=_text(row.get("window_start")),
        window_end=_text(row.get("window_end")),
        outcome_counts=dict(row.get("outcome_counts") or {}),
        **values,  # type: ignore[arg-type]
    )
    meets = aggregate.entered_n >= MINIMUM_CALIBRATION_SAMPLE
    return SetupCalibrationResponse(
        **aggregate.as_dict(),
        window_days=row.get("window_days"),
        backtest_reference=row.get("backtest_reference"),
        computed_at=_text(row["computed_at"]) or "",
        meets_minimum_sample=meets,
        display=calibration_display(aggregate) if meets else None,
    )


def _number(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal | int | float):
        return float(value)
    return float(str(value))


def _text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return iso_timestamp(value)
    if isinstance(value, date):
        return value.isoformat()
    return str(value)
