import os
import unittest
from unittest.mock import patch

from app.alpaca import (
    ALPACA_MARKET_DATA_API_URL_DEFAULT,
    ALPACA_PAPER_API_URL_DEFAULT,
    ALPACA_REAL_API_URL_DEFAULT,
    load_alpaca_settings,
)


class AlpacaSettingsTests(unittest.TestCase):
    def test_uses_doppler_secret_names(self) -> None:
        env = {
            "ALPACA_PAPER_API_KEY": "paper-key",
            "ALPACA_PAPER_API_SECRET": "paper-secret",
            "ALPACA_PAPER_API_URL": "https://paper.example.test",
            "ALPACA_REAL_API_KEY": "real-key",
            "ALPACA_REAL_API_SECRET": "real-secret",
            "ALPACA_REAL_API_URL": "https://real.example.test",
            "ALPACA_MARKET_DATA_API_URL": "https://data.example.test",
        }

        with patch.dict(os.environ, env, clear=True):
            settings = load_alpaca_settings()

        self.assertEqual(settings.paper.api_key, "paper-key")
        self.assertEqual(settings.paper.api_secret, "paper-secret")
        self.assertEqual(settings.paper.api_url, "https://paper.example.test")
        self.assertEqual(settings.real.api_key, "real-key")
        self.assertEqual(settings.real.api_secret, "real-secret")
        self.assertEqual(settings.real.api_url, "https://real.example.test")
        self.assertEqual(settings.market_data_api_url, "https://data.example.test")

    def test_uses_alpaca_default_urls(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = load_alpaca_settings()

        self.assertEqual(settings.paper.api_url, ALPACA_PAPER_API_URL_DEFAULT)
        self.assertEqual(settings.real.api_url, ALPACA_REAL_API_URL_DEFAULT)
        self.assertEqual(
            settings.market_data_api_url, ALPACA_MARKET_DATA_API_URL_DEFAULT
        )

    def test_auth_headers_match_alpaca_legacy_headers(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ):
            settings = load_alpaca_settings()

        self.assertEqual(
            settings.credentials_for("paper").auth_headers(),
            {
                "APCA-API-KEY-ID": "paper-key",
                "APCA-API-SECRET-KEY": "paper-secret",
            },
        )

