import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stakes_portfolio_rules import (  # noqa: E402
    BandPosition,
    HoldingMarketData,
    HoldingPlan,
    LotActivity,
    classify_holding,
    evaluate_tax_gate,
    feature_is_stale,
    long_term_date,
    lot_activities_from_transaction_evidence,
    plan_band_rebalance,
    position_opened_on,
    reconstruct_fifo_lots,
    relative_strength_percentile,
    reposition_trade,
    tolerance_band,
    update_trailing_stop,
)


def market(**overrides: object) -> HoldingMarketData:
    values: dict[str, object] = {
        "session_date": "2026-11-09",
        "close": 100.0,
        "sma_20": 98.0,
        "sma_50": 95.0,
        "atr_14": 2.0,
        "relative_strength_percentile": 60.0,
        "data_status": "fresh",
    }
    values.update(overrides)
    return HoldingMarketData(**values)  # type: ignore[arg-type]


def fill(
    source_id: str,
    side: str,
    quantity: float,
    price: float,
    day: str,
    *,
    account: str = "acct-a",
    symbol: str = "AAPL",
) -> LotActivity:
    return LotActivity(
        source_id=source_id,
        connected_financial_account_id=account,
        symbol=symbol,
        side=side,
        quantity=quantity,
        unit_price=price,
        occurred_at=f"{day}T15:00:00Z",
    )


class ToleranceBandTests(unittest.TestCase):
    def test_minimum_half_width_is_five_points(self) -> None:
        band = tolerance_band(10)
        self.assertEqual((band.low_pct, band.high_pct), (5.0, 15.0))

    def test_relative_half_width_applies_to_large_targets(self) -> None:
        band = tolerance_band(40)
        self.assertEqual(band.half_width_pct, 10.0)
        self.assertEqual((band.low_pct, band.high_pct), (30.0, 50.0))

    def test_larger_policy_threshold_widens_the_band(self) -> None:
        band = tolerance_band(10, drift_threshold_pct=8)
        self.assertEqual((band.low_pct, band.high_pct), (2.0, 18.0))
        self.assertEqual(tolerance_band(10, drift_threshold_pct=2).half_width_pct, 5)

    def test_band_edges_are_inside_the_band(self) -> None:
        band = tolerance_band(10)
        self.assertEqual(band.position(5.0), "within")
        self.assertEqual(band.position(15.0), "within")
        self.assertEqual(band.position(4.99), "below")
        self.assertEqual(band.position(15.01), "above")

    def test_band_is_clamped_to_zero_and_one_hundred(self) -> None:
        self.assertEqual(tolerance_band(2).low_pct, 0)
        self.assertEqual(tolerance_band(98).high_pct, 100)

    def test_rejects_invalid_targets(self) -> None:
        with self.assertRaises(ValueError):
            tolerance_band(101)
        with self.assertRaises(ValueError):
            tolerance_band(10, drift_threshold_pct=-1)


class BandRebalanceTests(unittest.TestCase):
    def test_inside_band_produces_no_trade(self) -> None:
        plan = plan_band_rebalance(
            [BandPosition("AAPL", 12_000, 10)],
            total_equity=100_000,
            available_cash=50_000,
        )
        self.assertEqual(plan.trades, ())
        self.assertEqual(plan.evaluations[0].position, "within")

    def test_below_band_buys_to_lower_edge_from_cash(self) -> None:
        plan = plan_band_rebalance(
            [BandPosition("AAPL", 1_000, 10)],
            total_equity=100_000,
            available_cash=50_000,
        )
        self.assertEqual(len(plan.trades), 1)
        trade = plan.trades[0]
        self.assertEqual((trade.side, trade.notional), ("buy", 4_000.0))
        self.assertEqual(trade.funded_by_cash, 4_000.0)
        self.assertEqual(plan.cash_applied, 4_000.0)

    def test_above_band_sells_to_upper_edge(self) -> None:
        plan = plan_band_rebalance(
            [BandPosition("AAPL", 20_000, 10)],
            total_equity=100_000,
            available_cash=0,
        )
        self.assertEqual(plan.trades[0].side, "sell")
        self.assertEqual(plan.trades[0].notional, 5_000.0)

    def test_cash_is_applied_before_sale_proceeds(self) -> None:
        plan = plan_band_rebalance(
            [
                BandPosition("AAPL", 20_000, 10),
                BandPosition("MSFT", 0, 10),
            ],
            total_equity=100_000,
            available_cash=3_000,
        )
        trades = {trade.symbol: trade for trade in plan.trades}
        self.assertEqual(trades["AAPL"].notional, 5_000.0)
        self.assertEqual(trades["MSFT"].notional, 8_000.0)
        self.assertEqual(trades["MSFT"].funded_by_cash, 3_000.0)
        self.assertEqual(trades["MSFT"].funded_by_sales, 5_000.0)
        self.assertIn("FUNDED_BY_SALE_PROCEEDS", trades["MSFT"].reason_codes)
        self.assertIn("BUY_LIMITED_BY_AVAILABLE_CASH", trades["MSFT"].reason_codes)
        self.assertEqual(plan.cash_applied, 3_000.0)
        self.assertEqual(plan.sale_proceeds_applied, 5_000.0)

    def test_unopened_position_opens_to_the_full_target(self) -> None:
        for target, expected in ((10, 10_000.0), (5, 5_000.0), (3, 3_000.0)):
            with self.subTest(target=target):
                plan = plan_band_rebalance(
                    [BandPosition("AAPL", 0, target)],
                    total_equity=100_000,
                    available_cash=50_000,
                )
                self.assertEqual(plan.evaluations[0].position, "unopened")
                self.assertEqual(plan.trades[0].notional, expected)
                self.assertIn("OPEN_TO_TARGET", plan.trades[0].reason_codes)

    def test_existing_small_position_inside_band_does_not_trade(self) -> None:
        plan = plan_band_rebalance(
            [BandPosition("AAPL", 500, 5)],
            total_equity=100_000,
            available_cash=50_000,
        )
        self.assertEqual(plan.trades, ())

    def test_zero_target_with_no_position_does_nothing(self) -> None:
        plan = plan_band_rebalance(
            [BandPosition("AAPL", 0, 0)],
            total_equity=100_000,
            available_cash=50_000,
        )
        self.assertEqual(plan.trades, ())
        self.assertEqual(plan.evaluations[0].position, "within")

    def test_buys_are_limited_by_cash_and_never_sell_in_band_holdings(self) -> None:
        plan = plan_band_rebalance(
            [
                BandPosition("AAPL", 10_000, 10),
                BandPosition("MSFT", 0, 10),
            ],
            total_equity=100_000,
            available_cash=1_500,
        )
        self.assertEqual([trade.symbol for trade in plan.trades], ["MSFT"])
        self.assertEqual(plan.trades[0].notional, 1_500.0)
        self.assertIn("BUY_LIMITED_BY_AVAILABLE_CASH", plan.trades[0].reason_codes)

    def test_no_cash_means_no_buy(self) -> None:
        plan = plan_band_rebalance(
            [BandPosition("MSFT", 0, 10)],
            total_equity=100_000,
            available_cash=0,
        )
        self.assertEqual(plan.trades, ())
        self.assertIn("INSUFFICIENT_CASH_FOR_BAND_BUY:MSFT", plan.reason_codes)


class TrailingStopTests(unittest.TestCase):
    def test_initial_stop_is_highest_close_minus_three_atr(self) -> None:
        stop, missing = update_trailing_stop(
            close=100, atr_14=2, previous_highest_close=None, previous_stop=None
        )
        assert stop is not None
        self.assertEqual(stop.stop, 94.0)
        self.assertTrue(stop.initialized)
        self.assertFalse(stop.raised)
        self.assertEqual(missing, ())

    def test_stop_rises_with_new_highs(self) -> None:
        stop, _ = update_trailing_stop(
            close=110, atr_14=2, previous_highest_close=100, previous_stop=94
        )
        assert stop is not None
        self.assertEqual(stop.stop, 104.0)
        self.assertTrue(stop.raised)

    def test_stop_never_decreases_across_runs(self) -> None:
        previous_high, previous_stop = None, None
        stops: list[float] = []
        for close, atr in ((100, 2), (110, 2), (90, 2), (105, 6), (95, 1)):
            stop, _ = update_trailing_stop(
                close=close,
                atr_14=atr,
                previous_highest_close=previous_high,
                previous_stop=previous_stop,
            )
            assert stop is not None and stop.stop is not None
            stops.append(stop.stop)
            previous_high, previous_stop = stop.highest_close, stop.stop
        self.assertEqual(stops, sorted(stops))
        self.assertEqual(stops[-1], 107.0)

    def test_incomplete_price_history_never_reports_a_raise(self) -> None:
        stop, missing = update_trailing_stop(
            close=120,
            atr_14=2,
            previous_highest_close=100,
            previous_stop=94,
            price_history_complete=False,
        )
        assert stop is not None
        self.assertEqual(stop.stop, 114.0)
        self.assertFalse(stop.raised)
        self.assertIn("price_history_since_entry", missing)
        lower, _ = update_trailing_stop(
            close=80,
            atr_14=2,
            previous_highest_close=None,
            previous_stop=94,
            price_history_complete=False,
        )
        assert lower is not None
        self.assertEqual(lower.stop, 94)

    def test_missing_atr_keeps_previous_stop(self) -> None:
        stop, missing = update_trailing_stop(
            close=120, atr_14=None, previous_highest_close=110, previous_stop=104
        )
        assert stop is not None
        self.assertEqual(stop.stop, 104)
        self.assertEqual(stop.highest_close, 120)
        self.assertEqual(missing, ("atr_14",))


class HoldingStateTests(unittest.TestCase):
    def test_inside_band_neutral_market_holds(self) -> None:
        result = classify_holding(
            market=market(), weight_pct=10, band=tolerance_band(10)
        )
        self.assertEqual(result.state, "HOLD")
        self.assertIn("WITHIN_TOLERANCE_BAND", result.reason_codes)

    def test_inside_band_with_raised_stop_is_raise_stop(self) -> None:
        stop, _ = update_trailing_stop(
            close=110, atr_14=2, previous_highest_close=100, previous_stop=94
        )
        result = classify_holding(
            market=market(close=110, sma_20=108),
            weight_pct=10,
            band=tolerance_band(10),
            trailing_stop=stop,
        )
        self.assertEqual(result.state, "RAISE_STOP")

    def test_exit_with_plan_uses_invalidation(self) -> None:
        result = classify_holding(
            market=market(close=90),
            weight_pct=10,
            band=tolerance_band(10),
            plan=HoldingPlan(invalidation_level=92),
        )
        self.assertEqual(result.state, "EXIT")
        self.assertIn("CLOSE_BELOW_PLAN_INVALIDATION", result.reason_codes)

    def test_exit_without_plan_needs_sma_50_and_weak_relative_strength(self) -> None:
        weak = classify_holding(
            market=market(close=90, relative_strength_percentile=30),
            weight_pct=10,
            band=tolerance_band(10),
        )
        self.assertEqual(weak.state, "EXIT")
        strong = classify_holding(
            market=market(close=90, relative_strength_percentile=55),
            weight_pct=10,
            band=tolerance_band(10),
        )
        self.assertEqual(strong.state, "HOLD")

    def test_missing_relative_strength_is_reported(self) -> None:
        result = classify_holding(
            market=market(close=90, relative_strength_percentile=None),
            weight_pct=10,
            band=tolerance_band(10),
        )
        self.assertEqual(result.state, "HOLD")
        self.assertIn("relative_strength_percentile", result.missing_inputs)

    def test_trim_triggers(self) -> None:
        above_band = classify_holding(
            market=market(), weight_pct=20, band=tolerance_band(10)
        )
        self.assertEqual(above_band.state, "TRIM")
        self.assertIn("WEIGHT_ABOVE_BAND", above_band.reason_codes)
        extended = classify_holding(
            market=market(close=110, sma_20=100, atr_14=3),
            weight_pct=10,
            band=tolerance_band(10),
        )
        self.assertEqual(extended.state, "TRIM")
        self.assertIn("EXTENDED_ABOVE_SMA_20", extended.reason_codes)
        target_hit = classify_holding(
            market=market(close=120, sma_20=118),
            weight_pct=10,
            band=tolerance_band(10),
            plan=HoldingPlan(invalidation_level=90, targets=(115,)),
        )
        self.assertEqual(target_hit.state, "TRIM")
        self.assertIn("PLAN_TARGET_HIT", target_hit.reason_codes)

    def test_add_requires_setup_below_band_and_is_blocked_in_risk_off(self) -> None:
        plan = HoldingPlan(invalidation_level=80, pullback_trend_valid=True)
        add = classify_holding(
            market=market(),
            weight_pct=2,
            band=tolerance_band(10),
            plan=plan,
            regime="risk_on",
        )
        self.assertEqual(add.state, "ADD")
        blocked = classify_holding(
            market=market(),
            weight_pct=2,
            band=tolerance_band(10),
            plan=plan,
            regime="risk_off",
        )
        self.assertEqual(blocked.state, "HOLD")
        self.assertIn("ADD_BLOCKED_RISK_OFF", blocked.reason_codes)
        no_setup = classify_holding(
            market=market(), weight_pct=2, band=tolerance_band(10)
        )
        self.assertEqual(no_setup.state, "HOLD")
        self.assertIn("pullback_trend_setup", no_setup.missing_inputs)

    def test_precedence_exit_over_trim_over_raise_stop_over_add(self) -> None:
        stop, _ = update_trailing_stop(
            close=90, atr_14=10, previous_highest_close=120, previous_stop=100
        )
        raised_stop, _ = update_trailing_stop(
            close=130, atr_14=1, previous_highest_close=120, previous_stop=100
        )
        exit_and_trim = classify_holding(
            market=market(close=90, relative_strength_percentile=10),
            weight_pct=30,
            band=tolerance_band(10),
            trailing_stop=stop,
        )
        self.assertEqual(exit_and_trim.state, "EXIT")
        self.assertEqual(exit_and_trim.triggered_states, ("EXIT", "TRIM"))
        trim_and_stop = classify_holding(
            market=market(close=130, sma_20=128),
            weight_pct=30,
            band=tolerance_band(10),
            trailing_stop=raised_stop,
        )
        self.assertEqual(trim_and_stop.triggered_states, ("TRIM", "RAISE_STOP"))
        self.assertEqual(trim_and_stop.state, "TRIM")
        stop_and_add = classify_holding(
            market=market(close=130, sma_20=128),
            weight_pct=2,
            band=tolerance_band(10),
            plan=HoldingPlan(invalidation_level=80, pullback_trend_valid=True),
            trailing_stop=raised_stop,
            regime="risk_on",
        )
        self.assertEqual(stop_and_add.triggered_states, ("RAISE_STOP", "ADD"))
        self.assertEqual(stop_and_add.state, "RAISE_STOP")

    def test_stale_market_data_cannot_exit_but_band_trim_still_applies(self) -> None:
        result = classify_holding(
            market=market(close=50, data_status="stale"),
            weight_pct=30,
            band=tolerance_band(10),
        )
        self.assertEqual(result.state, "TRIM")
        self.assertIn("market_daily_features", result.missing_inputs)


class RelativeStrengthPercentileTests(unittest.TestCase):
    def test_percentile_among_peers(self) -> None:
        self.assertEqual(relative_strength_percentile(3, [1, 2, 3, 4, 5]), 50.0)
        self.assertEqual(relative_strength_percentile(1, [1, 2, 3, 4, 5]), 10.0)

    def test_too_few_peers_is_unknown(self) -> None:
        self.assertIsNone(relative_strength_percentile(3, [1, 2, 3]))
        self.assertIsNone(relative_strength_percentile(None, [1, 2, 3, 4, 5]))


class RepositionTradeTests(unittest.TestCase):
    def test_exit_sells_everything(self) -> None:
        trade = reposition_trade(
            state="EXIT",
            current_value=12_000,
            total_equity=100_000,
            band=tolerance_band(10),
            available_cash=0,
        )
        self.assertEqual((trade["side"], trade["notional"]), ("sell", 12_000))
        self.assertEqual(trade["target_weight_pct"], 0.0)

    def test_trim_above_band_sells_to_upper_edge(self) -> None:
        trade = reposition_trade(
            state="TRIM",
            current_value=20_000,
            total_equity=100_000,
            band=tolerance_band(10),
            available_cash=0,
        )
        self.assertEqual(trade["notional"], 5_000)
        self.assertEqual(trade["target_weight_pct"], 15.0)

    def test_hold_and_raise_stop_never_trade(self) -> None:
        for state in ("HOLD", "RAISE_STOP"):
            trade = reposition_trade(
                state=state,
                current_value=10_000,
                total_equity=100_000,
                band=tolerance_band(10),
                available_cash=10_000,
            )
            self.assertEqual(trade["action"], "none")
            self.assertIsNone(trade["notional"])

    def test_add_is_cash_limited(self) -> None:
        trade = reposition_trade(
            state="ADD",
            current_value=1_000,
            total_equity=100_000,
            band=tolerance_band(10),
            available_cash=2_500,
        )
        self.assertEqual(trade["notional"], 2_500)
        self.assertIn("BUY_LIMITED_BY_AVAILABLE_CASH", trade["reason_codes"])


class TaxLotTests(unittest.TestCase):
    def test_fifo_consumes_oldest_lots_first(self) -> None:
        lots, issues = reconstruct_fifo_lots(
            [
                fill("f1", "buy", 10, 100, "2025-01-02"),
                fill("f2", "buy", 10, 120, "2025-06-02"),
                fill("f3", "sell", 15, 130, "2025-09-02"),
            ],
            symbol="AAPL",
            connected_financial_account_id="acct-a",
        )
        self.assertEqual(issues, [])
        self.assertEqual([(lot.source_id, lot.quantity) for lot in lots], [("f2", 5)])

    def test_sell_without_lots_is_an_issue(self) -> None:
        _, issues = reconstruct_fifo_lots(
            [fill("f1", "sell", 5, 100, "2025-01-02")],
            symbol="AAPL",
            connected_financial_account_id="acct-a",
        )
        self.assertEqual(issues, ["SELL_EXCEEDS_RECONSTRUCTED_LOTS"])

    def test_position_opened_on_ignores_partial_sales(self) -> None:
        activities = [
            fill("f1", "buy", 10, 100, "2025-01-02"),
            fill("f2", "buy", 10, 120, "2025-06-02"),
            fill("f3", "sell", 10, 130, "2025-09-02"),
        ]
        self.assertEqual(
            position_opened_on(
                activities, symbol="AAPL", connected_financial_account_id="acct-a"
            ),
            date(2025, 1, 2),
        )
        reopened = [
            *activities,
            fill("f4", "sell", 10, 130, "2025-10-02"),
            fill("f5", "buy", 5, 140, "2025-11-03"),
        ]
        self.assertEqual(
            position_opened_on(
                reopened, symbol="AAPL", connected_financial_account_id="acct-a"
            ),
            date(2025, 11, 3),
        )
        closed = activities + [fill("f4", "sell", 10, 130, "2025-10-02")]
        self.assertIsNone(
            position_opened_on(
                closed, symbol="AAPL", connected_financial_account_id="acct-a"
            )
        )

    def test_trade_dates_use_the_new_york_calendar(self) -> None:
        late = LotActivity(
            source_id="x",
            connected_financial_account_id="acct-a",
            symbol="AAPL",
            side="buy",
            quantity=1,
            unit_price=1,
            occurred_at="2025-11-26T01:30:00Z",
        )
        self.assertEqual(late.occurred_on, date(2025, 11, 25))
        self.assertEqual(long_term_date(late.occurred_on), date(2026, 11, 26))

    def test_feature_staleness(self) -> None:
        self.assertTrue(
            feature_is_stale(
                date(2026, 11, 9),
                reference_session=date(2026, 11, 10),
                review_date=date(2026, 11, 10),
            )
        )
        self.assertTrue(
            feature_is_stale(
                date(2026, 11, 2),
                reference_session=None,
                review_date=date(2026, 11, 10),
            )
        )
        self.assertFalse(
            feature_is_stale(
                date(2026, 11, 10),
                reference_session=date(2026, 11, 10),
                review_date=date(2026, 11, 10),
            )
        )

    def test_long_term_date_handles_leap_day(self) -> None:
        self.assertEqual(long_term_date(date(2024, 2, 29)), date(2025, 3, 1))
        self.assertEqual(long_term_date(date(2025, 1, 2)), date(2026, 1, 3))


class TaxGateTests(unittest.TestCase):
    def gate(self, activities: list[LotActivity], **overrides: object) -> dict:
        arguments: dict[str, object] = {
            "action_id": "holdings_review-1",
            "symbol": "AAPL",
            "connected_financial_account_id": "acct-a",
            "sale_date": date(2026, 11, 10),
            "sale_quantity": 10.0,
            "sale_price": 150.0,
            "position_quantity": 20.0,
            "activities": activities,
            "activity_coverage": {"acct-a": "complete", "acct-b": "complete"},
        }
        arguments.update(overrides)
        return evaluate_tax_gate(**arguments)  # type: ignore[arg-type]

    def test_complete_fifo_gate_reports_lots_and_terms(self) -> None:
        result = self.gate(
            [
                fill("f1", "buy", 10, 100, "2024-03-01"),
                fill("f2", "buy", 10, 140, "2026-01-05"),
            ]
        )
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["method"], "FIFO")
        self.assertEqual(len(result["lots"]), 1)
        lot = result["lots"][0]
        self.assertEqual(lot["source_id"], "f1")
        self.assertEqual(lot["holding_period"], "long_term")
        self.assertEqual(lot["cost_basis"], 1_000)
        self.assertEqual(lot["estimated_gain_loss"], 500)
        self.assertEqual(result["realized_gain_loss"]["long_term"], 500)
        self.assertEqual(result["tax_estimate"]["status"], "NOT_CONFIGURED")
        self.assertIsNone(result["tax_estimate"]["amount"])

    def test_flags_lots_within_thirty_days_of_long_term(self) -> None:
        result = self.gate(
            [
                fill("f1", "buy", 10, 100, "2025-11-25"),
                fill("f2", "buy", 10, 100, "2026-02-01"),
            ]
        )
        lot = result["lots"][0]
        self.assertEqual(lot["holding_period"], "short_term")
        self.assertEqual(lot["days_until_long_term"], 16)
        self.assertIn("LONG_TERM_WITHIN_30_DAYS", lot["flags"])
        self.assertIn("LONG_TERM_WITHIN_30_DAYS", result["reason_codes"])
        outside = self.gate(
            [
                fill("f1", "buy", 10, 100, "2025-12-20"),
                fill("f2", "buy", 10, 100, "2026-02-01"),
            ]
        )
        self.assertNotIn("LONG_TERM_WITHIN_30_DAYS", outside["reason_codes"])

    def test_wash_sale_window_spans_household_accounts(self) -> None:
        result = self.gate(
            [
                fill("f1", "buy", 10, 200, "2025-01-02"),
                fill("f2", "buy", 10, 200, "2025-02-02"),
                fill("b1", "buy", 3, 140, "2026-10-25", account="acct-b"),
                fill("b0", "buy", 3, 140, "2026-09-01", account="acct-b"),
            ]
        )
        self.assertLess(result["realized_gain_loss"]["total"], 0)
        self.assertIn("WASH_SALE_RISK", result["reason_codes"])
        self.assertEqual(
            [purchase["source_id"] for purchase in result["wash_sale"]["purchases"]],
            ["b1"],
        )
        self.assertEqual(result["wash_sale"]["window_start"], "2026-10-11")
        self.assertEqual(result["wash_sale"]["window_end"], "2026-12-10")

    def test_gain_sale_has_no_wash_sale_risk(self) -> None:
        result = self.gate(
            [
                fill("f1", "buy", 10, 100, "2025-01-02"),
                fill("f2", "buy", 10, 100, "2025-02-02"),
                fill("b1", "buy", 3, 140, "2026-10-25", account="acct-b"),
            ]
        )
        self.assertNotIn("WASH_SALE_RISK", result["reason_codes"])

    def test_partial_history_is_conditional(self) -> None:
        result = self.gate(
            [fill("f1", "buy", 20, 100, "2025-01-02")],
            activity_coverage={"acct-a": "partial", "acct-b": "complete"},
        )
        self.assertEqual(result["status"], "conditional")
        self.assertIn("tax_lots", result["missing_inputs"])
        self.assertEqual(result["lots"], [])
        self.assertIsNone(result["realized_gain_loss"])

    def test_lot_quantity_mismatch_is_conditional(self) -> None:
        result = self.gate([fill("f1", "buy", 5, 100, "2025-01-02")])
        self.assertEqual(result["status"], "conditional")
        self.assertIn("LOT_QUANTITY_MISMATCH", result["reason_codes"])

    def test_other_household_account_gap_is_conditional(self) -> None:
        result = self.gate(
            [
                fill("f1", "buy", 10, 100, "2025-01-02"),
                fill("f2", "buy", 10, 100, "2025-02-02"),
            ],
            activity_coverage={"acct-a": "complete", "acct-b": "unavailable"},
        )
        self.assertEqual(result["status"], "conditional")
        self.assertEqual(result["missing_inputs"], ["household_activity_history"])
        self.assertEqual(len(result["lots"]), 1)

    def test_missing_sale_quantity_is_conditional(self) -> None:
        result = self.gate(
            [fill("f1", "buy", 20, 100, "2025-01-02")], sale_quantity=None
        )
        self.assertEqual(result["status"], "conditional")
        self.assertIn("sale_quantity", result["missing_inputs"])

    def test_transaction_evidence_normalization(self) -> None:
        activities = lot_activities_from_transaction_evidence(
            [
                {
                    "source_id": "a1",
                    "evidence_type": "fill",
                    "provider_activity_type": "FILL",
                    "connected_financial_account_id": "acct-a",
                    "source_timestamp": "2026-01-02T15:00:00Z",
                    "symbol": "aapl",
                    "side": "buy",
                    "quantity": 2,
                    "unit_price": 100,
                },
                {
                    "source_id": "a2",
                    "evidence_type": "other_adjustment",
                    "provider_activity_type": "DIVREINV",
                    "connected_financial_account_id": "acct-a",
                    "source_timestamp": "2026-02-02T15:00:00Z",
                    "symbol": "AAPL",
                    "quantity": 0.5,
                    "amount": -60,
                },
                {
                    "source_id": "a3",
                    "evidence_type": "fee",
                    "provider_activity_type": "FEE",
                    "connected_financial_account_id": "acct-a",
                    "source_timestamp": "2026-02-02T15:00:00Z",
                    "amount": 1,
                },
            ]
        )
        self.assertEqual([activity.source_id for activity in activities], ["a1", "a2"])
        self.assertEqual(activities[0].symbol, "AAPL")
        self.assertEqual(activities[1].activity_type, "dividend_reinvestment")
        self.assertEqual(activities[1].unit_price, 120)


if __name__ == "__main__":
    unittest.main()
