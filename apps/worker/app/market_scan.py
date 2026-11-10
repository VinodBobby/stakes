"""Daily market scan: reproducible filters, ranked candidates, and fan-out.

Each run records its universe, every filter with its value, every exclusion
with its reason code, the match count, the regime, and the ranked candidates.
Filters are never relaxed to fill the list; an empty result is valid. Finalists
are sent to the existing verified trade-call job, which computes the call and
writes the plan and audit events. Nothing here places, stages, or modifies
orders.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_market_signals import DailyBar
from stakes_market_signals.regime import (
    REGIME_NOT_CONFIGURED,
    REGIME_SNAPSHOT_SQL,
    RegimeSnapshot,
    regime_effects,
    regime_for_session,
    regime_missing_inputs,
    regime_snapshot_from_mapping,
)
from stakes_market_signals.scan import (
    DEFAULT_MAX_FINALISTS,
    FILTER_OVERRIDE_BOUNDS,
    MARKET_SCAN_JOB_NAME,
    MARKET_SCAN_QUEUE,
    MAX_ATR_PCT,
    MAX_FINALISTS_LIMIT,
    MIN_ATR_PCT,
    MIN_CLOSE,
    market_scan_job_id,
    market_scan_request_key,
)
from stakes_market_signals.scan import (
    market_scan_run_id as shared_market_scan_run_id,
)
from stakes_market_signals.setups import (
    DEFAULT_SETUP_PARAMETERS,
    SetupInputs,
    evaluate_setups,
    is_extended,
    reward_risk,
    structural_targets,
)
from stakes_market_signals.trade_call import (
    DEFAULT_MINIMUM_DOLLAR_VOLUME,
    INPUT_SNAPSHOTS_SQL,
    UNKNOWN_FEED_MINIMUM_DOLLAR_VOLUME,
    AccountInputs,
    StoredFeatureRow,
    StoredSnapshot,
    feature_row_from_mapping,
    iso_timestamp,
    snapshot_from_mapping,
    trade_call_run_id,
)
from stakes_market_signals.trade_call_enqueue import (
    DEFAULT_MINIMUM_RR,
    RISK_POLICY_DEFAULT,
    RISK_POLICY_PERSISTED,
    PortfolioPosition,
    PortfolioState,
    default_risk_policy,
    effective_policy_limits,
    trade_call_account_inputs,
    trade_call_job_envelope,
)
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope, WorkerJobPayloadError, stream_queue_name
from app.market_calendar import MarketCalendar
from app.market_data_ingestion import PUBLISH_ONCE_SCRIPT, MarketDataQueueClient
from app.universes import UnknownUniverseError, resolve_universe

DEFAULT_TRADE_CALL_QUEUE = "stakes:strategy_validation"
MARKER_TTL_SECONDS = 21 * 24 * 60 * 60
SUPPORTED_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")
SESSION_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MARKET_SCAN_PAYLOAD_FIELDS = frozenset(
    {"session_date", "universe_id", "max_finalists", "filter_overrides"}
)
LIQUIDITY_LABELS: Mapping[str, str] = {
    "sip": "SIP consolidated volume",
    "iex": "IEX-derived; provisional until calibrated",
    "static": "static fixture data",
}

# Exclusion reason codes, in filter order.
STALE_DATA = "STALE_DATA"
PRICE_BELOW_MIN = "PRICE_BELOW_MIN"
LIQUIDITY_BELOW_MIN = "LIQUIDITY_BELOW_MIN"
INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
VOLATILITY_OUT_OF_RANGE = "VOLATILITY_OUT_OF_RANGE"
NO_SETUP = "NO_SETUP"
EXTENDED = "EXTENDED"
REGIME_RISK_OFF = "REGIME_RISK_OFF"
EVENT_NOT_CONFIGURED = "NOT_CONFIGURED"
EVENT_FLAG_RANK = {"NONE": 0, EVENT_NOT_CONFIGURED: 1, "EARNINGS_IN_WINDOW": 2}

logger = logging.getLogger(__name__)


class MarketScanPayloadError(WorkerJobPayloadError):
    """Non-retryable market scan payload validation failure."""


class MarketDataNotReadyError(Exception):
    """Retryable: market data or regime not yet available for this session."""


@dataclass(frozen=True)
class MarketScanRequest:
    session_date: str
    universe_id: str
    max_finalists: int = DEFAULT_MAX_FINALISTS
    filter_overrides: Mapping[str, float] = field(default_factory=dict)


def validate_market_scan_payload(payload: Mapping[str, Any]) -> MarketScanRequest:
    unknown = sorted(set(payload) - MARKET_SCAN_PAYLOAD_FIELDS)
    if unknown:
        raise MarketScanPayloadError(
            "Market scan payload contains unknown fields: " + ", ".join(unknown)
        )
    session_date = payload.get("session_date")
    if not isinstance(session_date, str) or not SESSION_DATE_PATTERN.fullmatch(
        session_date
    ):
        raise MarketScanPayloadError("Market scan session_date must be YYYY-MM-DD")
    try:
        date.fromisoformat(session_date)
    except ValueError as error:
        raise MarketScanPayloadError("Market scan session_date is invalid") from error
    universe_id = payload.get("universe_id")
    if not isinstance(universe_id, str) or not universe_id:
        raise MarketScanPayloadError("Market scan universe_id is required")
    try:
        resolve_universe(universe_id)
    except UnknownUniverseError as error:
        raise MarketScanPayloadError(str(error)) from error
    max_finalists = payload.get("max_finalists", DEFAULT_MAX_FINALISTS)
    if (
        isinstance(max_finalists, bool)
        or not isinstance(max_finalists, int)
        or not 1 <= max_finalists <= MAX_FINALISTS_LIMIT
    ):
        raise MarketScanPayloadError(
            f"Market scan max_finalists must be an integer from 1 to "
            f"{MAX_FINALISTS_LIMIT}"
        )
    return MarketScanRequest(
        session_date=session_date,
        universe_id=universe_id,
        max_finalists=max_finalists,
        filter_overrides=_filter_overrides(payload.get("filter_overrides")),
    )


def _filter_overrides(raw: object) -> dict[str, float]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise MarketScanPayloadError("Market scan filter_overrides must be an object")
    overrides: dict[str, float] = {}
    for name, value in raw.items():
        bounds = FILTER_OVERRIDE_BOUNDS.get(name)
        if bounds is None:
            raise MarketScanPayloadError(
                f"Market scan filter override {name} is not supported"
            )
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
            or not bounds[0] <= value <= bounds[1]
        ):
            raise MarketScanPayloadError(
                f"Market scan filter override {name} must be between "
                f"{bounds[0]} and {bounds[1]}"
            )
        overrides[name] = float(value)
    if overrides.get("min_atr_pct", MIN_ATR_PCT) > overrides.get(
        "max_atr_pct", MAX_ATR_PCT
    ):
        raise MarketScanPayloadError(
            "Market scan filter override min_atr_pct exceeds max_atr_pct"
        )
    return overrides


def market_scan_run_id(platform_account_id: str, request: MarketScanRequest) -> str:
    return shared_market_scan_run_id(
        platform_account_id,
        session_date=request.session_date,
        universe_id=request.universe_id,
        max_finalists=request.max_finalists,
        filter_overrides=request.filter_overrides,
    )


@dataclass(frozen=True)
class ScanFilters:
    min_close: float = MIN_CLOSE
    min_atr_pct: float = MIN_ATR_PCT
    max_atr_pct: float = MAX_ATR_PCT
    min_avg_dollar_volume_20: float | None = None

    @classmethod
    def from_overrides(cls, overrides: Mapping[str, float]) -> ScanFilters:
        return cls(
            min_close=overrides.get("min_close", MIN_CLOSE),
            min_atr_pct=overrides.get("min_atr_pct", MIN_ATR_PCT),
            max_atr_pct=overrides.get("max_atr_pct", MAX_ATR_PCT),
            min_avg_dollar_volume_20=overrides.get("min_avg_dollar_volume_20"),
        )

    def liquidity_threshold(self, feed: str) -> float:
        default = DEFAULT_MINIMUM_DOLLAR_VOLUME.get(
            feed, UNKNOWN_FEED_MINIMUM_DOLLAR_VOLUME
        )
        if self.min_avg_dollar_volume_20 is None:
            return default
        return max(default, self.min_avg_dollar_volume_20)


@dataclass(frozen=True)
class ScanResult:
    feed: str | None
    regime: str
    filters: dict[str, Any]
    candidates: list[dict[str, Any]]
    exclusions: list[dict[str, Any]]
    finalists: list[str]

    @property
    def match_count(self) -> int:
        return len(self.candidates)


def evaluate_scan(
    *,
    symbols: Sequence[str],
    rows: Mapping[str, StoredFeatureRow],
    snapshots: Mapping[str, StoredSnapshot],
    session_date: str,
    latest_session: str | None,
    regime_snapshot: RegimeSnapshot | None,
    filters: ScanFilters,
    max_finalists: int,
) -> ScanResult:
    """Apply the hard filters in order, then rank the matches.

    Each excluded symbol carries the first filter it failed. The relative
    strength percentile is ranked within the universe rows that are fresh for
    the session. Without a snapshot for the session the regime is
    ``not_configured`` and takes the neutral effects.
    """

    regime = regime_for_session(regime_snapshot, session_date)
    effects = regime_effects(regime)
    effective_rr = DEFAULT_MINIMUM_RR + effects.min_rr_increase
    fresh = {
        symbol: row
        for symbol, row in rows.items()
        if symbol in symbols
        and row.data_status == "fresh"
        and row.session_date == session_date
    }
    population = sorted(
        value for row in fresh.values() if (value := row.value("rs_spy_60")) is not None
    )
    feeds = sorted({row.feed for row in fresh.values()})
    exclusions: list[dict[str, Any]] = []
    matches: list[dict[str, Any]] = []

    def exclude(
        symbol: str,
        code: str,
        detail: str,
        value: object = None,
        row: StoredFeatureRow | None = None,
    ) -> None:
        exclusions.append(
            {
                "symbol": symbol,
                "reason_code": code,
                "detail": detail,
                "value": value,
                "input_hash": row.input_hash if row is not None else None,
                "bars_snapshot_hash": (
                    row.bars_snapshot_hash if row is not None else None
                ),
            }
        )

    for symbol in sorted(set(symbols)):
        row = rows.get(symbol)
        if row is None:
            exclude(symbol, STALE_DATA, "NO_FEATURE_ROW_FOR_SESSION", row=None)
            continue
        if row.session_date != session_date:
            exclude(
                symbol,
                STALE_DATA,
                "FEATURE_ROW_SESSION_MISMATCH",
                row.session_date,
                row,
            )
            continue
        if latest_session is None or session_date != latest_session:
            exclude(
                symbol,
                STALE_DATA,
                "SESSION_NOT_LATEST_COMPLETED",
                latest_session,
                row,
            )
            continue
        if row.data_status != "fresh":
            exclude(
                symbol,
                STALE_DATA,
                f"DATA_STATUS_{row.data_status.upper()}",
                row=row,
            )
            continue
        if row.close < filters.min_close:
            exclude(symbol, PRICE_BELOW_MIN, "CLOSE_BELOW_MINIMUM", row.close, row)
            continue
        dollar_volume = row.value("avg_dollar_volume_20")
        if dollar_volume is None or dollar_volume < filters.liquidity_threshold(
            row.feed
        ):
            exclude(
                symbol,
                LIQUIDITY_BELOW_MIN,
                f"AVG_DOLLAR_VOLUME_20_BELOW_{row.feed.upper()}_MINIMUM",
                dollar_volume,
                row,
            )
            continue
        if row.value("sma_200") is None:
            exclude(symbol, INSUFFICIENT_HISTORY, "SMA_200_UNAVAILABLE", row=row)
            continue
        atr_pct = row.value("atr_pct")
        if atr_pct is None or not filters.min_atr_pct <= atr_pct <= filters.max_atr_pct:
            exclude(
                symbol, VOLATILITY_OUT_OF_RANGE, "ATR_PCT_OUT_OF_RANGE", atr_pct, row
            )
            continue
        snapshot = snapshots.get(row.bars_snapshot_hash)
        if snapshot is None:
            exclude(symbol, NO_SETUP, "INPUT_SNAPSHOT_MISSING", row=row)
            continue
        inputs = _setup_inputs(row, snapshot.bars)
        evaluations = evaluate_setups(inputs, DEFAULT_SETUP_PARAMETERS)
        match = next((item.match for item in evaluations if item.match), None)
        if match is None:
            exclude(
                symbol,
                NO_SETUP,
                ",".join(str(item.reason_code) for item in evaluations),
                row=row,
            )
            continue
        if is_extended(inputs, DEFAULT_SETUP_PARAMETERS):
            exclude(symbol, EXTENDED, "EXTENDED_FROM_SMA20", match.setup_type, row)
            continue
        if effects.blocks_new_entries:
            exclude(
                symbol, REGIME_RISK_OFF, "NEW_ENTRIES_BLOCKED", match.setup_type, row
            )
            continue
        entry = round(match.entry_high, 2)
        stop = round(match.invalidation_price, 2)
        targets = structural_targets(
            entry=entry,
            stop=stop,
            bars=snapshot.bars,
            high_52w=row.value("high_52w"),
            measured_move=match.measured_move,
            minimum_rr=effective_rr,
            wing=DEFAULT_SETUP_PARAMETERS.swing_wing,
        )
        rr = reward_risk(entry, stop, targets)
        rs = row.value("rs_spy_60")
        matches.append(
            {
                "symbol": symbol,
                "setup_present": True,
                "setup_type": match.setup_type,
                "rs_spy_60": rs,
                "rs_spy_60_percentile": _percentile(population, rs),
                "reward_risk_to_t1": rr["rr_to_t1"] if rr else None,
                "atr_pct": atr_pct,
                "avg_dollar_volume_20": dollar_volume,
                "event_flag": EVENT_NOT_CONFIGURED,
                "close": row.close,
                "entry_low": round(match.entry_low, 2),
                "entry_high": entry,
                "invalidation_price": stop,
                "feed": row.feed,
                "liquidity_basis": LIQUIDITY_LABELS.get(row.feed, row.feed),
                "input_hash": row.input_hash,
                "bars_snapshot_hash": row.bars_snapshot_hash,
            }
        )

    candidates = sorted(matches, key=_rank_key)
    for index, candidate in enumerate(candidates, start=1):
        candidate["rank"] = index
    finalists = [candidate["symbol"] for candidate in candidates[:max_finalists]]
    feed = Counter(row.feed for row in fresh.values()).most_common(1)
    return ScanResult(
        feed=feed[0][0] if feed else None,
        regime=regime,
        filters=_filter_record(
            filters,
            session_date=session_date,
            latest_session=latest_session,
            regime=regime,
            regime_snapshot=regime_snapshot,
            effective_rr=effective_rr,
            feeds=feeds,
            max_finalists=max_finalists,
        ),
        candidates=candidates,
        exclusions=exclusions,
        finalists=finalists,
    )


def _rank_key(candidate: Mapping[str, Any]) -> tuple[Any, ...]:
    percentile = candidate["rs_spy_60_percentile"]
    rr = candidate["reward_risk_to_t1"]
    return (
        0 if candidate["setup_present"] else 1,
        -percentile if percentile is not None else math.inf,
        -rr if rr is not None else math.inf,
        candidate["atr_pct"],
        -candidate["avg_dollar_volume_20"],
        EVENT_FLAG_RANK.get(candidate["event_flag"], len(EVENT_FLAG_RANK)),
        candidate["symbol"],
    )


def _percentile(population: Sequence[float], value: float | None) -> float | None:
    """Share of the universe at or below ``value``, as a percentage."""

    if value is None or not population:
        return None
    return round(
        sum(1 for item in population if item <= value) / len(population) * 100, 2
    )


def _setup_inputs(row: StoredFeatureRow, bars: Sequence[DailyBar]) -> SetupInputs:
    return SetupInputs(
        session_date=row.session_date,
        close=row.close,
        sma_20=row.value("sma_20"),
        sma_50=row.value("sma_50"),
        sma_200=row.value("sma_200"),
        atr_14=row.value("atr_14"),
        avg_volume_20=row.value("avg_volume_20"),
        high_52w=row.value("high_52w"),
        bars=tuple(bars),
    )


def _filter_record(
    filters: ScanFilters,
    *,
    session_date: str,
    latest_session: str | None,
    regime: str,
    regime_snapshot: RegimeSnapshot | None,
    effective_rr: float,
    feeds: Sequence[str],
    max_finalists: int,
) -> dict[str, Any]:
    effects = regime_effects(regime)
    applied = (
        regime_snapshot is not None and regime_snapshot.session_date == session_date
    )
    return {
        "data": {
            "data_status": "fresh",
            "session_date": session_date,
            "latest_completed_session": latest_session,
        },
        "min_close": filters.min_close,
        "liquidity": {
            "field": "avg_dollar_volume_20",
            "feed_defaults": dict(DEFAULT_MINIMUM_DOLLAR_VOLUME),
            "override": filters.min_avg_dollar_volume_20,
            "applied": {feed: filters.liquidity_threshold(feed) for feed in feeds},
            "labels": {feed: LIQUIDITY_LABELS.get(feed, feed) for feed in feeds},
        },
        "sma_200": "not_null",
        "atr_pct": {"min": filters.min_atr_pct, "max": filters.max_atr_pct},
        "setup": {
            "required": True,
            "not_extended": True,
            "extension_max_atr": DEFAULT_SETUP_PARAMETERS.extension_max_atr,
            "parameters_version": DEFAULT_SETUP_PARAMETERS.version,
        },
        "regime": {
            "regime": regime,
            "blocks_new_entries": effects.blocks_new_entries,
            "min_rr_increase": effects.min_rr_increase,
            "size_multiplier": effects.size_multiplier,
            "missing_inputs": regime_missing_inputs(regime_snapshot, session_date),
            "snapshot": regime_snapshot.as_dict() if applied else None,
        },
        "minimum_rr": effective_rr,
        "ranking": [
            "setup_present",
            "rs_spy_60_percentile desc",
            "reward_risk_to_t1 desc",
            "atr_pct asc",
            "avg_dollar_volume_20 desc",
            "event_flag",
        ],
        "max_finalists": max_finalists,
    }


@dataclass(frozen=True)
class PortfolioHolding:
    symbol: str
    quantity: float | None
    market_value: float


@dataclass(frozen=True)
class PortfolioView:
    as_of: str | None
    total_equity: float | None
    cash_balance: float | None
    holdings: tuple[PortfolioHolding, ...]

    def held_symbols(self) -> list[str]:
        return sorted(
            {
                holding.symbol
                for holding in self.holdings
                if (holding.quantity or 0) > 0 or holding.market_value > 0
            }
        )


@dataclass(frozen=True)
class ScanAccountContext:
    settings: Mapping[str, Any]
    portfolio: PortfolioView | None
    risk_policy: Mapping[str, Any] | None


def account_universe(
    universe_id: str,
    context: ScanAccountContext,
) -> tuple[list[str], dict[str, Any]]:
    """Platform universe plus the watchlist plus symbols held in the account."""

    base = resolve_universe(universe_id)
    raw_watchlist = context.settings.get("recommendation_watchlist") or []
    watchlist: set[str] = set()
    invalid: list[str] = []
    if isinstance(raw_watchlist, list):
        for item in raw_watchlist:
            symbol = item.strip().upper() if isinstance(item, str) else ""
            if SUPPORTED_SYMBOL_PATTERN.fullmatch(symbol):
                watchlist.add(symbol)
            else:
                invalid.append(str(item))
    held = [
        symbol
        for symbol in (context.portfolio.held_symbols() if context.portfolio else [])
        if SUPPORTED_SYMBOL_PATTERN.fullmatch(symbol)
    ]
    symbols = sorted({*base, *watchlist, *held})
    return symbols, {
        "universe_id": universe_id,
        "platform_default_size": len(base),
        "watchlist": sorted(watchlist),
        "held": held,
        "invalid_watchlist_entries": invalid,
        "portfolio_as_of": context.portfolio.as_of if context.portfolio else None,
    }


class ScanMarketInputs(Protocol):
    def feature_rows(
        self, symbols: Sequence[str], session_date: str
    ) -> dict[str, StoredFeatureRow]: ...

    def snapshots(
        self, snapshot_hashes: Sequence[str]
    ) -> dict[str, StoredSnapshot]: ...

    def regime(self, session_date: str) -> RegimeSnapshot | None: ...


class ScanAccountSource(Protocol):
    def context(self, platform_account_id: str) -> ScanAccountContext: ...

    def enabled_accounts(self) -> list[str]: ...


class MarketScanStore(Protocol):
    def completed(
        self, platform_account_id: str, scan_run_id: str
    ) -> dict[str, Any] | None: ...

    def save_completed(
        self, record: dict[str, Any], audit: dict[str, Any]
    ) -> dict[str, Any]: ...

    def record_fan_out(
        self,
        platform_account_id: str,
        scan_run_id: str,
        fan_out: list[dict[str, Any]],
    ) -> None: ...

    def mark_failed(self, record: dict[str, Any], error_code: str) -> None: ...


@dataclass(frozen=True)
class AssetValidation:
    validated_at: str
    request_id: str


class AssetValidator(Protocol):
    def validate(self, symbol: str) -> AssetValidation: ...


class UnavailableAssetValidator:
    def __init__(self, reason: str = "ASSET_VALIDATION_UNAVAILABLE") -> None:
        self.reason = reason

    def validate(self, symbol: str) -> AssetValidation:
        raise ValueError(self.reason)


class AlpacaPaperAssetValidator:
    """Tradable US equity check against Alpaca's paper assets endpoint."""

    def __init__(self, now: Callable[[], datetime] | None = None) -> None:
        self.now = now or (lambda: datetime.now(UTC))

    def validate(self, symbol: str) -> AssetValidation:
        from app.alpaca import ALPACA_ALLOWED_TRADING_HOSTS, load_alpaca_settings

        credentials = load_alpaca_settings().paper
        if not credentials.is_configured():
            raise ValueError("ALPACA_PAPER_CREDENTIALS_REQUIRED")
        if urlparse(credentials.api_url).hostname not in ALPACA_ALLOWED_TRADING_HOSTS:
            raise ValueError("ALPACA_TRADING_ENDPOINT_INVALID")
        request = Request(
            f"{credentials.api_url.rstrip('/')}/v2/assets/{quote(symbol)}",
            headers=credentials.auth_headers(),
            method="GET",
        )
        try:
            with urlopen(request, timeout=credentials.request_timeout_seconds) as reply:
                request_id = reply.headers.get("X-Request-ID")
                payload = json.load(reply)
        except HTTPError as error:
            if error.code == 404:
                raise ValueError("ASSET_NOT_FOUND") from error
            raise ValueError("ALPACA_ASSET_PROVIDER_ERROR") from error
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
            raise ValueError("ALPACA_ASSET_PROVIDER_ERROR") from error
        if not isinstance(payload, Mapping):
            raise ValueError("ALPACA_ASSET_RESPONSE_INVALID")
        if (
            payload.get("class") != "us_equity"
            or payload.get("status") != "active"
            or payload.get("tradable") is not True
        ):
            raise ValueError("ASSET_UNSUPPORTED")
        return AssetValidation(
            validated_at=iso_timestamp(self.now()),
            request_id=str(request_id or f"alpaca-assets-paper-{symbol.lower()}"),
        )


def default_asset_validator() -> AssetValidator:
    from app.alpaca import _static_data_enabled

    if _static_data_enabled():
        return UnavailableAssetValidator("STATIC_ASSET_VALIDATION_NOT_AVAILABLE")
    return AlpacaPaperAssetValidator()


@dataclass(frozen=True)
class FinalistAccountInputs:
    inputs: AccountInputs
    risk_policy_source: str


def finalist_account_inputs(
    symbol: str,
    context: ScanAccountContext,
    assets: AssetValidator,
    *,
    now: datetime,
) -> FinalistAccountInputs | str:
    """Trade-call account inputs for a finalist, or the reason they are missing.

    The policy, its strategy caps, and the sizing come from the same shared
    functions as the API's trade-call enqueue. Without a stored policy the
    account takes the default policy. The platform account's display limits
    live in Supabase, which the worker cannot read, so that default uses the
    platform fallbacks.
    """

    if context.risk_policy is not None:
        source = RISK_POLICY_PERSISTED
        policy: dict[str, Any] = dict(context.risk_policy)
    else:
        source = RISK_POLICY_DEFAULT
        policy = default_risk_policy({})
    supported = [
        str(item).upper()
        for item in context.settings.get("supported_strategy_symbols") or []
    ]
    if supported:
        if symbol not in supported:
            return "ASSET_NOT_FOUND"
        asset = AssetValidation(
            validated_at=iso_timestamp(now),
            request_id=f"account-supported-symbol-{symbol.lower()}",
        )
    else:
        try:
            asset = assets.validate(symbol)
        except ValueError as error:
            return str(error) or "ASSET_VALIDATION_UNAVAILABLE"
    portfolio = context.portfolio
    try:
        policy.update(effective_policy_limits(policy))
        inputs = trade_call_account_inputs(
            symbol,
            policy,
            asset_validated_at=asset.validated_at,
            asset_request_id=asset.request_id,
            portfolio=(
                PortfolioState(
                    as_of=portfolio.as_of,
                    total_equity=portfolio.total_equity,
                    cash_balance=portfolio.cash_balance,
                    holdings=tuple(
                        PortfolioPosition(
                            symbol=holding.symbol,
                            holding_type="stock",
                            quantity=holding.quantity,
                            market_value=holding.market_value,
                        )
                        for holding in portfolio.holdings
                    ),
                )
                if portfolio is not None
                else None
            ),
        )
    except (KeyError, TypeError, ValueError):
        return "RISK_POLICY_INVALID"
    return FinalistAccountInputs(inputs, source)


class TradeCallFanOut:
    """Publish one verified trade-call job per finalist, at most once each."""

    def __init__(
        self,
        *,
        queue_client: MarketDataQueueClient,
        assets: AssetValidator,
        queue_name: str = DEFAULT_TRADE_CALL_QUEUE,
        stream_maxlen: int = 10_000,
    ) -> None:
        self.queue_client = queue_client
        self.assets = assets
        self.queue_name = queue_name
        self.stream_maxlen = stream_maxlen

    def enqueue(
        self,
        envelope: WorkerJobEnvelope,
        *,
        scan_run_id: str,
        session_date: str,
        finalists: Sequence[str],
        context: ScanAccountContext,
        now: datetime,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for symbol in finalists:
            resolved = finalist_account_inputs(symbol, context, self.assets, now=now)
            if isinstance(resolved, str):
                results.append(
                    {"symbol": symbol, "status": "skipped", "reason_code": resolved}
                )
                continue
            job = build_finalist_trade_call_job(
                envelope,
                scan_run_id=scan_run_id,
                session_date=session_date,
                symbol=symbol,
                account_inputs=resolved.inputs,
                queue_name=self.queue_name,
            )
            published = self.queue_client.eval(
                PUBLISH_ONCE_SCRIPT,
                2,
                stream_queue_name(self.queue_name),
                f"stakes:market-scan:fan-out:{job['request_key']}",
                str(self.stream_maxlen),
                str(job["job_id"]),
                json.dumps(job, sort_keys=True),
                str(MARKER_TTL_SECONDS),
            )
            results.append(
                {
                    "symbol": symbol,
                    "status": "enqueued" if int(published or 0) == 1 else "duplicate",
                    "reason_code": None,
                    "run_id": job["payload"]["run_id"],
                    "job_id": job["job_id"],
                    "request_key": job["request_key"],
                    "risk_policy_source": resolved.risk_policy_source,
                }
            )
        return results


def finalist_request_key(
    platform_account_id: str, scan_run_id: str, symbol: str
) -> str:
    return f"{platform_account_id}:{scan_run_id}:{symbol}"


def build_finalist_trade_call_job(
    envelope: WorkerJobEnvelope,
    *,
    scan_run_id: str,
    session_date: str,
    symbol: str,
    account_inputs: AccountInputs,
    queue_name: str = DEFAULT_TRADE_CALL_QUEUE,
) -> dict[str, Any]:
    """The API's trade-call envelope, keyed to the finalist, plus ``scan_run_id``."""

    platform_account_id = envelope.platform_account_id
    return trade_call_job_envelope(
        platform_account_id=platform_account_id,
        run_id=trade_call_run_id(
            platform_account_id,
            symbol,
            session_date=session_date,
            nonce=hashlib.sha256(scan_run_id.encode()).hexdigest()[:8],
        ),
        ticker=symbol,
        account_inputs=account_inputs,
        request_key=finalist_request_key(platform_account_id, scan_run_id, symbol),
        queue_name=queue_name,
        requested_by_user_id=envelope.requested_by_user_id,
        trace_id=f"{envelope.trace_id}:{symbol.lower()}",
        correlation_id=envelope.effective_correlation_id,
        environment=envelope.environment,
        extra_payload={"scan_run_id": scan_run_id},
    )


class MarketScanHandler:
    """Run one account's scan for a session and fan finalists out."""

    def __init__(
        self,
        *,
        market: ScanMarketInputs,
        accounts: ScanAccountSource,
        store: MarketScanStore,
        fan_out: TradeCallFanOut,
        calendar: MarketCalendar,
        now: Callable[[], datetime] | None = None,
        post_close_delay: timedelta = timedelta(minutes=30),
    ) -> None:
        self.market = market
        self.accounts = accounts
        self.store = store
        self.fan_out = fan_out
        self.calendar = calendar
        self.now = now or (lambda: datetime.now(UTC))
        self.post_close_delay = post_close_delay

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        if envelope.job_name != MARKET_SCAN_JOB_NAME:
            raise MarketScanPayloadError("Market scan handler received another job")
        request = validate_market_scan_payload(envelope.payload)
        platform_account_id = envelope.platform_account_id
        run_id = market_scan_run_id(platform_account_id, request)
        context = self.accounts.context(platform_account_id)
        started = self.now()
        record = self.store.completed(platform_account_id, run_id)
        if record is None:
            base = _base_record(envelope, request, run_id, started)
            try:
                record = self._scan(envelope, request, base, context, started)
            except Exception as error:
                self.store.mark_failed(base, _error_code(error))
                raise
            record = self.store.save_completed(record, market_scan_audit_event(record))
        fan_out = self.fan_out.enqueue(
            envelope,
            scan_run_id=run_id,
            session_date=request.session_date,
            finalists=record["finalists"],
            context=context,
            now=self.now(),
        )
        self.store.record_fan_out(platform_account_id, run_id, fan_out)
        return {
            "kind": MARKET_SCAN_JOB_NAME,
            "status": "completed",
            "scan_run_id": run_id,
            "session_date": request.session_date,
            "regime": record["regime"],
            "universe_size": record["universe_size"],
            "match_count": record["match_count"],
            "finalists": list(record["finalists"]),
            "fan_out": {
                status: sum(1 for item in fan_out if item["status"] == status)
                for status in ("enqueued", "duplicate", "skipped")
            },
        }

    def _scan(
        self,
        envelope: WorkerJobEnvelope,
        request: MarketScanRequest,
        base: dict[str, Any],
        context: ScanAccountContext,
        started: datetime,
    ) -> dict[str, Any]:
        symbols, sources = account_universe(request.universe_id, context)
        latest = self.calendar.latest_completed_session(
            started, delay=self.post_close_delay
        )
        rows = self.market.feature_rows(symbols, request.session_date)
        hashes = sorted({row.bars_snapshot_hash for row in rows.values()})
        snapshots = self.market.snapshots(hashes)
        regime_snapshot = self.market.regime(request.session_date)
        if (
            latest is not None
            and request.session_date == latest.session_date.isoformat()
            and regime_snapshot is None
        ):
            raise MarketDataNotReadyError("MARKET_DATA_NOT_READY")
        result = evaluate_scan(
            symbols=symbols,
            rows=rows,
            snapshots=snapshots,
            session_date=request.session_date,
            latest_session=latest.session_date.isoformat() if latest else None,
            regime_snapshot=regime_snapshot,
            filters=ScanFilters.from_overrides(request.filter_overrides),
            max_finalists=request.max_finalists,
        )
        return {
            **base,
            "universe_size": len(symbols),
            "universe_sources": sources,
            "feed": result.feed or (regime_snapshot.feed if regime_snapshot else None),
            "regime": result.regime,
            "regime_inputs_hash": (
                regime_snapshot.inputs_hash
                if regime_snapshot is not None
                and result.regime != REGIME_NOT_CONFIGURED
                else None
            ),
            "filters": result.filters,
            "match_count": result.match_count,
            "exclusions": result.exclusions,
            "candidates": result.candidates,
            "finalists": result.finalists,
            "status": "completed",
            "completed_at": iso_timestamp(self.now()),
        }


def _base_record(
    envelope: WorkerJobEnvelope,
    request: MarketScanRequest,
    run_id: str,
    started: datetime,
) -> dict[str, Any]:
    return {
        "id": run_id,
        "platform_account_id": envelope.platform_account_id,
        "session_date": request.session_date,
        "universe_id": request.universe_id,
        "universe_size": None,
        "universe_sources": {},
        "feed": None,
        "regime": None,
        "regime_inputs_hash": None,
        "max_finalists": request.max_finalists,
        "filter_overrides": dict(request.filter_overrides),
        "filters": {},
        "match_count": None,
        "exclusions": [],
        "candidates": [],
        "finalists": [],
        "fan_out": [],
        "status": "running",
        "requested_by_user_id": envelope.requested_by_user_id,
        "job_id": envelope.job_id,
        "request_key": envelope.request_key,
        "started_at": iso_timestamp(started),
        "completed_at": None,
    }


def market_scan_audit_event(record: Mapping[str, Any]) -> dict[str, Any]:
    """``market_scan.completed`` in the worker's audit event shape."""

    outcome = "succeeded"
    key_parts = [
        record["platform_account_id"],
        "market_scan.completed",
        "scan_run",
        record["id"],
        outcome,
        record["completed_at"],
    ]
    suffix = hashlib.sha256("|".join(key_parts).encode()).hexdigest()[:16]
    reason_codes = [
        "MARKET_SCAN_COMPLETED",
        f"REGIME_{str(record['regime']).upper()}",
    ]
    if not record["candidates"]:
        reason_codes.append("MARKET_SCAN_NO_MATCHES")
    return {
        "audit_event_id": f"aud-{suffix}",
        "platform_account_id": record["platform_account_id"],
        "actor_type": "service",
        "actor_id": "stakes-worker",
        "action": "market_scan.completed",
        "object_type": "scan_run",
        "object_id": record["id"],
        "outcome": outcome,
        "reason_codes": reason_codes,
        "reason": None,
        "evidence_fingerprint": record.get("regime_inputs_hash"),
        "policy_version": None,
        "policy_evaluated_inputs": {
            "session_date": record["session_date"],
            "universe_id": record["universe_id"],
            "universe_size": record["universe_size"],
            "match_count": record["match_count"],
            "finalists": list(record["finalists"]),
        },
        "policy_audit_evidence": None,
        "test_run_id": None,
        "request_metadata": None,
        "idempotency_key": f"audit:{suffix}",
        "occurred_at": record["completed_at"],
        "error": None,
    }


class MemoryScanMarketInputs:
    def __init__(
        self,
        rows: Mapping[str, StoredFeatureRow] | None = None,
        snapshots: Mapping[str, StoredSnapshot] | None = None,
        regimes: Mapping[str, RegimeSnapshot] | None = None,
    ) -> None:
        self.rows = dict(rows or {})
        self.stored_snapshots = dict(snapshots or {})
        self.regimes = dict(regimes or {})

    def feature_rows(
        self, symbols: Sequence[str], session_date: str
    ) -> dict[str, StoredFeatureRow]:
        return {
            symbol: row
            for symbol, row in self.rows.items()
            if symbol in symbols and row.session_date == session_date
        }

    def snapshots(self, snapshot_hashes: Sequence[str]) -> dict[str, StoredSnapshot]:
        return {
            key: self.stored_snapshots[key]
            for key in snapshot_hashes
            if key in self.stored_snapshots
        }

    def regime(self, session_date: str) -> RegimeSnapshot | None:
        return self.regimes.get(session_date)


class MemoryScanAccountSource:
    def __init__(
        self,
        contexts: Mapping[str, ScanAccountContext] | None = None,
    ) -> None:
        self.contexts = dict(contexts or {})

    def context(self, platform_account_id: str) -> ScanAccountContext:
        return self.contexts.get(
            platform_account_id, ScanAccountContext({}, None, None)
        )

    def enabled_accounts(self) -> list[str]:
        return sorted(
            account
            for account, context in self.contexts.items()
            if context.settings.get("recommendations_enabled") is True
        )


class MemoryMarketScanStore:
    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.audit_events: dict[str, dict[str, Any]] = {}

    def completed(
        self, platform_account_id: str, scan_run_id: str
    ) -> dict[str, Any] | None:
        run = self.runs.get(scan_run_id)
        if (
            run is None
            or run["platform_account_id"] != platform_account_id
            or run["status"] != "completed"
        ):
            return None
        return run

    def save_completed(
        self, record: dict[str, Any], audit: dict[str, Any]
    ) -> dict[str, Any]:
        current = self.runs.get(record["id"])
        if current is not None and current["status"] == "completed":
            return dict(current)
        self.runs[record["id"]] = dict(record)
        self.audit_events.setdefault(audit["audit_event_id"], audit)
        return self.runs[record["id"]]

    def record_fan_out(
        self,
        platform_account_id: str,
        scan_run_id: str,
        fan_out: list[dict[str, Any]],
    ) -> None:
        run = self.runs.get(scan_run_id)
        if run is not None and run["platform_account_id"] == platform_account_id:
            run["fan_out"] = list(fan_out)

    def mark_failed(self, record: dict[str, Any], error_code: str) -> None:
        current = self.runs.get(record["id"])
        if current is not None and current["status"] == "completed":
            return
        self.runs[record["id"]] = {
            **record,
            "status": "failed",
            "error_code": error_code,
        }


SCAN_FEATURE_ROWS_SQL = """
    select distinct on (symbol)
      provider, feed, adjustment, symbol, session_date,
      close, sma_20, sma_50, sma_200, atr_14, atr_pct, rsi_14,
      avg_volume_20, avg_dollar_volume_20, high_52w, low_52w,
      swing_high, swing_low, return_20, return_60, rs_spy_20, rs_spy_60,
      bars_used, input_hash, feature_version,
      bars_snapshot_hash, benchmark_snapshot_hash,
      request_fingerprint, provider_request_ids, data_status, computed_at
    from market_daily_features
    where platform_account_id is null
      and symbol = any(%s)
      and session_date = %s
    order by
      symbol,
      case feed when 'sip' then 0 when 'iex' then 1 else 2 end,
      computed_at desc
"""


class _PostgresSource:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class PostgresScanMarketInputs(_PostgresSource):
    def feature_rows(
        self, symbols: Sequence[str], session_date: str
    ) -> dict[str, StoredFeatureRow]:
        if not symbols:
            return {}
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    SCAN_FEATURE_ROWS_SQL,
                    (list(symbols), date.fromisoformat(session_date)),
                )
                rows = cursor.fetchall()
        return {
            row.symbol: row for row in (feature_row_from_mapping(item) for item in rows)
        }

    def snapshots(self, snapshot_hashes: Sequence[str]) -> dict[str, StoredSnapshot]:
        if not snapshot_hashes:
            return {}
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(INPUT_SNAPSHOTS_SQL, (list(snapshot_hashes),))
                rows = cursor.fetchall()
        return {
            snapshot.snapshot_hash: snapshot
            for snapshot in (snapshot_from_mapping(row) for row in rows)
        }

    def regime(self, session_date: str) -> RegimeSnapshot | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(REGIME_SNAPSHOT_SQL, (date.fromisoformat(session_date),))
                row = cursor.fetchone()
        return regime_snapshot_from_mapping(row) if row is not None else None


class PostgresScanAccountSource(_PostgresSource):
    """Account settings, latest portfolio snapshot, and latest risk policy."""

    def context(self, platform_account_id: str) -> ScanAccountContext:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "select settings from account_settings "
                    "where platform_account_id = %s",
                    (platform_account_id,),
                )
                settings_row = cursor.fetchone()
                cursor.execute(
                    """
                    select as_of, total_equity, cash_balance, snapshot_payload
                    from portfolio_snapshots
                    where platform_account_id = %s
                    order by sync_started_at desc nulls last, as_of desc, id
                    limit 1
                    """,
                    (platform_account_id,),
                )
                portfolio_row = cursor.fetchone()
                cursor.execute(
                    """
                    select policy
                    from risk_policy_versions
                    where platform_account_id = %s
                    order by version_number desc
                    limit 1
                    """,
                    (platform_account_id,),
                )
                policy_row = cursor.fetchone()
        settings = settings_row["settings"] if settings_row else None
        policy = policy_row["policy"] if policy_row else None
        return ScanAccountContext(
            settings=settings if isinstance(settings, Mapping) else {},
            portfolio=_portfolio_view(portfolio_row) if portfolio_row else None,
            risk_policy=policy if isinstance(policy, Mapping) else None,
        )

    def enabled_accounts(self) -> list[str]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select platform_account_id
                    from account_settings
                    where settings -> 'recommendations_enabled' = 'true'::jsonb
                    order by platform_account_id
                    """
                )
                return [row[0] for row in cursor.fetchall()]


def _portfolio_view(row: Mapping[str, Any]) -> PortfolioView:
    payload = row.get("snapshot_payload")
    raw_holdings = payload.get("holdings") if isinstance(payload, Mapping) else None
    holdings: list[PortfolioHolding] = []
    for item in raw_holdings if isinstance(raw_holdings, list) else []:
        if not isinstance(item, Mapping) or item.get("holding_type") != "stock":
            continue
        symbol = str(item.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        quantity = item.get("quantity")
        holdings.append(
            PortfolioHolding(
                symbol=symbol,
                quantity=_optional_float(quantity),
                market_value=_optional_float(item.get("market_value")) or 0.0,
            )
        )
    as_of = row.get("as_of")
    return PortfolioView(
        as_of=(
            iso_timestamp(as_of)
            if isinstance(as_of, datetime)
            else _optional_str(as_of)
        ),
        total_equity=_optional_float(row.get("total_equity")),
        cash_balance=_optional_float(row.get("cash_balance")),
        holdings=tuple(holdings),
    )


_RUN_COLUMNS = (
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
    "requested_by_user_id",
    "job_id",
    "request_key",
    "started_at",
    "completed_at",
)
_JSON_RUN_COLUMNS = frozenset(
    {
        "universe_sources",
        "filter_overrides",
        "filters",
        "exclusions",
        "candidates",
        "fan_out",
    }
)


class PostgresMarketScanStore(_PostgresSource):
    def completed(
        self, platform_account_id: str, scan_run_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select {", ".join(_RUN_COLUMNS)}
                    from scan_runs
                    where platform_account_id = %s and id = %s
                      and status = 'completed'
                    """,
                    (platform_account_id, scan_run_id),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        record = dict(row)
        record["finalists"] = list(record["finalists"] or [])
        return record

    def save_completed(
        self, record: dict[str, Any], audit: dict[str, Any]
    ) -> dict[str, Any]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                if self._upsert(cursor, record):
                    cursor.execute(
                        """
                        insert into audit_events (
                          id, platform_account_id, supabase_user_id,
                          supabase_profile_id, connected_broker_account_id,
                          broker_credential_id, credential_source, event_type,
                          actor_user_id, action, resource_type, resource_id,
                          metadata, created_at
                        )
                        values (
                          %s, %s, null, null, null, null, 'none',
                          'market_scan.completed', null, 'market_scan.completed',
                          'scan_run', %s, %s, %s
                        )
                        on conflict (id) do nothing
                        """,
                        (
                            audit["audit_event_id"],
                            audit["platform_account_id"],
                            audit["object_id"],
                            Jsonb(audit),
                            _parse(audit["occurred_at"]),
                        ),
                    )
                cursor.execute(
                    f"""
                    select {", ".join(_RUN_COLUMNS)}
                    from scan_runs
                    where platform_account_id = %s and id = %s
                      and status = 'completed'
                    """,
                    (record["platform_account_id"], record["id"]),
                )
                stored = cursor.fetchone()
        if stored is None:
            raise RuntimeError("SCAN_RUN_NOT_STORED")
        stored = dict(stored)
        stored["finalists"] = list(stored["finalists"] or [])
        return stored

    def record_fan_out(
        self,
        platform_account_id: str,
        scan_run_id: str,
        fan_out: list[dict[str, Any]],
    ) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update scan_runs
                    set fan_out = %s, updated_at = now()
                    where platform_account_id = %s and id = %s
                    """,
                    (Jsonb(fan_out), platform_account_id, scan_run_id),
                )

    def mark_failed(self, record: dict[str, Any], error_code: str) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._upsert(
                    cursor, {**record, "status": "failed", "error_code": error_code}
                )

    def _upsert(self, cursor: Any, record: Mapping[str, Any]) -> bool:
        """Write a run unless it is already completed; ``True`` when written."""

        values = {name: record.get(name) for name in _RUN_COLUMNS}
        for name in _JSON_RUN_COLUMNS:
            values[name] = Jsonb(values[name] if values[name] is not None else [])
        values["session_date"] = date.fromisoformat(values["session_date"])
        values["finalists"] = list(values["finalists"] or [])
        for name in ("started_at", "completed_at"):
            if values[name] is not None:
                values[name] = _parse(values[name])
        updates = ", ".join(
            f"{name} = excluded.{name}"
            for name in _RUN_COLUMNS
            if name not in {"id", "platform_account_id"}
        )
        cursor.execute(
            f"""
            insert into scan_runs ({", ".join(_RUN_COLUMNS)})
            values ({", ".join(f"%({name})s" for name in _RUN_COLUMNS)})
            on conflict (id) do update
            set {updates}, updated_at = now()
            where scan_runs.status <> 'completed'
              and scan_runs.platform_account_id = excluded.platform_account_id
            returning id
            """,
            values,
        )
        return cursor.fetchone() is not None


class MarketScanScheduler:
    """Enqueue one ``market_scan`` per recommendations-enabled account."""

    def __init__(
        self,
        *,
        queue_client: MarketDataQueueClient,
        accounts: ScanAccountSource,
        universe_id: str,
        max_finalists: int = DEFAULT_MAX_FINALISTS,
        stream_maxlen: int = 10_000,
    ) -> None:
        resolve_universe(universe_id)
        self.queue_client = queue_client
        self.accounts = accounts
        self.universe_id = universe_id
        self.max_finalists = max_finalists
        self.stream_maxlen = stream_maxlen

    def enqueue_for_session(
        self,
        session_date: str,
        regime: RegimeSnapshot | None = None,
    ) -> int:
        enqueued = 0
        for platform_account_id in self.accounts.enabled_accounts():
            job = build_market_scan_job(
                platform_account_id=platform_account_id,
                session_date=session_date,
                universe_id=self.universe_id,
                max_finalists=self.max_finalists,
            )
            published = self.queue_client.eval(
                PUBLISH_ONCE_SCRIPT,
                2,
                stream_queue_name(MARKET_SCAN_QUEUE),
                f"stakes:market-scan:enqueued:{job['request_key']}",
                str(self.stream_maxlen),
                str(job["job_id"]),
                json.dumps(job, sort_keys=True),
                str(MARKER_TTL_SECONDS),
            )
            if int(published or 0) == 1:
                enqueued += 1
        if enqueued:
            logger.info(
                "enqueued market scans session=%s regime=%s count=%s",
                session_date,
                regime.regime if regime is not None else REGIME_NOT_CONFIGURED,
                enqueued,
            )
        return enqueued


def build_market_scan_job(
    *,
    platform_account_id: str,
    session_date: str,
    universe_id: str,
    max_finalists: int = DEFAULT_MAX_FINALISTS,
    requested_by_user_id: str = "system",
) -> dict[str, Any]:
    request_key = market_scan_request_key(platform_account_id, session_date)
    job_id = market_scan_job_id(request_key)
    trace_id = f"market-scan-{session_date}-{job_id[4:]}"
    context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "environment": "worker",
    }
    return {
        "schema_version": 1,
        "attempts": 0,
        "job_id": job_id,
        "job_name": MARKET_SCAN_JOB_NAME,
        "queue_name": MARKET_SCAN_QUEUE,
        **context,
        "context": context,
        "request_key": request_key,
        "payload": {
            "session_date": session_date,
            "universe_id": universe_id,
            "max_finalists": max_finalists,
        },
    }


def _error_code(error: Exception) -> str:
    message = str(error)
    if re.fullmatch(r"[A-Z][A-Z0-9_:]+", message):
        return message[:128]
    return error.__class__.__name__


def _optional_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal | int | float):
        number = float(value)
    else:
        try:
            number = float(str(value))
        except ValueError:
            return None
    return number if math.isfinite(number) else None


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
