from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import RLock
from typing import Any
from uuid import uuid4

import httpx
from fastapi import HTTPException
from stakes_runtime.errors import sanitize_details

from app.alpaca import (
    AlpacaRequestError,
    validate_alpaca_account_credentials,
)
from app.config import settings
from app.demo import is_demo_mode_enabled
from app.notification_producers import (
    SystemNotificationProducer,
    emit_user_system_notification,
)
from app.provider_adapters import default_provider_registry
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
    UpdateBrokerCredentialRequest,
    UserProfileResponse,
    ValidateAlpacaBrokerCredentialRequest,
)
from app.supabase_timestamps import utc_timestamp

logger = logging.getLogger(__name__)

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
VALIDATION_STATUS_COLUMNS = "broker_credential_id,outcome,created_at"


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
    display_metadata: dict[str, Any] = field(default_factory=dict)


_local_broker_credential_store: dict[tuple[str, str], list[dict[str, Any]]] = {}
_local_broker_credential_store_lock = RLock()
_local_broker_credential_audit_events: list[dict[str, Any]] = []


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
            if row["status"] not in {"revoked", "rotated"}
        ]
    _require_profile_store()
    with _client() as client:
        credentials_response = client.get(
            "/rest/v1/broker_credentials",
            params={
                "supabase_user_id": f"eq.{profile.user_id}",
                "platform_account_id": f"eq.{platform_account_id}",
                "select": BROKER_CREDENTIAL_COLUMNS,
                "order": "created_at.desc",
            },
        )
        validations_response = client.get(
            "/rest/v1/broker_credential_validations",
            params={
                "supabase_user_id": f"eq.{profile.user_id}",
                "platform_account_id": f"eq.{platform_account_id}",
                "broker_credential_id": "not.is.null",
                "select": VALIDATION_STATUS_COLUMNS,
                "order": "created_at.desc",
            },
        )
    _raise_credential_store_error(credentials_response)
    _raise_credential_store_error(validations_response)
    latest_validation_outcomes: dict[str, str] = {}
    for row in validations_response.json():
        broker_credential_id = row.get("broker_credential_id")
        if (
            broker_credential_id
            and broker_credential_id not in latest_validation_outcomes
        ):
            latest_validation_outcomes[broker_credential_id] = row["outcome"]
    return [
        _credential_from_row(
            row,
            latest_validation_outcome=latest_validation_outcomes.get(row["id"]),
        )
        for row in credentials_response.json()
        if row["status"] not in {"revoked", "rotated"}
    ]


def update_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
    request: UpdateBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    row = _get_lifecycle_credential_metadata(
        profile,
        platform_account_id,
        broker_credential_id,
        operation="update",
    )
    if row["credential_source"] != "user_supplied" or row["status"] in {
        "revoked",
        "rotated",
    }:
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row=row,
            event_type="credential_update_blocked",
            metadata={
                "outcome": "blocked",
                "reason": (
                    "credential_not_user_supplied"
                    if row["credential_source"] != "user_supplied"
                    else "credential_not_active"
                ),
            },
        )
        raise HTTPException(status_code=409, detail="BROKER_CREDENTIAL_NOT_ACTIVE")

    if request.is_default is True and row["status"] not in {
        "pending_validation",
        "active",
    }:
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row=row,
            event_type="credential_update_blocked",
            metadata={
                "outcome": "blocked",
                "reason": "credential_not_eligible_for_default",
            },
        )
        raise HTTPException(
            status_code=409,
            detail="BROKER_CREDENTIAL_NOT_ELIGIBLE_FOR_DEFAULT",
        )

    if not _has_update_fields(request):
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row=row,
            event_type="credential_update_blocked",
            metadata={"outcome": "blocked", "reason": "no_changes_requested"},
        )
        raise HTTPException(status_code=422, detail="BROKER_CREDENTIAL_NO_CHANGES")

    try:
        primary_key, secondary_secret, display_metadata = _build_update_material(
            profile,
            platform_account_id,
            row,
            request,
        )
    except HTTPException as error:
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row=row,
            event_type="credential_update_failed",
            metadata={"outcome": "failed", "reason": str(error.detail)},
        )
        raise

    if _local_store_enabled():
        return _update_local_broker_credential(
            row,
            profile,
            platform_account_id,
            request,
            primary_key,
            secondary_secret,
        )

    _require_profile_store()
    try:
        with _client() as client:
            response = client.post(
                "/rest/v1/rpc/update_broker_credential",
                json={
                    "p_supabase_user_id": profile.user_id,
                    "p_platform_account_id": platform_account_id,
                    "p_broker_credential_id": broker_credential_id,
                    "p_primary_key": primary_key,
                    "p_secondary_secret": secondary_secret,
                    "p_is_default": request.is_default,
                    "p_display_metadata": display_metadata,
                },
            )
        _raise_credential_store_error(response)
    except (HTTPException, httpx.HTTPError):
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row=row,
            event_type="credential_update_failed",
            metadata={"outcome": "failed", "reason": "credential_store_unavailable"},
        )
        raise
    return _credential_from_row(_single_row(response.json()))


def remove_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
) -> BrokerCredentialResponse:
    row = _get_lifecycle_credential_metadata(
        profile,
        platform_account_id,
        broker_credential_id,
        operation="revoke",
    )
    if row["credential_source"] != "user_supplied" or row["status"] in {
        "revoked",
        "rotated",
    }:
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row=row,
            event_type="credential_revoke_blocked",
            metadata={
                "outcome": "blocked",
                "reason": (
                    "credential_not_user_supplied"
                    if row["credential_source"] != "user_supplied"
                    else "credential_not_active"
                ),
            },
        )
        raise HTTPException(status_code=409, detail="BROKER_CREDENTIAL_NOT_ACTIVE")

    if _local_store_enabled():
        return _remove_local_broker_credential(row, profile, platform_account_id)

    _require_profile_store()
    try:
        with _client() as client:
            response = client.post(
                "/rest/v1/rpc/revoke_broker_credential",
                json={
                    "p_supabase_user_id": profile.user_id,
                    "p_platform_account_id": platform_account_id,
                    "p_broker_credential_id": broker_credential_id,
                },
            )
        _raise_credential_store_error(response)
    except (HTTPException, httpx.HTTPError):
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row=row,
            event_type="credential_revoke_failed",
            metadata={"outcome": "failed", "reason": "credential_store_unavailable"},
        )
        raise
    return _credential_from_row(_single_row(response.json()))


def _get_credential_metadata(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
) -> dict[str, Any]:
    if _local_store_enabled():
        row = next(
            (
                candidate
                for candidate in _local_rows(profile, platform_account_id)
                if candidate["id"] == broker_credential_id
            ),
            None,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="BROKER_CREDENTIAL_NOT_FOUND")
        return row

    _require_profile_store()
    with _client() as client:
        response = client.get(
            "/rest/v1/broker_credentials",
            params={
                "supabase_user_id": f"eq.{profile.user_id}",
                "platform_account_id": f"eq.{platform_account_id}",
                "id": f"eq.{broker_credential_id}",
                "select": BROKER_CREDENTIAL_COLUMNS,
            },
        )
    _raise_credential_store_error(response)
    row = _optional_single_row(response.json())
    if row is None:
        raise HTTPException(status_code=404, detail="BROKER_CREDENTIAL_NOT_FOUND")
    return row


def _get_lifecycle_credential_metadata(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
    *,
    operation: str,
) -> dict[str, Any]:
    try:
        return _get_credential_metadata(
            profile,
            platform_account_id,
            broker_credential_id,
        )
    except (HTTPException, httpx.HTTPError) as error:
        blocked = isinstance(error, HTTPException) and error.status_code == 404
        _record_lifecycle_event(
            profile=profile,
            platform_account_id=platform_account_id,
            row={
                "id": None,
                "connected_broker_account_id": None,
                "provider": None,
                "environment": None,
            },
            event_type=(
                f"credential_{operation}_blocked"
                if blocked
                else f"credential_{operation}_failed"
            ),
            metadata={
                "outcome": "blocked" if blocked else "failed",
                "reason": (
                    "credential_not_found"
                    if blocked
                    else "credential_metadata_unavailable"
                ),
                "requested_credential_id": broker_credential_id,
            },
        )
        raise


def _has_update_fields(request: UpdateBrokerCredentialRequest) -> bool:
    return any(
        value is not None
        for value in (
            request.is_default,
            request.api_key,
            request.api_secret,
            request.app_key,
            request.app_secret,
            request.refresh_token,
            request.redirect_uri,
            request.base64_private_key,
        )
    )


def _build_update_material(
    profile: UserProfileResponse,
    platform_account_id: str,
    row: dict[str, Any],
    request: UpdateBrokerCredentialRequest,
) -> tuple[str | None, str | None, dict[str, Any] | None]:
    provider = row["provider"]
    has_alpaca_fields = request.api_key is not None or request.api_secret is not None
    has_schwab_fields = any(
        value is not None
        for value in (
            request.app_key,
            request.app_secret,
            request.refresh_token,
            request.redirect_uri,
        )
    )
    has_robinhood_fields = (
        request.api_key is not None or request.base64_private_key is not None
    )

    if provider == "alpaca":
        if request.app_key or request.app_secret or request.refresh_token:
            raise HTTPException(
                status_code=422,
                detail="BROKER_CREDENTIAL_FIELDS_DO_NOT_MATCH_PROVIDER",
            )
        if request.redirect_uri or request.base64_private_key:
            raise HTTPException(
                status_code=422,
                detail="BROKER_CREDENTIAL_FIELDS_DO_NOT_MATCH_PROVIDER",
            )
        if not has_alpaca_fields:
            return None, None, None
        material = _get_mutation_secret_material(
            profile, platform_account_id, row["id"]
        )
        return (
            request.api_key.get_secret_value()
            if request.api_key
            else material.primary_key,
            request.api_secret.get_secret_value()
            if request.api_secret
            else material.secondary_secret,
            None,
        )

    if provider == "schwab":
        if request.api_key or request.api_secret or request.base64_private_key:
            raise HTTPException(
                status_code=422,
                detail="BROKER_CREDENTIAL_FIELDS_DO_NOT_MATCH_PROVIDER",
            )
        if not has_schwab_fields:
            return None, None, None
        if not any(
            value is not None
            for value in (request.app_key, request.app_secret, request.refresh_token)
        ):
            return None, None, {"redirect_uri": request.redirect_uri}
        material = _get_mutation_secret_material(
            profile, platform_account_id, row["id"]
        )
        try:
            secondary = json.loads(material.secondary_secret)
        except json.JSONDecodeError as error:
            raise HTTPException(
                status_code=503,
                detail="BROKER_CREDENTIAL_SECRET_MATERIAL_INVALID",
            ) from error
        if not isinstance(secondary, dict):
            raise HTTPException(
                status_code=503,
                detail="BROKER_CREDENTIAL_SECRET_MATERIAL_INVALID",
            )
        if request.app_secret:
            secondary["app_secret"] = request.app_secret.get_secret_value()
        if request.refresh_token:
            secondary["refresh_token"] = request.refresh_token.get_secret_value()
        display_metadata = None
        if request.redirect_uri:
            display_metadata = {
                **material.display_metadata,
                "redirect_uri": request.redirect_uri,
            }
        return (
            request.app_key.get_secret_value()
            if request.app_key
            else material.primary_key,
            json.dumps(secondary, sort_keys=True),
            display_metadata,
        )

    if provider == "robinhood":
        if (
            request.api_secret
            or request.app_key
            or request.app_secret
            or request.refresh_token
        ):
            raise HTTPException(
                status_code=422,
                detail="BROKER_CREDENTIAL_FIELDS_DO_NOT_MATCH_PROVIDER",
            )
        if request.redirect_uri:
            raise HTTPException(
                status_code=422,
                detail="BROKER_CREDENTIAL_FIELDS_DO_NOT_MATCH_PROVIDER",
            )
        if not has_robinhood_fields:
            return None, None, None
        material = _get_mutation_secret_material(
            profile, platform_account_id, row["id"]
        )
        return (
            request.api_key.get_secret_value()
            if request.api_key
            else material.primary_key,
            request.base64_private_key.get_secret_value()
            if request.base64_private_key
            else material.secondary_secret,
            None,
        )

    raise HTTPException(
        status_code=422,
        detail="BROKER_CREDENTIAL_PROVIDER_UNSUPPORTED",
    )


def _get_mutation_secret_material(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
) -> BrokerCredentialSecretMaterial:
    if _local_store_enabled():
        return get_broker_credential_secret_material(
            profile,
            platform_account_id,
            broker_credential_id=broker_credential_id,
        )

    _require_profile_store()
    with _client() as client:
        response = client.post(
            "/rest/v1/rpc/get_broker_credential_mutation_secret_material",
            json={
                "p_supabase_user_id": profile.user_id,
                "p_platform_account_id": platform_account_id,
                "p_broker_credential_id": broker_credential_id,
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


def _update_local_broker_credential(
    row: dict[str, Any],
    profile: UserProfileResponse,
    platform_account_id: str,
    request: UpdateBrokerCredentialRequest,
    primary_key: str | None,
    secondary_secret: str | None,
) -> BrokerCredentialResponse:
    with _local_broker_credential_store_lock:
        rows = _local_broker_credential_store[(profile.user_id, platform_account_id)]
        if primary_key is not None:
            row["primary_key"] = primary_key
            row["secret_last4"] = primary_key[-4:]
        if secondary_secret is not None:
            row["secondary_secret"] = secondary_secret
        if primary_key is not None or secondary_secret is not None:
            row["status"] = "pending_validation"
            row["last_validated_at"] = None
        if request.is_default is True:
            for candidate in rows:
                if (
                    candidate["id"] != row["id"]
                    and candidate["provider"] == row["provider"]
                    and candidate["environment"] == row["environment"]
                ):
                    candidate["is_default"] = False
            row["is_default"] = True
        elif request.is_default is False and row["is_default"]:
            row["is_default"] = False
            _promote_local_default(rows, row)
    _record_local_lifecycle_event(row, "credential_updated")
    return _credential_from_row(row)


def _remove_local_broker_credential(
    row: dict[str, Any],
    profile: UserProfileResponse,
    platform_account_id: str,
) -> BrokerCredentialResponse:
    with _local_broker_credential_store_lock:
        rows = _local_broker_credential_store[(profile.user_id, platform_account_id)]
        was_default = bool(row["is_default"])
        row["status"] = "revoked"
        row["is_default"] = False
        if was_default:
            _promote_local_default(rows, row)
    _record_local_lifecycle_event(row, "credential_revoked")
    return _credential_from_row(row)


def _promote_local_default(
    rows: list[dict[str, Any]], removed_row: dict[str, Any]
) -> None:
    for candidate in rows:
        if (
            candidate["provider"] == removed_row["provider"]
            and candidate["environment"] == removed_row["environment"]
        ):
            candidate["is_default"] = False
    replacement = next(
        (
            candidate
            for candidate in rows
            if candidate["id"] != removed_row["id"]
            and candidate["provider"] == removed_row["provider"]
            and candidate["environment"] == removed_row["environment"]
            and candidate["status"] in {"pending_validation", "active"}
        ),
        None,
    )
    if replacement is not None:
        replacement["is_default"] = True


def _record_local_lifecycle_event(row: dict[str, Any], event_type: str) -> None:
    _local_broker_credential_audit_events.append(
        {
            "broker_credential_id": row["id"],
            "connected_broker_account_id": row["connected_broker_account_id"],
            "provider": row["provider"],
            "environment": row["environment"],
            "event_type": event_type,
            "metadata": {"outcome": "succeeded"},
        }
    )


def _record_lifecycle_event(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    row: dict[str, Any],
    event_type: str,
    metadata: dict[str, Any],
) -> None:
    if _local_store_enabled():
        _local_broker_credential_audit_events.append(
            {
                "broker_credential_id": row.get("id"),
                "connected_broker_account_id": row.get("connected_broker_account_id"),
                "provider": row.get("provider"),
                "environment": row.get("environment"),
                "event_type": event_type,
                "metadata": metadata,
            }
        )
        return
    _require_profile_store()
    with _client() as client:
        response = client.post(
            "/rest/v1/rpc/record_broker_credential_lifecycle",
            json={
                "p_supabase_user_id": profile.user_id,
                "p_platform_account_id": platform_account_id,
                "p_connected_broker_account_id": row.get(
                    "connected_broker_account_id"
                ),
                "p_broker_credential_id": row.get("id"),
                "p_event_type": event_type,
                "p_provider": row.get("provider"),
                "p_environment": row.get("environment"),
                "p_metadata": metadata,
            },
        )
        _raise_credential_store_error(response)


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
    *,
    notification_producer: SystemNotificationProducer | None = None,
) -> BrokerCredentialValidationResponse:
    if _local_store_enabled():
        raise HTTPException(
            status_code=503,
            detail="LOCAL_PROVIDER_VALIDATION_UNAVAILABLE",
        )
    result = _validate_alpaca_values(request)
    response = _record_validation(
        profile=profile,
        platform_account_id=platform_account_id,
        connected_broker_account_id=None,
        broker_credential_id=None,
        provider="alpaca",
        environment=request.environment,
        validation=result,
    )
    _emit_broker_validation_failure(
        response,
        profile=profile,
        notification_producer=notification_producer,
    )
    return response


def validate_broker_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
    *,
    notification_producer: SystemNotificationProducer | None = None,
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
    try:
        default_provider_registry().require(
            material.provider,
            material.environment,
            "credential_validation",
        )
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail="BROKER_CREDENTIAL_VALIDATION_UNSUPPORTED",
        ) from error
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
    response = _record_stored_validation(
        profile=profile,
        platform_account_id=platform_account_id,
        connected_broker_account_id=material.connected_broker_account_id,
        broker_credential_id=material.broker_credential_id,
        provider=material.provider,
        environment=material.environment,
        validation=validation,
    )
    _emit_broker_validation_failure(
        response,
        profile=profile,
        notification_producer=notification_producer,
    )
    return response


def _emit_broker_validation_failure(
    validation: BrokerCredentialValidationResponse,
    *,
    profile: UserProfileResponse,
    notification_producer: SystemNotificationProducer | None,
) -> None:
    if validation.outcome != "failed":
        return
    emit_user_system_notification(
        platform_account_id=validation.platform_account_id,
        recipient_user_id=profile.user_id,
        category="security",
        notification_type="broker_credential.validation_failed",
        dedupe_key=f"broker-validation:{validation.id}",
        title="Broker credential validation failed",
        body=(
            f"Your {validation.provider} {validation.environment} credentials "
            "could not be validated."
        ),
        producer=notification_producer,
    )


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
    return credential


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
        metadata = _validation_request_metadata(
            request.environment,
            request_id=error.request_id,
        )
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
        metadata = _robinhood_validation_request_metadata(
            request_id=_request_id_from_http_exception(error)
        )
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


def _robinhood_validation_request_metadata(
    *,
    request_id: str | None = None,
) -> ProviderRequestMetadataResponse:
    return ProviderRequestMetadataResponse(
        provider="ROBINHOOD",
        provider_environment="live",
        request_id=request_id or "robinhood-crypto-live-get-credential-validation",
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


def _request_id_from_http_exception(error: HTTPException) -> str | None:
    if isinstance(error.detail, dict):
        request_id = error.detail.get("request_id")
        if isinstance(request_id, str):
            return request_id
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
    *,
    request_id: str | None = None,
) -> AlpacaRequestMetadataResponse:
    provider_environment = "paper" if environment == "paper" else "real"
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=provider_environment,
        request_id=(
            request_id
            or f"alpaca-account-{provider_environment}-credential-validation"
        ),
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


def _record_stored_validation(
    *,
    profile: UserProfileResponse,
    platform_account_id: str,
    connected_broker_account_id: str,
    broker_credential_id: str,
    provider: str,
    environment: str,
    validation: dict[str, Any],
) -> BrokerCredentialValidationResponse:
    _require_profile_store()
    metadata = validation["request_metadata"]
    with _client() as client:
        response = client.post(
            "/rest/v1/rpc/record_broker_credential_validation",
            json={
                "p_supabase_user_id": profile.user_id,
                "p_platform_account_id": platform_account_id,
                "p_connected_broker_account_id": connected_broker_account_id,
                "p_broker_credential_id": broker_credential_id,
                "p_provider": provider,
                "p_environment": environment,
                "p_outcome": validation["outcome"],
                "p_provider_account_id": validation["provider_account_id"],
                "p_provider_status": validation["provider_status"],
                "p_provider_status_code": validation["provider_status_code"],
                "p_error_category": validation["error_category"],
                "p_request_metadata": metadata.model_dump(mode="json"),
                "p_validated_at": validation["requested_at"]
                if validation["outcome"] == "validated"
                else None,
            },
        )
    _raise_credential_store_error(response)
    return _validation_from_row(_single_row(response.json()))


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


def _credential_from_row(
    row: dict[str, Any],
    *,
    latest_validation_outcome: str | None = None,
) -> BrokerCredentialResponse:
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
        validation_status=_credential_validation_status(
            provider,
            status,
            latest_validation_outcome,
        ),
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
        last_validated_at=utc_timestamp(row.get("last_validated_at")),
        last_used_at=utc_timestamp(row.get("last_used_at")),
        created_at=utc_timestamp(row["created_at"]),
    )


def _credential_readiness_status(provider: str, status: str) -> str:
    if status in {"invalid", "revoked", "rotated"}:
        return status
    if provider in {"alpaca", "robinhood"} and status == "active":
        return "validated"
    return "stored"


def _credential_validation_status(
    provider: str,
    status: str,
    latest_validation_outcome: str | None = None,
) -> str:
    if latest_validation_outcome == "failed":
        return "failed"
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
        created_at=utc_timestamp(row["created_at"]),
    )


def _secret_material_from_row(row: dict[str, Any]) -> BrokerCredentialSecretMaterial:
    return BrokerCredentialSecretMaterial(
        broker_credential_id=row.get("broker_credential_id") or row["id"],
        connected_broker_account_id=row["connected_broker_account_id"],
        provider=row["provider"],
        environment=row["environment"],
        provider_account_id=row.get("provider_account_id"),
        status=row["status"],
        is_default=bool(row["is_default"]),
        display_metadata=row.get("display_metadata") or {},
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
    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        body = {}
    supabase_code = str(body.get("code") or f"HTTP_{response.status_code}")
    supabase_message = str(sanitize_details(str(body.get("message") or "")))[:300]
    try:
        supabase_path = response.request.url.path.removeprefix("/rest/v1/")
    except RuntimeError:
        supabase_path = "unknown"
    logger.warning(
        "supabase credential store request failed path=%s status=%s code=%s "
        "message=%s",
        supabase_path,
        response.status_code,
        supabase_code,
        supabase_message,
    )
    raise HTTPException(
        status_code=503,
        detail={
            "code": "SUPABASE_CREDENTIAL_STORE_UNAVAILABLE",
            "category": "persistence",
            "message": (
                f"Supabase credential store request {supabase_path} failed "
                f"({supabase_code}"
                + (f": {supabase_message}" if supabase_message else "")
                + ")."
            ),
            "supabase_path": supabase_path,
            "supabase_status": response.status_code,
            "supabase_code": supabase_code,
        },
    )
