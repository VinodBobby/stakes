"""Named entry setups, structural levels, sizing, and trade-plan lifecycle rules.

Every rule is deterministic over the stored feature row and its immutable bar
snapshot, so the API (sync mode) and the worker (queued mode) derive identical
plans. Thresholds live in :class:`SetupParameters` so LEAN calibration can
replace them without touching the rules.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal

from stakes_market_signals import DailyBar, sma, wilder_atr, wilder_rsi
from stakes_market_signals.regime import (
    REGIME_NOT_CONFIGURED,
    REGIME_RISK_OFF,
    regime_effects,
)
from stakes_market_signals.sessions import MARKET_TIMEZONE, static_session_rows

SetupType = Literal["breakout_base", "pullback_trend", "reclaim"]
ProposedCall = Literal["BUY_CALL", "SELL_CALL", "NO_TRADE"]
EventCheckStatus = Literal["PASS", "BLOCKED", "NOT_CONFIGURED"]
PlanState = Literal[
    "WAITING", "ARMED", "GAPPED_ABANDON", "EXPIRED", "INVALIDATED", "CONVERTED"
]
TargetBasis = Literal["SWING_HIGH", "HIGH_52W", "MEASURED_MOVE", "R_MULTIPLE"]

SETUP_TYPES: tuple[SetupType, ...] = ("breakout_base", "pullback_trend", "reclaim")
PLAN_STATES: tuple[PlanState, ...] = (
    "WAITING",
    "ARMED",
    "GAPPED_ABANDON",
    "EXPIRED",
    "INVALIDATED",
    "CONVERTED",
)
OPEN_PLAN_STATES = frozenset({"WAITING", "ARMED"})
PLAN_TRANSITIONS: Mapping[str, frozenset[str]] = {
    "WAITING": frozenset(
        {"ARMED", "GAPPED_ABANDON", "EXPIRED", "INVALIDATED", "CONVERTED"}
    ),
    "ARMED": frozenset(
        {"WAITING", "GAPPED_ABANDON", "EXPIRED", "INVALIDATED", "CONVERTED"}
    ),
    "GAPPED_ABANDON": frozenset(),
    "EXPIRED": frozenset(),
    "INVALIDATED": frozenset(),
    "CONVERTED": frozenset(),
}

EARNINGS_CALENDAR_INPUT = "earnings_calendar"
SIZE_HINT_METHOD = "fixed_fractional_risk"

# Reason codes.
EXTENDED_FROM_SMA20 = "EXTENDED_FROM_SMA20"
GAPPED_ABOVE_ENTRY_ZONE = "GAPPED_ABOVE_ENTRY_ZONE"
REWARD_RISK_BELOW_MINIMUM = "REWARD_RISK_BELOW_MINIMUM"
INVALIDATION_NOT_BELOW_ENTRY = "INVALIDATION_NOT_BELOW_ENTRY"
EARNINGS_WITHIN_PLAN_WINDOW = "EARNINGS_WITHIN_PLAN_WINDOW"
EVENT_CHECK_NOT_CONFIGURED = "EVENT_CHECK_NOT_CONFIGURED"
TARGETS_R_MULTIPLE_ONLY = "TARGETS_R_MULTIPLE_ONLY"
INDICATOR_HISTORY_INSUFFICIENT = "INDICATOR_HISTORY_INSUFFICIENT"
PLAN_CREATED = "PLAN_CREATED"
PAPER_PREVIEW_CREATED = "PAPER_PREVIEW_CREATED"
PRICE_ENTERED_ENTRY_ZONE = "PRICE_ENTERED_ENTRY_ZONE"
PRICE_ABOVE_ENTRY_ZONE = "PRICE_ABOVE_ENTRY_ZONE"
PRICE_BELOW_ENTRY_ZONE = "PRICE_BELOW_ENTRY_ZONE"
CLOSE_BELOW_INVALIDATION = "CLOSE_BELOW_INVALIDATION"
PRE_OPEN_ENTERED_ENTRY_ZONE = "PRE_OPEN_ENTERED_ENTRY_ZONE"
PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE = "PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE"
PRE_OPEN_BELOW_INVALIDATION = "PRE_OPEN_BELOW_INVALIDATION"
PRE_OPEN_PLAN_EXPIRED = "PRE_OPEN_PLAN_EXPIRED"
# Written only by the pre-open check. When the event's ET date is a trading day,
# outcome tracking places it on that session instead of the previous one, and
# an activation observed before that session's open enters at the open.
PRE_OPEN_REASON_CODES = frozenset(
    {
        PRE_OPEN_ENTERED_ENTRY_ZONE,
        PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE,
        PRE_OPEN_BELOW_INVALIDATION,
        PRE_OPEN_PLAN_EXPIRED,
    }
)
PLAN_EXPIRED = "PLAN_EXPIRED"
TRADE_PLAN_TRANSITION_INVALID = "TRADE_PLAN_TRANSITION_INVALID"


@dataclass(frozen=True)
class SetupParameters:
    """Every setup threshold, versioned so plans record what produced them."""

    version: int = 1
    base_min_sessions: int = 15
    base_max_sessions: int = 40
    base_max_range_atr: float = 4.0
    breakout_min_relative_volume: float = 1.5
    breakout_max_atr_ratio: float = 0.85
    atr_contraction_lookback_sessions: int = 20
    breakout_entry_width_atr: float = 0.5
    breakout_invalidation_atr: float = 1.0
    pullback_proximity_atr: float = 0.5
    pullback_rsi_min: float = 40.0
    pullback_rsi_max: float = 55.0
    pullback_entry_width_atr: float = 0.3
    pullback_swing_low_sessions: int = 5
    pullback_invalidation_buffer_atr: float = 0.25
    reclaim_max_sessions: int = 3
    reclaim_entry_width_atr: float = 0.5
    extension_max_atr: float = 2.5
    gap_max_atr: float = 1.0
    swing_wing: int = 2
    breakout_valid_sessions: int = 10
    pullback_valid_sessions: int = 15
    reclaim_valid_sessions: int = 10

    def valid_sessions(self, setup_type: SetupType) -> int:
        return {
            "breakout_base": self.breakout_valid_sessions,
            "pullback_trend": self.pullback_valid_sessions,
            "reclaim": self.reclaim_valid_sessions,
        }[setup_type]


DEFAULT_SETUP_PARAMETERS = SetupParameters()


@dataclass(frozen=True)
class SetupInputs:
    """Stored feature values plus the snapshot bars ending at the session."""

    session_date: str
    close: float
    sma_20: float | None
    sma_50: float | None
    sma_200: float | None
    atr_14: float | None
    avg_volume_20: float | None
    high_52w: float | None
    bars: tuple[DailyBar, ...]

    @property
    def latest(self) -> DailyBar | None:
        if self.bars and self.bars[-1].session_date == self.session_date:
            return self.bars[-1]
        return None


@dataclass(frozen=True)
class ExitInputs:
    """Inputs for the STAKES-55 held-position exit signal, unchanged."""

    current_price: float
    sma_20: float | None
    support: float | None
    relative_volume: float | None
    trend_strength: float | None
    missing: tuple[str, ...]
    position_quantity: float | None


@dataclass(frozen=True)
class SizingInputs:
    equity: float | None = None
    cash_balance: float | None = None
    position_market_value: float | None = None
    max_single_position_pct: float | None = None
    cash_buffer_pct: float | None = None
    strategy_allocation_limit_pct: float | None = None
    strategy_remaining_budget_value: float | None = None


@dataclass(frozen=True)
class SetupMatch:
    setup_type: SetupType
    trigger: dict[str, Any]
    entry_low: float
    entry_high: float
    invalidation_price: float
    invalidation_basis: str
    measured_move: float | None = None


@dataclass(frozen=True)
class SetupEvaluation:
    setup_type: SetupType
    match: SetupMatch | None
    reason_code: str | None


@dataclass(frozen=True)
class TradePlan:
    setup_type: SetupType
    trigger: dict[str, Any]
    entry_low: float
    entry_high: float
    invalidation_price: float
    invalidation_basis: str
    targets: list[dict[str, Any]]
    risk_reward: dict[str, Any] | None
    size_hint: dict[str, Any]
    valid_until: str
    parameters_version: int

    @property
    def evidence_targets(self) -> bool:
        return any(target["basis"] != "R_MULTIPLE" for target in self.targets)


@dataclass(frozen=True)
class CallProposal:
    final_call: ProposedCall
    reason_codes: tuple[str, ...]
    plan: TradePlan | None
    event_check: dict[str, Any]
    setup_evaluations: tuple[SetupEvaluation, ...] = ()


def evaluate_setups(
    inputs: SetupInputs,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
) -> tuple[SetupEvaluation, ...]:
    """Evaluate every setup in precedence order."""

    return (
        _result("breakout_base", _breakout_base(inputs, parameters)),
        _result("pullback_trend", _pullback_trend(inputs, parameters)),
        _result("reclaim", _reclaim(inputs, parameters)),
    )


def extension_atr(inputs: SetupInputs) -> float | None:
    if inputs.sma_20 is None or not inputs.atr_14:
        return None
    return (inputs.close - inputs.sma_20) / inputs.atr_14


def is_extended(
    inputs: SetupInputs,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
) -> bool:
    extension = extension_atr(inputs)
    return extension is not None and extension > parameters.extension_max_atr


def gap_abandon_reason(
    *,
    session_open: float,
    entry_high: float,
    atr: float,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
) -> str | None:
    """Pre-open gap rule: abandon when the open clears the zone by over 1 ATR."""

    if session_open > entry_high + parameters.gap_max_atr * atr:
        return GAPPED_ABOVE_ENTRY_ZONE
    return None


def propose_call(
    *,
    setup_inputs: SetupInputs,
    exit_inputs: ExitInputs,
    policy_blocks: Sequence[str],
    minimum_rr: float,
    risk_per_trade_pct: float,
    avoid_earnings_window: bool,
    sizing: SizingInputs,
    earnings_dates: Sequence[str] | None = None,
    upcoming_sessions: Sequence[str] = (),
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
    regime: str = REGIME_NOT_CONFIGURED,
) -> CallProposal:
    """Choose BUY_CALL from a named setup, the held-position exit, or NO_TRADE.

    The regime raises the minimum reward/risk, scales the size hint, and in
    ``risk_off`` blocks every new entry; exits are unaffected.
    """

    unconfigured = event_check(
        avoid_earnings_window=avoid_earnings_window,
        earnings_dates=earnings_dates,
        start=setup_inputs.session_date,
        end=setup_inputs.session_date,
    )
    if policy_blocks:
        return CallProposal("NO_TRADE", (), None, unconfigured)
    if setup_inputs.sma_20 is None or not setup_inputs.atr_14:
        return CallProposal(
            "NO_TRADE", (INDICATOR_HISTORY_INSUFFICIENT,), None, unconfigured
        )

    evaluations = evaluate_setups(setup_inputs, parameters)
    match = next(
        (evaluation.match for evaluation in evaluations if evaluation.match), None
    )
    if match is not None:
        if is_extended(setup_inputs, parameters):
            return CallProposal(
                "NO_TRADE", (EXTENDED_FROM_SMA20,), None, unconfigured, evaluations
            )
        effects = regime_effects(regime)
        if effects.blocks_new_entries:
            return CallProposal(
                "NO_TRADE", (REGIME_RISK_OFF,), None, unconfigured, evaluations
            )
        minimum_rr = minimum_rr + effects.min_rr_increase
        valid_until = session_after(
            setup_inputs.session_date,
            parameters.valid_sessions(match.setup_type),
            upcoming_sessions,
        )
        checked = event_check(
            avoid_earnings_window=avoid_earnings_window,
            earnings_dates=earnings_dates,
            start=setup_inputs.session_date,
            end=valid_until,
        )
        plan = build_trade_plan(
            match,
            setup_inputs,
            minimum_rr=minimum_rr,
            risk_per_trade_pct=risk_per_trade_pct,
            sizing=sizing,
            valid_until=valid_until,
            parameters=parameters,
            regime=regime,
        )
        blocks: list[str] = []
        if plan.entry_high - plan.invalidation_price <= 0:
            blocks.append(INVALIDATION_NOT_BELOW_ENTRY)
        if plan.risk_reward is not None and _best_rr(plan.risk_reward) < minimum_rr:
            blocks.append(REWARD_RISK_BELOW_MINIMUM)
        if checked["status"] == "BLOCKED":
            blocks.append(EARNINGS_WITHIN_PLAN_WINDOW)
        if blocks:
            return CallProposal("NO_TRADE", tuple(blocks), None, checked, evaluations)
        return CallProposal("BUY_CALL", (), plan, checked, evaluations)

    exit_call, exit_reasons = _exit_signal(exit_inputs)
    return CallProposal(exit_call, exit_reasons, None, unconfigured, evaluations)


def build_trade_plan(
    match: SetupMatch,
    inputs: SetupInputs,
    *,
    minimum_rr: float,
    risk_per_trade_pct: float,
    sizing: SizingInputs,
    valid_until: str,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
    regime: str = REGIME_NOT_CONFIGURED,
) -> TradePlan:
    entry = round(match.entry_high, 2)
    stop = round(match.invalidation_price, 2)
    targets = structural_targets(
        entry=entry,
        stop=stop,
        bars=inputs.bars,
        high_52w=inputs.high_52w,
        measured_move=match.measured_move,
        minimum_rr=minimum_rr,
        wing=parameters.swing_wing,
    )
    return TradePlan(
        setup_type=match.setup_type,
        trigger=match.trigger,
        entry_low=round(match.entry_low, 2),
        entry_high=entry,
        invalidation_price=stop,
        invalidation_basis=match.invalidation_basis,
        targets=targets,
        risk_reward=reward_risk(entry, stop, targets),
        size_hint=size_hint(
            entry=entry,
            invalidation=stop,
            risk_per_trade_pct=risk_per_trade_pct,
            sizing=sizing,
            regime=regime,
        ),
        valid_until=valid_until,
        parameters_version=parameters.version,
    )


def structural_targets(
    *,
    entry: float,
    stop: float,
    bars: Sequence[DailyBar],
    high_52w: float | None,
    measured_move: float | None,
    minimum_rr: float,
    wing: int = 2,
) -> list[dict[str, Any]]:
    """Evidence targets above the entry, else R-multiples labeled as such."""

    candidates: list[tuple[float, TargetBasis]] = []
    resistance = _nearest_resistance(entry, bars, high_52w, wing)
    if resistance is not None:
        candidates.append(resistance)
    if measured_move is not None and measured_move > entry:
        candidates.append((measured_move, "MEASURED_MOVE"))
    candidates = sorted(candidates, key=lambda item: item[0])
    if not candidates:
        risk = entry - stop
        if risk <= 0:
            return []
        candidates = [
            (entry + risk, "R_MULTIPLE"),
            (entry + minimum_rr * risk, "R_MULTIPLE"),
        ]
    targets: list[dict[str, Any]] = []
    for index, (price, basis) in enumerate(candidates[:3]):
        rounded = round(price, 2)
        targets.append(
            {
                "label": f"T{index + 1}",
                "price": rounded,
                "basis": basis,
                "expected_gain_pct": round((rounded - entry) / entry * 100, 2),
            }
        )
    return targets


def reward_risk(
    entry: float,
    stop: float,
    targets: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Trade-plan method from the top of the entry zone; omitted without evidence."""

    evidence = [target for target in targets if target["basis"] != "R_MULTIPLE"]
    risk = entry - stop
    if not evidence or risk <= 0:
        return None

    def leg(index: int) -> tuple[float | None, float | None, float | None]:
        if index >= len(evidence):
            return None, None, None
        price = float(evidence[index]["price"])
        reward = price - entry
        return (
            round(reward, 2),
            round(reward / risk, 2),
            round(reward / entry * 100, 2),
        )

    reward_1, rr_1, upside_1 = leg(0)
    reward_2, rr_2, upside_2 = leg(1)
    return {
        "entry_price": round(entry, 2),
        "invalidation_price": round(stop, 2),
        "risk_per_share": round(risk, 2),
        "downside_pct": round(risk / entry * 100, 2),
        "reward_to_t1": reward_1,
        "rr_to_t1": rr_1,
        "upside_pct_to_t1": upside_1,
        "reward_to_t2": reward_2,
        "rr_to_t2": rr_2,
        "upside_pct_to_t2": upside_2,
    }


def size_hint(
    *,
    entry: float,
    invalidation: float,
    risk_per_trade_pct: float,
    sizing: SizingInputs,
    regime: str = REGIME_NOT_CONFIGURED,
) -> dict[str, Any]:
    """Fixed-fractional shares, then policy caps, then the regime multiplier."""

    effects = regime_effects(regime)
    regime = effects.regime
    regime_size_multiplier = effects.size_multiplier
    risk = entry - invalidation
    hint: dict[str, Any] = {
        "method": SIZE_HINT_METHOD,
        "entry_price": round(entry, 2),
        "invalidation_price": round(invalidation, 2),
        "risk_per_share": round(risk, 2),
        "risk_pct_per_share": round(risk / entry * 100, 2) if entry > 0 else None,
        "risk_per_trade_pct": risk_per_trade_pct,
        "account_equity": None,
        "risk_budget": None,
        "risk_based_shares": None,
        "caps": [],
        "applied_caps": [],
        "regime": regime,
        "regime_size_multiplier": regime_size_multiplier,
        "shares": None,
        "position_value": None,
        "position_pct_of_equity": None,
        "reason_codes": [],
    }
    equity = sizing.equity
    if equity is None or not math.isfinite(equity) or equity <= 0:
        hint["reason_codes"] = ["ACCOUNT_EQUITY_UNAVAILABLE"]
        return hint
    if risk <= 0:
        hint["reason_codes"] = [INVALIDATION_NOT_BELOW_ENTRY]
        return hint

    budget = equity * risk_per_trade_pct / 100
    shares = math.floor(budget / risk + 1e-9)
    hint["account_equity"] = round(equity, 2)
    hint["risk_budget"] = round(budget, 2)
    hint["risk_based_shares"] = shares

    caps: list[dict[str, Any]] = []
    applied: list[str] = []
    reasons: list[str] = []

    def cap(
        name: str,
        limit_pct: float | None,
        value: float | None,
        missing_code: str,
    ) -> None:
        nonlocal shares
        if value is None:
            caps.append(
                {
                    "name": name,
                    "status": "UNAVAILABLE",
                    "limit_pct": limit_pct,
                    "max_shares": None,
                    "applied": False,
                }
            )
            reasons.append(missing_code)
            return
        max_shares = max(0, math.floor(max(0.0, value) / entry + 1e-9))
        binding = max_shares < shares
        caps.append(
            {
                "name": name,
                "status": "EVALUATED",
                "limit_pct": limit_pct,
                "max_shares": max_shares,
                "applied": binding,
            }
        )
        if binding:
            shares = max_shares
            applied.append(name)

    single_pct = sizing.max_single_position_pct
    cap(
        "max_single_position_pct",
        single_pct,
        (
            equity * single_pct / 100 - (sizing.position_market_value or 0.0)
            if single_pct is not None
            else None
        ),
        "MAX_SINGLE_POSITION_UNAVAILABLE",
    )
    buffer_pct = sizing.cash_buffer_pct
    cap(
        "cash_buffer_pct",
        buffer_pct,
        (
            sizing.cash_balance - equity * buffer_pct / 100
            if sizing.cash_balance is not None and buffer_pct is not None
            else None
        ),
        "CASH_BALANCE_UNAVAILABLE",
    )
    cap(
        "strategy_allocation_limit_pct",
        sizing.strategy_allocation_limit_pct,
        sizing.strategy_remaining_budget_value,
        "STRATEGY_ALLOCATION_UNAVAILABLE",
    )

    final_shares = math.floor(shares * regime_size_multiplier + 1e-9)
    if final_shares == 0:
        reasons.append("SIZE_HINT_ZERO_SHARES")
    hint.update(
        {
            "caps": caps,
            "applied_caps": applied,
            "shares": final_shares,
            "position_value": round(final_shares * entry, 2),
            "position_pct_of_equity": round(final_shares * entry / equity * 100, 2),
            "reason_codes": reasons,
        }
    )
    return hint


def event_check(
    *,
    avoid_earnings_window: bool,
    earnings_dates: Sequence[str] | None,
    start: str,
    end: str | None,
) -> dict[str, Any]:
    """Honor ``avoid_earnings_window`` only when an earnings source exists."""

    if earnings_dates is None:
        return {
            "status": "NOT_CONFIGURED",
            "avoid_earnings_window": avoid_earnings_window,
            "source": None,
            "earnings_dates_in_window": [],
            "reason_codes": [EVENT_CHECK_NOT_CONFIGURED],
        }
    in_window = sorted(
        day for day in earnings_dates if start <= day and (end is None or day <= end)
    )
    blocked = avoid_earnings_window and bool(in_window)
    return {
        "status": "BLOCKED" if blocked else "PASS",
        "avoid_earnings_window": avoid_earnings_window,
        "source": "earnings_calendar",
        "earnings_dates_in_window": in_window,
        "reason_codes": [EARNINGS_WITHIN_PLAN_WINDOW] if blocked else [],
    }


def missing_inputs(
    event: Mapping[str, Any],
    regime_missing: Sequence[str] = (),
) -> list[str]:
    """Unavailable inputs; ``regime_missing`` comes from ``regime_missing_inputs``."""

    inputs = []
    if event["status"] == "NOT_CONFIGURED":
        inputs.append(EARNINGS_CALENDAR_INPUT)
    inputs.extend(regime_missing)
    return inputs


def session_after(
    session_date: str,
    sessions: int,
    upcoming_sessions: Sequence[str] = (),
) -> str:
    """The ``sessions``-th trading session after ``session_date``.

    Uses the supplied market calendar; weekdays are counted only when the
    calendar does not reach far enough.
    """

    later = sorted({day for day in upcoming_sessions if day > session_date})
    if len(later) >= sessions:
        return later[sessions - 1]
    current = date.fromisoformat(later[-1] if later else session_date)
    remaining = sessions - len(later)
    while remaining:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current.isoformat()


def static_upcoming_sessions(now: datetime, days: int = 45) -> tuple[str, ...]:
    """Static NYSE sessions from the market-local date of ``now``.

    Both services use these rows for plan review horizons, so sync and queued
    calls agree on ``valid_until`` even when a provider calendar differs.
    """

    local_today = now.astimezone(MARKET_TIMEZONE).date()
    return tuple(
        row[0].isoformat()
        for row in static_session_rows(local_today, local_today + timedelta(days=days))
    )


def trade_plan_id(run_id: str, session_date: str) -> str:
    return f"tp-{run_id}-{session_date.replace('-', '')}"


def initial_plan_state(
    current_price: float,
    entry_low: float,
    entry_high: float,
) -> PlanState:
    """Every plan is created with its trigger met.

    ``ARMED`` means the close is inside the entry zone. ``WAITING`` means the
    close is outside it: above the zone at creation, and above or below it
    after a later session.
    """

    return "ARMED" if entry_low <= current_price <= entry_high else "WAITING"


def require_transition(from_state: str, to_state: str) -> None:
    if to_state not in PLAN_TRANSITIONS.get(from_state, frozenset()):
        raise ValueError(TRADE_PLAN_TRANSITION_INVALID)


def evaluate_plan_session(
    *,
    state: str,
    session_date: str,
    session_open: float,
    session_close: float,
    entry_low: float,
    entry_high: float,
    invalidation_price: float,
    valid_until: str,
    atr: float,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
) -> tuple[PlanState, str] | None:
    """Next state for an open plan after one session, or ``None`` if unchanged."""

    if state not in OPEN_PLAN_STATES:
        return None
    gap = gap_abandon_reason(
        session_open=session_open,
        entry_high=entry_high,
        atr=atr,
        parameters=parameters,
    )
    if gap is not None:
        return "GAPPED_ABANDON", gap
    if session_close < invalidation_price:
        return "INVALIDATED", CLOSE_BELOW_INVALIDATION
    if session_date > valid_until:
        return "EXPIRED", PLAN_EXPIRED
    inside = entry_low <= session_close <= entry_high
    if state == "WAITING" and inside:
        return "ARMED", PRICE_ENTERED_ENTRY_ZONE
    if state == "ARMED" and session_close > entry_high:
        return "WAITING", PRICE_ABOVE_ENTRY_ZONE
    if state == "ARMED" and session_close < entry_low:
        return "WAITING", PRICE_BELOW_ENTRY_ZONE
    return None


def pre_open_transition(
    *,
    state: str,
    session_date: str,
    entry_low: float,
    entry_high: float,
    invalidation_price: float,
    valid_until: str,
    price: float | None,
    atr: float | None,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
) -> tuple[PlanState, str] | None:
    """Pre-open state change for an open plan, or ``None`` if unchanged.

    ``price`` is the latest pre-market quote standing in for the open. Rules run
    in the order of :func:`evaluate_plan_session`. Expiry needs no price; the
    gap rule needs ``atr`` and is skipped without it. An ``ARMED`` plan is not
    moved back to ``WAITING`` here because that decision is close-based.
    """

    if state not in OPEN_PLAN_STATES:
        return None
    if price is not None:
        if atr is not None and atr > 0:
            gap = gap_abandon_reason(
                session_open=price,
                entry_high=entry_high,
                atr=atr,
                parameters=parameters,
            )
            if gap is not None:
                return "GAPPED_ABANDON", PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE
        if price < invalidation_price:
            return "INVALIDATED", PRE_OPEN_BELOW_INVALIDATION
    if session_date > valid_until:
        return "EXPIRED", PRE_OPEN_PLAN_EXPIRED
    if price is not None and state == "WAITING" and entry_low <= price <= entry_high:
        return "ARMED", PRE_OPEN_ENTERED_ENTRY_ZONE
    return None


def trade_plan_record(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Row for ``trade_plans`` built from a computed trade-call payload."""

    plan_id = payload.get("plan_id")
    if not plan_id or payload.get("final_call") != "BUY_CALL":
        return None
    entry_zone = payload["entry_zone"]
    invalidation = payload["invalidation"]
    return {
        "id": plan_id,
        "platform_account_id": payload["platform_account_id"],
        "decision_run_id": payload["run_id"],
        "scan_run_id": None,
        "symbol": payload["ticker"],
        "setup_type": payload["setup_type"],
        "trigger": dict(payload["trigger"]),
        "entry_low": entry_zone["low"],
        "entry_high": entry_zone["high"],
        "invalidation_price": invalidation["price"],
        "invalidation_basis": invalidation["basis"],
        "targets": [dict(target) for target in payload["targets"]],
        "size_hint": dict(payload["size_hint"]),
        "event_check": payload["event_check"]["status"],
        "state": initial_plan_state(
            payload["current_price"], entry_zone["low"], entry_zone["high"]
        ),
        "valid_until": payload["valid_until"],
        "parameters_version": payload["trigger"]["parameters_version"],
        "created_at": payload["created_at"],
        "updated_at": payload["created_at"],
    }


def trade_plan_event(
    *,
    plan_id: str,
    platform_account_id: str,
    from_state: str | None,
    to_state: str,
    reason_code: str,
    observed_price: float | None,
    observed_at: str,
) -> dict[str, Any]:
    """Append-only event row; the ID is stable so retried writes are no-ops."""

    key = "|".join([plan_id, from_state or "", to_state, reason_code, observed_at])
    return {
        "id": f"tpe-{hashlib.sha256(key.encode()).hexdigest()[:32]}",
        "plan_id": plan_id,
        "platform_account_id": platform_account_id,
        "from_state": from_state,
        "to_state": to_state,
        "reason_code": reason_code,
        "observed_price": observed_price,
        "observed_at": observed_at,
    }


def plan_creation_event(
    record: Mapping[str, Any],
    observed_price: float | None,
) -> dict[str, Any]:
    return trade_plan_event(
        plan_id=record["id"],
        platform_account_id=record["platform_account_id"],
        from_state=None,
        to_state=record["state"],
        reason_code=PLAN_CREATED,
        observed_price=observed_price,
        observed_at=record["created_at"],
    )


def empty_call_levels() -> dict[str, Any]:
    return {
        "entry_zone": None,
        "stop_loss": None,
        "targets": [],
        "risk_reward": None,
        "setup_type": None,
        "plan_id": None,
        "trigger": None,
        "invalidation": None,
        "size_hint": None,
        "valid_until": None,
    }


def call_levels(
    final_call: str,
    proposal: CallProposal,
    *,
    current_price: float,
    support: float | None,
    run_id: str,
    session_date: str,
) -> dict[str, Any]:
    """Entry, stop, targets, and plan fields for the trade-call payload."""

    plan = proposal.plan if final_call == "BUY_CALL" else None
    levels = empty_call_levels()
    if plan is not None:
        downside = (plan.entry_high - plan.invalidation_price) / plan.entry_high
        levels.update(
            {
                "entry_zone": {
                    "low": plan.entry_low,
                    "high": plan.entry_high,
                    "trigger_condition": plan.trigger["condition"],
                },
                "stop_loss": {
                    "price": plan.invalidation_price,
                    "basis": plan.invalidation_basis,
                    "max_loss_pct_from_entry": round(downside * 100, 2),
                },
                "targets": plan.targets,
                "risk_reward": plan.risk_reward,
                "setup_type": plan.setup_type,
                "plan_id": trade_plan_id(run_id, session_date),
                "trigger": plan.trigger,
                "invalidation": {
                    "price": plan.invalidation_price,
                    "basis": plan.invalidation_basis,
                },
                "size_hint": plan.size_hint,
                "valid_until": plan.valid_until,
            }
        )
    elif final_call == "SELL_CALL":
        levels["entry_zone"] = {
            "low": round(current_price * 0.995, 2),
            "high": round(current_price * 1.0025, 2),
            "trigger_condition": (
                "Reduce or exit only while price remains below broken support "
                "with elevated volume."
            ),
        }
        if support is not None:
            exit_price = levels["entry_zone"]["low"]
            price = round(support, 2)
            levels["stop_loss"] = {
                "price": price,
                "basis": "exit invalidation: a close back above broken support",
                "max_loss_pct_from_entry": round(
                    ((price - exit_price) / exit_price) * 100, 2
                ),
            }
    return levels


def _exit_signal(inputs: ExitInputs) -> tuple[ProposedCall, tuple[str, ...]]:
    if inputs.missing:
        return "NO_TRADE", (INDICATOR_HISTORY_INSUFFICIENT,)
    current = inputs.current_price
    if (
        current < float(inputs.sma_20)  # type: ignore[arg-type]
        and current < float(inputs.support)  # type: ignore[arg-type]
        and float(inputs.relative_volume) >= 1.1  # type: ignore[arg-type]
        and float(inputs.trend_strength) < -5  # type: ignore[arg-type]
    ):
        # Long-only: an exit is only meaningful for a held position.
        if inputs.position_quantity is None:
            return "NO_TRADE", ("POSITION_DATA_UNAVAILABLE", "NO_POSITION_TO_EXIT")
        if inputs.position_quantity <= 0:
            return "NO_TRADE", ("NO_POSITION_TO_EXIT",)
        return "SELL_CALL", ()
    return "NO_TRADE", ()


def _result(
    setup_type: SetupType,
    outcome: SetupMatch | str,
) -> SetupEvaluation:
    if isinstance(outcome, SetupMatch):
        return SetupEvaluation(setup_type, outcome, None)
    return SetupEvaluation(setup_type, None, outcome)


def _trigger(
    inputs: SetupInputs,
    parameters: SetupParameters,
    *,
    condition: str,
    level: float,
    evidence: Mapping[str, float | int | str | None],
) -> dict[str, Any]:
    return {
        "condition": condition,
        "level": round(level, 2),
        "observed_close": round(inputs.close, 2),
        "session_date": inputs.session_date,
        "met": True,
        "parameters_version": parameters.version,
        "evidence": {
            name: round(value, 4) if isinstance(value, float) else value
            for name, value in evidence.items()
        },
    }


def _breakout_base(
    inputs: SetupInputs, parameters: SetupParameters
) -> SetupMatch | str:
    latest = inputs.latest
    atr = inputs.atr_14
    if latest is None or not atr or not inputs.avg_volume_20:
        return "BREAKOUT_INPUTS_UNAVAILABLE"
    prior = inputs.bars[:-1]
    if len(prior) < parameters.base_min_sessions:
        return "BASE_HISTORY_INSUFFICIENT"
    base_length = 0
    limit = parameters.base_max_range_atr * atr
    for length in range(
        parameters.base_min_sessions,
        min(parameters.base_max_sessions, len(prior)) + 1,
    ):
        window = prior[-length:]
        if max(bar.high for bar in window) - min(bar.low for bar in window) > limit:
            break
        base_length = length
    if base_length == 0:
        return "BASE_NOT_FOUND"
    base = prior[-base_length:]
    base_high = max(bar.high for bar in base)
    base_low = min(bar.low for bar in base)
    if latest.close <= base_high:
        return "BREAKOUT_CLOSE_NOT_ABOVE_BASE"
    relative_volume = latest.volume / inputs.avg_volume_20
    if relative_volume < parameters.breakout_min_relative_volume:
        return "BREAKOUT_VOLUME_INSUFFICIENT"
    lookback = parameters.atr_contraction_lookback_sessions
    earlier_atr = (
        wilder_atr(inputs.bars[:-lookback], 14) if len(inputs.bars) > lookback else None
    )
    if earlier_atr is None:
        return "ATR_CONTRACTION_HISTORY_INSUFFICIENT"
    if atr > parameters.breakout_max_atr_ratio * earlier_atr:
        return "ATR_NOT_CONTRACTED"
    midpoint = (base_high + base_low) / 2
    atr_floor = base_high - parameters.breakout_invalidation_atr * atr
    invalidation, basis = (
        (midpoint, "BASE_MIDPOINT")
        if midpoint >= atr_floor
        else (atr_floor, "BASE_HIGH_MINUS_ATR")
    )
    return SetupMatch(
        setup_type="breakout_base",
        trigger=_trigger(
            inputs,
            parameters,
            condition=(
                f"Close above the {base_length}-session base high on relative "
                f"volume of at least {parameters.breakout_min_relative_volume}x "
                "after ATR contraction."
            ),
            level=base_high,
            evidence={
                "base_sessions": base_length,
                "base_high": base_high,
                "base_low": base_low,
                "relative_volume": relative_volume,
                "atr_14": atr,
                "atr_14_earlier": earlier_atr,
            },
        ),
        entry_low=base_high,
        entry_high=base_high + parameters.breakout_entry_width_atr * atr,
        invalidation_price=invalidation,
        invalidation_basis=basis,
        measured_move=base_high + (base_high - base_low),
    )


def _pullback_trend(
    inputs: SetupInputs, parameters: SetupParameters
) -> SetupMatch | str:
    latest = inputs.latest
    atr = inputs.atr_14
    if (
        latest is None
        or not atr
        or inputs.sma_50 is None
        or inputs.sma_200 is None
        or len(inputs.bars) < 2
    ):
        return "PULLBACK_INPUTS_UNAVAILABLE"
    if not inputs.close > inputs.sma_50 > inputs.sma_200:
        return "TREND_NOT_ALIGNED"
    pullback = inputs.bars[-2]
    closes = [bar.close for bar in inputs.bars[:-1]]
    averages = [value for value in (sma(closes, 20), sma(closes, 50)) if value]
    if not any(
        abs(pullback.low - average) <= parameters.pullback_proximity_atr * atr
        for average in averages
    ):
        return "PULLBACK_NOT_AT_AVERAGE"
    rsi = wilder_rsi(closes, 14)
    if rsi is None or not (
        parameters.pullback_rsi_min <= rsi <= parameters.pullback_rsi_max
    ):
        return "PULLBACK_RSI_OUT_OF_RANGE"
    if latest.close <= pullback.high:
        return "PULLBACK_CLOSE_NOT_ABOVE_PRIOR_HIGH"
    swing = inputs.bars[-(parameters.pullback_swing_low_sessions + 1) : -1]
    swing_low = min(bar.low for bar in swing)
    return SetupMatch(
        setup_type="pullback_trend",
        trigger=_trigger(
            inputs,
            parameters,
            condition=(
                "Close above the prior session high after a pullback to the "
                "20- or 50-session average in an aligned uptrend."
            ),
            level=pullback.high,
            evidence={
                "pullback_session": pullback.session_date,
                "pullback_low": pullback.low,
                "pullback_rsi_14": rsi,
                "pullback_swing_low": swing_low,
                "sma_50": inputs.sma_50,
                "sma_200": inputs.sma_200,
            },
        ),
        entry_low=pullback.high,
        entry_high=pullback.high + parameters.pullback_entry_width_atr * atr,
        invalidation_price=swing_low
        - parameters.pullback_invalidation_buffer_atr * atr,
        invalidation_basis="PULLBACK_SWING_LOW_MINUS_ATR",
    )


def _reclaim(inputs: SetupInputs, parameters: SetupParameters) -> SetupMatch | str:
    latest = inputs.latest
    atr = inputs.atr_14
    if latest is None or not atr:
        return "RECLAIM_INPUTS_UNAVAILABLE"
    bars = inputs.bars
    for sessions_ago in range(1, parameters.reclaim_max_sessions + 1):
        index = len(bars) - 1 - sessions_ago
        if index < 1:
            break
        support = _swing_low(bars[:index], parameters.swing_wing)
        if support is None:
            continue
        if not (bars[index - 1].close >= support > bars[index].close):
            continue
        if any(bar.close > support for bar in bars[index + 1 : -1]):
            continue
        if latest.close <= support:
            continue
        breakdown_low = min(bar.low for bar in bars[index:])
        return SetupMatch(
            setup_type="reclaim",
            trigger=_trigger(
                inputs,
                parameters,
                condition=(
                    "Close back above broken support within "
                    f"{parameters.reclaim_max_sessions} sessions of the breakdown."
                ),
                level=support,
                evidence={
                    "support": support,
                    "breakdown_session": bars[index].session_date,
                    "breakdown_low": breakdown_low,
                    "sessions_below_support": sessions_ago,
                },
            ),
            entry_low=support,
            entry_high=support + parameters.reclaim_entry_width_atr * atr,
            invalidation_price=breakdown_low,
            invalidation_basis="FAILED_BREAKDOWN_LOW",
        )
    return "RECLAIM_NOT_FOUND"


def _nearest_resistance(
    entry: float,
    bars: Sequence[DailyBar],
    high_52w: float | None,
    wing: int,
) -> tuple[float, TargetBasis] | None:
    candidates: list[tuple[float, TargetBasis]] = [
        (high, "SWING_HIGH") for high in _swing_highs(bars, wing) if high > entry
    ]
    # The 52-week high only counts when an earlier session set it.
    if high_52w is not None and high_52w > entry and bars and bars[-1].high < high_52w:
        candidates.append((high_52w, "HIGH_52W"))
    if not candidates:
        return None
    return min(candidates, key=lambda item: (item[0], item[1] != "SWING_HIGH"))


def _swing_highs(bars: Sequence[DailyBar], wing: int) -> list[float]:
    highs: list[float] = []
    for index in range(wing, len(bars) - wing):
        neighbors = [*bars[index - wing : index], *bars[index + 1 : index + 1 + wing]]
        if all(bars[index].high > bar.high for bar in neighbors):
            highs.append(bars[index].high)
    return highs


def _swing_low(bars: Sequence[DailyBar], wing: int) -> float | None:
    for index in range(len(bars) - 1 - wing, wing - 1, -1):
        neighbors = [*bars[index - wing : index], *bars[index + 1 : index + 1 + wing]]
        if all(bars[index].low < bar.low for bar in neighbors):
            return bars[index].low
    return None


def _best_rr(risk_reward: Mapping[str, Any]) -> float:
    values = [
        value
        for value in (risk_reward.get("rr_to_t1"), risk_reward.get("rr_to_t2"))
        if value is not None
    ]
    return max(values) if values else 0.0
