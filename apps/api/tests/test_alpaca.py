import os
import unittest
from unittest.mock import patch

from app.alpaca import (
    ALPACA_MARKET_DATA_API_URL_DEFAULT,
    ALPACA_PAPER_API_URL_DEFAULT,
    ALPACA_REAL_API_URL_DEFAULT,
    AlpacaAssetRecord,
    StaticAlpacaAssetGateway,
    load_alpaca_settings,
    validate_alpaca_assets,
)
from app.main import app
from fastapi.testclient import TestClient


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

    def test_static_gateway_normalizes_validated_asset_metadata(self) -> None:
        validation = validate_alpaca_assets(["aapl"])[0]

        self.assertEqual(validation.provider, "ALPACA")
        self.assertEqual(validation.symbol, "AAPL")
        self.assertEqual(validation.provider_asset_id, "alpaca-aapl")
        self.assertEqual(validation.name, "Apple Inc.")
        self.assertEqual(validation.exchange, "NASDAQ")
        self.assertEqual(validation.status, "validated")
        self.assertTrue(validation.tradable)
        self.assertTrue(validation.fractional_tradable)
        self.assertEqual(validation.request_metadata.endpoint, "/v2/assets/AAPL")
        self.assertFalse(validation.request_metadata.raw_payload_stored)
        self.assertEqual(validation.warnings, [])

    def test_static_gateway_returns_unsupported_without_raw_payload(self) -> None:
        validation = validate_alpaca_assets(["ZZZZZ"])[0]

        self.assertEqual(validation.symbol, "ZZZZZ")
        self.assertIsNone(validation.provider_asset_id)
        self.assertEqual(validation.status, "unsupported")
        self.assertFalse(validation.tradable)
        self.assertEqual(validation.warnings, ["ALPACA_ASSET_NOT_FOUND"])
        self.assertFalse(validation.request_metadata.raw_payload_stored)
        self.assertNotIn("secret", validation.model_dump_json().lower())

    def test_gateway_uses_test_double_asset_records(self) -> None:
        gateway = StaticAlpacaAssetGateway(
            {
                "TEST": AlpacaAssetRecord(
                    provider_asset_id="alpaca-test",
                    symbol="TEST",
                    name="Test Equity",
                    asset_class="us_equity",
                    exchange="NYSE",
                    active=True,
                    tradable=False,
                    fractional_tradable=False,
                    marginable=False,
                    shortable=False,
                    easy_to_borrow=False,
                )
            }
        )

        validation = validate_alpaca_assets(["test"], gateway=gateway)[0]

        self.assertEqual(validation.symbol, "TEST")
        self.assertEqual(validation.exchange, "NYSE")
        self.assertEqual(validation.status, "unsupported")
        self.assertEqual(validation.warnings, ["ALPACA_ASSET_NOT_TRADABLE"])

    def test_validate_alpaca_assets_endpoint(self) -> None:
        client = TestClient(app)

        response = client.post(
            "/accounts/platform-account-id/alpaca/assets/validate",
            json={"symbols": ["aapl", "msft"]},
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([asset["symbol"] for asset in body], ["AAPL", "MSFT"])
        self.assertEqual(body[0]["request_metadata"]["raw_payload_stored"], False)

    def test_validate_alpaca_assets_endpoint_limits_to_two_symbols(self) -> None:
        client = TestClient(app)

        response = client.post(
            "/accounts/platform-account-id/alpaca/assets/validate",
            json={"symbols": ["AAPL", "MSFT", "SPY"]},
        )

        self.assertEqual(response.status_code, 422)
