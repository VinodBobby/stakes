from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException

from app.auth import AuthContext
from app.config import settings
from app.schemas import (
    AuditEventResponse,
    PlatformAccountResponse,
    UserProfileResponse,
)
from app.supabase_timestamps import utc_timestamp

PROFILE_COLUMNS = (
    "supabase_user_id,email,display_name,profile_type,status,"
    "assigned_platform_account_id,active_platform_account_id,updated_at,created_at"
)
MEMBERSHIP_COLUMNS = "supabase_user_id,platform_account_id,role,status,created_at"
PLATFORM_ACCOUNT_COLUMNS = (
    "id,name,status,default_currency,created_at,allowed_asset_classes,"
    "feature_flags,risk_limits,kill_switch"
)
ACCOUNT_CONTEXT_AUDIT_COLUMNS = (
    "id,supabase_user_id,platform_account_id,event_type,created_at"
)


def resolve_or_create_profile(auth_context: AuthContext) -> UserProfileResponse:
    _require_profile_store()
    row = _get_profile(auth_context.user_id)
    if row is None:
        row = _create_profile(auth_context)
    memberships = _get_active_memberships(auth_context.user_id)
    return _profile_from_row(row, memberships)


def persist_active_platform_account(
    auth_context: AuthContext,
    platform_account_id: str,
) -> None:
    """Persist and audit a context switch in one Supabase transaction."""

    _require_profile_store()
    with _client() as client:
        response = client.post(
            "/rest/v1/rpc/set_active_platform_account",
            json={
                "p_supabase_user_id": auth_context.user_id,
                "p_platform_account_id": platform_account_id,
            },
            headers={"Prefer": "return=representation"},
        )
    _raise_profile_store_error(response)


def list_account_context_audit_events(
    platform_account_id: str,
) -> list[AuditEventResponse]:
    """Read persisted account switches into the canonical audit shape."""

    _require_profile_store()
    with _client() as client:
        response = client.get(
            "/rest/v1/account_context_audit_events",
            params={
                "platform_account_id": f"eq.{platform_account_id}",
                "event_type": "eq.active_account_selected",
                "select": ACCOUNT_CONTEXT_AUDIT_COLUMNS,
                "order": "created_at.asc,id.asc",
            },
        )
    _raise_profile_store_error(response)
    return [
        AuditEventResponse(
            audit_event_id=f"aud-account-context-{row['id']}",
            platform_account_id=row["platform_account_id"],
            actor_type="user",
            actor_id=row["supabase_user_id"],
            action="account.context_switched",
            object_type="platform_account",
            object_id=row["platform_account_id"],
            outcome="succeeded",
            reason_codes=["ACTIVE_PLATFORM_ACCOUNT_SELECTED"],
            request_metadata=None,
            idempotency_key=f"audit:account-context-{row['id']}",
            occurred_at=utc_timestamp(row["created_at"]),
        )
        for row in response.json()
    ]


def list_accessible_platform_accounts(
    auth_context: AuthContext,
) -> list[PlatformAccountResponse]:
    _require_profile_store()
    memberships = _get_active_memberships(auth_context.user_id)
    platform_account_ids = _membership_account_ids(memberships)
    if not platform_account_ids:
        return []

    rows = _get_platform_accounts(platform_account_ids)
    member_counts = _get_member_counts(platform_account_ids)
    accounts_by_id = {
        row["id"]: _platform_account_from_row(row, member_counts.get(row["id"], 0))
        for row in rows
    }
    return [
        accounts_by_id[platform_account_id]
        for platform_account_id in platform_account_ids
        if platform_account_id in accounts_by_id
    ]


def update_platform_account_kill_switch(
    platform_account_id: str,
    *,
    armed: bool,
) -> None:
    """Persist the execution stop where the worker guard reads it."""

    _require_profile_store()
    with _client() as client:
        response = client.patch(
            "/rest/v1/platform_accounts",
            params={"id": f"eq.{platform_account_id}"},
            json={"kill_switch": "armed" if armed else "inactive"},
            headers={"Prefer": "return=minimal"},
        )
    _raise_profile_store_error(response)


def list_account_membership_profiles(
    platform_account_id: str,
) -> list[UserProfileResponse]:
    _require_profile_store()
    memberships = _get_account_memberships(platform_account_id)
    user_ids = _unique_ordered(
        [membership["supabase_user_id"] for membership in memberships]
    )
    if not user_ids:
        return []

    profile_rows = _get_profiles_for_users(user_ids)
    profiles_by_user_id = {row["supabase_user_id"]: row for row in profile_rows}
    memberships_by_user_id = {
        user_id: [
            membership
            for membership in memberships
            if membership["supabase_user_id"] == user_id
        ]
        for user_id in user_ids
    }
    return [
        _profile_from_row(profiles_by_user_id[user_id], memberships_by_user_id[user_id])
        for user_id in user_ids
        if user_id in profiles_by_user_id
    ]


def _get_profile(supabase_user_id: str) -> dict[str, Any] | None:
    with _client() as client:
        response = client.get(
            "/rest/v1/app_user_profiles",
            params={
                "supabase_user_id": f"eq.{supabase_user_id}",
                "select": PROFILE_COLUMNS,
                "limit": "1",
            },
        )
    _raise_profile_store_error(response)
    rows = response.json()
    return rows[0] if rows else None


def _create_profile(auth_context: AuthContext) -> dict[str, Any]:
    payload = {
        "supabase_user_id": auth_context.user_id,
        "email": auth_context.email,
        "display_name": _display_name_from_email(auth_context.email),
    }
    with _client() as client:
        response = client.post(
            "/rest/v1/app_user_profiles",
            params={"select": PROFILE_COLUMNS},
            json=payload,
            headers={"Prefer": "return=representation"},
        )
    if response.status_code == 409:
        existing = _get_profile(auth_context.user_id)
        if existing is not None:
            return existing
    _raise_profile_store_error(response)
    rows = response.json()
    return rows[0]


def _get_active_memberships(supabase_user_id: str) -> list[dict[str, Any]]:
    with _client() as client:
        response = client.get(
            "/rest/v1/account_memberships",
            params={
                "supabase_user_id": f"eq.{supabase_user_id}",
                "status": "eq.active",
                "select": MEMBERSHIP_COLUMNS,
                "order": "created_at.asc",
            },
        )
    _raise_profile_store_error(response)
    return response.json()


def _get_account_memberships(platform_account_id: str) -> list[dict[str, Any]]:
    with _client() as client:
        response = client.get(
            "/rest/v1/account_memberships",
            params={
                "platform_account_id": f"eq.{platform_account_id}",
                "status": "eq.active",
                "select": MEMBERSHIP_COLUMNS,
                "order": "created_at.asc",
            },
        )
    _raise_profile_store_error(response)
    return response.json()


def _get_platform_accounts(platform_account_ids: list[str]) -> list[dict[str, Any]]:
    with _client() as client:
        response = client.get(
            "/rest/v1/platform_accounts",
            params={
                "id": _in_filter(platform_account_ids),
                "select": PLATFORM_ACCOUNT_COLUMNS,
            },
        )
    _raise_profile_store_error(response)
    return response.json()


def _get_member_counts(platform_account_ids: list[str]) -> dict[str, int]:
    with _client() as client:
        response = client.get(
            "/rest/v1/account_memberships",
            params={
                "platform_account_id": _in_filter(platform_account_ids),
                "status": "eq.active",
                "select": "platform_account_id",
            },
        )
    _raise_profile_store_error(response)
    counts = dict.fromkeys(platform_account_ids, 0)
    for row in response.json():
        platform_account_id = row["platform_account_id"]
        counts[platform_account_id] = counts.get(platform_account_id, 0) + 1
    return counts


def _get_profiles_for_users(supabase_user_ids: list[str]) -> list[dict[str, Any]]:
    with _client() as client:
        response = client.get(
            "/rest/v1/app_user_profiles",
            params={
                "supabase_user_id": _in_filter(supabase_user_ids),
                "select": PROFILE_COLUMNS,
            },
        )
    _raise_profile_store_error(response)
    return response.json()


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


def _profile_from_row(
    row: dict[str, Any],
    memberships: list[dict[str, Any]],
) -> UserProfileResponse:
    profile_type = row["profile_type"]
    assigned_account_id = row.get("assigned_platform_account_id")
    accessible_account_ids = _membership_account_ids(memberships)
    membership_roles = _membership_roles(memberships)
    allowed_actions = _allowed_actions(
        profile_type,
        membership_roles,
        bool(accessible_account_ids),
    )
    return UserProfileResponse(
        user_id=row["supabase_user_id"],
        email=row["email"],
        display_name=row["display_name"],
        profile_type=profile_type,
        status=row["status"],
        assigned_platform_account_id=assigned_account_id,
        accessible_platform_account_ids=accessible_account_ids,
        allowed_actions=allowed_actions,
        restricted_actions=_restricted_actions(allowed_actions),
        last_login_at=utc_timestamp(
            row.get("updated_at") or row.get("created_at") or _now_iso()
        ),
        active_platform_account_id=row.get("active_platform_account_id"),
    )


def _allowed_actions(
    profile_type: str,
    membership_roles: set[str],
    has_account_access: bool,
) -> list[str]:
    if not has_account_access:
        return []
    if profile_type == "admin" or "admin" in membership_roles:
        return [
            "Switch account context",
            "Manage account users",
            "Create strategies",
            "Run decisions and backtests",
            "Approve paper orders",
            "Manage settings",
        ]
    allowed_actions = ["View assigned account"]
    if membership_roles.intersection({"strategy_author", "reviewer"}):
        allowed_actions.extend(
            ["Create strategy drafts", "Run decisions and backtests"]
        )
    if membership_roles.intersection({"operator", "trader_approver", "auditor"}):
        allowed_actions.append("View paper orders")
    if "trader_approver" in membership_roles:
        allowed_actions.append("Approve paper orders")
    return allowed_actions


def _restricted_actions(allowed_actions: list[str]) -> list[str]:
    all_actions = [
        "View assigned account",
        "Switch account context",
        "Create strategy drafts",
        "Create strategies",
        "Run decisions and backtests",
        "View paper orders",
        "Approve paper orders",
        "Manage account users",
        "Manage settings",
        "Submit live-money orders",
    ]
    return [action for action in all_actions if action not in allowed_actions]


def _display_name_from_email(email: str) -> str:
    local_part = email.split("@", maxsplit=1)[0]
    return local_part.replace(".", " ").replace("_", " ").title() or "Stakes User"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _platform_account_from_row(
    row: dict[str, Any],
    member_count: int,
) -> PlatformAccountResponse:
    return PlatformAccountResponse(
        id=row["id"],
        name=row["name"],
        status=row["status"],
        default_currency=row["default_currency"],
        created_at=utc_timestamp(row["created_at"]),
        allowed_asset_classes=list(row["allowed_asset_classes"]),
        feature_flags=list(row["feature_flags"]),
        risk_limits=dict(row["risk_limits"]),
        member_count=member_count,
        kill_switch=row["kill_switch"],
    )


def _membership_account_ids(memberships: list[dict[str, Any]]) -> list[str]:
    return _unique_ordered(
        [membership["platform_account_id"] for membership in memberships]
    )


def _membership_roles(memberships: list[dict[str, Any]]) -> set[str]:
    return {membership["role"] for membership in memberships}


def _unique_ordered(values: list[str]) -> list[str]:
    seen: set[str] = set()
    unique_values: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            unique_values.append(value)
    return unique_values


def _in_filter(values: list[str]) -> str:
    return f"in.({','.join(values)})"


def _require_profile_store() -> None:
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_PROFILE_STORE_NOT_CONFIGURED",
        )


def _raise_profile_store_error(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        payload = response.json()
        detail = payload.get("message") if isinstance(payload, dict) else None
    except (AttributeError, TypeError, ValueError):
        detail = None
    status_code = {
        "PLATFORM_ACCOUNT_NOT_ALLOWED": 403,
        "PLATFORM_ACCOUNT_NOT_FOUND": 404,
        "PLATFORM_ACCOUNT_UNAVAILABLE": 409,
    }.get(detail, 503)
    if status_code != 503:
        raise HTTPException(status_code=status_code, detail=detail)
    raise HTTPException(status_code=503, detail="SUPABASE_PROFILE_STORE_UNAVAILABLE")
