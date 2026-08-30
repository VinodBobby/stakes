import base64
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
from app.config import settings
from app.main import app
from app.schemas import (
    BrokerCredentialResponse,
    SchwabDiscoveredAccountResponse,
    SchwabOAuthStartRequest,
    UserProfileResponse,
)
from app.schwab import (
    SchwabMarketDataGateway,
    SchwabOAuthTokens,
    SchwabPortfolioGateway,
    SchwabTradingGateway,
    build_schwab_oauth_start,
    exchange_schwab_authorization_code,
    fetch_schwab_account_numbers,
    refresh_schwab_access_token,
    verify_schwab_oauth_state,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
PROFILE = UserProfileResponse(
    user_id="usr-admin",
    email="admin@stakes.example.com",
    display_name="Admin Operator",
    profile_type="admin",
    status="active",
    assigned_platform_account_id=None,
    accessible_platform_account_ids=[ACCOUNT_ID],
    allowed_actions=[],
    restricted_actions=[],
    last_login_at="2026-05-27T04:00:00Z",
)


def credential_row(
    *,
    provider_account_id: str = "hash-ira",
) -> BrokerCredentialResponse:
    return BrokerCredentialResponse(
        id="11111111-1111-1111-1111-111111111111",
        connected_broker_account_id="22222222-2222-2222-2222-222222222222",
        platform_account_id=ACCOUNT_ID,
        provider="schwab",
        environment="live",
        credential_source="user_supplied",
        secret_last4="7890",
        provider_account_id=provider_account_id,
        status="pending_validation",
        is_default=True,
        last_validated_at=None,
        last_used_at=None,
        created_at="2026-05-27T04:00:00Z",
    )


class SchwabOAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_local_auth_token = settings.local_auth_token
        self.original_state_secret = settings.broker_oauth_state_secret
        self.original_authorize_url = settings.schwab_oauth_authorize_url
        self.original_token_url = settings.schwab_oauth_token_url
        self.original_trader_api_url = settings.schwab_trader_api_url
        self.original_market_data_api_url = settings.schwab_market_data_api_url
        self.original_exchange_ttl = settings.schwab_oauth_exchange_ttl_seconds
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"
        settings.broker_oauth_state_secret = "test-oauth-state-secret"
        settings.schwab_oauth_authorize_url = (
            "https://api.schwabapi.com/v1/oauth/authorize"
        )
        settings.schwab_oauth_token_url = "https://api.schwabapi.com/v1/oauth/token"
        settings.schwab_trader_api_url = "https://api.schwabapi.com/trader/v1"
        settings.schwab_market_data_api_url = "https://api.schwabapi.com/marketdata/v1"
        settings.schwab_oauth_exchange_ttl_seconds = 600

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.broker_oauth_state_secret = self.original_state_secret
        settings.schwab_oauth_authorize_url = self.original_authorize_url
        settings.schwab_oauth_token_url = self.original_token_url
        settings.schwab_trader_api_url = self.original_trader_api_url
        settings.schwab_market_data_api_url = self.original_market_data_api_url
        settings.schwab_oauth_exchange_ttl_seconds = self.original_exchange_ttl

    def test_oauth_start_builds_signed_authorization_url(self) -> None:
        response = build_schwab_oauth_start(
            profile=PROFILE,
            platform_account_id=ACCOUNT_ID,
            request=SchwabOAuthStartRequest(
                app_key="schwab-client-id",
                redirect_uri="https://stakes.example.com/oauth/schwab",
            ),
        )

        parsed = urlparse(response.authorization_url)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "api.schwabapi.com")
        self.assertEqual(parsed.path, "/v1/oauth/authorize")
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["client_id"], ["schwab-client-id"])
        self.assertEqual(
            query["redirect_uri"],
            ["https://stakes.example.com/oauth/schwab"],
        )
        self.assertEqual(query["state"], [response.state])

        verify_schwab_oauth_state(
            profile=PROFILE,
            platform_account_id=ACCOUNT_ID,
            app_key="schwab-client-id",
            redirect_uri="https://stakes.example.com/oauth/schwab",
            state=response.state,
        )

    def test_oauth_state_rejects_mismatched_app_key(self) -> None:
        response = build_schwab_oauth_start(
            profile=PROFILE,
            platform_account_id=ACCOUNT_ID,
            request=SchwabOAuthStartRequest(
                app_key="schwab-client-id",
                redirect_uri="https://stakes.example.com/oauth/schwab",
            ),
        )

        with self.assertRaises(HTTPException) as error:
            verify_schwab_oauth_state(
                profile=PROFILE,
                platform_account_id=ACCOUNT_ID,
                app_key="different-client-id",
                redirect_uri="https://stakes.example.com/oauth/schwab",
                state=response.state,
            )

        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(error.exception.detail, "SCHWAB_OAUTH_STATE_MISMATCH")

    def test_token_exchange_uses_basic_auth_and_form_body(self) -> None:
        class SchwabClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                url: str,
                data: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.posts.append(
                    {"url": url, "data": data, "headers": headers}
                )
                return httpx.Response(
                    200,
                    json={
                        "access_token": "schwab-access-token",
                        "refresh_token": "schwab-refresh-token",
                        "token_type": "Bearer",
                        "expires_in": 1800,
                        "refresh_token_expires_in": 604800,
                        "scope": "AccountsAndTrading",
                    },
                    request=httpx.Request("POST", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            tokens = exchange_schwab_authorization_code(
                app_key="schwab-client-id",
                app_secret="schwab-client-secret",
                code="oauth-code",
                redirect_uri="https://stakes.example.com/oauth/schwab",
            )

        expected_auth = base64.b64encode(
            b"schwab-client-id:schwab-client-secret"
        ).decode()
        post = SchwabClientStub.posts[0]
        self.assertEqual(post["url"], settings.schwab_oauth_token_url)
        self.assertEqual(
            post["data"],
            {
                "grant_type": "authorization_code",
                "code": "oauth-code",
                "redirect_uri": "https://stakes.example.com/oauth/schwab",
            },
        )
        self.assertEqual(post["headers"]["Authorization"], f"Basic {expected_auth}")
        self.assertEqual(tokens.refresh_token, "schwab-refresh-token")

    def test_refresh_token_uses_basic_auth_and_preserves_refresh_token(self) -> None:
        class SchwabClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                url: str,
                data: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.posts.append(
                    {"url": url, "data": data, "headers": headers}
                )
                return httpx.Response(
                    200,
                    json={
                        "access_token": "new-access-token",
                        "token_type": "Bearer",
                        "expires_in": 1800,
                    },
                    request=httpx.Request("POST", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            tokens = refresh_schwab_access_token(
                app_key="schwab-client-id",
                app_secret="schwab-client-secret",
                refresh_token="stored-refresh-token",
            )

        expected_auth = base64.b64encode(
            b"schwab-client-id:schwab-client-secret"
        ).decode()
        post = SchwabClientStub.posts[0]
        self.assertEqual(post["url"], settings.schwab_oauth_token_url)
        self.assertEqual(
            post["data"],
            {
                "grant_type": "refresh_token",
                "refresh_token": "stored-refresh-token",
            },
        )
        self.assertEqual(post["headers"]["Authorization"], f"Basic {expected_auth}")
        self.assertEqual(tokens.access_token, "new-access-token")
        self.assertEqual(tokens.refresh_token, "stored-refresh-token")

    def test_account_discovery_fetches_hashes_and_masks_account_numbers(self) -> None:
        class SchwabClientStub:
            gets: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, url: str, headers: dict[str, str]) -> httpx.Response:
                self.__class__.gets.append({"url": url, "headers": headers})
                return httpx.Response(
                    200,
                    json=[
                        {
                            "accountNumber": "123456789",
                            "hashValue": "hash-taxable",
                        },
                        {"hashValue": "hash-ira"},
                    ],
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            accounts = fetch_schwab_account_numbers(access_token="access-token")

        self.assertEqual(
            SchwabClientStub.gets[0]["url"],
            "https://api.schwabapi.com/trader/v1/accounts/accountNumbers",
        )
        self.assertEqual(
            SchwabClientStub.gets[0]["headers"]["Authorization"],
            "Bearer access-token",
        )
        self.assertEqual(accounts[0].account_hash, "hash-taxable")
        self.assertEqual(accounts[0].account_number_last4, "6789")
        self.assertEqual(accounts[0].display_name, "Schwab account ****6789")
        self.assertEqual(accounts[1].account_hash, "hash-ira")
        self.assertIsNone(accounts[1].account_number_last4)
        self.assertNotIn("123456789", str(accounts))

    def test_market_data_gateway_fetches_and_normalizes_price_history(self) -> None:
        class SchwabClientStub:
            gets: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                url: str,
                params: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.gets.append(
                    {"url": url, "params": params, "headers": headers}
                )
                return httpx.Response(
                    200,
                    json={
                        "symbol": "AAPL",
                        "empty": False,
                        "candles": [
                            {"datetime": 1609783200000, "close": 129.41},
                            {"datetime": "1641247200000", "close": "182.01"},
                        ],
                    },
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            bars, metadata = SchwabMarketDataGateway().fetch_price_history(
                access_token="access-token",
                symbol="aapl",
                start_date="2021-01-01",
                end_date="2022-01-04",
            )

        get = SchwabClientStub.gets[0]
        self.assertEqual(
            get["url"],
            "https://api.schwabapi.com/marketdata/v1/pricehistory",
        )
        self.assertEqual(get["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(get["headers"]["X-Request-ID"], metadata.request_id)
        self.assertEqual(get["params"]["symbol"], "AAPL")
        self.assertEqual(get["params"]["frequencyType"], "daily")
        self.assertEqual(get["params"]["frequency"], "1")
        self.assertEqual(get["params"]["needExtendedHoursData"], "false")
        self.assertEqual([bar.symbol for bar in bars], ["AAPL", "AAPL"])
        self.assertEqual([bar.close for bar in bars], [129.41, 182.01])
        self.assertEqual(bars[0].timestamp, "2021-01-04T18:00:00Z")
        self.assertEqual(metadata.provider, "SCHWAB")
        self.assertEqual(metadata.provider_environment, "live")
        self.assertEqual(metadata.endpoint, "/pricehistory")
        self.assertFalse(metadata.raw_payload_stored)
        self.assertNotIn("access-token", str(metadata))

    def test_market_data_gateway_rejects_malformed_candle_with_request_id(self) -> None:
        class SchwabClientStub:
            requests: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                url: str,
                params: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.requests.append({"url": url, "headers": headers})
                return httpx.Response(
                    200,
                    json={
                        "candles": [{"datetime": "not-a-timestamp", "close": 129.41}]
                    },
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabMarketDataGateway().fetch_price_history(
                    access_token="access-token",
                    symbol="AAPL",
                    start_date="2021-01-01",
                    end_date="2022-01-04",
                )

        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_PRICE_HISTORY_INVALID",
        )
        self.assertEqual(
            error.exception.detail["request_id"],
            SchwabClientStub.requests[0]["headers"]["X-Request-ID"],
        )

    def test_market_data_gateway_reports_provider_failure(self) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                url: str,
                params: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    401,
                    json={"message": "Unauthorized"},
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabMarketDataGateway().fetch_price_history(
                    access_token="expired-access-token",
                    symbol="AAPL",
                    start_date="2021-01-01",
                    end_date="2022-01-04",
                )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_PRICE_HISTORY_FAILED",
        )
        self.assertEqual(error.exception.detail["provider_status_code"], 401)
        self.assertIsInstance(error.exception.detail["request_id"], str)

    def test_market_data_gateway_maps_rate_limit_without_retry_or_body_leak(
        self,
    ) -> None:
        class SchwabClientStub:
            calls = 0

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                url: str,
                params: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.calls += 1
                return httpx.Response(
                    429,
                    headers={"Retry-After": "30"},
                    json={"message": "rate limit; access-token must not leak"},
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabMarketDataGateway().fetch_price_history(
                    access_token="access-token",
                    symbol="AAPL",
                    start_date="2021-01-01",
                    end_date="2022-01-04",
                )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_PRICE_HISTORY_FAILED",
        )
        self.assertEqual(error.exception.detail["provider_status_code"], 429)
        self.assertIsInstance(error.exception.detail["request_id"], str)
        self.assertNotIn("Retry-After", str(error.exception.detail))
        self.assertNotIn("access-token", str(error.exception.detail))
        self.assertEqual(SchwabClientStub.calls, 1)

    def test_portfolio_gateway_fetches_account_balances_and_positions(self) -> None:
        class SchwabClientStub:
            gets: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                url: str,
                params: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.gets.append(
                    {"url": url, "params": params, "headers": headers}
                )
                return httpx.Response(
                    200,
                    json={
                        "securitiesAccount": {
                            "accountNumber": "123456789",
                            "type": "MARGIN",
                            "currentBalances": {
                                "liquidationValue": 250000,
                                "cashBalance": 50000,
                                "buyingPower": 100000,
                            },
                            "positions": [
                                {
                                    "longQuantity": 10,
                                    "marketValue": 1852.5,
                                    "averagePrice": 150,
                                    "instrument": {
                                        "symbol": "AAPL",
                                        "assetType": "EQUITY",
                                    },
                                },
                                {
                                    "shortQuantity": 2,
                                    "marketValue": -800,
                                    "averagePrice": 400,
                                    "instrument": {
                                        "symbol": "TSLA",
                                        "assetType": "EQUITY",
                                    },
                                },
                                {
                                    "longQuantity": 1,
                                    "marketValue": 500,
                                    "instrument": {
                                        "symbol": "AAPL  260116C00200000",
                                        "assetType": "OPTION",
                                    },
                                },
                            ],
                        }
                    },
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            account, positions, metadata, warnings = (
                SchwabPortfolioGateway().fetch_account_positions(
                    access_token="access-token",
                    account_hash="hash-ira",
                )
            )

        get = SchwabClientStub.gets[0]
        self.assertEqual(
            get["url"],
            "https://api.schwabapi.com/trader/v1/accounts/hash-ira",
        )
        self.assertEqual(get["params"], {"fields": "positions"})
        self.assertEqual(get["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(account.account_id, "123456789")
        self.assertEqual(account.equity, 250000)
        self.assertEqual(account.cash, 50000)
        self.assertEqual(account.buying_power, 100000)
        self.assertEqual(
            [(position.symbol, position.quantity) for position in positions],
            [("AAPL", 10), ("TSLA", -2)],
        )
        self.assertEqual(positions[0].market_value, 1852.5)
        self.assertEqual(positions[0].average_entry_price, 150)
        self.assertEqual(
            warnings,
            ["SCHWAB_POSITION_ASSET_UNSUPPORTED:OPTION"],
        )
        self.assertEqual(metadata.provider, "SCHWAB")
        self.assertEqual(metadata.provider_environment, "live")
        self.assertEqual(metadata.endpoint, "/accounts/hash-ira")
        self.assertFalse(metadata.raw_payload_stored)
        self.assertNotIn("access-token", str(metadata))

    def test_portfolio_gateway_reports_provider_failure(self) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                url: str,
                params: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    403,
                    json={"message": "Forbidden"},
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabPortfolioGateway().fetch_account_positions(
                    access_token="access-token",
                    account_hash="hash-ira",
                )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_ACCOUNT_SYNC_FAILED",
        )
        self.assertEqual(error.exception.detail["provider_status_code"], 403)
        self.assertIsInstance(error.exception.detail["request_id"], str)

    def test_trading_gateway_submits_equity_market_order(self) -> None:
        class SchwabClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                url: str,
                json: dict[str, object],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.posts.append(
                    {"url": url, "json": json, "headers": headers}
                )
                return httpx.Response(
                    201,
                    headers={
                        "Location": (
                            "https://api.schwabapi.com/trader/v1/accounts/"
                            "hash-ira/orders/100012345"
                        )
                    },
                    request=httpx.Request("POST", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            record, metadata = SchwabTradingGateway().submit_order(
                access_token="access-token",
                account_hash="hash-ira",
                client_order_id="client-order-1",
                symbol="aapl",
                side="buy",
                quantity=12.5,
            )

        post = SchwabClientStub.posts[0]
        self.assertEqual(
            post["url"],
            "https://api.schwabapi.com/trader/v1/accounts/hash-ira/orders",
        )
        self.assertEqual(post["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(
            post["json"],
            {
                "orderType": "MARKET",
                "session": "NORMAL",
                "duration": "DAY",
                "orderStrategyType": "SINGLE",
                "orderLegCollection": [
                    {
                        "instruction": "BUY",
                        "quantity": 12.5,
                        "instrument": {
                            "symbol": "AAPL",
                            "assetType": "EQUITY",
                        },
                    }
                ],
            },
        )
        self.assertEqual(record.provider_order_id, "100012345")
        self.assertEqual(record.client_order_id, "client-order-1")
        self.assertEqual(record.account_hash, "hash-ira")
        self.assertEqual(record.symbol, "AAPL")
        self.assertEqual(record.status, "accepted")
        self.assertEqual(metadata.provider, "SCHWAB")
        self.assertEqual(metadata.endpoint, "/accounts/hash-ira/orders")
        self.assertNotIn("access-token", str(metadata))

    def test_trading_gateway_replaces_and_cancels_order(self) -> None:
        class SchwabClientStub:
            puts: list[dict[str, object]] = []
            deletes: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def put(
                self,
                url: str,
                json: dict[str, object],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.puts.append(
                    {"url": url, "json": json, "headers": headers}
                )
                return httpx.Response(200, request=httpx.Request("PUT", url))

            def delete(self, url: str, headers: dict[str, str]) -> httpx.Response:
                self.__class__.deletes.append({"url": url, "headers": headers})
                return httpx.Response(200, request=httpx.Request("DELETE", url))

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            replace_metadata = SchwabTradingGateway().replace_order(
                access_token="access-token",
                account_hash="hash-ira",
                provider_order_id="100012345",
                symbol="AAPL",
                side="sell",
                quantity=5,
            )
            cancel_metadata = SchwabTradingGateway().cancel_order(
                access_token="access-token",
                account_hash="hash-ira",
                provider_order_id="100012345",
            )

        self.assertEqual(
            SchwabClientStub.puts[0]["url"],
            "https://api.schwabapi.com/trader/v1/accounts/hash-ira/orders/100012345",
        )
        self.assertEqual(
            SchwabClientStub.puts[0]["json"]["orderLegCollection"][0]["instruction"],
            "SELL",
        )
        self.assertEqual(
            SchwabClientStub.deletes[0]["url"],
            "https://api.schwabapi.com/trader/v1/accounts/hash-ira/orders/100012345",
        )
        self.assertEqual(replace_metadata.endpoint, cancel_metadata.endpoint)
        self.assertIn("replace", replace_metadata.request_id)
        self.assertIn("cancel", cancel_metadata.request_id)

    def test_trading_gateway_fetches_and_normalizes_order(self) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, url: str, headers: dict[str, str]) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "orderId": 100012345,
                        "clientOrderId": "client-order-1",
                        "status": "FILLED",
                        "enteredTime": "2026-06-07T14:00:00Z",
                        "closeTime": "2026-06-07T14:01:00Z",
                        "filledQuantity": 10,
                        "averageFillPrice": 185.25,
                        "orderLegCollection": [
                            {
                                "instruction": "BUY",
                                "quantity": 10,
                                "instrument": {
                                    "symbol": "AAPL",
                                    "assetType": "EQUITY",
                                },
                            }
                        ],
                    },
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            record, metadata = SchwabTradingGateway().fetch_order(
                access_token="access-token",
                account_hash="hash-ira",
                provider_order_id="100012345",
            )

        self.assertEqual(record.provider_order_id, "100012345")
        self.assertEqual(record.client_order_id, "client-order-1")
        self.assertEqual(record.symbol, "AAPL")
        self.assertEqual(record.side, "buy")
        self.assertEqual(record.quantity, 10)
        self.assertEqual(record.status, "filled")
        self.assertEqual(record.filled_quantity, 10)
        self.assertEqual(record.filled_average_price, 185.25)
        self.assertEqual(record.filled_at, "2026-06-07T14:01:00Z")
        self.assertEqual(
            metadata.endpoint,
            "/accounts/hash-ira/orders/100012345",
        )

    def test_trading_gateway_rejects_order_without_provider_id(self) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, url: str, headers: dict[str, str]) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "orderLegCollection": [
                            {
                                "instruction": "BUY",
                                "quantity": 10,
                                "instrument": {
                                    "symbol": "AAPL",
                                    "assetType": "EQUITY",
                                },
                            }
                        ]
                    },
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabTradingGateway().fetch_order(
                    access_token="access-token",
                    account_hash="hash-ira",
                    provider_order_id="100012345",
                )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_ORDER_ID_MISSING",
        )
        self.assertEqual(
            error.exception.detail["request_id"],
            "schwab-orders-fetch-live-100012345",
        )

    def test_trading_gateway_rejects_blank_provider_id(self) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, url: str, headers: dict[str, str]) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "orderId": "   ",
                        "orderLegCollection": [
                            {
                                "instruction": "BUY",
                                "quantity": 10,
                                "instrument": {
                                    "symbol": "AAPL",
                                    "assetType": "EQUITY",
                                },
                            }
                        ],
                    },
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabTradingGateway().fetch_order(
                    access_token="access-token",
                    account_hash="hash-ira",
                    provider_order_id="100012345",
                )

        self.assertEqual(
            error.exception.detail,
            {
                "code": "SCHWAB_ORDER_ID_MISSING",
                "request_id": "schwab-orders-fetch-live-100012345",
            },
        )

    def test_trading_gateway_preserves_request_id_for_order_not_found(self) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, url: str, headers: dict[str, str]) -> httpx.Response:
                return httpx.Response(
                    404,
                    request=httpx.Request("GET", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabTradingGateway().fetch_order(
                    access_token="access-token",
                    account_hash="hash-ira",
                    provider_order_id="100012345",
                )

        self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(
            error.exception.detail["code"],
            "PROVIDER_ORDER_NOT_FOUND",
        )
        self.assertEqual(
            error.exception.detail["request_id"],
            "schwab-orders-fetch-live-100012345",
        )

    def test_trading_gateway_preserves_request_id_when_order_id_is_missing(
        self,
    ) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                url: str,
                json: dict[str, object],
                headers: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    201,
                    request=httpx.Request("POST", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabTradingGateway().submit_order(
                    access_token="access-token",
                    account_hash="hash-ira",
                    client_order_id="client-order-1",
                    symbol="AAPL",
                    side="buy",
                    quantity=10,
                )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_ORDER_ID_MISSING",
        )
        self.assertIsInstance(error.exception.detail["request_id"], str)

    def _assert_submit_rejects_blank_order_id(
        self,
        response: httpx.Response,
    ) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                url: str,
                json: dict[str, object],
                headers: dict[str, str],
            ) -> httpx.Response:
                return response

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabTradingGateway().submit_order(
                    access_token="access-token",
                    account_hash="hash-ira",
                    client_order_id="client-order-1",
                    symbol="AAPL",
                    side="buy",
                    quantity=10,
                )

        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_ORDER_ID_MISSING",
        )
        self.assertIsInstance(error.exception.detail["request_id"], str)

    def test_trading_gateway_rejects_blank_location_order_id(self) -> None:
        self._assert_submit_rejects_blank_order_id(
            httpx.Response(
                201,
                headers={
                    "Location": (
                        "https://api.schwabapi.com/trader/v1/accounts/"
                        "hash-ira/orders/   "
                    )
                },
                request=httpx.Request("POST", "https://api.schwabapi.com/orders"),
            )
        )

    def test_trading_gateway_rejects_blank_json_order_id(self) -> None:
        self._assert_submit_rejects_blank_order_id(
            httpx.Response(
                201,
                json={"orderId": "   "},
                request=httpx.Request("POST", "https://api.schwabapi.com/orders"),
            )
        )

    def test_trading_gateway_reports_provider_failure(self) -> None:
        class SchwabClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SchwabClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                url: str,
                json: dict[str, object],
                headers: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    403,
                    json={"message": "Forbidden"},
                    request=httpx.Request("POST", url),
                )

        with patch("app.schwab.httpx.Client", SchwabClientStub):
            with self.assertRaises(HTTPException) as error:
                SchwabTradingGateway().submit_order(
                    access_token="access-token",
                    account_hash="hash-ira",
                    client_order_id="client-order-1",
                    symbol="AAPL",
                    side="buy",
                    quantity=10,
                )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(
            error.exception.detail["code"],
            "SCHWAB_ORDER_SUBMIT_FAILED",
        )
        self.assertEqual(error.exception.detail["provider_status_code"], 403)
        self.assertIsInstance(error.exception.detail["request_id"], str)

    def test_oauth_connect_exchanges_code_and_stores_selected_accounts(self) -> None:
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )
        start_response = client.post(
            f"/accounts/{ACCOUNT_ID}/connected-accounts/schwab/oauth/start",
            json={
                "app_key": "schwab-client-id",
                "redirect_uri": "https://stakes.example.com/oauth/schwab",
            },
        )
        state = start_response.json()["state"]
        created_requests = []

        def fake_exchange(
            *,
            app_key: str,
            app_secret: str,
            code: str,
            redirect_uri: str,
        ) -> SchwabOAuthTokens:
            self.assertEqual(app_key, "schwab-client-id")
            self.assertEqual(app_secret, "schwab-client-secret")
            self.assertEqual(code, "oauth-code")
            self.assertEqual(redirect_uri, "https://stakes.example.com/oauth/schwab")
            return SchwabOAuthTokens(
                access_token="access-token",
                refresh_token="server-side-refresh-token",
                token_type="Bearer",
                expires_in=1800,
                refresh_token_expires_in=604800,
                scope="AccountsAndTrading",
            )

        def fake_create(profile, platform_account_id, request):
            created_requests.append(
                {
                    "profile_user_id": profile.user_id,
                    "platform_account_id": platform_account_id,
                    "refresh_token": request.refresh_token.get_secret_value(),
                    "accounts": [account.account_hash for account in request.accounts],
                    "default_account_hash": request.default_account_hash,
                }
            )
            return [credential_row(provider_account_id="hash-ira")]

        with (
            patch("app.main.exchange_schwab_authorization_code", fake_exchange),
            patch("app.main.create_schwab_broker_credentials", fake_create),
        ):
            with self.assertLogs("stakes-api", level="INFO") as logs:
                response = client.post(
                    f"/accounts/{ACCOUNT_ID}/connected-accounts/schwab/oauth/connect",
                    json={
                        "nickname": "Schwab OAuth",
                        "app_key": "schwab-client-id",
                        "app_secret": "schwab-client-secret",
                        "code": "oauth-code",
                        "redirect_uri": "https://stakes.example.com/oauth/schwab",
                        "state": state,
                        "accounts": [{"account_hash": "hash-ira"}],
                        "default_account_hash": "hash-ira",
                    },
                )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            created_requests[0]["refresh_token"],
            "server-side-refresh-token",
        )
        self.assertEqual(created_requests[0]["accounts"], ["hash-ira"])
        self.assertNotIn("server-side-refresh-token", response.text)
        log_output = "\n".join(logs.output)
        self.assertNotIn("schwab-client-secret", log_output)
        self.assertNotIn("server-side-refresh-token", log_output)

    def test_oauth_discovery_returns_accounts_and_connects_hashes(self) -> None:
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )
        start_response = client.post(
            f"/accounts/{ACCOUNT_ID}/connected-accounts/schwab/oauth/start",
            json={
                "app_key": "schwab-client-id",
                "redirect_uri": "https://stakes.example.com/oauth/schwab",
            },
        )
        state = start_response.json()["state"]
        created_requests = []

        def fake_exchange(
            *,
            app_key: str,
            app_secret: str,
            code: str,
            redirect_uri: str,
        ) -> SchwabOAuthTokens:
            self.assertEqual(app_key, "schwab-client-id")
            self.assertEqual(app_secret, "schwab-client-secret")
            self.assertEqual(code, "oauth-code")
            self.assertEqual(redirect_uri, "https://stakes.example.com/oauth/schwab")
            return SchwabOAuthTokens(
                access_token="access-token",
                refresh_token="server-side-refresh-token",
                token_type="Bearer",
                expires_in=1800,
                refresh_token_expires_in=604800,
                scope="AccountsAndTrading",
            )

        def fake_discover(*, access_token: str):
            self.assertEqual(access_token, "access-token")
            return [
                SchwabDiscoveredAccountResponse(
                    account_hash="hash-taxable",
                    account_number_last4="6789",
                    display_name="Schwab account ****6789",
                ),
                SchwabDiscoveredAccountResponse(
                    account_hash="hash-ira",
                    account_number_last4="4321",
                    display_name="Schwab account ****4321",
                ),
            ]

        def fake_create(profile, platform_account_id, request):
            created_requests.append(
                {
                    "profile_user_id": profile.user_id,
                    "platform_account_id": platform_account_id,
                    "app_key": request.app_key.get_secret_value(),
                    "app_secret": request.app_secret.get_secret_value(),
                    "refresh_token": request.refresh_token.get_secret_value(),
                    "accounts": [account.account_hash for account in request.accounts],
                    "default_account_hash": request.default_account_hash,
                }
            )
            return [credential_row(provider_account_id="hash-taxable")]

        with (
            patch("app.main.exchange_schwab_authorization_code", fake_exchange),
            patch("app.main.fetch_schwab_account_numbers", fake_discover),
        ):
            discovery = client.post(
                f"/accounts/{ACCOUNT_ID}/connected-accounts/schwab/oauth/discover",
                json={
                    "app_key": "schwab-client-id",
                    "app_secret": "schwab-client-secret",
                    "code": "oauth-code",
                    "redirect_uri": "https://stakes.example.com/oauth/schwab",
                    "state": state,
                },
            )

        self.assertEqual(discovery.status_code, 200)
        discovery_payload = discovery.json()
        self.assertEqual(discovery_payload["provider"], "schwab")
        self.assertEqual(
            [account["account_hash"] for account in discovery_payload["accounts"]],
            ["hash-taxable", "hash-ira"],
        )
        self.assertEqual(
            discovery_payload["accounts"][0]["account_number_last4"],
            "6789",
        )
        self.assertNotIn("server-side-refresh-token", discovery.text)
        self.assertNotIn("schwab-client-secret", discovery.text)

        with patch("app.main.create_schwab_broker_credentials", fake_create):
            response = client.post(
                (
                    f"/accounts/{ACCOUNT_ID}/connected-accounts/schwab/oauth/"
                    "connect-discovered"
                ),
                json={
                    "nickname": "Schwab OAuth",
                    "oauth_exchange_token": discovery_payload["oauth_exchange_token"],
                    "accounts": [
                        {
                            "account_hash": "hash-taxable",
                            "nickname": "Taxable",
                        }
                    ],
                    "default_account_hash": "hash-taxable",
                },
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(created_requests[0]["app_key"], "schwab-client-id")
        self.assertEqual(created_requests[0]["app_secret"], "schwab-client-secret")
        self.assertEqual(
            created_requests[0]["refresh_token"],
            "server-side-refresh-token",
        )
        self.assertEqual(created_requests[0]["accounts"], ["hash-taxable"])
        self.assertNotIn("server-side-refresh-token", response.text)


if __name__ == "__main__":
    unittest.main()
