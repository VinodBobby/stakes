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
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

from app.config import settings
from app.provider_adapters import (
    ProviderRequestPolicy,
    ProviderTransport,
    ProviderTransportError,
    ProviderTransportResponse,
    ProviderTransportResult,
    decode_provider_json,
    provider_http_detail,
)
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


@dataclass(frozen=True)
class SchwabAccountRecord:
    account_id: str
    currency: str
    equity: float
    cash: float
    buying_power: float
    status: str


@dataclass(frozen=True)
class SchwabPositionRecord:
    symbol: str
    quantity: float
    market_value: float
    average_entry_price: float | None = None
    data_status: str = "fresh"


@dataclass(frozen=True)
class SchwabOrderRecord:
    provider_order_id: str
    client_order_id: str | None
    account_hash: str
    symbol: str
    side: Literal["buy", "sell"]
    quantity: float
    filled_quantity: float
    filled_average_price: float | None
    status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    submitted_at: str
    filled_at: str | None


_oauth_exchange_store: dict[str, SchwabOAuthExchange] = {}
_oauth_exchange_store_lock = Lock()


def _schwab_transport_request(
    *,
    method: str,
    url: str,
    endpoint: str,
    headers: dict[str, str],
    params: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    form_body: dict[str, str] | None = None,
    request_id: str | None = None,
    failed_code: str,
    unavailable_code: str,
) -> ProviderTransportResult:
    def send(request_context) -> ProviderTransportResponse:
        request_kwargs: dict[str, Any] = {
            "headers": {**headers, **request_context.headers}
        }
        if params is not None:
            request_kwargs["params"] = params
        if json_body is not None:
            request_kwargs["json"] = json_body
        if form_body is not None:
            request_kwargs["data"] = form_body
        with httpx.Client(timeout=request_context.timeout_seconds) as client:
            response = getattr(client, request_context.method.lower())(
                url,
                **request_kwargs,
            )
        return ProviderTransportResponse(
            status_code=response.status_code,
            body=response.content,
            headers=dict(response.headers),
        )

    return ProviderTransport(
        ProviderRequestPolicy(timeout_seconds=settings.schwab_api_timeout_seconds)
    ).execute(
        provider="schwab",
        environment="live",
        method=method,
        endpoint=endpoint,
        send=send,
        request_id=request_id,
        failed_code=failed_code,
        unavailable_code=unavailable_code,
    )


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
    try:
        result = _schwab_transport_request(
            method="POST",
            url=settings.schwab_oauth_token_url,
            endpoint="/v1/oauth/token",
            form_body={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={
                "Authorization": f"Basic {auth_value}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            failed_code="SCHWAB_OAUTH_TOKEN_EXCHANGE_FAILED",
            unavailable_code="SCHWAB_OAUTH_TOKEN_EXCHANGE_UNAVAILABLE",
        )
        payload = decode_provider_json(
            result.response,
            invalid_response_code="SCHWAB_OAUTH_TOKEN_RESPONSE_INVALID",
            request_id=result.request_metadata.request_id,
        )
    except ProviderTransportError as error:
        raise HTTPException(
            status_code=error.http_status,
            detail=provider_http_detail(error),
        ) from error
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail(
                "SCHWAB_OAUTH_TOKEN_RESPONSE_INVALID",
                result.request_metadata.request_id,
            ),
        )
    access_token = _string_or_none(payload.get("access_token"))
    if not access_token:
        raise HTTPException(
            status_code=502,
            detail=_response_detail(
                "SCHWAB_OAUTH_ACCESS_TOKEN_MISSING",
                result.request_metadata.request_id,
            ),
        )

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
    try:
        result = _schwab_transport_request(
            method="POST",
            url=settings.schwab_oauth_token_url,
            endpoint="/v1/oauth/token",
            form_body={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            headers={
                "Authorization": f"Basic {auth_value}",
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            failed_code="SCHWAB_OAUTH_TOKEN_REFRESH_FAILED",
            unavailable_code="SCHWAB_OAUTH_TOKEN_REFRESH_UNAVAILABLE",
        )
        payload = decode_provider_json(
            result.response,
            invalid_response_code="SCHWAB_OAUTH_TOKEN_RESPONSE_INVALID",
            request_id=result.request_metadata.request_id,
        )
    except ProviderTransportError as error:
        raise HTTPException(
            status_code=error.http_status,
            detail=provider_http_detail(error),
        ) from error
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail(
                "SCHWAB_OAUTH_TOKEN_RESPONSE_INVALID",
                result.request_metadata.request_id,
            ),
        )
    access_token = _string_or_none(payload.get("access_token"))
    if not access_token:
        raise HTTPException(
            status_code=502,
            detail=_response_detail(
                "SCHWAB_OAUTH_ACCESS_TOKEN_MISSING",
                result.request_metadata.request_id,
            ),
        )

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
    accounts, _metadata = fetch_schwab_account_numbers_with_metadata(
        access_token=access_token
    )
    return accounts


def fetch_schwab_account_numbers_with_metadata(
    *,
    access_token: str,
) -> tuple[list[SchwabDiscoveredAccountResponse], ProviderRequestMetadataResponse]:
    endpoint = "/accounts/accountNumbers"
    try:
        result = _schwab_transport_request(
            method="GET",
            url=f"{settings.schwab_trader_api_url}{endpoint}",
            endpoint=endpoint,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
            failed_code="SCHWAB_ACCOUNT_DISCOVERY_FAILED",
            unavailable_code="SCHWAB_ACCOUNT_DISCOVERY_UNAVAILABLE",
        )
        payload = decode_provider_json(
            result.response,
            invalid_response_code="SCHWAB_ACCOUNT_DISCOVERY_INVALID",
            request_id=result.request_metadata.request_id,
        )
    except ProviderTransportError as error:
        raise HTTPException(
            status_code=error.http_status,
            detail=provider_http_detail(error),
        ) from error

    accounts = _parse_account_numbers_payload(
        payload,
        request_id=result.request_metadata.request_id,
    )
    if not accounts:
        raise HTTPException(
            status_code=502,
            detail=_response_detail(
                "SCHWAB_ACCOUNT_DISCOVERY_EMPTY",
                result.request_metadata.request_id,
            ),
        )
    return accounts, result.request_metadata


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
        try:
            result = _schwab_transport_request(
                method="GET",
                url=f"{settings.schwab_market_data_api_url}{endpoint}",
                endpoint=endpoint,
                params=query,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
                failed_code="SCHWAB_PRICE_HISTORY_FAILED",
                unavailable_code="SCHWAB_PRICE_HISTORY_UNAVAILABLE",
            )
            payload = decode_provider_json(
                result.response,
                invalid_response_code="SCHWAB_PRICE_HISTORY_RESPONSE_INVALID",
                request_id=result.request_metadata.request_id,
            )
        except ProviderTransportError as error:
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error

        return (
            _parse_price_history_payload(
                payload,
                normalized_symbol,
                request_id=result.request_metadata.request_id,
            ),
            result.request_metadata,
        )


class SchwabPortfolioGateway:
    def fetch_account_positions(
        self,
        *,
        access_token: str,
        account_hash: str,
    ) -> tuple[
        SchwabAccountRecord,
        list[SchwabPositionRecord],
        ProviderRequestMetadataResponse,
        list[str],
    ]:
        endpoint = f"/accounts/{account_hash}"
        try:
            result = _schwab_transport_request(
                method="GET",
                url=f"{settings.schwab_trader_api_url}{endpoint}",
                endpoint=endpoint,
                params={"fields": "positions"},
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
                failed_code="SCHWAB_ACCOUNT_SYNC_FAILED",
                unavailable_code="SCHWAB_ACCOUNT_SYNC_UNAVAILABLE",
            )
            payload = decode_provider_json(
                result.response,
                invalid_response_code="SCHWAB_ACCOUNT_RESPONSE_INVALID",
                request_id=result.request_metadata.request_id,
            )
        except ProviderTransportError as error:
            if error.provider_status_code == 404:
                raise HTTPException(
                    status_code=404,
                    detail=_response_detail(
                        "SCHWAB_ACCOUNT_NOT_FOUND",
                        error.request_id,
                    ),
                ) from error
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error

        account, positions, warnings = _account_positions_from_payload(
            payload,
            account_hash,
            request_id=result.request_metadata.request_id,
        )
        return (
            account,
            positions,
            result.request_metadata,
            warnings,
        )


class SchwabTradingGateway:
    def submit_order(
        self,
        *,
        access_token: str,
        account_hash: str,
        client_order_id: str,
        symbol: str,
        side: Literal["buy", "sell"],
        quantity: float,
        order_type: Literal["MARKET"] = "MARKET",
        duration: Literal["DAY"] = "DAY",
        session: Literal["NORMAL"] = "NORMAL",
    ) -> tuple[SchwabOrderRecord, ProviderRequestMetadataResponse]:
        if quantity <= 0:
            raise HTTPException(status_code=422, detail="SCHWAB_ORDER_QUANTITY_INVALID")
        normalized_symbol = _normalize_symbol(symbol)
        endpoint = f"/accounts/{account_hash}/orders"
        body = _equity_order_payload(
            symbol=normalized_symbol,
            side=side,
            quantity=quantity,
            order_type=order_type,
            duration=duration,
            session=session,
        )
        try:
            result = _schwab_transport_request(
                method="POST",
                url=f"{settings.schwab_trader_api_url}{endpoint}",
                endpoint=endpoint,
                json_body=body,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                failed_code="SCHWAB_ORDER_SUBMIT_FAILED",
                unavailable_code="SCHWAB_ORDER_SUBMIT_UNAVAILABLE",
            )
        except ProviderTransportError as error:
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error

        provider_order_id = _order_id_from_response(
            result.response,
            request_id=result.request_metadata.request_id,
        )
        record = SchwabOrderRecord(
            provider_order_id=provider_order_id,
            client_order_id=client_order_id,
            account_hash=account_hash,
            symbol=normalized_symbol,
            side=side,
            quantity=quantity,
            filled_quantity=0,
            filled_average_price=None,
            status="accepted",
            submitted_at=_timestamp(datetime.now(UTC)),
            filled_at=None,
        )
        return record, result.request_metadata

    def replace_order(
        self,
        *,
        access_token: str,
        account_hash: str,
        provider_order_id: str,
        symbol: str,
        side: Literal["buy", "sell"],
        quantity: float,
        order_type: Literal["MARKET"] = "MARKET",
        duration: Literal["DAY"] = "DAY",
        session: Literal["NORMAL"] = "NORMAL",
    ) -> ProviderRequestMetadataResponse:
        if quantity <= 0:
            raise HTTPException(status_code=422, detail="SCHWAB_ORDER_QUANTITY_INVALID")
        endpoint = f"/accounts/{account_hash}/orders/{provider_order_id}"
        body = _equity_order_payload(
            symbol=_normalize_symbol(symbol),
            side=side,
            quantity=quantity,
            order_type=order_type,
            duration=duration,
            session=session,
        )
        try:
            result = _schwab_transport_request(
                method="PUT",
                url=f"{settings.schwab_trader_api_url}{endpoint}",
                endpoint=endpoint,
                json_body=body,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                request_id=f"schwab-orders-replace-live-{provider_order_id}",
                failed_code="SCHWAB_ORDER_REPLACE_FAILED",
                unavailable_code="SCHWAB_ORDER_REPLACE_UNAVAILABLE",
            )
        except ProviderTransportError as error:
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error
        return result.request_metadata

    def cancel_order(
        self,
        *,
        access_token: str,
        account_hash: str,
        provider_order_id: str,
    ) -> ProviderRequestMetadataResponse:
        endpoint = f"/accounts/{account_hash}/orders/{provider_order_id}"
        try:
            result = _schwab_transport_request(
                method="DELETE",
                url=f"{settings.schwab_trader_api_url}{endpoint}",
                endpoint=endpoint,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
                request_id=f"schwab-orders-cancel-live-{provider_order_id}",
                failed_code="SCHWAB_ORDER_CANCEL_FAILED",
                unavailable_code="SCHWAB_ORDER_CANCEL_UNAVAILABLE",
            )
        except ProviderTransportError as error:
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error
        return result.request_metadata

    def fetch_order(
        self,
        *,
        access_token: str,
        account_hash: str,
        provider_order_id: str,
    ) -> tuple[SchwabOrderRecord, ProviderRequestMetadataResponse]:
        endpoint = f"/accounts/{account_hash}/orders/{provider_order_id}"
        try:
            result = _schwab_transport_request(
                method="GET",
                url=f"{settings.schwab_trader_api_url}{endpoint}",
                endpoint=endpoint,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/json",
                },
                request_id=f"schwab-orders-fetch-live-{provider_order_id}",
                failed_code="SCHWAB_ORDER_FETCH_FAILED",
                unavailable_code="SCHWAB_ORDER_FETCH_UNAVAILABLE",
            )
            payload = decode_provider_json(
                result.response,
                invalid_response_code="SCHWAB_ORDER_RESPONSE_INVALID",
                request_id=result.request_metadata.request_id,
            )
        except ProviderTransportError as error:
            if error.provider_status_code == 404:
                raise HTTPException(
                    status_code=404,
                    detail=_response_detail(
                        "PROVIDER_ORDER_NOT_FOUND",
                        error.request_id,
                    ),
                ) from error
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error

        return (
            _order_from_payload(
                payload,
                account_hash,
                request_id=result.request_metadata.request_id,
            ),
            result.request_metadata,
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
    *,
    request_id: str | None = None,
) -> list[SchwabDiscoveredAccountResponse]:
    if not isinstance(payload, list):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_ACCOUNT_DISCOVERY_INVALID", request_id),
        )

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
    *,
    request_id: str | None = None,
) -> list[SchwabBarRecord]:
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_PRICE_HISTORY_INVALID", request_id),
        )

    candles = payload.get("candles")
    if not isinstance(candles, list):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_PRICE_HISTORY_INVALID", request_id),
        )

    bars: list[SchwabBarRecord] = []
    for candle in candles:
        if not isinstance(candle, dict):
            raise HTTPException(
                status_code=502,
                detail=_response_detail("SCHWAB_PRICE_HISTORY_INVALID", request_id),
            )
        timestamp_ms = _int_or_none(candle.get("datetime"))
        close = _float_or_none(candle.get("close"))
        if timestamp_ms is None or close is None:
            raise HTTPException(
                status_code=502,
                detail=_response_detail("SCHWAB_PRICE_HISTORY_INVALID", request_id),
            )
        timestamp = datetime.fromtimestamp(timestamp_ms / 1000, UTC)
        bars.append(
            SchwabBarRecord(
                symbol=symbol,
                timestamp=_timestamp(timestamp),
                close=close,
            )
        )
    return bars


def _account_positions_from_payload(
    payload: Any,
    account_hash: str,
    *,
    request_id: str | None = None,
) -> tuple[SchwabAccountRecord, list[SchwabPositionRecord], list[str]]:
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_ACCOUNT_RESPONSE_INVALID", request_id),
        )

    securities_account = payload.get("securitiesAccount")
    if not isinstance(securities_account, dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_ACCOUNT_RESPONSE_INVALID", request_id),
        )

    balances = _account_balances(securities_account)
    account = SchwabAccountRecord(
        account_id=str(securities_account.get("accountNumber") or account_hash),
        currency="USD",
        equity=_balance_value(
            balances,
            "liquidationValue",
            "accountValue",
            "currentLiquidationValue",
        ),
        cash=_balance_value(
            balances,
            "cashBalance",
            "cashAvailableForTrading",
            "cashAvailableForWithdrawal",
        ),
        buying_power=_balance_value(
            balances,
            "buyingPower",
            "cashAvailableForTrading",
            "cashBalance",
        ),
        status=str(securities_account.get("type") or "UNKNOWN"),
    )
    positions, warnings = _positions_from_payload(
        securities_account,
        request_id=request_id,
    )
    return account, positions, warnings


def _account_balances(securities_account: dict[str, Any]) -> dict[str, Any]:
    for key in ("currentBalances", "projectedBalances", "initialBalances"):
        balances = securities_account.get(key)
        if isinstance(balances, dict):
            return balances
    return {}


def _balance_value(balances: dict[str, Any], *keys: str) -> float:
    for key in keys:
        value = _float_or_none(balances.get(key))
        if value is not None:
            return value
    return 0


def _positions_from_payload(
    securities_account: dict[str, Any],
    *,
    request_id: str | None = None,
) -> tuple[list[SchwabPositionRecord], list[str]]:
    rows = securities_account.get("positions") or []
    if not isinstance(rows, list):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_ACCOUNT_RESPONSE_INVALID", request_id),
        )

    positions: list[SchwabPositionRecord] = []
    warnings: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        instrument = row.get("instrument")
        if not isinstance(instrument, dict):
            warnings.append("SCHWAB_POSITION_INSTRUMENT_MISSING")
            continue
        asset_type = str(instrument.get("assetType") or "").upper()
        if asset_type and asset_type != "EQUITY":
            warnings.append(f"SCHWAB_POSITION_ASSET_UNSUPPORTED:{asset_type}")
            continue
        symbol = _string_or_none(instrument.get("symbol"))
        if symbol is None:
            warnings.append("SCHWAB_POSITION_SYMBOL_MISSING")
            continue
        long_quantity = _float_or_none(row.get("longQuantity")) or 0
        short_quantity = _float_or_none(row.get("shortQuantity")) or 0
        quantity = long_quantity - short_quantity
        positions.append(
            SchwabPositionRecord(
                symbol=_normalize_symbol(symbol),
                quantity=quantity,
                market_value=_float_or_none(row.get("marketValue")) or 0,
                average_entry_price=_float_or_none(
                    row.get("averagePrice") or row.get("averageLongPrice")
                ),
                data_status="fresh",
            )
        )
    return positions, warnings


def _equity_order_payload(
    *,
    symbol: str,
    side: Literal["buy", "sell"],
    quantity: float,
    order_type: Literal["MARKET"],
    duration: Literal["DAY"],
    session: Literal["NORMAL"],
) -> dict[str, Any]:
    return {
        "orderType": order_type,
        "session": session,
        "duration": duration,
        "orderStrategyType": "SINGLE",
        "orderLegCollection": [
            {
                "instruction": "BUY" if side == "buy" else "SELL",
                "quantity": quantity,
                "instrument": {
                    "symbol": symbol,
                    "assetType": "EQUITY",
                },
            }
        ],
    }


def _provider_order_id_or_none(value: Any) -> str | None:
    if not isinstance(value, int | str) or isinstance(value, bool):
        return None
    normalized = str(value).strip()
    return normalized or None


def _order_from_payload(
    payload: Any,
    account_hash: str,
    *,
    request_id: str | None = None,
) -> SchwabOrderRecord:
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_ORDER_RESPONSE_INVALID", request_id),
        )

    leg = _first_order_leg(payload, request_id=request_id)
    raw_provider_order_id = payload.get("orderId")
    if raw_provider_order_id is None:
        raw_provider_order_id = payload.get("order_id")
    provider_order_id = _provider_order_id_or_none(raw_provider_order_id)
    if not provider_order_id:
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_ORDER_ID_MISSING", request_id),
        )
    symbol = _normalize_symbol(str(_nested(leg, "instrument", "symbol") or ""))
    side = _side_from_instruction(str(leg.get("instruction") or ""))
    quantity = _float_or_none(leg.get("quantity")) or 0
    filled_quantity = _float_or_none(payload.get("filledQuantity")) or 0
    submitted_at = _string_or_none(payload.get("enteredTime")) or _timestamp(
        datetime.now(UTC)
    )
    return SchwabOrderRecord(
        provider_order_id=provider_order_id,
        client_order_id=_string_or_none(payload.get("clientOrderId")),
        account_hash=account_hash,
        symbol=symbol,
        side=side,
        quantity=quantity,
        filled_quantity=filled_quantity,
        filled_average_price=_float_or_none(
            payload.get("averageFillPrice") or payload.get("price")
        ),
        status=_map_order_status(str(payload.get("status") or "")),
        submitted_at=submitted_at,
        filled_at=_string_or_none(payload.get("closeTime")),
    )


def _first_order_leg(
    payload: dict[str, Any], *, request_id: str | None = None
) -> dict[str, Any]:
    legs = payload.get("orderLegCollection")
    if not isinstance(legs, list) or not legs or not isinstance(legs[0], dict):
        raise HTTPException(
            status_code=502,
            detail=_response_detail("SCHWAB_ORDER_RESPONSE_INVALID", request_id),
        )
    return legs[0]


def _nested(payload: dict[str, Any], *keys: str) -> Any:
    current: Any = payload
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _side_from_instruction(instruction: str) -> Literal["buy", "sell"]:
    normalized = instruction.upper()
    if "SELL" in normalized:
        return "sell"
    return "buy"


def _map_order_status(
    status: str,
) -> Literal["accepted", "filled", "partially_filled", "rejected", "cancelled"]:
    normalized = status.upper()
    if normalized == "FILLED":
        return "filled"
    if normalized in {"PARTIAL_FILL", "PARTIALLY_FILLED"}:
        return "partially_filled"
    if normalized in {"REJECTED", "EXPIRED"}:
        return "rejected"
    if normalized in {"CANCELED", "CANCELLED"}:
        return "cancelled"
    return "accepted"


def _order_id_from_response(
    response: ProviderTransportResponse,
    *,
    request_id: str | None = None,
) -> str:
    location = response.headers.get("Location") or response.headers.get("location")
    if location:
        provider_order_id = _provider_order_id_or_none(
            location.rstrip("/").split("/")[-1]
        )
        if provider_order_id is not None:
            return provider_order_id
    if response.body:
        try:
            payload = decode_provider_json(
                response,
                invalid_response_code="SCHWAB_ORDER_RESPONSE_INVALID",
                request_id=request_id,
            )
        except ProviderTransportError as error:
            raise HTTPException(
                status_code=error.http_status,
                detail=provider_http_detail(error),
            ) from error
        if isinstance(payload, dict):
            raw_order_id = payload.get("orderId")
            if raw_order_id is None:
                raw_order_id = payload.get("order_id")
            provider_order_id = _provider_order_id_or_none(raw_order_id)
            if provider_order_id is not None:
                return provider_order_id
    raise HTTPException(
        status_code=502,
        detail=_response_detail("SCHWAB_ORDER_ID_MISSING", request_id),
    )


def _response_detail(
    code: str,
    request_id: str | None = None,
    **fields: str | int,
) -> dict[str, str | int]:
    detail: dict[str, str | int] = {"code": code, **fields}
    if request_id is not None:
        detail["request_id"] = request_id
    return detail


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
