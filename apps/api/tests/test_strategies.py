import unittest

from app.main import app
from fastapi.testclient import TestClient


class StrategyTests(unittest.TestCase):
    def test_create_single_stock_strategy_version(self) -> None:
        client = TestClient(app)

        response = client.post(
            "/accounts/platform-account-id/strategies",
            json={
                "name": "AAPL vs Cash Momentum",
                "symbol": "aapl",
                "ai_generated": True,
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 95,
                "entry_moving_average_days": 50,
                "exit_moving_average_days": 50,
                "rebalance_drift_threshold_pct": 5,
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["platform_account_id"], "platform-account-id")
        self.assertEqual(body["strategy_type"], "single_stock_vs_cash")
        self.assertEqual(body["universe_symbols"], ["AAPL", "CASH"])
        self.assertEqual(body["cash_buffer_pct"], 5)
        self.assertEqual(body["max_stock_allocation_pct"], 95)
        self.assertEqual(body["target_cash_allocation_pct"], 5)
        self.assertEqual(body["entry_rule"]["condition"], "price_above_moving_average")
        self.assertEqual(body["exit_rule"]["condition"], "price_below_moving_average")
        self.assertEqual(body["asset_validation"]["provider"], "ALPACA")
        self.assertEqual(body["asset_validation"]["status"], "validated")
        self.assertTrue(body["version_immutable"])

    def test_rejects_unsupported_symbol(self) -> None:
        client = TestClient(app)

        response = client.post(
            "/accounts/platform-account-id/strategies",
            json={
                "name": "Crypto attempt",
                "symbol": "BTC/USD",
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 95,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"],
            "SUPPORTED_US_EQUITY_OR_ETF_SYMBOL_REQUIRED",
        )

    def test_rejects_allocation_that_violates_cash_buffer(self) -> None:
        client = TestClient(app)

        response = client.post(
            "/accounts/platform-account-id/strategies",
            json={
                "name": "Overallocated strategy",
                "symbol": "AAPL",
                "cash_buffer_pct": 10,
                "max_stock_allocation_pct": 95,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"],
            "MAX_STOCK_ALLOCATION_EXCEEDS_CASH_BUFFER_POLICY",
        )

    def test_lists_account_scoped_single_stock_strategies(self) -> None:
        client = TestClient(app)

        response = client.get("/accounts/platform-account-id/strategies")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["platform_account_id"], "platform-account-id")
        self.assertEqual(body[0]["universe_symbols"], ["AAPL", "CASH"])
