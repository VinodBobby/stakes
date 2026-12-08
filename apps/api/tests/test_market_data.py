import unittest
from unittest.mock import patch

from app.alpaca import (
    ALPACA_MARKET_DATA_API_URL_DEFAULT,
    AlpacaPaperTradingGateway,
)
from app.main import app
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class MarketDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

    def test_price_history_is_symbol_specific_and_traceable(self) -> None:
        response = self.client.get(
            f"/accounts/{ACCOUNT_ID}/market-data/price-history",
            params={
                "symbol": "AAPL",
                "start_date": "2024-01-01",
                "end_date": "2025-12-31",
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["symbol"], "AAPL")
        self.assertEqual(body["data_status"], "stale")
        self.assertEqual(len(body["bars"]), 3)
        self.assertEqual(body["bars"][0]["close"], 185.64)
        self.assertEqual(body["request_metadata"]["endpoint"], "/v2/stocks/bars")
        self.assertIn("STATIC_MARKET_DATA_FALLBACK", body["warnings"])

    def test_price_history_rejects_cash(self) -> None:
        response = self.client.get(
            f"/accounts/{ACCOUNT_ID}/market-data/price-history",
            params={
                "symbol": "CASH",
                "start_date": "2024-01-01",
                "end_date": "2025-12-31",
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["error"]["code"],
            "SUPPORTED_US_EQUITY_OR_ETF_SYMBOL_REQUIRED",
        )
        self.assertEqual(response.json()["error"]["category"], "validation")

    def test_price_history_reports_missing_symbol_data(self) -> None:
        response = self.client.get(
            f"/accounts/{ACCOUNT_ID}/market-data/price-history",
            params={
                "symbol": "MSFT",
                "start_date": "2024-01-01",
                "end_date": "2025-12-31",
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["symbol"], "MSFT")
        self.assertEqual(body["data_status"], "missing")
        self.assertEqual(body["bars"], [])
        self.assertIn("MARKET_DATA_NOT_AVAILABLE", body["warnings"])

    def test_price_history_returns_available_bars_with_incomplete_status(self) -> None:
        gateway = AlpacaPaperTradingGateway()
        with patch.dict(
            "os.environ",
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_API_URL": ALPACA_MARKET_DATA_API_URL_DEFAULT,
            },
        ), patch(
            "app.market_data.resolve_account_historical_bars_gateway",
            return_value=gateway,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value={
                "bars": {
                    "AAPL": [
                        {
                            "t": "2024-06-03T00:00:00Z",
                            "o": "190",
                            "h": "195",
                            "l": "188",
                            "c": "193",
                            "v": 100,
                        },
                        {
                            "t": "2024-06-05T00:00:00Z",
                            "o": "193",
                            "h": "197",
                            "l": "191",
                            "c": "196",
                            "v": 120,
                        },
                    ]
                }
            },
        ):
            response = self.client.get(
                f"/accounts/{ACCOUNT_ID}/market-data/price-history",
                params={
                    "symbol": "AAPL",
                    "start_date": "2024-06-03",
                    "end_date": "2024-06-05",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["data_status"], "incomplete")
        self.assertEqual(len(body["bars"]), 2)
        self.assertIn("MARKET_DATA_COVERAGE_INCOMPLETE", body["warnings"])

    def test_price_history_accepts_national_day_of_mourning_gap(self) -> None:
        gateway = AlpacaPaperTradingGateway()
        with patch.dict(
            "os.environ",
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_API_URL": ALPACA_MARKET_DATA_API_URL_DEFAULT,
            },
        ), patch(
            "app.market_data.resolve_account_historical_bars_gateway",
            return_value=gateway,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value={
                "bars": {
                    "AAPL": [
                        {
                            "t": "2025-01-08T00:00:00Z",
                            "o": "190",
                            "h": "195",
                            "l": "188",
                            "c": "193",
                            "v": 100,
                        },
                        {
                            "t": "2025-01-10T00:00:00Z",
                            "o": "191",
                            "h": "196",
                            "l": "189",
                            "c": "194",
                            "v": 110,
                        },
                    ]
                }
            },
        ):
            response = self.client.get(
                f"/accounts/{ACCOUNT_ID}/market-data/price-history",
                params={
                    "symbol": "AAPL",
                    "start_date": "2025-01-08",
                    "end_date": "2025-01-10",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["data_status"], "fresh")
        self.assertEqual(len(body["bars"]), 2)
        self.assertEqual(body["warnings"], [])
