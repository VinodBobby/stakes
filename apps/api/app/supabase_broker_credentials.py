from __future__ import annotations

from typing import Any

import httpx
from fastapi import HTTPException

from app.config import settings
from app.schemas import (
    BrokerCredentialResponse,
    CreateAlpacaBrokerCredentialRequest,
    UserProfileResponse,
)

BROKER_CREDENTIAL_COLUMNS = (
    "id,connected_broker_account_id,platform_account_id,provider,environment,"
    "credential_source,secret_last4,provider_account_id,status,is_default,"
    "last_validated_at,last_used_at,created_at"
)


def list_broker_credentials(
    profile: UserProfileResponse,
    platform_account_id: str,
) -> list[BrokerCredentialResponse]:
    _require_profile_store()
    with _client() as client:
        response = client.get(
            "/rest/v1/broker_credentials",
            params={
                "supabase_user_id": f"eq.{profile.user_id}",
                "platform_account_id": f"eq.{platform_account_id}",
                "select": BROKER_CREDENTIAL_COLUMNS,
                "order": "created_at.desc",
            },
        )
    _raise_credential_store_error(response)
    return [_credential_from_row(row) for row in response.json()]


def create_alpaca_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: CreateAlpacaBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    _require_profile_store()
    with _client() as client:
        response = client.post(
            "/rest/v1/rpc/create_alpaca_broker_credential",
            json={
                "p_supabase_user_id": profile.user_id,
                "p_platform_account_id": platform_account_id,
                "p_environment": request.environment,
                "p_nickname": request.nickname,
                "p_api_key": request.api_key.get_secret_value(),
                "p_api_secret": request.api_secret.get_secret_value(),
                "p_is_default": request.is_default,
            },
    )
    _raise_credential_store_error(response)
    return _credential_from_row(_single_row(response.json()))


def _client() -> httpx.Client:
    return httpx.Client(
        base_url=settings.supabase_url,
        timeout=settings.supabase_profile_timeout_seconds,
        headers={
            "apikey": settings.supabase_service_role_key,
            "Authorization": f"Bearer {settings.supabase_service_role_key}",
            "Content-Type": "application/json",
        },
    )


def _credential_from_row(row: dict[str, Any]) -> BrokerCredentialResponse:
    return BrokerCredentialResponse(
        id=row["id"],
        connected_broker_account_id=row["connected_broker_account_id"],
        platform_account_id=row["platform_account_id"],
        provider=row["provider"],
        environment=row["environment"],
        credential_source=row["credential_source"],
        secret_last4=row["secret_last4"],
        provider_account_id=row.get("provider_account_id"),
        status=row["status"],
        is_default=row["is_default"],
        last_validated_at=row.get("last_validated_at"),
        last_used_at=row.get("last_used_at"),
        created_at=row["created_at"],
    )


def _single_row(payload: Any) -> dict[str, Any]:
    if isinstance(payload, list) and payload:
        row = payload[0]
    else:
        row = payload
    if not isinstance(row, dict):
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_CREDENTIAL_STORE_UNAVAILABLE",
        )
    return row


def _require_profile_store() -> None:
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_CREDENTIAL_STORE_NOT_CONFIGURED",
        )


def _raise_credential_store_error(response: httpx.Response) -> None:
    if response.is_success:
        return
    raise HTTPException(
        status_code=503,
        detail="SUPABASE_CREDENTIAL_STORE_UNAVAILABLE",
    )
