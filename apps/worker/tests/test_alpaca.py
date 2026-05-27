import os
import unittest
from unittest.mock import patch

from app.alpaca import StaticAlpacaHistoricalBarsGateway, load_alpaca_settings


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
