"""Outcome tracker for trade plans and the setup calibration it feeds.

The ``plan_outcomes`` job reads the account's plans that have no outcome row,
replays each one over the stored bar snapshot for its symbol (never fetching
bars), writes one immutable ``plan_outcomes`` row per closed plan, and then
recomputes the account's live ``setup_calibration`` rows. Waiting plans are
included because nothing advances plan states yet, so the replay is what
detects their expiry. Backtest priors are written separately with
``source = 'backtest'`` by :mod:`app.lean.setup_calibration`.

No function here places, stages, or modifies orders.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_market_signals import DailyBar
from stakes_market_signals.outcomes import (
    ACTIVATION_STATES,
    DEFAULT_CALIBRATION_WINDOW_DAYS,
    LIVE_SOURCE,
    PRE_ENTRY_CLOSE_STATES,
    CalibrationAggregate,
    CalibrationSource,
    PlanLevels,
    PlanOutcome,
    RecordedTransition,
    aggregate_outcomes,
    evaluate_plan_outcome,
)
from stakes_market_signals.sessions import (
    MARKET_TIMEZONE,
    REGULAR_CLOSE,
    REGULAR_OPEN,
    session_row,
    static_session_rows,
    us_equity_trading_dates,
)
from stakes_market_signals.setups import PRE_OPEN_REASON_CODES
from stakes_market_signals.trade_call import (
    INPUT_SNAPSHOTS_SQL,
    LATEST_FEATURE_ROW_SQL,
    feature_row_from_mapping,
    snapshot_from_mapping,
)
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope

PLAN_OUTCOMES_JOB_NAME = "plan_outcomes"


def skipped_by_reason(skipped: Mapping[str, str]) -> dict[str, int]:
    """Count plan skips keyed by reason code for the run summary."""

    return dict(sorted(Counter(skipped.values()).items()))
INCOMPLETE_DATA_STATUSES = frozenset({"incomplete", "missing"})

# Reasons a plan is left without an outcome on this run.
MARKET_DATA_UNAVAILABLE = "MARKET_DATA_UNAVAILABLE"
MARKET_DATA_INCOMPLETE = "MARKET_DATA_INCOMPLETE"
SNAPSHOT_DOES_NOT_COVER_PLAN = "SNAPSHOT_DOES_NOT_COVER_PLAN"
PRICE_ADJUSTMENT_CHANGED = "PRICE_ADJUSTMENT_CHANGED"
PRICE_BASIS_MISSING = "PRICE_BASIS_MISSING"
TRIGGER_BAR_MISSING = "TRIGGER_BAR_MISSING"

# Price comparison tolerance for adjustment detection (half-cent absolute).
PRICE_TOLERANCE = 0.005
PRICE_EPSILON = 1e-9


class PlanOutcomePayloadError(ValueError):
    """Non-retryable plan outcome job payload failure."""

    error_code = "PLAN_OUTCOMES_INVALID"
    failure_category = "malformed"
    retryable = False


@dataclass(frozen=True)
class StoredPlanEvent:
    from_state: str | None
    to_state: str
    reason_code: str
    observed_at: str


@dataclass(frozen=True)
class TrackedPlan:
    id: str
    platform_account_id: str
    symbol: str
    setup_type: str
    trigger_session: str
    trigger_close: float
    entry_low: float
    entry_high: float
    invalidation_price: float
    targets: tuple[float, ...]
    valid_until: str
    parameters_version: int
    created_at: str
    events: tuple[StoredPlanEvent, ...] = ()
    supabase_user_id: str | None = None
    supabase_profile_id: str | None = None


@dataclass(frozen=True)
class SymbolBars:
    snapshot_hash: str
    data_status: str
    bars: tuple[DailyBar, ...]


@dataclass(frozen=True)
class OutcomeRecord:
    plan: TrackedPlan
    outcome: PlanOutcome
    closed_at: str
    bars_snapshot_hash: str | None


class PlanOutcomeRepository(Protocol):
    def pending_plans(
        self, platform_account_id: str, *, created_since: datetime | None = None
    ) -> list[TrackedPlan]: ...

    def symbol_bars(self, symbol: str) -> SymbolBars | None: ...

    def regime(self, session_date: str) -> str | None: ...

    def write_outcomes(
        self, platform_account_id: str, records: Sequence[OutcomeRecord]
    ) -> int: ...

    def closed_outcomes(
        self, platform_account_id: str, *, closed_since: str
    ) -> list[PlanOutcome]: ...

    def replace_live_calibration(
        self,
        platform_account_id: str,
        aggregates: Sequence[CalibrationAggregate],
        *,
        window_days: int,
        computed_at: datetime,
    ) -> int: ...


class SetupCalibrationWriter(Protocol):
    def replace_backtest_calibration(
        self,
        aggregates: Sequence[CalibrationAggregate],
        *,
        reference: Mapping[str, Any],
        computed_at: datetime,
    ) -> int: ...


@dataclass
class MemoryPlanOutcomeRepository:
    plans: list[TrackedPlan] = field(default_factory=list)
    bars: dict[str, SymbolBars] = field(default_factory=dict)
    regimes: dict[str, str] = field(default_factory=dict)
    outcomes: dict[str, OutcomeRecord] = field(default_factory=dict)
    calibration: dict[str, dict[str, Any]] = field(default_factory=dict)

    def pending_plans(
        self, platform_account_id: str, *, created_since: datetime | None = None
    ) -> list[TrackedPlan]:
        return [
            plan
            for plan in self.plans
            if plan.platform_account_id == platform_account_id
            and plan.id not in self.outcomes
        ]

    def symbol_bars(self, symbol: str) -> SymbolBars | None:
        return self.bars.get(symbol)

    def regime(self, session_date: str) -> str | None:
        return self.regimes.get(session_date)

    def write_outcomes(
        self, platform_account_id: str, records: Sequence[OutcomeRecord]
    ) -> int:
        written = 0
        for record in records:
            if record.plan.platform_account_id != platform_account_id:
                raise ValueError("Outcome account does not match the plan account")
            if record.plan.id in self.outcomes:
                continue
            self.outcomes[record.plan.id] = record
            written += 1
        return written

    def closed_outcomes(
        self, platform_account_id: str, *, closed_since: str
    ) -> list[PlanOutcome]:
        return [
            record.outcome
            for record in self.outcomes.values()
            if record.plan.platform_account_id == platform_account_id
            and record.outcome.closed_session >= closed_since
        ]

    def replace_live_calibration(
        self,
        platform_account_id: str,
        aggregates: Sequence[CalibrationAggregate],
        *,
        window_days: int,
        computed_at: datetime,
    ) -> int:
        for key in [
            key
            for key, row in self.calibration.items()
            if row["source"] == LIVE_SOURCE
            and row["platform_account_id"] == platform_account_id
        ]:
            del self.calibration[key]
        for aggregate in aggregates:
            row = calibration_row(
                aggregate,
                platform_account_id=platform_account_id,
                window_days=window_days,
                computed_at=computed_at,
            )
            self.calibration[row["id"]] = row
        return len(aggregates)

    def replace_backtest_calibration(
        self,
        aggregates: Sequence[CalibrationAggregate],
        *,
        reference: Mapping[str, Any],
        computed_at: datetime,
    ) -> int:
        versions = {aggregate.parameters_version for aggregate in aggregates}
        for key in [
            key
            for key, row in self.calibration.items()
            if row["source"] == "backtest" and row["parameters_version"] in versions
        ]:
            del self.calibration[key]
        for aggregate in aggregates:
            row = calibration_row(
                aggregate,
                platform_account_id=None,
                window_days=None,
                computed_at=computed_at,
                reference=reference,
            )
            self.calibration[row["id"]] = row
        return len(aggregates)


_PLAN_OUTCOME_COLUMNS = (
    "plan_id",
    "platform_account_id",
    "supabase_user_id",
    "supabase_profile_id",
    "symbol",
    "setup_type",
    "regime_at_entry",
    "entry_session",
    "entry_price",
    "exit_price",
    "exit_reason",
    "outcome",
    "mfe_pct",
    "mae_pct",
    "mfe_r",
    "mae_r",
    "sessions_held",
    "ambiguous_bar",
    "closed_session",
    "closed_at",
    "parameters_version",
    "bars_snapshot_hash",
)
_CALIBRATION_COLUMNS = (
    "id",
    "platform_account_id",
    "source",
    "setup_type",
    "regime_at_entry",
    "parameters_version",
    "window_days",
    "window_start",
    "window_end",
    "n",
    "entered_n",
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
    "outcome_counts",
    "backtest_reference",
    "computed_at",
)
_INSERT_PLAN_OUTCOME_SQL = f"""
    insert into plan_outcomes ({", ".join(_PLAN_OUTCOME_COLUMNS)})
    values ({", ".join(f"%({name})s" for name in _PLAN_OUTCOME_COLUMNS)})
    on conflict (plan_id) do nothing
    returning plan_id
"""
_INSERT_CALIBRATION_SQL = f"""
    insert into setup_calibration ({", ".join(_CALIBRATION_COLUMNS)})
    values ({", ".join(f"%({name})s" for name in _CALIBRATION_COLUMNS)})
"""


class PostgresPlanOutcomeRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool
        self._regime_table: bool | None = None

    def pending_plans(
        self, platform_account_id: str, *, created_since: datetime | None = None
    ) -> list[TrackedPlan]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select
                      p.id, p.platform_account_id, p.supabase_user_id,
                      p.supabase_profile_id, p.symbol, p.setup_type,
                      p.trigger->>'session_date' as trigger_session,
                      (p.trigger->>'observed_close')::float as trigger_close,
                      p.entry_low, p.entry_high, p.invalidation_price,
                      p.targets, p.valid_until, p.parameters_version,
                      p.created_at
                    from trade_plans p
                    where p.platform_account_id = %s
                      and not exists (
                        select 1 from plan_outcomes o where o.plan_id = p.id
                      )
                    order by p.created_at, p.id
                    """,
                    (platform_account_id,),
                )
                plan_rows = cursor.fetchall()
                if not plan_rows:
                    return []
                cursor.execute(
                    """
                    select plan_id, from_state, to_state, reason_code, observed_at
                    from trade_plan_events
                    where platform_account_id = %s and plan_id = any(%s)
                    order by observed_at, id
                    """,
                    (platform_account_id, [row["id"] for row in plan_rows]),
                )
                event_rows = cursor.fetchall()
        events: dict[str, list[StoredPlanEvent]] = {}
        for row in event_rows:
            events.setdefault(row["plan_id"], []).append(
                StoredPlanEvent(
                    from_state=row["from_state"],
                    to_state=row["to_state"],
                    reason_code=row["reason_code"],
                    observed_at=_text_time(row["observed_at"]),
                )
            )
        return [
            _tracked_plan(row, tuple(events.get(row["id"], ()))) for row in plan_rows
        ]

    def symbol_bars(self, symbol: str) -> SymbolBars | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(LATEST_FEATURE_ROW_SQL, (symbol,))
                row = cursor.fetchone()
                if row is None:
                    return None
                feature_row = feature_row_from_mapping(row)
                cursor.execute(INPUT_SNAPSHOTS_SQL, ([feature_row.bars_snapshot_hash],))
                snapshot_row = cursor.fetchone()
        if snapshot_row is None:
            return None
        snapshot = snapshot_from_mapping(snapshot_row)
        return SymbolBars(
            snapshot_hash=snapshot.snapshot_hash,
            data_status=feature_row.data_status,
            bars=snapshot.bars,
        )

    def regime(self, session_date: str) -> str | None:
        """The shared regime for the session when that table exists."""

        with self._connect() as connection:
            with connection.cursor() as cursor:
                # Cache only positive results so STAKES-57 migration is visible.
                if not self._regime_table:
                    cursor.execute(
                        "select to_regclass('public.market_regime_snapshots')"
                        " is not null"
                    )
                    table_exists = bool(cursor.fetchone()[0])
                    if table_exists:
                        self._regime_table = True
                    else:
                        return None
                cursor.execute(
                    """
                    select regime from market_regime_snapshots
                    where platform_account_id is null and session_date = %s
                    order by computed_at desc
                    limit 1
                    """,
                    (date.fromisoformat(session_date),),
                )
                row = cursor.fetchone()
        return str(row[0]) if row is not None and row[0] else None

    def write_outcomes(
        self, platform_account_id: str, records: Sequence[OutcomeRecord]
    ) -> int:
        if not records:
            return 0
        rows = [_outcome_row(record) for record in records]
        if any(row["platform_account_id"] != platform_account_id for row in rows):
            raise ValueError("Outcome account does not match the plan account")
        written = 0
        with self._connect() as connection:
            with connection.transaction():
                with connection.cursor() as cursor:
                    for row in rows:
                        cursor.execute(_INSERT_PLAN_OUTCOME_SQL, row)
                        if cursor.fetchone() is not None:
                            written += 1
        return written

    def closed_outcomes(
        self, platform_account_id: str, *, closed_since: str
    ) -> list[PlanOutcome]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select plan_id, setup_type, regime_at_entry, entry_session,
                      entry_price, exit_price, exit_reason, outcome,
                      mfe_pct, mae_pct, mfe_r, mae_r, sessions_held,
                      ambiguous_bar, closed_session, closed_at,
                      parameters_version
                    from plan_outcomes
                    where platform_account_id = %s and closed_session >= %s
                    order by closed_session, plan_id
                    """,
                    (platform_account_id, date.fromisoformat(closed_since)),
                )
                rows = cursor.fetchall()
        return [outcome_from_row(row) for row in rows]

    def replace_live_calibration(
        self,
        platform_account_id: str,
        aggregates: Sequence[CalibrationAggregate],
        *,
        window_days: int,
        computed_at: datetime,
    ) -> int:
        rows = [
            calibration_row(
                aggregate,
                platform_account_id=platform_account_id,
                window_days=window_days,
                computed_at=computed_at,
            )
            for aggregate in aggregates
        ]
        with self._connect() as connection:
            with connection.transaction():
                with connection.cursor() as cursor:
                    # Advisory lock to serialize concurrent runs for the same account.
                    cursor.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        (f"setup_calibration:{platform_account_id}",),
                    )
                    cursor.execute(
                        """
                        delete from setup_calibration
                        where source = 'live' and platform_account_id = %s
                        """,
                        (platform_account_id,),
                    )
                    _insert_calibration(cursor, rows)
        return len(rows)

    def replace_backtest_calibration(
        self,
        aggregates: Sequence[CalibrationAggregate],
        *,
        reference: Mapping[str, Any],
        computed_at: datetime,
    ) -> int:
        rows = [
            calibration_row(
                aggregate,
                platform_account_id=None,
                window_days=None,
                computed_at=computed_at,
                reference=reference,
            )
            for aggregate in aggregates
        ]
        versions = sorted({aggregate.parameters_version for aggregate in aggregates})
        with self._connect() as connection:
            with connection.transaction():
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        delete from setup_calibration
                        where source = 'backtest' and parameters_version = any(%s)
                        """,
                        (versions,),
                    )
                    _insert_calibration(cursor, rows)
        return len(rows)

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class PlanOutcomeHandler:
    """Evaluate the account's open plans and refresh its live calibration."""

    def __init__(
        self,
        *,
        repository: PlanOutcomeRepository,
        now: Callable[[], datetime] | None = None,
        window_days: int = DEFAULT_CALIBRATION_WINDOW_DAYS,
    ) -> None:
        self.repository = repository
        self.now = now or (lambda: datetime.now(UTC))
        self.window_days = window_days

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        if envelope.job_name != PLAN_OUTCOMES_JOB_NAME:
            raise PlanOutcomePayloadError("Worker job is not a plan_outcomes job")
        as_of = _as_of_session(envelope.payload.get("session_date"))
        account_id = envelope.platform_account_id
        now = self.now()
        window_end = as_of or now.astimezone(MARKET_TIMEZONE).date().isoformat()
        plans = self.repository.pending_plans(account_id)
        bars_by_symbol: dict[str, SymbolBars | None] = {}
        regimes: dict[str, str | None] = {}

        def regime_lookup(session_date: str) -> str | None:
            if session_date not in regimes:
                regimes[session_date] = self.repository.regime(session_date)
            return regimes[session_date]

        records: list[OutcomeRecord] = []
        still_open: list[str] = []
        skipped: dict[str, str] = {}
        for plan in plans:
            if plan.platform_account_id != account_id:
                skipped[plan.id] = "PLAN_ACCOUNT_MISMATCH"
                continue
            if plan.symbol not in bars_by_symbol:
                bars_by_symbol[plan.symbol] = self.repository.symbol_bars(plan.symbol)
            record, reason = self._evaluate(
                plan, bars_by_symbol[plan.symbol], as_of, regime_lookup
            )
            if record is not None:
                records.append(record)
            elif reason is not None:
                skipped[plan.id] = reason
            else:
                still_open.append(plan.id)

        written = self.repository.write_outcomes(account_id, records)
        window_start = (
            date.fromisoformat(window_end) - timedelta(days=self.window_days - 1)
        ).isoformat()
        aggregates = aggregate_outcomes(
            self.repository.closed_outcomes(account_id, closed_since=window_start),
            source=LIVE_SOURCE,
            window_end=window_end,
            window_days=self.window_days,
        )
        # Replace live calibration only for current runs, not historical runs.
        if as_of is None:
            self.repository.replace_live_calibration(
                account_id,
                aggregates,
                window_days=self.window_days,
                computed_at=now,
            )
        return {
            "kind": PLAN_OUTCOMES_JOB_NAME,
            "status": "completed",
            "platform_account_id": account_id,
            "as_of_session": as_of,
            "plans_evaluated": len(plans),
            "outcomes_closed": len(records),
            "outcomes_written": written,
            "outcome_counts": _outcome_counts(record.outcome for record in records),
            "ambiguous_bars": sum(record.outcome.ambiguous_bar for record in records),
            "plans_open": len(still_open),
            "plans_skipped": dict(sorted(skipped.items())),
            "plans_skipped_by_reason": skipped_by_reason(skipped),
            "calibration_window": {
                "start": window_start,
                "end": window_end,
                "days": self.window_days,
            },
            "calibration_groups": [
                {
                    "setup_type": aggregate.setup_type,
                    "regime_at_entry": aggregate.regime_at_entry,
                    "parameters_version": aggregate.parameters_version,
                    "n": aggregate.n,
                }
                for aggregate in aggregates
            ],
        }

    def _evaluate(
        self,
        plan: TrackedPlan,
        symbol_bars: SymbolBars | None,
        as_of: str | None,
        regime_lookup: Callable[[str], str | None],
    ) -> tuple[OutcomeRecord | None, str | None]:
        levels, transitions = plan_levels(plan)
        bars: tuple[DailyBar, ...] = ()
        data_reason: str | None = None
        if symbol_bars is None:
            data_reason = MARKET_DATA_UNAVAILABLE
        elif symbol_bars.data_status in INCOMPLETE_DATA_STATUSES:
            data_reason = MARKET_DATA_INCOMPLETE
        elif not symbol_bars.bars or symbol_bars.bars[0].session_date >= (
            levels.created_session
        ):
            data_reason = SNAPSHOT_DOES_NOT_COVER_PLAN
        else:
            bars = tuple(
                bar
                for bar in symbol_bars.bars
                if as_of is None or bar.session_date <= as_of
            )
            # Check price adjustment (split/dividend) between creation and now.
            if plan.trigger_close == 0.0:
                return None, PRICE_BASIS_MISSING
            trigger_bar = next(
                (bar for bar in bars if bar.session_date == plan.trigger_session), None
            )
            if trigger_bar is None:
                return None, TRIGGER_BAR_MISSING
            # Use absolute half-cent tolerance (rounding bound for 2 decimals).
            price_diff = abs(trigger_bar.close - plan.trigger_close)
            if price_diff > PRICE_TOLERANCE + PRICE_EPSILON:
                return None, PRICE_ADJUSTMENT_CHANGED
        # Without usable bars only recorded plan events can close the plan.
        try:
            outcome = evaluate_plan_outcome(
                levels,
                bars,
                transitions=[
                    transition
                    for transition in transitions
                    if as_of is None or transition.session_date <= as_of
                ],
                regime_lookup=regime_lookup,
            )
        except ValueError as error:
            return None, str(error)
        if outcome is None:
            return None, data_reason
        return (
            OutcomeRecord(
                plan=plan,
                outcome=outcome,
                closed_at=outcome.closed_observed_at
                or session_close_at(outcome.closed_session),
                bars_snapshot_hash=(
                    symbol_bars.snapshot_hash
                    if symbol_bars is not None and bars
                    else None
                ),
            ),
            None,
        )


def plan_levels(plan: TrackedPlan) -> tuple[PlanLevels, list[RecordedTransition]]:
    """Plan levels and its later events, each placed on a market session."""

    creation = next((event for event in plan.events if event.from_state is None), None)
    created_session = max(
        plan.trigger_session,
        event_session(creation.observed_at if creation else plan.created_at),
    )
    transitions = [
        RecordedTransition(
            to_state=event.to_state,
            session_date=event_session(event.observed_at, event.reason_code),
            reason_code=event.reason_code,
            observed_at=event.observed_at,
        )
        for event in plan.events
        if event.from_state is not None
        and event.to_state in ACTIVATION_STATES | PRE_ENTRY_CLOSE_STATES
    ]
    levels = PlanLevels(
        plan_id=plan.id,
        setup_type=plan.setup_type,
        created_session=created_session,
        initial_state=creation.to_state if creation else "WAITING",
        entry_low=plan.entry_low,
        entry_high=plan.entry_high,
        invalidation_price=plan.invalidation_price,
        targets=plan.targets,
        valid_until=plan.valid_until,
        parameters_version=plan.parameters_version,
    )
    return levels, transitions


def event_session(observed_at: str, reason_code: str | None = None) -> str:
    """The latest session whose close is at or before ``observed_at``'s open.

    An event during or after a session's regular hours belongs to that
    session; one before the open belongs to the previous session. A pre-open
    check event belongs to the session of its own date when that date is a
    trading day, because the check decides the plan for that session.
    """

    local = _parse_timestamp(observed_at).astimezone(MARKET_TIMEZONE)
    day = local.date()
    if local.time() < REGULAR_OPEN:
        if reason_code in PRE_OPEN_REASON_CODES and us_equity_trading_dates(day, day):
            return day.isoformat()
        day -= timedelta(days=1)
    trading = us_equity_trading_dates(day - timedelta(days=10), day)
    return max(session for session in trading if session <= day).isoformat()


def session_close_at(session_date: str) -> str:
    day = date.fromisoformat(session_date)
    rows = static_session_rows(day, day)
    close_at = (
        rows[0][2]
        if rows
        else session_row(day, open_time=REGULAR_OPEN, close_time=REGULAR_CLOSE)[2]
    )
    return close_at.isoformat().replace("+00:00", "Z")


def calibration_row(
    aggregate: CalibrationAggregate,
    *,
    platform_account_id: str | None,
    window_days: int | None,
    computed_at: datetime,
    reference: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": calibration_id(
            aggregate.source,
            platform_account_id,
            aggregate.setup_type,
            aggregate.regime_at_entry,
            aggregate.parameters_version,
        ),
        "platform_account_id": platform_account_id,
        "source": aggregate.source,
        "setup_type": aggregate.setup_type,
        "regime_at_entry": aggregate.regime_at_entry,
        "parameters_version": aggregate.parameters_version,
        "window_days": window_days,
        "window_start": aggregate.window_start,
        "window_end": aggregate.window_end,
        "n": aggregate.n,
        "entered_n": aggregate.entered_n,
        "fill_rate": aggregate.fill_rate,
        "t1_before_stop_rate": aggregate.t1_before_stop_rate,
        "stop_rate": aggregate.stop_rate,
        "expired_unfilled_rate": aggregate.expired_unfilled_rate,
        "horizon_expiry_rate": aggregate.horizon_expiry_rate,
        "abandoned_rate": aggregate.abandoned_rate,
        "median_mfe_pct": aggregate.median_mfe_pct,
        "median_mae_pct": aggregate.median_mae_pct,
        "median_mfe_r": aggregate.median_mfe_r,
        "median_mae_r": aggregate.median_mae_r,
        "outcome_counts": dict(aggregate.outcome_counts),
        "backtest_reference": dict(reference) if reference is not None else None,
        "computed_at": computed_at,
    }


def calibration_id(
    source: CalibrationSource | str,
    platform_account_id: str | None,
    setup_type: str,
    regime: str,
    parameters_version: int,
) -> str:
    key = "|".join(
        [source, platform_account_id or "", setup_type, regime, str(parameters_version)]
    )
    return f"cal-{hashlib.sha256(key.encode()).hexdigest()[:32]}"


def outcome_from_row(row: Mapping[str, Any]) -> PlanOutcome:
    return PlanOutcome(
        plan_id=str(row["plan_id"]),
        setup_type=str(row["setup_type"]),
        regime_at_entry=str(row["regime_at_entry"]),
        entry_session=_date_text(row.get("entry_session")),
        entry_price=float(row["entry_price"]),
        exit_price=_optional_float(row.get("exit_price")),
        exit_reason=str(row["exit_reason"]),
        outcome=row["outcome"],
        mfe_pct=_optional_float(row.get("mfe_pct")),
        mae_pct=_optional_float(row.get("mae_pct")),
        mfe_r=_optional_float(row.get("mfe_r")),
        mae_r=_optional_float(row.get("mae_r")),
        sessions_held=int(row["sessions_held"]),
        ambiguous_bar=bool(row["ambiguous_bar"]),
        closed_session=str(_date_text(row["closed_session"])),
        closed_observed_at=None,
        parameters_version=int(row["parameters_version"]),
    )


def _insert_calibration(cursor: Any, rows: Sequence[dict[str, Any]]) -> None:
    for row in rows:
        values = {
            **row,
            "outcome_counts": Jsonb(row["outcome_counts"]),
            "backtest_reference": (
                Jsonb(row["backtest_reference"])
                if row["backtest_reference"] is not None
                else None
            ),
            "window_start": _optional_date(row["window_start"]),
            "window_end": _optional_date(row["window_end"]),
        }
        cursor.execute(_INSERT_CALIBRATION_SQL, values)


def _outcome_row(record: OutcomeRecord) -> dict[str, Any]:
    outcome = record.outcome
    plan = record.plan
    return {
        "plan_id": plan.id,
        "platform_account_id": plan.platform_account_id,
        "supabase_user_id": plan.supabase_user_id,
        "supabase_profile_id": plan.supabase_profile_id,
        "symbol": plan.symbol,
        "setup_type": outcome.setup_type,
        "regime_at_entry": outcome.regime_at_entry,
        "entry_session": _optional_date(outcome.entry_session),
        "entry_price": outcome.entry_price,
        "exit_price": outcome.exit_price,
        "exit_reason": outcome.exit_reason,
        "outcome": outcome.outcome,
        "mfe_pct": outcome.mfe_pct,
        "mae_pct": outcome.mae_pct,
        "mfe_r": outcome.mfe_r,
        "mae_r": outcome.mae_r,
        "sessions_held": outcome.sessions_held,
        "ambiguous_bar": outcome.ambiguous_bar,
        "closed_session": date.fromisoformat(outcome.closed_session),
        "closed_at": _parse_timestamp(record.closed_at),
        "parameters_version": outcome.parameters_version,
        "bars_snapshot_hash": record.bars_snapshot_hash,
    }


def _tracked_plan(
    row: Mapping[str, Any], events: tuple[StoredPlanEvent, ...]
) -> TrackedPlan:
    targets = row.get("targets") or []
    created_at = _text_time(row["created_at"])
    return TrackedPlan(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        supabase_user_id=row.get("supabase_user_id"),
        supabase_profile_id=row.get("supabase_profile_id"),
        symbol=str(row["symbol"]),
        setup_type=str(row["setup_type"]),
        trigger_session=str(row.get("trigger_session") or event_session(created_at)),
        trigger_close=float(row.get("trigger_close") or 0.0),
        entry_low=float(row["entry_low"]),
        entry_high=float(row["entry_high"]),
        invalidation_price=float(row["invalidation_price"]),
        targets=tuple(float(target["price"]) for target in targets),
        valid_until=str(_date_text(row["valid_until"])),
        parameters_version=int(row["parameters_version"]),
        created_at=created_at,
        events=events,
    )


def _as_of_session(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PlanOutcomePayloadError("PLAN_OUTCOMES_SESSION_DATE_INVALID")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise PlanOutcomePayloadError("PLAN_OUTCOMES_SESSION_DATE_INVALID") from error


def _outcome_counts(outcomes: Iterable[PlanOutcome]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for outcome in outcomes:
        counts[outcome.outcome] = counts.get(outcome.outcome, 0) + 1
    return dict(sorted(counts.items()))


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("PLAN_OUTCOMES_NAIVE_TIMESTAMP")
    return parsed


def _text_time(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return str(value)


def _date_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _optional_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value is not None else None


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal | int | float):
        return float(value)
    return float(str(value))
