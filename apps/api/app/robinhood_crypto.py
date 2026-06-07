from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException
from nacl.exceptions import CryptoError
from nacl.signing import SigningKey

from app.config import settings
from app.schemas import ProviderRequestMetadataResponse


@dataclass(frozen=True)
class RobinhoodCryptoCredentials:
    api_key: str
    base64_private_key: str


@dataclass(frozen=True)
class RobinhoodCryptoSignedRequest:
    method: str
    path: str
    body: str
    headers: dict[str, str]
    request_metadata: ProviderRequestMetadataResponse


class RobinhoodCryptoGateway:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.base_url = (base_url or settings.robinhood_crypto_api_url).rstrip("/")
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.robinhood_crypto_api_timeout_seconds
        )
        self._now = now or (lambda: datetime.now(UTC))

    def build_signed_request(
        self,
        *,
        credentials: RobinhoodCryptoCredentials,
        method: str,
        path: str,
        json_body: Mapping[str, Any] | None = None,
    ) -> RobinhoodCryptoSignedRequest:
        normalized_method = method.upper()
        normalized_path = _normalize_path(path)
        body = _json_body(json_body)
        requested_at = self._now()
        timestamp = _timestamp_seconds(requested_at)
        signature = build_robinhood_crypto_signature(
            api_key=credentials.api_key,
            base64_private_key=credentials.base64_private_key,
            timestamp=timestamp,
            path=normalized_path,
            method=normalized_method,
            body=body,
        )
        headers = {
            "Accept": "application/json",
            "x-api-key": credentials.api_key,
            "x-signature": signature,
            "x-timestamp": timestamp,
        }
        if body:
            headers["Content-Type"] = "application/json"
        return RobinhoodCryptoSignedRequest(
            method=normalized_method,
            path=normalized_path,
            body=body,
            headers=headers,
            request_metadata=_request_metadata(
                method=normalized_method,
                path=normalized_path,
                requested_at=requested_at,
            ),
        )

    def request(
        self,
        *,
        credentials: RobinhoodCryptoCredentials,
        method: str,
        path: str,
        json_body: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | list[Any] | None, ProviderRequestMetadataResponse]:
        signed_request = self.build_signed_request(
            credentials=credentials,
            method=method,
            path=path,
            json_body=json_body,
        )
        with httpx.Client(timeout=self.timeout_seconds) as client:
            response = client.request(
                signed_request.method,
                f"{self.base_url}{signed_request.path}",
                content=signed_request.body if signed_request.body else None,
                headers=signed_request.headers,
            )
        if not response.is_success:
            raise _robinhood_provider_error(
                "ROBINHOOD_CRYPTO_REQUEST_FAILED",
                response,
            )
        return _json_response(response), signed_request.request_metadata


def build_robinhood_crypto_signature(
    *,
    api_key: str,
    base64_private_key: str,
    timestamp: str,
    path: str,
    method: str,
    body: str = "",
) -> str:
    signing_key = _signing_key(base64_private_key)
    message = f"{api_key}{timestamp}{_normalize_path(path)}{method.upper()}{body}"
    signature = signing_key.sign(message.encode("utf-8")).signature
    return base64.b64encode(signature).decode("ascii")


def _signing_key(base64_private_key: str) -> SigningKey:
    try:
        private_key_seed = base64.b64decode(base64_private_key.strip(), validate=True)
        return SigningKey(private_key_seed)
    except (binascii.Error, CryptoError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail="ROBINHOOD_CRYPTO_PRIVATE_KEY_INVALID",
        ) from exc


def _normalize_path(path: str) -> str:
    if not path.startswith("/"):
        return f"/{path}"
    return path


def _json_body(json_body: Mapping[str, Any] | None) -> str:
    if json_body is None:
        return ""
    return json.dumps(json_body, separators=(",", ":"), ensure_ascii=True)


def _json_response(response: httpx.Response) -> dict[str, Any] | list[Any] | None:
    if not response.content:
        return None
    payload = response.json()
    if isinstance(payload, dict | list):
        return payload
    raise HTTPException(status_code=502, detail="ROBINHOOD_CRYPTO_RESPONSE_INVALID")


def _request_metadata(
    *,
    method: str,
    path: str,
    requested_at: datetime,
) -> ProviderRequestMetadataResponse:
    request_hash = hashlib.sha256(
        f"{method}:{path}:{_timestamp_seconds(requested_at)}".encode()
    ).hexdigest()[:12]
    return ProviderRequestMetadataResponse(
        provider="ROBINHOOD",
        provider_environment="live",
        request_id=f"robinhood-crypto-live-{method.lower()}-{request_hash}",
        endpoint=path,
        requested_at=_timestamp(requested_at),
        raw_payload_stored=False,
    )


def _timestamp(value: datetime) -> str:
    normalized = _with_timezone(value)
    return normalized.isoformat().replace("+00:00", "Z")


def _timestamp_seconds(value: datetime) -> str:
    normalized = _with_timezone(value)
    return str(int(normalized.timestamp()))


def _with_timezone(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _robinhood_provider_error(code: str, response: httpx.Response) -> HTTPException:
    return HTTPException(
        status_code=502,
        detail={
            "code": code,
            "provider_status_code": response.status_code,
        },
    )
