import math
import statistics
import sys
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stakes_market_signals import DailyBar  # noqa: E402
from stakes_market_signals.regime import (  # noqa: E402
    REGIME_NOT_CONFIGURED,
    REGIME_RISK_OFF,
    RegimeSnapshot,
    breadth_above_sma50,
    classify_regime,
    compute_regime_snapshot,
    realized_volatility,
    realized_volatility_series,
    regime_effects,
    regime_for_session,
    regime_missing_inputs,
    regime_snapshot_from_mapping,
    volatility_percentile,
)
from stakes_market_signals.role_records import (  # noqa: E402
    ConfidenceFacts,
    confidence_label,
)
from stakes_market_signals.setup_fixtures import (  # noqa: E402
    breakout_base_bars,
    regime_snapshot_fixture,
)
from stakes_market_signals.setups import (  # noqa: E402
    ExitInputs,
    SetupInputs,
    SizingInputs,
    propose_call,
)
from stakes_market_signals.trade_call import (  # noqa: E402
    FEATURE_VALUE_FIELDS,
    AccountInputs,
    LatestQuote,
    SessionClock,
    StoredFeatureRow,
    TradeCallInputs,
    TradeCallParameters,
    build_stored_inputs,
    compute_trade_call,
)

SESSION = date(2026, 11, 9)
NOW = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)


def sessions(count: int, end: date = SESSION) -> list[str]:
    days: list[str] = []
    current = end
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current.isoformat())
        current -= timedelta(days=1)
    return days[::-1]


def classify(**overrides: float | None) -> str:
    values: dict[str, float | None] = {
        "spy_close": 110.0,
        "spy_sma_50": 105.0,
        "spy_sma_200": 100.0,
        "breadth_pct": 60.0,
        "vol_percentile": 50.0,
    }
    values.update(overrides)
    return classify_regime(**values)  # type: ignore[arg-type]


def trending_bars(count: int, *, step: float = 0.1) -> list[DailyBar]:
    closes = [
        100.0 + step * index + (0.4 if index % 2 else -0.4) for index in range(count)
    ]
    return [
        DailyBar(day, close, close + 0.5, close - 0.5, close, 1_000_000)
        for day, close in zip(sessions(count), closes, strict=True)
    ]


def stored_inputs():
    return build_stored_inputs(
        symbol="AAA",
        bars=breakout_base_bars(sessions(60)),
        provider="ALPACA",
        feed="iex",
        provider_request_ids=["bars-req"],
        request_fingerprint="fp",
        computed_at=NOW,
    )


def synthesis_record(payload: dict) -> dict:
    return next(
        record for record in payload["agent_outputs"] if record["role"] == "synthesis"
    )


def trade_call_payload(
    regime: RegimeSnapshot | None,
    *,
    feed: str = "iex",
    earnings_dates: tuple[str, ...] | None = None,
) -> dict:
    row, snapshots = stored_inputs()
    if feed != row.feed:
        row = replace(row, feed=feed)
    quote = LatestQuote(
        bid=row.close - 0.02,
        ask=row.close + 0.02,
        timestamp=NOW.isoformat(),
        request_id="quote-req",
        feed=feed,
    )
    return compute_trade_call(
        TradeCallInputs(
            platform_account_id="acct",
            run_id="tc-acct-aaa-20261109",
            now=NOW,
            parameters=TradeCallParameters(ticker="AAA", minimum_dollar_volume=0),
            account=AccountInputs(
                paper_only=True,
                no_shorting=True,
                no_options=True,
                max_single_position_pct=10.0,
                data_freshness_tolerance_minutes=15,
                position_quantity=0.0,
                position_as_of=None,
                asset_validated_at="2026-11-10T13:59:00Z",
                asset_request_id="asset-req",
            ),
            session=SessionClock(row.session_date, None, True),
            feature_row=row,
            snapshots=snapshots,
            quote=quote,
            earnings_dates=earnings_dates,
            regime=regime,
        )
    ).payload


def cohort_rows(row: StoredFeatureRow) -> tuple[StoredFeatureRow, ...]:
    def cohort_row(symbol: str) -> StoredFeatureRow:
        values = {name: row.value(name) for name in FEATURE_VALUE_FIELDS}
        close = values["close"] or 100.0
        values.update(
            atr_pct=1.0,
            avg_dollar_volume_20=50_000_000.0,
            swing_low=close * 0.95,
        )
        return replace(row, symbol=symbol, values=values)

    return tuple(cohort_row(f"P{index:02d}") for index in range(12))


class ClassificationBoundaryTests(unittest.TestCase):
    def test_risk_on_requires_every_condition(self) -> None:
        self.assertEqual(classify(), "risk_on")
        self.assertEqual(classify(breadth_pct=50.0), "risk_on")
        self.assertEqual(classify(vol_percentile=79.99), "risk_on")

    def test_risk_on_boundaries_fall_to_neutral(self) -> None:
        cases = {
            "close equal to SMA 200": {"spy_close": 100.0, "spy_sma_50": 99.0},
            "close equal to SMA 50": {"spy_close": 105.0},
            "breadth just below 50": {"breadth_pct": 49.99},
            "vol percentile at 80": {"vol_percentile": 80.0, "spy_close": 101.0},
        }
        for label, overrides in cases.items():
            with self.subTest(label):
                self.assertEqual(classify(**overrides), "neutral")

    def test_risk_off_needs_close_below_sma200_and_weak_breadth_or_high_vol(
        self,
    ) -> None:
        self.assertEqual(
            classify(spy_close=99.0, breadth_pct=39.99, vol_percentile=10.0),
            "risk_off",
        )
        self.assertEqual(
            classify(spy_close=99.0, breadth_pct=60.0, vol_percentile=80.0),
            "risk_off",
        )
        self.assertEqual(
            classify(spy_close=99.0, breadth_pct=40.0, vol_percentile=79.99),
            "neutral",
        )
        self.assertEqual(
            classify(spy_close=100.0, breadth_pct=10.0, vol_percentile=95.0),
            "neutral",
        )

    def test_missing_inputs_never_satisfy_a_condition(self) -> None:
        self.assertEqual(classify(vol_percentile=None), "neutral")
        self.assertEqual(classify(breadth_pct=None), "neutral")
        self.assertEqual(classify(spy_sma_200=None, spy_close=90.0), "neutral")
        self.assertEqual(
            classify(spy_close=99.0, breadth_pct=None, vol_percentile=85.0),
            "risk_off",
        )
        self.assertEqual(
            classify(spy_close=99.0, breadth_pct=None, vol_percentile=None),
            "neutral",
        )


class RegimeInputTests(unittest.TestCase):
    def test_breadth_excludes_and_counts_null_sma50_rows(self) -> None:
        breadth = breadth_above_sma50(
            [(11.0, 10.0), (9.0, 10.0), (10.0, 10.0), (12.0, None), (8.0, None)]
        )

        self.assertEqual(breadth.symbols_counted, 3)
        self.assertEqual(breadth.symbols_above, 1)
        self.assertEqual(breadth.excluded_null_sma50, 2)
        self.assertAlmostEqual(breadth.pct_above_sma50, 100 / 3)
        self.assertIsNone(breadth_above_sma50([(1.0, None)]).pct_above_sma50)

    def test_realized_volatility_is_annualized_stdev_of_20_log_returns(self) -> None:
        closes = [
            100.0 * (1.01 if index % 2 else 0.995) ** index for index in range(30)
        ]
        returns = [
            math.log(b / a) for a, b in zip(closes[-21:-1], closes[-20:], strict=True)
        ]

        self.assertAlmostEqual(
            realized_volatility(closes),
            statistics.stdev(returns) * math.sqrt(252),
        )
        self.assertIsNone(realized_volatility(closes[:20]))
        self.assertEqual(len(realized_volatility_series(closes)), 10)

    def test_volatility_percentile_ranks_today_within_trailing_window(self) -> None:
        series = [float(value) for value in range(1, 253)]

        self.assertEqual(volatility_percentile(series), 100.0)
        self.assertAlmostEqual(volatility_percentile([*series[1:], 1.5]), 1 / 252 * 100)
        self.assertIsNone(volatility_percentile(series[:-1]))

    def test_snapshot_from_bars_records_inputs_and_hash(self) -> None:
        spy = trending_bars(300)
        session = spy[-1].session_date
        rows = [("AAA", 12.0, 10.0), ("BBB", 8.0, 10.0), ("CCC", 15.0, None)]

        snapshot = compute_regime_snapshot(
            session_date=session,
            feed="iex",
            spy_bars=spy,
            breadth_rows=rows,
            computed_at="2026-11-10T21:30:00Z",
        )
        rerun = compute_regime_snapshot(
            session_date=session,
            feed="iex",
            spy_bars=list(reversed(list(reversed(spy)))),
            breadth_rows=list(reversed(rows)),
            computed_at="2026-11-11T00:00:00Z",
        )

        self.assertEqual(snapshot.breadth_above_sma50_pct, 50.0)
        self.assertEqual(snapshot.breadth_excluded_null_sma50, 1)
        self.assertIsNotNone(snapshot.spy_sma_200)
        self.assertIsNotNone(snapshot.spy_vol_percentile_252)
        self.assertEqual(snapshot.missing_inputs, ())
        self.assertEqual(snapshot.regime, "risk_on")
        self.assertEqual(snapshot.inputs_hash, rerun.inputs_hash)
        self.assertEqual(len(snapshot.inputs_hash), 64)

    def test_short_or_missing_spy_history_is_reported_missing(self) -> None:
        short = compute_regime_snapshot(
            session_date=sessions(1)[0],
            feed="iex",
            spy_bars=trending_bars(120),
            breadth_rows=[("AAA", 12.0, 10.0)],
            computed_at="2026-11-10T21:30:00Z",
        )
        absent = compute_regime_snapshot(
            session_date="2026-11-10",
            feed="iex",
            spy_bars=trending_bars(300),
            breadth_rows=[],
            computed_at="2026-11-10T21:30:00Z",
        )

        self.assertIn("spy_sma_200", short.missing_inputs)
        self.assertIn("spy_vol_percentile_252", short.missing_inputs)
        self.assertEqual(short.regime, "neutral")
        self.assertIsNone(absent.spy_close)
        self.assertEqual(absent.regime, "neutral")

    def test_row_mapping_round_trips(self) -> None:
        snapshot = compute_regime_snapshot(
            session_date=sessions(1)[0],
            feed="iex",
            spy_bars=trending_bars(300),
            breadth_rows=[("AAA", 12.0, 10.0)],
            computed_at="2026-11-10T21:30:00Z",
        )
        row = {
            **snapshot.as_dict(),
            "session_date": date.fromisoformat(SESSION.isoformat()),
        }

        self.assertEqual(regime_snapshot_from_mapping(row), snapshot)
        self.assertEqual(regime_for_session(snapshot, snapshot.session_date), "risk_on")
        self.assertEqual(
            regime_for_session(snapshot, "2026-11-06"), REGIME_NOT_CONFIGURED
        )
        self.assertEqual(regime_for_session(None, "2026-11-06"), REGIME_NOT_CONFIGURED)


class RegimeEffectTests(unittest.TestCase):
    def test_effects_per_regime(self) -> None:
        self.assertEqual(regime_effects("risk_on").size_multiplier, 1.0)
        self.assertEqual(regime_effects("neutral").min_rr_increase, 0.5)
        self.assertEqual(regime_effects("neutral").size_multiplier, 0.75)
        self.assertTrue(regime_effects("risk_off").blocks_new_entries)
        self.assertEqual(regime_effects("risk_off").size_multiplier, 0.0)
        unconfigured = regime_effects(REGIME_NOT_CONFIGURED)
        self.assertEqual(unconfigured.min_rr_increase, 0.5)
        self.assertEqual(unconfigured.size_multiplier, 0.75)
        self.assertFalse(unconfigured.blocks_new_entries)
        self.assertEqual(regime_effects("unknown"), unconfigured)

    def propose(self, regime: str, minimum_rr: float = 2.0):
        bars = breakout_base_bars(sessions(60))
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=bars,
            provider="ALPACA",
            feed="iex",
            request_fingerprint="fp",
            computed_at=NOW,
        )
        return propose_call(
            setup_inputs=SetupInputs(
                session_date=row.session_date,
                close=row.close,
                sma_20=row.value("sma_20"),
                sma_50=row.value("sma_50"),
                sma_200=row.value("sma_200"),
                atr_14=row.value("atr_14"),
                avg_volume_20=row.value("avg_volume_20"),
                high_52w=row.value("high_52w"),
                bars=tuple(bars),
            ),
            exit_inputs=ExitInputs(
                row.close, None, None, None, None, ("support",), 0.0
            ),
            policy_blocks=[],
            minimum_rr=minimum_rr,
            risk_per_trade_pct=0.5,
            avoid_earnings_window=True,
            sizing=SizingInputs(
                equity=100_000,
                cash_balance=100_000,
                position_market_value=0,
                max_single_position_pct=100,
                cash_buffer_pct=0,
                strategy_allocation_limit_pct=100,
                strategy_remaining_budget_value=100_000,
            ),
            regime=regime,
        )

    def test_neutral_scales_size_and_risk_off_blocks_entries(self) -> None:
        risk_on = self.propose("risk_on", 1.0)
        neutral = self.propose("neutral", 1.0)
        risk_off = self.propose("risk_off", 1.0)
        unconfigured = self.propose(REGIME_NOT_CONFIGURED, 1.0)

        self.assertEqual(risk_on.final_call, "BUY_CALL")
        self.assertEqual(risk_on.plan.size_hint["regime"], "risk_on")
        shares = risk_on.plan.size_hint["shares"]
        self.assertEqual(neutral.final_call, "BUY_CALL")
        self.assertEqual(neutral.plan.size_hint["regime_size_multiplier"], 0.75)
        self.assertEqual(neutral.plan.size_hint["shares"], math.floor(shares * 0.75))
        self.assertEqual(risk_off.final_call, "NO_TRADE")
        self.assertEqual(risk_off.reason_codes, (REGIME_RISK_OFF,))
        self.assertIsNone(risk_off.plan)
        self.assertEqual(unconfigured.final_call, "BUY_CALL")
        self.assertEqual(unconfigured.plan.size_hint["regime"], REGIME_NOT_CONFIGURED)
        self.assertEqual(unconfigured.plan.size_hint["regime_size_multiplier"], 0.75)
        self.assertEqual(
            unconfigured.plan.size_hint["shares"], math.floor(shares * 0.75)
        )

    def test_neutral_raises_minimum_reward_risk_by_half(self) -> None:
        best = max(
            value
            for value in (
                self.propose("risk_on").plan.risk_reward["rr_to_t1"],
                self.propose("risk_on").plan.risk_reward["rr_to_t2"],
            )
            if value is not None
        )
        threshold = best - 0.25

        self.assertEqual(self.propose("risk_on", threshold).final_call, "BUY_CALL")
        neutral = self.propose("neutral", threshold)
        self.assertEqual(neutral.final_call, "NO_TRADE")
        self.assertIn("REWARD_RISK_BELOW_MINIMUM", neutral.reason_codes)
        unconfigured = self.propose(REGIME_NOT_CONFIGURED, threshold)
        self.assertEqual(unconfigured.final_call, "NO_TRADE")
        self.assertIn("REWARD_RISK_BELOW_MINIMUM", unconfigured.reason_codes)

    def test_trade_call_applies_only_the_matching_session_regime(self) -> None:
        row, _ = stored_inputs()
        spy = trending_bars(300)
        snapshot = compute_regime_snapshot(
            session_date=row.session_date,
            feed="iex",
            spy_bars=[
                DailyBar(day, bar.open, bar.high, bar.low, bar.close, bar.volume)
                for day, bar in zip(sessions(300), spy, strict=True)
            ],
            breadth_rows=[("AAA", 8.0, 10.0)],
            computed_at="2026-11-10T21:30:00Z",
        )

        self.assertEqual(snapshot.regime, "neutral")
        neutral = trade_call_payload(snapshot)
        stale = trade_call_payload(
            compute_regime_snapshot(
                session_date="2026-11-06",
                feed="iex",
                spy_bars=[],
                breadth_rows=[],
                computed_at="2026-11-10T21:30:00Z",
            )
        )
        self.assertEqual(neutral["regime"], "neutral")
        self.assertEqual(stale["regime"], REGIME_NOT_CONFIGURED)

        risk_off = trade_call_payload(
            compute_regime_snapshot(
                session_date=row.session_date,
                feed="iex",
                spy_bars=[
                    DailyBar(day, close, close + 0.5, close - 0.5, close, 1)
                    for day, close in zip(
                        sessions(300),
                        [200.0 - 0.3 * index for index in range(300)],
                        strict=True,
                    )
                ],
                breadth_rows=[("AAA", 8.0, 10.0)],
                computed_at="2026-11-10T21:30:00Z",
            )
        )
        self.assertEqual(risk_off["regime"], "risk_off")
        self.assertEqual(risk_off["final_call"], "NO_TRADE")
        self.assertIn(REGIME_RISK_OFF, risk_off["verification"]["blocked_reason_codes"])
        self.assertIsNone(risk_off["plan_id"])


class MissingRegimeTests(unittest.TestCase):
    """A missing snapshot fails closed: neutral effects, reported, capped."""

    def test_missing_snapshot_is_reported_and_lowers_confidence(self) -> None:
        payload = trade_call_payload(None)
        synthesis = synthesis_record(payload)

        self.assertEqual(payload["regime"], REGIME_NOT_CONFIGURED)
        self.assertNotEqual(payload["regime"], "risk_on")
        self.assertIn("market_regime", payload["missing_inputs"])
        self.assertIn("market_regime", synthesis["missing_inputs"])
        self.assertNotEqual(payload["confidence_label"], "higher")

    def test_missing_snapshot_takes_neutral_size_and_reward_risk(self) -> None:
        row, _ = stored_inputs()
        risk_on = trade_call_payload(regime_snapshot_fixture(row.session_date))
        neutral = trade_call_payload(
            regime_snapshot_fixture(row.session_date, regime="neutral")
        )
        missing = trade_call_payload(None)

        self.assertEqual(risk_on["final_call"], "BUY_CALL")
        self.assertEqual(neutral["final_call"], "NO_TRADE")
        self.assertEqual(missing["final_call"], "NO_TRADE")
        self.assertEqual(
            missing["verification"]["blocked_reason_codes"],
            neutral["verification"]["blocked_reason_codes"],
        )
        self.assertIn(
            "REWARD_RISK_BELOW_MINIMUM",
            missing["verification"]["blocked_reason_codes"],
        )

    def test_complete_snapshot_adds_no_regime_gap(self) -> None:
        row, _ = stored_inputs()
        payload = trade_call_payload(regime_snapshot_fixture(row.session_date))
        synthesis = synthesis_record(payload)

        self.assertEqual(payload["regime"], "risk_on")
        self.assertEqual(payload["missing_inputs"], ["earnings_calendar"])
        self.assertEqual(synthesis["missing_inputs"], [])
        self.assertNotIn("CONFIDENCE_REGIME_UNCHECKED", synthesis["reason_codes"])
        self.assertIn("setup and regime agree", synthesis["summary"])
        self.assertEqual(
            payload["confidence_cap"]["reason_codes"], ["EVENT_CHECK_NOT_CONFIGURED"]
        )

    def test_partial_snapshot_inputs_are_reported_and_lower_confidence(
        self,
    ) -> None:
        row, _ = stored_inputs()
        partial = compute_regime_snapshot(
            session_date=row.session_date,
            feed="iex",
            spy_bars=trending_bars(60),
            breadth_rows=[("AAA", 8.0, 10.0)],
            computed_at="2026-11-10T21:30:00Z",
        )
        payload = trade_call_payload(partial)
        synthesis = synthesis_record(payload)
        gaps = [f"market_regime.{name}" for name in partial.missing_inputs]

        self.assertEqual(partial.regime, "neutral")
        self.assertIn("spy_sma_200", partial.missing_inputs)
        self.assertEqual(regime_missing_inputs(partial, row.session_date), gaps)
        self.assertIn("market_regime.spy_sma_200", payload["missing_inputs"])
        self.assertNotIn("market_regime", payload["missing_inputs"])
        self.assertEqual(synthesis["missing_inputs"], gaps)
        self.assertEqual(payload["confidence_label"], "lower")
        self.assertIn("CONFIDENCE_INCOMPLETE_DATA", synthesis["reason_codes"])

    def test_snapshot_for_another_session_counts_as_missing(self) -> None:
        self.assertEqual(
            regime_missing_inputs(regime_snapshot_fixture("2026-11-06"), "2026-11-09"),
            ["market_regime"],
        )
        self.assertEqual(regime_missing_inputs(None, "2026-11-09"), ["market_regime"])


class RegimeAgreementConfidenceTests(unittest.TestCase):
    """Setup and regime agreement gates ``higher`` only on BUY_CALL entries."""

    def test_buy_call_risk_on_can_reach_higher_without_other_gaps(self) -> None:
        row, snapshots = stored_inputs()
        row = replace(row, feed="sip")
        payload = compute_trade_call(
            TradeCallInputs(
                platform_account_id="acct",
                run_id="tc-regime-higher",
                now=NOW,
                parameters=TradeCallParameters(ticker="AAA", minimum_dollar_volume=0),
                account=AccountInputs(
                    paper_only=True,
                    no_shorting=True,
                    no_options=True,
                    max_single_position_pct=10.0,
                    data_freshness_tolerance_minutes=15,
                    position_quantity=0.0,
                    position_as_of=None,
                    asset_validated_at="2026-11-10T13:59:00Z",
                    asset_request_id="asset-req",
                ),
                session=SessionClock(row.session_date, None, True),
                feature_row=row,
                snapshots=snapshots,
                quote=LatestQuote(
                    bid=row.close - 0.02,
                    ask=row.close + 0.02,
                    timestamp=NOW.isoformat(),
                    request_id="quote-req",
                    feed="sip",
                ),
                cohort=(*cohort_rows(row), row),
                earnings_dates=(),
                regime=regime_snapshot_fixture(row.session_date, feed="sip"),
            )
        ).payload
        synthesis = synthesis_record(payload)

        self.assertEqual(payload["final_call"], "BUY_CALL")
        self.assertEqual(payload["regime"], "risk_on")
        self.assertEqual(payload["confidence_label"], "higher")
        self.assertIn("setup and regime agree", synthesis["summary"])
        self.assertIn("CONFIDENCE_ALL_CHECKS_AGREE", synthesis["reason_codes"])

    def test_neutral_regime_caps_buy_call_confidence_at_medium(self) -> None:
        row, snapshots = stored_inputs()
        payload = compute_trade_call(
            TradeCallInputs(
                platform_account_id="acct",
                run_id="tc-regime-neutral",
                now=NOW,
                parameters=TradeCallParameters(
                    ticker="AAA", minimum_dollar_volume=0, minimum_rr=1.0
                ),
                account=AccountInputs(
                    paper_only=True,
                    no_shorting=True,
                    no_options=True,
                    max_single_position_pct=10.0,
                    data_freshness_tolerance_minutes=15,
                    position_quantity=0.0,
                    position_as_of=None,
                    asset_validated_at="2026-11-10T13:59:00Z",
                    asset_request_id="asset-req",
                ),
                session=SessionClock(row.session_date, None, True),
                feature_row=row,
                snapshots=snapshots,
                quote=LatestQuote(
                    bid=row.close - 0.02,
                    ask=row.close + 0.02,
                    timestamp=NOW.isoformat(),
                    request_id="quote-req",
                ),
                earnings_dates=(),
                regime=regime_snapshot_fixture(
                    row.session_date, regime="neutral"
                ),
            )
        ).payload
        synthesis = synthesis_record(payload)

        self.assertEqual(payload["final_call"], "BUY_CALL")
        self.assertEqual(payload["regime"], "neutral")
        self.assertEqual(payload["confidence_label"], "medium")
        self.assertIn("setup and regime do not agree", synthesis["summary"])
        self.assertIn("CONFIDENCE_MIXED_SIGNALS", synthesis["reason_codes"])

    def test_not_configured_caps_at_medium_and_lists_market_regime(self) -> None:
        payload = trade_call_payload(None)
        synthesis = synthesis_record(payload)
        label, codes = confidence_label(
            ConfidenceFacts(
                verification_passed=True,
                stale_data=False,
                liquidity_feed="sip",
                spread_feed="sip",
                event_check="PASS",
                thin_liquidity=False,
                liquidity_unavailable=False,
                targets_r_multiple_only=False,
                unverified_assumptions=(),
                gaps=("market_regime",),
                regime_agrees=False,
                mixed_signals=False,
            )
        )

        self.assertEqual(label, "medium")
        self.assertIn("CONFIDENCE_ONE_GAP", codes)
        self.assertIn("CONFIDENCE_MIXED_SIGNALS", codes)
        self.assertNotEqual(payload["confidence_label"], "higher")
        self.assertIn("market_regime", payload["missing_inputs"])
        self.assertIn("market_regime", synthesis["missing_inputs"])
        self.assertIn("market regime agreement was not checked", synthesis["summary"])

    def test_no_trade_confidence_unchanged_by_regime(self) -> None:
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=breakout_base_bars(sessions(60)),
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["bars-req"],
            request_fingerprint="fp",
            computed_at=NOW,
        )
        base = {
            "platform_account_id": "acct",
            "now": NOW,
            "parameters": TradeCallParameters(
                ticker="AAA", minimum_dollar_volume=0, minimum_rr=3.0
            ),
            "account": AccountInputs(
                paper_only=True,
                no_shorting=True,
                no_options=True,
                max_single_position_pct=10.0,
                data_freshness_tolerance_minutes=15,
                position_quantity=0.0,
                position_as_of=None,
                asset_validated_at="2026-11-10T13:59:00Z",
                asset_request_id="asset-req",
            ),
            "session": SessionClock(row.session_date, None, True),
            "feature_row": row,
            "snapshots": snapshots,
            "quote": LatestQuote(
                bid=row.close - 0.02,
                ask=row.close + 0.02,
                timestamp=NOW.isoformat(),
                request_id="quote-req",
            ),
            "earnings_dates": (),
        }
        risk_on = compute_trade_call(
            TradeCallInputs(
                **base,
                run_id="tc-neutral-blocked-risk-on",
                regime=regime_snapshot_fixture(row.session_date, regime="risk_on"),
            )
        ).payload
        neutral = compute_trade_call(
            TradeCallInputs(
                **base,
                run_id="tc-neutral-blocked-neutral",
                regime=regime_snapshot_fixture(row.session_date, regime="neutral"),
            )
        ).payload

        self.assertEqual(risk_on["final_call"], "NO_TRADE")
        self.assertEqual(neutral["final_call"], "NO_TRADE")
        self.assertEqual(risk_on["confidence_label"], neutral["confidence_label"])

    def test_sell_call_confidence_unchanged_by_regime(self) -> None:
        sell_bars = []
        for index, day in enumerate(sessions(260)[:-1]):
            close = 300 - 0.4 * index
            sell_bars.append(
                DailyBar(day, close, close + 0.5, close - 0.5, close, 1_000_000)
            )
        previous = sell_bars[-1].close
        sell_bars.append(
            DailyBar(
                SESSION.isoformat(),
                previous,
                previous + 0.5,
                previous - 6.5,
                previous - 6,
                3_000_000,
            )
        )
        row, snapshots = build_stored_inputs(
            symbol="AAA",
            bars=sell_bars,
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["bars-req"],
            request_fingerprint="fp",
            computed_at=NOW,
        )
        base_kwargs = {
            "platform_account_id": "acct",
            "now": NOW,
            "parameters": TradeCallParameters(ticker="AAA", minimum_dollar_volume=0),
            "account": AccountInputs(
                paper_only=True,
                no_shorting=True,
                no_options=True,
                max_single_position_pct=10.0,
                data_freshness_tolerance_minutes=15,
                position_quantity=10.0,
                position_as_of=NOW.isoformat(),
                asset_validated_at="2026-11-10T13:59:00Z",
                asset_request_id="asset-req",
            ),
            "session": SessionClock(row.session_date, None, True),
            "feature_row": row,
            "snapshots": snapshots,
            "quote": LatestQuote(
                bid=row.close - 0.02,
                ask=row.close + 0.02,
                timestamp=NOW.isoformat(),
                request_id="quote-req",
            ),
        }
        risk_on = compute_trade_call(
            TradeCallInputs(
                **base_kwargs,
                run_id="tc-sell-risk-on",
                regime=regime_snapshot_fixture(row.session_date, regime="risk_on"),
            )
        ).payload
        neutral = compute_trade_call(
            TradeCallInputs(
                **base_kwargs,
                run_id="tc-sell-neutral",
                regime=regime_snapshot_fixture(row.session_date, regime="neutral"),
            )
        ).payload

        self.assertEqual(risk_on["final_call"], "SELL_CALL")
        self.assertEqual(neutral["final_call"], "SELL_CALL")
        self.assertEqual(risk_on["confidence_label"], neutral["confidence_label"])


if __name__ == "__main__":
    unittest.main()
