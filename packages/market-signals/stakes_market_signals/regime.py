"""Market regime classification and its effects on new entries.

Every function is deterministic over its inputs. Missing inputs never count as
satisfying a condition, so an incomplete snapshot can only classify as
``neutral`` or ``risk_off`` (when the inputs it does have prove it), never as
``risk_on``.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from stakes_market_signals import (
    SESSIONS_PER_YEAR,
    DailyBar,
    canonical_series,
    sma,
)

Regime = Literal["risk_on", "neutral", "risk_off"]

REGIME_VERSION = 1
REGIMES: tuple[Regime, ...] = ("risk_on", "neutral", "risk_off")
REGIME_NOT_CONFIGURED = "not_configured"
REGIME_RISK_OFF = "REGIME_RISK_OFF"
REGIME_INPUT = "market_regime"

REALIZED_VOL_SESSIONS = 20
VOL_PERCENTILE_SESSIONS = SESSIONS_PER_YEAR
RISK_ON_MIN_BREADTH_PCT = 50.0
RISK_OFF_MAX_BREADTH_PCT = 40.0
HIGH_VOL_PERCENTILE = 80.0
NEUTRAL_MIN_RR_INCREASE = 0.5
# SMA 200 plus the realized-volatility windows behind a full percentile.
SPY_HISTORY_SESSIONS = REALIZED_VOL_SESSIONS + VOL_PERCENTILE_SESSIONS

REGIME_SNAPSHOT_SQL = """
    select
      session_date, feed, spy_close, spy_sma_50, spy_sma_200,
      breadth_above_sma50_pct, breadth_symbols, breadth_excluded_null_sma50,
      spy_realized_vol_20, spy_vol_percentile_252, regime, inputs_hash,
      missing_inputs, regime_version, computed_at
    from market_regime_snapshots
    where platform_account_id is null
      and session_date = %s
    order by
      case feed when 'sip' then 0 when 'iex' then 1 else 2 end,
      computed_at desc
    limit 1
"""


@dataclass(frozen=True)
class RegimeEffects:
    regime: str
    min_rr_increase: float
    size_multiplier: float
    blocks_new_entries: bool


_EFFECTS: Mapping[str, RegimeEffects] = {
    "risk_on": RegimeEffects("risk_on", 0.0, 1.0, False),
    "neutral": RegimeEffects("neutral", NEUTRAL_MIN_RR_INCREASE, 0.75, False),
    "risk_off": RegimeEffects("risk_off", 0.0, 0.0, True),
    REGIME_NOT_CONFIGURED: RegimeEffects(
        REGIME_NOT_CONFIGURED, NEUTRAL_MIN_RR_INCREASE, 0.75, False
    ),
}


def regime_effects(regime: str) -> RegimeEffects:
    """Entry-rule changes; an unknown or absent regime takes the neutral effects."""

    return _EFFECTS.get(regime, _EFFECTS[REGIME_NOT_CONFIGURED])


@dataclass(frozen=True)
class Breadth:
    pct_above_sma50: float | None
    symbols_counted: int
    symbols_above: int
    excluded_null_sma50: int


def breadth_above_sma50(rows: Sequence[tuple[float, float | None]]) -> Breadth:
    """Share of ``(close, sma_50)`` rows closing above SMA 50.

    Rows with a null SMA 50 are excluded from the ratio and counted.
    """

    counted = [(close, average) for close, average in rows if average is not None]
    above = sum(1 for close, average in counted if close > average)
    return Breadth(
        pct_above_sma50=(above / len(counted) * 100) if counted else None,
        symbols_counted=len(counted),
        symbols_above=above,
        excluded_null_sma50=len(rows) - len(counted),
    )


def realized_volatility(
    closes: Sequence[float],
    sessions: int = REALIZED_VOL_SESSIONS,
) -> float | None:
    """Sample standard deviation of the last ``sessions`` log returns x sqrt(252)."""

    if len(closes) < sessions + 1:
        return None
    window = closes[-(sessions + 1) :]
    returns = [
        math.log(current / previous)
        for previous, current in zip(window, window[1:], strict=False)
    ]
    return statistics.stdev(returns) * math.sqrt(SESSIONS_PER_YEAR)


def realized_volatility_series(
    closes: Sequence[float],
    sessions: int = REALIZED_VOL_SESSIONS,
) -> list[float]:
    """Realized volatility ending at every close with enough history."""

    return [
        value
        for end in range(sessions + 1, len(closes) + 1)
        if (value := realized_volatility(closes[:end], sessions)) is not None
    ]


def volatility_percentile(
    series: Sequence[float],
    window: int = VOL_PERCENTILE_SESSIONS,
) -> float | None:
    """Rank of the latest value within the trailing ``window`` values.

    The percentile is the share of the window at or below today's value, so
    the highest reading in the window is 100. ``None`` without a full window.
    """

    if len(series) < window:
        return None
    trailing = series[-window:]
    today = trailing[-1]
    return sum(1 for value in trailing if value <= today) / window * 100


def classify_regime(
    *,
    spy_close: float | None,
    spy_sma_50: float | None,
    spy_sma_200: float | None,
    breadth_pct: float | None,
    vol_percentile: float | None,
) -> Regime:
    if (
        spy_close is not None
        and spy_sma_50 is not None
        and spy_sma_200 is not None
        and breadth_pct is not None
        and vol_percentile is not None
        and spy_close > spy_sma_200
        and spy_close > spy_sma_50
        and breadth_pct >= RISK_ON_MIN_BREADTH_PCT
        and vol_percentile < HIGH_VOL_PERCENTILE
    ):
        return "risk_on"
    if (
        spy_close is not None
        and spy_sma_200 is not None
        and spy_close < spy_sma_200
        and (
            (breadth_pct is not None and breadth_pct < RISK_OFF_MAX_BREADTH_PCT)
            or (vol_percentile is not None and vol_percentile >= HIGH_VOL_PERCENTILE)
        )
    ):
        return "risk_off"
    return "neutral"


@dataclass(frozen=True)
class RegimeSnapshot:
    session_date: str
    feed: str
    spy_close: float | None
    spy_sma_50: float | None
    spy_sma_200: float | None
    breadth_above_sma50_pct: float | None
    breadth_symbols: int
    breadth_excluded_null_sma50: int
    spy_realized_vol_20: float | None
    spy_vol_percentile_252: float | None
    regime: Regime
    inputs_hash: str
    computed_at: str
    missing_inputs: tuple[str, ...] = field(default_factory=tuple)
    regime_version: int = REGIME_VERSION

    def as_dict(self) -> dict[str, Any]:
        values = asdict(self)
        values["missing_inputs"] = list(self.missing_inputs)
        return values


def compute_regime_snapshot(
    *,
    session_date: str,
    feed: str,
    spy_bars: Sequence[DailyBar],
    breadth_rows: Sequence[tuple[str, float, float | None]],
    computed_at: str,
) -> RegimeSnapshot:
    """Classify one session from SPY bars ending at it and the universe rows.

    ``breadth_rows`` are ``(symbol, close, sma_50)`` for the session. SPY bars
    after the session are ignored; when SPY has no bar for the session its
    inputs are missing.
    """

    bars = [bar for bar in spy_bars if bar.session_date <= session_date]
    if bars and bars[-1].session_date != session_date:
        bars = []
    bars = bars[-SPY_HISTORY_SESSIONS:]
    closes = [bar.close for bar in bars]
    breadth = breadth_above_sma50([(close, avg) for _, close, avg in breadth_rows])
    vol_series = realized_volatility_series(closes)
    spy_close = closes[-1] if closes else None
    spy_sma_50 = sma(closes, 50) if closes else None
    spy_sma_200 = sma(closes, 200) if closes else None
    realized = vol_series[-1] if len(closes) > REALIZED_VOL_SESSIONS else None
    percentile = volatility_percentile(vol_series)
    missing = [
        name
        for name, value in (
            ("spy_close", spy_close),
            ("spy_sma_50", spy_sma_50),
            ("spy_sma_200", spy_sma_200),
            ("breadth_above_sma50_pct", breadth.pct_above_sma50),
            ("spy_realized_vol_20", realized),
            ("spy_vol_percentile_252", percentile),
        )
        if value is None
    ]
    return RegimeSnapshot(
        session_date=session_date,
        feed=feed,
        spy_close=spy_close,
        spy_sma_50=spy_sma_50,
        spy_sma_200=spy_sma_200,
        breadth_above_sma50_pct=breadth.pct_above_sma50,
        breadth_symbols=breadth.symbols_counted,
        breadth_excluded_null_sma50=breadth.excluded_null_sma50,
        spy_realized_vol_20=realized,
        spy_vol_percentile_252=percentile,
        regime=classify_regime(
            spy_close=spy_close,
            spy_sma_50=spy_sma_50,
            spy_sma_200=spy_sma_200,
            breadth_pct=breadth.pct_above_sma50,
            vol_percentile=percentile,
        ),
        inputs_hash=regime_inputs_hash(bars, breadth_rows),
        computed_at=computed_at,
        missing_inputs=tuple(missing),
    )


def regime_inputs_hash(
    spy_bars: Sequence[DailyBar],
    breadth_rows: Sequence[tuple[str, float, float | None]],
) -> str:
    payload = json.dumps(
        {
            "regime_version": REGIME_VERSION,
            "spy": canonical_series(spy_bars),
            "breadth": [
                [symbol, f"{close:.6f}", None if avg is None else f"{avg:.6f}"]
                for symbol, close, avg in sorted(breadth_rows)
            ],
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def regime_snapshot_from_mapping(row: Mapping[str, Any]) -> RegimeSnapshot:
    """Normalize a ``market_regime_snapshots`` row read by either service."""

    computed_at = row["computed_at"]
    return RegimeSnapshot(
        session_date=_date_text(row["session_date"]),
        feed=str(row["feed"]),
        spy_close=_optional_float(row.get("spy_close")),
        spy_sma_50=_optional_float(row.get("spy_sma_50")),
        spy_sma_200=_optional_float(row.get("spy_sma_200")),
        breadth_above_sma50_pct=_optional_float(row.get("breadth_above_sma50_pct")),
        breadth_symbols=int(row.get("breadth_symbols") or 0),
        breadth_excluded_null_sma50=int(row.get("breadth_excluded_null_sma50") or 0),
        spy_realized_vol_20=_optional_float(row.get("spy_realized_vol_20")),
        spy_vol_percentile_252=_optional_float(row.get("spy_vol_percentile_252")),
        regime=row["regime"],
        inputs_hash=str(row["inputs_hash"]),
        computed_at=(
            computed_at.isoformat().replace("+00:00", "Z")
            if isinstance(computed_at, datetime)
            else str(computed_at)
        ),
        missing_inputs=tuple(str(item) for item in (row.get("missing_inputs") or ())),
        regime_version=int(row.get("regime_version") or REGIME_VERSION),
    )


def regime_for_session(
    snapshot: RegimeSnapshot | None,
    session_date: str,
) -> str:
    """The regime label for a session, ``not_configured`` without a snapshot."""

    if snapshot is None or snapshot.session_date != session_date:
        return REGIME_NOT_CONFIGURED
    return snapshot.regime


def regime_missing_inputs(
    snapshot: RegimeSnapshot | None,
    session_date: str,
) -> list[str]:
    """``market_regime`` without a snapshot, else the snapshot's missing inputs."""

    if snapshot is None or snapshot.session_date != session_date:
        return [REGIME_INPUT]
    return [f"{REGIME_INPUT}.{name}" for name in snapshot.missing_inputs]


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
