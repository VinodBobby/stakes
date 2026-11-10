"""Pure daily market indicator primitives shared by the API and worker.

Every function is deterministic over its inputs. Insufficient history yields
``None`` rather than an approximation, so callers can report missing values
instead of presenting a shorter-window figure under a longer-window name.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass

FEATURE_VERSION = 1
SNAPSHOT_FORMAT_VERSION = 1
SESSIONS_PER_YEAR = 252
HISTORY_SESSIONS_REQUIRED = SESSIONS_PER_YEAR
SWING_WING = 2


@dataclass(frozen=True)
class DailyBar:
    session_date: str
    open: float
    high: float
    low: float
    close: float
    volume: int

    def __post_init__(self) -> None:
        prices = (self.open, self.high, self.low, self.close)
        if any(not math.isfinite(value) or value <= 0 for value in prices):
            raise ValueError("Daily bar prices must be finite and positive")
        if self.high < max(self.open, self.close) or self.low > min(
            self.open, self.close
        ):
            raise ValueError("Daily bar high/low do not bound open/close")
        if self.volume < 0:
            raise ValueError("Daily bar volume must be non-negative")


@dataclass(frozen=True)
class DailyFeatures:
    symbol: str
    session_date: str
    close: float
    sma_20: float | None
    sma_50: float | None
    sma_200: float | None
    atr_14: float | None
    atr_pct: float | None
    rsi_14: float | None
    avg_volume_20: float | None
    avg_dollar_volume_20: float | None
    high_52w: float | None
    low_52w: float | None
    swing_high: float | None
    swing_low: float | None
    return_20: float | None
    return_60: float | None
    rs_spy_20: float | None
    rs_spy_60: float | None
    bars_used: int
    input_hash: str
    feature_version: int = FEATURE_VERSION

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def sma(values: Sequence[float], period: int) -> float | None:
    if period <= 0:
        raise ValueError("period must be positive")
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def wilder_rsi(closes: Sequence[float], period: int = 14) -> float | None:
    """Relative strength index with Wilder smoothing.

    Seeds the averages with the simple mean of the first ``period`` changes and
    smooths every later change as ``(previous * (period - 1) + current) / period``.
    """

    if period <= 0:
        raise ValueError("period must be positive")
    if len(closes) < period + 1:
        return None
    changes = [
        current - previous
        for previous, current in zip(closes, closes[1:], strict=False)
    ]
    avg_gain = sum(max(change, 0.0) for change in changes[:period]) / period
    avg_loss = sum(max(-change, 0.0) for change in changes[:period]) / period
    for change in changes[period:]:
        avg_gain = (avg_gain * (period - 1) + max(change, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0.0)) / period
    if math.isclose(avg_loss, 0.0, abs_tol=1e-12):
        return 50.0 if math.isclose(avg_gain, 0.0, abs_tol=1e-12) else 100.0
    return 100 - (100 / (1 + avg_gain / avg_loss))


def true_ranges(bars: Sequence[DailyBar]) -> list[float]:
    return [
        max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        )
        for previous, current in zip(bars, bars[1:], strict=False)
    ]


def wilder_atr(bars: Sequence[DailyBar], period: int = 14) -> float | None:
    if period <= 0:
        raise ValueError("period must be positive")
    ranges = true_ranges(bars)
    if len(ranges) < period:
        return None
    atr = sum(ranges[:period]) / period
    for value in ranges[period:]:
        atr = (atr * (period - 1) + value) / period
    return atr


def average_volume(bars: Sequence[DailyBar], period: int = 20) -> float | None:
    return sma([float(bar.volume) for bar in bars], period)


def average_dollar_volume(bars: Sequence[DailyBar], period: int = 20) -> float | None:
    return sma([bar.close * bar.volume for bar in bars], period)


def range_high_low(
    bars: Sequence[DailyBar],
    period: int = SESSIONS_PER_YEAR,
) -> tuple[float, float] | None:
    if len(bars) < period:
        return None
    window = bars[-period:]
    return max(bar.high for bar in window), min(bar.low for bar in window)


def swing_high(bars: Sequence[DailyBar], wing: int = SWING_WING) -> float | None:
    """Most recent high that exceeds the ``wing`` bars on each side."""

    for index in range(len(bars) - 1 - wing, wing - 1, -1):
        neighbors = [*bars[index - wing : index], *bars[index + 1 : index + 1 + wing]]
        if all(bars[index].high > bar.high for bar in neighbors):
            return bars[index].high
    return None


def swing_low(bars: Sequence[DailyBar], wing: int = SWING_WING) -> float | None:
    """Most recent low that is below the ``wing`` bars on each side."""

    for index in range(len(bars) - 1 - wing, wing - 1, -1):
        neighbors = [*bars[index - wing : index], *bars[index + 1 : index + 1 + wing]]
        if all(bars[index].low < bar.low for bar in neighbors):
            return bars[index].low
    return None


def period_return(closes: Sequence[float], periods: int) -> float | None:
    """Percent return over ``periods`` sessions ending at the last close."""

    if periods <= 0:
        raise ValueError("periods must be positive")
    if len(closes) < periods + 1:
        return None
    start = closes[-(periods + 1)]
    return (closes[-1] - start) / start * 100


def relative_strength(
    symbol_return: float | None,
    benchmark_return: float | None,
) -> float | None:
    """Return difference versus the benchmark, in percentage points."""

    if symbol_return is None or benchmark_return is None:
        return None
    return symbol_return - benchmark_return


def canonical_series(bars: Sequence[DailyBar]) -> list[list[object]]:
    """Stable serialization of bars used for hashing and snapshot storage."""

    return [
        [
            bar.session_date,
            f"{bar.open:.6f}",
            f"{bar.high:.6f}",
            f"{bar.low:.6f}",
            f"{bar.close:.6f}",
            bar.volume,
        ]
        for bar in bars
    ]


def bars_from_canonical(rows: Sequence[Sequence[object]]) -> list[DailyBar]:
    """Rebuild bars from ``canonical_series`` output, e.g. a stored snapshot."""

    return [
        DailyBar(
            session_date=str(row[0]),
            open=float(row[1]),  # type: ignore[arg-type]
            high=float(row[2]),  # type: ignore[arg-type]
            low=float(row[3]),  # type: ignore[arg-type]
            close=float(row[4]),  # type: ignore[arg-type]
            volume=int(row[5]),  # type: ignore[call-overload]
        )
        for row in rows
    ]


def snapshot_key(
    *,
    provider: str,
    feed: str,
    adjustment: str,
    symbol: str,
    bars: Sequence[DailyBar],
) -> str:
    """Content address of one symbol's normalized input series."""

    payload = json.dumps(
        {
            "format_version": SNAPSHOT_FORMAT_VERSION,
            "provider": provider,
            "feed": feed,
            "adjustment": adjustment,
            "symbol": symbol,
            "bars": canonical_series(bars),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def input_hash(
    bars: Sequence[DailyBar],
    benchmark_bars: Sequence[DailyBar] = (),
) -> str:
    payload = json.dumps(
        {
            "feature_version": FEATURE_VERSION,
            "bars": canonical_series(bars),
            "benchmark": canonical_series(benchmark_bars),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class FeatureInputs:
    """The exact bars a feature calculation reads."""

    window: tuple[DailyBar, ...]
    benchmark: tuple[DailyBar, ...]


def select_feature_inputs(
    bars: Sequence[DailyBar],
    benchmark_bars: Sequence[DailyBar] = (),
) -> FeatureInputs:
    """Trim history to the calculation window ending at the last bar.

    The benchmark is limited to the same date range. It is dropped when it has
    no bar for the session, because relative strength cannot be aligned.
    """

    if not bars:
        raise ValueError("At least one bar is required")
    ordered = list(bars)
    if any(
        later.session_date <= earlier.session_date
        for earlier, later in zip(ordered, ordered[1:], strict=False)
    ):
        raise ValueError("Bars must be strictly ordered by session date")
    window = tuple(ordered[-(HISTORY_SESSIONS_REQUIRED + 1) :])
    first, last = window[0].session_date, window[-1].session_date
    benchmark = tuple(
        bar for bar in benchmark_bars if first <= bar.session_date <= last
    )
    if not benchmark or benchmark[-1].session_date != last:
        benchmark = ()
    return FeatureInputs(window=window, benchmark=benchmark)


def aligned_benchmark_return(
    window: Sequence[DailyBar],
    benchmark: Sequence[DailyBar],
    periods: int,
) -> float | None:
    """Benchmark return between the same two session dates as the symbol's."""

    if len(window) < periods + 1:
        return None
    closes = {bar.session_date: bar.close for bar in benchmark}
    start = closes.get(window[-(periods + 1)].session_date)
    end = closes.get(window[-1].session_date)
    if start is None or end is None:
        return None
    return (end - start) / start * 100


def compute_daily_features(
    symbol: str,
    bars: Sequence[DailyBar],
    benchmark_bars: Sequence[DailyBar] = (),
) -> DailyFeatures:
    """Compute one session's features from bars ordered oldest to newest.

    The session is the last bar. Relative strength compares returns over the
    same two session dates; it is null when the benchmark lacks either date.
    """

    inputs = select_feature_inputs(bars, benchmark_bars)
    window, benchmark = inputs.window, inputs.benchmark
    session_date = window[-1].session_date
    closes = [bar.close for bar in window]
    close = closes[-1]

    return_20 = period_return(closes, 20)
    return_60 = period_return(closes, 60)
    atr = wilder_atr(window, 14)
    high_low = range_high_low(window, SESSIONS_PER_YEAR)

    return DailyFeatures(
        symbol=symbol,
        session_date=session_date,
        close=close,
        sma_20=sma(closes, 20),
        sma_50=sma(closes, 50),
        sma_200=sma(closes, 200),
        atr_14=atr,
        atr_pct=(atr / close * 100) if atr is not None else None,
        rsi_14=wilder_rsi(closes, 14),
        avg_volume_20=average_volume(window, 20),
        avg_dollar_volume_20=average_dollar_volume(window, 20),
        high_52w=high_low[0] if high_low else None,
        low_52w=high_low[1] if high_low else None,
        swing_high=swing_high(window),
        swing_low=swing_low(window),
        return_20=return_20,
        return_60=return_60,
        rs_spy_20=relative_strength(
            return_20, aligned_benchmark_return(window, benchmark, 20)
        ),
        rs_spy_60=relative_strength(
            return_60, aligned_benchmark_return(window, benchmark, 60)
        ),
        bars_used=len(window),
        input_hash=input_hash(window, benchmark),
    )
