from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import RLock
from typing import Any
from uuid import uuid4

import httpx
from fastapi import HTTPException

from app.alpaca import (
    AlpacaRequestError,
    validate_alpaca_account_credentials,
)
from app.config import settings
from app.demo import is_demo_mode_enabled
from app.robinhood_crypto import discover_robinhood_crypto_accounts
from app.schemas import (
    AlpacaRequestMetadataResponse,
    BrokerCredentialResponse,
    BrokerCredentialValidationResponse,
    CreateAlpacaBrokerCredentialRequest,
    CreateRobinhoodBrokerCredentialRequest,
    CreateRobinhoodBrokerCredentialsRequest,
    CreateSchwabBrokerCredentialRequest,
    CreateSchwabBrokerCredentialsRequest,
    ProviderRequestMetadataResponse,
    UserProfileResponse,
    ValidateAlpacaBrokerCredentialRequest,
)

BROKER_CREDENTIAL_COLUMNS = (
    "id,connected_broker_account_id,platform_account_id,provider,environment,"
    "credential_source,secret_last4,provider_account_id,status,is_default,"
    "last_validated_at,last_used_at,created_at"
)

VALIDATION_COLUMNS = (
    "id,platform_account_id,connected_broker_account_id,broker_credential_id,"
    "provider,environment,outcome,provider_account_id,provider_status,"
    "provider_status_code,error_category,request_metadata,created_at"
)


@dataclass(frozen=True)
class BrokerCredentialSecretMaterial:
    broker_credential_id: str
    connected_broker_account_id: str
    provider: str
    environment: str
    provider_account_id: str | None
    status: str
    is_default: bool
    primary_key: str
    secondary_secret: str


_local_broker_credential_store: dict[tuple[str, str], list[dict[str, Any]]] = {}
_local_broker_credential_store_lock = RLock()


def _local_store_enabled() -> bool:
    return settings.auth_mode == "local" and is_demo_mode_enabled()


def _local_rows(
    profile: UserProfileResponse,
    platform_account_id: str,
) -> list[dict[str, Any]]:
    with _local_broker_credential_store_lock:
        return list(
            _local_broker_credential_store.get(
                (profile.user_id, platform_account_id),
                [],
            )
        )


def _create_local_alpaca_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: CreateAlpacaBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    """Store local demo credentials without contacting a live broker.

    Local auth is used only for the paper-trading UI and keeps the secret in
    process memory. Production continues to use the Supabase vault path.
    """
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "connected_broker_account_id": str(uuid4()),
        "platform_account_id": platform_account_id,
        "provider": "alpaca",
        "environment": request.environment,
        "credential_source": "user_supplied",
        "secret_last4": request.api_key.get_secret_value()[-4:],
        "provider_account_id": None,
        "status": "pending_validation",
        "is_default": request.is_default,
        "last_validated_at": None,
        "last_used_at": None,
        "created_at": now,
        "primary_key": request.api_key.get_secret_value(),
        "secondary_secret": request.api_secret.get_secret_value(),
        "nickname": request.nickname,
    }
    store_key = (profile.user_id, platform_account_id)
    with _local_broker_credential_store_lock:
        rows = _local_broker_credential_store.setdefault(store_key, [])
        if request.is_default:
            for existing in rows:
                if (
                    existing["provider"] == row["provider"]
                    and existing["environment"] == row["environment"]
                ):
                    existing["is_default"] = False
        rows.insert(0, row)
    return _credential_from_row(row)


def list_broker_credentials(
    profile: UserProfileResponse,
    platform_account_id: str,
) -> list[BrokerCredentialResponse]:
    if _local_store_enabled():
        return [
            _credential_from_row(row)
            for row in _local_rows(profile, platform_account_id)
        ]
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


def get_broker_credential_secret_material(
    profile: UserProfileResponse,
    platform_account_id: str,
    *,
    broker_credential_id: str | None = None,
    connected_broker_account_id: str | None = None,
    provider: str | None = None,
    environment: str | None = None,
) -> BrokerCredentialSecretMaterial:
    if _local_store_enabled():
        rows = _local_rows(profile, platform_account_id)
        row = next(
            (
                candidate
                for candidate in rows
                if (
                    broker_credential_id is None
                    or candidate["id"] == broker_credential_id
                )
                and (
                    connected_broker_account_id is None
                    or candidate["connected_broker_account_id"]
                    == connected_broker_account_id
                )
                and (provider is None or candidate["provider"] == provider)
                and (environment is None or candidate["environment"] == environment)
            ),
            None,
        )
        if row is None:
            raise HTTPException(
                status_code=404,
                detail="BROKER_CREDENTIAL_SECRET_MATERIAL_NOT_FOUND",
            )
        return _secret_material_from_row(row)
    _require_profile_store()
    with _client() as client:
        response = client.post(
            "/rest/v1/rpc/get_broker_credential_secret_material",
            json={
                "p_supabase_user_id": profile.user_id,
                "p_platform_account_id": platform_account_id,
                "p_broker_credential_id": broker_credential_id,
                "p_connected_broker_account_id": connected_broker_account_id,
                "p_provider": provider,
                "p_environment": environment,
            },
        )
    _raise_credential_store_error(response)
    row = _optional_single_row(response.json())
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="BROKER_CREDENTIAL_SECRET_MATERIAL_NOT_FOUND",
        )
    return _secret_material_from_row(row)


def validate_alpaca_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: ValidateAlpacaBrokerCredentialRequest,
) -> BrokerCredentialValidationResponse:
    if _local_store_enabled():
        raise HTTPException(
            status_code=503,
            detail="LOCAL_PROVIDER_VALIDATION_UNAVAILABLE",
        )
    result = _validate_alpaca_values(request)
    return _record_validation(
        profile=profile,
        platform_account_id=platform_account_id,
        connected_broker_account_id=None,
        broker_credential_id=None,
        provider="alpaca",
        environment=request.environment,
        validation=result,
    )


def validate_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
) -> BrokerCredentialValidationResponse:
    if _local_store_enabled():
        raise HTTPException(
            status_code=503,
            detail="LOCAL_PROVIDER_VALIDATION_UNAVAILABLE",
        )
    material = get_broker_credential_secret_material(
        profile,
        platform_account_id,
        broker_credential_id=broker_credential_id,
    )
    if material.provider == "alpaca":
        validation = _validate_alpaca_secret_material(material)
    elif material.provider == "robinhood":
        if material.environment != "live":
            raise HTTPException(
                status_code=422,
                detail="BROKER_CREDENTIAL_VALIDATION_UNSUPPORTED",
            )
        if not material.provider_account_id:
            raise HTTPException(
                status_code=422,
                detail="ROBINHOOD_ACCOUNT_NUMBER_REQUIRED",
            )
        validation = _validate_robinhood_secret_material(material)
    else:
        raise HTTPException(
            status_code=422,
            detail="BROKER_CREDENTIAL_VALIDATION_UNSUPPORTED",
        )
    attempt = _record_validation(
        profile=profile,
        platform_account_id=platform_account_id,
        connected_broker_account_id=material.connected_broker_account_id,
        broker_credential_id=material.broker_credential_id,
        provider=material.provider,
        environment=material.environment,
        validation=validation,
    )
    if validation["outcome"] == "validated":
        _mark_broker_credential_validated(
            profile=profile,
            platform_account_id=platform_account_id,
            material=material,
            validated_at=validation["requested_at"],
        )
    return attempt


def create_alpaca_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: CreateAlpacaBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    if _local_store_enabled():
        return _create_local_alpaca_broker_credential(
            profile,
            platform_account_id,
            request,
        )
    credential = _create_pending_broker_credential(
        profile=profile,
        platform_account_id=platform_account_id,
        provider="alpaca",
        environment=request.environment,
        nickname=request.nickname,
        primary_key=request.api_key.get_secret_value(),
        secondary_secret=request.api_secret.get_secret_value(),
        provider_account_id=None,
        display_metadata={"credential_kind": "alpaca_api_key"},
        is_default=request.is_default,
    )
    validation = _validate_alpaca_values(
        ValidateAlpacaBrokerCredentialRequest(
            environment=request.environment,
            api_key=request.api_key.get_secret_value(),
            api_secret=request.api_secret.get_secret_value(),
        )
    )
    if validation["outcome"] != "validated":
        _record_validation(
            profile=profile,
            platform_account_id=platform_account_id,
            connected_broker_account_id=credential.connected_broker_account_id,
            broker_credential_id=credential.id,
            provider="alpaca",
            environment=request.environment,
            validation=validation,
        )
        return credential

    _mark_broker_credential_validated(
        profile=profile,
        platform_account_id=platform_account_id,
        material=BrokerCredentialSecretMaterial(
            broker_credential_id=credential.id,
            connected_broker_account_id=credential.connected_broker_account_id,
            provider="alpaca",
            environment=request.environment,
            provider_account_id=validation["provider_account_id"],
            status="pending_validation",
            is_default=credential.is_default,
            primary_key=request.api_key.get_secret_value(),
            secondary_secret=request.api_secret.get_secret_value(),
        ),
        validated_at=validation["requested_at"],
    )
    _record_validation(
        profile=profile,
        platform_account_id=platform_account_id,
        connected_broker_account_id=credential.connected_broker_account_id,
        broker_credential_id=credential.id,
        provider="alpaca",
        environment=request.environment,
        validation=validation,
    )
    return credential.model_copy(
        update={
            "provider_account_id": validation["provider_account_id"],
            "status": "active",
            "readiness_status": "validated",
            "validation_status": "validated",
            "sync_status": "ready",
            "execution_status": "ready",
            "last_validated_at": validation["requested_at"],
        }
    )


def create_schwab_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: CreateSchwabBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    return _create_schwab_pending_broker_credential(
        profile=profile,
        platform_account_id=platform_account_id,
        environment=request.environment,
        nickname=request.nickname,
        app_key=request.app_key.get_secret_value(),
        app_secret=request.app_secret.get_secret_value(),
        refresh_token=request.refresh_token.get_secret_value(),
        redirect_uri=request.redirect_uri,
        account_hash=request.account_hash,
        is_default=request.is_default,
    )


def create_schwab_broker_credentials(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: CreateSchwabBrokerCredentialsRequest,
) -> list[BrokerCredentialResponse]:
    account_hashes = [account.account_hash for account in request.accounts]
    if len(set(account_hashes)) != len(account_hashes):
        raise HTTPException(
            status_code=422,
            detail="DUPLICATE_SCHWAB_ACCOUNT_HASH",
        )

    default_account_hash = request.default_account_hash or account_hashes[0]
    if default_account_hash not in set(account_hashes):
        raise HTTPException(
            status_code=422,
            detail="DEFAULT_SCHWAB_ACCOUNT_NOT_SELECTED",
        )

    app_key = request.app_key.get_secret_value()
    app_secret = request.app_secret.get_secret_value()
    refresh_token = request.refresh_token.get_secret_value()
    return [
        _create_schwab_pending_broker_credential(
            profile=profile,
            platform_account_id=platform_account_id,
            environment=request.environment,
            nickname=account.nickname or request.nickname,
            app_key=app_key,
            app_secret=app_secret,
            refresh_token=refresh_token,
            redirect_uri=request.redirect_uri,
            account_hash=account.account_hash,
            is_default=account.account_hash == default_account_hash,
        )
        for account in request.accounts
    ]


def _create_schwab_pending_broker_credential(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    environment: str,
    nickname: str,
    app_key: str,
    app_secret: str,
    refresh_token: str,
    redirect_uri: str,
    account_hash: str,
    is_default: bool,
) -> BrokerCredentialResponse:
    return _create_pending_broker_credential(
        profile=profile,
        platform_account_id=platform_account_id,
        provider="schwab",
        environment=environment,
        nickname=nickname,
        primary_key=app_key,
        secondary_secret=json.dumps(
            {
                "app_secret": app_secret,
                "refresh_token": refresh_token,
            },
            sort_keys=True,
        ),
        provider_account_id=account_hash,
        display_metadata={
            "redirect_uri": redirect_uri,
            "account_hash": account_hash,
            "credential_kind": "oauth_refresh_token",
        },
        is_default=is_default,
    )


def create_robinhood_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: CreateRobinhoodBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    return _create_robinhood_pending_broker_credential(
        profile=profile,
        platform_account_id=platform_account_id,
        environment=request.environment,
        nickname=request.nickname,
        api_key=request.api_key.get_secret_value(),
        base64_private_key=request.base64_private_key.get_secret_value(),
        account_number=request.account_number,
        api_version=request.api_version,
        is_default=request.is_default,
    )


def create_robinhood_broker_credentials(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: CreateRobinhoodBrokerCredentialsRequest,
) -> list[BrokerCredentialResponse]:
    account_numbers = [account.account_number for account in request.accounts]
    if len(set(account_numbers)) != len(account_numbers):
        raise HTTPException(
            status_code=422,
            detail="DUPLICATE_ROBINHOOD_ACCOUNT_NUMBER",
        )

    default_account_number = request.default_account_number or account_numbers[0]
    if default_account_number not in set(account_numbers):
        raise HTTPException(
            status_code=422,
            detail="DEFAULT_ROBINHOOD_ACCOUNT_NOT_SELECTED",
        )

    api_key = request.api_key.get_secret_value()
    base64_private_key = request.base64_private_key.get_secret_value()
    return [
        _create_robinhood_pending_broker_credential(
            profile=profile,
            platform_account_id=platform_account_id,
            environment=request.environment,
            nickname=account.nickname or request.nickname,
            api_key=api_key,
            base64_private_key=base64_private_key,
            account_number=account.account_number,
            api_version=request.api_version,
            is_default=account.account_number == default_account_number,
        )
        for account in request.accounts
    ]


def _create_robinhood_pending_broker_credential(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    environment: str,
    nickname: str,
    api_key: str,
    base64_private_key: str,
    account_number: str,
    api_version: str,
    is_default: bool,
) -> BrokerCredentialResponse:
    return _create_pending_broker_credential(
        profile=profile,
        platform_account_id=platform_account_id,
        provider="robinhood",
        environment=environment,
        nickname=nickname,
        primary_key=api_key,
        secondary_secret=base64_private_key,
        provider_account_id=account_number,
        display_metadata={
            "account_number": account_number,
            "api_version": api_version,
            "credential_kind": "crypto_signing_key",
        },
        is_default=is_default,
    )


def _create_pending_broker_credential(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    provider: str,
    environment: str,
    nickname: str,
    primary_key: str,
    secondary_secret: str,
    provider_account_id: str | None,
    display_metadata: dict[str, Any],
    is_default: bool,
) -> BrokerCredentialResponse:
    _require_profile_store()
    with _client() as client:
        response = client.post(
            "/rest/v1/rpc/create_broker_credential",
            json={
                "p_supabase_user_id": profile.user_id,
                "p_platform_account_id": platform_account_id,
                "p_provider": provider,
                "p_environment": environment,
                "p_nickname": nickname,
                "p_primary_key": primary_key,
                "p_secondary_secret": secondary_secret,
                "p_is_default": is_default,
                "p_provider_account_id": provider_account_id,
                "p_status": "pending_validation",
                "p_display_metadata": display_metadata,
            },
        )
    _raise_credential_store_error(response)
    return _credential_from_row(_single_row(response.json()))


def _validate_alpaca_values(
    request: ValidateAlpacaBrokerCredentialRequest,
) -> dict[str, Any]:
    try:
        account, metadata = validate_alpaca_account_credentials(
            api_key=request.api_key.get_secret_value(),
            api_secret=request.api_secret.get_secret_value(),
            environment=request.environment,
        )
    except AlpacaRequestError as error:
        metadata = _validation_request_metadata(request.environment)
        return {
            "outcome": "failed",
            "provider_account_id": None,
            "provider_status": None,
            "provider_status_code": error.provider_status_code,
            "error_category": _validation_error_category(error),
            "request_metadata": metadata,
            "requested_at": metadata.requested_at,
        }

    return {
        "outcome": "validated",
        "provider_account_id": account.account_id,
        "provider_status": account.status,
        "provider_status_code": None,
        "error_category": None,
        "request_metadata": metadata,
        "requested_at": metadata.requested_at,
    }


def _validate_alpaca_secret_material(
    material: BrokerCredentialSecretMaterial,
) -> dict[str, Any]:
    validation = _validate_alpaca_values(
        ValidateAlpacaBrokerCredentialRequest(
            environment=material.environment,
            api_key=material.primary_key,
            api_secret=material.secondary_secret,
        )
    )
    if (
        validation["outcome"] == "validated"
        and material.provider_account_id
        and validation["provider_account_id"] != material.provider_account_id
    ):
        return {
            **validation,
            "outcome": "failed",
            "provider_account_id": material.provider_account_id,
            "error_category": "account_mismatch",
        }
    return validation


def _validate_robinhood_secret_material(
    material: BrokerCredentialSecretMaterial,
) -> dict[str, Any]:
    metadata = _robinhood_validation_request_metadata()
    try:
        discovery = discover_robinhood_crypto_accounts(
            api_key=material.primary_key,
            base64_private_key=material.secondary_secret,
        )
        if discovery.request_metadata:
            metadata = discovery.request_metadata[-1]
    except HTTPException as error:
        provider_status_code = _provider_status_code_from_http_exception(error)
        return {
            "outcome": "failed",
            "provider_account_id": material.provider_account_id,
            "provider_status": None,
            "provider_status_code": provider_status_code,
            "error_category": _robinhood_validation_error_category(
                error,
                provider_status_code,
            ),
            "request_metadata": metadata,
            "requested_at": metadata.requested_at,
        }

    account = next(
        (
            discovered_account
            for discovered_account in discovery.accounts
            if discovered_account.account_number == material.provider_account_id
        ),
        None,
    )
    if account is None:
        return {
            "outcome": "failed",
            "provider_account_id": material.provider_account_id,
            "provider_status": None,
            "provider_status_code": 404,
            "error_category": "not_found",
            "request_metadata": metadata,
            "requested_at": metadata.requested_at,
        }

    if account.status.lower() != "active":
        return {
            "outcome": "failed",
            "provider_account_id": account.account_number,
            "provider_status": account.status,
            "provider_status_code": None,
            "error_category": "account_unavailable",
            "request_metadata": metadata,
            "requested_at": metadata.requested_at,
        }

    return {
        "outcome": "validated",
        "provider_account_id": account.account_number,
        "provider_status": account.status,
        "provider_status_code": None,
        "error_category": None,
        "request_metadata": metadata,
        "requested_at": metadata.requested_at,
    }


def _robinhood_validation_request_metadata() -> ProviderRequestMetadataResponse:
    return ProviderRequestMetadataResponse(
        provider="ROBINHOOD",
        provider_environment="live",
        request_id="robinhood-crypto-live-get-credential-validation",
        endpoint="/api/v2/crypto/trading/accounts/?limit=100",
        requested_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        raw_payload_stored=False,
    )


def _provider_status_code_from_http_exception(error: HTTPException) -> int | None:
    if isinstance(error.detail, dict):
        provider_status_code = error.detail.get("provider_status_code")
        if isinstance(provider_status_code, int):
            return provider_status_code
    return None


def _robinhood_validation_error_category(
    error: HTTPException,
    provider_status_code: int | None,
) -> str:
    if provider_status_code in {401, 403}:
        return "invalid_credentials"
    if provider_status_code == 404:
        return "not_found"
    if error.status_code == 422:
        return "invalid_credentials"
    if error.status_code == 503:
        return "provider_unavailable"
    return "provider_error"


def _validation_request_metadata(
    environment: str,
) -> AlpacaRequestMetadataResponse:
    provider_environment = "paper" if environment == "paper" else "real"
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=provider_environment,
        request_id=f"alpaca-account-{provider_environment}-credential-validation",
        endpoint="/v2/account",
        requested_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        raw_payload_stored=False,
    )


def _record_validation(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    connected_broker_account_id: str | None,
    broker_credential_id: str | None,
    provider: str,
    environment: str,
    validation: dict[str, Any],
) -> BrokerCredentialValidationResponse:
    _require_profile_store()
    metadata = validation["request_metadata"]
    with _client() as client:
        response = client.post(
            "/rest/v1/broker_credential_validations",
            params={"select": VALIDATION_COLUMNS},
            json={
                "supabase_user_id": profile.user_id,
                "platform_account_id": platform_account_id,
                "connected_broker_account_id": connected_broker_account_id,
                "broker_credential_id": broker_credential_id,
                "provider": provider,
                "environment": environment,
                "outcome": validation["outcome"],
                "provider_account_id": validation["provider_account_id"],
                "provider_status": validation["provider_status"],
                "provider_status_code": validation["provider_status_code"],
                "error_category": validation["error_category"],
                "request_metadata": metadata.model_dump(mode="json"),
            },
            headers={"Prefer": "return=representation"},
        )
    _raise_credential_store_error(response)
    return _validation_from_row(_single_row(response.json()))


def _mark_broker_credential_validated(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    material: BrokerCredentialSecretMaterial,
    validated_at: str,
) -> None:
    update_body = {
        "status": "active",
        "last_validated_at": validated_at,
        "updated_by": profile.user_id,
    }
    if material.provider_account_id is not None:
        update_body["provider_account_id"] = material.provider_account_id
    with _client() as client:
        credential_response = client.patch(
            "/rest/v1/broker_credentials",
            params={
                "id": f"eq.{material.broker_credential_id}",
                "supabase_user_id": f"eq.{profile.user_id}",
                "platform_account_id": f"eq.{platform_account_id}",
            },
            json=update_body,
        )
        account_response = client.patch(
            "/rest/v1/connected_broker_accounts",
            params={
                "id": f"eq.{material.connected_broker_account_id}",
                "supabase_user_id": f"eq.{profile.user_id}",
                "platform_account_id": f"eq.{platform_account_id}",
            },
            json=update_body,
        )
    _raise_credential_store_error(credential_response)
    _raise_credential_store_error(account_response)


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
    provider = row["provider"]
    environment = row["environment"]
    status = row["status"]
    provider_account_id = row.get("provider_account_id")
    return BrokerCredentialResponse(
        id=row["id"],
        connected_broker_account_id=row["connected_broker_account_id"],
        platform_account_id=row["platform_account_id"],
        provider=provider,
        environment=environment,
        credential_source=row["credential_source"],
        secret_last4=row["secret_last4"],
        provider_account_id=provider_account_id,
        status=status,
        readiness_status=_credential_readiness_status(provider, status),
        validation_status=_credential_validation_status(provider, status),
        sync_status=_credential_sync_status(
            provider,
            environment,
            status,
            provider_account_id,
        ),
        execution_status=_credential_execution_status(
            provider,
            environment,
            status,
        ),
        is_default=row["is_default"],
        last_validated_at=row.get("last_validated_at"),
        last_used_at=row.get("last_used_at"),
        created_at=row["created_at"],
    )


def _credential_readiness_status(provider: str, status: str) -> str:
    if status in {"invalid", "revoked", "rotated"}:
        return status
    if provider in {"alpaca", "robinhood"} and status == "active":
        return "validated"
    return "stored"


def _credential_validation_status(provider: str, status: str) -> str:
    if status == "invalid":
        return "failed"
    if status in {"revoked", "rotated"}:
        return status
    if provider in {"alpaca", "robinhood"}:
        return "validated" if status == "active" else "pending"
    return "unavailable"


def _credential_sync_status(
    provider: str,
    environment: str,
    status: str,
    provider_account_id: str | None,
) -> str:
    if status in {"invalid", "revoked", "rotated"}:
        return "disabled"
    if provider == "schwab" and environment == "live" and provider_account_id:
        return "ready"
    if provider == "alpaca" and environment == "paper":
        return "ready" if status == "active" else "pending_validation"
    return "unavailable"


def _credential_execution_status(
    provider: str,
    environment: str,
    status: str,
) -> str:
    if status in {"invalid", "revoked", "rotated"}:
        return "disabled"
    if provider == "alpaca" and environment == "paper":
        return "ready" if status == "active" else "pending_validation"
    return "unavailable"


def _validation_from_row(row: dict[str, Any]) -> BrokerCredentialValidationResponse:
    return BrokerCredentialValidationResponse(
        id=row["id"],
        platform_account_id=row["platform_account_id"],
        connected_broker_account_id=row.get("connected_broker_account_id"),
        broker_credential_id=row.get("broker_credential_id"),
        provider=row["provider"],
        environment=row["environment"],
        outcome=row["outcome"],
        provider_account_id=row.get("provider_account_id"),
        provider_status=row.get("provider_status"),
        provider_status_code=row.get("provider_status_code"),
        error_category=row.get("error_category"),
        request_metadata=ProviderRequestMetadataResponse(**row["request_metadata"]),
        created_at=row["created_at"],
    )


def _secret_material_from_row(row: dict[str, Any]) -> BrokerCredentialSecretMaterial:
    return BrokerCredentialSecretMaterial(
        broker_credential_id=row["broker_credential_id"],
        connected_broker_account_id=row["connected_broker_account_id"],
        provider=row["provider"],
        environment=row["environment"],
        provider_account_id=row.get("provider_account_id"),
        status=row["status"],
        is_default=bool(row["is_default"]),
        primary_key=row["primary_key"],
        secondary_secret=row["secondary_secret"],
    )


def _optional_single_row(payload: Any) -> dict[str, Any] | None:
    if isinstance(payload, list):
        if not payload:
            return None
        row = payload[0]
    else:
        row = payload
    if row is None:
        return None
    if not isinstance(row, dict):
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_CREDENTIAL_STORE_UNAVAILABLE",
        )
    return row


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


def _validation_error_category(error: AlpacaRequestError) -> str:
    if error.provider_status_code in {401, 403}:
        return "invalid_credentials"
    if error.provider_status_code == 404:
        return "not_found"
    if error.status_code == 503:
        return "provider_unavailable"
    return "provider_error"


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
