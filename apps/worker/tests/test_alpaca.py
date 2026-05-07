import os
import unittest
from unittest.mock import patch

from app.alpaca import load_alpaca_settings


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

