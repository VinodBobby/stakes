from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import HTTPException

from app.auth import AuthContext
from app.config import settings
from app.schemas import PlatformAccountResponse, UserProfileResponse

PROFILE_COLUMNS = (
    "supabase_user_id,email,display_name,profile_type,status,"
    "assigned_platform_account_id,updated_at,created_at"
)


def resolve_or_create_profile(
    auth_context: AuthContext,
    platform_accounts: list[PlatformAccountResponse],
) -> UserProfileResponse:
    if not settings.supabase_url or not settings.supabase_service_role_key:
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_PROFILE_STORE_NOT_CONFIGURED",
        )

    row = _get_profile(auth_context.user_id)
    if row is None:
        row = _create_profile(auth_context)
    return _profile_from_row(row, platform_accounts)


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
    platform_accounts: list[PlatformAccountResponse],
) -> UserProfileResponse:
    profile_type = row["profile_type"]
    assigned_account_id = row.get("assigned_platform_account_id")
    accessible_account_ids = (
        [account.id for account in platform_accounts]
        if profile_type == "admin"
        else [assigned_account_id]
        if assigned_account_id
        else []
    )
    allowed_actions = _allowed_actions(profile_type, bool(assigned_account_id))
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
        last_login_at=row.get("updated_at") or row.get("created_at") or _now_iso(),
    )


def _allowed_actions(profile_type: str, has_assigned_account: bool) -> list[str]:
    if profile_type == "admin":
        return [
            "Switch account context",
            "Manage account users",
            "Create strategies",
            "Run decisions and backtests",
            "Approve paper orders",
            "Manage settings",
        ]
    if not has_assigned_account:
        return []
    return [
        "View assigned account",
        "Create strategy drafts",
        "Run decisions and backtests",
        "View paper orders",
    ]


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


def _raise_profile_store_error(response: httpx.Response) -> None:
    if response.is_success:
        return
    raise HTTPException(status_code=503, detail="SUPABASE_PROFILE_STORE_UNAVAILABLE")
