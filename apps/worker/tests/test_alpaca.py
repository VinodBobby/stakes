import os
import unittest
from unittest.mock import patch

from app.alpaca import (
    AlpacaCredentials,
    AlpacaMarketDataHistoricalBarsGateway,
    StaticAlpacaHistoricalBarsGateway,
    _market_data_json,
    default_alpaca_historical_bars_gateway,
    load_alpaca_settings,
)


class AlpacaSettingsTests(unittest.TestCase):
    def test_worker_uses_doppler_secret_names(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_REAL_API_KEY": "real-key",
                "ALPACA_REAL_API_SECRET": "real-secret",
                "ALPACA_REAL_API_URL": "https://real.example.test",
            },
            clear=True,
        ):
            settings = load_alpaca_settings()

        self.assertEqual(settings.credentials_for("real").api_key, "real-key")
        self.assertEqual(settings.credentials_for("real").api_secret, "real-secret")
        self.assertEqual(
            settings.credentials_for("real").api_url, "https://real.example.test"
        )

    def test_static_historical_bars_gateway_filters_and_returns_metadata(self) -> None:
        bars, metadata = StaticAlpacaHistoricalBarsGateway().fetch_bars(
            symbol="aapl",
            start_date="2025-01-01",
            end_date="2025-01-31",
        )

        self.assertEqual([bar.timestamp for bar in bars], ["2025-01-02T21:00:00Z"])
        self.assertEqual(metadata.endpoint, "/v2/stocks/bars")
        self.assertEqual(
            metadata.request_id,
            "alpaca-bars-paper-aapl-1day-all-20250101-20250131",
        )

    def test_default_historical_gateway_uses_provider_outside_local_mode(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "STAKES_ENVIRONMENT": "shared",
                "STAKES_DEMO_MODE": "false",
            },
            clear=True,
        ):
            self.assertIsInstance(
                default_alpaca_historical_bars_gateway(),
                AlpacaMarketDataHistoricalBarsGateway,
            )

        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "local",
                "STAKES_ENVIRONMENT": "local",
                "STAKES_DEMO_MODE": "true",
            },
            clear=True,
        ):
            self.assertIsInstance(
                default_alpaca_historical_bars_gateway(),
                StaticAlpacaHistoricalBarsGateway,
            )

    def test_provider_gateway_uses_market_data_credentials_and_normalizes_bars(
        self,
    ) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._market_data_json",
            return_value={
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-08-03T14:30:00-05:00",
                            "o": "190",
                            "h": "195",
                            "l": "188",
                            "c": "193",
                            "v": 100,
                        },
                        {
                            "t": "2026-08-04T15:30:00Z",
                            "o": "191",
                            "h": "196",
                            "l": "189",
                            "c": "194",
                            "v": 110,
                        },
                    ]
                }
            },
        ) as request:
            bars, metadata = AlpacaMarketDataHistoricalBarsGateway().fetch_bars(
                symbol="AAPL",
                start_date="2026-08-03",
                end_date="2026-08-04",
            )

        self.assertEqual(request.call_args.args[0].api_key, "market-key")
        self.assertEqual(bars[0].timestamp, "2026-08-03T19:30:00Z")
        self.assertEqual(bars[0].volume, 100)
        self.assertEqual(metadata.source, "provider")

    def test_provider_gateway_rejects_incomplete_requested_daily_range(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._market_data_json",
            return_value={
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-01-01T15:30:00Z",
                            "o": "190",
                            "h": "195",
                            "l": "188",
                            "c": "193",
                            "v": 100,
                        },
                        {
                            "t": "2026-01-05T15:30:00Z",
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
            with self.assertRaisesRegex(
                ValueError, "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE"
            ):
                AlpacaMarketDataHistoricalBarsGateway().fetch_bars(
                    symbol="AAPL",
                    start_date="2026-01-01",
                    end_date="2026-01-05",
                )

    def test_market_data_rejects_malformed_json_with_actionable_code(self) -> None:
        class MalformedResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, *_args):
                return b"{"

        credentials = AlpacaCredentials(
            api_key="market-key",
            api_secret="market-secret",
            api_url="https://data.alpaca.markets",
        )
        with patch("app.alpaca.urlopen", return_value=MalformedResponse()):
            with self.assertRaisesRegex(
                ValueError, "ALPACA_MARKET_DATA_RESPONSE_INVALID"
            ):
                _market_data_json(credentials, query={"symbols": "AAPL"})

    def test_provider_gateway_rejects_missing_requested_hourly_date(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._market_data_json",
            return_value={
                "bars": {
                    "AAPL": [
                        {
                            "t": f"2026-08-03T{hour:02d}:30:00Z",
                            "o": "190",
                            "h": "195",
                            "l": "188",
                            "c": "193",
                            "v": 100,
                        }
                        for hour in range(14, 20)
                    ]
                }
            },
        ):
            with self.assertRaisesRegex(
                ValueError, "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE"
            ):
                AlpacaMarketDataHistoricalBarsGateway().fetch_bars(
                    symbol="AAPL",
                    start_date="2026-08-03",
                    end_date="2026-08-04",
                    timeframe="1Hour",
                )

    def test_provider_gateway_accepts_us_market_holiday_gap(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._market_data_json",
            return_value={
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-07-02T14:30:00Z",
                            "o": "190",
                            "h": "195",
                            "l": "188",
                            "c": "193",
                            "v": 100,
                        },
                        {
                            "t": "2026-07-06T14:30:00Z",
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
            bars, _metadata = AlpacaMarketDataHistoricalBarsGateway().fetch_bars(
                symbol="AAPL",
                start_date="2026-07-02",
                end_date="2026-07-06",
            )

        self.assertEqual(len(bars), 2)

    def test_provider_gateway_rejects_endpoint_userinfo(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_API_URL": (
                    "https://user:secret@data.alpaca.markets"
                ),
            },
            clear=True,
        ):
            with self.assertRaisesRegex(
                ValueError, "ALPACA_MARKET_DATA_ENDPOINT_INVALID"
            ):
                AlpacaMarketDataHistoricalBarsGateway().fetch_bars(
                    symbol="AAPL",
                    start_date="2026-08-03",
                    end_date="2026-08-04",
                )
