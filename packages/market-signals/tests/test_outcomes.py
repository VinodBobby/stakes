import sys
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stakes_market_signals import DailyBar  # noqa: E402
from stakes_market_signals.outcomes import (  # noqa: E402
    HORIZON_REACHED,
    MINIMUM_CALIBRATION_SAMPLE,
    PARAMETERS_VERSION_UNKNOWN,
    STOP_GAPPED,
    STOP_TOUCHED,
    T1_TOUCHED,
    T2_TOUCHED,
    CalibrationAggregate,
    PlanLevels,
    PlanOutcome,
    RecordedTransition,
    aggregate_outcomes,
    calibration_display,
    calibration_for_trade_call,
    evaluate_plan_outcome,
    excursions,
    propose_backtest_plan,
)
from stakes_market_signals.sessions import static_session_rows  # noqa: E402
from stakes_market_signals.setup_fixtures import breakout_base_bars  # noqa: E402
from stakes_market_signals.setups import (  # noqa: E402
    CLOSE_BELOW_INVALIDATION,
    GAPPED_ABOVE_ENTRY_ZONE,
    PLAN_EXPIRED,
    PRE_OPEN_ENTERED_ENTRY_ZONE,
)

START = date(2026, 6, 1)
HISTORY_SESSIONS = 30


def weekdays(count: int, start: date = START) -> list[str]:
    days: list[str] = []
    current = start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current.isoformat())
        current += timedelta(days=1)
    return days


def bar(day: str, open_: float, high: float, low: float, close: float) -> DailyBar:
    return DailyBar(day, open_, high, low, close, 1_000_000)


def history() -> list[DailyBar]:
    """Flat bars around 100 with a two-point range, so ATR is two."""

    return [bar(day, 100, 101, 99, 100) for day in weekdays(HISTORY_SESSIONS)]


def with_sessions(*ohlc: tuple[float, float, float, float]) -> list[DailyBar]:
    days = weekdays(HISTORY_SESSIONS + len(ohlc))[HISTORY_SESSIONS:]
    return [
        *history(),
        *(bar(day, *values) for day, values in zip(days, ohlc, strict=True)),
    ]


CREATED = weekdays(HISTORY_SESSIONS)[-1]
QUIET = (100.0, 101.0, 99.5, 100.5)


def plan(**overrides: object) -> PlanLevels:
    values: dict[str, object] = {
        "plan_id": "tp-1",
        "setup_type": "pullback_trend",
        "created_session": CREATED,
        "initial_state": "ARMED",
        "entry_low": 100.0,
        "entry_high": 101.0,
        "invalidation_price": 97.0,
        "targets": (105.0, 110.0),
        "valid_until": weekdays(HISTORY_SESSIONS + 10)[-1],
        "parameters_version": 1,
    }
    values.update(overrides)
    return PlanLevels(**values)  # type: ignore[arg-type]


def evaluate(levels: PlanLevels, bars: list[DailyBar], **kwargs: object):
    return evaluate_plan_outcome(levels, bars, **kwargs)  # type: ignore[arg-type]


class EnteredOutcomeTests(unittest.TestCase):
    def test_t1_only_target_closes_at_t1(self) -> None:
        outcome = evaluate(
            plan(targets=(105.0,)),
            with_sessions(QUIET, (101.0, 105.5, 100.0, 105.0)),
        )

        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.outcome, "t1_hit")
        self.assertEqual(outcome.exit_reason, T1_TOUCHED)
        self.assertEqual(outcome.exit_price, 105.0)
        self.assertEqual(outcome.sessions_held, 2)
        self.assertEqual(outcome.entry_session, CREATED)
        self.assertEqual(outcome.entry_price, 101.0)
        self.assertFalse(outcome.ambiguous_bar)
        # Favorable stops at the target; adverse is the lowest low, 99.5.
        self.assertEqual(outcome.mfe_pct, round(4 / 101 * 100, 4))
        self.assertEqual(outcome.mfe_r, 1.0)
        self.assertEqual(outcome.mae_pct, round(1.5 / 101 * 100, 4))
        self.assertEqual(outcome.mae_r, 0.375)

    def test_t2_after_t1_is_t2_hit(self) -> None:
        outcome = evaluate(
            plan(),
            with_sessions((101, 106, 100, 105), (105, 111, 104, 110)),
        )

        self.assertEqual(outcome.outcome, "t2_hit")
        self.assertEqual(outcome.exit_reason, T2_TOUCHED)
        self.assertEqual(outcome.exit_price, 110.0)
        self.assertEqual(outcome.mfe_r, 2.25)
        self.assertEqual(outcome.mfe_pct, round(9 / 101 * 100, 4))

    def test_t1_and_t2_on_one_bar_without_stop_is_t2_hit(self) -> None:
        outcome = evaluate(plan(), with_sessions((101, 111, 100, 110)))

        self.assertEqual(outcome.outcome, "t2_hit")
        self.assertFalse(outcome.ambiguous_bar)

    def test_stop_touch_is_stopped_with_one_r_adverse(self) -> None:
        outcome = evaluate(plan(), with_sessions(QUIET, (100, 102, 96.5, 97.5)))

        self.assertEqual(outcome.outcome, "stopped")
        self.assertEqual(outcome.exit_reason, STOP_TOUCHED)
        self.assertEqual(outcome.exit_price, 97.0)
        self.assertEqual(outcome.mae_r, 1.0)
        self.assertEqual(outcome.mae_pct, round(4 / 101 * 100, 4))
        # The stop bar's high never counts: favorable comes from the quiet bar.
        self.assertEqual(outcome.mfe_r, 0.0)
        self.assertFalse(outcome.ambiguous_bar)

    def test_gap_through_stop_exits_at_the_open(self) -> None:
        outcome = evaluate(plan(), with_sessions((95, 96, 94, 95.5)))

        self.assertEqual(outcome.outcome, "stopped")
        self.assertEqual(outcome.exit_reason, STOP_GAPPED)
        self.assertEqual(outcome.exit_price, 95.0)
        self.assertEqual(outcome.mae_r, 1.5)

    def test_bar_touching_stop_and_t1_counts_stop_first_and_flags(self) -> None:
        outcome = evaluate(
            plan(), with_sessions((101.5, 102.5, 100, 102), (101, 106, 96, 100))
        )

        self.assertEqual(outcome.outcome, "stopped")
        self.assertTrue(outcome.ambiguous_bar)
        self.assertEqual(outcome.exit_price, 97.0)
        self.assertEqual(outcome.mfe_r, 0.375)
        self.assertEqual(outcome.mae_r, 1.0)

    def test_bar_touching_stop_and_t2_after_t1_stays_t1_and_flags(self) -> None:
        outcome = evaluate(
            plan(), with_sessions((101, 106, 100, 105), (104, 111, 96, 100))
        )

        self.assertEqual(outcome.outcome, "t1_hit")
        self.assertEqual(outcome.exit_reason, STOP_TOUCHED)
        self.assertTrue(outcome.ambiguous_bar)
        self.assertEqual(outcome.mfe_r, 1.25)

    def test_stop_after_t1_without_t2_touch_is_not_ambiguous(self) -> None:
        outcome = evaluate(
            plan(), with_sessions((101, 106, 100, 105), (104, 105, 96, 97))
        )

        self.assertEqual(outcome.outcome, "t1_hit")
        self.assertFalse(outcome.ambiguous_bar)

    def test_horizon_without_target_is_expired_at_the_close(self) -> None:
        held = [QUIET] * 14 + [(100.0, 101.0, 99.5, 100.25)]
        outcome = evaluate(plan(), with_sessions(*held, QUIET))

        self.assertEqual(outcome.outcome, "expired")
        self.assertEqual(outcome.exit_reason, HORIZON_REACHED)
        self.assertEqual(outcome.sessions_held, 15)
        self.assertEqual(outcome.exit_price, 100.25)
        self.assertIsNotNone(outcome.mfe_pct)

    def test_horizon_after_t1_is_t1_hit(self) -> None:
        held = [(101.0, 106.0, 100.0, 105.0)] + [(104.0, 105.0, 103.0, 104.0)] * 9
        outcome = evaluate(plan(setup_type="breakout_base"), with_sessions(*held))

        self.assertEqual(outcome.outcome, "t1_hit")
        self.assertEqual(outcome.exit_reason, HORIZON_REACHED)
        self.assertEqual(outcome.sessions_held, 10)

    def test_open_trade_has_no_outcome_yet(self) -> None:
        self.assertIsNone(evaluate(plan(), with_sessions(QUIET, QUIET)))


class PreEntryOutcomeTests(unittest.TestCase):
    def waiting(self, **overrides: object) -> PlanLevels:
        values: dict[str, object] = {
            "initial_state": "WAITING",
            "entry_low": 98.0,
            "entry_high": 98.5,
            "invalidation_price": 96.0,
            "valid_until": weekdays(HISTORY_SESSIONS + 3)[-1],
        }
        values.update(overrides)
        return plan(**values)

    def test_unfilled_plan_expires_after_valid_until(self) -> None:
        outcome = evaluate(self.waiting(), with_sessions(*[QUIET] * 4))

        self.assertEqual(outcome.outcome, "expired")
        self.assertEqual(outcome.exit_reason, PLAN_EXPIRED)
        self.assertIsNone(outcome.entry_session)
        self.assertIsNone(outcome.mfe_pct)
        self.assertIsNone(outcome.mae_r)
        self.assertEqual(outcome.sessions_held, 0)
        self.assertEqual(outcome.closed_session, weekdays(HISTORY_SESSIONS + 4)[-1])

    def test_unfilled_plan_before_valid_until_is_open(self) -> None:
        self.assertIsNone(evaluate(self.waiting(), with_sessions(*[QUIET] * 3)))

    def test_gap_above_zone_abandons(self) -> None:
        outcome = evaluate(self.waiting(), with_sessions((101.0, 102.0, 100.5, 101.5)))

        self.assertEqual(outcome.outcome, "abandoned")
        self.assertEqual(outcome.exit_reason, GAPPED_ABOVE_ENTRY_ZONE)

    def test_close_below_invalidation_before_entry_abandons(self) -> None:
        outcome = evaluate(self.waiting(), with_sessions((99.0, 99.5, 95.0, 95.5)))

        self.assertEqual(outcome.outcome, "abandoned")
        self.assertEqual(outcome.exit_reason, CLOSE_BELOW_INVALIDATION)
        self.assertIsNone(outcome.entry_session)

    def test_close_inside_zone_activates_and_excludes_the_activation_bar(
        self,
    ) -> None:
        bars = with_sessions(
            (99.0, 99.5, 95.5, 98.2),
            (98.2, 99.0, 97.0, 98.5),
            (98.5, 104.0, 98.0, 103.5),
        )
        outcome = evaluate(self.waiting(targets=(103.0,)), bars)

        activation = weekdays(HISTORY_SESSIONS + 1)[-1]
        self.assertEqual(outcome.entry_session, activation)
        self.assertEqual(outcome.outcome, "t1_hit")
        self.assertEqual(outcome.sessions_held, 2)
        # The activation bar's 95.5 low is not part of the trade.
        self.assertEqual(outcome.mae_r, round(1.5 / 2.5, 4))

    def test_recorded_conversion_activates_the_plan(self) -> None:
        converted_on = weekdays(HISTORY_SESSIONS + 1)[-1]
        outcome = evaluate(
            self.waiting(targets=(103.0,)),
            with_sessions(QUIET, (100.0, 103.5, 99.0, 103.0)),
            transitions=(
                RecordedTransition(
                    "CONVERTED",
                    converted_on,
                    "PAPER_PREVIEW_CREATED",
                    f"{converted_on}T15:00:00Z",
                ),
            ),
        )

        self.assertEqual(outcome.entry_session, converted_on)
        self.assertEqual(outcome.outcome, "t1_hit")

    def test_recorded_close_wins_a_same_session_tie(self) -> None:
        session = weekdays(HISTORY_SESSIONS + 1)[-1]
        outcome = evaluate(
            self.waiting(),
            with_sessions((99.0, 99.5, 97.0, 98.2)),
            transitions=(
                RecordedTransition(
                    "INVALIDATED", session, "MANUAL_INVALIDATION", f"{session}Z"
                ),
            ),
        )

        self.assertEqual(outcome.outcome, "abandoned")
        self.assertEqual(outcome.exit_reason, "MANUAL_INVALIDATION")
        self.assertEqual(outcome.closed_observed_at, f"{session}Z")

    def test_recorded_expiry_needs_no_bars(self) -> None:
        later = weekdays(HISTORY_SESSIONS + 5)[-1]
        outcome = evaluate(
            self.waiting(),
            history(),
            transitions=(
                RecordedTransition("EXPIRED", later, PLAN_EXPIRED, f"{later}Z"),
            ),
        )

        self.assertEqual(outcome.outcome, "expired")
        self.assertEqual(outcome.closed_session, later)

    def test_pre_open_entry_gapping_below_the_stop_closes_on_its_session(
        self,
    ) -> None:
        session = weekdays(HISTORY_SESSIONS + 1)[-1]
        outcome = evaluate(
            self.waiting(),
            with_sessions((95.0, 96.5, 94.5, 95.5)),
            transitions=(
                RecordedTransition(
                    "ARMED",
                    session,
                    PRE_OPEN_ENTERED_ENTRY_ZONE,
                    f"{session}T13:00:00Z",
                ),
            ),
        )

        self.assertEqual(outcome.entry_session, session)
        self.assertEqual(outcome.outcome, "stopped")
        self.assertEqual(outcome.exit_reason, STOP_GAPPED)
        self.assertEqual(outcome.sessions_held, 1)

    def test_pre_open_entry_observed_after_its_session_skips_that_bar(
        self,
    ) -> None:
        session = weekdays(HISTORY_SESSIONS + 1)[-1]
        next_day = (date.fromisoformat(session) + timedelta(days=1)).isoformat()
        outcome = evaluate(
            self.waiting(),
            with_sessions((98.0, 98.5, 95.0, 95.5)),
            transitions=(
                RecordedTransition(
                    "ARMED",
                    session,
                    PRE_OPEN_ENTERED_ENTRY_ZONE,
                    f"{next_day}T13:00:00Z",
                ),
            ),
        )

        self.assertIsNone(outcome)

    def test_saturday_pre_open_entry_mapped_to_friday_skips_fridays_bar(
        self,
    ) -> None:
        sessions = weekdays(HISTORY_SESSIONS + 6)[HISTORY_SESSIONS:]
        friday_index = next(
            index
            for index, day in enumerate(sessions)
            if date.fromisoformat(day).weekday() == 4
        )
        friday = sessions[friday_index]
        saturday = (date.fromisoformat(friday) + timedelta(days=1)).isoformat()
        outcome = evaluate(
            self.waiting(valid_until=weekdays(HISTORY_SESSIONS + 10)[-1]),
            with_sessions(*[QUIET] * friday_index, (98.0, 98.5, 95.0, 95.5)),
            transitions=(
                RecordedTransition(
                    "ARMED",
                    friday,
                    PRE_OPEN_ENTERED_ENTRY_ZONE,
                    f"{saturday}T13:00:00Z",
                ),
            ),
        )

        self.assertIsNone(outcome)

    def test_pre_open_coded_entry_after_the_open_skips_its_session_bar(
        self,
    ) -> None:
        session = weekdays(HISTORY_SESSIONS + 1)[-1]
        outcome = evaluate(
            self.waiting(),
            with_sessions((98.0, 98.5, 95.0, 95.5)),
            transitions=(
                RecordedTransition(
                    "ARMED",
                    session,
                    PRE_OPEN_ENTERED_ENTRY_ZONE,
                    f"{session}T21:00:00Z",
                ),
            ),
        )

        self.assertIsNone(outcome)

    def test_pre_open_entry_opening_exactly_at_the_stop_is_gapped(self) -> None:
        session = weekdays(HISTORY_SESSIONS + 1)[-1]
        outcome = evaluate(
            self.waiting(),
            with_sessions((96.0, 97.0, 95.5, 96.5)),
            transitions=(
                RecordedTransition(
                    "ARMED",
                    session,
                    PRE_OPEN_ENTERED_ENTRY_ZONE,
                    f"{session}T13:00:00Z",
                ),
            ),
        )

        self.assertEqual(outcome.outcome, "stopped")
        self.assertEqual(outcome.exit_reason, STOP_GAPPED)
        self.assertEqual(outcome.sessions_held, 1)

    def test_naive_pre_open_timestamp_is_rejected(self) -> None:
        session = weekdays(HISTORY_SESSIONS + 1)[-1]
        with self.assertRaisesRegex(ValueError, "PLAN_OUTCOMES_NAIVE_TIMESTAMP"):
            evaluate(
                self.waiting(),
                with_sessions(QUIET),
                transitions=(
                    RecordedTransition(
                        "ARMED",
                        session,
                        PRE_OPEN_ENTERED_ENTRY_ZONE,
                        f"{session}T09:00:00",
                    ),
                ),
            )


class OutcomeContextTests(unittest.TestCase):
    def test_regime_defaults_to_not_configured(self) -> None:
        outcome = evaluate(plan(), with_sessions((101, 111, 100, 110)))

        self.assertEqual(outcome.regime_at_entry, "not_configured")

    def test_regime_is_read_for_the_entry_session(self) -> None:
        seen: list[str] = []

        def lookup(session_date: str) -> str | None:
            seen.append(session_date)
            return "risk_on"

        outcome = evaluate(
            plan(), with_sessions((101, 111, 100, 110)), regime_lookup=lookup
        )

        self.assertEqual(seen, [CREATED])
        self.assertEqual(outcome.regime_at_entry, "risk_on")

    def test_unknown_parameters_version_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, PARAMETERS_VERSION_UNKNOWN):
            evaluate(plan(parameters_version=99), with_sessions(QUIET))

    def test_evaluation_is_deterministic(self) -> None:
        bars = with_sessions((101, 106, 100, 105), (104, 111, 96, 100))

        self.assertEqual(evaluate(plan(), bars), evaluate(plan(), list(bars)))

    def test_excursions_in_percent_and_r(self) -> None:
        self.assertEqual(
            excursions(entry=100.0, stop=95.0, highest=110.0, lowest=97.5),
            {"mfe_pct": 10.0, "mae_pct": 2.5, "mfe_r": 2.0, "mae_r": 0.5},
        )
        with self.assertRaises(ValueError):
            excursions(entry=100.0, stop=100.0, highest=101.0, lowest=99.0)


def closed(
    outcome: str,
    *,
    setup_type: str = "pullback_trend",
    regime: str = "risk_on",
    version: int = 1,
    closed_session: str = "2026-10-01",
    mfe_pct: float | None = 2.0,
    mae_pct: float | None = 1.0,
) -> PlanOutcome:
    entered = outcome != "abandoned"
    # Use HORIZON_REACHED for entered expired outcomes
    exit_reason = HORIZON_REACHED if outcome == "expired" and entered else "X"
    return PlanOutcome(
        plan_id=f"tp-{outcome}-{closed_session}",
        setup_type=setup_type,
        regime_at_entry=regime,
        entry_session="2026-09-20" if entered else None,
        entry_price=100.0,
        exit_price=100.0 if entered else None,
        exit_reason=exit_reason,
        outcome=outcome,  # type: ignore[arg-type]
        mfe_pct=mfe_pct if entered else None,
        mae_pct=mae_pct if entered else None,
        mfe_r=(mfe_pct / 2) if entered and mfe_pct is not None else None,
        mae_r=(mae_pct / 2) if entered and mae_pct is not None else None,
        sessions_held=3 if entered else 0,
        ambiguous_bar=False,
        closed_session=closed_session,
        closed_observed_at=None,
        parameters_version=version,
    )


class CalibrationAggregationTests(unittest.TestCase):
    def test_rates_and_medians_per_setup_regime_and_version(self) -> None:
        outcomes = [
            closed("t1_hit", mfe_pct=3.0),
            closed("t2_hit", mfe_pct=6.0),
            closed("stopped", mfe_pct=0.5, mae_pct=2.0),
            closed("expired", mfe_pct=1.0),
            closed("abandoned"),
            closed("t1_hit", regime="neutral"),
            closed("t1_hit", version=2),
        ]

        aggregates = {
            item.key: item for item in aggregate_outcomes(outcomes, source="live")
        }

        main = aggregates[("pullback_trend", "risk_on", 1)]
        self.assertEqual(len(aggregates), 3)
        self.assertEqual(main.source, "live")
        self.assertEqual(main.n, 5)
        self.assertEqual(main.entered_n, 4)
        self.assertEqual(main.fill_rate, 0.8)
        self.assertEqual(main.t1_before_stop_rate, 0.5)  # 2 of 4 entered
        self.assertEqual(main.stop_rate, 0.25)  # 1 of 4 entered
        self.assertEqual(main.expired_unfilled_rate, 0.0)  # 0 of 5 total
        self.assertEqual(main.horizon_expiry_rate, 0.25)  # 1 of 4 entered
        self.assertEqual(main.abandoned_rate, 0.2)  # 1 of 5 total
        self.assertEqual(main.median_mfe_pct, 2.0)
        self.assertEqual(main.median_mae_pct, 1.0)
        self.assertEqual(main.median_mfe_r, 1.0)
        self.assertEqual(main.outcome_counts["abandoned"], 1)
        self.assertEqual(aggregates[("pullback_trend", "neutral", 1)].n, 1)
        self.assertEqual(aggregates[("pullback_trend", "risk_on", 2)].n, 1)

    def test_rolling_window_drops_older_and_future_outcomes(self) -> None:
        outcomes = [
            closed("t1_hit", closed_session="2025-11-10"),
            closed("stopped", closed_session="2026-10-01"),
            closed("t1_hit", closed_session="2026-11-09"),
            closed("t1_hit", closed_session="2026-11-11"),
        ]

        (aggregate,) = aggregate_outcomes(
            outcomes, source="live", window_end="2026-11-10", window_days=365
        )

        self.assertEqual(aggregate.n, 2)
        self.assertEqual(aggregate.window_start, "2025-11-11")
        self.assertEqual(aggregate.window_end, "2026-11-10")
        self.assertEqual(aggregate.t1_before_stop_rate, 0.5)

    def test_unentered_groups_have_no_median_excursions(self) -> None:
        (aggregate,) = aggregate_outcomes([closed("abandoned")], source="backtest")

        self.assertEqual(aggregate.source, "backtest")
        self.assertIsNone(aggregate.median_mfe_pct)
        self.assertIsNone(aggregate.median_mae_r)

    def test_unknown_source_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            aggregate_outcomes([], source="blended")  # type: ignore[arg-type]


def aggregate(
    source: str, n: int, rate: float = 0.54, regime: str = "risk_on"
) -> CalibrationAggregate:
    return CalibrationAggregate(
        source=source,  # type: ignore[arg-type]
        setup_type="pullback_trend",
        regime_at_entry=regime,
        parameters_version=1,
        n=n,
        entered_n=n,
        fill_rate=1.0,
        t1_before_stop_rate=rate,
        stop_rate=0.3,
        expired_unfilled_rate=0.05,
        horizon_expiry_rate=0.05,
        abandoned_rate=0.06,
        median_mfe_pct=3.2,
        median_mae_pct=1.1,
        median_mfe_r=1.4,
        median_mae_r=0.5,
        window_start="2025-11-11",
        window_end="2026-11-10",
    )


class MinimumSampleGateTests(unittest.TestCase):
    def lookup(self, *aggregates: CalibrationAggregate, regime: str = "risk_on"):
        return calibration_for_trade_call(
            aggregates,
            setup_type="pullback_trend",
            regime=regime,
            parameters_version=1,
        )

    def test_display_format(self) -> None:
        self.assertEqual(
            calibration_display(aggregate("live", 212)),
            "T1 before stop: 54%, n = 212, pullback_trend in risk_on, live outcomes",
        )

    def test_below_minimum_sample_shows_no_rate(self) -> None:
        self.assertEqual(MINIMUM_CALIBRATION_SAMPLE, 50)
        live_result = self.lookup(aggregate("live", 49))
        self.assertIsNotNone(live_result)
        self.assertEqual(live_result.get("status"), "unavailable")
        self.assertEqual(live_result.get("reason"), "BACKTEST_EXECUTOR_NOT_CONFIGURED")
        
        backtest_result = self.lookup(aggregate("backtest", 49))
        self.assertIsNotNone(backtest_result)
        self.assertEqual(backtest_result.get("status"), "unavailable")
        self.assertEqual(backtest_result.get("reason"), "BACKTEST_SAMPLE_BELOW_MINIMUM")
        
        empty_result = self.lookup()
        self.assertIsNotNone(empty_result)
        self.assertEqual(empty_result.get("status"), "unavailable")
        self.assertEqual(empty_result.get("reason"), "BACKTEST_EXECUTOR_NOT_CONFIGURED")

    def test_minimum_sample_shows_rate_with_sample_source_setup_and_regime(
        self,
    ) -> None:
        result = self.lookup(aggregate("live", 50))

        self.assertEqual(result["n"], 50)
        self.assertEqual(result["source"], "live")
        self.assertEqual(result["setup_type"], "pullback_trend")
        self.assertEqual(result["regime"], "risk_on")
        self.assertEqual(result["rate_pct"], 54)
        self.assertEqual(
            result["display"],
            "T1 before stop: 54%, n = 50, pullback_trend in risk_on, live outcomes",
        )

    def test_backtest_prior_until_live_reaches_minimum(self) -> None:
        prior = self.lookup(aggregate("live", 49, 0.9), aggregate("backtest", 400))
        live = self.lookup(aggregate("live", 50, 0.6), aggregate("backtest", 400))

        self.assertEqual(prior["source"], "backtest")
        self.assertEqual(prior["n"], 400)
        self.assertEqual(prior["rate"], 0.54)
        self.assertTrue(prior["display"].endswith("backtest outcomes"))
        self.assertEqual(live["source"], "live")
        self.assertEqual(live["rate"], 0.6)

    def test_lookup_matches_regime_and_version_exactly(self) -> None:
        # Regime mismatch: risk_off vs risk_on
        result1 = self.lookup(aggregate("live", 80), regime="risk_off")
        self.assertIsNotNone(result1)
        self.assertEqual(result1.get("status"), "unavailable")
        
        # Parameters version mismatch: 2 vs 1
        result2 = calibration_for_trade_call(
            [aggregate("live", 80)],
            setup_type="pullback_trend",
            regime="risk_on",
            parameters_version=2,
        )
        self.assertIsNotNone(result2)
        self.assertEqual(result2.get("status"), "unavailable")
        
        # Exact match when not_configured
        self.assertIsNotNone(
            self.lookup(aggregate("live", 80, regime="not_configured"), regime=None)
        )

    def test_half_percent_rounds_up(self) -> None:
        self.assertIn("55%", calibration_display(aggregate("live", 60, 0.545)))

    def test_lookup_returns_not_configured_when_no_backtest_exists(self) -> None:
        result = self.lookup(aggregate("live", 49))
        
        self.assertIsNotNone(result)
        self.assertEqual(result.get("status"), "unavailable")
        self.assertEqual(result.get("reason"), "BACKTEST_EXECUTOR_NOT_CONFIGURED")

    def test_lookup_returns_below_minimum_when_backtest_exists_but_small(self) -> None:
        result = self.lookup(aggregate("live", 49), aggregate("backtest", 30))
        
        self.assertIsNotNone(result)
        self.assertEqual(result.get("status"), "unavailable")
        self.assertEqual(result.get("reason"), "BACKTEST_SAMPLE_BELOW_MINIMUM")
        self.assertEqual(result.get("entered_n"), 30)
        self.assertEqual(result.get("minimum_sample"), 50)


class BacktestPlanTests(unittest.TestCase):
    def test_backtest_plan_uses_the_live_setup_rules(self) -> None:
        bars = breakout_base_bars(weekdays(60))

        levels = propose_backtest_plan("bt-1", "AAA", bars, minimum_rr=2.0)

        self.assertIsNotNone(levels)
        self.assertEqual(levels.setup_type, "breakout_base")
        self.assertEqual(levels.created_session, bars[-1].session_date)
        self.assertEqual(levels.parameters_version, 1)
        self.assertGreater(levels.entry_high, levels.invalidation_price)
        self.assertTrue(levels.targets)

    def test_backtest_plan_review_horizon_skips_market_holidays(self) -> None:
        # The tenth session after 2026-11-13 skips Thanksgiving (2026-11-26).
        bars = breakout_base_bars(weekdays(60, date(2026, 8, 24)))
        self.assertEqual(bars[-1].session_date, "2026-11-13")

        levels = propose_backtest_plan("bt-1", "AAA", bars, minimum_rr=2.0)

        later = [
            row[0].isoformat()
            for row in static_session_rows(date(2026, 11, 14), date(2026, 12, 31))
        ]
        self.assertNotIn("2026-11-26", later)
        self.assertEqual(levels.valid_until, later[9])

    def test_backtest_plan_respects_minimum_reward_risk(self) -> None:
        bars = breakout_base_bars(weekdays(60))

        self.assertIsNone(propose_backtest_plan("bt-1", "AAA", bars, minimum_rr=9.0))

    def test_backtest_outcome_round_trip(self) -> None:
        bars = breakout_base_bars(weekdays(60))
        levels = propose_backtest_plan("bt-1", "AAA", bars, minimum_rr=2.0)
        target = levels.targets[-1]
        days = weekdays(61)
        after = DailyBar(days[-1], target, target + 1, target - 0.5, target + 0.5, 1)

        outcome = evaluate_plan_outcome(
            replace(levels, initial_state="ARMED"), [*bars, after]
        )

        self.assertIn(outcome.outcome, {"t1_hit", "t2_hit"})


if __name__ == "__main__":
    unittest.main()
