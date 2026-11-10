import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stakes_market_signals import (  # noqa: E402
    DailyBar,
    bars_from_canonical,
    canonical_series,
    compute_daily_features,
    input_hash,
    period_return,
    relative_strength,
    select_feature_inputs,
    sma,
    snapshot_key,
    swing_high,
    swing_low,
    wilder_atr,
    wilder_rsi,
)


def bar(
    day: int,
    close: float,
    *,
    high: float | None = None,
    low: float | None = None,
    volume: int = 1_000,
) -> DailyBar:
    session = (date(2025, 1, 1) + timedelta(days=day)).isoformat()
    high = high if high is not None else close
    low = low if low is not None else close
    return DailyBar(session, close, high, low, close, volume)


def trend(count: int, *, start: float = 100.0, step: float = 0.5) -> list[DailyBar]:
    return [
        bar(
            day,
            start + step * day,
            high=start + step * day + 1,
            low=start + step * day - 1,
        )
        for day in range(count)
    ]


class MovingAverageTests(unittest.TestCase):
    def test_sma_uses_trailing_window(self) -> None:
        self.assertEqual(sma([1, 2, 3, 4, 5], 2), 4.5)

    def test_sma_is_null_with_insufficient_history(self) -> None:
        self.assertIsNone(sma([1, 2, 3], 4))


class WilderTests(unittest.TestCase):
    def test_rsi_smooths_after_seed_window(self) -> None:
        # changes: +1, +1, -1; seed gain 1, loss 0; then gain 0.5, loss 0.5
        self.assertAlmostEqual(wilder_rsi([1, 2, 3, 2], period=2), 50.0)

    def test_rsi_all_gains_is_100_and_flat_is_50(self) -> None:
        self.assertEqual(wilder_rsi([1, 2, 3, 4], period=2), 100.0)
        self.assertEqual(wilder_rsi([5, 5, 5, 5], period=2), 50.0)

    def test_rsi_needs_period_plus_one_closes(self) -> None:
        self.assertIsNone(wilder_rsi([1, 2], period=2))

    def test_atr_uses_true_range_and_wilder_smoothing(self) -> None:
        bars = [
            bar(0, 10),
            bar(1, 10, high=11, low=9),
            bar(2, 11, high=12, low=10),
            bar(3, 9, high=11, low=8),
        ]
        # true ranges 2, 2, 3; seed 2; then (2 * 1 + 3) / 2
        self.assertAlmostEqual(wilder_atr(bars, period=2), 2.5)

    def test_atr_is_null_with_insufficient_history(self) -> None:
        self.assertIsNone(wilder_atr([bar(0, 10), bar(1, 11)], period=2))


class StructureTests(unittest.TestCase):
    def test_swing_high_is_most_recent_confirmed_pivot(self) -> None:
        highs = [1, 2, 5, 2, 1, 3, 2]
        bars = [
            bar(day, value, high=value, low=value - 0.5)
            for day, value in enumerate(highs)
        ]
        self.assertEqual(swing_high(bars), 5)

    def test_swing_low_is_most_recent_confirmed_pivot(self) -> None:
        lows = [5, 4, 1, 4, 5, 3, 4]
        bars = [
            bar(day, value + 0.5, high=value + 1, low=value)
            for day, value in enumerate(lows)
        ]
        self.assertEqual(swing_low(bars), 1)

    def test_swing_is_null_without_pivot(self) -> None:
        bars = [bar(day, 10 + day) for day in range(6)]
        self.assertIsNone(swing_high(bars))


class ReturnTests(unittest.TestCase):
    def test_period_return_and_relative_strength(self) -> None:
        self.assertAlmostEqual(period_return([100, 105, 110], 2), 10.0)
        self.assertIsNone(period_return([100, 110], 2))
        self.assertAlmostEqual(relative_strength(10.0, 4.0), 6.0)
        self.assertIsNone(relative_strength(10.0, None))


class HashTests(unittest.TestCase):
    def test_hash_is_deterministic_and_sensitive(self) -> None:
        bars = trend(5)
        self.assertEqual(input_hash(bars), input_hash(list(bars)))
        changed = [*bars[:-1], bar(4, 103.0, high=104, low=101, volume=999)]
        self.assertNotEqual(input_hash(bars), input_hash(changed))


class ComputeDailyFeaturesTests(unittest.TestCase):
    def test_full_history_populates_long_windows(self) -> None:
        features = compute_daily_features("AAA", trend(300), trend(300, step=0.25))

        self.assertEqual(features.session_date, trend(300)[-1].session_date)
        self.assertEqual(features.bars_used, 253)
        self.assertIsNotNone(features.sma_200)
        self.assertIsNotNone(features.high_52w)
        self.assertAlmostEqual(
            features.sma_50,
            sum(bar.close for bar in trend(300)[-50:]) / 50,
        )
        self.assertGreater(features.rs_spy_60, 0)
        self.assertAlmostEqual(features.atr_pct, features.atr_14 / features.close * 100)

    def test_short_history_leaves_long_windows_null(self) -> None:
        features = compute_daily_features("AAA", trend(150))

        self.assertIsNone(features.sma_200)
        self.assertIsNone(features.high_52w)
        self.assertIsNone(features.low_52w)
        self.assertIsNotNone(features.sma_50)
        self.assertIsNone(features.rs_spy_20)

    def test_misaligned_benchmark_leaves_relative_strength_null(self) -> None:
        features = compute_daily_features("AAA", trend(80), trend(79))

        self.assertIsNone(features.rs_spy_20)
        self.assertIsNone(features.rs_spy_60)

    def test_relative_strength_requires_benchmark_on_both_dates(self) -> None:
        bars = trend(80)
        benchmark = [
            b for b in trend(80, step=0.25) if b.session_date != bars[-21].session_date
        ]

        features = compute_daily_features("AAA", bars, benchmark)

        self.assertIsNone(features.rs_spy_20)
        self.assertIsNotNone(features.rs_spy_60)

    def test_relative_strength_matches_same_date_returns(self) -> None:
        bars = trend(80)
        benchmark = trend(80, start=50.0, step=0.1)
        features = compute_daily_features("AAA", bars, benchmark)

        stock = (bars[-1].close - bars[-21].close) / bars[-21].close * 100
        spy = (benchmark[-1].close - benchmark[-21].close) / benchmark[-21].close * 100
        self.assertAlmostEqual(features.rs_spy_20, stock - spy)

    def test_snapshot_round_trip_recomputes_identically(self) -> None:
        inputs = select_feature_inputs(trend(300), trend(300, step=0.25))
        original = compute_daily_features("AAA", trend(300), trend(300, step=0.25))

        rebuilt = compute_daily_features(
            "AAA",
            bars_from_canonical(canonical_series(inputs.window)),
            bars_from_canonical(canonical_series(inputs.benchmark)),
        )

        self.assertEqual(len(inputs.window), 253)
        self.assertEqual(
            inputs.benchmark[0].session_date, inputs.window[0].session_date
        )
        self.assertEqual(rebuilt, original)

    def test_snapshot_key_depends_on_provenance(self) -> None:
        bars = trend(5)
        base = dict(provider="ALPACA", adjustment="all", symbol="AAA", bars=bars)

        self.assertEqual(
            snapshot_key(feed="iex", **base), snapshot_key(feed="iex", **base)
        )
        self.assertNotEqual(
            snapshot_key(feed="iex", **base), snapshot_key(feed="sip", **base)
        )

    def test_recomputation_is_reproducible(self) -> None:
        first = compute_daily_features("AAA", trend(260), trend(260))
        second = compute_daily_features("AAA", trend(260), trend(260))

        self.assertEqual(first, second)

    def test_rejects_unordered_bars(self) -> None:
        bars = trend(3)
        with self.assertRaises(ValueError):
            compute_daily_features("AAA", [bars[1], bars[0], bars[2]])

    def test_daily_bar_rejects_inconsistent_prices(self) -> None:
        with self.assertRaises(ValueError):
            DailyBar("2025-01-01", 10, 9, 8, 10, 100)


if __name__ == "__main__":
    unittest.main()
