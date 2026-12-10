import json
import os
import unittest
from datetime import date
from unittest.mock import patch

from app.alpaca import (
    ALPACA_MARKET_DATA_API_URL_DEFAULT,
    ALPACA_PAPER_API_URL_DEFAULT,
    ALPACA_REAL_API_URL_DEFAULT,
    AlpacaAssetRecord,
    AlpacaBarRecord,
    AlpacaPaperTradingGateway,
    AlpacaRequestError,
    StaticAlpacaAssetGateway,
    StaticAlpacaHistoricalBarsGateway,
    default_alpaca_historical_bars_gateway,
    historical_bars_have_complete_coverage,
    load_alpaca_settings,
    validate_alpaca_account_credentials,
    validate_alpaca_assets,
)
from app.main import app
from fastapi import HTTPException
from fastapi.testclient import TestClient


class _MockAlpacaResponse:
    def __init__(self, payload: dict | list) -> None:
        self.payload = payload

    def __enter__(self) -> "_MockAlpacaResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class AlpacaSettingsTests(unittest.TestCase):
    def test_uses_doppler_secret_names(self) -> None:
        env = {
            "ALPACA_PAPER_API_KEY": "paper-key",
            "ALPACA_PAPER_API_SECRET": "paper-secret",
            "ALPACA_PAPER_API_URL": "https://paper.example.test",
            "ALPACA_REAL_API_KEY": "real-key",
            "ALPACA_REAL_API_SECRET": "real-secret",
            "ALPACA_REAL_API_URL": "https://real.example.test",
            "ALPACA_MARKET_DATA_API_KEY": "market-key",
            "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            "ALPACA_MARKET_DATA_API_URL": "https://data.alpaca.markets",
        }

        with patch.dict(os.environ, env, clear=True):
            settings = load_alpaca_settings()

        self.assertEqual(settings.paper.api_key, "paper-key")
        self.assertEqual(settings.paper.api_secret, "paper-secret")
        self.assertEqual(settings.paper.api_url, "https://paper.example.test")
        self.assertEqual(settings.real.api_key, "real-key")
        self.assertEqual(settings.real.api_secret, "real-secret")
        self.assertEqual(settings.real.api_url, "https://real.example.test")
        self.assertEqual(settings.market_data.api_key, "market-key")
        self.assertEqual(settings.market_data.api_secret, "market-secret")
        self.assertEqual(settings.market_data_api_url, "https://data.alpaca.markets")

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

    def test_historical_gateway_uses_static_data_only_in_local_mode(self) -> None:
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

        with patch.dict(
            os.environ,
            {"STAKES_AUTH_MODE": "supabase"},
            clear=True,
        ):
            gateway = default_alpaca_historical_bars_gateway()

        self.assertIsInstance(gateway, AlpacaPaperTradingGateway)

        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "STAKES_ENVIRONMENT": "shared",
                "STAKES_DEMO_MODE": "true",
                "ALPACA_USE_STATIC_DATA": "true",
            },
            clear=True,
        ):
            self.assertIsInstance(
                default_alpaca_historical_bars_gateway(),
                AlpacaPaperTradingGateway,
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

    def test_live_gateway_fetches_paper_account_and_positions(self) -> None:
        responses = [
            _MockAlpacaResponse(
                {
                    "id": "alpaca-paper-account",
                    "currency": "USD",
                    "equity": "100000.50",
                    "cash": "25000.25",
                    "buying_power": "50000.50",
                    "status": "ACTIVE",
                }
            ),
            _MockAlpacaResponse(
                [
                    {
                        "symbol": "SPY",
                        "qty": "10",
                        "market_value": "5000.25",
                        "avg_entry_price": "500.025",
                    }
                ]
            ),
            _MockAlpacaResponse(
                [
                    {
                        "id": "alpaca-order-001",
                        "client_order_id": "client-order-001",
                        "symbol": "SPY",
                        "side": "buy",
                        "notional": "2500",
                        "qty": "5",
                        "filled_qty": "5",
                        "filled_avg_price": "500",
                        "status": "filled",
                        "submitted_at": "2026-08-18T15:00:00Z",
                        "filled_at": "2026-08-18T15:00:02Z",
                    }
                ]
            ),
        ]
        requests = []

        def fake_urlopen(request, timeout=10):  # type: ignore[no-untyped-def]
            requests.append(request)
            return responses.pop(0)

        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
                "ALPACA_PAPER_API_URL": "https://paper.example.test",
            },
            clear=True,
        ), patch("app.alpaca.urlopen", side_effect=fake_urlopen):
            gateway = AlpacaPaperTradingGateway()
            account, account_metadata = gateway.fetch_account("cfa-paper-lab")
            positions, positions_metadata = gateway.fetch_positions("cfa-paper-lab")
            orders, orders_metadata = gateway.fetch_orders("cfa-paper-lab")

        self.assertEqual(requests[0].full_url, "https://paper.example.test/v2/account")
        self.assertEqual(
            requests[0].headers["Apca-api-key-id"],
            "paper-key",
        )
        self.assertEqual(account.account_id, "alpaca-paper-account")
        self.assertEqual(account.equity, 100000.50)
        self.assertEqual(account.cash, 25000.25)
        self.assertEqual(account_metadata.endpoint, "/v2/account")
        self.assertEqual(
            requests[1].full_url,
            "https://paper.example.test/v2/positions",
        )
        self.assertEqual(positions[0].symbol, "SPY")
        self.assertEqual(positions[0].quantity, 10)
        self.assertEqual(positions_metadata.endpoint, "/v2/positions")
        self.assertEqual(
            requests[2].full_url,
            "https://paper.example.test/v2/orders?status=all&limit=500&direction=desc",
        )
        self.assertEqual(orders[0].provider_order_id, "alpaca-order-001")
        self.assertEqual(orders[0].filled_quantity, 5)
        self.assertEqual(orders[0].provider_status, "filled")
        self.assertEqual(orders_metadata.endpoint, "/v2/orders")

    def test_live_gateway_paginates_order_pages(self) -> None:
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(query)
            if len(requests) == 1:
                return [
                    {
                        "id": f"order-page-1-{index}",
                        "symbol": "SPY",
                        "side": "buy",
                        "status": "accepted",
                        "submitted_at": "2026-08-18T15:00:00Z",
                    }
                    for index in range(500)
                ]
            return [
                {
                    "id": "order-page-2",
                    "symbol": "QQQ",
                    "side": "sell",
                    "status": "filled",
                    "submitted_at": "2026-08-18T15:01:00Z",
                }
            ]

        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            orders, _metadata = AlpacaPaperTradingGateway().fetch_orders(
                "cfa-paper-lab"
            )

        self.assertEqual(len(orders), 501)
        self.assertEqual(orders[0].provider_order_id, "order-page-1-0")
        self.assertEqual(orders[-1].provider_order_id, "order-page-2")
        self.assertEqual(requests[1]["before_order_id"], "order-page-1-499")

    def test_live_gateway_normalizes_account_activity_evidence(self) -> None:
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(query)
            return [
                {
                    "activity_type": "FILL",
                    "id": "fill-001",
                    "qty": "2",
                    "price": "50.25",
                    "side": "buy",
                    "symbol": "aapl",
                    "transaction_time": "2026-08-20T14:01:00Z",
                    "order_id": "provider-order-001",
                },
                {
                    "activity_type": "FEE",
                    "id": "fee-001",
                    "date": "2026-08-20",
                    "net_amount": "-1.25",
                },
                {
                    "activity_type": "CSD",
                    "id": "cash-001",
                    "date": "2026-08-20",
                    "net_amount": "100.00",
                },
                {
                    "activity_type": "JNLC",
                    "id": "20260820120000000::journal-001",
                    "date": "2026-08-20",
                    "net_amount": "250.00",
                },
                {
                    "activity_type": "MEM",
                    "id": "mem-001",
                    "date": "2026-08-20",
                    "net_amount": "-35.50",
                },
            ]

        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            activities, metadata = AlpacaPaperTradingGateway().fetch_activities(
                "cfa-paper-lab",
                after="2026-08-19T14:00:00Z",
                until="2026-08-21T14:00:00Z",
            )

        self.assertEqual(
            requests,
            [
                {
                    "direction": "asc",
                    "page_size": "100",
                    "after": "2026-08-19T14:00:00Z",
                    "until": "2026-08-21T14:00:00Z",
                }
            ],
        )
        self.assertEqual(metadata.endpoint, "/v2/account/activities")
        self.assertEqual(activities[0].evidence_type, "fill")
        self.assertEqual(activities[0].symbol, "AAPL")
        self.assertEqual(activities[0].amount, -100.5)
        self.assertEqual(activities[0].order_id, "provider-order-001")
        self.assertIsNone(activities[0].provider_created_at)
        self.assertEqual(activities[1].evidence_type, "fee")
        self.assertEqual(activities[1].amount, 1.25)
        self.assertEqual(activities[2].evidence_type, "cash_flow")
        self.assertEqual(activities[2].source_timestamp, "2026-08-20T00:00:00Z")
        self.assertEqual(activities[3].evidence_type, "cash_flow")
        self.assertEqual(activities[3].amount, 250)
        self.assertEqual(
            activities[3].provider_created_at,
            "2026-08-20T12:00:00Z",
        )
        self.assertEqual(activities[4].evidence_type, "cash_flow")
        self.assertEqual(activities[4].amount, -35.5)

    def test_live_gateway_paginates_account_activity_pages(self) -> None:
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(query)
            if len(requests) == 1:
                return [
                    {
                        "activity_type": "FILL",
                        "id": f"activity-{index}",
                        "qty": "1",
                        "price": "10",
                        "side": "buy",
                        "symbol": "SPY",
                        "transaction_time": "2026-08-20T14:01:00Z",
                        "order_id": f"order-{index}",
                    }
                    for index in range(100)
                ]
            return [
                {
                    "activity_type": "DIV",
                    "id": "activity-100",
                    "date": "2026-08-20",
                    "net_amount": "2.50",
                    "symbol": "SPY",
                }
            ]

        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            activities, _metadata = AlpacaPaperTradingGateway().fetch_activities(
                "cfa-paper-lab"
            )

        self.assertEqual(len(activities), 101)
        self.assertEqual(requests[1]["page_token"], "activity-99")
        self.assertEqual(activities[-1].evidence_type, "other_adjustment")

    def test_live_gateway_rejects_malformed_order_record(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value=[
                {
                    "symbol": "SPY",
                    "side": "buy",
                    "status": "accepted",
                    "submitted_at": "2026-08-18T15:00:00Z",
                }
            ],
        ):
            with self.assertRaises(HTTPException) as context:
                AlpacaPaperTradingGateway().fetch_orders("cfa-paper-lab")

        self.assertEqual(context.exception.status_code, 502)
        self.assertEqual(
            context.exception.detail["code"],
            "ALPACA_ORDER_RECORD_INVALID",
        )

    def test_live_gateway_rejects_non_rfc3339_order_timestamp(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value=[
                {
                    "id": "order-invalid-time",
                    "symbol": "SPY",
                    "side": "buy",
                    "status": "accepted",
                    "submitted_at": "2026-08-18 15:00:00",
                }
            ],
        ):
            with self.assertRaises(HTTPException) as context:
                AlpacaPaperTradingGateway().fetch_orders("cfa-paper-lab")

        self.assertEqual(context.exception.status_code, 502)
        self.assertEqual(context.exception.detail["field"], "submitted_at")

    def test_live_gateway_fetches_symbol_specific_price_history(self) -> None:
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(
                {
                    "api_url": credentials.api_url,
                    "method": method,
                    "path": path,
                    "body": body,
                    "query": query,
                }
            )
            return {
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-08-03T00:00:00Z",
                            "o": "190.00",
                            "h": "195.00",
                            "l": "188.00",
                            "c": "193.00",
                            "v": 1000,
                        },
                        {
                            "t": "2026-08-04T00:00:00Z",
                            "o": "191.00",
                            "h": "196.00",
                            "l": "189.00",
                            "c": "194.00",
                            "v": 1100,
                        },
                    ]
                }
            }

        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_API_URL": "https://data.alpaca.markets",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            bars, metadata = AlpacaPaperTradingGateway().fetch_bars(
                symbol="aapl",
                start_date="2026-08-03",
                end_date="2026-08-04",
            )

        self.assertEqual(requests[0]["api_url"], "https://data.alpaca.markets")
        self.assertEqual(requests[0]["method"], "GET")
        self.assertEqual(requests[0]["path"], "/v2/stocks/bars")
        self.assertEqual(
            requests[0]["query"],
            {
                "symbols": "AAPL",
                "start": "2026-08-03T00:00:00Z",
                "end": "2026-08-04T23:59:59Z",
                "timeframe": "1Day",
                "adjustment": "all",
                "feed": "iex",
                "limit": "1000",
                "sort": "asc",
            },
        )
        self.assertEqual(bars[0].symbol, "AAPL")
        self.assertEqual(bars[0].open, 190)
        self.assertEqual(bars[0].high, 195)
        self.assertEqual(bars[0].low, 188)
        self.assertEqual(bars[0].close, 193)
        self.assertEqual(bars[0].volume, 1000)
        self.assertEqual(metadata.endpoint, "/v2/stocks/bars")
        self.assertEqual(metadata.source, "provider")

    def test_live_gateway_fetches_latest_quote(self) -> None:
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(
                {
                    "api_url": credentials.api_url,
                    "method": method,
                    "path": path,
                    "body": body,
                    "query": query,
                }
            )
            return {
                "quotes": {
                    "AAPL": {
                        "bp": "193.10",
                        "ap": "193.20",
                        "t": "2026-08-13T15:59:59Z",
                    }
                }
            }

        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_API_URL": "https://data.alpaca.markets",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            quote, metadata = AlpacaPaperTradingGateway().fetch_latest_quote("aapl")

        self.assertEqual(
            requests[0],
            {
                "api_url": "https://data.alpaca.markets",
                "method": "GET",
                "path": "/v2/stocks/quotes/latest",
                "body": None,
                "query": {"symbols": "AAPL", "feed": "iex"},
            },
        )
        self.assertEqual(quote.symbol, "AAPL")
        self.assertEqual(quote.bid_price, 193.10)
        self.assertEqual(quote.ask_price, 193.20)
        self.assertEqual(quote.timestamp, "2026-08-13T15:59:59Z")
        self.assertEqual(metadata.endpoint, "/v2/stocks/quotes/latest")

    def test_live_gateway_normalizes_and_paginates_historical_bars(self) -> None:
        requests = []
        responses = [
            {
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-08-04T09:30:00-05:00",
                            "o": "191",
                            "h": "194",
                            "l": "190",
                            "c": "193",
                            "v": 120,
                        }
                    ]
                },
                "next_page_token": "next-page",
            },
            {
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-08-03T14:30:00Z",
                            "o": "189",
                            "h": "192",
                            "l": "188",
                            "c": "190",
                            "v": 100,
                        }
                    ]
                }
            },
        ]

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(query)
            return responses.pop(0)

        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            bars, _metadata = AlpacaPaperTradingGateway().fetch_bars(
                symbol="AAPL",
                start_date="2026-08-03",
                end_date="2026-08-04",
            )

        self.assertEqual(
            [bar.timestamp for bar in bars],
            ["2026-08-03T14:30:00Z", "2026-08-04T14:30:00Z"],
        )
        self.assertEqual([bar.volume for bar in bars], [100, 120])
        self.assertEqual(requests[1]["page_token"], "next-page")

    def test_live_gateway_rejects_sparse_hourly_coverage(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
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
                        for hour in (14, 15)
                    ]
                }
            },
        ):
            with self.assertRaises(HTTPException) as context:
                AlpacaPaperTradingGateway().fetch_bars(
                    symbol="AAPL",
                    start_date="2026-08-03",
                    end_date="2026-08-03",
                    timeframe="1Hour",
                )

        self.assertEqual(
            context.exception.detail["code"],
            "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE",
        )
        self.assertEqual(
            context.exception.detail["request_id"],
            "alpaca-bars-paper-aapl-1hour-all-20260803-20260803",
        )

    def test_live_gateway_rejects_missing_requested_hourly_date(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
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
            with self.assertRaises(HTTPException) as context:
                AlpacaPaperTradingGateway().fetch_bars(
                    symbol="AAPL",
                    start_date="2026-08-03",
                    end_date="2026-08-04",
                    timeframe="1Hour",
                )

        self.assertEqual(
            context.exception.detail["code"],
            "ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE",
        )
        self.assertEqual(
            context.exception.detail["request_id"],
            "alpaca-bars-paper-aapl-1hour-all-20260803-20260804",
        )

    def test_live_gateway_accepts_us_market_holiday_gap(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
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
            bars, _metadata = AlpacaPaperTradingGateway().fetch_bars(
                symbol="AAPL",
                start_date="2026-07-02",
                end_date="2026-07-06",
            )

        self.assertEqual(len(bars), 2)

    def test_daily_coverage_requires_year_end_before_saturday_new_year(self) -> None:
        bars = [
            AlpacaBarRecord("QQQ", f"{session}T05:00:00Z", close=400)
            for session in ("2021-12-30", "2021-12-31", "2022-01-03")
        ]
        for candidate, complete in ((bars, True), ([bars[0], bars[2]], False)):
            with self.subTest(complete=complete):
                self.assertEqual(
                    historical_bars_have_complete_coverage(
                        candidate,
                        symbol="QQQ",
                        timeframe="1Day",
                        start=date(2021, 12, 30),
                        end=date(2022, 1, 3),
                    ),
                    complete,
                )

    def test_live_gateway_accepts_national_day_of_mourning_gap(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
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
            bars, _metadata = AlpacaPaperTradingGateway().fetch_bars(
                symbol="AAPL",
                start_date="2025-01-08",
                end_date="2025-01-10",
            )

        self.assertEqual(
            [bar.timestamp[:10] for bar in bars],
            ["2025-01-08", "2025-01-10"],
        )

    def test_live_gateway_rejects_incomplete_historical_bar(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value={
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-08-01T00:00:00Z",
                            "o": "190",
                            "h": "195",
                            "l": "188",
                            "c": "193",
                        }
                    ]
                }
            },
        ):
            with self.assertRaises(HTTPException) as context:
                AlpacaPaperTradingGateway().fetch_bars(
                    symbol="AAPL",
                    start_date="2026-08-01",
                    end_date="2026-08-01",
                )

        self.assertEqual(
            context.exception.detail["code"],
            "ALPACA_BAR_VOLUME_INVALID",
        )

    def test_rejects_unallowlisted_market_data_endpoint_before_request(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_API_URL": "https://data.example.test",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json") as request:
            with self.assertRaises(HTTPException) as context:
                AlpacaPaperTradingGateway().fetch_latest_quote("aapl")

        self.assertEqual(
            context.exception.detail,
            {"code": "ALPACA_MARKET_DATA_ENDPOINT_INVALID"},
        )
        request.assert_not_called()

    def test_validates_supplied_alpaca_account_credentials(self) -> None:
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(
                {
                    "api_key": credentials.api_key,
                    "api_secret": credentials.api_secret,
                    "api_url": credentials.api_url,
                    "method": method,
                    "path": path,
                    "body": body,
                    "query": query,
                }
            )
            return {
                "id": "alpaca-paper-account",
                "currency": "USD",
                "equity": "100000.50",
                "cash": "25000.25",
                "buying_power": "50000.50",
                "status": "ACTIVE",
            }

        with patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            account, metadata = validate_alpaca_account_credentials(
                api_key="user-paper-key",
                api_secret="user-paper-secret",
                environment="paper",
            )

        self.assertEqual(requests[0]["api_key"], "user-paper-key")
        self.assertEqual(requests[0]["api_secret"], "user-paper-secret")
        self.assertEqual(requests[0]["path"], "/v2/account")
        self.assertEqual(account.account_id, "alpaca-paper-account")
        self.assertEqual(metadata.endpoint, "/v2/account")
        self.assertFalse(metadata.raw_payload_stored)

    def test_validates_live_credentials_with_live_evidence_and_request_id(self) -> None:
        requests = []

        def fake_urlopen(request, *, timeout):
            requests.append((request, timeout))
            return _MockAlpacaResponse(
                {
                    "id": "alpaca-live-account",
                    "currency": "USD",
                    "equity": "100000.50",
                    "cash": "25000.25",
                    "buying_power": "50000.50",
                    "status": "ACTIVE",
                }
            )

        with patch("app.alpaca.urlopen", side_effect=fake_urlopen):
            account, metadata = validate_alpaca_account_credentials(
                api_key="user-live-key",
                api_secret="user-live-secret",
                environment="live",
            )

        request, timeout = requests[0]
        self.assertEqual(
            request.full_url,
            f"{ALPACA_REAL_API_URL_DEFAULT}/v2/account",
        )
        self.assertEqual(request.get_header("X-request-id"), metadata.request_id)
        self.assertEqual(metadata.provider_environment, "real")
        self.assertEqual(account.account_id, "alpaca-live-account")
        self.assertEqual(timeout, 10.0)

    def test_rejects_alpaca_account_without_provider_account_id(self) -> None:
        with patch("app.alpaca._alpaca_http_json", return_value={}):
            with self.assertRaises(AlpacaRequestError) as context:
                validate_alpaca_account_credentials(
                    api_key="user-paper-key",
                    api_secret="user-paper-secret",
                    environment="paper",
                )

        self.assertEqual(context.exception.detail, "ALPACA_ACCOUNT_ID_MISSING")

    def test_rejects_malformed_alpaca_account_number_with_request_metadata(
        self,
    ) -> None:
        with patch(
            "app.alpaca._alpaca_http_json",
            return_value={"id": "alpaca-account", "equity": "not-a-number"},
        ):
            with self.assertRaises(AlpacaRequestError) as context:
                validate_alpaca_account_credentials(
                    api_key="user-paper-key",
                    api_secret="user-paper-secret",
                    environment="paper",
                )

        self.assertEqual(context.exception.detail, "ALPACA_ACCOUNT_RESPONSE_INVALID")
        self.assertEqual(
            context.exception.request_id,
            "alpaca-account-paper-credential-validation",
        )
        self.assertEqual(
            context.exception.request_metadata.request_id,
            "alpaca-account-paper-credential-validation",
        )

    def test_live_gateway_submits_paper_market_notional_order(self) -> None:
        responses = [
            _MockAlpacaResponse(
                {
                    "id": "alpaca-order-id",
                    "client_order_id": "co-test",
                    "symbol": "AAPL",
                    "side": "buy",
                    "notional": "1000",
                    "qty": None,
                    "filled_qty": "0",
                    "filled_avg_price": None,
                    "status": "accepted",
                    "submitted_at": "2026-05-17T15:00:00Z",
                    "filled_at": None,
                }
            )
        ]
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append(
                {
                    "api_url": credentials.api_url,
                    "method": method,
                    "path": path,
                    "body": body,
                    "query": query,
                }
            )
            if method == "GET":
                from app.alpaca import AlpacaRequestError

                raise AlpacaRequestError(
                    status_code=502,
                    detail="ALPACA_REQUEST_FAILED",
                    provider_status_code=404,
                )
            return json.loads(responses.pop(0).read().decode("utf-8"))

        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
                "ALPACA_PAPER_API_URL": "https://paper.example.test",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            record, metadata = AlpacaPaperTradingGateway().submit_order(
                client_order_id="co-test",
                symbol="aapl",
                side="buy",
                notional=1000,
            )

        self.assertEqual(requests[0]["method"], "GET")
        self.assertEqual(
            requests[0]["path"],
            "/v2/orders/by_client_order_id/co-test",
        )
        self.assertEqual(requests[1]["method"], "POST")
        self.assertEqual(requests[1]["path"], "/v2/orders")
        self.assertEqual(
            requests[1]["body"],
            {
                "symbol": "AAPL",
                "notional": "1000",
                "side": "buy",
                "type": "market",
                "time_in_force": "day",
                "client_order_id": "co-test",
            },
        )
        self.assertEqual(record.provider_order_id, "alpaca-order-id")
        self.assertEqual(record.status, "accepted")
        self.assertEqual(metadata.endpoint, "/v2/orders")

    def test_live_gateway_fails_closed_on_ambiguous_order_lookup(self) -> None:
        requests = []

        def fake_request_json(credentials, *, method, path, body=None, query=None):
            requests.append({"method": method, "path": path})
            return []

        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            with self.assertRaises(HTTPException) as error:
                AlpacaPaperTradingGateway().submit_order(
                    client_order_id="co-ambiguous",
                    symbol="AAPL",
                    side="buy",
                    notional=1000,
                )

        self.assertEqual(
            requests,
            [{
                "method": "GET",
                "path": "/v2/orders/by_client_order_id/co-ambiguous",
            }],
        )
        self.assertEqual(error.exception.detail["code"], "ALPACA_ORDER_LOOKUP_INVALID")
        self.assertEqual(
            error.exception.detail["request_id"],
            "alpaca-orders-fetch-paper-co-ambiguous",
        )

    def test_live_gateway_includes_request_id_for_malformed_account_response(
        self,
    ) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", return_value=[]):
            with self.assertRaises(HTTPException) as error:
                AlpacaPaperTradingGateway().fetch_account("cfa-paper-lab")

        self.assertEqual(error.exception.detail["code"], "ALPACA_RESPONSE_INVALID")
        self.assertEqual(
            error.exception.detail["request_id"],
            "alpaca-account-paper-cfa-paper-lab",
        )

    def test_live_gateway_rejects_malformed_account_number_with_request_id(
        self,
    ) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value={"id": "alpaca-account", "equity": "not-a-number"},
        ):
            with self.assertRaises(HTTPException) as error:
                AlpacaPaperTradingGateway().fetch_account("cfa-paper-lab")

        self.assertEqual(
            error.exception.detail["code"],
            "ALPACA_ACCOUNT_RESPONSE_INVALID",
        )
        self.assertEqual(
            error.exception.detail["request_id"],
            "alpaca-account-paper-cfa-paper-lab",
        )

    def test_live_gateway_rejects_malformed_position_number_with_request_id(
        self,
    ) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_PAPER_API_KEY": "paper-key",
                "ALPACA_PAPER_API_SECRET": "paper-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value=[
                {
                    "symbol": "AAPL",
                    "qty": "not-a-number",
                    "market_value": "100",
                }
            ],
        ):
            with self.assertRaises(HTTPException) as error:
                AlpacaPaperTradingGateway().fetch_positions("cfa-paper-lab")

        self.assertEqual(
            error.exception.detail["code"],
            "ALPACA_POSITION_RECORD_INVALID",
        )
        self.assertEqual(
            error.exception.detail["request_id"],
            "alpaca-positions-paper-cfa-paper-lab",
        )

    def test_live_gateway_rejects_malformed_quote_number_with_request_id(
        self,
    ) -> None:
        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
            return_value={
                "quotes": {
                    "AAPL": {
                        "bp": "not-a-number",
                        "ap": "193.20",
                    }
                }
            },
        ):
            with self.assertRaises(HTTPException) as error:
                AlpacaPaperTradingGateway().fetch_latest_quote("aapl")

        self.assertEqual(
            error.exception.detail["code"],
            "ALPACA_QUOTE_RESPONSE_INVALID",
        )
        self.assertEqual(
            error.exception.detail["request_id"],
            "alpaca-quote-paper-aapl",
        )

    def test_live_gateway_recovers_existing_order_after_duplicate_submit(self) -> None:
        existing_payload = {
            "id": "alpaca-order-id",
            "client_order_id": "co-race",
            "symbol": "AAPL",
            "side": "buy",
            "notional": "1000",
            "qty": None,
            "filled_qty": "0",
            "filled_avg_price": None,
            "status": "accepted",
            "submitted_at": "2026-05-17T15:00:00Z",
            "filled_at": None,
        }

        for duplicate_status_code in (409, 422):
            requests = []

            def fake_request_json(
                credentials,
                *,
                method,
                path,
                body=None,
                query=None,
                _requests=requests,
                _duplicate_status_code=duplicate_status_code,
            ):
                _requests.append({"method": method, "path": path, "body": body})
                if method == "GET" and len(_requests) == 1:
                    raise AlpacaRequestError(
                        status_code=502,
                        detail="ALPACA_REQUEST_FAILED",
                        provider_status_code=404,
                    )
                if method == "POST":
                    raise AlpacaRequestError(
                        status_code=502,
                        detail="ALPACA_REQUEST_FAILED",
                        provider_status_code=_duplicate_status_code,
                    )
                return existing_payload

            with self.subTest(provider_status_code=duplicate_status_code):
                with patch.dict(
                    os.environ,
                    {
                        "ALPACA_PAPER_API_KEY": "paper-key",
                        "ALPACA_PAPER_API_SECRET": "paper-secret",
                        "ALPACA_PAPER_API_URL": "https://paper.example.test",
                    },
                    clear=True,
                ), patch(
                    "app.alpaca._alpaca_http_json",
                    side_effect=fake_request_json,
                ):
                    record, metadata = AlpacaPaperTradingGateway().submit_order(
                        client_order_id="co-race",
                        symbol="AAPL",
                        side="buy",
                        notional=1000,
                    )

                self.assertEqual(
                    [request["method"] for request in requests],
                    ["GET", "POST", "GET"],
                )
                self.assertEqual(record.provider_order_id, "alpaca-order-id")
                self.assertEqual(
                    metadata.endpoint,
                    "/v2/orders/by_client_order_id/co-race",
                )

    def test_validate_alpaca_assets_endpoint(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/alpaca/assets/validate",
            json={"symbols": ["aapl", "msft"]},
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([asset["symbol"] for asset in body], ["AAPL", "MSFT"])
        self.assertEqual(body[0]["request_metadata"]["raw_payload_stored"], False)

    def test_validate_alpaca_assets_endpoint_limits_to_two_symbols(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/alpaca/assets/validate",
            json={"symbols": ["AAPL", "MSFT", "SPY"]},
        )

        self.assertEqual(response.status_code, 422)
