from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from fastapi import HTTPException

from app.alpaca import load_alpaca_settings
from app.audit_events import record_audit_event
from app.config import settings
from app.demo import is_process_demo_mode_enabled
from app.schemas import (
    BrokerCredentialResolutionRequest,
    BrokerCredentialResolutionResponse,
    BrokerFallbackPolicyResponse,
    UpdateBrokerFallbackPolicyRequest,
    UserProfileResponse,
)
from app.supabase_timestamps import utc_timestamp

POLICY_COLUMNS = (
    "id,platform_account_id,provider,environment,fallback_source,"
    "fallback_allowed,status,reason,last_used_at,updated_at"
)
ACTIVE_CREDENTIAL_COLUMNS = "id,connected_broker_account_id,provider_account_id"


def get_broker_fallback_policy(
    profile: UserProfileResponse,
    platform_account_id: str,
    environment: Literal["paper", "live"] = "paper",
) -> BrokerFallbackPolicyResponse:
    if not _store_configured():
        return _default_policy(platform_account_id, environment)

    with _client() as client:
        response = client.get(
            "/rest/v1/broker_fallback_policies",
            params={
                "platform_account_id": f"eq.{platform_account_id}",
                "provider": "eq.alpaca",
                "environment": f"eq.{environment}",
                "fallback_source": "eq.env_paper_fallback",
                "select": POLICY_COLUMNS,
                "limit": "1",
            },
        )
    _raise_policy_store_error(response)
    rows = response.json()
    if not rows:
        return _default_policy(platform_account_id, environment)
    return _policy_from_row(rows[0])


def update_broker_fallback_policy(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: UpdateBrokerFallbackPolicyRequest,
) -> BrokerFallbackPolicyResponse:
    if request.environment == "live" and request.fallback_allowed:
        raise HTTPException(status_code=422, detail="LIVE_FALLBACK_NOT_ALLOWED")
    _require_policy_store()
    status = "active" if request.fallback_allowed else "disabled"
    with _client() as client:
        response = client.post(
            "/rest/v1/broker_fallback_policies",
            params={
                "on_conflict": (
                    "platform_account_id,provider,environment,fallback_source"
                ),
                "select": POLICY_COLUMNS,
            },
            json={
                "platform_account_id": platform_account_id,
                "provider": "alpaca",
                "environment": request.environment,
                "fallback_source": "env_paper_fallback",
                "fallback_allowed": request.fallback_allowed,
                "status": status,
                "reason": request.reason,
                "updated_by": profile.user_id,
            },
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
    _raise_policy_store_error(response)
    return _policy_from_row(_single_row(response.json()))


def resolve_broker_credential_source(
    profile: UserProfileResponse,
    platform_account_id: str,
    request: BrokerCredentialResolutionRequest | None = None,
) -> BrokerCredentialResolutionResponse:
    resolution_request = request or BrokerCredentialResolutionRequest()
    provider = resolution_request.provider
    environment = resolution_request.environment
    active_credential = _active_user_credential(
        profile,
        platform_account_id,
        provider,
        environment,
        connected_broker_account_id=resolution_request.connected_broker_account_id,
        provider_account_id=resolution_request.provider_account_id,
    )
    if provider != "alpaca":
        if active_credential is not None:
            return BrokerCredentialResolutionResponse(
                platform_account_id=platform_account_id,
                provider=provider,
                environment=environment,
                credential_source="user_supplied",
                broker_credential_id=active_credential["id"],
                connected_broker_account_id=(
                    active_credential["connected_broker_account_id"]
                ),
                fallback_policy_id=None,
                fallback_allowed=False,
                fallback_available=False,
                display_label=_provider_display_label(provider, environment),
                reason_codes=[],
                credential_audit_event_id=None,
                local_audit_event_id=None,
                raw_credentials_exposed=False,
            )

        return BrokerCredentialResolutionResponse(
            platform_account_id=platform_account_id,
            provider=provider,
            environment=environment,
            credential_source="none",
            broker_credential_id=None,
            connected_broker_account_id=None,
            fallback_policy_id=None,
            fallback_allowed=False,
            fallback_available=False,
            display_label=_missing_provider_display_label(provider, environment),
            reason_codes=["USER_CREDENTIAL_REQUIRED"],
            credential_audit_event_id=None,
            local_audit_event_id=None,
            raw_credentials_exposed=False,
        )

    policy = get_broker_fallback_policy(profile, platform_account_id, environment)
    if active_credential is not None:
        return BrokerCredentialResolutionResponse(
            platform_account_id=platform_account_id,
            provider=provider,
            environment=environment,
            credential_source="user_supplied",
            broker_credential_id=active_credential["id"],
            connected_broker_account_id=active_credential["connected_broker_account_id"],
            fallback_policy_id=policy.id,
            fallback_allowed=policy.fallback_allowed,
            fallback_available=policy.fallback_available,
            display_label="User-supplied Alpaca credentials",
            reason_codes=[],
            credential_audit_event_id=None,
            local_audit_event_id=None,
            raw_credentials_exposed=False,
        )

    reason_codes = _fallback_blockers(policy)
    credential_source: Literal["env_paper_fallback", "none"] = (
        "none" if reason_codes else "env_paper_fallback"
    )
    credential_audit_event_id = None
    local_audit_event_id = None
    if credential_source == "env_paper_fallback":
        credential_audit_event_id = _record_fallback_use(
            profile,
            platform_account_id,
            policy,
        )
        local_audit_event_id = record_audit_event(
            platform_account_id=platform_account_id,
            actor_type="system",
            actor_id="stakes-api",
            action="broker_fallback.used",
            object_type="broker_fallback_policy",
            object_id=policy.id or "env-paper-fallback",
            reason_codes=["ENV_PAPER_FALLBACK_SELECTED"],
        ).audit_event_id

    return BrokerCredentialResolutionResponse(
        platform_account_id=platform_account_id,
        provider=provider,
        environment=environment,
        credential_source=credential_source,
        broker_credential_id=None,
        connected_broker_account_id=None,
        fallback_policy_id=policy.id,
        fallback_allowed=policy.fallback_allowed,
        fallback_available=policy.fallback_available,
        display_label=policy.display_label,
        reason_codes=reason_codes,
        credential_audit_event_id=credential_audit_event_id,
        local_audit_event_id=local_audit_event_id,
        raw_credentials_exposed=False,
    )


def _active_user_credential(
    profile: UserProfileResponse,
    platform_account_id: str,
    provider: str,
    environment: str,
    *,
    connected_broker_account_id: str | None = None,
    provider_account_id: str | None = None,
) -> dict[str, str] | None:
    if not _store_configured():
        return None
    params = {
        "supabase_user_id": f"eq.{profile.user_id}",
        "platform_account_id": f"eq.{platform_account_id}",
        "provider": f"eq.{provider}",
        "environment": f"eq.{environment}",
        "status": "eq.active",
        "select": ACTIVE_CREDENTIAL_COLUMNS,
        "limit": "1",
    }
    if connected_broker_account_id is None and provider_account_id is None:
        params["is_default"] = "eq.true"
    if connected_broker_account_id is not None:
        params["connected_broker_account_id"] = f"eq.{connected_broker_account_id}"
    if provider_account_id is not None:
        params["provider_account_id"] = f"eq.{provider_account_id}"

    with _client() as client:
        response = client.get(
            "/rest/v1/broker_credentials",
            params=params,
        )
    _raise_policy_store_error(response)
    rows = response.json()
    return rows[0] if rows else None


def _provider_display_label(provider: str, environment: str) -> str:
    labels = {
        "alpaca": "Alpaca",
        "schwab": "Charles Schwab",
        "robinhood": "Robinhood Crypto",
    }
    return f"User-supplied {labels.get(provider, provider)} {environment} credentials"


def _missing_provider_display_label(provider: str, environment: str) -> str:
    labels = {
        "alpaca": "Alpaca",
        "schwab": "Charles Schwab",
        "robinhood": "Robinhood Crypto",
    }
    return f"No {labels.get(provider, provider)} {environment} credential available"


def _record_fallback_use(
    profile: UserProfileResponse,
    platform_account_id: str,
    policy: BrokerFallbackPolicyResponse,
) -> str | None:
    if not _store_configured() or profile.user_id.startswith("usr-"):
        return None
    with _client() as client:
        profile_response = client.get(
            "/rest/v1/app_user_profiles",
            params={
                "supabase_user_id": f"eq.{profile.user_id}",
                "select": "id",
                "limit": "1",
            },
        )
        _raise_policy_store_error(profile_response)
        profile_rows = profile_response.json()
        if not profile_rows:
            return None
        response = client.post(
            "/rest/v1/credential_audit_events",
            params={"select": "id"},
            json={
                "supabase_user_id": profile.user_id,
                "profile_id": profile_rows[0]["id"],
                "platform_account_id": platform_account_id,
                "event_type": "fallback_used",
                "provider": "alpaca",
                "environment": policy.environment,
                "metadata": {
                    "fallback_source": policy.fallback_source,
                    "display_label": policy.display_label,
                    "raw_credentials_exposed": False,
                },
            },
            headers={"Prefer": "return=representation"},
        )
        _raise_policy_store_error(response)
        _touch_policy_last_used(client, policy)
    return _single_row(response.json())["id"]


def _touch_policy_last_used(
    client: httpx.Client,
    policy: BrokerFallbackPolicyResponse,
) -> None:
    if policy.id is None:
        return
    response = client.patch(
        "/rest/v1/broker_fallback_policies",
        params={"id": f"eq.{policy.id}"},
        json={"last_used_at": _now()},
    )
    _raise_policy_store_error(response)


def _fallback_blockers(policy: BrokerFallbackPolicyResponse) -> list[str]:
    if policy.environment == "live":
        return ["LIVE_FALLBACK_NOT_ALLOWED"]
    reason_codes: list[str] = []
    if not policy.fallback_allowed or policy.status != "active":
        reason_codes.append("ENV_PAPER_FALLBACK_DISABLED")
    if not policy.fallback_available:
        reason_codes.append("ENV_PAPER_FALLBACK_UNAVAILABLE")
    return reason_codes


def _default_policy(
    platform_account_id: str,
    environment: str,
) -> BrokerFallbackPolicyResponse:
    fallback_allowed = environment == "paper"
    return BrokerFallbackPolicyResponse(
        id=None,
        platform_account_id=platform_account_id,
        provider="alpaca",
        environment=environment,  # type: ignore[arg-type]
        fallback_source="env_paper_fallback",
        fallback_allowed=fallback_allowed,
        fallback_available=_env_paper_fallback_available()
        if environment == "paper"
        else False,
        status="active" if fallback_allowed else "disabled",
        reason=(
            "Environment paper fallback is allowed until user credentials are active."
            if fallback_allowed
            else "Live fallback is forbidden."
        ),
        display_label=_display_label(environment),
        raw_credentials_exposed=False,
        last_used_at=None,
        updated_at=None,
    )


def _policy_from_row(row: dict[str, Any]) -> BrokerFallbackPolicyResponse:
    environment = row["environment"]
    return BrokerFallbackPolicyResponse(
        id=row["id"],
        platform_account_id=row["platform_account_id"],
        provider=row["provider"],
        environment=environment,
        fallback_source=row["fallback_source"],
        fallback_allowed=row["fallback_allowed"],
        fallback_available=_env_paper_fallback_available()
        if environment == "paper"
        else False,
        status=row["status"],
        reason=row.get("reason"),
        display_label=_display_label(environment),
        raw_credentials_exposed=False,
        last_used_at=utc_timestamp(row.get("last_used_at")),
        updated_at=utc_timestamp(row.get("updated_at")),
    )


def _display_label(environment: str) -> str:
    if environment == "paper":
        return "Environment Alpaca paper fallback"
    return "No live fallback available"


def _env_paper_fallback_available() -> bool:
    if is_process_demo_mode_enabled():
        return False
    return load_alpaca_settings().paper.is_configured()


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


def _single_row(payload: Any) -> dict[str, Any]:
    if isinstance(payload, list) and payload:
        row = payload[0]
    else:
        row = payload
    if not isinstance(row, dict):
        raise HTTPException(status_code=503, detail="SUPABASE_POLICY_STORE_UNAVAILABLE")
    return row


def _now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _store_configured() -> bool:
    return bool(settings.supabase_url and settings.supabase_service_role_key)


def _require_policy_store() -> None:
    if not _store_configured():
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_POLICY_STORE_NOT_CONFIGURED",
        )


def _raise_policy_store_error(response: httpx.Response) -> None:
    if response.is_success:
        return
    raise HTTPException(status_code=503, detail="SUPABASE_POLICY_STORE_UNAVAILABLE")
