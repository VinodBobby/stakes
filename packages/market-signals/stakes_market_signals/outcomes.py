"""Plan outcomes, excursions, and setup calibration over stored daily bars.

Every function is pure, so the worker's outcome tracker and the LEAN setup
backtest (which vendors this module) score plans with identical rules:

- Entry is the top of the entry zone, the same conservative endpoint used for
  reward/risk. A close-based activation enters at the close of its session,
  and that bar is excluded from excursions because the order of prices inside
  it is unknown. A pre-open activation (``PRE_OPEN_REASON_CODES``) observed on
  its session's ET date enters before that session trades, so its bar is
  evaluated like any later bar. The zone-top fill is optimistic when the
  session opens above the zone within the allowed gap.
- Before entry the STAKES-56 session rule (gap, invalidation, expiry, zone
  entry) is replayed over the bars; a recorded plan event wins when it is
  earlier or on the same session.
- After entry a bar that touches both the stop and the next target counts the
  stop first and is flagged ``ambiguous_bar``. A trade that reached T1 and is
  later stopped stays ``t1_hit``.
- An entered plan is held for the setup's review horizon in sessions; reaching
  it without T1 is ``expired``.
- Hit rates are published only at ``MINIMUM_CALIBRATION_SAMPLE`` closed plans,
  preferring live outcomes and falling back to the LEAN backtest prior.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Literal

from stakes_market_signals import (
    DailyBar,
    compute_daily_features,
    select_feature_inputs,
    wilder_atr,
)
from stakes_market_signals.sessions import MARKET_TIMEZONE, REGULAR_CLOSE, REGULAR_OPEN
from stakes_market_signals.setups import (
    DEFAULT_SETUP_PARAMETERS,
    PRE_OPEN_REASON_CODES,
    REGIME_NOT_CONFIGURED,
    ExitInputs,
    SetupInputs,
    SetupParameters,
    SizingInputs,
    evaluate_plan_session,
    initial_plan_state,
    propose_call,
    static_upcoming_sessions,
)

OutcomeType = Literal["t1_hit", "t2_hit", "stopped", "expired", "abandoned"]
CalibrationSource = Literal["live", "backtest"]

OUTCOME_TYPES: tuple[OutcomeType, ...] = (
    "t1_hit",
    "t2_hit",
    "stopped",
    "expired",
    "abandoned",
)
LIVE_SOURCE: CalibrationSource = "live"
BACKTEST_SOURCE: CalibrationSource = "backtest"
CALIBRATION_SOURCES: tuple[CalibrationSource, ...] = (LIVE_SOURCE, BACKTEST_SOURCE)
MINIMUM_CALIBRATION_SAMPLE = 50
DEFAULT_CALIBRATION_WINDOW_DAYS = 365
ATR_PERIOD = 14
SETUP_PARAMETERS_BY_VERSION: Mapping[int, SetupParameters] = {
    DEFAULT_SETUP_PARAMETERS.version: DEFAULT_SETUP_PARAMETERS
}
ACTIVATION_STATES = frozenset({"ARMED", "CONVERTED"})
PRE_ENTRY_CLOSE_STATES = frozenset({"GAPPED_ABANDON", "INVALIDATED", "EXPIRED"})

# Exit reasons beyond the STAKES-56 plan reason codes.
STOP_TOUCHED = "STOP_TOUCHED"
STOP_GAPPED = "STOP_GAPPED"
T1_TOUCHED = "T1_TOUCHED"
T2_TOUCHED = "T2_TOUCHED"
HORIZON_REACHED = "HORIZON_REACHED"
PARAMETERS_VERSION_UNKNOWN = "PARAMETERS_VERSION_UNKNOWN"
ATR_HISTORY_INSUFFICIENT = "ATR_HISTORY_INSUFFICIENT"

T1_BEFORE_STOP_LABEL = "T1 before stop"


@dataclass(frozen=True)
class PlanLevels:
    """The stored plan fields that decide its outcome."""

    plan_id: str
    setup_type: str
    created_session: str
    initial_state: str
    entry_low: float
    entry_high: float
    invalidation_price: float
    targets: tuple[float, ...]
    valid_until: str
    parameters_version: int


@dataclass(frozen=True)
class RecordedTransition:
    """A stored plan event, placed on the session it was observed in."""

    to_state: str
    session_date: str
    reason_code: str
    observed_at: str


@dataclass(frozen=True)
class PlanOutcome:
    plan_id: str
    setup_type: str
    regime_at_entry: str
    entry_session: str | None
    entry_price: float
    exit_price: float | None
    exit_reason: str
    outcome: OutcomeType
    mfe_pct: float | None
    mae_pct: float | None
    mfe_r: float | None
    mae_r: float | None
    sessions_held: int
    ambiguous_bar: bool
    closed_session: str
    closed_observed_at: str | None
    parameters_version: int

    @property
    def entered(self) -> bool:
        return self.entry_session is not None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CalibrationAggregate:
    source: CalibrationSource
    setup_type: str
    regime_at_entry: str
    parameters_version: int
    n: int
    entered_n: int
    fill_rate: float
    t1_before_stop_rate: float
    stop_rate: float
    expired_unfilled_rate: float
    horizon_expiry_rate: float
    abandoned_rate: float
    median_mfe_pct: float | None
    median_mae_pct: float | None
    median_mfe_r: float | None
    median_mae_r: float | None
    window_start: str | None
    window_end: str | None
    outcome_counts: Mapping[str, int] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.setup_type, self.regime_at_entry, self.parameters_version)

    def as_dict(self) -> dict[str, Any]:
        values = asdict(self)
        values["outcome_counts"] = dict(self.outcome_counts)
        return values


def setup_parameters_for(
    version: int,
    parameters_by_version: Mapping[int, SetupParameters] = SETUP_PARAMETERS_BY_VERSION,
) -> SetupParameters:
    try:
        return parameters_by_version[version]
    except KeyError as error:
        raise ValueError(PARAMETERS_VERSION_UNKNOWN) from error


def evaluate_plan_outcome(
    plan: PlanLevels,
    bars: Sequence[DailyBar],
    *,
    transitions: Sequence[RecordedTransition] = (),
    regime_lookup: Callable[[str], str | None] | None = None,
    parameters_by_version: Mapping[int, SetupParameters] = SETUP_PARAMETERS_BY_VERSION,
) -> PlanOutcome | None:
    """The plan's outcome, or ``None`` while it is still open on these bars."""

    parameters = setup_parameters_for(plan.parameters_version, parameters_by_version)
    ordered = sorted(bars, key=lambda bar: bar.session_date)
    pre_entry = _pre_entry(plan, ordered, transitions, parameters)
    if pre_entry is None:
        return None
    state, session_date, reason, observed_at = pre_entry
    if state in ACTIVATION_STATES:
        outcome = _post_entry(
            plan,
            ordered,
            session_date,
            parameters,
            entry_at_open=_enters_at_open(reason, session_date, observed_at),
        )
    else:
        outcome = PlanOutcome(
            plan_id=plan.plan_id,
            setup_type=plan.setup_type,
            regime_at_entry=REGIME_NOT_CONFIGURED,
            entry_session=None,
            entry_price=plan.entry_high,
            exit_price=None,
            exit_reason=reason,
            outcome="expired" if state == "EXPIRED" else "abandoned",
            mfe_pct=None,
            mae_pct=None,
            mfe_r=None,
            mae_r=None,
            sessions_held=0,
            ambiguous_bar=False,
            closed_session=session_date,
            closed_observed_at=observed_at,
            parameters_version=plan.parameters_version,
        )
    if outcome is None:
        return None
    regime_session = outcome.entry_session or plan.created_session
    regime = regime_lookup(regime_session) if regime_lookup is not None else None
    return replace(outcome, regime_at_entry=regime or REGIME_NOT_CONFIGURED)


def excursions(
    *,
    entry: float,
    stop: float,
    highest: float,
    lowest: float,
) -> dict[str, float]:
    """Favorable and adverse excursion from entry, as positive % and R."""

    risk = entry - stop
    if entry <= 0 or risk <= 0:
        raise ValueError("Excursions need a positive entry above the stop")
    favorable = max(0.0, highest - entry)
    adverse = max(0.0, entry - lowest)
    return {
        "mfe_pct": round(favorable / entry * 100, 4),
        "mae_pct": round(adverse / entry * 100, 4),
        "mfe_r": round(favorable / risk, 4),
        "mae_r": round(adverse / risk, 4),
    }


def aggregate_outcomes(
    outcomes: Iterable[PlanOutcome],
    *,
    source: CalibrationSource,
    window_end: str | None = None,
    window_days: int | None = None,
) -> tuple[CalibrationAggregate, ...]:
    """Rates and median excursions per (setup, regime, parameters version).

    ``n`` counts every closed plan in the window, entered or not. ``entered_n``
    counts entered plans only. ``t1_before_stop_rate`` and ``stop_rate`` are
    computed over entered plans. ``fill_rate``, ``expired_unfilled_rate``, and
    ``abandoned_rate`` are over all closed plans. Medians use entered plans only.
    With ``window_days`` the window is the ``window_days`` calendar days ending
    at ``window_end`` (inclusive).
    """

    if source not in CALIBRATION_SOURCES:
        raise ValueError(f"Unknown calibration source: {source}")
    window_start: str | None = None
    if window_days is not None:
        if window_end is None or window_days <= 0:
            raise ValueError("A rolling window needs window_end and positive days")
        window_start = (
            date.fromisoformat(window_end) - timedelta(days=window_days - 1)
        ).isoformat()
    groups: dict[tuple[str, str, int], list[PlanOutcome]] = {}
    for outcome in outcomes:
        if window_start is not None and outcome.closed_session < window_start:
            continue
        if window_end is not None and outcome.closed_session > window_end:
            continue
        key = (outcome.setup_type, outcome.regime_at_entry, outcome.parameters_version)
        groups.setdefault(key, []).append(outcome)

    aggregates: list[CalibrationAggregate] = []
    for (setup_type, regime, version), members in sorted(groups.items()):
        n = len(members)
        counts = {name: 0 for name in OUTCOME_TYPES}
        for member in members:
            counts[member.outcome] += 1
        entered = [member for member in members if member.entered]
        entered_n = len(entered)
        # Split expired into unfilled (no entry) and horizon (HORIZON_REACHED).
        expired_unfilled = sum(
            1 for member in members
            if member.outcome == "expired" and member.entry_session is None
        )
        horizon_expiry = sum(
            1 for member in members
            if member.outcome == "expired" and member.exit_reason == HORIZON_REACHED
        )
        aggregates.append(
            CalibrationAggregate(
                source=source,
                setup_type=setup_type,
                regime_at_entry=regime,
                parameters_version=version,
                n=n,
                entered_n=entered_n,
                fill_rate=_rate(entered_n, n),
                t1_before_stop_rate=_rate(
                    counts["t1_hit"] + counts["t2_hit"], entered_n
                ),
                stop_rate=_rate(counts["stopped"], entered_n),
                expired_unfilled_rate=_rate(expired_unfilled, n),
                horizon_expiry_rate=_rate(horizon_expiry, entered_n),
                abandoned_rate=_rate(counts["abandoned"], n),
                median_mfe_pct=_median(member.mfe_pct for member in entered),
                median_mae_pct=_median(member.mae_pct for member in entered),
                median_mfe_r=_median(member.mfe_r for member in entered),
                median_mae_r=_median(member.mae_r for member in entered),
                window_start=window_start
                or min(member.closed_session for member in members),
                window_end=window_end
                or max(member.closed_session for member in members),
                outcome_counts=counts,
            )
        )
    return tuple(aggregates)


def meets_minimum_sample(
    aggregate: CalibrationAggregate,
    minimum_sample: int = MINIMUM_CALIBRATION_SAMPLE,
) -> bool:
    return aggregate.entered_n >= minimum_sample


def calibration_display(aggregate: CalibrationAggregate) -> str:
    """``T1 before stop: 54%, n = 212, pullback_trend in risk_on, live outcomes``."""

    percent = math.floor(aggregate.t1_before_stop_rate * 100 + 0.5)
    return (
        f"{T1_BEFORE_STOP_LABEL}: {percent}%, n = {aggregate.entered_n}, "
        f"{aggregate.setup_type} in {aggregate.regime_at_entry}, "
        f"{aggregate.source} outcomes"
    )


def calibration_for_trade_call(
    aggregates: Iterable[CalibrationAggregate],
    *,
    setup_type: str | None,
    regime: str | None,
    parameters_version: int | None,
    minimum_sample: int | None = None,
) -> dict[str, Any] | None:
    """The hit rate a trade call may show, or status with reason when unavailable.

    Live outcomes are used once they reach the minimum sample; until then the
    LEAN backtest prior is used if it does. The two sources are never pooled.
    Returns a rate dict, or a status dict with reason code when no qualifying
    prior exists.
    """

    if setup_type is None or parameters_version is None:
        return None
    regime_key = regime or REGIME_NOT_CONFIGURED
    floor = max(minimum_sample or 0, MINIMUM_CALIBRATION_SAMPLE)
    by_source: dict[str, CalibrationAggregate] = {}
    for aggregate in aggregates:
        if aggregate.key != (setup_type, regime_key, parameters_version):
            continue
        current = by_source.get(aggregate.source)
        if current is None or aggregate.n > current.n:
            by_source[aggregate.source] = aggregate
    
    # Check live first, then backtest
    for source in CALIBRATION_SOURCES:
        aggregate = by_source.get(source)
        if aggregate is not None and meets_minimum_sample(aggregate, floor):
            return {
                "label": T1_BEFORE_STOP_LABEL,
                "rate": aggregate.t1_before_stop_rate,
                "rate_pct": math.floor(aggregate.t1_before_stop_rate * 100 + 0.5),
                "n": aggregate.entered_n,
                "source": aggregate.source,
                "setup_type": aggregate.setup_type,
                "regime": aggregate.regime_at_entry,
                "parameters_version": aggregate.parameters_version,
                "window_start": aggregate.window_start,
                "window_end": aggregate.window_end,
                "display": calibration_display(aggregate),
            }
    
    # No qualifying aggregate found; determine reason
    backtest_aggregate = by_source.get("backtest")
    if backtest_aggregate is None:
        return {
            "status": "unavailable",
            "reason": "BACKTEST_EXECUTOR_NOT_CONFIGURED",
        }
    else:
        return {
            "status": "unavailable",
            "reason": "BACKTEST_SAMPLE_BELOW_MINIMUM",
            "entered_n": backtest_aggregate.entered_n,
            "minimum_sample": floor,
        }


def propose_backtest_plan(
    plan_id: str,
    symbol: str,
    bars: Sequence[DailyBar],
    *,
    minimum_rr: float,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
) -> PlanLevels | None:
    """A plan from the live setup rules on the last bar, for the LEAN prior.

    Runs :func:`propose_call` with no policy blocks, no position, and no
    earnings source, the same path the live engine takes before verification.
    ``valid_until`` uses the same static sessions as live calls. The plan
    starts ``ARMED`` when the session close is inside the zone.
    """

    if not bars:
        return None
    window = select_feature_inputs(bars).window
    features = compute_daily_features(symbol, window)
    proposal = propose_call(
        setup_inputs=SetupInputs(
            session_date=features.session_date,
            close=features.close,
            sma_20=features.sma_20,
            sma_50=features.sma_50,
            sma_200=features.sma_200,
            atr_14=features.atr_14,
            avg_volume_20=features.avg_volume_20,
            high_52w=features.high_52w,
            bars=window,
        ),
        exit_inputs=ExitInputs(
            current_price=features.close,
            sma_20=None,
            support=None,
            relative_volume=None,
            trend_strength=None,
            missing=("backtest_has_no_position",),
            position_quantity=None,
        ),
        policy_blocks=(),
        minimum_rr=minimum_rr,
        risk_per_trade_pct=0.0,
        avoid_earnings_window=False,
        sizing=SizingInputs(),
        upcoming_sessions=static_upcoming_sessions(
            datetime.combine(
                date.fromisoformat(features.session_date),
                REGULAR_CLOSE,
                MARKET_TIMEZONE,
            )
        ),
        parameters=parameters,
        regime="risk_on",
    )
    plan = proposal.plan
    if proposal.final_call != "BUY_CALL" or plan is None:
        return None
    return PlanLevels(
        plan_id=plan_id,
        setup_type=plan.setup_type,
        created_session=features.session_date,
        initial_state=initial_plan_state(
            features.close, plan.entry_low, plan.entry_high
        ),
        entry_low=plan.entry_low,
        entry_high=plan.entry_high,
        invalidation_price=plan.invalidation_price,
        targets=tuple(float(target["price"]) for target in plan.targets),
        valid_until=plan.valid_until,
        parameters_version=plan.parameters_version,
    )


def _enters_at_open(
    reason: str, session_date: str, observed_at: str | None
) -> bool:
    """A pre-open activation enters before ``session_date`` trades.

    A pre-open event observed on another ET date (a weekend or holiday mapped
    back to the prior session) or after the open entered after that session's
    bar began, so it is scored like a close-based entry.
    """

    if reason not in PRE_OPEN_REASON_CODES or observed_at is None:
        return False
    observed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    if observed.tzinfo is None:
        raise ValueError("PLAN_OUTCOMES_NAIVE_TIMESTAMP")
    local = observed.astimezone(MARKET_TIMEZONE)
    return local.date().isoformat() == session_date and local.time() < REGULAR_OPEN


def _pre_entry(
    plan: PlanLevels,
    bars: Sequence[DailyBar],
    transitions: Sequence[RecordedTransition],
    parameters: SetupParameters,
) -> tuple[str, str, str, str | None] | None:
    """``(state, session, reason, observed_at)`` that ends the waiting phase."""

    if plan.initial_state in ACTIVATION_STATES:
        return plan.initial_state, plan.created_session, "PLAN_CREATED", None
    recorded = sorted(
        (
            transition
            for transition in transitions
            if transition.to_state in ACTIVATION_STATES | PRE_ENTRY_CLOSE_STATES
            and transition.session_date >= plan.created_session
        ),
        key=lambda transition: (transition.session_date, transition.observed_at),
    )
    first_recorded = recorded[0] if recorded else None
    replayed = _replay_waiting(plan, bars, parameters)
    if first_recorded is not None and (
        replayed is None or first_recorded.session_date <= replayed[1]
    ):
        return (
            first_recorded.to_state,
            first_recorded.session_date,
            first_recorded.reason_code,
            first_recorded.observed_at,
        )
    if replayed is None:
        return None
    return replayed[0], replayed[1], replayed[2], None


def _replay_waiting(
    plan: PlanLevels,
    bars: Sequence[DailyBar],
    parameters: SetupParameters,
) -> tuple[str, str, str] | None:
    for index, bar in enumerate(bars):
        if bar.session_date <= plan.created_session:
            continue
        atr = wilder_atr(bars[:index], ATR_PERIOD)
        if atr is None:
            raise ValueError(ATR_HISTORY_INSUFFICIENT)
        step = evaluate_plan_session(
            state="WAITING",
            session_date=bar.session_date,
            session_open=bar.open,
            session_close=bar.close,
            entry_low=plan.entry_low,
            entry_high=plan.entry_high,
            invalidation_price=plan.invalidation_price,
            valid_until=plan.valid_until,
            atr=atr,
            parameters=parameters,
        )
        if step is not None:
            state, reason = step
            return state, bar.session_date, reason
    return None


def _post_entry(
    plan: PlanLevels,
    bars: Sequence[DailyBar],
    entry_session: str,
    parameters: SetupParameters,
    *,
    entry_at_open: bool = False,
) -> PlanOutcome | None:
    entry = plan.entry_high
    stop = plan.invalidation_price
    t1 = plan.targets[0] if plan.targets else None
    t2 = plan.targets[1] if len(plan.targets) > 1 else None
    horizon = parameters.valid_sessions(plan.setup_type)  # type: ignore[arg-type]
    highest = entry
    lowest = entry
    t1_hit = False

    def close(
        bar: DailyBar,
        held: int,
        *,
        outcome: OutcomeType,
        exit_price: float,
        reason: str,
        ambiguous: bool = False,
    ) -> PlanOutcome:
        return PlanOutcome(
            plan_id=plan.plan_id,
            setup_type=plan.setup_type,
            regime_at_entry=REGIME_NOT_CONFIGURED,
            entry_session=entry_session,
            entry_price=entry,
            exit_price=round(exit_price, 6),
            exit_reason=reason,
            outcome=outcome,
            **excursions(entry=entry, stop=stop, highest=highest, lowest=lowest),
            sessions_held=held,
            ambiguous_bar=ambiguous,
            closed_session=bar.session_date,
            closed_observed_at=None,
            parameters_version=plan.parameters_version,
        )

    held = 0
    for bar in bars:
        if bar.session_date < entry_session or (
            bar.session_date == entry_session and not entry_at_open
        ):
            continue
        held += 1
        stopped_outcome: OutcomeType = "t1_hit" if t1_hit else "stopped"
        if bar.open <= stop:
            lowest = min(lowest, bar.open)
            return close(
                bar,
                held,
                outcome=stopped_outcome,
                exit_price=bar.open,
                reason=STOP_GAPPED,
            )
        next_target = t2 if t1_hit else t1
        target_touched = next_target is not None and bar.high >= next_target
        if bar.low <= stop:
            # Stop first: the bar's high never counts toward the excursion.
            lowest = min(lowest, stop)
            return close(
                bar,
                held,
                outcome=stopped_outcome,
                exit_price=stop,
                reason=STOP_TOUCHED,
                ambiguous=target_touched,
            )
        lowest = min(lowest, bar.low)
        if not t1_hit and t1 is not None and bar.high >= t1:
            t1_hit = True
            if t2 is None:
                highest = max(highest, t1)
                return close(
                    bar, held, outcome="t1_hit", exit_price=t1, reason=T1_TOUCHED
                )
        if t1_hit and t2 is not None and bar.high >= t2:
            highest = max(highest, t2)
            return close(bar, held, outcome="t2_hit", exit_price=t2, reason=T2_TOUCHED)
        highest = max(highest, bar.high)
        if held >= horizon:
            return close(
                bar,
                held,
                outcome="t1_hit" if t1_hit else "expired",
                exit_price=bar.close,
                reason=HORIZON_REACHED,
            )
    return None


def _rate(count: int, total: int) -> float:
    return round(count / total, 4) if total else 0.0


def _median(values: Iterable[float | None]) -> float | None:
    present = [value for value in values if value is not None]
    return round(statistics.median(present), 4) if present else None
