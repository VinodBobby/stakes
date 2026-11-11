"""Deterministic synthetic bar series that trigger each named setup, and a
stored regime snapshot.

Used by tests in every service and by the local demo adapter. Each bar builder
takes the session dates to label, oldest first, and returns one bar per date.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from stakes_market_signals import DailyBar
from stakes_market_signals.regime import Regime, RegimeSnapshot


def _bar(
    day: str,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: int,
) -> DailyBar:
    return DailyBar(
        day,
        round(open_, 4),
        round(max(high, open_, close), 4),
        round(min(low, open_, close), 4),
        round(close, 4),
        volume,
    )


def breakout_base_bars(
    dates: Sequence[str],
    *,
    base_level: float = 150.0,
    base_sessions: int = 25,
    breakout_volume_multiple: float = 2.5,
    breakout_close_atr: float = 0.3,
    volume: int = 1_000_000,
    overhead_resistance: float | None = None,
) -> list[DailyBar]:
    """Volatile advance, tight base, then a close above the base high on volume.

    ``breakout_close_atr`` sets how far above the base high the trigger session
    closes, in base daily ranges; large values produce an extended close.
    ``overhead_resistance`` adds an earlier swing high at that price.
    """

    count = len(dates)
    trend_sessions = count - base_sessions - 1
    if trend_sessions < 30:
        raise ValueError("breakout_base_bars needs at least base_sessions + 31 dates")
    bars: list[DailyBar] = []
    advance = min(trend_sessions, 40)
    start = base_level - 1.0 * advance
    for index in range(trend_sessions):
        rise = max(0, index - (trend_sessions - advance))
        close = start + 1.0 * rise + (0.8 if index % 2 else -0.8)
        bars.append(
            _bar(dates[index], close - 0.6, close + 1.6, close - 1.6, close, volume)
        )
    if overhead_resistance is not None:
        peak = trend_sessions // 2
        close = bars[peak].close
        bars[peak] = _bar(
            dates[peak], close, overhead_resistance, close - 1.6, close, volume
        )
    for offset in range(base_sessions):
        index = trend_sessions + offset
        close = base_level + 1.4 * math.sin(offset * 0.9)
        bars.append(
            _bar(dates[index], close - 0.2, close + 0.4, close - 0.4, close, volume)
        )
    base_high = max(bar.high for bar in bars[-base_sessions:])
    close = base_high + breakout_close_atr * 1.6
    bars.append(
        _bar(
            dates[-1],
            base_high - 0.3,
            close + 0.2,
            base_high - 0.5,
            close,
            int(volume * breakout_volume_multiple),
        )
    )
    return bars


def pullback_trend_bars(
    dates: Sequence[str],
    *,
    start: float = 60.0,
    pullback_sessions: int = 4,
    pullback_step: float = 0.55,
    peak_wick: float = 3.0,
    volume: int = 1_000_000,
    trigger: bool = True,
) -> list[DailyBar]:
    """Aligned uptrend to a wicked swing high, a pullback to the 20-session
    average, then a close above the prior session high when ``trigger`` is set."""

    count = len(dates)
    trend_sessions = count - pullback_sessions - 1
    if trend_sessions < 205:
        raise ValueError("pullback_trend_bars needs at least 210 dates")
    bars: list[DailyBar] = []
    close = start
    for index in range(trend_sessions):
        close += 1.0 if index % 2 == 0 else -0.5
        wick = peak_wick if index == trend_sessions - 1 else 0.5
        bars.append(
            _bar(dates[index], close - 0.2, close + wick, close - 0.5, close, volume)
        )
    for offset in range(pullback_sessions):
        close -= pullback_step
        bars.append(
            _bar(
                dates[trend_sessions + offset],
                close + 0.3,
                close + 0.5,
                close - 0.4,
                close,
                volume,
            )
        )
    prior = bars[-1]
    final = prior.high + 0.2 if trigger else prior.high - 0.3
    bars.append(
        _bar(dates[-1], prior.close, final + 0.2, prior.close - 0.2, final, volume)
    )
    return bars


def reclaim_bars(
    dates: Sequence[str],
    *,
    level: float = 80.0,
    sessions_below: int = 2,
    reclaimed: bool = True,
    volume: int = 1_000_000,
) -> list[DailyBar]:
    """A range with a confirmed swing low, a breakdown below it, then a close
    back above it after ``sessions_below`` sessions when ``reclaimed`` is set."""

    count = len(dates)
    range_sessions = count - sessions_below - 1
    if range_sessions < 40:
        raise ValueError("reclaim_bars needs at least sessions_below + 41 dates")
    bars: list[DailyBar] = []
    support_index = range_sessions - 5
    # The range peaks right before the decline into support, so that peak is
    # the nearest swing high above the reclaim entry.
    phase = math.pi / 2 - 0.45 * (support_index - 3)
    for index in range(range_sessions):
        close = level + 3.0 + 2.5 * math.sin(index * 0.45 + phase)
        bars.append(
            _bar(dates[index], close - 0.2, close + 0.6, close - 0.6, close, volume)
        )
    block = (
        (1.6, 0.4, 0.4),
        (1.0, 0.4, 0.4),
        (0.4, 0.4, 0.4),
        (1.0, 0.4, 0.4),
        (1.4, 0.4, 0.4),
    )
    for offset, (close_offset, wick, tail) in enumerate(block):
        index = support_index - 2 + offset
        close = level + close_offset
        bars[index] = _bar(
            dates[index], close, close + wick, close - tail, close, volume
        )
    for index in range(support_index + 3, range_sessions):
        close = level + 1.4
        bars[index] = _bar(dates[index], close, close + 0.4, close - 0.4, close, volume)
    support = bars[support_index].low
    for offset in range(sessions_below):
        close = support - 0.6 - 0.3 * offset
        bars.append(
            _bar(
                dates[range_sessions + offset],
                close + 0.4,
                close + 0.5,
                close - 0.5,
                close,
                volume,
            )
        )
    final = support + 0.3 if reclaimed else support - 0.2
    bars.append(
        _bar(
            dates[-1], bars[-1].close, final + 0.2, bars[-1].close - 0.1, final, volume
        )
    )
    return bars


def regime_snapshot_fixture(
    session_date: str,
    *,
    regime: Regime = "risk_on",
    feed: str = "iex",
    computed_at: str | None = None,
) -> RegimeSnapshot:
    """A complete stored regime snapshot for ``session_date``.

    Ingestion writes one for every completed session, so callers that are not
    about the regime supply this instead of the fail-closed missing snapshot.
    """

    spy_close, breadth, percentile = {
        "risk_on": (500.0, 60.0, 50.0),
        "neutral": (500.0, 45.0, 50.0),
        "risk_off": (400.0, 30.0, 90.0),
    }[regime]
    return RegimeSnapshot(
        session_date=session_date,
        feed=feed,
        spy_close=spy_close,
        spy_sma_50=450.0,
        spy_sma_200=440.0,
        breadth_above_sma50_pct=breadth,
        breadth_symbols=100,
        breadth_excluded_null_sma50=0,
        spy_realized_vol_20=0.15,
        spy_vol_percentile_252=percentile,
        regime=regime,
        inputs_hash=f"fixture-regime-{regime}-{feed}-{session_date}",
        computed_at=computed_at or f"{session_date}T21:00:00Z",
    )
