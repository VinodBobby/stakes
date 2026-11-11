import sys
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stakes_market_signals import DailyBar, compute_daily_features  # noqa: E402
from stakes_market_signals.role_records import confidence_cap_reasons  # noqa: E402
from stakes_market_signals.setup_fixtures import (  # noqa: E402
    breakout_base_bars,
    pullback_trend_bars,
    reclaim_bars,
    regime_snapshot_fixture,
)
from stakes_market_signals.setups import (  # noqa: E402
    EXTENDED_FROM_SMA20,
    GAPPED_ABOVE_ENTRY_ZONE,
    REWARD_RISK_BELOW_MINIMUM,
    TRADE_PLAN_TRANSITION_INVALID,
    ExitInputs,
    SetupInputs,
    SetupMatch,
    SetupParameters,
    SizingInputs,
    build_trade_plan,
    evaluate_plan_session,
    evaluate_setups,
    event_check,
    gap_abandon_reason,
    initial_plan_state,
    plan_creation_event,
    propose_call,
    require_transition,
    reward_risk,
    session_after,
    size_hint,
    static_upcoming_sessions,
    structural_targets,
    trade_plan_record,
)
from stakes_market_signals.trade_call import (  # noqa: E402
    AccountInputs,
    LatestQuote,
    SessionClock,
    TradeCallInputs,
    TradeCallParameters,
    build_stored_inputs,
    compute_trade_call,
)

SESSION = date(2026, 11, 9)
NOW = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)
FULL_SIZING = SizingInputs(
    equity=100_000,
    cash_balance=60_000,
    position_market_value=0,
    max_single_position_pct=10,
    cash_buffer_pct=5,
    strategy_allocation_limit_pct=10,
    strategy_remaining_budget_value=10_000,
)


def sessions(count: int, end: date = SESSION) -> list[str]:
    days: list[str] = []
    current = end
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current.isoformat())
        current -= timedelta(days=1)
    return days[::-1]


def setup_inputs(bars: list[DailyBar]) -> SetupInputs:
    features = compute_daily_features("AAA", bars)
    return SetupInputs(
        session_date=features.session_date,
        close=features.close,
        sma_20=features.sma_20,
        sma_50=features.sma_50,
        sma_200=features.sma_200,
        atr_14=features.atr_14,
        avg_volume_20=features.avg_volume_20,
        high_52w=features.high_52w,
        bars=tuple(bars),
    )


def no_exit(close: float) -> ExitInputs:
    return ExitInputs(close, None, None, None, None, ("support",), 0.0)


def propose(bars: list[DailyBar], **overrides: object):
    inputs = setup_inputs(bars)
    values: dict[str, object] = {
        "setup_inputs": inputs,
        "exit_inputs": no_exit(inputs.close),
        "policy_blocks": [],
        "minimum_rr": 2.0,
        "risk_per_trade_pct": 0.5,
        "avoid_earnings_window": True,
        "sizing": FULL_SIZING,
        "regime": "risk_on",
    }
    values.update(overrides)
    return propose_call(**values)  # type: ignore[arg-type]


def matched(bars: list[DailyBar], parameters: SetupParameters | None = None):
    evaluations = evaluate_setups(setup_inputs(bars), parameters or SetupParameters())
    return {item.setup_type: item for item in evaluations}


class BreakoutBaseTests(unittest.TestCase):
    def test_close_above_base_on_volume_after_contraction_triggers(self) -> None:
        bars = breakout_base_bars(sessions(60))
        evaluation = matched(bars)["breakout_base"]

        match = evaluation.match
        self.assertIsNotNone(match)
        evidence = match.trigger["evidence"]
        base_high, base_low = evidence["base_high"], evidence["base_low"]
        atr = setup_inputs(bars).atr_14
        self.assertGreaterEqual(evidence["base_sessions"], 15)
        self.assertLessEqual(evidence["base_sessions"], 40)
        self.assertLessEqual(base_high - base_low, 4 * atr + 1e-9)
        self.assertGreaterEqual(evidence["relative_volume"], 1.5)
        self.assertLessEqual(evidence["atr_14"], 0.85 * evidence["atr_14_earlier"])
        self.assertAlmostEqual(match.entry_low, base_high)
        self.assertAlmostEqual(match.entry_high, base_high + 0.5 * atr)
        self.assertAlmostEqual(
            match.invalidation_price,
            max((base_high + base_low) / 2, base_high - atr),
        )
        self.assertAlmostEqual(match.measured_move, 2 * base_high - base_low)

    def test_buy_call_measures_reward_risk_from_top_of_entry_zone(self) -> None:
        proposal = propose(breakout_base_bars(sessions(60)))

        self.assertEqual(proposal.final_call, "BUY_CALL")
        plan = proposal.plan
        self.assertEqual(plan.setup_type, "breakout_base")
        self.assertEqual(plan.targets[0]["basis"], "MEASURED_MOVE")
        entry, stop = plan.entry_high, plan.invalidation_price
        target = plan.targets[0]["price"]
        rr = plan.risk_reward
        self.assertEqual(rr["entry_price"], entry)
        self.assertEqual(rr["invalidation_price"], stop)
        self.assertAlmostEqual(rr["rr_to_t1"], (target - entry) / (entry - stop), 2)
        self.assertAlmostEqual(
            rr["upside_pct_to_t1"], (target - entry) / entry * 100, 2
        )
        self.assertAlmostEqual(rr["downside_pct"], (entry - stop) / entry * 100, 2)
        self.assertIsNone(rr["rr_to_t2"])
        self.assertEqual(plan.valid_until, session_after(SESSION.isoformat(), 10))

    def test_structural_resistance_is_t1_before_measured_move(self) -> None:
        proposal = propose(breakout_base_bars(sessions(60), overhead_resistance=155.5))

        targets = proposal.plan.targets
        self.assertEqual(
            [(target["label"], target["basis"]) for target in targets],
            [("T1", "SWING_HIGH"), ("T2", "MEASURED_MOVE")],
        )
        self.assertEqual(targets[0]["price"], 155.5)
        self.assertIsNotNone(proposal.plan.risk_reward["rr_to_t2"])

    def test_failed_breakouts_do_not_trigger(self) -> None:
        cases = {
            "BREAKOUT_VOLUME_INSUFFICIENT": (
                breakout_base_bars(sessions(60), breakout_volume_multiple=1.1),
                None,
            ),
            "ATR_NOT_CONTRACTED": (
                breakout_base_bars(sessions(60)),
                SetupParameters(breakout_max_atr_ratio=0.3),
            ),
            "BREAKOUT_CLOSE_NOT_ABOVE_BASE": (
                breakout_base_bars(sessions(60), breakout_close_atr=-0.5),
                None,
            ),
            "BASE_NOT_FOUND": (
                breakout_base_bars(sessions(60)),
                SetupParameters(base_max_range_atr=0.5),
            ),
        }
        for reason, (bars, parameters) in cases.items():
            with self.subTest(reason=reason):
                evaluation = matched(bars, parameters)["breakout_base"]
                self.assertIsNone(evaluation.match)
                self.assertEqual(evaluation.reason_code, reason)

    def test_extended_breakout_is_no_trade(self) -> None:
        proposal = propose(breakout_base_bars(sessions(60), breakout_close_atr=4))

        self.assertEqual(proposal.final_call, "NO_TRADE")
        self.assertEqual(proposal.reason_codes, (EXTENDED_FROM_SMA20,))
        self.assertIsNone(proposal.plan)

    def test_reward_risk_below_minimum_is_no_trade(self) -> None:
        proposal = propose(breakout_base_bars(sessions(60)), minimum_rr=3.0)

        self.assertEqual(proposal.final_call, "NO_TRADE")
        self.assertIn(REWARD_RISK_BELOW_MINIMUM, proposal.reason_codes)


class PullbackTrendTests(unittest.TestCase):
    def test_pullback_to_average_then_close_above_prior_high_triggers(self) -> None:
        bars = pullback_trend_bars(sessions(260))
        proposal = propose(bars)

        self.assertEqual(proposal.final_call, "BUY_CALL")
        plan = proposal.plan
        self.assertEqual(plan.setup_type, "pullback_trend")
        evidence = plan.trigger["evidence"]
        self.assertGreaterEqual(evidence["pullback_rsi_14"], 40)
        self.assertLessEqual(evidence["pullback_rsi_14"], 55)
        atr = setup_inputs(bars).atr_14
        prior_high = bars[-2].high
        self.assertEqual(plan.entry_low, round(prior_high, 2))
        self.assertEqual(plan.entry_high, round(prior_high + 0.3 * atr, 2))
        self.assertEqual(
            plan.invalidation_price,
            round(evidence["pullback_swing_low"] - 0.25 * atr, 2),
        )
        self.assertEqual(plan.invalidation_basis, "PULLBACK_SWING_LOW_MINUS_ATR")
        self.assertEqual(plan.targets[0]["basis"], "SWING_HIGH")
        self.assertEqual(plan.valid_until, session_after(SESSION.isoformat(), 15))

    def test_failed_pullbacks_do_not_trigger(self) -> None:
        cases = {
            "PULLBACK_CLOSE_NOT_ABOVE_PRIOR_HIGH": (
                pullback_trend_bars(sessions(260), trigger=False),
                None,
            ),
            "PULLBACK_RSI_OUT_OF_RANGE": (
                pullback_trend_bars(sessions(260)),
                SetupParameters(pullback_rsi_max=50),
            ),
            "PULLBACK_NOT_AT_AVERAGE": (
                pullback_trend_bars(sessions(260), pullback_step=0.8),
                None,
            ),
            "PULLBACK_INPUTS_UNAVAILABLE": (
                pullback_trend_bars(sessions(210))[-60:],
                None,
            ),
        }
        for reason, (bars, parameters) in cases.items():
            with self.subTest(reason=reason):
                evaluation = matched(bars, parameters)["pullback_trend"]
                self.assertIsNone(evaluation.match)
                self.assertEqual(evaluation.reason_code, reason)


class ReclaimTests(unittest.TestCase):
    def test_close_back_above_broken_support_triggers(self) -> None:
        bars = reclaim_bars(sessions(60))
        proposal = propose(bars)

        self.assertEqual(proposal.final_call, "BUY_CALL")
        plan = proposal.plan
        self.assertEqual(plan.setup_type, "reclaim")
        evidence = plan.trigger["evidence"]
        atr = setup_inputs(bars).atr_14
        self.assertEqual(plan.entry_low, round(evidence["support"], 2))
        self.assertEqual(plan.entry_high, round(evidence["support"] + 0.5 * atr, 2))
        self.assertEqual(plan.invalidation_price, round(evidence["breakdown_low"], 2))
        self.assertEqual(plan.invalidation_basis, "FAILED_BREAKDOWN_LOW")
        self.assertEqual(evidence["sessions_below_support"], 2)

    def test_reclaims_outside_the_window_or_unreclaimed_do_not_trigger(self) -> None:
        for name, bars in {
            "unreclaimed": reclaim_bars(sessions(60), reclaimed=False),
            "too_late": reclaim_bars(sessions(60), sessions_below=4),
        }.items():
            with self.subTest(name=name):
                evaluation = matched(bars)["reclaim"]
                self.assertIsNone(evaluation.match)
                self.assertEqual(evaluation.reason_code, "RECLAIM_NOT_FOUND")


class TargetTests(unittest.TestCase):
    def test_missing_evidence_targets_are_r_multiples_without_reward_risk(self) -> None:
        targets = structural_targets(
            entry=100.0,
            stop=98.0,
            bars=(),
            high_52w=None,
            measured_move=None,
            minimum_rr=2.0,
        )

        self.assertEqual(
            [(target["price"], target["basis"]) for target in targets],
            [(102.0, "R_MULTIPLE"), (104.0, "R_MULTIPLE")],
        )
        self.assertIsNone(reward_risk(100.0, 98.0, targets))

    def test_plan_without_evidence_targets_caps_confidence(self) -> None:
        inputs = replace(setup_inputs(reclaim_bars(sessions(60))), bars=())
        plan = build_trade_plan(
            SetupMatch(
                setup_type="reclaim",
                trigger={"condition": "test", "parameters_version": 1},
                entry_low=99.0,
                entry_high=100.0,
                invalidation_price=98.0,
                invalidation_basis="FAILED_BREAKDOWN_LOW",
            ),
            inputs,
            minimum_rr=2.0,
            risk_per_trade_pct=0.5,
            sizing=FULL_SIZING,
            valid_until="2026-11-23",
            regime="risk_on",
        )

        self.assertIsNone(plan.risk_reward)
        self.assertFalse(plan.evidence_targets)
        self.assertEqual(
            confidence_cap_reasons(
                {
                    "final_call": "BUY_CALL",
                    "targets": plan.targets,
                    "event_check": event_check_configured(),
                }
            ),
            ["TARGETS_R_MULTIPLE_ONLY"],
        )

    def test_52_week_high_set_by_the_latest_bar_is_not_resistance(self) -> None:
        bars = [
            DailyBar(f"2026-01-{day:02d}", 10, 11, 9, 10, 100) for day in range(1, 6)
        ]
        bars.append(DailyBar("2026-01-06", 10, 20, 9, 19, 100))

        self.assertEqual(
            structural_targets(
                entry=12.0,
                stop=11.0,
                bars=bars,
                high_52w=20.0,
                measured_move=None,
                minimum_rr=2.0,
            )[0]["basis"],
            "R_MULTIPLE",
        )


def event_check_configured() -> dict[str, object]:
    return event_check(
        avoid_earnings_window=True,
        earnings_dates=(),
        start="2026-11-09",
        end="2026-11-23",
    )


class SizingTests(unittest.TestCase):
    def test_risk_based_shares_then_caps_then_regime(self) -> None:
        hint = size_hint(
            entry=100.0,
            regime="risk_on",
            invalidation=98.0,
            risk_per_trade_pct=0.5,
            sizing=SizingInputs(
                equity=100_000,
                cash_balance=60_000,
                position_market_value=0,
                max_single_position_pct=50,
                cash_buffer_pct=5,
                strategy_allocation_limit_pct=50,
                strategy_remaining_budget_value=50_000,
            ),
        )

        self.assertEqual(hint["risk_budget"], 500.0)
        self.assertEqual(hint["risk_based_shares"], 250)
        self.assertEqual(hint["applied_caps"], [])
        self.assertEqual(hint["shares"], 250)
        self.assertEqual(hint["regime"], "risk_on")
        self.assertEqual(hint["regime_size_multiplier"], 1.0)
        self.assertEqual(hint["position_value"], 25_000.0)

    def test_each_policy_cap_reports_when_it_binds(self) -> None:
        cases = {
            "max_single_position_pct": (
                SizingInputs(100_000, 60_000, 2_000, 10, 5, 50, 50_000),
                80,
            ),
            "cash_buffer_pct": (
                SizingInputs(100_000, 9_000, 0, 50, 5, 50, 50_000),
                40,
            ),
            "strategy_allocation_limit_pct": (
                SizingInputs(100_000, 60_000, 0, 50, 5, 10, 3_000),
                30,
            ),
        }
        for name, (sizing, shares) in cases.items():
            with self.subTest(cap=name):
                hint = size_hint(
                    entry=100.0,
                    regime="risk_on",
                    invalidation=98.0,
                    risk_per_trade_pct=0.5,
                    sizing=sizing,
                )
                self.assertEqual(hint["applied_caps"], [name])
                self.assertEqual(hint["shares"], shares)
                cap = next(item for item in hint["caps"] if item["name"] == name)
                self.assertTrue(cap["applied"])
                self.assertEqual(cap["max_shares"], shares)

    def test_without_equity_reports_per_share_risk_only(self) -> None:
        hint = size_hint(
            entry=100.0,
            regime="risk_on",
            invalidation=98.0,
            risk_per_trade_pct=0.5,
            sizing=SizingInputs(),
        )

        self.assertEqual(hint["risk_per_share"], 2.0)
        self.assertEqual(hint["risk_pct_per_share"], 2.0)
        self.assertIsNone(hint["shares"])
        self.assertIsNone(hint["risk_budget"])
        self.assertEqual(hint["caps"], [])
        self.assertEqual(hint["reason_codes"], ["ACCOUNT_EQUITY_UNAVAILABLE"])

    def test_unavailable_caps_are_reported_not_assumed(self) -> None:
        hint = size_hint(
            entry=100.0,
            regime="risk_on",
            invalidation=98.0,
            risk_per_trade_pct=0.5,
            sizing=SizingInputs(equity=100_000, max_single_position_pct=10),
        )

        statuses = {cap["name"]: cap["status"] for cap in hint["caps"]}
        self.assertEqual(statuses["cash_buffer_pct"], "UNAVAILABLE")
        self.assertEqual(statuses["strategy_allocation_limit_pct"], "UNAVAILABLE")
        self.assertIn("CASH_BALANCE_UNAVAILABLE", hint["reason_codes"])
        self.assertIn("STRATEGY_ALLOCATION_UNAVAILABLE", hint["reason_codes"])
        self.assertEqual(hint["shares"], 100)


class EventCheckTests(unittest.TestCase):
    def test_unconfigured_earnings_source_caps_confidence(self) -> None:
        checked = event_check(
            avoid_earnings_window=True,
            earnings_dates=None,
            start="2026-11-09",
            end="2026-11-23",
        )

        self.assertEqual(checked["status"], "NOT_CONFIGURED")
        self.assertEqual(
            confidence_cap_reasons({"final_call": "BUY_CALL", "event_check": checked}),
            ["EVENT_CHECK_NOT_CONFIGURED"],
        )
        for call in ("NO_TRADE", "SELL_CALL", "DATA_REJECTED"):
            self.assertEqual(
                confidence_cap_reasons({"final_call": call, "event_check": checked}),
                [],
            )

    def test_configured_source_blocks_entries_inside_the_plan_window(self) -> None:
        bars = breakout_base_bars(sessions(60))

        blocked = propose(bars, earnings_dates=("2026-11-12",))
        allowed = propose(
            bars, earnings_dates=("2026-11-12",), avoid_earnings_window=False
        )
        outside = propose(bars, earnings_dates=("2027-01-15",))

        self.assertEqual(blocked.final_call, "NO_TRADE")
        self.assertIn("EARNINGS_WITHIN_PLAN_WINDOW", blocked.reason_codes)
        self.assertEqual(allowed.final_call, "BUY_CALL")
        self.assertEqual(allowed.event_check["status"], "PASS")
        self.assertEqual(outside.event_check["status"], "PASS")
        self.assertEqual(
            confidence_cap_reasons(
                {
                    "final_call": outside.final_call,
                    "targets": outside.plan.targets,
                    "event_check": outside.event_check,
                }
            ),
            [],
        )

    def test_calls_without_a_plan_check_only_the_session_date(self) -> None:
        bars = breakout_base_bars(sessions(60), breakout_volume_multiple=1.1)

        future = propose(bars, earnings_dates=("2026-11-12",))
        same_day = propose(bars, earnings_dates=(SESSION.isoformat(),))
        unconfigured = propose(bars)

        self.assertEqual(future.final_call, "NO_TRADE")
        self.assertEqual(future.event_check["status"], "PASS")
        self.assertEqual(future.event_check["earnings_dates_in_window"], [])
        self.assertNotIn("EARNINGS_WITHIN_PLAN_WINDOW", future.reason_codes)
        self.assertEqual(same_day.event_check["status"], "BLOCKED")
        self.assertEqual(same_day.final_call, "NO_TRADE")
        self.assertNotIn("EARNINGS_WITHIN_PLAN_WINDOW", same_day.reason_codes)
        self.assertEqual(unconfigured.event_check["status"], "NOT_CONFIGURED")


class PlanLifecycleTests(unittest.TestCase):
    def test_gap_rule_abandons_opens_more_than_one_atr_above_zone(self) -> None:
        self.assertEqual(
            gap_abandon_reason(session_open=103.1, entry_high=102.0, atr=1.0),
            GAPPED_ABOVE_ENTRY_ZONE,
        )
        self.assertIsNone(
            gap_abandon_reason(session_open=103.0, entry_high=102.0, atr=1.0)
        )

    def test_session_rules_move_open_plans_only(self) -> None:
        base = {
            "session_date": "2026-11-10",
            "entry_low": 100.0,
            "entry_high": 102.0,
            "invalidation_price": 98.0,
            "valid_until": "2026-11-23",
            "atr": 1.0,
        }
        cases = [
            ("WAITING", 104.0, 101.0, ("GAPPED_ABANDON", GAPPED_ABOVE_ENTRY_ZONE)),
            ("ARMED", 99.0, 97.5, ("INVALIDATED", "CLOSE_BELOW_INVALIDATION")),
            ("WAITING", 103.0, 101.0, ("ARMED", "PRICE_ENTERED_ENTRY_ZONE")),
            ("ARMED", 102.0, 102.5, ("WAITING", "PRICE_ABOVE_ENTRY_ZONE")),
            ("ARMED", 99.5, 99.0, ("WAITING", "PRICE_BELOW_ENTRY_ZONE")),
            ("WAITING", 99.5, 99.0, None),
            ("CONVERTED", 110.0, 90.0, None),
        ]
        for state, session_open, close, expected in cases:
            with self.subTest(state=state, close=close):
                self.assertEqual(
                    evaluate_plan_session(
                        state=state,
                        session_open=session_open,
                        session_close=close,
                        **base,
                    ),
                    expected,
                )
        expired = evaluate_plan_session(
            state="WAITING",
            session_open=101.0,
            session_close=103.0,
            **{**base, "session_date": "2026-11-24"},
        )
        self.assertEqual(expired, ("EXPIRED", "PLAN_EXPIRED"))

    def test_transitions_allow_open_plans_and_reject_terminal_ones(self) -> None:
        require_transition("WAITING", "ARMED")
        require_transition("ARMED", "CONVERTED")
        require_transition("WAITING", "CONVERTED")
        for from_state, to_state in (
            ("CONVERTED", "CONVERTED"),
            ("EXPIRED", "ARMED"),
            ("WAITING", "WAITING"),
        ):
            with self.subTest(from_state=from_state, to_state=to_state):
                with self.assertRaisesRegex(ValueError, TRADE_PLAN_TRANSITION_INVALID):
                    require_transition(from_state, to_state)

    def test_initial_state_is_armed_inside_the_entry_zone(self) -> None:
        self.assertEqual(initial_plan_state(101.0, 100.0, 102.0), "ARMED")
        self.assertEqual(initial_plan_state(103.0, 100.0, 102.0), "WAITING")

    def test_static_upcoming_sessions_skip_holidays_from_the_market_date(
        self,
    ) -> None:
        # 2026-11-26 is Thanksgiving; 01:00 UTC on the 10th is still the 9th in
        # New York.
        upcoming = static_upcoming_sessions(datetime(2026, 11, 10, 1, 0, tzinfo=UTC))

        self.assertEqual(upcoming[0], "2026-11-09")
        self.assertNotIn("2026-11-26", upcoming)
        self.assertEqual(session_after("2026-11-20", 4, upcoming), "2026-11-27")

    def test_review_horizon_uses_calendar_then_weekdays(self) -> None:
        calendar = ("2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13")

        self.assertEqual(session_after("2026-11-09", 2, calendar), "2026-11-11")
        self.assertEqual(session_after("2026-11-09", 5, calendar), "2026-11-16")
        self.assertEqual(session_after("2026-11-09", 10), "2026-11-23")


def account(**overrides: object) -> AccountInputs:
    values: dict[str, object] = {
        "paper_only": True,
        "no_shorting": True,
        "no_options": True,
        "max_single_position_pct": 10.0,
        "data_freshness_tolerance_minutes": 15,
        "position_quantity": 0.0,
        "position_as_of": None,
        "asset_validated_at": "2026-11-10T13:59:00Z",
        "asset_request_id": "asset-req",
        "equity": 100_000.0,
        "cash_balance": 60_000.0,
        "position_market_value": 0.0,
        "cash_buffer_pct": 5.0,
        "strategy_allocation_limit_pct": 10.0,
        "strategy_remaining_budget_value": 10_000.0,
    }
    values.update(overrides)
    return AccountInputs(**values)  # type: ignore[arg-type]


def compute(bars: list[DailyBar], **overrides: object):
    row, snapshots = build_stored_inputs(
        symbol="AAA",
        bars=bars,
        provider="ALPACA",
        feed="iex",
        provider_request_ids=["bars-req"],
        request_fingerprint="fp",
        computed_at=NOW,
    )
    values: dict[str, object] = {
        "platform_account_id": "acct",
        "run_id": "tc-acct-aaa-20261110",
        "now": NOW,
        "parameters": TradeCallParameters(ticker="AAA", minimum_dollar_volume=0),
        "account": account(),
        "session": SessionClock(row.session_date, None, True),
        "feature_row": row,
        "snapshots": snapshots,
        "quote": LatestQuote(
            bid=row.close - 0.02,
            ask=row.close + 0.02,
            timestamp=NOW.isoformat(),
            request_id="quote-req",
        ),
        "regime": regime_snapshot_fixture(row.session_date),
    }
    values.update(overrides)
    return compute_trade_call(TradeCallInputs(**values))  # type: ignore[arg-type]


class TradeCallIntegrationTests(unittest.TestCase):
    def test_actionable_call_names_setup_and_returns_plan_fields(self) -> None:
        payload = compute(breakout_base_bars(sessions(60))).payload

        self.assertEqual(payload["final_call"], "BUY_CALL")
        self.assertEqual(payload["verification"]["status"], "PASS")
        self.assertEqual(payload["setup_type"], "breakout_base")
        self.assertEqual(payload["plan_id"], "tp-tc-acct-aaa-20261110-20261109")
        self.assertTrue(payload["trigger"]["met"])
        self.assertEqual(payload["invalidation"]["basis"], "BASE_HIGH_MINUS_ATR")
        self.assertEqual(
            payload["stop_loss"]["price"], payload["invalidation"]["price"]
        )
        self.assertEqual(payload["targets"][0]["basis"], "MEASURED_MOVE")
        self.assertEqual(
            payload["risk_reward"]["entry_price"], payload["entry_zone"]["high"]
        )
        self.assertEqual(
            payload["size_hint"]["applied_caps"], ["max_single_position_pct"]
        )
        self.assertEqual(payload["event_check"]["status"], "NOT_CONFIGURED")
        self.assertEqual(payload["missing_inputs"], ["earnings_calendar"])
        self.assertEqual(payload["regime"], "risk_on")
        self.assertEqual(payload["valid_until"], "2026-11-23")
        self.assertIsNone(payload["confidence_score"])
        self.assertEqual(payload["confidence_label"], "lower")
        self.assertEqual(
            payload["confidence_cap"],
            {
                "label": "lower",
                "max_score": None,
                "reason_codes": ["EVENT_CHECK_NOT_CONFIGURED"],
            },
        )
        self.assertTrue(
            any("capped at lower" in note for note in payload["contrary_thesis"])
        )
        traced = {source["field"] for source in payload["sources"]}
        self.assertTrue({"trigger", "invalidation", "size_hint"} <= traced)

    def test_extended_setup_is_no_trade_with_reason(self) -> None:
        payload = compute(
            breakout_base_bars(sessions(60), breakout_close_atr=4)
        ).payload

        self.assertEqual(payload["final_call"], "NO_TRADE")
        self.assertIn(
            EXTENDED_FROM_SMA20, payload["verification"]["blocked_reason_codes"]
        )
        self.assertIsNone(payload["setup_type"])
        self.assertIsNone(payload["plan_id"])
        self.assertIsNone(payload["entry_zone"])

    def test_without_equity_the_size_hint_is_per_share_only(self) -> None:
        payload = compute(
            breakout_base_bars(sessions(60)), account=account(equity=None)
        ).payload

        self.assertEqual(payload["final_call"], "BUY_CALL")
        self.assertIsNone(payload["size_hint"]["shares"])
        self.assertGreater(payload["size_hint"]["risk_per_share"], 0)

    def test_failed_verification_drops_the_plan(self) -> None:
        payload = compute(
            breakout_base_bars(sessions(60)),
            session=SessionClock("2026-11-10", None, True),
        ).payload

        self.assertEqual(payload["final_call"], "DATA_REJECTED")
        self.assertIsNone(payload["plan_id"])
        self.assertIsNone(payload["size_hint"])
        self.assertIsNone(payload["confidence_score"])
        self.assertEqual(payload["confidence_label"], "lower")

    def test_features_unavailable_payload_carries_empty_plan_fields(self) -> None:
        payload = compute(breakout_base_bars(sessions(60)), feature_row=None).payload

        self.assertEqual(payload["final_call"], "DATA_REJECTED")
        for name in ("setup_type", "plan_id", "trigger", "size_hint", "event_check"):
            self.assertIsNone(payload[name])

    def test_plan_record_and_creation_event_from_payload(self) -> None:
        payload = compute(breakout_base_bars(sessions(60))).payload

        record = trade_plan_record(payload)
        event = plan_creation_event(record, payload["current_price"])

        self.assertEqual(record["id"], payload["plan_id"])
        self.assertEqual(record["decision_run_id"], payload["run_id"])
        self.assertIsNone(record["scan_run_id"])
        self.assertEqual(record["state"], "ARMED")
        self.assertEqual(record["event_check"], "NOT_CONFIGURED")
        self.assertEqual(record["parameters_version"], 1)
        self.assertIsNone(event["from_state"])
        self.assertEqual(event["to_state"], "ARMED")
        self.assertEqual(event["reason_code"], "PLAN_CREATED")
        self.assertEqual(event, plan_creation_event(record, payload["current_price"]))
        self.assertIsNone(
            trade_plan_record(
                compute(reclaim_bars(sessions(60), reclaimed=False)).payload
            )
        )

    def test_sell_call_keeps_exit_levels_and_creates_no_plan(self) -> None:
        bars = []
        for index, day in enumerate(sessions(260)[:-1]):
            close = 300 - 0.4 * index
            bars.append(
                DailyBar(day, close, close + 0.5, close - 0.5, close, 1_000_000)
            )
        previous = bars[-1].close
        bars.append(
            DailyBar(
                SESSION.isoformat(),
                previous,
                previous + 0.5,
                previous - 6.5,
                previous - 6,
                3_000_000,
            )
        )

        payload = compute(bars, account=account(position_quantity=10.0)).payload

        self.assertEqual(payload["final_call"], "SELL_CALL")
        self.assertIsNone(payload["plan_id"])
        self.assertEqual(payload["targets"], [])
        self.assertIsNone(trade_plan_record(payload))


if __name__ == "__main__":
    unittest.main()
