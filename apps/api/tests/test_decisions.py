import unittest

from app.decisions import SingleStockDecisionSignal, build_single_stock_decision
from app.main import app
from app.portfolio import sample_current_portfolio
from app.schemas import CreateSingleStockStrategyRequest
from app.strategies import build_single_stock_strategy_version
from fastapi.testclient import TestClient


class DecisionTests(unittest.TestCase):
    def build_strategy(
        self,
        *,
        symbol: str,
        max_stock_allocation_pct: float,
        rebalance_drift_threshold_pct: float = 5,
    ):
        return build_single_stock_strategy_version(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            CreateSingleStockStrategyRequest(
                name=f"{symbol} vs Cash",
                symbol=symbol,
                cash_buffer_pct=5,
                max_stock_allocation_pct=max_stock_allocation_pct,
                rebalance_drift_threshold_pct=rebalance_drift_threshold_pct,
            ),
        )

    def test_current_single_stock_decision_endpoint_returns_buy(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-cash/decision/current"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            body["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body["strategy_id"], "strat-aapl-cash")
        self.assertEqual(body["strategy_type"], "single_stock_vs_cash")
        self.assertEqual(body["action"], "BUY")
        self.assertEqual(body["current_stock_allocation_pct"], 0)
        self.assertEqual(body["target_stock_allocation_pct"], 95)
        self.assertEqual(body["drift_pct"], 95)
        self.assertEqual(body["risk_check_status"], "passed")
        self.assertTrue(body["order_intent_allowed"])
        self.assertIn("ENTRY_SIGNAL_ACTIVE", body["reason_codes"])
        self.assertEqual(body["confidence_snapshot"]["source"], "SYSTEM_VALIDATION")
        self.assertEqual(body["confidence_snapshot"]["score"], 55)
        self.assertIn(
            "Backtest evidence pending",
            body["confidence_snapshot"]["limitations"],
        )

    def test_current_two_stock_decision_endpoint_returns_each_allocation(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-msft-cash/decision/current"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["strategy_type"], "two_stock_relative_strength_vs_cash")
        self.assertEqual(body["action"], "REBALANCE")
        self.assertEqual(body["primary_symbol"], "AAPL")
        self.assertEqual(body["secondary_symbol"], "MSFT")
        self.assertEqual(
            [allocation["symbol"] for allocation in body["allocation_drift"]],
            ["AAPL", "MSFT", "CASH"],
        )
        self.assertEqual(body["primary_target_allocation_pct"], 50)
        self.assertEqual(body["secondary_target_allocation_pct"], 45)
        self.assertIn("MULTI_STOCK_ORDER_PREVIEW_REQUIRED", body["reason_codes"])
        self.assertFalse(body["order_intent_allowed"])

    def test_decision_holds_cash_when_entry_signal_is_inactive(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=SingleStockDecisionSignal(price_above_entry_moving_average=False),
        )

        self.assertEqual(decision.action, "HOLD_CASH")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("ENTRY_SIGNAL_INACTIVE", decision.reason_codes)

    def test_decision_sells_when_exit_signal_is_active(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="SPY", max_stock_allocation_pct=90),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=SingleStockDecisionSignal(price_below_exit_moving_average=True),
        )

        self.assertEqual(decision.action, "SELL")
        self.assertTrue(decision.order_intent_allowed)
        self.assertIn("EXIT_SIGNAL_ACTIVE", decision.reason_codes)

    def test_decision_rebalances_when_drift_exceeds_threshold(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="SPY", max_stock_allocation_pct=90),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
        )

        self.assertEqual(decision.action, "REBALANCE")
        self.assertTrue(decision.order_intent_allowed)
        self.assertIn("ALLOCATION_DRIFT_EXCEEDS_THRESHOLD", decision.reason_codes)

    def test_decision_holds_stock_when_drift_is_within_threshold(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="SPY", max_stock_allocation_pct=42),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
        )

        self.assertEqual(decision.action, "HOLD_STOCK")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("DRIFT_WITHIN_THRESHOLD", decision.reason_codes)

    def test_decision_pauses_when_data_is_stale(self) -> None:
        stale_portfolio = sample_current_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        ).model_copy(update={"freshness_status": "stale"})

        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=stale_portfolio,
        )

        self.assertEqual(decision.action, "PAUSE")
        self.assertEqual(decision.risk_check_status, "blocked")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("PORTFOLIO_DATA_NOT_FRESH", decision.risk_reason_codes)

    def test_decision_pauses_when_sync_is_incomplete(self) -> None:
        incomplete_portfolio = sample_current_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        ).model_copy(update={"sync_status": "partial"})

        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=incomplete_portfolio,
        )

        self.assertEqual(decision.action, "PAUSE")
        self.assertEqual(decision.risk_check_status, "blocked")
        self.assertIn("PORTFOLIO_SYNC_NOT_COMPLETE", decision.risk_reason_codes)

    def test_decision_pauses_when_risk_check_fails(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=SingleStockDecisionSignal(risk_checks_passed=False),
        )

        self.assertEqual(decision.action, "PAUSE")
        self.assertEqual(decision.risk_check_status, "blocked")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("RISK_CHECK_FAILED", decision.risk_reason_codes)
