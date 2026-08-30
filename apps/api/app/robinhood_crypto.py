from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import HTTPException
from nacl.exceptions import CryptoError
from nacl.signing import SigningKey

from app.config import settings
from app.provider_adapters import (
    ProviderRequestPolicy,
    ProviderTransport,
    ProviderTransportError,
    ProviderTransportResponse,
    decode_provider_json,
    provider_http_detail,
)
from app.schemas import (
    ProviderRequestMetadataResponse,
    RobinhoodCryptoDiscoveredAccountResponse,
)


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


@dataclass(frozen=True)
class RobinhoodCryptoAccountDiscovery:
    accounts: list[RobinhoodCryptoDiscoveredAccountResponse]
    request_metadata: list[ProviderRequestMetadataResponse]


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
        def send(request_context) -> ProviderTransportResponse:
            with httpx.Client(timeout=request_context.timeout_seconds) as client:
                response = client.request(
                    request_context.method,
                    f"{self.base_url}{signed_request.path}",
                    content=signed_request.body if signed_request.body else None,
                    headers={**signed_request.headers, **request_context.headers},
                )
            return ProviderTransportResponse(
                status_code=response.status_code,
                body=response.content,
                headers=dict(response.headers),
            )

        try:
            result = ProviderTransport(
                ProviderRequestPolicy(timeout_seconds=self.timeout_seconds),
                now=self._now,
            ).execute(
                provider="robinhood",
                environment="live",
                method=signed_request.method,
                endpoint=signed_request.path,
                send=send,
                request_id=signed_request.request_metadata.request_id,
                failed_code="ROBINHOOD_CRYPTO_REQUEST_FAILED",
                unavailable_code="ROBINHOOD_CRYPTO_REQUEST_UNAVAILABLE",
            )
            payload = decode_provider_json(
                result.response,
                invalid_response_code="ROBINHOOD_CRYPTO_RESPONSE_INVALID",
                request_id=result.request_metadata.request_id,
            )
        except ProviderTransportError as error:
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error
        if not isinstance(payload, dict | list) and payload is not None:
            raise HTTPException(
                status_code=502,
                detail=_response_detail(
                    "ROBINHOOD_CRYPTO_RESPONSE_INVALID",
                    result.request_metadata.request_id,
                ),
            )
        return payload, result.request_metadata

    def fetch_accounts(
        self,
        *,
        credentials: RobinhoodCryptoCredentials,
        limit: int = 100,
    ) -> RobinhoodCryptoAccountDiscovery:
        path = _accounts_path(limit=limit)
        accounts: list[RobinhoodCryptoDiscoveredAccountResponse] = []
        request_metadata: list[ProviderRequestMetadataResponse] = []
        visited_paths: set[str] = set()

        while path:
            if path in visited_paths:
                raise HTTPException(
                    status_code=502,
                    detail=_response_detail(
                        "ROBINHOOD_CRYPTO_ACCOUNT_DISCOVERY_PAGINATION_INVALID",
                        request_metadata[-1].request_id if request_metadata else None,
                    ),
                )
            visited_paths.add(path)
            payload, metadata = self.request(
                credentials=credentials,
                method="GET",
                path=path,
            )
            request_metadata.append(metadata)
            parsed_accounts, next_path = _parse_accounts_payload(
                payload,
                request_id=metadata.request_id,
            )
            accounts.extend(parsed_accounts)
            path = next_path

        if not accounts:
            raise HTTPException(
                status_code=502,
                detail=_response_detail(
                    "ROBINHOOD_CRYPTO_ACCOUNT_DISCOVERY_EMPTY",
                    request_metadata[-1].request_id if request_metadata else None,
                ),
            )
        return RobinhoodCryptoAccountDiscovery(
            accounts=accounts,
            request_metadata=request_metadata,
        )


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


def discover_robinhood_crypto_accounts(
    *,
    api_key: str,
    base64_private_key: str,
    gateway: RobinhoodCryptoGateway | None = None,
) -> RobinhoodCryptoAccountDiscovery:
    adapter = gateway or RobinhoodCryptoGateway()
    return adapter.fetch_accounts(
        credentials=RobinhoodCryptoCredentials(
            api_key=api_key,
            base64_private_key=base64_private_key,
        )
    )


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


def _accounts_path(*, limit: int) -> str:
    query = urlencode({"limit": str(limit)})
    return f"/api/v2/crypto/trading/accounts/?{query}"


def _parse_accounts_payload(
    payload: dict[str, Any] | list[Any] | None,
    *,
    request_id: str | None = None,
) -> tuple[list[RobinhoodCryptoDiscoveredAccountResponse], str | None]:
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail(
                "ROBINHOOD_CRYPTO_ACCOUNT_DISCOVERY_INVALID",
                request_id,
            ),
        )
    results = payload.get("results")
    if not isinstance(results, list):
        raise HTTPException(
            status_code=502,
            detail=_response_detail(
                "ROBINHOOD_CRYPTO_ACCOUNT_DISCOVERY_INVALID",
                request_id,
            ),
        )

    accounts: list[RobinhoodCryptoDiscoveredAccountResponse] = []
    for row in results:
        if not isinstance(row, dict):
            continue
        account_number = _string_or_none(row.get("account_number"))
        if account_number is None:
            continue
        last4 = account_number[-4:]
        status = _string_or_none(row.get("status")) or "unknown"
        accounts.append(
            RobinhoodCryptoDiscoveredAccountResponse(
                account_number=account_number,
                account_number_last4=last4,
                display_name=f"Robinhood Crypto account ****{last4}",
                status=status,
                buying_power=_string_or_none(row.get("buying_power")),
                buying_power_currency=_string_or_none(
                    row.get("buying_power_currency")
                ),
                fee_tier=_string_or_none(row.get("fee_tier")),
            )
        )
    return accounts, _next_path(payload.get("next"))


def _next_path(next_value: Any) -> str | None:
    value = _string_or_none(next_value)
    if value is None:
        return None
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        path = parsed.path
        if parsed.query:
            path = f"{path}?{parsed.query}"
        return path
    return _normalize_path(value)


def _string_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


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


def _response_detail(
    code: str,
    request_id: str | None = None,
) -> dict[str, str]:
    detail = {"code": code}
    if request_id is not None:
        detail["request_id"] = request_id
    return detail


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
