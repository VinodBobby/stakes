import base64
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

import httpx
from app.config import settings
from app.robinhood_crypto import (
    RobinhoodCryptoCredentials,
    RobinhoodCryptoGateway,
    build_robinhood_crypto_signature,
)
from fastapi import HTTPException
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
        self.original_api_url = settings.robinhood_crypto_api_url
        self.original_timeout = settings.robinhood_crypto_api_timeout_seconds
        settings.robinhood_crypto_api_url = "https://trading.robinhood.com"
        settings.robinhood_crypto_api_timeout_seconds = 10

    def tearDown(self) -> None:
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
            error.exception.detail,
            {
                "code": "ROBINHOOD_CRYPTO_REQUEST_FAILED",
                "provider_status_code": 403,
            },
        )


if __name__ == "__main__":
    unittest.main()
