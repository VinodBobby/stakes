"""Role records, confidence labels, and risk labels for verified trade calls.

Each analysis role reports what actually ran: status, confidence, the as-of
time of every source it read, the inputs it could not get, open questions, and
reason codes. Labels follow the trade-plan method: risk is relative to a
cohort of feature rows for the same session, and confidence is a lower,
medium, or higher label derived from named conditions, never a numeric score.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Literal

from stakes_market_signals.setups import (
    EVENT_CHECK_NOT_CONFIGURED as EVENT_CHECK_NOT_CONFIGURED_REASON,
)
from stakes_market_signals.setups import (
    REGIME_NOT_CONFIGURED,
    TARGETS_R_MULTIPLE_ONLY,
    empty_call_levels,
)

if TYPE_CHECKING:
    from stakes_market_signals.trade_call import (
        AccountInputs,
        StoredFeatureRow,
        TradeCallInputs,
        _Metrics,
    )

Role = Literal[
    "planner",
    "market_data",
    "technical",
    "risk",
    "synthesis",
    "verifier",
    "explanation",
    "tax",
]
RoleStatus = Literal["complete", "conditional", "blocked"]
ConfidenceLabel = Literal["lower", "medium", "higher"]
RiskLabel = Literal["lower", "moderate", "higher"]

MINIMUM_RISK_COHORT = 10
RISK_COHORT_INSUFFICIENT = "risk_cohort_insufficient"
RISK_COHORT_READ_FAILED = "RISK_COHORT_READ_FAILED"
# Event check statuses emitted by ``stakes_market_signals.setups.event_check``.
EVENT_CHECK_NOT_CONFIGURED = "NOT_CONFIGURED"
EVENT_CHECKED_STATUSES = frozenset({"PASS", "BLOCKED"})
R_MULTIPLE_TARGET_BASIS = "R_MULTIPLE"
INVALIDATION_BASIS_PLAN = "plan_invalidation"
INVALIDATION_BASIS_SWING_LOW = "swing_low"
ACTIONABLE_CALLS = frozenset({"BUY_CALL", "SELL_CALL"})
CALL_ACTIONS: Mapping[str, str] = {
    "BUY_CALL": "buy",
    "SELL_CALL": "exit",
    "NO_TRADE": "no-action",
    "DATA_REJECTED": "no-action",
}
# Roles whose missing inputs describe gaps in the market evidence for the call.
EVIDENCE_ROLES = frozenset(
    {"market_data", "technical", "risk", "verifier", "synthesis"}
)
# Counted by their own confidence rule rather than as a generic gap.
NON_GAP_INPUTS = frozenset({"earnings_calendar"})
# Roles that explain a call; a blocked advisory role never changes the call.
ADVISORY_ROLES = frozenset({"explanation"})

_LABEL_ORDER: Mapping[str, int] = {"lower": 0, "medium": 1, "higher": 2}
_RISK_ORDER: Mapping[str, int] = {"lower": 0, "moderate": 1, "higher": 2}
_FRESHNESS_MISSING_INPUTS: Mapping[str, str] = {
    "MARKET_SESSION_UNKNOWN": "market_session_calendar",
    "MARKET_FEATURES_STALE": "market_daily_features_current_session",
    "QUOTE_UNAVAILABLE": "latest_quote",
    "QUOTE_INVALID": "latest_quote_valid_bid_ask",
    "QUOTE_TIMESTAMP_INVALID": "latest_quote_fresh",
    "QUOTE_STALE": "latest_quote_fresh",
}


# --- Risk label -------------------------------------------------------------


@dataclass(frozen=True)
class RiskMetrics:
    """Cohort-comparable risk inputs read from one feature row."""

    symbol: str
    atr_pct: float | None
    distance_to_invalidation_pct: float | None
    dollar_volume: float | None


@dataclass(frozen=True)
class RiskAssessment:
    label: RiskLabel | None
    drivers: Mapping[str, RiskLabel]
    cohort_size: int | None
    missing_inputs: tuple[str, ...]
    event_forced: bool


def risk_metrics_from_row(
    row: StoredFeatureRow,
    *,
    invalidation_price: float | None = None,
) -> RiskMetrics:
    """Distance from the close to the long invalidation level, in percent.

    ``invalidation_price`` is the plan invalidation when the call has a plan;
    otherwise the row's swing low stands in for it.
    """

    close = row.value("close")
    level = (
        invalidation_price if invalidation_price is not None else row.value("swing_low")
    )
    distance = (
        (close - level) / close * 100
        if close is not None and close > 0 and level is not None
        else None
    )
    return RiskMetrics(
        symbol=row.symbol,
        atr_pct=row.value("atr_pct"),
        distance_to_invalidation_pct=(
            distance if distance is not None and distance >= 0 else None
        ),
        dollar_volume=row.value("avg_dollar_volume_20"),
    )


def tercile(value: float, cohort_values: Sequence[float]) -> RiskLabel:
    """Tercile of ``value`` by its mid-rank share of the cohort.

    The share counts cohort values below ``value`` plus half of those equal to
    it. Shares below one third are ``lower``, below two thirds ``moderate``,
    and from two thirds up ``higher``. Exact fractions keep the boundaries
    stable.
    """

    if not cohort_values:
        raise ValueError("RISK_COHORT_EMPTY")
    below = sum(1 for item in cohort_values if item < value)
    equal = sum(1 for item in cohort_values if item == value)
    share = Fraction(2 * below + equal, 2 * len(cohort_values))
    if share < Fraction(1, 3):
        return "lower"
    if share < Fraction(2, 3):
        return "moderate"
    return "higher"


def risk_label(
    subject: RiskMetrics,
    cohort: Sequence[RiskMetrics],
    *,
    event_inside_horizon: bool = False,
) -> RiskAssessment:
    """Highest tercile among ATR %, distance to invalidation %, and 1/dollar volume.

    The cohort excludes the subject. Fewer than ``MINIMUM_RISK_COHORT`` rows
    yields no label. A metric the subject or cohort lacks is skipped and
    reported as a missing input; a known event inside the horizon forces
    ``higher``.
    """

    peers = [item for item in cohort if item.symbol != subject.symbol]
    if len(peers) < MINIMUM_RISK_COHORT:
        return RiskAssessment(None, {}, len(peers), (RISK_COHORT_INSUFFICIENT,), False)

    drivers: dict[str, RiskLabel] = {}
    missing: list[str] = []
    dimensions = (
        ("atr_pct", subject.atr_pct, [item.atr_pct for item in peers]),
        (
            "distance_to_invalidation_pct",
            subject.distance_to_invalidation_pct,
            [item.distance_to_invalidation_pct for item in peers],
        ),
        (
            "inverse_dollar_volume",
            _inverse(subject.dollar_volume),
            [_inverse(item.dollar_volume) for item in peers],
        ),
    )
    for name, value, values in dimensions:
        available = [item for item in values if item is not None]
        if value is None:
            missing.append(name)
        elif len(available) < MINIMUM_RISK_COHORT:
            missing.append(f"{name}_cohort")
        else:
            drivers[name] = tercile(value, available)

    label: RiskLabel | None = (
        max(drivers.values(), key=lambda item: _RISK_ORDER[item]) if drivers else None
    )
    if label is not None and event_inside_horizon:
        label = "higher"
    return RiskAssessment(
        label,
        drivers,
        len(peers),
        tuple(missing),
        bool(label is not None and event_inside_horizon),
    )


def _inverse(value: float | None) -> float | None:
    return 1 / value if value is not None and value > 0 else None


# --- Confidence label -------------------------------------------------------


@dataclass(frozen=True)
class ConfidenceFacts:
    """Conditions the confidence label is derived from."""

    verification_passed: bool
    stale_data: bool
    liquidity_feed: str | None
    spread_feed: str | None
    event_check: str | None
    thin_liquidity: bool
    liquidity_unavailable: bool
    targets_r_multiple_only: bool
    unverified_assumptions: tuple[str, ...]
    gaps: tuple[str, ...]
    regime_agrees: bool | None
    mixed_signals: bool


def _setup_regime_agrees(final_call: str, regime: object) -> bool:
    """True when regime agreement is satisfied or not required for ``final_call``."""

    if final_call != "BUY_CALL":
        return True
    if regime in (None, REGIME_NOT_CONFIGURED):
        return False
    return regime == "risk_on"


def confidence_label(facts: ConfidenceFacts) -> tuple[ConfidenceLabel, list[str]]:
    """Return the label and the reason codes that produced it.

    ``lower``: stale data, an unconfigured event check, thin or unavailable
    liquidity, targets that are only R multiples, unverified data or
    assumptions, or more than one gap. ``medium``: one gap, mixed signals, or a
    liquidity or spread check on non-consolidated (for example IEX) data.
    ``higher``: fresh consolidated data, setup and regime agree, no gaps.
    A ``lower`` label also lists the medium conditions that apply.
    """

    lower: list[str] = []
    if facts.stale_data:
        lower.append("CONFIDENCE_STALE_DATA")
    if facts.event_check == EVENT_CHECK_NOT_CONFIGURED:
        lower.append("CONFIDENCE_EVENT_CHECK_NOT_CONFIGURED")
    if facts.thin_liquidity:
        lower.append("CONFIDENCE_THIN_LIQUIDITY")
    if facts.liquidity_unavailable:
        lower.append("CONFIDENCE_LIQUIDITY_DATA_UNAVAILABLE")
    if facts.targets_r_multiple_only:
        lower.append("CONFIDENCE_TARGETS_R_MULTIPLE_ONLY")
    if not facts.verification_passed:
        lower.append("CONFIDENCE_UNVERIFIED_DATA")
    if facts.unverified_assumptions:
        lower.append("CONFIDENCE_UNVERIFIED_ASSUMPTIONS")
    if len(facts.gaps) > 1:
        lower.append("CONFIDENCE_INCOMPLETE_DATA")
    medium: list[str] = []
    if len(facts.gaps) == 1:
        medium.append("CONFIDENCE_ONE_GAP")
    if facts.mixed_signals or facts.regime_agrees is False:
        medium.append("CONFIDENCE_MIXED_SIGNALS")
    if facts.liquidity_feed == "iex":
        medium.append("CONFIDENCE_IEX_DERIVED_LIQUIDITY")
    if facts.spread_feed == "iex":
        medium.append("CONFIDENCE_IEX_DERIVED_SPREAD")
    if facts.liquidity_feed not in {"sip", "iex"} or facts.spread_feed not in {
        "sip",
        "iex",
    }:
        medium.append("CONFIDENCE_FEED_NOT_CONSOLIDATED")
    if facts.regime_agrees is None and "market_regime" not in facts.gaps:
        medium.append("CONFIDENCE_REGIME_UNCHECKED")
    if lower:
        return "lower", [*lower, *medium]
    if medium:
        return "medium", medium
    return "higher", ["CONFIDENCE_ALL_CHECKS_AGREE"]


def role_confidence(
    status: RoleStatus,
    missing_inputs: Sequence[str],
    *,
    cap: ConfidenceLabel = "higher",
) -> ConfidenceLabel:
    if status == "blocked" or len(missing_inputs) > 1:
        base: ConfidenceLabel = "lower"
    elif status == "conditional" or missing_inputs:
        base = "medium"
    else:
        base = "higher"
    return min(base, cap, key=lambda item: _LABEL_ORDER[item])


# --- Role records -----------------------------------------------------------


@dataclass(frozen=True)
class RoleRecordInputs:
    """What the engine actually computed, as reported by each role."""

    inputs: TradeCallInputs
    now_iso: str
    metrics: _Metrics | None
    freshness_codes: tuple[str, ...]
    reproducibility_codes: tuple[str, ...]
    trace_issues: tuple[str, ...]
    forced_codes: tuple[str, ...]
    policy_blocks: tuple[str, ...]
    missing_indicators: tuple[str, ...]
    technical_call: str
    technical_reasons: tuple[str, ...]
    final_call: str
    verification_status: str
    liquidity_threshold: float | None
    liquidity_basis: str | None
    reproducibility_issues: tuple[str, ...] = ()
    rejection_reason: str = "MARKET_FEATURES_UNAVAILABLE"
    rejection_issue: str | None = None


@dataclass(frozen=True)
class RoleOutputs:
    agent_outputs: list[dict[str, Any]]
    confidence_label: ConfidenceLabel
    risk_label: RiskLabel | None
    ranking_columns: dict[str, Any]


@dataclass(frozen=True)
class EventView:
    """The engine's event check; ``status`` is ``None`` when no check ran."""

    status: str | None
    dates_in_window: tuple[str, ...]

    @property
    def inside_horizon(self) -> bool:
        return bool(self.dates_in_window)

    @property
    def flag(self) -> bool | None:
        if self.inside_horizon:
            return True
        return False if self.status in EVENT_CHECKED_STATUSES else None


def event_view(payload: Mapping[str, Any]) -> EventView:
    value = payload.get("event_check")
    if not isinstance(value, Mapping) or not isinstance(value.get("status"), str):
        return EventView(None, ())
    dates = value.get("earnings_dates_in_window") or ()
    return EventView(str(value["status"]), tuple(str(day) for day in dates))


def confidence_cap_reasons(payload: Mapping[str, Any]) -> list[str]:
    """Reasons that hold the confidence label at ``lower``."""

    reasons: list[str] = []
    if (
        payload.get("final_call") == "BUY_CALL"
        and event_view(payload).status == EVENT_CHECK_NOT_CONFIGURED
    ):
        reasons.append(EVENT_CHECK_NOT_CONFIGURED_REASON)
    if _targets_r_multiple_only(payload):
        reasons.append(TARGETS_R_MULTIPLE_ONLY)
    return reasons


def confidence_notes(inputs: TradeCallInputs, verification_status: str) -> list[str]:
    notes: list[str] = []
    if inputs.demo_label:
        notes.append(
            f"{inputs.demo_label}: fixture bars and quote, not live market data."
        )
    if verification_status != "PASS":
        return notes
    row = inputs.feature_row
    quote = inputs.quote
    liquidity = row is not None and row.feed == "iex"
    spread = quote is not None and quote.feed == "iex"
    if liquidity and spread:
        notes.append(
            "Liquidity and spread checks are IEX-derived, so confidence is capped "
            "at medium."
        )
    elif liquidity:
        notes.append(
            "The liquidity check is IEX-derived (feature row feed iex), so "
            "confidence is capped at medium."
        )
    elif spread:
        notes.append(
            "The spread check is IEX-derived (latest quote feed iex), so "
            "confidence is capped at medium."
        )
    return notes


def build_role_outputs(
    facts: RoleRecordInputs,
    payload: Mapping[str, Any],
) -> RoleOutputs:
    """Build role records, labels, and ranking columns for an assembled payload.

    ``payload`` is read for the setup stage's ``event_check``, ``setup_type``,
    ``trigger``, ``targets``, and ``regime``; each may be absent.
    """

    inputs = facts.inputs
    row = inputs.feature_row
    event = event_view(payload)
    assessment = _risk_assessment(inputs, event, payload)

    planner = _planner(facts)
    market_data = _market_data(facts)
    technical = _technical(facts, payload, market_data)
    risk = _risk(facts, assessment, event)
    verifier = _verifier(facts, payload)
    evidence = [market_data, technical, risk, verifier]
    synthesis_missing = (
        ["market_regime"]
        if payload.get("regime") in (None, REGIME_NOT_CONFIGURED)
        else [
            name
            for name in payload.get("missing_inputs") or ()
            if str(name).startswith("market_regime.")
        ]
    )
    gaps = _unique(
        name
        for record in evidence
        for name in record["missing_inputs"]
        if name not in NON_GAP_INPUTS
    )
    label, label_codes = confidence_label(
        ConfidenceFacts(
            verification_passed=facts.verification_status == "PASS",
            stale_data=any(
                code not in {"QUOTE_UNAVAILABLE", "QUOTE_INVALID"}
                for code in facts.freshness_codes
            ),
            liquidity_feed=row.feed if row is not None else None,
            spread_feed=inputs.quote.feed if inputs.quote is not None else None,
            # The earnings rule caps entries only; other calls report it.
            event_check=event.status if facts.final_call == "BUY_CALL" else None,
            thin_liquidity=any(
                code in facts.policy_blocks
                for code in ("LIQUIDITY_BELOW_MINIMUM", "SPREAD_EXCEEDS_LIMIT")
            ),
            liquidity_unavailable="LIQUIDITY_DATA_UNAVAILABLE" in facts.policy_blocks,
            targets_r_multiple_only=_targets_r_multiple_only(payload),
            unverified_assumptions=_unverified_assumptions(facts),
            gaps=tuple(_unique([*gaps, *synthesis_missing])),
            regime_agrees=_setup_regime_agrees(
                facts.final_call, payload.get("regime")
            ),
            mixed_signals=any(record["open_questions"] for record in evidence),
        )
    )
    synthesis = _synthesis(
        facts,
        evidence,
        label,
        label_codes,
        assessment.label,
        synthesis_missing,
        regime=payload.get("regime"),
        regime_agrees=_setup_regime_agrees(facts.final_call, payload.get("regime")),
    )
    records = [planner, market_data, technical, risk, synthesis, verifier]
    records.append(_explanation(facts, payload, label))
    if facts.final_call == "SELL_CALL":
        records.append(_tax(facts))
    return RoleOutputs(
        agent_outputs=records,
        confidence_label=label,
        risk_label=assessment.label,
        ranking_columns=_ranking_columns(inputs, payload, assessment, event),
    )


def attach_role_outputs(payload: dict[str, Any], facts: RoleRecordInputs) -> None:
    """Add role records, labels, and ranking columns, then apply blocked roles.

    This is the one place that decides confidence: ``confidence_cap`` records
    the reasons that held the label at ``lower`` and carries no score.
    """

    cap_reasons = confidence_cap_reasons(payload)
    payload["confidence_cap"] = (
        {"label": "lower", "max_score": None, "reason_codes": cap_reasons}
        if cap_reasons
        else None
    )
    if cap_reasons:
        payload["contrary_thesis"] = [
            *payload["contrary_thesis"],
            "Confidence is capped at lower: " + ", ".join(cap_reasons) + ".",
        ]
    outputs = build_role_outputs(facts, payload)
    payload["confidence_label"] = outputs.confidence_label
    payload["risk_label"] = outputs.risk_label
    payload["ranking_columns"] = outputs.ranking_columns
    payload["agent_outputs"] = outputs.agent_outputs
    enforce_blocked_roles(payload)


def enforce_blocked_roles(payload: dict[str, Any]) -> None:
    """A blocked role forces a non-actionable call carrying its reason codes."""

    blocked = [
        record
        for record in payload["agent_outputs"]
        if record["status"] == "blocked" and record["role"] not in ADVISORY_ROLES
    ]
    if not blocked:
        return
    codes = payload["verification"]["blocked_reason_codes"]
    for record in blocked:
        for code in record["reason_codes"]:
            if code not in codes:
                codes.append(code)
    if payload["final_call"] not in ACTIONABLE_CALLS:
        return
    vetoed = payload["final_call"]
    payload.update(empty_call_levels())
    payload.update(
        final_call="NO_TRADE",
        direction=None,
        trade_thesis=[],
        contrary_thesis=[f"Blocked by {code}." for code in codes],
        confidence_cap=None,
    )
    columns = payload.get("ranking_columns")
    if isinstance(columns, dict):
        columns.update(
            setup_type=None,
            reward_risk_t1=None,
            distance_to_invalidation_pct=None,
            distance_to_invalidation_basis=None,
        )
    blocked_roles = ", ".join(record["role"] for record in blocked)
    for action in payload["prompt_actions"]:
        action["enabled"] = False
        action["reason_codes"] = ["VERIFIED_ACTIONABLE_CALL_REQUIRED"]
    for record in payload["agent_outputs"]:
        if record["role"] == "synthesis":
            record["summary"] = (
                f"Final call NO_TRADE: blocked roles {blocked_roles} override the "
                f"{vetoed} proposal."
            )
            for proposed in record["proposed_actions"]:
                proposed["action"] = "no-action"
            record["reason_codes"] = _unique(
                [
                    "FINAL_NO_TRADE",
                    *(
                        code
                        for code in record["reason_codes"]
                        if not code.startswith("FINAL_")
                    ),
                ]
            )


def _risk_assessment(
    inputs: TradeCallInputs,
    event: EventView,
    payload: Mapping[str, Any],
) -> RiskAssessment:
    row = inputs.feature_row
    if row is None:
        return RiskAssessment(None, {}, 0, ("market_daily_features",), False)
    # Compare like with like: use swing low for both subject and cohort.
    # The ranking column uses the plan invalidation separately.
    if inputs.cohort is None:
        # A cohort read failure yields a null label with a distinct missing input.
        return RiskAssessment(None, {}, None, ("risk_cohort",), False)
    return risk_label(
        risk_metrics_from_row(row),
        [risk_metrics_from_row(item) for item in inputs.cohort],
        event_inside_horizon=event.inside_horizon,
    )


def _planner(facts: RoleRecordInputs) -> dict[str, Any]:
    inputs = facts.inputs
    parameters = inputs.parameters
    data_as_of = _asset_as_of(inputs.account)
    data_as_of["trade_call_request"] = facts.now_iso
    missing = [] if "alpaca_asset_validation" in data_as_of else ["asset_validation"]
    status: RoleStatus = "conditional" if missing else "complete"
    approval = "required" if parameters.require_human_approval else "not required"
    return _record(
        "planner",
        status,
        role_confidence(status, missing),
        data_as_of,
        (
            f"Planned a {parameters.timeframe} {parameters.strategy_type} review of "
            f"{parameters.ticker} with minimum reward/risk {parameters.minimum_rr}, "
            f"risk per trade {parameters.risk_per_trade_pct}%, and maximum spread "
            f"{parameters.max_spread_pct}%; human approval {approval}."
        ),
        missing_inputs=missing,
        reason_codes=[
            f"PLAN_{parameters.timeframe.upper()}_{parameters.strategy_type.upper()}"
        ],
    )


def _market_data(facts: RoleRecordInputs) -> dict[str, Any]:
    inputs = facts.inputs
    row = inputs.feature_row
    ticker = inputs.parameters.ticker
    if row is None:
        return _unavailable(
            facts,
            "market_data",
            f"No stored market_daily_features row exists for {ticker}, so no "
            "quote was requested.",
        )

    missing = _unique(
        _FRESHNESS_MISSING_INPUTS.get(code, "market_daily_features_fresh")
        for code in facts.freshness_codes
    )
    status: RoleStatus = "blocked" if missing else "complete"
    quote = inputs.quote
    quote_text = (
        f"the {quote.feed.upper()} quote at "
        f"{_normalized(quote.timestamp) or quote.timestamp}"
        if quote is not None
        else "no quote" + (f" ({inputs.quote_error})" if inputs.quote_error else "")
    )
    outcome = (
        "freshness checks failed: " + ", ".join(facts.freshness_codes)
        if facts.freshness_codes
        else "freshness checks passed"
    )
    reason_codes = (
        list(facts.freshness_codes)
        if status == "blocked"
        else [
            f"MARKET_DATA_FEED_{row.feed.upper()}",
            *(["DEMO_FIXTURE_DATA"] if inputs.demo_label else []),
        ]
    )
    return _record(
        "market_data",
        status,
        role_confidence(status, missing, cap=_feed_cap(inputs)),
        {**_features_as_of(row), **_quote_as_of(inputs)},
        (
            f"Read the {row.feed.upper()} feature row for session {row.session_date} "
            f"(data_status {row.data_status}) and {quote_text}; {outcome}."
        ),
        missing_inputs=missing,
        reason_codes=reason_codes,
    )


def _technical(
    facts: RoleRecordInputs,
    payload: Mapping[str, Any],
    market_data: Mapping[str, Any],
) -> dict[str, Any]:
    inputs = facts.inputs
    row = inputs.feature_row
    metrics = facts.metrics
    ticker = inputs.parameters.ticker
    if row is None or metrics is None:
        return _unavailable(
            facts,
            "technical",
            f"No indicators were read for {ticker} because its feature row is missing.",
        )

    data_as_of = _features_as_of(row)
    setup_inputs_missing = [
        name for name in ("sma_20", "atr_14") if not row.value(name)
    ]
    if setup_inputs_missing:
        unavailable = _unique([*setup_inputs_missing, *facts.missing_indicators])
        return _record(
            "technical",
            "blocked",
            "lower",
            data_as_of,
            (
                f"Indicators {', '.join(unavailable)} are unavailable for session "
                f"{row.session_date}, so no setup was evaluated."
            ),
            missing_inputs=unavailable,
            reason_codes=["INDICATOR_HISTORY_INSUFFICIENT"],
        )
    exit_skipped = (
        list(facts.missing_indicators)
        if facts.technical_call == "NO_TRADE"
        and "INDICATOR_HISTORY_INSUFFICIENT" in facts.technical_reasons
        else []
    )

    missing: list[str] = []
    open_questions: list[str] = []
    if "POSITION_DATA_UNAVAILABLE" in facts.technical_reasons:
        missing.append("account_position")
    elif inputs.account.position_as_of:
        position_as_of = _normalized(inputs.account.position_as_of)
        if position_as_of:
            data_as_of["account_position"] = position_as_of
    if market_data["status"] == "blocked" or facts.reproducibility_codes:
        open_questions.append(
            "Indicators come from inputs the market-data role or verifier "
            "rejected; the setup holds only if those inputs are corrected."
        )
    status: RoleStatus = (
        "blocked"
        if missing
        else "conditional"
        if open_questions or exit_skipped
        else "complete"
    )
    setup_type = payload.get("setup_type")
    reason_codes = (
        list(facts.technical_reasons)
        if missing
        else [
            f"TECHNICAL_{facts.technical_call}",
            *facts.technical_reasons,
            *([f"SETUP_{str(setup_type).upper()}"] if setup_type else []),
        ]
    )
    action = "no-action" if missing else CALL_ACTIONS[facts.technical_call]
    return _record(
        "technical",
        status,
        role_confidence(status, missing, cap=_feed_cap(inputs)),
        data_as_of,
        (
            f"Close {_display(metrics.current_price)} vs SMA 20 "
            f"{_display(metrics.sma_20)}, support {_display(metrics.support)} "
            f"({metrics.support_basis}), resistance {_display(metrics.resistance)} "
            f"({metrics.resistance_basis}), relative volume "
            f"{_display(metrics.relative_volume)}x, 20-session return "
            f"{_display(metrics.trend_strength)}%: the setup evaluates to "
            f"{facts.technical_call}"
            + (
                "; setups evaluated with no match; exit check skipped: "
                + ", ".join(exit_skipped)
                + " unavailable."
                if exit_skipped
                else "."
            )
        ),
        proposed_actions=[_action("technical", 1, action, ticker)],
        missing_inputs=[*missing, *exit_skipped],
        open_questions=open_questions,
        reason_codes=reason_codes,
    )


def _risk(
    facts: RoleRecordInputs,
    assessment: RiskAssessment,
    event: EventView,
) -> dict[str, Any]:
    inputs = facts.inputs
    row = inputs.feature_row
    metrics = facts.metrics
    ticker = inputs.parameters.ticker
    if row is None or metrics is None:
        return _unavailable(
            facts,
            "risk",
            f"No risk checks ran for {ticker} because its feature row is missing.",
        )

    parameters = inputs.parameters
    quote_usable = inputs.quote is not None and not any(
        code in facts.freshness_codes for code in ("QUOTE_UNAVAILABLE", "QUOTE_INVALID")
    )
    required_missing: list[str] = []
    blocking_codes: list[str] = []
    if not quote_usable:
        required_missing.append("latest_quote")
        blocking_codes.extend(
            code
            for code in facts.freshness_codes
            if code in {"QUOTE_UNAVAILABLE", "QUOTE_INVALID"}
        )
    if metrics.avg_dollar_volume_20 is None:
        required_missing.append("avg_dollar_volume_20")
        blocking_codes.append("LIQUIDITY_DATA_UNAVAILABLE")

    label_missing = list(assessment.missing_inputs)
    event_codes: list[str] = []
    if "risk_cohort" in label_missing:
        event_codes.append(RISK_COHORT_READ_FAILED)
    if event.status is None:
        label_missing.append("earnings_calendar")
        event_codes.append("EVENT_CHECK_NOT_RUN")
    elif event.status == EVENT_CHECK_NOT_CONFIGURED:
        label_missing.append("earnings_calendar")
        event_codes.append(EVENT_CHECK_NOT_CONFIGURED_REASON)
    if event.inside_horizon:
        event_codes.append("RISK_EVENT_INSIDE_HORIZON")

    missing = _unique([*required_missing, *label_missing])
    open_questions: list[str] = []
    technical_action = CALL_ACTIONS[facts.technical_call]
    if facts.policy_blocks and technical_action != "no-action":
        open_questions.append(
            f"The technical setup proposes {facts.technical_call}, but risk rules "
            f"block it: {', '.join(facts.policy_blocks)}."
        )
    if required_missing:
        status: RoleStatus = "blocked"
        reason_codes = blocking_codes
    else:
        status = "conditional" if label_missing else "complete"
        reason_codes = [
            *facts.policy_blocks,
            f"LIQUIDITY_FEED_{row.feed.upper()}",
            *(
                f"RISK_{name.upper()}_{level.upper()}"
                for name, level in assessment.drivers.items()
            ),
            *event_codes,
            *(
                [f"RISK_LABEL_{assessment.label.upper()}"]
                if assessment.label is not None
                else []
            ),
        ]
    action = (
        "no-action" if required_missing or facts.policy_blocks else technical_action
    )
    data_as_of = {**_features_as_of(row), **_quote_as_of(inputs)}
    cohort_as_of = _cohort_as_of(inputs.cohort or (), row)
    if cohort_as_of:
        data_as_of[f"market_daily_features_cohort_{row.feed}"] = cohort_as_of

    spread = (
        f"spread {metrics.spread_pct}% vs limit {parameters.max_spread_pct}%"
        if quote_usable and metrics.spread_pct is not None
        else "spread not checked without a usable quote"
    )
    liquidity = (
        f"20-session dollar volume {metrics.avg_dollar_volume_20:,.0f} "
        f"({row.feed.upper()}-derived) vs minimum {facts.liquidity_threshold:,.0f} "
        f"({facts.liquidity_basis})"
        if metrics.avg_dollar_volume_20 is not None
        and facts.liquidity_threshold is not None
        else "dollar volume unavailable"
    )
    policy = (
        "blocked by " + ", ".join(facts.policy_blocks)
        if facts.policy_blocks
        else "passed account policy"
    )
    if assessment.label is not None:
        size = assessment.cohort_size
        label_text = f"risk label {assessment.label} against {size} cohort rows"
    elif "risk_cohort" in assessment.missing_inputs:
        label_text = "no risk label (cohort read failed)"
    else:
        label_text = f"no risk label ({assessment.cohort_size} cohort rows)"
    return _record(
        "risk",
        status,
        role_confidence(status, missing, cap=_feed_cap(inputs)),
        data_as_of,
        f"Checked {spread} and {liquidity}; {policy}; {label_text}.",
        proposed_actions=[
            _action("risk", 1, action, ticker, depends_on=["technical-1"])
        ],
        missing_inputs=missing,
        open_questions=open_questions,
        reason_codes=reason_codes,
    )


def _verifier(facts: RoleRecordInputs, payload: Mapping[str, Any]) -> dict[str, Any]:
    inputs = facts.inputs
    row = inputs.feature_row
    verification = payload["verification"]
    if row is None:
        return _unavailable(
            facts,
            "verifier",
            f"No stored features for {inputs.parameters.ticker}; no checks ran.",
        )

    missing: list[str] = []
    blocking: list[str] = []
    if "INPUT_SNAPSHOT_MISSING" in facts.reproducibility_codes:
        missing.append("market_input_snapshots")
        blocking.append("INPUT_SNAPSHOT_MISSING")
    if any(issue.startswith("Provider request IDs") for issue in facts.trace_issues):
        missing.append("provider_request_ids")
    if any(
        not issue.startswith("Provider request IDs") for issue in facts.trace_issues
    ):
        missing.append("source_records")
    if facts.trace_issues:
        blocking.append("SOURCE_TRACE_MISSING")
    status: RoleStatus = "blocked" if missing else "complete"
    passed = facts.verification_status == "PASS"
    reason_codes = (
        blocking
        if status == "blocked"
        else [
            f"VERIFICATION_{facts.verification_status}",
            *facts.freshness_codes,
            *facts.reproducibility_codes,
            *facts.forced_codes,
        ]
    )
    data_as_of = {
        **_features_as_of(row),
        **_quote_as_of(inputs),
        **_asset_as_of(inputs.account),
        "stakes_trade_call_engine": facts.now_iso,
    }
    return _record(
        "verifier",
        status,
        "lower" if not passed or status == "blocked" else _feed_cap(inputs),
        data_as_of,
        "Checks run: " + "; ".join(_verifier_checks(facts, verification)) + ".",
        missing_inputs=missing,
        reason_codes=reason_codes,
    )


def _verifier_checks(
    facts: RoleRecordInputs, verification: Mapping[str, Any]
) -> list[str]:
    """One phrase per check, stating whether it ran and what it found."""

    inputs = facts.inputs
    row = inputs.feature_row
    codes = set(facts.freshness_codes)
    expected = inputs.session.expected_session_date
    session_failed = bool(codes & {"MARKET_FEATURES_STALE", "MARKET_SESSION_UNKNOWN"})
    checks = [
        f"feature session {row.session_date if row else 'n/a'} against latest "
        f"completed session {expected or 'unknown'} "
        f"{'FAIL' if session_failed else 'PASS'}",
        f"feature row data_status {row.data_status if row else 'n/a'} "
        f"{'PASS' if row is not None and row.data_status == 'fresh' else 'FAIL'}",
    ]
    if "QUOTE_UNAVAILABLE" in codes:
        checks.append("quote age skipped: no quote")
    elif "QUOTE_INVALID" in codes:
        checks.append("quote age skipped: invalid bid/ask")
    elif "QUOTE_TIMESTAMP_INVALID" in codes:
        checks.append("quote age FAIL: invalid timestamp")
    else:
        checks.append(f"quote age {'FAIL' if 'QUOTE_STALE' in codes else 'PASS'}")

    issues = facts.reproducibility_issues
    precheck = [issue for issue in issues if not issue.startswith("Recomputed ")]
    if "INPUT_SNAPSHOT_MISSING" in facts.reproducibility_codes:
        checks.append("recompute skipped: input snapshot missing")
    elif precheck:
        checks.append(f"recompute skipped: {precheck[0].rstrip('.')}")
    elif issues:
        checks.append(
            f"recompute from stored snapshots FAIL ({len(issues)} mismatch"
            f"{'' if len(issues) == 1 else 'es'})"
        )
    else:
        checks.append("recompute from stored snapshots PASS")

    trace = len(facts.trace_issues)
    checks.append(
        f"source trace FAIL ({trace} issue{'' if trace == 1 else 's'})"
        if trace
        else "source trace PASS"
    )
    checks.append(f"risk rules {verification['risk_rules']}")
    if facts.forced_codes:
        checks.append("transient source failures " + ", ".join(facts.forced_codes))
    return checks


def _unavailable(facts: RoleRecordInputs, role: Role, summary: str) -> dict[str, Any]:
    """Blocked record for a role that read no market input."""

    if facts.rejection_issue is not None:
        summary = f"No market inputs were read: {facts.rejection_issue}"
    return _record(
        role,
        "blocked",
        "lower",
        {},
        summary,
        missing_inputs=["market_daily_features"],
        reason_codes=[facts.rejection_reason],
    )


def _synthesis_regime_text(
    final_call: str, regime: object, missing: Sequence[str], *, agrees: bool
) -> str:
    if "market_regime" in missing:
        return "market regime agreement was not checked: no regime input"
    if final_call != "BUY_CALL":
        return (
            f"market regime input {regime}; regime agreement is not evaluated "
            f"for {final_call}"
        )
    if agrees:
        return f"market regime input {regime}; setup and regime agree"
    return f"market regime input {regime}; setup and regime do not agree"


def _synthesis(
    facts: RoleRecordInputs,
    evidence: Sequence[Mapping[str, Any]],
    label: ConfidenceLabel,
    label_codes: Sequence[str],
    risk: RiskLabel | None,
    missing: Sequence[str],
    *,
    regime: object = None,
    regime_agrees: bool = True,
) -> dict[str, Any]:
    ticker = facts.inputs.parameters.ticker
    regime_text = _synthesis_regime_text(
        facts.final_call, regime, missing, agrees=regime_agrees
    )
    conflicts = [
        f"{record['role']}: {question}"
        for record in evidence
        for question in record["open_questions"]
    ]
    depends_on = [
        proposed["id"]
        for record in evidence
        if record["role"] in {"technical", "risk"}
        for proposed in record["proposed_actions"]
    ]
    blocked_roles = [
        record["role"] for record in evidence if record["status"] == "blocked"
    ]
    basis = (
        "blocked roles " + ", ".join(blocked_roles)
        if blocked_roles
        else f"technical {facts.technical_call} and risk review"
    )
    return _record(
        "synthesis",
        "conditional" if missing else "complete",
        label,
        {
            **_features_as_of(facts.inputs.feature_row),
            "stakes_trade_call_engine": facts.now_iso,
        },
        (
            f"Final call {facts.final_call} from {basis}; confidence {label}, risk "
            f"{risk or 'not assigned'}; {regime_text}."
        ),
        proposed_actions=[
            _action(
                "synthesis",
                1,
                CALL_ACTIONS[facts.final_call],
                ticker,
                depends_on=depends_on,
            )
        ],
        missing_inputs=missing,
        open_questions=conflicts,
        reason_codes=[
            f"FINAL_{facts.final_call}",
            f"CONFIDENCE_{label.upper()}",
            *label_codes,
        ],
    )


def _explanation(
    facts: RoleRecordInputs,
    payload: Mapping[str, Any],
    label: ConfidenceLabel,
) -> dict[str, Any]:
    thesis = len(payload["trade_thesis"])
    contrary = len(payload["contrary_thesis"])
    return _record(
        "explanation",
        "complete",
        label,
        {"stakes_trade_call_engine": facts.now_iso},
        (
            f"Rendered {thesis} thesis and {contrary} contrary-thesis statements "
            "from deterministic engine outputs; AI explanation is not configured."
        ),
        reason_codes=[
            "EXPLANATION_DETERMINISTIC_TEMPLATE",
            "AI_EXPLANATION_NOT_CONFIGURED",
            "DILIGENCE_NOT_CONFIGURED",
        ],
    )


def explanation_role_record(
    *,
    status: RoleStatus,
    confidence: ConfidenceLabel,
    data_as_of: Mapping[str, str],
    summary: str,
    missing_inputs: Iterable[str] = (),
    open_questions: Sequence[str] = (),
    reason_codes: Iterable[str] = (),
) -> dict[str, Any]:
    """Explanation role record for an AI explanation result."""

    return _record(
        "explanation",
        status,
        confidence,
        data_as_of,
        summary,
        missing_inputs=missing_inputs,
        open_questions=open_questions,
        reason_codes=reason_codes,
    )


def _tax(facts: RoleRecordInputs) -> dict[str, Any]:
    ticker = facts.inputs.parameters.ticker
    return _record(
        "tax",
        "conditional",
        "lower",
        {},
        (
            f"Tax review did not run for the {ticker} exit because lot and account "
            "activity data are not connected."
        ),
        missing_inputs=["tax_lots", "account_activity"],
        open_questions=[
            "Realized gains, holding periods, and wash-sale exposure for the exit "
            "were not checked."
        ],
        reason_codes=["TAX_GATE_NOT_CONFIGURED"],
    )


def _ranking_columns(
    inputs: TradeCallInputs,
    payload: Mapping[str, Any],
    assessment: RiskAssessment,
    event: EventView,
) -> dict[str, Any]:
    row = inputs.feature_row
    risk_reward = payload.get("risk_reward")
    setup_type = payload.get("setup_type")
    plan_invalidation = _plan_invalidation(payload)
    metrics = (
        risk_metrics_from_row(row, invalidation_price=plan_invalidation)
        if row is not None
        else None
    )
    return {
        "setup_type": str(setup_type) if setup_type else None,
        "relative_strength_percentile": _relative_strength_percentile(inputs),
        "reward_risk_t1": (
            risk_reward.get("rr_to_t1") if isinstance(risk_reward, Mapping) else None
        ),
        "atr_pct": _round(metrics.atr_pct if metrics else None),
        "dollar_volume": _round(metrics.dollar_volume if metrics else None),
        "distance_to_invalidation_pct": _round(
            metrics.distance_to_invalidation_pct if metrics else None
        ),
        "distance_to_invalidation_basis": (
            None
            if metrics is None or metrics.distance_to_invalidation_pct is None
            else INVALIDATION_BASIS_PLAN
            if plan_invalidation is not None
            else INVALIDATION_BASIS_SWING_LOW
        ),
        "event_flag": event.flag,
        "cohort_size": assessment.cohort_size,
        "cohort_fingerprint": cohort_reference(inputs)["fingerprint"],
    }


def cohort_reference(inputs: TradeCallInputs) -> dict[str, Any]:
    """The cohort the risk label and percentile were computed from.

    Members are sorted ``[symbol, input_hash]`` pairs, so the labels can be
    re-derived from stored feature rows; ``fingerprint`` is their sha256.
    """

    row = inputs.feature_row
    if row is not None and inputs.cohort is None:
        return {
            "provider": None,
            "feed": None,
            "adjustment": None,
            "session_date": None,
            "members": None,
            "fingerprint": None,
        }
    members = sorted(
        [item.symbol, item.input_hash]
        for item in inputs.cohort or ()
        if row is None or item.symbol != row.symbol
    )
    digest = (
        hashlib.sha256(
            "\n".join(
                f"{symbol}:{input_hash}" for symbol, input_hash in members
            ).encode()
        ).hexdigest()
        if members
        else None
    )
    return {
        "provider": row.provider if row is not None else None,
        "feed": row.feed if row is not None else None,
        "adjustment": row.adjustment if row is not None else None,
        "session_date": row.session_date if row is not None else None,
        "members": members,
        "fingerprint": digest,
    }


def _plan_invalidation(payload: Mapping[str, Any]) -> float | None:
    invalidation = payload.get("invalidation")
    if not isinstance(invalidation, Mapping):
        return None
    price = invalidation.get("price")
    return float(price) if isinstance(price, int | float) else None


def _relative_strength_percentile(inputs: TradeCallInputs) -> float | None:
    row = inputs.feature_row
    if row is None or row.value("rs_spy_60") is None:
        return None
    value = row.value("rs_spy_60")
    peers = [
        item.value("rs_spy_60")
        for item in inputs.cohort or ()
        if item.symbol != row.symbol and item.value("rs_spy_60") is not None
    ]
    if len(peers) < MINIMUM_RISK_COHORT:
        return None
    below = sum(1 for item in peers if item < value)  # type: ignore[operator]
    return round(below / len(peers) * 100, 1)


def _targets_r_multiple_only(payload: Mapping[str, Any]) -> bool:
    targets = payload.get("targets") or []
    return (
        payload.get("final_call") == "BUY_CALL"
        and bool(targets)
        and all(
            isinstance(target, Mapping)
            and target.get("basis") == R_MULTIPLE_TARGET_BASIS
            for target in targets
        )
    )


def _unverified_assumptions(facts: RoleRecordInputs) -> tuple[str, ...]:
    codes: list[str] = []
    if facts.inputs.demo_label:
        codes.append("DEMO_FIXTURE_DATA")
    if "POSITION_DATA_UNAVAILABLE" in facts.technical_reasons:
        codes.append("POSITION_DATA_UNAVAILABLE")
    return tuple(codes)


def _feed_cap(inputs: TradeCallInputs) -> ConfidenceLabel:
    row = inputs.feature_row
    if inputs.demo_label:
        return "lower"
    quote = inputs.quote
    if row is None or row.feed != "sip" or (quote is not None and quote.feed != "sip"):
        return "medium"
    return "higher"


def _features_as_of(row: StoredFeatureRow | None) -> dict[str, str]:
    if row is None:
        return {}
    return {f"market_daily_features_{row.feed}": row.computed_at}


def _quote_as_of(inputs: TradeCallInputs) -> dict[str, str]:
    quote = inputs.quote
    if quote is None:
        return {}
    timestamp = _normalized(quote.timestamp)
    if timestamp is None:
        return {}
    return {f"{quote.source.lower()}_{quote.feed.lower()}": timestamp}


def _asset_as_of(account: AccountInputs) -> dict[str, str]:
    timestamp = _normalized(account.asset_validated_at)
    return {"alpaca_asset_validation": timestamp} if timestamp else {}


def _cohort_as_of(
    cohort: Iterable[StoredFeatureRow], row: StoredFeatureRow
) -> str | None:
    times = [item.computed_at for item in cohort if item.symbol != row.symbol]
    return max(times) if times else None


def _normalized(value: str) -> str | None:
    from stakes_market_signals.trade_call import iso_timestamp, parse_timestamp

    try:
        return iso_timestamp(parse_timestamp(value))
    except ValueError:
        return None


def _record(
    role: Role,
    status: RoleStatus,
    confidence: ConfidenceLabel,
    data_as_of: Mapping[str, str],
    summary: str,
    *,
    proposed_actions: Sequence[Mapping[str, Any]] = (),
    missing_inputs: Iterable[str] = (),
    open_questions: Sequence[str] = (),
    reason_codes: Iterable[str] = (),
) -> dict[str, Any]:
    return {
        "role": role,
        "status": status,
        "confidence": confidence,
        "data_as_of": dict(data_as_of),
        "proposed_actions": [dict(item) for item in proposed_actions],
        "missing_inputs": _unique(missing_inputs),
        "open_questions": list(open_questions),
        "reason_codes": _unique(reason_codes),
        "summary": summary,
    }


def _action(
    role: Role,
    number: int,
    action: str,
    security: str,
    *,
    depends_on: Sequence[str] = (),
) -> dict[str, Any]:
    return {
        "id": f"{role}-{number}",
        "action": action,
        "account": None,
        "security": security,
        "amount": None,
        "depends_on": list(depends_on),
    }


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _display(value: object) -> str:
    return "n/a" if value is None else str(value)


# --- Thesis text ------------------------------------------------------------


_SETUP_THESIS: Mapping[str, tuple[str, str]] = {
    "breakout_base": (
        "Price closed above the high of a contracting base on elevated volume.",
        "A close back below {invalidation} ({basis}) would mean the breakout "
        "failed.",
    ),
    "pullback_trend": (
        "Price pulled back to the 20- or 50-session average in an aligned uptrend "
        "and closed above the prior session high.",
        "A close below {invalidation} ({basis}) would turn the pullback into a "
        "trend break.",
    ),
    "reclaim": (
        "Price closed back above support it had broken in the last few sessions.",
        "A close below {invalidation} ({basis}) would mean the reclaim failed.",
    ),
}


def trade_thesis(
    final_call: str,
    metrics: _Metrics,
    *,
    setup_type: str | None = None,
    trigger: Mapping[str, Any] | None = None,
) -> list[str]:
    if final_call == "BUY_CALL":
        setup = _SETUP_THESIS.get(setup_type or "")
        lines = [setup[0]] if setup else ["Price met a named setup trigger."]
        if trigger:
            lines.append(
                f"Trigger met: {trigger.get('condition')} Level "
                f"{_display(trigger.get('level'))}, close "
                f"{_display(trigger.get('observed_close'))}."
            )
        lines.append(
            "The invalidation level and targets reproduce from the stored bar "
            "window."
        )
        return lines
    if final_call == "SELL_CALL":
        return [
            "Price is below the 20-day average.",
            "The latest close broke recent support on elevated volume.",
            (
                "The exit is judged by its invalidation level, a close back "
                "above broken support, not by a short target."
            ),
        ]
    if final_call == "NO_TRADE":
        return [
            "Verified data is available, but the technical setup is not actionable.",
            (
                f"Relative volume is {_display(metrics.relative_volume)}x and trend "
                f"strength is {_display(metrics.trend_strength)}%."
            ),
        ]
    return []


def contrary_thesis(
    final_call: str,
    metrics: _Metrics,
    blocked_reason_codes: Sequence[str],
    *,
    setup_type: str | None = None,
    invalidation: Mapping[str, Any] | None = None,
) -> list[str]:
    if blocked_reason_codes:
        return [f"Blocked by {reason_code}." for reason_code in blocked_reason_codes]
    if final_call == "BUY_CALL":
        setup = _SETUP_THESIS.get(setup_type or "")
        lines = (
            [
                setup[1].format(
                    invalidation=_display(invalidation.get("price")),
                    basis=invalidation.get("basis"),
                )
            ]
            if setup and invalidation
            else ["A close below the invalidation level would end the setup."]
        )
        if setup_type == "breakout_base":
            lines.append(
                f"RSI is {_display(metrics.rsi)}, so momentum may already be "
                "extended."
            )
        return lines
    if final_call == "SELL_CALL":
        return [
            "A reclaim of broken support would invalidate the exit signal.",
            (
                "Short exposure is not enabled; this call only supports moving "
                "long exposure to cash."
            ),
        ]
    if final_call == "NO_TRADE":
        return ["The ticker remains between reproducible support and resistance."]
    return ["Verification failed before a thesis could be produced."]
