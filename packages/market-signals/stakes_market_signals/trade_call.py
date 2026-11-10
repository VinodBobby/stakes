"""Deterministic verified trade-call engine shared by the API and worker.

The API (sync mode) and the worker (queued mode) gather the same inputs,
call :func:`compute_trade_call`, and persist the returned payload unchanged,
so both modes produce identical trade calls for identical inputs.

The verifier recomputes indicators from the stored input snapshots instead of
refetching bars, because the provider rewrites adjusted history after splits
and dividends.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlencode

from stakes_market_signals import (
    FEATURE_VERSION,
    DailyBar,
    bars_from_canonical,
    compute_daily_features,
    select_feature_inputs,
    snapshot_key,
)
from stakes_market_signals.sessions import MARKET_TIMEZONE

TradeCallFinal = Literal["BUY_CALL", "SELL_CALL", "NO_TRADE", "DATA_REJECTED"]
CheckStatus = Literal["PASS", "FAIL"]

TRADE_CALL_ENGINE_VERSION = 1
DEFAULT_QUOTE_TOLERANCE_MINUTES = 15
DEFAULT_POST_CLOSE_DELAY = timedelta(minutes=30)
UNKNOWN_FEED_MINIMUM_DOLLAR_VOLUME = 20_000_000.0
DEFAULT_MINIMUM_DOLLAR_VOLUME: Mapping[str, float] = {
    "sip": 20_000_000.0,
    "iex": 500_000.0,
    "static": 0.0,
}
# Confidence labels over the numeric score: lower < 40 <= medium < 70 <= higher.
MEDIUM_CONFIDENCE_MAX = 69
PRIOR_RANGE_SESSIONS = 10
RUN_ID_MAX_LENGTH = 64
LATEST_QUOTE_ENDPOINT = "/v2/stocks/quotes/latest"

RETRYABLE_VERIFIER_FIELDS = frozenset(
    {"data_freshness", "market_data", "provider_request", "source_traceability"}
)
FRESHNESS_FIELDS = frozenset({"data_freshness", "market_data", "provider_request"})

FEATURE_VALUE_FIELDS = (
    "close",
    "sma_20",
    "sma_50",
    "sma_200",
    "atr_14",
    "atr_pct",
    "rsi_14",
    "avg_volume_20",
    "avg_dollar_volume_20",
    "high_52w",
    "low_52w",
    "swing_high",
    "swing_low",
    "return_20",
    "return_60",
    "rs_spy_20",
    "rs_spy_60",
)
TRACED_FEATURE_FIELDS = (
    "close",
    "sma_20",
    "sma_50",
    "sma_200",
    "rsi_14",
    "atr_14",
    "avg_volume_20",
    "avg_dollar_volume_20",
    "return_20",
    "swing_high",
    "swing_low",
)

LATEST_FEATURE_ROW_SQL = """
    select
      provider, feed, adjustment, symbol, session_date,
      close, sma_20, sma_50, sma_200, atr_14, atr_pct, rsi_14,
      avg_volume_20, avg_dollar_volume_20, high_52w, low_52w,
      swing_high, swing_low, return_20, return_60, rs_spy_20, rs_spy_60,
      bars_used, input_hash, feature_version,
      bars_snapshot_hash, benchmark_snapshot_hash,
      request_fingerprint, provider_request_ids, data_status, computed_at
    from market_daily_features
    where platform_account_id is null
      and symbol = %s
    order by
      session_date desc,
      case feed when 'sip' then 0 when 'iex' then 1 else 2 end,
      computed_at desc
    limit 1
"""
INPUT_SNAPSHOTS_SQL = """
    select snapshot_hash, provider, feed, adjustment, symbol, bars
    from market_input_snapshots
    where snapshot_hash = any(%s)
"""

_FRACTION_PATTERN = re.compile(r"\.(\d+)")


def iso_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("TRADE_CALL_NAIVE_DATETIME")
    return (
        value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    )


def parse_timestamp(value: str) -> datetime:
    """Parse ISO-8601 including provider nanosecond fractions."""

    text = value.strip().replace("Z", "+00:00")
    text = _FRACTION_PATTERN.sub(lambda match: "." + match.group(1)[:6], text, 1)
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("TRADE_CALL_NAIVE_DATETIME")
    return parsed.astimezone(UTC)


def trade_call_run_id(
    platform_account_id: str,
    symbol: str,
    *,
    session_date: str,
    nonce: str,
) -> str:
    """One run per submission, keyed by the market session it evaluates."""

    session_key = session_date.replace("-", "")
    run_id = f"tc-{platform_account_id}-{symbol.lower()}-{session_key}-{nonce}"
    if len(run_id) <= RUN_ID_MAX_LENGTH:
        return run_id
    account_key = hashlib.sha256(platform_account_id.encode()).hexdigest()[:16]
    return f"tc-{account_key}-{symbol.lower()}-{session_key}-{nonce}"


def trade_call_session_date(session: SessionClock, now: datetime) -> str:
    """The evaluated session, or the US/Eastern date when none has completed."""

    if session.expected_session_date is not None:
        return session.expected_session_date
    return now.astimezone(MARKET_TIMEZONE).date().isoformat()


def latest_quote_url(api_url: str, symbol: str, feed: str) -> str:
    query = urlencode({"symbols": symbol, "feed": feed})
    return f"{api_url.rstrip('/')}{LATEST_QUOTE_ENDPOINT}?{query}"


def parse_latest_quote(
    payload: object,
    *,
    symbol: str,
    feed: str,
    request_id: str | None,
    provider: str = "ALPACA",
    source: str = "ALPACA_LATEST_QUOTE",
) -> LatestQuote:
    """Parse Alpaca's latest-quote response; a missing timestamp is rejected."""

    quotes = payload.get("quotes") if isinstance(payload, Mapping) else None
    if not isinstance(quotes, Mapping):
        raise ValueError("ALPACA_QUOTE_RESPONSE_INVALID")
    quote = quotes.get(symbol)
    if not isinstance(quote, Mapping):
        raise ValueError("ALPACA_QUOTE_NOT_FOUND")
    bid, ask, timestamp = quote.get("bp"), quote.get("ap"), quote.get("t")
    if any(
        isinstance(value, bool) or not isinstance(value, int | float)
        for value in (bid, ask)
    ):
        raise ValueError("ALPACA_QUOTE_BID_ASK_MISSING")
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError("ALPACA_QUOTE_TIMESTAMP_MISSING")
    try:
        parse_timestamp(timestamp)
    except ValueError as error:
        raise ValueError("ALPACA_QUOTE_TIMESTAMP_INVALID") from error
    return LatestQuote(
        bid=float(bid),  # type: ignore[arg-type]
        ask=float(ask),  # type: ignore[arg-type]
        timestamp=timestamp,
        request_id=request_id or "",
        provider=provider,
        feed=feed,
        source=source,
    )


@dataclass(frozen=True)
class StoredFeatureRow:
    provider: str
    feed: str
    adjustment: str
    symbol: str
    session_date: str
    values: Mapping[str, float | None]
    bars_used: int
    input_hash: str
    feature_version: int
    bars_snapshot_hash: str
    benchmark_snapshot_hash: str | None
    request_fingerprint: str
    provider_request_ids: tuple[str, ...]
    data_status: str
    computed_at: str

    def value(self, name: str) -> float | None:
        return self.values.get(name)

    @property
    def close(self) -> float:
        close = self.values.get("close")
        if close is None:
            raise ValueError("TRADE_CALL_FEATURE_CLOSE_MISSING")
        return close


@dataclass(frozen=True)
class StoredSnapshot:
    snapshot_hash: str
    provider: str
    feed: str
    adjustment: str
    symbol: str
    bars: tuple[DailyBar, ...]


def feature_row_from_mapping(row: Mapping[str, Any]) -> StoredFeatureRow:
    """Normalize a ``market_daily_features`` row read by either service."""

    computed_at = row["computed_at"]
    return StoredFeatureRow(
        provider=str(row["provider"]),
        feed=str(row["feed"]),
        adjustment=str(row["adjustment"]),
        symbol=str(row["symbol"]),
        session_date=_date_text(row["session_date"]),
        values={name: _optional_float(row.get(name)) for name in FEATURE_VALUE_FIELDS},
        bars_used=int(row["bars_used"]),
        input_hash=str(row["input_hash"]),
        feature_version=int(row["feature_version"]),
        bars_snapshot_hash=str(row["bars_snapshot_hash"]),
        benchmark_snapshot_hash=(
            str(row["benchmark_snapshot_hash"])
            if row.get("benchmark_snapshot_hash")
            else None
        ),
        request_fingerprint=str(row["request_fingerprint"]),
        provider_request_ids=tuple(
            str(item) for item in (row.get("provider_request_ids") or ())
        ),
        data_status=str(row["data_status"]),
        computed_at=(
            iso_timestamp(computed_at)
            if isinstance(computed_at, datetime)
            else iso_timestamp(parse_timestamp(str(computed_at)))
        ),
    )


def snapshot_from_mapping(row: Mapping[str, Any]) -> StoredSnapshot:
    return StoredSnapshot(
        snapshot_hash=str(row["snapshot_hash"]),
        provider=str(row["provider"]),
        feed=str(row["feed"]),
        adjustment=str(row["adjustment"]),
        symbol=str(row["symbol"]),
        bars=tuple(bars_from_canonical(row["bars"])),
    )


def feature_row_mapping(row: StoredFeatureRow) -> dict[str, Any]:
    """Inverse of :func:`feature_row_from_mapping`, used by fakes and tests."""

    return {
        "provider": row.provider,
        "feed": row.feed,
        "adjustment": row.adjustment,
        "symbol": row.symbol,
        "session_date": row.session_date,
        **dict(row.values),
        "bars_used": row.bars_used,
        "input_hash": row.input_hash,
        "feature_version": row.feature_version,
        "bars_snapshot_hash": row.bars_snapshot_hash,
        "benchmark_snapshot_hash": row.benchmark_snapshot_hash,
        "request_fingerprint": row.request_fingerprint,
        "provider_request_ids": list(row.provider_request_ids),
        "data_status": row.data_status,
        "computed_at": row.computed_at,
    }


def build_stored_inputs(
    *,
    symbol: str,
    bars: Sequence[DailyBar],
    benchmark_bars: Sequence[DailyBar] = (),
    provider: str,
    feed: str,
    adjustment: str = "all",
    provider_request_ids: Sequence[str] = (),
    request_fingerprint: str,
    computed_at: datetime,
    data_status: str = "fresh",
    benchmark_symbol: str = "SPY",
) -> tuple[StoredFeatureRow, dict[str, StoredSnapshot]]:
    """Build the row and snapshots ingestion would store for these bars."""

    benchmark = list(benchmark_bars) if symbol != benchmark_symbol else []
    inputs = select_feature_inputs(bars, benchmark)
    features = compute_daily_features(symbol, bars, benchmark)
    snapshots: dict[str, StoredSnapshot] = {}

    def store(snapshot_symbol: str, series: Sequence[DailyBar]) -> str:
        key = snapshot_key(
            provider=provider,
            feed=feed,
            adjustment=adjustment,
            symbol=snapshot_symbol,
            bars=series,
        )
        snapshots[key] = StoredSnapshot(
            snapshot_hash=key,
            provider=provider,
            feed=feed,
            adjustment=adjustment,
            symbol=snapshot_symbol,
            bars=tuple(series),
        )
        return key

    bars_hash = store(symbol, inputs.window)
    benchmark_hash = (
        store(benchmark_symbol, inputs.benchmark) if inputs.benchmark else None
    )
    row = StoredFeatureRow(
        provider=provider,
        feed=feed,
        adjustment=adjustment,
        symbol=symbol,
        session_date=features.session_date,
        values={name: getattr(features, name) for name in FEATURE_VALUE_FIELDS},
        bars_used=features.bars_used,
        input_hash=features.input_hash,
        feature_version=features.feature_version,
        bars_snapshot_hash=bars_hash,
        benchmark_snapshot_hash=benchmark_hash,
        request_fingerprint=request_fingerprint,
        provider_request_ids=tuple(provider_request_ids),
        data_status=data_status,
        computed_at=iso_timestamp(computed_at),
    )
    return row, snapshots


@dataclass(frozen=True)
class LatestQuote:
    bid: float
    ask: float
    timestamp: str
    request_id: str
    provider: str = "ALPACA"
    feed: str = "iex"
    source: str = "ALPACA_LATEST_QUOTE"


@dataclass(frozen=True)
class SessionClock:
    """Session facts at ``now`` used by the freshness check."""

    expected_session_date: str | None
    latest_close_at: datetime | None
    in_session: bool


def session_clock(
    now: datetime,
    sessions: Sequence[tuple[date, datetime, datetime]],
    *,
    delay: timedelta = DEFAULT_POST_CLOSE_DELAY,
) -> SessionClock:
    """Resolve the latest completed session from ``(date, open, close)`` rows."""

    current = now.astimezone(UTC)
    ordered = sorted(sessions, key=lambda session: session[0])
    completed = [session for session in ordered if session[2] + delay <= current]
    latest = completed[-1] if completed else None
    in_session = any(open_at <= current < close_at for _, open_at, close_at in ordered)
    return SessionClock(
        expected_session_date=latest[0].isoformat() if latest else None,
        latest_close_at=latest[2].astimezone(UTC) if latest else None,
        in_session=in_session,
    )


@dataclass(frozen=True)
class AccountInputs:
    """Account-scoped inputs the API resolves before computing a call."""

    paper_only: bool
    no_shorting: bool
    no_options: bool
    max_single_position_pct: float
    data_freshness_tolerance_minutes: int | None
    position_quantity: float | None
    position_as_of: str | None
    asset_validated_at: str
    asset_request_id: str

    def as_payload(self) -> dict[str, Any]:
        return {
            "risk_policy": {
                "paper_only": self.paper_only,
                "no_shorting": self.no_shorting,
                "no_options": self.no_options,
                "max_single_position_pct": self.max_single_position_pct,
                "data_freshness_tolerance_minutes": (
                    self.data_freshness_tolerance_minutes
                ),
            },
            "position": {
                "quantity": self.position_quantity,
                "as_of": self.position_as_of,
            },
            "asset_validation": {
                "validated_at": self.asset_validated_at,
                "request_id": self.asset_request_id,
            },
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> AccountInputs:
        policy = _mapping(payload, "risk_policy")
        position = _mapping(payload, "position")
        asset = _mapping(payload, "asset_validation")
        tolerance = policy.get("data_freshness_tolerance_minutes")
        quantity = position.get("quantity")
        as_of = position.get("as_of")
        return cls(
            paper_only=_bool(policy, "paper_only"),
            no_shorting=_bool(policy, "no_shorting"),
            no_options=_bool(policy, "no_options"),
            max_single_position_pct=_finite(policy, "max_single_position_pct"),
            data_freshness_tolerance_minutes=(
                None if tolerance is None else _positive_int(tolerance)
            ),
            position_quantity=None if quantity is None else _finite_value(quantity),
            position_as_of=None if as_of is None else str(as_of),
            asset_validated_at=_text(asset, "validated_at"),
            asset_request_id=_text(asset, "request_id"),
        )


@dataclass(frozen=True)
class TradeCallParameters:
    ticker: str
    timeframe: str = "swing"
    strategy_type: str = "long_only"
    minimum_rr: float = 2.0
    risk_per_trade_pct: float = 0.5
    max_spread_pct: float = 0.5
    minimum_dollar_volume: float | None = None
    minimum_liquidity: int | None = None
    require_human_approval: bool = True


@dataclass(frozen=True)
class TradeCallInputs:
    platform_account_id: str
    run_id: str
    now: datetime
    parameters: TradeCallParameters
    account: AccountInputs
    session: SessionClock
    feature_row: StoredFeatureRow | None
    snapshots: Mapping[str, StoredSnapshot] = field(default_factory=dict)
    quote: LatestQuote | None = None
    quote_error: str | None = None
    demo_label: str | None = None
    forced_failures: tuple[str, ...] = ()


@dataclass(frozen=True)
class TradeCallComputation:
    payload: dict[str, Any]
    failed_fields: tuple[str, ...]
    input_references: dict[str, Any]

    @property
    def retryable_fields(self) -> list[str]:
        return sorted(
            {name for name in self.failed_fields if name in RETRYABLE_VERIFIER_FIELDS}
        )


@dataclass
class _Metrics:
    current_price: float
    previous_close: float | None
    sma_20: float | None
    rsi: float | None
    atr: float | None
    support: float | None
    support_basis: str
    resistance: float | None
    resistance_basis: str
    relative_volume: float | None
    trend_strength: float | None
    spread_pct: float | None
    avg_dollar_volume_20: float | None

    def missing(self) -> list[str]:
        required = {
            "sma_20": self.sma_20,
            "atr_14": self.atr,
            "support": self.support,
            "resistance": self.resistance,
            "relative_volume": self.relative_volume,
            "return_20": self.trend_strength,
            "avg_dollar_volume_20": self.avg_dollar_volume_20,
        }
        return [name for name, value in required.items() if value is None]


def compute_trade_call(inputs: TradeCallInputs) -> TradeCallComputation:
    row = inputs.feature_row
    if row is None:
        return _features_unavailable(inputs)

    now_iso = iso_timestamp(inputs.now)
    parameters = inputs.parameters
    account = inputs.account
    bars_snapshot = inputs.snapshots.get(row.bars_snapshot_hash)
    benchmark_snapshot = (
        inputs.snapshots.get(row.benchmark_snapshot_hash)
        if row.benchmark_snapshot_hash
        else None
    )
    metrics = _metrics(row, bars_snapshot, inputs.quote)

    failures: list[tuple[str, str]] = []
    reason_codes: list[str] = []
    _check_freshness(inputs, row, failures, reason_codes)
    _check_reproducibility(
        row, bars_snapshot, benchmark_snapshot, failures, reason_codes
    )

    threshold, threshold_basis = _liquidity_threshold(parameters, row)
    policy_blocks = _policy_blocks(parameters, account, metrics, threshold)
    if "SPREAD_EXCEEDS_LIMIT" in policy_blocks:
        failures.append(
            (
                "spread_pct",
                f"Bid/ask spread {metrics.spread_pct}% from the {inputs.quote.feed} "
                f"quote exceeds the {parameters.max_spread_pct}% limit."
                if inputs.quote is not None
                else "Bid/ask spread exceeds request threshold.",
            )
        )
    if "LIQUIDITY_BELOW_MINIMUM" in policy_blocks:
        failures.append(
            (
                "avg_dollar_volume_20",
                f"20-session average dollar volume "
                f"({row.feed.upper()}-derived) {metrics.avg_dollar_volume_20:.0f} "
                f"is below the minimum {threshold:.0f} ({threshold_basis}).",
            )
        )
    if metrics.current_price <= 0:
        failures.append(("current_price", "Current price must be positive."))
    if metrics.atr is not None and metrics.atr <= 0:
        failures.append(("atr", "ATR could not be reproduced from the bar window."))
    for forced in inputs.forced_failures:
        failures.append(
            (forced, f"Verifier field {forced} failed a transient source check.")
        )
        reason_codes.append(f"VERIFIER_{forced.upper()}_FAILED")

    sources = _sources(inputs, row, metrics)
    trace_issues = _traceability_issues(sources, _traced_fields(row, metrics))
    for issue in trace_issues:
        failures.append(("source_traceability", issue))
    if trace_issues:
        reason_codes.append("SOURCE_TRACE_MISSING")

    proposed, setup_reasons = _propose_call(parameters, account, metrics, policy_blocks)
    failed_fields = tuple(name for name, _ in failures)
    verification_status: CheckStatus = "FAIL" if failures else "PASS"
    final_call: TradeCallFinal = (
        proposed if verification_status == "PASS" else "DATA_REJECTED"
    )
    actionable = final_call in {"BUY_CALL", "SELL_CALL"}
    entry_zone = _entry_zone(final_call, metrics.current_price)
    stop_loss = _stop_loss(final_call, metrics, entry_zone)
    targets = _targets(
        final_call, metrics, entry_zone, stop_loss, parameters.minimum_rr
    )
    risk_reward = _risk_reward(final_call, entry_zone, stop_loss, targets)
    sources.extend(
        _derived_sources(
            inputs,
            row,
            [
                name
                for name, value in (
                    ("current_price", metrics.current_price),
                    ("entry_zone", entry_zone),
                    ("stop_loss", stop_loss),
                    ("targets", targets or None),
                    ("risk_reward", risk_reward),
                )
                if value is not None
            ],
        )
    )

    blocked = list(dict.fromkeys([*policy_blocks, *setup_reasons, *reason_codes]))
    if proposed == "NO_TRADE" and not policy_blocks and not setup_reasons:
        blocked.append("TECHNICAL_SETUP_NOT_ACTIONABLE")

    score_breakdown = _score_breakdown(proposed, verification_status, policy_blocks)
    confidence, confidence_notes = _confidence(
        score_breakdown, verification_status, row.feed, inputs.demo_label
    )
    direction = (
        "LONG"
        if final_call == "BUY_CALL"
        else "CASH"
        if final_call == "SELL_CALL"
        else None
    )

    payload: dict[str, Any] = {
        "run_id": inputs.run_id,
        "platform_account_id": inputs.platform_account_id,
        "ticker": parameters.ticker,
        "timeframe": parameters.timeframe,
        "status": "completed",
        "final_call": final_call,
        "direction": direction,
        "current_price": metrics.current_price,
        "entry_zone": entry_zone if actionable else None,
        "targets": targets if actionable else [],
        "stop_loss": stop_loss if actionable else None,
        "risk_reward": risk_reward if actionable else None,
        "confidence_score": confidence,
        "score_breakdown": score_breakdown,
        "verification": {
            "status": verification_status,
            "passes_completed": 2 if verification_status == "PASS" else 1,
            "failed_items": [
                {"field": name, "issue": issue} for name, issue in failures
            ],
            "blocked_reason_codes": blocked,
            "data_freshness": _flag(failed_fields, FRESHNESS_FIELDS),
            "source_traceability": _flag(failed_fields, {"source_traceability"}),
            "calculation_reproducibility": _flag(
                failed_fields, {"calculation_reproducibility"}
            ),
            "risk_rules": "FAIL" if policy_blocks else "PASS",
        },
        "sources": sources,
        "trade_thesis": _trade_thesis(final_call, metrics),
        "contrary_thesis": [
            *_contrary_thesis(final_call, metrics, blocked),
            *confidence_notes,
        ],
        "prompt_actions": [
            {
                "action": "create_paper_preview",
                "label": "Create paper preview",
                "enabled": actionable and parameters.require_human_approval,
                "reason_codes": []
                if actionable
                else ["VERIFIED_ACTIONABLE_CALL_REQUIRED"],
            }
        ],
        "agent_outputs": _agent_outputs(
            proposed=proposed if verification_status == "PASS" else "DATA_REJECTED",
            verification_status=verification_status,
            blocked_reason_codes=blocked,
            feed=row.feed,
            demo_label=inputs.demo_label,
        ),
        "as_of": now_iso,
        "created_at": now_iso,
    }
    return TradeCallComputation(
        payload=payload,
        failed_fields=failed_fields,
        input_references=_input_references(row, inputs.quote),
    )


def trade_call_audit_outcome(payload: Mapping[str, Any]) -> str:
    if payload["status"] == "failed" or payload["final_call"] == "DATA_REJECTED":
        return "failed"
    if payload["final_call"] in {"BUY_CALL", "SELL_CALL"}:
        return "succeeded"
    return "blocked"


def trade_call_audit_reason_codes(payload: Mapping[str, Any]) -> list[str]:
    verification = payload["verification"]
    verification_code = (
        "TRADE_CALL_VERIFICATION_PASSED"
        if verification["status"] == "PASS"
        else "TRADE_CALL_VERIFICATION_FAILED"
    )
    return [
        f"TRADE_CALL_{payload['final_call']}",
        verification_code,
        *verification["blocked_reason_codes"],
    ]


def reject_trade_call(
    inputs: TradeCallInputs,
    *,
    reason: str,
    issue: str,
) -> TradeCallComputation:
    """``DATA_REJECTED`` without reading any market input."""

    return _features_unavailable(
        inputs, reason=reason, issue=issue, missing_source=reason
    )


def _features_unavailable(
    inputs: TradeCallInputs,
    *,
    reason: str = "MARKET_FEATURES_UNAVAILABLE",
    issue: str | None = None,
    missing_source: str = "MARKET_DAILY_FEATURES_MISSING",
) -> TradeCallComputation:
    now_iso = iso_timestamp(inputs.now)
    ticker = inputs.parameters.ticker
    failures = [
        (
            "market_data",
            issue or f"No stored market_daily_features row exists for {ticker}.",
        )
    ]
    payload = {
        "run_id": inputs.run_id,
        "platform_account_id": inputs.platform_account_id,
        "ticker": inputs.parameters.ticker,
        "timeframe": inputs.parameters.timeframe,
        "status": "completed",
        "final_call": "DATA_REJECTED",
        "direction": None,
        "current_price": None,
        "entry_zone": None,
        "targets": [],
        "stop_loss": None,
        "risk_reward": None,
        "confidence_score": 0,
        "score_breakdown": {
            "technical": 0,
            "risk_reward": 0,
            "source_quality": -30,
            "total": -30,
        },
        "verification": {
            "status": "FAIL",
            "passes_completed": 1,
            "failed_items": [
                {"field": name, "issue": issue} for name, issue in failures
            ],
            "blocked_reason_codes": [reason],
            "data_freshness": "FAIL",
            "source_traceability": "FAIL",
            "calculation_reproducibility": "FAIL",
            "risk_rules": "FAIL",
        },
        "sources": [
            _asset_source(inputs.account),
            _source(
                field_name="market_data",
                source="unavailable",
                timestamp=now_iso,
                url_or_feed_id=missing_source,
                provider=None,
                feed=None,
                provider_request_ids=(),
            ),
        ],
        "trade_thesis": [],
        "contrary_thesis": ["Market data was not available for verification."],
        "prompt_actions": [
            {
                "action": "create_paper_preview",
                "label": "Create paper preview",
                "enabled": False,
                "reason_codes": ["VERIFIED_ACTIONABLE_CALL_REQUIRED"],
            }
        ],
        "agent_outputs": _agent_outputs(
            proposed="DATA_REJECTED",
            verification_status="FAIL",
            blocked_reason_codes=[reason],
            feed=None,
            demo_label=inputs.demo_label,
        ),
        "as_of": now_iso,
        "created_at": now_iso,
    }
    return TradeCallComputation(
        payload=payload,
        failed_fields=("market_data",),
        input_references={"engine_version": TRADE_CALL_ENGINE_VERSION},
    )


def _metrics(
    row: StoredFeatureRow,
    bars_snapshot: StoredSnapshot | None,
    quote: LatestQuote | None,
) -> _Metrics:
    current = row.close
    bars = bars_snapshot.bars if bars_snapshot is not None else ()
    latest_bar = (
        bars[-1] if bars and bars[-1].session_date == row.session_date else None
    )
    prior = list(bars[:-1]) if latest_bar is not None else []
    window = prior[-PRIOR_RANGE_SESSIONS:]
    support, support_basis = row.value("swing_low"), "swing_low"
    if support is None and len(window) == PRIOR_RANGE_SESSIONS:
        support, support_basis = min(bar.low for bar in window), "prior_10_session_low"
    resistance, resistance_basis = row.value("swing_high"), "swing_high"
    if resistance is None and len(window) == PRIOR_RANGE_SESSIONS:
        resistance, resistance_basis = (
            max(bar.high for bar in window),
            "prior_10_session_high",
        )
    avg_volume = row.value("avg_volume_20")
    relative_volume = (
        latest_bar.volume / avg_volume
        if latest_bar is not None and avg_volume
        else None
    )
    spread_pct = (
        (quote.ask - quote.bid) / current * 100
        if quote is not None and current > 0
        else None
    )
    return _Metrics(
        current_price=round(current, 2),
        previous_close=round(prior[-1].close, 2) if prior else None,
        sma_20=_round(row.value("sma_20")),
        rsi=_round(row.value("rsi_14")),
        atr=_round(row.value("atr_14")),
        support=_round(support),
        support_basis=support_basis,
        resistance=_round(resistance),
        resistance_basis=resistance_basis,
        relative_volume=_round(relative_volume),
        trend_strength=_round(row.value("return_20")),
        spread_pct=round(spread_pct, 4) if spread_pct is not None else None,
        avg_dollar_volume_20=row.value("avg_dollar_volume_20"),
    )


def _check_freshness(
    inputs: TradeCallInputs,
    row: StoredFeatureRow,
    failures: list[tuple[str, str]],
    reason_codes: list[str],
) -> None:
    expected = inputs.session.expected_session_date
    if expected is None:
        failures.append(("data_freshness", "No completed market session is known."))
        reason_codes.append("MARKET_SESSION_UNKNOWN")
    elif row.session_date != expected:
        failures.append(
            (
                "data_freshness",
                f"Stored features are for session {row.session_date}; the latest "
                f"completed session is {expected}.",
            )
        )
        reason_codes.append("MARKET_FEATURES_STALE")
    if row.data_status != "fresh":
        failures.append(
            ("market_data", f"Stored feature row data_status is {row.data_status}.")
        )
        reason_codes.append(f"MARKET_FEATURES_{row.data_status.upper()}")

    quote = inputs.quote
    if quote is None:
        failures.append(
            (
                "provider_request",
                "Latest quote is unavailable"
                + (f" ({inputs.quote_error})." if inputs.quote_error else "."),
            )
        )
        reason_codes.append("QUOTE_UNAVAILABLE")
        return
    if not (
        math.isfinite(quote.bid)
        and math.isfinite(quote.ask)
        and 0 < quote.bid <= quote.ask
    ):
        failures.append(("market_data", "Latest quote bid/ask is invalid."))
        reason_codes.append("QUOTE_INVALID")
        return
    try:
        quoted_at = parse_timestamp(quote.timestamp)
    except ValueError:
        failures.append(("data_freshness", "Latest quote timestamp is invalid."))
        reason_codes.append("QUOTE_TIMESTAMP_INVALID")
        return
    tolerance = timedelta(
        minutes=inputs.account.data_freshness_tolerance_minutes
        or DEFAULT_QUOTE_TOLERANCE_MINUTES
    )
    now = inputs.now.astimezone(UTC)
    if inputs.session.in_session:
        stale = now - quoted_at > tolerance
    else:
        close_at = inputs.session.latest_close_at
        stale = close_at is not None and quoted_at < close_at - tolerance
    if stale:
        failures.append(
            (
                "data_freshness",
                f"Latest quote at {iso_timestamp(quoted_at)} is outside the "
                f"{int(tolerance.total_seconds() // 60)}-minute freshness tolerance.",
            )
        )
        reason_codes.append("QUOTE_STALE")


def _check_reproducibility(
    row: StoredFeatureRow,
    bars_snapshot: StoredSnapshot | None,
    benchmark_snapshot: StoredSnapshot | None,
    failures: list[tuple[str, str]],
    reason_codes: list[str],
) -> None:
    issues: list[str] = []
    if row.feature_version != FEATURE_VERSION:
        issues.append(
            f"Feature version {row.feature_version} cannot be recomputed by "
            f"version {FEATURE_VERSION}."
        )
    if bars_snapshot is None:
        issues.append(f"Input snapshot {row.bars_snapshot_hash} is not stored.")
        reason_codes.append("INPUT_SNAPSHOT_MISSING")
    if row.benchmark_snapshot_hash and benchmark_snapshot is None:
        issues.append(
            f"Benchmark snapshot {row.benchmark_snapshot_hash} is not stored."
        )
        reason_codes.append("INPUT_SNAPSHOT_MISSING")
    for snapshot in (bars_snapshot, benchmark_snapshot):
        if snapshot is None:
            continue
        content_key = snapshot_key(
            provider=snapshot.provider,
            feed=snapshot.feed,
            adjustment=snapshot.adjustment,
            symbol=snapshot.symbol,
            bars=snapshot.bars,
        )
        if content_key != snapshot.snapshot_hash:
            issues.append(
                f"Snapshot {snapshot.snapshot_hash} content does not match its hash."
            )
    if bars_snapshot is not None and bars_snapshot.symbol != row.symbol:
        issues.append("Input snapshot symbol does not match the feature row.")

    if not issues and bars_snapshot is not None:
        recomputed = compute_daily_features(
            row.symbol,
            bars_snapshot.bars,
            benchmark_snapshot.bars if benchmark_snapshot is not None else (),
        )
        if recomputed.input_hash != row.input_hash:
            issues.append("Recomputed input_hash does not match the stored row.")
        if recomputed.session_date != row.session_date:
            issues.append("Recomputed session date does not match the stored row.")
        if recomputed.bars_used != row.bars_used:
            issues.append("Recomputed bars_used does not match the stored row.")
        for name in FEATURE_VALUE_FIELDS:
            if not _matches(getattr(recomputed, name), row.value(name)):
                issues.append(f"Recomputed {name} does not match the stored row.")

    for issue in issues:
        failures.append(("calculation_reproducibility", issue))
    if issues and "INPUT_SNAPSHOT_MISSING" not in reason_codes:
        reason_codes.append("FEATURE_RECOMPUTE_MISMATCH")


def _matches(recomputed: float | None, stored: float | None) -> bool:
    if recomputed is None or stored is None:
        return recomputed is None and stored is None
    # Stored numerics are rounded to at most six decimal places.
    return abs(recomputed - stored) <= 1e-4 + 1e-9 * abs(recomputed)


def _liquidity_threshold(
    parameters: TradeCallParameters,
    row: StoredFeatureRow,
) -> tuple[float, str]:
    if parameters.minimum_dollar_volume is not None:
        return float(
            parameters.minimum_dollar_volume
        ), "requested minimum_dollar_volume"
    if parameters.minimum_liquidity is not None:
        return (
            parameters.minimum_liquidity * row.close,
            "deprecated minimum_liquidity shares at the latest close",
        )
    return (
        DEFAULT_MINIMUM_DOLLAR_VOLUME.get(row.feed, UNKNOWN_FEED_MINIMUM_DOLLAR_VOLUME),
        f"{row.feed} feed default",
    )


def _policy_blocks(
    parameters: TradeCallParameters,
    account: AccountInputs,
    metrics: _Metrics,
    threshold: float,
) -> list[str]:
    blocked: list[str] = []
    if (
        metrics.spread_pct is not None
        and metrics.spread_pct > parameters.max_spread_pct
    ):
        blocked.append("SPREAD_EXCEEDS_LIMIT")
    if metrics.avg_dollar_volume_20 is None:
        blocked.append("LIQUIDITY_DATA_UNAVAILABLE")
    elif metrics.avg_dollar_volume_20 < threshold:
        blocked.append("LIQUIDITY_BELOW_MINIMUM")
    if parameters.risk_per_trade_pct > account.max_single_position_pct:
        blocked.append("RISK_PER_TRADE_EXCEEDS_POLICY")
    if not account.paper_only:
        blocked.append("PAPER_ONLY_POLICY_REQUIRED_FOR_POC")
    if not account.no_shorting:
        blocked.append("NO_SHORTING_POLICY_REQUIRED_FOR_POC")
    if not account.no_options:
        blocked.append("NO_OPTIONS_POLICY_REQUIRED_FOR_POC")
    return blocked


def _propose_call(
    parameters: TradeCallParameters,
    account: AccountInputs,
    metrics: _Metrics,
    policy_blocks: list[str],
) -> tuple[TradeCallFinal, list[str]]:
    if policy_blocks:
        return "NO_TRADE", []
    missing = metrics.missing()
    if missing:
        return "NO_TRADE", ["INDICATOR_HISTORY_INSUFFICIENT"]

    current = metrics.current_price
    support = float(metrics.support)  # type: ignore[arg-type]
    resistance = float(metrics.resistance)  # type: ignore[arg-type]
    atr = max(float(metrics.atr), 0.01)  # type: ignore[arg-type]
    relative_volume = float(metrics.relative_volume)  # type: ignore[arg-type]
    trend_strength = float(metrics.trend_strength)  # type: ignore[arg-type]
    sma_20 = float(metrics.sma_20)  # type: ignore[arg-type]

    long_risk = current - min(support, current - (1.2 * atr))
    long_reward = max(
        resistance + (2 * atr),
        current + (parameters.minimum_rr * long_risk),
    )
    long_rr = (long_reward - current) / long_risk if long_risk > 0 else 0

    if (
        current > sma_20
        and current > resistance
        and relative_volume >= 1.2
        and trend_strength > 5
        and long_rr >= parameters.minimum_rr
    ):
        return "BUY_CALL", []
    if (
        current < sma_20
        and current < support
        and relative_volume >= 1.1
        and trend_strength < -5
    ):
        # Long-only: an exit is only meaningful for a held position.
        if account.position_quantity is None:
            return "NO_TRADE", ["POSITION_DATA_UNAVAILABLE", "NO_POSITION_TO_EXIT"]
        if account.position_quantity <= 0:
            return "NO_TRADE", ["NO_POSITION_TO_EXIT"]
        return "SELL_CALL", []
    return "NO_TRADE", []


def _entry_zone(
    final_call: TradeCallFinal, current_price: float
) -> dict[str, Any] | None:
    if final_call == "BUY_CALL":
        return {
            "low": round(current_price * 0.9975, 2),
            "high": round(current_price * 1.005, 2),
            "trigger_condition": (
                "Buy only while price holds the breakout zone with volume "
                "above the 20-day average."
            ),
        }
    if final_call == "SELL_CALL":
        return {
            "low": round(current_price * 0.995, 2),
            "high": round(current_price * 1.0025, 2),
            "trigger_condition": (
                "Reduce or exit only while price remains below broken support "
                "with elevated volume."
            ),
        }
    return None


def _stop_loss(
    final_call: TradeCallFinal,
    metrics: _Metrics,
    entry_zone: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if entry_zone is None or metrics.support is None or metrics.atr is None:
        return None
    if final_call == "BUY_CALL":
        entry = entry_zone["high"]
        price = round(min(metrics.support * 0.995, entry - (1.2 * metrics.atr)), 2)
        return {
            "price": price,
            "basis": "below support and 1.2x ATR invalidation",
            "max_loss_pct_from_entry": round(((entry - price) / entry) * 100, 2),
        }
    if final_call == "SELL_CALL":
        exit_price = entry_zone["low"]
        price = round(metrics.support, 2)
        return {
            "price": price,
            "basis": "exit invalidation: a close back above broken support",
            "max_loss_pct_from_entry": round(
                ((price - exit_price) / exit_price) * 100, 2
            ),
        }
    return None


def _targets(
    final_call: TradeCallFinal,
    metrics: _Metrics,
    entry_zone: dict[str, Any] | None,
    stop_loss: dict[str, Any] | None,
    minimum_rr: float,
) -> list[dict[str, Any]]:
    # Long-only: exits have no short target; only entries carry targets.
    if (
        final_call != "BUY_CALL"
        or entry_zone is None
        or stop_loss is None
        or metrics.resistance is None
        or metrics.atr is None
    ):
        return []
    atr = metrics.atr
    entry = entry_zone["high"]
    risk = entry - stop_loss["price"]
    target_1 = max(metrics.resistance + atr, entry + risk)
    target_2 = max(metrics.resistance + (2 * atr), entry + (minimum_rr * risk))
    return [
        {
            "label": "T1",
            "price": round(target_1, 2),
            "basis": "nearest resistance plus ATR / 1R",
            "expected_gain_pct": round(((target_1 - entry) / entry) * 100, 2),
        },
        {
            "label": "T2",
            "price": round(target_2, 2),
            "basis": "next resistance extension / configured R multiple",
            "expected_gain_pct": round(((target_2 - entry) / entry) * 100, 2),
        },
    ]


def _risk_reward(
    final_call: TradeCallFinal,
    entry_zone: dict[str, Any] | None,
    stop_loss: dict[str, Any] | None,
    targets: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if (
        final_call != "BUY_CALL"
        or entry_zone is None
        or stop_loss is None
        or len(targets) < 2
    ):
        return None
    entry = entry_zone["high"]
    risk = entry - stop_loss["price"]
    reward_1 = targets[0]["price"] - entry
    reward_2 = targets[1]["price"] - entry
    return {
        "risk_per_share": round(risk, 2),
        "reward_to_t1": round(reward_1, 2),
        "reward_to_t2": round(reward_2, 2),
        "rr_to_t1": round(reward_1 / risk, 2) if risk > 0 else 0,
        "rr_to_t2": round(reward_2 / risk, 2) if risk > 0 else 0,
    }


def _score_breakdown(
    proposed: TradeCallFinal,
    verification_status: CheckStatus,
    policy_blocks: list[str],
) -> dict[str, int]:
    if proposed == "BUY_CALL":
        technical = 30
    elif proposed == "SELL_CALL":
        technical = -30
    elif proposed == "DATA_REJECTED":
        technical = 0
    else:
        technical = 5
    risk_reward = 10 if proposed in {"BUY_CALL", "SELL_CALL"} else -10
    source_quality = 15 if verification_status == "PASS" else -30
    if policy_blocks:
        risk_reward = -20
    return {
        "technical": technical,
        "risk_reward": risk_reward,
        "source_quality": source_quality,
        "total": technical + risk_reward + source_quality,
    }


def _confidence(
    score_breakdown: Mapping[str, int],
    verification_status: CheckStatus,
    feed: str,
    demo_label: str | None,
) -> tuple[int, list[str]]:
    notes: list[str] = []
    if demo_label:
        notes.append(f"{demo_label}: fixture bars and quote, not live market data.")
    if verification_status == "FAIL":
        return 0, notes
    score = max(0, min(100, 50 + score_breakdown["total"]))
    if feed == "iex" and score > MEDIUM_CONFIDENCE_MAX:
        score = MEDIUM_CONFIDENCE_MAX
        notes.append(
            "Liquidity and spread checks are IEX-derived, so confidence is capped "
            "at medium."
        )
    return score, notes


def _asset_source(account: AccountInputs) -> dict[str, Any]:
    return _source(
        field_name="asset_validation",
        source="ALPACA",
        timestamp=account.asset_validated_at,
        url_or_feed_id=account.asset_request_id,
        provider="ALPACA",
        feed=None,
        provider_request_ids=(account.asset_request_id,),
    )


def _source(
    *,
    field_name: str,
    source: str,
    timestamp: str,
    url_or_feed_id: str,
    provider: str | None,
    feed: str | None,
    provider_request_ids: Sequence[str],
) -> dict[str, Any]:
    return {
        "field": field_name,
        "source": source,
        "timestamp": timestamp,
        "url_or_feed_id": url_or_feed_id,
        "provider": provider,
        "feed": feed,
        "provider_request_ids": list(provider_request_ids),
    }


def _sources(
    inputs: TradeCallInputs,
    row: StoredFeatureRow,
    metrics: _Metrics,
) -> list[dict[str, Any]]:
    feature_source = "DEMO_FIXTURE" if inputs.demo_label else "MARKET_DAILY_FEATURES"
    row_id = (
        f"market_daily_features:{row.symbol}:{row.session_date}:{row.input_hash[:16]}"
    )
    sources = [_asset_source(inputs.account)]

    def feature(field_name: str, url: str = row_id) -> dict[str, Any]:
        return _source(
            field_name=field_name,
            source=feature_source,
            timestamp=row.computed_at,
            url_or_feed_id=url,
            provider=row.provider,
            feed=row.feed,
            provider_request_ids=row.provider_request_ids,
        )

    for name in TRACED_FEATURE_FIELDS:
        if row.value(name) is not None:
            sources.append(feature(name))
    if metrics.support is not None:
        sources.append(feature("support", f"{row_id}:{metrics.support_basis}"))
    if metrics.resistance is not None:
        sources.append(feature("resistance", f"{row_id}:{metrics.resistance_basis}"))
    if metrics.relative_volume is not None:
        sources.append(
            feature(
                "relative_volume", f"market_input_snapshots:{row.bars_snapshot_hash}"
            )
        )
    quote = inputs.quote
    if quote is not None:
        sources.append(
            _source(
                field_name="bid_ask",
                source="DEMO_FIXTURE" if inputs.demo_label else quote.source,
                timestamp=_normalized_timestamp(quote.timestamp),
                url_or_feed_id=quote.request_id or f"alpaca:{LATEST_QUOTE_ENDPOINT}",
                provider=quote.provider,
                feed=quote.feed,
                provider_request_ids=(quote.request_id,) if quote.request_id else (),
            )
        )
    return sources


def _derived_sources(
    inputs: TradeCallInputs,
    row: StoredFeatureRow,
    fields: Sequence[str],
) -> list[dict[str, Any]]:
    """Levels computed by the engine inherit the feature row's provenance."""

    return [
        _source(
            field_name=name,
            source="STAKES_TRADE_CALL_ENGINE",
            timestamp=iso_timestamp(inputs.now),
            url_or_feed_id=(
                f"trade_call_engine:v{TRADE_CALL_ENGINE_VERSION}:{row.input_hash[:16]}"
            ),
            provider=row.provider,
            feed=row.feed,
            provider_request_ids=row.provider_request_ids,
        )
        for name in fields
    ]


def _traced_fields(row: StoredFeatureRow, metrics: _Metrics) -> list[str]:
    fields = [name for name in TRACED_FEATURE_FIELDS if row.value(name) is not None]
    if metrics.support is not None:
        fields.append("support")
    if metrics.resistance is not None:
        fields.append("resistance")
    if metrics.relative_volume is not None:
        fields.append("relative_volume")
    if metrics.spread_pct is not None:
        fields.append("bid_ask")
    return fields


def _traceability_issues(
    sources: Sequence[Mapping[str, Any]],
    required_fields: Sequence[str],
) -> list[str]:
    by_field = {source["field"]: source for source in sources}
    issues: list[str] = []
    missing_ids: list[str] = []
    for name in required_fields:
        source = by_field.get(name)
        if source is None:
            issues.append(f"Numeric field {name} has no source record.")
            continue
        if not source.get("provider") or not source.get("feed"):
            issues.append(f"Source for {name} is missing its provider or feed.")
        try:
            parse_timestamp(str(source.get("timestamp", "")))
        except ValueError:
            issues.append(f"Source for {name} has no valid timestamp.")
        if not source.get("provider_request_ids"):
            missing_ids.append(name)
    if missing_ids:
        issues.append(
            "Provider request IDs are missing for: " + ", ".join(missing_ids) + "."
        )
    return issues


def _flag(
    failed_fields: Sequence[str], fields: set[str] | frozenset[str]
) -> CheckStatus:
    return "FAIL" if any(name in fields for name in failed_fields) else "PASS"


def _trade_thesis(final_call: TradeCallFinal, metrics: _Metrics) -> list[str]:
    if final_call == "BUY_CALL":
        return [
            "Price is above the 20-day average.",
            "The latest close broke prior resistance on elevated volume.",
            (
                "The proposed stop and targets reproduce against support, ATR, "
                "and R-multiple checks."
            ),
        ]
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


def _contrary_thesis(
    final_call: TradeCallFinal,
    metrics: _Metrics,
    blocked_reason_codes: list[str],
) -> list[str]:
    if blocked_reason_codes:
        return [f"Blocked by {reason_code}." for reason_code in blocked_reason_codes]
    if final_call == "BUY_CALL":
        return [
            "A failed breakout back below support would invalidate the setup.",
            f"RSI is {_display(metrics.rsi)}, so momentum may already be extended.",
        ]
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


def _agent_outputs(
    *,
    proposed: TradeCallFinal,
    verification_status: CheckStatus,
    blocked_reason_codes: list[str],
    feed: str | None,
    demo_label: str | None,
) -> list[dict[str, Any]]:
    market_reason_codes = (
        list(blocked_reason_codes) if proposed == "DATA_REJECTED" else []
    )
    if demo_label:
        market_reason_codes.append("DEMO_FIXTURE_DATA")
    risk_reason_codes = list(blocked_reason_codes)
    if feed is not None:
        risk_reason_codes.append(f"LIQUIDITY_FEED_{feed.upper()}")
    return [
        {
            "role": "planner",
            "status": "PASS",
            "summary": "Built single-ticker swing checklist for the POC scope.",
            "reason_codes": [],
        },
        {
            "role": "market_data",
            "status": "FAIL" if proposed == "DATA_REJECTED" else "PASS",
            "summary": "Validated ticker, stored daily features, and latest quote.",
            "reason_codes": market_reason_codes,
        },
        {
            "role": "technical",
            "status": "PASS" if proposed != "DATA_REJECTED" else "FAIL",
            "summary": (
                "Read stored SMA, RSI, ATR, swing support and resistance, and "
                "relative volume."
            ),
            "reason_codes": [],
        },
        {
            "role": "risk",
            "status": "FAIL" if blocked_reason_codes else "PASS",
            "summary": (
                "Checked spread, dollar-volume liquidity, account policy, "
                "position, stop, targets, and risk/reward."
            ),
            "reason_codes": risk_reason_codes,
        },
        {
            "role": "synthesis",
            "status": "PASS" if proposed != "DATA_REJECTED" else "FAIL",
            "summary": f"Proposed {proposed}.",
            "reason_codes": [],
        },
        {
            "role": "verifier",
            "status": verification_status,
            "summary": (
                "Checked session freshness, recomputed features from stored "
                "snapshots, and traced every numeric field to its source."
            ),
            "reason_codes": (
                [] if verification_status == "PASS" else list(blocked_reason_codes)
            ),
        },
        {
            "role": "explanation",
            "status": "PASS" if verification_status == "PASS" else "NOT_CONFIGURED",
            "summary": "Explanation is constrained to verified deterministic outputs.",
            "reason_codes": [],
        },
    ]


def _input_references(
    row: StoredFeatureRow,
    quote: LatestQuote | None,
) -> dict[str, Any]:
    return {
        "engine_version": TRADE_CALL_ENGINE_VERSION,
        "feature_row": {
            "provider": row.provider,
            "feed": row.feed,
            "adjustment": row.adjustment,
            "symbol": row.symbol,
            "session_date": row.session_date,
            "input_hash": row.input_hash,
            "bars_snapshot_hash": row.bars_snapshot_hash,
            "benchmark_snapshot_hash": row.benchmark_snapshot_hash,
            "request_fingerprint": row.request_fingerprint,
        },
        "quote": (
            {"request_id": quote.request_id, "timestamp": quote.timestamp}
            if quote is not None
            else None
        ),
    }


def _normalized_timestamp(value: str) -> str:
    try:
        return iso_timestamp(parse_timestamp(value))
    except ValueError:
        return value


def _display(value: float | None) -> str:
    return "n/a" if value is None else str(value)


def _round(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal | int | float) and not isinstance(value, bool):
        return float(value)
    return float(str(value))


def _date_text(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return date.fromisoformat(str(value)).isoformat()


def _mapping(payload: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = payload.get(key)
    if not isinstance(value, Mapping):
        raise ValueError(f"TRADE_CALL_ACCOUNT_INPUTS_{key.upper()}_REQUIRED")
    return value


def _bool(payload: Mapping[str, Any], key: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"TRADE_CALL_ACCOUNT_INPUTS_{key.upper()}_INVALID")
    return value


def _finite(payload: Mapping[str, Any], key: str) -> float:
    try:
        return _finite_value(payload.get(key))
    except ValueError as error:
        raise ValueError(f"TRADE_CALL_ACCOUNT_INPUTS_{key.upper()}_INVALID") from error


def _finite_value(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("TRADE_CALL_ACCOUNT_INPUTS_NUMBER_INVALID")
    if not math.isfinite(value):
        raise ValueError("TRADE_CALL_ACCOUNT_INPUTS_NUMBER_INVALID")
    return float(value)


def _positive_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("TRADE_CALL_ACCOUNT_INPUTS_TOLERANCE_INVALID")
    return value


def _text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"TRADE_CALL_ACCOUNT_INPUTS_{key.upper()}_REQUIRED")
    return value
