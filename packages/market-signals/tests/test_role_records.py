import math
import sys
import unittest
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from stakes_market_signals import DailyBar  # noqa: E402
from stakes_market_signals.role_records import (  # noqa: E402
    MINIMUM_RISK_COHORT,
    ConfidenceFacts,
    RiskMetrics,
    cohort_reference,
    confidence_label,
    enforce_blocked_roles,
    event_view,
    risk_label,
    risk_metrics_from_row,
    tercile,
)
from stakes_market_signals.setup_fixtures import (  # noqa: E402
    breakout_base_bars,
    pullback_trend_bars,
    reclaim_bars,
    regime_snapshot_fixture,
)
from stakes_market_signals.trade_call import (  # noqa: E402
    FEATURE_VALUE_FIELDS,
    LatestQuote,  # noqa: E402
    StoredFeatureRow,
    TradeCallParameters,
    build_stored_inputs,
    compute_trade_call,
    reject_trade_call,
)
from test_setups import compute, sessions  # noqa: E402
from test_trade_call import NOW, account, inputs, stored  # noqa: E402

ROLES = (
    "planner",
    "market_data",
    "technical",
    "risk",
    "synthesis",
    "verifier",
    "explanation",
)


def metrics(
    symbol: str,
    atr_pct: float | None = 2.0,
    distance: float | None = 5.0,
    dollar_volume: float | None = 50_000_000.0,
) -> RiskMetrics:
    return RiskMetrics(symbol, atr_pct, distance, dollar_volume)


def flat_cohort(count: int = 12) -> list[RiskMetrics]:
    return [metrics(f"P{index:02d}") for index in range(count)]


def facts(**overrides: object) -> ConfidenceFacts:
    values: dict[str, object] = {
        "verification_passed": True,
        "stale_data": False,
        "liquidity_feed": "sip",
        "spread_feed": "sip",
        "event_check": "PASS",
        "thin_liquidity": False,
        "liquidity_unavailable": False,
        "targets_r_multiple_only": False,
        "unverified_assumptions": (),
        "gaps": (),
        "regime_agrees": True,
        "mixed_signals": False,
    }
    values.update(overrides)
    return ConfidenceFacts(**values)  # type: ignore[arg-type]


def wave_bars(count: int = 80) -> list[DailyBar]:
    start = date(2026, 1, 1)
    result = []
    for index in range(count):
        close = 100 + 0.2 * index + 3 * math.sin(index / 2)
        result.append(
            DailyBar(
                (start + timedelta(days=index)).isoformat(),
                close,
                close + 1,
                close - 1,
                close,
                200_000,
            )
        )
    return result


def wave_stored():
    return build_stored_inputs(
        symbol="AAA",
        bars=wave_bars(),
        provider="ALPACA",
        feed="iex",
        provider_request_ids=["bars-req"],
        request_fingerprint="fp",
        computed_at=NOW,
    )


def cohort_row(
    subject: StoredFeatureRow,
    symbol: str,
    *,
    atr_pct: float,
    dollar_volume: float,
    rs_spy_60: float | None = None,
) -> StoredFeatureRow:
    values = {name: subject.value(name) for name in FEATURE_VALUE_FIELDS}
    close = values["close"] or 100.0
    values.update(
        atr_pct=atr_pct,
        avg_dollar_volume_20=dollar_volume,
        swing_low=close * 0.95,
        rs_spy_60=rs_spy_60,
    )
    return replace(subject, symbol=symbol, values=values)


def records(payload: dict) -> dict[str, dict]:
    return {record["role"]: record for record in payload["agent_outputs"]}


class TercileTests(unittest.TestCase):
    def test_boundaries_at_one_third_and_two_thirds(self) -> None:
        cohort = [float(value) for value in range(1, 13)]

        self.assertEqual(tercile(3.5, cohort), "lower")  # 3/12 below
        self.assertEqual(tercile(4.5, cohort), "moderate")  # 4/12 = 1/3
        self.assertEqual(tercile(7.5, cohort), "moderate")  # 7/12
        self.assertEqual(tercile(8.5, cohort), "higher")  # 8/12 = 2/3
        self.assertEqual(tercile(0.5, cohort), "lower")
        self.assertEqual(tercile(100.0, cohort), "higher")

    def test_ties_count_half(self) -> None:
        cohort = [float(value) for value in range(1, 13)]

        self.assertEqual(tercile(4.0, cohort), "lower")  # 3.5/12
        self.assertEqual(tercile(5.0, cohort), "moderate")  # 4.5/12
        self.assertEqual(tercile(2.0, [2.0] * 12), "moderate")  # 6/12

    def test_empty_cohort_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            tercile(1.0, [])


class RiskLabelTests(unittest.TestCase):
    def test_label_is_highest_tercile_across_metrics(self) -> None:
        cohort = [
            metrics(f"P{index:02d}", atr_pct=float(index), distance=float(index))
            for index in range(1, 13)
        ]
        deep = 1_000_000_000.0
        calm = risk_label(
            metrics("AAA", atr_pct=1.5, distance=1.5, dollar_volume=deep), cohort
        )
        volatile = risk_label(
            metrics("AAA", atr_pct=20.0, distance=1.5, dollar_volume=deep), cohort
        )

        self.assertEqual(calm.drivers["atr_pct"], "lower")
        self.assertEqual(calm.drivers["inverse_dollar_volume"], "lower")
        self.assertEqual(calm.label, "lower")
        self.assertEqual(volatile.drivers["atr_pct"], "higher")
        self.assertEqual(volatile.label, "higher")

    def test_thin_dollar_volume_ranks_as_higher_risk(self) -> None:
        cohort = [
            metrics(f"P{index:02d}", dollar_volume=float(index) * 1_000_000)
            for index in range(1, 13)
        ]

        thin = risk_label(metrics("AAA", dollar_volume=500_000.0), cohort)
        deep = risk_label(metrics("AAA", dollar_volume=50_000_000.0), cohort)

        self.assertEqual(thin.drivers["inverse_dollar_volume"], "higher")
        self.assertEqual(deep.drivers["inverse_dollar_volume"], "lower")

    def test_known_event_inside_horizon_forces_higher(self) -> None:
        cohort = [metrics(f"P{index:02d}", atr_pct=10.0) for index in range(12)]

        result = risk_label(
            metrics("AAA", atr_pct=1.0), cohort, event_inside_horizon=True
        )

        self.assertEqual(result.label, "higher")
        self.assertTrue(result.event_forced)

    def test_cohort_below_minimum_has_no_label(self) -> None:
        short = flat_cohort(MINIMUM_RISK_COHORT - 1)
        with_subject = [*short, metrics("AAA")]

        result = risk_label(metrics("AAA"), with_subject, event_inside_horizon=True)
        enough = risk_label(metrics("AAA"), flat_cohort(MINIMUM_RISK_COHORT))

        self.assertIsNone(result.label)
        self.assertEqual(result.cohort_size, MINIMUM_RISK_COHORT - 1)
        self.assertEqual(result.missing_inputs, ("risk_cohort_insufficient",))
        self.assertEqual(enough.label, "moderate")

    def test_unavailable_metric_is_skipped_and_reported(self) -> None:
        cohort = [metrics(f"P{index:02d}", distance=None) for index in range(12)]

        result = risk_label(metrics("AAA", atr_pct=None), cohort)

        self.assertEqual(set(result.drivers), {"inverse_dollar_volume"})
        self.assertEqual(
            result.missing_inputs,
            ("atr_pct", "distance_to_invalidation_pct_cohort"),
        )


class ConfidenceLabelTests(unittest.TestCase):
    def test_higher_requires_fresh_consolidated_agreeing_complete_data(self) -> None:
        self.assertEqual(confidence_label(facts())[0], "higher")

    def test_medium_conditions(self) -> None:
        cases = {
            "one gap": ({"gaps": ("risk_cohort_insufficient",)}, "CONFIDENCE_ONE_GAP"),
            "mixed signals": ({"mixed_signals": True}, "CONFIDENCE_MIXED_SIGNALS"),
            "regime disagrees": ({"regime_agrees": False}, "CONFIDENCE_MIXED_SIGNALS"),
            "iex liquidity": (
                {"liquidity_feed": "iex"},
                "CONFIDENCE_IEX_DERIVED_LIQUIDITY",
            ),
            "iex spread": ({"spread_feed": "iex"}, "CONFIDENCE_IEX_DERIVED_SPREAD"),
            "regime unchecked": (
                {"regime_agrees": None},
                "CONFIDENCE_REGIME_UNCHECKED",
            ),
        }
        for name, (overrides, code) in cases.items():
            with self.subTest(name):
                label, codes = confidence_label(facts(**overrides))
                self.assertEqual(label, "medium")
                self.assertIn(code, codes)

    def test_lower_conditions(self) -> None:
        cases = {
            "stale": ({"stale_data": True}, "CONFIDENCE_STALE_DATA"),
            "event not configured": (
                {"event_check": "NOT_CONFIGURED"},
                "CONFIDENCE_EVENT_CHECK_NOT_CONFIGURED",
            ),
            "thin liquidity": ({"thin_liquidity": True}, "CONFIDENCE_THIN_LIQUIDITY"),
            "liquidity unavailable": (
                {"liquidity_unavailable": True},
                "CONFIDENCE_LIQUIDITY_DATA_UNAVAILABLE",
            ),
            "r-multiple targets": (
                {"targets_r_multiple_only": True},
                "CONFIDENCE_TARGETS_R_MULTIPLE_ONLY",
            ),
            "unverified data": (
                {"verification_passed": False},
                "CONFIDENCE_UNVERIFIED_DATA",
            ),
            "unverified assumptions": (
                {"unverified_assumptions": ("POSITION_DATA_UNAVAILABLE",)},
                "CONFIDENCE_UNVERIFIED_ASSUMPTIONS",
            ),
            "two gaps": (
                {"gaps": ("market_regime", "risk_cohort_insufficient")},
                "CONFIDENCE_INCOMPLETE_DATA",
            ),
        }
        for name, (overrides, code) in cases.items():
            with self.subTest(name):
                label, codes = confidence_label(facts(**overrides))
                self.assertEqual(label, "lower")
                self.assertIn(code, codes)

    def test_lower_wins_over_medium(self) -> None:
        label, codes = confidence_label(facts(liquidity_feed="iex", stale_data=True))

        self.assertEqual(label, "lower")
        self.assertEqual(
            codes, ["CONFIDENCE_STALE_DATA", "CONFIDENCE_IEX_DERIVED_LIQUIDITY"]
        )


class EventViewTests(unittest.TestCase):
    def test_reads_the_setup_event_check_shape(self) -> None:
        absent = event_view({"event_check": None})
        unconfigured = event_view(
            {
                "event_check": {
                    "status": "NOT_CONFIGURED",
                    "earnings_dates_in_window": [],
                }
            }
        )
        clear = event_view(
            {"event_check": {"status": "PASS", "earnings_dates_in_window": []}}
        )
        inside = event_view(
            {
                "event_check": {
                    "status": "PASS",
                    "earnings_dates_in_window": ["2026-11-12"],
                }
            }
        )

        self.assertEqual((absent.status, absent.flag), (None, None))
        self.assertEqual(
            (unconfigured.status, unconfigured.flag), ("NOT_CONFIGURED", None)
        )
        self.assertEqual((clear.status, clear.flag), ("PASS", False))
        self.assertTrue(inside.inside_horizon)
        self.assertTrue(inside.flag)


class TradeCallRoleRecordTests(unittest.TestCase):
    def test_every_role_reports_sources_missing_inputs_and_no_numeric_score(
        self,
    ) -> None:
        row, snapshots = stored()

        payload = compute_trade_call(inputs(row, snapshots)).payload

        self.assertIsNone(payload["confidence_score"])
        self.assertIsNone(payload["score_breakdown"])
        by_role = records(payload)
        self.assertEqual(tuple(by_role), ROLES)
        for record in payload["agent_outputs"]:
            with self.subTest(role=record["role"]):
                self.assertIn(record["status"], {"complete", "conditional", "blocked"})
                self.assertIn(record["confidence"], {"lower", "medium", "higher"})
                self.assertIsInstance(record["missing_inputs"], list)
                self.assertTrue(record["data_as_of"])
                for timestamp in record["data_as_of"].values():
                    self.assertTrue(timestamp.endswith("Z"))
                self.assertTrue(record["summary"])
        self.assertEqual(
            by_role["market_data"]["data_as_of"],
            {
                "market_daily_features_iex": row.computed_at,
                "alpaca_latest_quote_iex": "2026-11-10T14:00:00Z",
            },
        )
        self.assertIn("earnings_calendar", by_role["risk"]["missing_inputs"])
        self.assertIn("EVENT_CHECK_NOT_CONFIGURED", by_role["risk"]["reason_codes"])
        self.assertEqual(by_role["synthesis"]["missing_inputs"], ["market_regime"])
        self.assertIn(str(row.close), by_role["technical"]["summary"])

    def test_summaries_follow_computed_values(self) -> None:
        row, snapshots = stored()
        other = replace(row, session_date="2026-03-02")

        first = records(compute_trade_call(inputs(row, snapshots)).payload)
        second = records(
            compute_trade_call(
                inputs(
                    row, snapshots, feature_row=other, session=inputs(other, {}).session
                )
            ).payload
        )

        self.assertNotEqual(
            first["market_data"]["summary"], second["market_data"]["summary"]
        )

    def test_iex_verified_call_is_capped_below_higher(self) -> None:
        row, snapshots = wave_stored()
        cohort = tuple(
            cohort_row(row, f"P{index:02d}", atr_pct=1.0, dollar_volume=5e7)
            for index in range(12)
        )

        payload = compute_trade_call(
            inputs(row, snapshots, cohort=cohort, earnings_dates=())
        ).payload

        self.assertEqual(payload["confidence_label"], "medium")
        self.assertIsNone(payload["confidence_cap"])
        synthesis = records(payload)["synthesis"]
        self.assertIn("CONFIDENCE_IEX_DERIVED_LIQUIDITY", synthesis["reason_codes"])
        self.assertTrue(
            any("IEX-derived" in note for note in payload["contrary_thesis"])
        )

    def test_stale_session_is_lower_and_blocks_market_data(self) -> None:
        row, snapshots = stored()

        payload = compute_trade_call(
            inputs(
                row,
                snapshots,
                session=replace(
                    inputs(row, {}).session, expected_session_date="2026-03-05"
                ),
            )
        ).payload

        market_data = records(payload)["market_data"]
        self.assertEqual(payload["final_call"], "DATA_REJECTED")
        self.assertEqual(payload["confidence_label"], "lower")
        self.assertEqual(market_data["status"], "blocked")
        self.assertEqual(
            market_data["missing_inputs"], ["market_daily_features_current_session"]
        )
        self.assertTrue(
            set(market_data["reason_codes"])
            <= set(payload["verification"]["blocked_reason_codes"])
        )

    def test_thin_liquidity_is_lower(self) -> None:
        row, snapshots = stored("sip")

        payload = compute_trade_call(inputs(row, snapshots)).payload

        self.assertEqual(payload["confidence_label"], "lower")
        self.assertIn(
            "CONFIDENCE_THIN_LIQUIDITY", records(payload)["synthesis"]["reason_codes"]
        )

    def test_unconfigured_event_check_caps_entries(self) -> None:
        payload = compute(breakout_base_bars(sessions(60))).payload

        self.assertEqual(payload["final_call"], "BUY_CALL")
        self.assertEqual(payload["event_check"]["status"], "NOT_CONFIGURED")
        self.assertEqual(payload["confidence_label"], "lower")
        self.assertIn(
            "CONFIDENCE_EVENT_CHECK_NOT_CONFIGURED",
            records(payload)["synthesis"]["reason_codes"],
        )
        self.assertEqual(
            payload["confidence_cap"],
            {
                "label": "lower",
                "max_score": None,
                "reason_codes": ["EVENT_CHECK_NOT_CONFIGURED"],
            },
        )
        self.assertIn(
            "Confidence is capped at lower: EVENT_CHECK_NOT_CONFIGURED.",
            payload["contrary_thesis"],
        )

    def test_unconfigured_event_check_is_reported_not_capped_for_non_entries(
        self,
    ) -> None:
        row, snapshots = wave_stored()
        cohort = tuple(
            cohort_row(row, f"P{index:02d}", atr_pct=1.0, dollar_volume=5e7)
            for index in range(12)
        )

        payload = compute_trade_call(inputs(row, snapshots, cohort=cohort)).payload
        configured = compute_trade_call(
            inputs(row, snapshots, cohort=cohort, earnings_dates=())
        ).payload

        risk = records(payload)["risk"]
        self.assertEqual(payload["final_call"], "NO_TRADE")
        self.assertEqual(payload["event_check"]["status"], "NOT_CONFIGURED")
        self.assertIsNone(payload["confidence_cap"])
        self.assertFalse(
            any("capped at lower" in note for note in payload["contrary_thesis"])
        )
        self.assertNotIn(
            "CONFIDENCE_EVENT_CHECK_NOT_CONFIGURED",
            records(payload)["synthesis"]["reason_codes"],
        )
        self.assertEqual(payload["confidence_label"], configured["confidence_label"])
        self.assertIn("EVENT_CHECK_NOT_CONFIGURED", risk["reason_codes"])
        self.assertIn("earnings_calendar", risk["missing_inputs"])

    def test_verified_data_rejection_is_not_capped_by_the_event_rule(self) -> None:
        row, snapshots = stored()

        payload = compute_trade_call(
            inputs(
                row,
                snapshots,
                session=replace(
                    inputs(row, {}).session, expected_session_date="2026-03-05"
                ),
            )
        ).payload

        self.assertEqual(payload["final_call"], "DATA_REJECTED")
        self.assertIsNone(payload["confidence_cap"])

    def test_event_inside_horizon_forces_higher_risk(self) -> None:
        row, snapshots = stored()
        cohort = tuple(
            cohort_row(row, f"P{index:02d}", atr_pct=50.0, dollar_volume=1e12)
            for index in range(12)
        )

        payload = compute_trade_call(
            inputs(row, snapshots, cohort=cohort, earnings_dates=(row.session_date,))
        ).payload
        later = compute_trade_call(
            inputs(row, snapshots, cohort=cohort, earnings_dates=("2026-06-15",))
        ).payload

        self.assertEqual(
            payload["event_check"]["earnings_dates_in_window"], [row.session_date]
        )
        self.assertEqual(later["event_check"]["earnings_dates_in_window"], [])
        self.assertIs(later["ranking_columns"]["event_flag"], False)
        self.assertNotIn(
            "RISK_EVENT_INSIDE_HORIZON", records(later)["risk"]["reason_codes"]
        )
        self.assertEqual(payload["risk_label"], "higher")
        self.assertTrue(payload["ranking_columns"]["event_flag"])
        self.assertIn(
            "RISK_EVENT_INSIDE_HORIZON", records(payload)["risk"]["reason_codes"]
        )

    def test_risk_label_and_ranking_columns_use_the_session_cohort(self) -> None:
        row, snapshots = wave_stored()
        subject_dv = row.value("avg_dollar_volume_20") or 0
        cohort = tuple(
            cohort_row(
                row,
                f"P{index:02d}",
                atr_pct=0.1,
                dollar_volume=subject_dv * 10,
                rs_spy_60=float(index),
            )
            for index in range(12)
        )
        subject = replace(row, values={**row.values, "rs_spy_60": 5.5})

        payload = compute_trade_call(
            inputs(subject, snapshots, cohort=(*cohort, subject))
        ).payload

        columns = payload["ranking_columns"]
        risk = records(payload)["risk"]
        self.assertEqual(columns["cohort_size"], 12)
        self.assertEqual(columns["relative_strength_percentile"], 50.0)
        self.assertEqual(columns["atr_pct"], round(row.value("atr_pct"), 2))
        self.assertIsNotNone(columns["distance_to_invalidation_pct"])
        self.assertEqual(payload["risk_label"], "higher")
        self.assertIn("RISK_ATR_PCT_HIGHER", risk["reason_codes"])
        self.assertIn("RISK_INVERSE_DOLLAR_VOLUME_HIGHER", risk["reason_codes"])
        self.assertIn("market_daily_features_cohort_iex", risk["data_as_of"])
        self.assertNotIn("risk_cohort_insufficient", risk["missing_inputs"])

    def test_small_cohort_leaves_risk_label_null(self) -> None:
        row, snapshots = stored()
        cohort = tuple(
            cohort_row(row, f"P{index:02d}", atr_pct=1.0, dollar_volume=5e7)
            for index in range(MINIMUM_RISK_COHORT - 1)
        )

        payload = compute_trade_call(inputs(row, snapshots, cohort=cohort)).payload

        risk = records(payload)["risk"]
        self.assertIsNone(payload["risk_label"])
        self.assertIn("risk_cohort_insufficient", risk["missing_inputs"])
        self.assertEqual(risk["status"], "conditional")
        self.assertIsNone(payload["ranking_columns"]["relative_strength_percentile"])


class BlockedRoleTests(unittest.TestCase):
    def assert_blocked_roles_reject(self, payload: dict) -> list[dict]:
        blocked = [r for r in payload["agent_outputs"] if r["status"] == "blocked"]
        self.assertTrue(blocked)
        self.assertIn(payload["final_call"], {"NO_TRADE", "DATA_REJECTED"})
        codes = set(payload["verification"]["blocked_reason_codes"])
        for record in blocked:
            self.assertTrue(record["missing_inputs"], record["role"])
            self.assertTrue(set(record["reason_codes"]) <= codes, record["role"])
        return blocked

    def test_missing_snapshot_blocks_verifier(self) -> None:
        row, _snapshots = stored()

        payload = compute_trade_call(inputs(row, {})).payload

        blocked = self.assert_blocked_roles_reject(payload)
        self.assertIn("verifier", {record["role"] for record in blocked})
        self.assertIn(
            "market_input_snapshots", records(payload)["verifier"]["missing_inputs"]
        )

    def test_missing_quote_blocks_market_data_and_risk(self) -> None:
        row, snapshots = stored()

        payload = compute_trade_call(
            inputs(row, snapshots, quote=None, quote_error="ALPACA_DOWN")
        ).payload

        blocked = self.assert_blocked_roles_reject(payload)
        self.assertEqual(
            {record["role"] for record in blocked}, {"market_data", "risk"}
        )
        self.assertIn("ALPACA_DOWN", records(payload)["market_data"]["summary"])

    def test_insufficient_history_blocks_technical(self) -> None:
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=wave_bars(12),
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["bars-req"],
            request_fingerprint="fp",
            computed_at=NOW,
        )

        payload = compute_trade_call(inputs(row, snapshots)).payload

        technical = records(payload)["technical"]
        self.assert_blocked_roles_reject(payload)
        self.assertEqual(technical["status"], "blocked")
        self.assertIn("sma_20", technical["missing_inputs"])

    def test_missing_feature_row_blocks_every_data_role(self) -> None:
        row, snapshots = stored()

        payload = compute_trade_call(inputs(row, snapshots, feature_row=None)).payload

        blocked = self.assert_blocked_roles_reject(payload)
        self.assertEqual(payload["final_call"], "DATA_REJECTED")
        self.assertEqual(
            {record["role"] for record in blocked},
            {"market_data", "technical", "risk", "verifier"},
        )
        self.assertIsNone(payload["confidence_score"])
        self.assertEqual(payload["confidence_label"], "lower")

    def test_rejection_reports_no_market_reads_and_keeps_its_reason(self) -> None:
        row, snapshots = stored()

        payload = reject_trade_call(
            inputs(row, snapshots), reason="DEMO_QUEUED_UNSUPPORTED", issue="demo"
        ).payload

        blocked = self.assert_blocked_roles_reject(payload)
        self.assertEqual(
            payload["verification"]["blocked_reason_codes"],
            ["DEMO_QUEUED_UNSUPPORTED"],
        )
        for record in blocked:
            self.assertEqual(record["data_as_of"], {})
            self.assertEqual(record["reason_codes"], ["DEMO_QUEUED_UNSUPPORTED"])
            self.assertEqual(record["summary"], "No market inputs were read: demo")
        self.assertEqual(payload["ranking_columns"]["cohort_size"], 0)
        self.assertIsNone(payload["ranking_columns"]["atr_pct"])

    def test_policy_block_makes_risk_propose_no_action(self) -> None:
        row, snapshots = stored("sip")

        payload = compute_trade_call(
            inputs(
                row,
                snapshots,
                parameters=TradeCallParameters(ticker="AAA", risk_per_trade_pct=20),
                account=account(max_single_position_pct=10.0),
            )
        ).payload

        risk = records(payload)["risk"]
        self.assertEqual(risk["proposed_actions"][0]["action"], "no-action")
        self.assertEqual(risk["proposed_actions"][0]["depends_on"], ["technical-1"])
        self.assertIn("RISK_PER_TRADE_EXCEEDS_POLICY", risk["reason_codes"])

    def test_blocked_role_forces_actionable_call_to_no_trade(self) -> None:
        payload = {
            "final_call": "BUY_CALL",
            "direction": "LONG",
            "entry_zone": {"low": 1, "high": 2, "trigger_condition": "x"},
            "targets": [{"label": "T1"}],
            "stop_loss": {"price": 1},
            "risk_reward": {"rr_to_t1": 2},
            "setup_type": "breakout_base",
            "plan_id": "tp-1",
            "trigger": {"condition": "x"},
            "invalidation": {"price": 1, "basis": "BASE_MIDPOINT"},
            "size_hint": {"shares": 10},
            "valid_until": "2026-11-23",
            "confidence_cap": {"label": "lower", "reason_codes": ["X"]},
            "ranking_columns": {"setup_type": "breakout_base", "reward_risk_t1": 2},
            "trade_thesis": ["thesis"],
            "contrary_thesis": ["A close back below 1 would mean the breakout failed."],
            "verification": {"blocked_reason_codes": []},
            "prompt_actions": [
                {"action": "create_paper_preview", "enabled": True, "reason_codes": []}
            ],
            "agent_outputs": [
                {
                    "role": "risk",
                    "status": "blocked",
                    "reason_codes": ["LIQUIDITY_DATA_UNAVAILABLE"],
                    "proposed_actions": [],
                },
                {
                    "role": "synthesis",
                    "status": "conditional",
                    "reason_codes": ["FINAL_BUY_CALL", "CONFIDENCE_MEDIUM"],
                    "proposed_actions": [{"id": "synthesis-1", "action": "buy"}],
                },
            ],
        }

        enforce_blocked_roles(payload)

        self.assertEqual(payload["final_call"], "NO_TRADE")
        self.assertIsNone(payload["entry_zone"])
        self.assertEqual(payload["targets"], [])
        self.assertFalse(payload["prompt_actions"][0]["enabled"])
        self.assertEqual(
            payload["verification"]["blocked_reason_codes"],
            ["LIQUIDITY_DATA_UNAVAILABLE"],
        )
        for field in (
            "setup_type",
            "plan_id",
            "trigger",
            "invalidation",
            "size_hint",
            "valid_until",
            "confidence_cap",
        ):
            self.assertIsNone(payload[field], field)
        self.assertEqual(
            payload["contrary_thesis"], ["Blocked by LIQUIDITY_DATA_UNAVAILABLE."]
        )
        self.assertIsNone(payload["ranking_columns"]["setup_type"])
        self.assertIsNone(payload["ranking_columns"]["reward_risk_t1"])
        synthesis = payload["agent_outputs"][1]
        self.assertEqual(
            synthesis["summary"],
            "Final call NO_TRADE: blocked roles risk override the BUY_CALL proposal.",
        )
        self.assertEqual(synthesis["proposed_actions"][0]["action"], "no-action")
        self.assertEqual(
            synthesis["reason_codes"], ["FINAL_NO_TRADE", "CONFIDENCE_MEDIUM"]
        )


class CarriedReviewItemTests(unittest.TestCase):
    def test_iex_quote_caps_confidence_even_with_a_sip_feature_row(self) -> None:
        row, snapshots = stored("sip")
        quote = LatestQuote(
            bid=row.close - 0.05,
            ask=row.close + 0.05,
            timestamp=NOW.isoformat(),
            request_id="quote-req",
            feed="iex",
        )

        payload = compute_trade_call(
            inputs(
                row,
                snapshots,
                quote=quote,
                parameters=TradeCallParameters(ticker="AAA", minimum_dollar_volume=0),
            )
        ).payload

        synthesis = records(payload)["synthesis"]
        self.assertIn("CONFIDENCE_IEX_DERIVED_SPREAD", synthesis["reason_codes"])
        self.assertNotIn("CONFIDENCE_IEX_DERIVED_LIQUIDITY", synthesis["reason_codes"])
        self.assertIn(
            "The spread check is IEX-derived (latest quote feed iex), so confidence "
            "is capped at medium.",
            payload["contrary_thesis"],
        )
        self.assertEqual(records(payload)["market_data"]["confidence"], "medium")

    def test_iex_feature_row_with_sip_quote_names_the_liquidity_check(self) -> None:
        row, snapshots = stored("iex")
        quote = LatestQuote(
            bid=row.close - 0.05,
            ask=row.close + 0.05,
            timestamp=NOW.isoformat(),
            request_id="quote-req",
            feed="sip",
        )

        payload = compute_trade_call(inputs(row, snapshots, quote=quote)).payload

        self.assertIn(
            "The liquidity check is IEX-derived (feature row feed iex), so "
            "confidence is capped at medium.",
            payload["contrary_thesis"],
        )
        self.assertNotIn(
            "CONFIDENCE_IEX_DERIVED_SPREAD",
            records(payload)["synthesis"]["reason_codes"],
        )

    def test_unavailable_dollar_volume_lowers_confidence(self) -> None:
        row, snapshots = stored()
        thin = replace(row, values={**row.values, "avg_dollar_volume_20": None})

        payload = compute_trade_call(inputs(thin, snapshots)).payload

        self.assertIn(
            "LIQUIDITY_DATA_UNAVAILABLE",
            payload["verification"]["blocked_reason_codes"],
        )
        self.assertEqual(payload["confidence_label"], "lower")
        self.assertIn(
            "CONFIDENCE_LIQUIDITY_DATA_UNAVAILABLE",
            records(payload)["synthesis"]["reason_codes"],
        )

    def test_verifier_summary_names_only_checks_that_ran(self) -> None:
        row, snapshots = stored()
        mismatched = replace(row, values={**row.values, "sma_20": 1.0})
        cases = {
            "verified": (
                inputs(row, snapshots),
                ["recompute from stored snapshots PASS"],
            ),
            "snapshot missing": (
                inputs(row, {}),
                ["recompute skipped: input snapshot missing"],
            ),
            "mismatch": (
                inputs(mismatched, snapshots),
                ["recompute from stored snapshots FAIL (1 mismatch)"],
            ),
            "no quote": (
                inputs(row, snapshots, quote=None),
                ["quote age skipped: no quote"],
            ),
            "no features": (
                inputs(row, snapshots, feature_row=None),
                ["No stored features for AAA; no checks ran."],
            ),
        }
        for name, (call_inputs, phrases) in cases.items():
            with self.subTest(name):
                summary = records(compute_trade_call(call_inputs).payload)["verifier"][
                    "summary"
                ]
                for phrase in phrases:
                    self.assertIn(phrase, summary)
        snapshot_missing = records(compute_trade_call(inputs(row, {})).payload)
        self.assertNotIn(
            "recompute from stored snapshots", snapshot_missing["verifier"]["summary"]
        )

    def test_thesis_describes_the_actual_setup(self) -> None:
        cases = {
            "breakout_base": (
                breakout_base_bars(sessions(60)),
                "contracting base",
                "breakout failed",
            ),
            "pullback_trend": (
                pullback_trend_bars(sessions(260)),
                "pulled back to the 20- or 50-session average",
                "trend break",
            ),
            "reclaim": (
                reclaim_bars(sessions(60)),
                "back above support",
                "reclaim failed",
            ),
        }
        for setup, (bars, thesis, contrary) in cases.items():
            with self.subTest(setup):
                payload = compute(bars).payload
                self.assertEqual(payload["final_call"], "BUY_CALL")
                self.assertEqual(payload["setup_type"], setup)
                text = " ".join(payload["trade_thesis"])
                self.assertIn(thesis, text)
                self.assertIn(payload["trigger"]["condition"], text)
                self.assertIn(contrary, " ".join(payload["contrary_thesis"]))
                self.assertIn(
                    str(payload["invalidation"]["price"]),
                    " ".join(payload["contrary_thesis"]),
                )
                if setup != "breakout_base":
                    self.assertNotIn("breakout", text.lower())
                    self.assertNotIn("breakout", " ".join(payload["contrary_thesis"]))

    def test_no_numeric_score_and_the_event_cap_only_on_entries(self) -> None:
        row, snapshots = stored()
        cases = {
            "BUY_CALL": compute(breakout_base_bars(sessions(60))).payload,
            "NO_TRADE": compute_trade_call(inputs(row, snapshots)).payload,
        }
        for call, payload in cases.items():
            with self.subTest(call):
                self.assertEqual(payload["final_call"], call)
                self.assertIsNone(payload["confidence_score"])
                self.assertIsNone(payload["score_breakdown"])
                self.assertEqual(payload["confidence_label"], "lower")
                capped = (
                    "CONFIDENCE_EVENT_CHECK_NOT_CONFIGURED"
                    in (records(payload)["synthesis"]["reason_codes"])
                )
                if call == "BUY_CALL":
                    self.assertTrue(capped)
                    self.assertIsNone(payload["confidence_cap"]["max_score"])
                else:
                    self.assertFalse(capped)
                    self.assertIsNone(payload["confidence_cap"])


class ReviewFixRoundOneTests(unittest.TestCase):
    def test_technical_role_reports_setups_evaluated_when_exit_inputs_missing(
        self,
    ) -> None:
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=wave_bars(20),
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["bars-req"],
            request_fingerprint="fp",
            computed_at=NOW,
        )
        self.assertIsNotNone(row.value("sma_20"))
        self.assertIsNone(row.value("return_20"))

        payload = compute_trade_call(inputs(row, snapshots)).payload

        technical = records(payload)["technical"]
        self.assertEqual(technical["status"], "conditional")
        self.assertIn("return_20", technical["missing_inputs"])
        self.assertIn("setups evaluated with no match", technical["summary"])
        self.assertIn("exit check skipped: ", technical["summary"])
        self.assertNotIn("no setup was evaluated", technical["summary"])

    def test_verifier_names_the_data_status_check(self) -> None:
        row, snapshots = stored()
        stale = replace(row, data_status="incomplete")

        summary = records(compute_trade_call(inputs(stale, snapshots)).payload)[
            "verifier"
        ]["summary"]

        self.assertIn(
            f"feature session {row.session_date} against latest completed session "
            f"{row.session_date} PASS",
            summary,
        )
        self.assertIn("feature row data_status incomplete FAIL", summary)

    def test_synthesis_regime_text_follows_the_regime_input(self) -> None:
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=breakout_base_bars(sessions(60)),
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["bars-req"],
            request_fingerprint="fp",
            computed_at=NOW,
        )
        base = replace(
            inputs(row, snapshots),
            parameters=TradeCallParameters(ticker="AAA", minimum_dollar_volume=0),
            earnings_dates=(),
        )

        unchecked = records(compute_trade_call(base).payload)
        supplied = compute_trade_call(
            replace(base, regime=regime_snapshot_fixture(row.session_date))
        ).payload

        self.assertIn(
            "market regime agreement was not checked: no regime input",
            unchecked["synthesis"]["summary"],
        )
        synthesis = records(supplied)["synthesis"]
        self.assertEqual(supplied["regime"], "risk_on")
        self.assertNotIn("market_regime", synthesis["missing_inputs"])
        self.assertIn("setup and regime agree", synthesis["summary"])
        self.assertNotIn("CONFIDENCE_REGIME_UNCHECKED", synthesis["reason_codes"])

    def test_distance_to_invalidation_uses_the_plan_when_one_exists(self) -> None:
        entry = compute(breakout_base_bars(sessions(60))).payload
        row, snapshots = wave_stored()
        no_trade = compute_trade_call(inputs(row, snapshots)).payload

        close = entry["current_price"]
        invalidation = entry["invalidation"]["price"]
        columns = entry["ranking_columns"]
        self.assertEqual(columns["distance_to_invalidation_basis"], "plan_invalidation")
        self.assertAlmostEqual(
            columns["distance_to_invalidation_pct"],
            round((close - invalidation) / close * 100, 2),
            places=1,
        )
        self.assertEqual(
            no_trade["ranking_columns"]["distance_to_invalidation_basis"], "swing_low"
        )

    def test_cohort_is_recorded_for_rederivation(self) -> None:
        row, snapshots = stored()
        cohort = tuple(
            replace(
                cohort_row(row, f"P{index:02d}", atr_pct=1.0, dollar_volume=5e7),
                input_hash=f"{index:064x}",
            )
            for index in range(12)
        )

        computation = compute_trade_call(inputs(row, snapshots, cohort=(*cohort, row)))

        reference = computation.input_references["risk_cohort"]
        self.assertEqual(
            reference["members"],
            [[item.symbol, item.input_hash] for item in cohort],
        )
        self.assertEqual(
            (reference["provider"], reference["feed"], reference["adjustment"]),
            (row.provider, row.feed, row.adjustment),
        )
        self.assertEqual(
            computation.payload["ranking_columns"]["cohort_fingerprint"],
            cohort_reference(inputs(row, snapshots, cohort=cohort))["fingerprint"],
        )
        self.assertRegex(reference["fingerprint"], r"^[0-9a-f]{64}$")
        self.assertIsNone(cohort_reference(inputs(row, snapshots))["fingerprint"])

    def test_reason_code_constants_come_from_setups(self) -> None:
        import stakes_market_signals.role_records as role_records
        import stakes_market_signals.setups as setups

        self.assertIs(
            role_records.TARGETS_R_MULTIPLE_ONLY, setups.TARGETS_R_MULTIPLE_ONLY
        )
        self.assertIs(
            role_records.EVENT_CHECK_NOT_CONFIGURED_REASON,
            setups.EVENT_CHECK_NOT_CONFIGURED,
        )
        self.assertIs(role_records.REGIME_NOT_CONFIGURED, setups.REGIME_NOT_CONFIGURED)


class ReviewFixRoundTwoTests(unittest.TestCase):
    """Fix round 2: I-1, I-2, and Minor 4 from STAKES-59-r1-review.md."""

    def test_risk_label_compares_swing_low_for_both_subject_and_cohort(
        self,
    ) -> None:
        """D-1 / I-1: label driver uses swing low; ranking column uses plan."""
        bars = breakout_base_bars(sessions(60))
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=bars,
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["bars-req"],
            request_fingerprint="fp",
            computed_at=NOW,
        )
        cohort = tuple(
            cohort_row(row, f"P{index:02d}", atr_pct=1.0, dollar_volume=5e7)
            for index in range(12)
        )
        payload = compute(
            bars,
            cohort=(*cohort, row),
        ).payload

        self.assertEqual(payload["final_call"], "BUY_CALL")
        peers = [risk_metrics_from_row(item) for item in cohort]
        expected = risk_label(risk_metrics_from_row(row), peers)
        self.assertEqual(payload["risk_label"], expected.label)

        swing_distance = risk_metrics_from_row(row).distance_to_invalidation_pct
        columns = payload["ranking_columns"]
        self.assertEqual(columns["distance_to_invalidation_basis"], "plan_invalidation")
        self.assertIsNotNone(swing_distance)
        self.assertIsNotNone(columns["distance_to_invalidation_pct"])
        self.assertNotAlmostEqual(
            swing_distance,
            columns["distance_to_invalidation_pct"],
            places=1,
        )
        self.assertAlmostEqual(
            columns["distance_to_invalidation_pct"],
            round(
                (payload["current_price"] - payload["invalidation"]["price"])
                / payload["current_price"]
                * 100,
                2,
            ),
            places=1,
        )

    def test_cohort_read_error_degrades_to_null_risk_label(
        self,
    ) -> None:
        """I-2: cohort read error yields null risk label with missing input."""
        row, snapshots = stored()
        # Pass cohort=None to simulate a caught read error.
        computation = compute_trade_call(inputs(row, snapshots, cohort=None))

        self.assertIsNone(computation.payload["risk_label"])
        risk_role = next(
            role
            for role in computation.payload["agent_outputs"]
            if role["role"] == "risk"
        )
        self.assertIn("risk_cohort", risk_role["missing_inputs"])
        self.assertIn(
            "RISK_COHORT_READ_FAILED", risk_role["reason_codes"]
        )
        self.assertIn("cohort read failed", risk_role["summary"])
        self.assertIsNone(computation.payload["ranking_columns"]["cohort_size"])
        reference = computation.input_references["risk_cohort"]
        self.assertIsNone(reference["members"])
        self.assertIsNone(reference["fingerprint"])
        self.assertIsNone(reference["session_date"])
        # The call must not fail; it must remain actionable.
        self.assertIn(
            computation.payload["final_call"], ["BUY_CALL", "NO_TRADE"]
        )

    def test_distance_to_invalidation_basis_is_applied_consistently(
        self,
    ) -> None:
        """Minor 4 extended: ranking column records the basis used."""
        # With a plan.
        entry = compute(breakout_base_bars(sessions(60))).payload
        self.assertEqual(
            entry["ranking_columns"]["distance_to_invalidation_basis"],
            "plan_invalidation",
        )

        # Without a plan.
        row, snapshots = wave_stored()
        no_trade = compute_trade_call(inputs(row, snapshots)).payload
        self.assertEqual(
            no_trade["ranking_columns"]["distance_to_invalidation_basis"],
            "swing_low",
        )


if __name__ == "__main__":
    unittest.main()
