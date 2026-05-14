import unittest

from app.backtests import run_single_stock_backtest
from app.main import app
from app.schemas import CreateBacktestRequest
from fastapi.testclient import TestClient


class BacktestTests(unittest.TestCase):
    def test_run_single_stock_backtest_returns_summary_only(self) -> None:
        result = run_single_stock_backtest(
            "platform-account-id",
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="aapl",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )

        self.assertEqual(result.symbol, "AAPL")
        self.assertEqual(result.strategy_id, "strat-aapl-cash")
        self.assertEqual(result.strategy_name, "AAPL vs Cash Momentum v1")
        self.assertEqual(result.strategy_type, "single_stock_vs_cash")
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.bar_count, 6)
        self.assertEqual(result.request_metadata.endpoint, "/v2/stocks/bars")
        self.assertFalse(result.request_metadata.raw_payload_stored)
        self.assertEqual(result.decision_counts.buy, 1)
        self.assertGreater(result.time_in_stock_pct, result.time_in_cash_pct)
        self.assertEqual(result.warnings, ["RAW_ALPACA_BARS_NOT_STORED"])
        self.assertEqual(len(result.input_hash), 64)
        self.assertNotIn("secret", result.model_dump_json().lower())

    def test_create_backtest_endpoint(self) -> None:
        client = TestClient(app)

        response = client.post(
            "/accounts/platform-account-id/backtests",
            json={
                "strategy_version_id": "strat-aapl-cash-v1",
                "symbol": "AAPL",
                "start_date": "2021-01-01",
                "end_date": "2025-12-31",
                "initial_capital": 100000,
                "benchmark_symbol": "SPY",
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["platform_account_id"], "platform-account-id")
        self.assertEqual(body["strategy_id"], "strat-aapl-cash")
        self.assertEqual(body["symbol"], "AAPL")
        self.assertEqual(body["bar_count"], 6)
        self.assertEqual(body["missing_data_flags"], [])
        self.assertEqual(
            body["request_metadata"]["request_id"],
            "alpaca-bars-paper-aapl-1day-all-20210101-20251231",
        )

    def test_lists_and_reads_backtest_results(self) -> None:
        client = TestClient(app)

        list_response = client.get("/accounts/platform-account-id/backtests")

        self.assertEqual(list_response.status_code, 200)
        body = list_response.json()
        self.assertEqual(len(body), 2)
        detail_response = client.get(
            f"/accounts/platform-account-id/backtests/{body[0]['backtest_id']}"
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.json()["backtest_id"], body[0]["backtest_id"])

    def test_rejects_invalid_backtest_date_range(self) -> None:
        client = TestClient(app)

        response = client.post(
            "/accounts/platform-account-id/backtests",
            json={
                "strategy_version_id": "strat-aapl-cash-v1",
                "symbol": "AAPL",
                "start_date": "2025-12-31",
                "end_date": "2021-01-01",
                "initial_capital": 100000,
                "benchmark_symbol": "SPY",
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "BACKTEST_DATE_RANGE_INVALID")
