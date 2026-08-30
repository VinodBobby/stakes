import base64
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

import httpx
from app.config import settings
from app.main import app
from app.robinhood_crypto import (
    RobinhoodCryptoAccountDiscovery,
    RobinhoodCryptoCredentials,
    RobinhoodCryptoGateway,
    build_robinhood_crypto_signature,
)
from app.schemas import (
    BrokerCredentialResponse,
    ProviderRequestMetadataResponse,
    RobinhoodCryptoDiscoveredAccountResponse,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient
from nacl.signing import SigningKey, VerifyKey

PRIVATE_KEY_SEED = bytes(range(32))
BASE64_PRIVATE_KEY = base64.b64encode(PRIVATE_KEY_SEED).decode("ascii")
API_KEY = "rh-api-key"
TIMESTAMP = "1767225600"
PATH = "/api/v2/crypto/trading/accounts/acc-123/orders/"
METHOD = "POST"
BODY = '{"symbol":"BTC-USD","side":"buy"}'


class RobinhoodCryptoSigningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_local_auth_token = settings.local_auth_token
        self.original_api_url = settings.robinhood_crypto_api_url
        self.original_timeout = settings.robinhood_crypto_api_timeout_seconds
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"
        settings.robinhood_crypto_api_url = "https://trading.robinhood.com"
        settings.robinhood_crypto_api_timeout_seconds = 10

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.robinhood_crypto_api_url = self.original_api_url
        settings.robinhood_crypto_api_timeout_seconds = self.original_timeout

    def test_signature_verifies_against_robinhood_message_shape(self) -> None:
        signature = build_robinhood_crypto_signature(
            api_key=API_KEY,
            base64_private_key=BASE64_PRIVATE_KEY,
            timestamp=TIMESTAMP,
            path=PATH,
            method=METHOD,
            body=BODY,
        )

        verify_key = VerifyKey(SigningKey(PRIVATE_KEY_SEED).verify_key.encode())
        message = f"{API_KEY}{TIMESTAMP}{PATH}{METHOD}{BODY}".encode()
        verify_key.verify(message, base64.b64decode(signature))

    def test_signature_normalizes_path_and_method(self) -> None:
        signature = build_robinhood_crypto_signature(
            api_key=API_KEY,
            base64_private_key=BASE64_PRIVATE_KEY,
            timestamp=TIMESTAMP,
            path=PATH.lstrip("/"),
            method="post",
            body=BODY,
        )

        verify_key = VerifyKey(SigningKey(PRIVATE_KEY_SEED).verify_key.encode())
        message = f"{API_KEY}{TIMESTAMP}{PATH}{METHOD}{BODY}".encode()
        verify_key.verify(message, base64.b64decode(signature))

    def test_invalid_private_key_is_rejected_before_request(self) -> None:
        with self.assertRaises(HTTPException) as error:
            build_robinhood_crypto_signature(
                api_key=API_KEY,
                base64_private_key="not-base64",
                timestamp=TIMESTAMP,
                path=PATH,
                method=METHOD,
                body=BODY,
            )

        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(
            error.exception.detail,
            "ROBINHOOD_CRYPTO_PRIVATE_KEY_INVALID",
        )

    def test_gateway_sends_signed_headers_and_exact_signed_body(self) -> None:
        requested_at = datetime(2026, 1, 1, tzinfo=UTC)

        class RobinhoodClientStub:
            requests: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "RobinhoodClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def request(
                self,
                method: str,
                url: str,
                content: str | None,
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.requests.append(
                    {
                        "method": method,
                        "url": url,
                        "content": content,
                        "headers": headers,
                    }
                )
                return httpx.Response(
                    200,
                    json={"id": "provider-order-id"},
                    request=httpx.Request(method, url),
                )

        gateway = RobinhoodCryptoGateway(now=lambda: requested_at)
        credentials = RobinhoodCryptoCredentials(
            api_key=API_KEY,
            base64_private_key=BASE64_PRIVATE_KEY,
        )

        with patch("app.robinhood_crypto.httpx.Client", RobinhoodClientStub):
            payload, metadata = gateway.request(
                credentials=credentials,
                method="post",
                path=PATH,
                json_body={"symbol": "BTC-USD", "side": "buy"},
            )

        sent = RobinhoodClientStub.requests[0]
        self.assertEqual(sent["method"], "POST")
        self.assertEqual(
            sent["url"],
            "https://trading.robinhood.com"
            "/api/v2/crypto/trading/accounts/acc-123/orders/",
        )
        self.assertEqual(sent["content"], '{"symbol":"BTC-USD","side":"buy"}')
        headers = sent["headers"]
        self.assertEqual(headers["x-api-key"], API_KEY)
        self.assertEqual(headers["x-timestamp"], "1767225600")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["X-Request-ID"], metadata.request_id)
        self.assertEqual(payload, {"id": "provider-order-id"})
        self.assertEqual(metadata.provider, "ROBINHOOD")
        self.assertEqual(metadata.provider_environment, "live")
        self.assertEqual(metadata.endpoint, PATH)
        self.assertFalse(metadata.raw_payload_stored)

        verify_key = VerifyKey(SigningKey(PRIVATE_KEY_SEED).verify_key.encode())
        message = (
            f"{API_KEY}{headers['x-timestamp']}{PATH}POST{sent['content']}"
        ).encode()
        verify_key.verify(message, base64.b64decode(headers["x-signature"]))

    def test_gateway_maps_provider_errors_without_raw_payload(self) -> None:
        class RobinhoodClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "RobinhoodClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def request(
                self,
                method: str,
                url: str,
                content: str | None,
                headers: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    403,
                    json={"detail": "denied"},
                    request=httpx.Request(method, url),
                )

        gateway = RobinhoodCryptoGateway(
            now=lambda: datetime(2026, 1, 1, tzinfo=UTC),
        )

        with (
            patch("app.robinhood_crypto.httpx.Client", RobinhoodClientStub),
            self.assertRaises(HTTPException) as error,
        ):
            gateway.request(
                credentials=RobinhoodCryptoCredentials(
                    api_key=API_KEY,
                    base64_private_key=BASE64_PRIVATE_KEY,
                ),
                method="GET",
                path="/api/v1/crypto/trading/accounts/",
            )

        self.assertEqual(error.exception.status_code, 502)
        self.assertEqual(
            error.exception.detail["code"],
            "ROBINHOOD_CRYPTO_REQUEST_FAILED",
        )
        self.assertEqual(error.exception.detail["provider_status_code"], 403)
        self.assertIsInstance(error.exception.detail["request_id"], str)

    def test_gateway_includes_request_id_for_invalid_response_shape(self) -> None:
        class RobinhoodClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "RobinhoodClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def request(
                self,
                method: str,
                url: str,
                content: str | None,
                headers: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    200,
                    json="unexpected-string-payload",
                    request=httpx.Request(method, url),
                )

        gateway = RobinhoodCryptoGateway(
            now=lambda: datetime(2026, 1, 1, tzinfo=UTC),
        )

        with (
            patch("app.robinhood_crypto.httpx.Client", RobinhoodClientStub),
            self.assertRaises(HTTPException) as error,
        ):
            gateway.request(
                credentials=RobinhoodCryptoCredentials(
                    api_key=API_KEY,
                    base64_private_key=BASE64_PRIVATE_KEY,
                ),
                method="GET",
                path="/api/v1/crypto/trading/accounts/",
            )

        self.assertEqual(
            error.exception.detail["code"],
            "ROBINHOOD_CRYPTO_RESPONSE_INVALID",
        )
        self.assertIsInstance(error.exception.detail["request_id"], str)

    def test_gateway_discovers_paginated_accounts(self) -> None:
        requested_at = datetime(2026, 1, 1, tzinfo=UTC)

        class RobinhoodClientStub:
            requests: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "RobinhoodClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def request(
                self,
                method: str,
                url: str,
                content: str | None,
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.requests.append(
                    {
                        "method": method,
                        "url": url,
                        "content": content,
                        "headers": headers,
                    }
                )
                if "cursor=page-2" in url:
                    payload = {
                        "next": None,
                        "previous": None,
                        "results": [
                            {
                                "account_number": "rh-crypto-2222",
                                "status": "active",
                                "buying_power": "42.00",
                                "buying_power_currency": "USD",
                                "fee_tier": "basic",
                            }
                        ],
                    }
                else:
                    payload = {
                        "next": (
                            "https://trading.robinhood.com/api/v2/crypto/"
                            "trading/accounts/?cursor=page-2"
                        ),
                        "previous": None,
                        "results": [
                            {
                                "account_number": "rh-crypto-1111",
                                "status": "active",
                                "buying_power": "100.00",
                                "buying_power_currency": "USD",
                                "fee_tier": "basic",
                            }
                        ],
                    }
                return httpx.Response(
                    200,
                    json=payload,
                    request=httpx.Request(method, url),
                )

        gateway = RobinhoodCryptoGateway(now=lambda: requested_at)

        with patch("app.robinhood_crypto.httpx.Client", RobinhoodClientStub):
            discovery = gateway.fetch_accounts(
                credentials=RobinhoodCryptoCredentials(
                    api_key=API_KEY,
                    base64_private_key=BASE64_PRIVATE_KEY,
                )
            )

        self.assertEqual(
            [account.account_number for account in discovery.accounts],
            ["rh-crypto-1111", "rh-crypto-2222"],
        )
        self.assertEqual(
            [account.display_name for account in discovery.accounts],
            [
                "Robinhood Crypto account ****1111",
                "Robinhood Crypto account ****2222",
            ],
        )
        self.assertEqual(len(discovery.request_metadata), 2)
        self.assertEqual(
            discovery.request_metadata[0].endpoint,
            "/api/v2/crypto/trading/accounts/?limit=100",
        )
        self.assertEqual(
            discovery.request_metadata[1].endpoint,
            "/api/v2/crypto/trading/accounts/?cursor=page-2",
        )
        self.assertEqual(RobinhoodClientStub.requests[0]["content"], None)
        self.assertIn(
            "x-signature",
            RobinhoodClientStub.requests[0]["headers"],
        )

    def test_discovery_route_returns_accounts_without_credentials(self) -> None:
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

        def fake_discovery(
            *,
            api_key: str,
            base64_private_key: str,
        ) -> RobinhoodCryptoAccountDiscovery:
            self.assertEqual(api_key, API_KEY)
            self.assertEqual(base64_private_key, BASE64_PRIVATE_KEY)
            return RobinhoodCryptoAccountDiscovery(
                accounts=[
                    RobinhoodCryptoDiscoveredAccountResponse(
                        account_number="rh-crypto-1111",
                        account_number_last4="1111",
                        display_name="Robinhood Crypto account ****1111",
                        status="active",
                        buying_power="100.00",
                        buying_power_currency="USD",
                        fee_tier="basic",
                    )
                ],
                request_metadata=[
                    ProviderRequestMetadataResponse(
                        provider="ROBINHOOD",
                        provider_environment="live",
                        request_id="robinhood-crypto-live-get-test",
                        endpoint="/api/v2/crypto/trading/accounts/?limit=100",
                        requested_at="2026-01-01T00:00:00Z",
                        raw_payload_stored=False,
                    )
                ],
            )

        with patch("app.main.discover_robinhood_crypto_accounts", fake_discovery):
            response = client.post(
                "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
                "connected-accounts/robinhood/discover",
                json={
                    "api_key": API_KEY,
                    "base64_private_key": BASE64_PRIVATE_KEY,
                },
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["provider"], "robinhood")
        self.assertEqual(
            payload["accounts"][0]["display_name"],
            "Robinhood Crypto account ****1111",
        )
        self.assertNotIn(API_KEY, response.text)
        self.assertNotIn(BASE64_PRIVATE_KEY, response.text)

    def test_batch_connect_route_stores_selected_accounts_without_credentials(
        self,
    ) -> None:
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )
        created_requests: list[dict[str, object]] = []

        def fake_create(profile, platform_account_id, request):
            created_requests.append(
                {
                    "profile_user_id": profile.user_id,
                    "platform_account_id": platform_account_id,
                    "api_key": request.api_key.get_secret_value(),
                    "base64_private_key": request.base64_private_key.get_secret_value(),
                    "accounts": [
                        {
                            "account_number": account.account_number,
                            "nickname": account.nickname,
                        }
                        for account in request.accounts
                    ],
                    "default_account_number": request.default_account_number,
                }
            )
            return [
                BrokerCredentialResponse(
                    id="11111111-1111-1111-1111-111111111111",
                    connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                    platform_account_id=platform_account_id,
                    provider="robinhood",
                    environment="live",
                    credential_source="user_supplied",
                    secret_last4="7890",
                    provider_account_id="rh-crypto-taxable",
                    status="pending_validation",
                    is_default=True,
                    last_validated_at=None,
                    last_used_at=None,
                    created_at="2026-01-01T00:00:00Z",
                )
            ]

        with patch("app.main.create_robinhood_broker_credentials", fake_create):
            response = client.post(
                "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
                "connected-accounts/robinhood/connect-batch",
                json={
                    "nickname": "Robinhood Crypto",
                    "api_key": API_KEY,
                    "base64_private_key": BASE64_PRIVATE_KEY,
                    "accounts": [
                        {
                            "account_number": "rh-crypto-taxable",
                            "nickname": "Taxable",
                        }
                    ],
                    "default_account_number": "rh-crypto-taxable",
                },
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(created_requests[0]["api_key"], API_KEY)
        self.assertEqual(created_requests[0]["base64_private_key"], BASE64_PRIVATE_KEY)
        self.assertEqual(
            created_requests[0]["accounts"],
            [{"account_number": "rh-crypto-taxable", "nickname": "Taxable"}],
        )
        self.assertEqual(
            created_requests[0]["default_account_number"],
            "rh-crypto-taxable",
        )
        self.assertNotIn(API_KEY, response.text)
        self.assertNotIn(BASE64_PRIVATE_KEY, response.text)

    def test_validate_stored_route_returns_validation_without_credentials(
        self,
    ) -> None:
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

        def fake_validate(profile, platform_account_id, broker_credential_id):
            self.assertEqual(profile.user_id, "usr-admin")
            self.assertEqual(
                platform_account_id,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            )
            self.assertEqual(
                broker_credential_id,
                "11111111-1111-1111-1111-111111111111",
            )
            return {
                "id": "33333333-3333-3333-3333-333333333333",
                "platform_account_id": platform_account_id,
                "connected_broker_account_id": (
                    "22222222-2222-2222-2222-222222222222"
                ),
                "broker_credential_id": broker_credential_id,
                "provider": "robinhood",
                "environment": "live",
                "outcome": "validated",
                "provider_account_id": "rh-crypto-account",
                "provider_status": "active",
                "provider_status_code": None,
                "error_category": None,
                "request_metadata": ProviderRequestMetadataResponse(
                    provider="ROBINHOOD",
                    provider_environment="live",
                    request_id="robinhood-crypto-live-get-test",
                    endpoint="/api/v2/crypto/trading/accounts/?limit=100",
                    requested_at="2026-01-01T00:00:00Z",
                    raw_payload_stored=False,
                ),
                "created_at": "2026-01-01T00:00:01Z",
            }

        with patch("app.main.validate_broker_credential", fake_validate):
            response = client.post(
                "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/"
                "broker-credentials/11111111-1111-1111-1111-111111111111/"
                "validate",
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["provider"], "robinhood")
        self.assertEqual(payload["outcome"], "validated")
        self.assertEqual(payload["provider_account_id"], "rh-crypto-account")
        self.assertNotIn(API_KEY, response.text)
        self.assertNotIn(BASE64_PRIVATE_KEY, response.text)


if __name__ == "__main__":
    unittest.main()
