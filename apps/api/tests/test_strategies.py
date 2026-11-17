import unittest

from app.main import app
from fastapi.testclient import TestClient


class StrategyTests(unittest.TestCase):
    def test_create_single_stock_strategy_version(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "AAPL vs Cash Momentum",
                "symbol": "aapl",
                "ai_generated": False,
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 95,
                "entry_moving_average_days": 50,
                "exit_moving_average_days": 50,
                "rebalance_drift_threshold_pct": 5,
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(
            body["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body["strategy_type"], "single_stock_vs_cash")
        self.assertEqual(body["source"], "MANUAL")
        self.assertEqual(body["universe_symbols"], ["AAPL", "CASH"])
        self.assertEqual(body["cash_buffer_pct"], 5)
        self.assertEqual(body["max_stock_allocation_pct"], 95)
        self.assertEqual(body["target_cash_allocation_pct"], 5)
        self.assertEqual(body["entry_rule"]["condition"], "price_above_moving_average")
        self.assertEqual(body["exit_rule"]["condition"], "price_below_moving_average")
        self.assertEqual(body["asset_validation"]["provider"], "ALPACA")
        self.assertEqual(body["asset_validation"]["status"], "validated")
        self.assertTrue(body["version_immutable"])

    def test_manual_request_cannot_claim_ai_generation(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "Claimed AI strategy",
                "symbol": "AAPL",
                "ai_generated": True,
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 95,
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"], "STRATEGY_GENERATION_NOT_CONFIGURED"
        )

    def test_rejects_unsupported_symbol(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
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

    def test_rejects_asset_that_alpaca_does_not_support(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "Unknown equity attempt",
                "symbol": "ZZZZZ",
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 95,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"],
            {
                "code": "ASSET_NOT_FOUND",
                "provider": "ALPACA",
                "provider_status_code": 404,
                "symbol": "ZZZZZ",
                "message": (
                    "ZZZZZ was not found as a tradable Alpaca paper equity or ETF."
                ),
            },
        )

    def test_rejects_allocation_that_violates_cash_buffer(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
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

    def test_create_two_stock_strategy_version(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "AAPL MSFT Relative Strength",
                "symbols": ["aapl", "msft"],
                "ai_generated": False,
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [50, 45],
                "target_cash_allocation_pct": 5,
                "relative_strength_lookback_days": 63,
                "cash_defense_moving_average_days": 100,
                "rebalance_drift_threshold_pct": 5,
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(
            body["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body["strategy_type"], "two_stock_relative_strength_vs_cash")
        self.assertEqual(body["universe_symbols"], ["AAPL", "MSFT", "CASH"])
        self.assertEqual(body["target_stock_allocations_pct"], [50, 45])
        self.assertEqual(body["target_cash_allocation_pct"], 5)
        self.assertEqual(
            body["switch_rule"]["condition"],
            "primary_relative_strength_above_secondary",
        )
        self.assertEqual(
            body["cash_defense_rule"]["condition"],
            "cash_defense_price_below_moving_average",
        )
        self.assertEqual(len(body["asset_validations"]), 2)
        self.assertEqual(body["asset_validations"][0]["status"], "validated")
        self.assertIn("MAX_TWO_STOCKS_PLUS_CASH", body["risk_rules"])

    def test_create_strategy_uses_configured_supported_symbols(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"

        symbols_response = client.patch(
            f"/accounts/{account_id}/supported-strategy-symbols",
            json={"symbols": ["TQQQ", "SQQQ"]},
        )
        self.assertEqual(symbols_response.status_code, 200)

        response = client.post(
            f"/accounts/{account_id}/strategies",
            json={
                "name": "TQQQ SQQQ Relative Strength",
                "symbols": ["tqqq", "sqqq"],
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [50, 45],
                "target_cash_allocation_pct": 5,
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["universe_symbols"], ["TQQQ", "SQQQ", "CASH"])
        self.assertEqual(
            body["asset_validations"][0]["provider_asset_id"],
            "configured-tqqq",
        )

    def test_configured_supported_symbols_are_authoritative(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"

        symbols_response = client.patch(
            f"/accounts/{account_id}/supported-strategy-symbols",
            json={"symbols": ["TQQQ"]},
        )
        self.assertEqual(symbols_response.status_code, 200)

        response = client.post(
            f"/accounts/{account_id}/strategies",
            json={
                "name": "AAPL attempt",
                "symbol": "AAPL",
                "cash_buffer_pct": 5,
                "max_stock_allocation_pct": 95,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["symbol"], "AAPL")

    def test_rejects_two_stock_strategy_with_more_than_two_symbols(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "Three-stock attempt",
                "symbols": ["AAPL", "MSFT", "QQQ"],
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [40, 35],
                "target_cash_allocation_pct": 25,
            },
        )

        self.assertEqual(response.status_code, 422)

    def test_rejects_two_stock_strategy_duplicate_symbols(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "Duplicate attempt",
                "symbols": ["AAPL", "aapl"],
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [50, 45],
                "target_cash_allocation_pct": 5,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"],
            "TWO_DISTINCT_SUPPORTED_SYMBOLS_REQUIRED",
        )

    def test_rejects_two_stock_strategy_when_allocations_do_not_sum_to_100(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "Bad allocation attempt",
                "symbols": ["AAPL", "MSFT"],
                "cash_buffer_pct": 5,
                "target_stock_allocations_pct": [50, 40],
                "target_cash_allocation_pct": 5,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"],
            "TARGET_ALLOCATIONS_MUST_SUM_TO_100",
        )

    def test_rejects_two_stock_strategy_when_cash_is_below_buffer(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies",
            json={
                "name": "Cash buffer attempt",
                "symbols": ["AAPL", "MSFT"],
                "cash_buffer_pct": 10,
                "target_stock_allocations_pct": [50, 45],
                "target_cash_allocation_pct": 5,
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"],
            "TARGET_CASH_ALLOCATION_BELOW_BUFFER_POLICY",
        )

    def test_lists_account_scoped_strategy_versions(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreaterEqual(len(body), 2)
        self.assertEqual(
            body[0]["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body[0]["universe_symbols"], ["AAPL", "CASH"])
        self.assertEqual(
            body[1]["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body[1]["universe_symbols"], ["AAPL", "MSFT", "CASH"])
