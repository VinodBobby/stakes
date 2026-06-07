from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

from app.config import settings
from app.schemas import (
    ProviderRequestMetadataResponse,
    SchwabDiscoveredAccountResponse,
    SchwabOAuthStartRequest,
    SchwabOAuthStartResponse,
    UserProfileResponse,
)


@dataclass(frozen=True)
class SchwabOAuthTokens:
    access_token: str
    refresh_token: str | None
    token_type: str | None
    expires_in: int | None
    refresh_token_expires_in: int | None
    scope: str | None


@dataclass(frozen=True)
class SchwabOAuthExchange:
    app_key: str
    app_secret: str
    refresh_token: str
    redirect_uri: str
    supabase_user_id: str
    platform_account_id: str
    expires_at: datetime


@dataclass(frozen=True)
class SchwabBarRecord:
    symbol: str
    timestamp: str
    close: float


_oauth_exchange_store: dict[str, SchwabOAuthExchange] = {}
_oauth_exchange_store_lock = Lock()


def build_schwab_oauth_start(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    request: SchwabOAuthStartRequest,
) -> SchwabOAuthStartResponse:
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.schwab_oauth_state_ttl_seconds)
    state = _sign_state(
        {
            "provider": "schwab",
            "supabase_user_id": profile.user_id,
            "platform_account_id": platform_account_id,
            "environment": request.environment,
            "app_key_hash": _hash_value(request.app_key),
            "redirect_uri": request.redirect_uri,
            "nonce": secrets.token_urlsafe(24),
            "created_at": _timestamp(now),
            "expires_at": _timestamp(expires_at),
        }
    )
    authorization_url = (
        f"{settings.schwab_oauth_authorize_url}?"
        f"{urlencode(
            {
                'response_type': 'code',
                'client_id': request.app_key,
                'redirect_uri': request.redirect_uri,
                'state': state,
            }
        )}"
    )
    return SchwabOAuthStartResponse(
        provider="schwab",
        environment=request.environment,
        authorization_url=authorization_url,
        state=state,
        expires_at=_timestamp(expires_at),
    )


def verify_schwab_oauth_state(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    app_key: str,
    redirect_uri: str,
    state: str,
) -> None:
    payload = _verify_state(state)
    if payload.get("provider") != "schwab":
        raise HTTPException(status_code=422, detail="SCHWAB_OAUTH_STATE_INVALID")
    expected = {
        "supabase_user_id": profile.user_id,
        "platform_account_id": platform_account_id,
        "environment": "live",
        "app_key_hash": _hash_value(app_key),
        "redirect_uri": redirect_uri,
    }
    for key, value in expected.items():
        if payload.get(key) != value:
            raise HTTPException(status_code=422, detail="SCHWAB_OAUTH_STATE_MISMATCH")


def exchange_schwab_authorization_code(
    *,
    app_key: str,
    app_secret: str,
    code: str,
    redirect_uri: str,
) -> SchwabOAuthTokens:
    auth_value = base64.b64encode(f"{app_key}:{app_secret}".encode()).decode()
    with httpx.Client(timeout=settings.schwab_api_timeout_seconds) as client:
        response = client.post(
            settings.schwab_oauth_token_url,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={
                "Authorization": f"Basic {auth_value}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )
    if not response.is_success:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "SCHWAB_OAUTH_TOKEN_EXCHANGE_FAILED",
                "provider_status_code": response.status_code,
            },
        )

    payload = response.json()
    access_token = _string_or_none(payload.get("access_token"))
    if not access_token:
        raise HTTPException(status_code=502, detail="SCHWAB_OAUTH_ACCESS_TOKEN_MISSING")

    return SchwabOAuthTokens(
        access_token=access_token,
        refresh_token=_string_or_none(payload.get("refresh_token")),
        token_type=_string_or_none(payload.get("token_type")),
        expires_in=_int_or_none(payload.get("expires_in")),
        refresh_token_expires_in=_int_or_none(payload.get("refresh_token_expires_in")),
        scope=_string_or_none(payload.get("scope")),
    )


def refresh_schwab_access_token(
    *,
    app_key: str,
    app_secret: str,
    refresh_token: str,
) -> SchwabOAuthTokens:
    auth_value = base64.b64encode(f"{app_key}:{app_secret}".encode()).decode()
    with httpx.Client(timeout=settings.schwab_api_timeout_seconds) as client:
        response = client.post(
            settings.schwab_oauth_token_url,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            headers={
                "Authorization": f"Basic {auth_value}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )
    if not response.is_success:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "SCHWAB_OAUTH_TOKEN_REFRESH_FAILED",
                "provider_status_code": response.status_code,
            },
        )

    payload = response.json()
    access_token = _string_or_none(payload.get("access_token"))
    if not access_token:
        raise HTTPException(status_code=502, detail="SCHWAB_OAUTH_ACCESS_TOKEN_MISSING")

    return SchwabOAuthTokens(
        access_token=access_token,
        refresh_token=_string_or_none(payload.get("refresh_token")) or refresh_token,
        token_type=_string_or_none(payload.get("token_type")),
        expires_in=_int_or_none(payload.get("expires_in")),
        refresh_token_expires_in=_int_or_none(payload.get("refresh_token_expires_in")),
        scope=_string_or_none(payload.get("scope")),
    )


def fetch_schwab_account_numbers(
    *,
    access_token: str,
) -> list[SchwabDiscoveredAccountResponse]:
    with httpx.Client(timeout=settings.schwab_api_timeout_seconds) as client:
        response = client.get(
            f"{settings.schwab_trader_api_url}/accounts/accountNumbers",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
        )
    if not response.is_success:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "SCHWAB_ACCOUNT_DISCOVERY_FAILED",
                "provider_status_code": response.status_code,
            },
        )

    accounts = _parse_account_numbers_payload(response.json())
    if not accounts:
        raise HTTPException(status_code=502, detail="SCHWAB_ACCOUNT_DISCOVERY_EMPTY")
    return accounts


class SchwabMarketDataGateway:
    def fetch_price_history(
        self,
        *,
        access_token: str,
        symbol: str,
        start_date: str,
        end_date: str,
        frequency_type: str = "daily",
        frequency: int = 1,
        period_type: str = "year",
    ) -> tuple[list[SchwabBarRecord], ProviderRequestMetadataResponse]:
        normalized_symbol = _normalize_symbol(symbol)
        start_ms = _date_to_epoch_ms(start_date)
        end_ms = _date_to_epoch_ms(end_date, end_of_day=True)
        query = {
            "symbol": normalized_symbol,
            "periodType": period_type,
            "frequencyType": frequency_type,
            "frequency": str(frequency),
            "startDate": str(start_ms),
            "endDate": str(end_ms),
            "needExtendedHoursData": "false",
            "needPreviousClose": "false",
        }
        endpoint = "/pricehistory"
        with httpx.Client(timeout=settings.schwab_api_timeout_seconds) as client:
            response = client.get(
                f"{settings.schwab_market_data_api_url}{endpoint}",
                params=query,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
            )
        if not response.is_success:
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "SCHWAB_PRICE_HISTORY_FAILED",
                    "provider_status_code": response.status_code,
                },
            )

        return (
            _parse_price_history_payload(response.json(), normalized_symbol),
            _price_history_request_metadata(
                normalized_symbol,
                start_date,
                end_date,
                frequency_type,
                frequency,
            ),
        )


def create_schwab_oauth_exchange(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    app_key: str,
    app_secret: str,
    refresh_token: str,
    redirect_uri: str,
) -> tuple[str, str]:
    expires_at = datetime.now(UTC) + timedelta(
        seconds=settings.schwab_oauth_exchange_ttl_seconds
    )
    token = secrets.token_urlsafe(32)
    exchange = SchwabOAuthExchange(
        app_key=app_key,
        app_secret=app_secret,
        refresh_token=refresh_token,
        redirect_uri=redirect_uri,
        supabase_user_id=profile.user_id,
        platform_account_id=platform_account_id,
        expires_at=expires_at,
    )
    with _oauth_exchange_store_lock:
        _prune_expired_oauth_exchanges()
        _oauth_exchange_store[token] = exchange
    return token, _timestamp(expires_at)


def consume_schwab_oauth_exchange(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    oauth_exchange_token: str,
) -> SchwabOAuthExchange:
    now = datetime.now(UTC)
    with _oauth_exchange_store_lock:
        _prune_expired_oauth_exchanges(now)
        exchange = _oauth_exchange_store.get(oauth_exchange_token)
        if exchange is None:
            raise HTTPException(
                status_code=422,
                detail="SCHWAB_OAUTH_EXCHANGE_TOKEN_INVALID",
            )
        if exchange.expires_at <= now:
            _oauth_exchange_store.pop(oauth_exchange_token, None)
            raise HTTPException(
                status_code=422,
                detail="SCHWAB_OAUTH_EXCHANGE_TOKEN_EXPIRED",
            )
        if (
            exchange.supabase_user_id != profile.user_id
            or exchange.platform_account_id != platform_account_id
        ):
            raise HTTPException(
                status_code=422,
                detail="SCHWAB_OAUTH_EXCHANGE_TOKEN_MISMATCH",
            )
        return _oauth_exchange_store.pop(oauth_exchange_token)


def _parse_account_numbers_payload(
    payload: Any,
) -> list[SchwabDiscoveredAccountResponse]:
    if not isinstance(payload, list):
        raise HTTPException(status_code=502, detail="SCHWAB_ACCOUNT_DISCOVERY_INVALID")

    accounts: list[SchwabDiscoveredAccountResponse] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        account_hash = _string_or_none(
            row.get("hashValue")
            or row.get("hash_value")
            or row.get("accountHash")
            or row.get("account_hash")
        )
        if account_hash is None:
            continue
        account_number = _string_or_none(
            row.get("accountNumber") or row.get("account_number")
        )
        last4 = account_number[-4:] if account_number else None
        display_name = (
            f"Schwab account ****{last4}"
            if last4
            else f"Schwab account {account_hash[:8]}"
        )
        accounts.append(
            SchwabDiscoveredAccountResponse(
                account_hash=account_hash,
                account_number_last4=last4,
                display_name=display_name,
            )
        )
    return accounts


def _parse_price_history_payload(
    payload: Any,
    symbol: str,
) -> list[SchwabBarRecord]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="SCHWAB_PRICE_HISTORY_INVALID")

    candles = payload.get("candles")
    if not isinstance(candles, list):
        raise HTTPException(status_code=502, detail="SCHWAB_PRICE_HISTORY_INVALID")

    bars: list[SchwabBarRecord] = []
    for candle in candles:
        if not isinstance(candle, dict):
            continue
        timestamp_ms = _int_or_none(candle.get("datetime"))
        close = _float_or_none(candle.get("close"))
        if timestamp_ms is None or close is None:
            continue
        timestamp = datetime.fromtimestamp(timestamp_ms / 1000, UTC)
        bars.append(
            SchwabBarRecord(
                symbol=symbol,
                timestamp=_timestamp(timestamp),
                close=close,
            )
        )
    return bars


def _price_history_request_metadata(
    symbol: str,
    start_date: str,
    end_date: str,
    frequency_type: str,
    frequency: int,
) -> ProviderRequestMetadataResponse:
    normalized_start = start_date.replace("-", "")
    normalized_end = end_date.replace("-", "")
    return ProviderRequestMetadataResponse(
        provider="SCHWAB",
        provider_environment="live",
        request_id=(
            f"schwab-price-history-live-{symbol.lower()}-"
            f"{frequency_type.lower()}-{frequency}-{normalized_start}-{normalized_end}"
        ),
        endpoint="/pricehistory",
        requested_at=_timestamp(datetime.now(UTC)),
        raw_payload_stored=False,
    )


def _date_to_epoch_ms(value: str, *, end_of_day: bool = False) -> int:
    try:
        parsed_date = datetime.fromisoformat(value).date()
    except ValueError as error:
        raise HTTPException(status_code=422, detail="SCHWAB_DATE_INVALID") from error
    hour = 23 if end_of_day else 0
    minute = 59 if end_of_day else 0
    second = 59 if end_of_day else 0
    timestamp = datetime(
        parsed_date.year,
        parsed_date.month,
        parsed_date.day,
        hour,
        minute,
        second,
        tzinfo=UTC,
    )
    return int(timestamp.timestamp() * 1000)


def _normalize_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not normalized or len(normalized) > 10:
        raise HTTPException(status_code=422, detail="SCHWAB_SYMBOL_INVALID")
    return normalized


def _sign_state(payload: dict[str, str]) -> str:
    secret = _state_secret()
    payload_json = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    payload_part = _base64url_encode(payload_json)
    signature = hmac.new(secret, payload_part.encode(), hashlib.sha256).digest()
    return f"{payload_part}.{_base64url_encode(signature)}"


def _verify_state(state: str) -> dict[str, Any]:
    secret = _state_secret()
    try:
        payload_part, signature_part = state.split(".", 1)
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail="SCHWAB_OAUTH_STATE_INVALID",
        ) from error

    expected_signature = hmac.new(
        secret,
        payload_part.encode(),
        hashlib.sha256,
    ).digest()
    try:
        actual_signature = _base64url_decode(signature_part)
        payload = json.loads(_base64url_decode(payload_part))
    except (binascii.Error, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(
            status_code=422,
            detail="SCHWAB_OAUTH_STATE_INVALID",
        ) from error
    if not hmac.compare_digest(actual_signature, expected_signature):
        raise HTTPException(status_code=422, detail="SCHWAB_OAUTH_STATE_INVALID")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="SCHWAB_OAUTH_STATE_INVALID")
    expires_at = _parse_timestamp(str(payload.get("expires_at", "")))
    if expires_at <= datetime.now(UTC):
        raise HTTPException(status_code=422, detail="SCHWAB_OAUTH_STATE_EXPIRED")
    return payload


def _state_secret() -> bytes:
    if not settings.broker_oauth_state_secret:
        raise HTTPException(
            status_code=503,
            detail="BROKER_OAUTH_STATE_SECRET_NOT_CONFIGURED",
        )
    return settings.broker_oauth_state_secret.encode()


def _hash_value(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _base64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _base64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(f"{value}{padding}")


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _parse_timestamp(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail="SCHWAB_OAUTH_STATE_INVALID",
        ) from error


def _string_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _prune_expired_oauth_exchanges(now: datetime | None = None) -> None:
    current_time = now or datetime.now(UTC)
    expired_tokens = [
        token
        for token, exchange in _oauth_exchange_store.items()
        if exchange.expires_at <= current_time
    ]
    for token in expired_tokens:
        _oauth_exchange_store.pop(token, None)
