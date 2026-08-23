from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException, status

from app.account_context import (
    AccountContext,
    role_names_for_profile,
    set_current_account_context,
)
from app.audit_events import record_audit_event
from app.auth import get_current_auth_context
from app.config import settings
from app.demo import is_demo_mode_enabled
from app.schemas import (
    ConnectedAccountResponse,
    MeResponse,
    PlatformAccountResponse,
    UserProfileResponse,
)
from app.supabase_profiles import (
    list_accessible_platform_accounts,
    list_account_membership_profiles,
    persist_active_platform_account,
    resolve_or_create_profile,
    update_platform_account_kill_switch,
)

PLATFORM_ACCOUNTS = [
    PlatformAccountResponse(
        id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
        name="Internal Strategy Lab",
        status="active",
        default_currency="USD",
        created_at="2026-01-18T14:30:00Z",
        allowed_asset_classes=["US equities", "ETFs", "cash"],
        feature_flags=["AI proposals", "Backtesting", "Paper deployment"],
        risk_limits={
            "maxStrategyAllocation": "25%",
            "maxSinglePosition": "10%",
            "minCashBuffer": "5%",
        },
        member_count=2,
        kill_switch="inactive",
    ),
    PlatformAccountResponse(
        id="7e15af42-8e5c-471f-bb25-8ef38cdd6887",
        name="ETF Rotation Desk",
        status="active",
        default_currency="USD",
        created_at="2026-02-03T16:15:00Z",
        allowed_asset_classes=["ETFs", "treasury ETFs", "cash"],
        feature_flags=["AI proposals", "Backtesting"],
        risk_limits={
            "maxStrategyAllocation": "20%",
            "maxSinglePosition": "15%",
            "minCashBuffer": "8%",
        },
        member_count=1,
        kill_switch="armed",
    ),
]

_KILL_SWITCH_OVERRIDES: dict[str, Literal["inactive", "armed"]] = {}
_LOCAL_ACTIVE_ACCOUNT_PREFERENCES: dict[str, str] = {}

USER_PROFILES = [
    UserProfileResponse(
        user_id="usr-admin",
        email="admin@stakes.example.com",
        display_name="Admin Operator",
        profile_type="admin",
        status="active",
        assigned_platform_account_id=None,
        accessible_platform_account_ids=[account.id for account in PLATFORM_ACCOUNTS],
        allowed_actions=[
            "Switch account context",
            "Manage account users",
            "Create strategies",
            "Run decisions and backtests",
            "Approve paper orders",
            "Manage settings",
        ],
        restricted_actions=["Submit live-money orders"],
        last_login_at="2026-05-13T13:42:00Z",
        active_platform_account_id=None,
    ),
    UserProfileResponse(
        user_id="usr-analyst",
        email="analyst@stakes.example.com",
        display_name="Strategy Analyst",
        profile_type="regular_user",
        status="active",
        assigned_platform_account_id=PLATFORM_ACCOUNTS[0].id,
        accessible_platform_account_ids=[PLATFORM_ACCOUNTS[0].id],
        allowed_actions=[
            "View assigned account",
            "Create strategy drafts",
            "Run decisions and backtests",
            "View paper orders",
        ],
        restricted_actions=[
            "Switch account context",
            "Manage account users",
            "Manage settings",
            "Submit live-money orders",
        ],
        last_login_at="2026-05-13T12:05:00Z",
        active_platform_account_id=PLATFORM_ACCOUNTS[0].id,
    ),
]


def current_user_profile() -> UserProfileResponse:
    auth_context = get_current_auth_context()
    if auth_context is None:
        if is_demo_mode_enabled():
            return USER_PROFILES[0]
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="AUTHENTICATION_REQUIRED",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if settings.auth_mode == "supabase":
        return resolve_or_create_profile(auth_context)

    if is_demo_mode_enabled():
        for profile in USER_PROFILES:
            if (
                profile.user_id == auth_context.user_id
                or profile.email == auth_context.email
            ):
                active_account_id = _LOCAL_ACTIVE_ACCOUNT_PREFERENCES.get(
                    auth_context.user_id,
                    profile.active_platform_account_id,
                )
                return profile.model_copy(
                    update={
                        "user_id": auth_context.user_id,
                        "email": auth_context.email,
                        "active_platform_account_id": active_account_id,
                    }
                )

    return UserProfileResponse(
        user_id=auth_context.user_id,
        email=auth_context.email,
        display_name=_display_name_from_email(auth_context.email),
        profile_type="regular_user",
        status="invited",
        assigned_platform_account_id=None,
        accessible_platform_account_ids=[],
        allowed_actions=[],
        restricted_actions=[
            "View assigned account",
            "Switch account context",
            "Create strategy drafts",
            "Run decisions and backtests",
            "View paper orders",
            "Manage account users",
            "Manage settings",
            "Submit live-money orders",
        ],
        last_login_at="2026-05-13T12:05:00Z",
        active_platform_account_id=_LOCAL_ACTIVE_ACCOUNT_PREFERENCES.get(
            auth_context.user_id
        ),
    )


def resolve_account_context(
    platform_account_id: str,
    *,
    connected_financial_account_id: str | None = None,
    request_id: str = "account-context-unbound",
    correlation_id: str | None = None,
    job_id: str | None = None,
) -> AccountContext:
    """Resolve and bind one authorized platform-account scope."""

    auth_context = get_current_auth_context()
    if auth_context is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="AUTHENTICATION_REQUIRED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    profile = current_user_profile()
    if platform_account_id not in profile.accessible_platform_account_ids:
        raise HTTPException(
            status_code=403,
            detail="PLATFORM_ACCOUNT_NOT_ALLOWED",
        )

    platform_account = next(
        (
            account
            for account in list_platform_accounts()
            if account.id == platform_account_id
        ),
        None,
    )
    if platform_account is None:
        raise HTTPException(
            status_code=404,
            detail="PLATFORM_ACCOUNT_NOT_FOUND",
        )
    if platform_account.status != "active":
        raise HTTPException(
            status_code=409,
            detail="PLATFORM_ACCOUNT_UNAVAILABLE",
        )

    connected_account = None
    if connected_financial_account_id is not None:
        connected_account = next(
            (
                account
                for account in list_connected_accounts(platform_account_id)
                if account.id == connected_financial_account_id
            ),
            None,
        )
        if connected_account is None:
            connected_account_belongs_to_other_scope = any(
                account.id != platform_account_id
                and any(
                    connected.id == connected_financial_account_id
                    for connected in list_connected_accounts(account.id)
                )
                for account in list_platform_accounts()
            )
            if connected_account_belongs_to_other_scope:
                raise HTTPException(
                    status_code=403,
                    detail="CONNECTED_ACCOUNT_NOT_ALLOWED",
                )
            raise HTTPException(
                status_code=404,
                detail="CONNECTED_ACCOUNT_NOT_FOUND",
            )

    context = AccountContext(
        actor=auth_context,
        profile=profile,
        platform_account=platform_account,
        roles=role_names_for_profile(profile),
        environment=settings.environment,
        connected_financial_account=connected_account,
        request_id=request_id,
        correlation_id=correlation_id or request_id,
        job_id=job_id,
    )
    set_current_account_context(context)
    return context


def _display_name_from_email(email: str) -> str:
    local_part = email.split("@", maxsplit=1)[0]
    return local_part.replace(".", " ").replace("_", " ").title() or "Stakes User"


def current_me() -> MeResponse:
    profile = current_user_profile()
    accounts = list_platform_accounts()
    return MeResponse(
        user_id=profile.user_id,
        email=profile.email,
        profile_type=profile.profile_type,
        active_platform_account_id=_effective_active_platform_account_id(
            profile,
            accounts,
        ),
        accessible_platform_account_ids=profile.accessible_platform_account_ids,
    )


def set_active_platform_account(platform_account_id: str) -> MeResponse:
    auth_context = get_current_auth_context()
    if auth_context is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="AUTHENTICATION_REQUIRED",
            headers={"WWW-Authenticate": "Bearer"},
        )
    profile = current_user_profile()
    if platform_account_id not in profile.accessible_platform_account_ids:
        raise HTTPException(status_code=403, detail="PLATFORM_ACCOUNT_NOT_ALLOWED")
    account = next(
        (
            account
            for account in list_platform_accounts()
            if account.id == platform_account_id
        ),
        None,
    )
    if account is None:
        raise HTTPException(status_code=404, detail="PLATFORM_ACCOUNT_NOT_FOUND")
    if account.status != "active":
        raise HTTPException(status_code=409, detail="PLATFORM_ACCOUNT_UNAVAILABLE")

    if settings.auth_mode == "supabase":
        persist_active_platform_account(auth_context, platform_account_id)
    else:
        previous_account_id = _LOCAL_ACTIVE_ACCOUNT_PREFERENCES.get(
            auth_context.user_id
        )
        _LOCAL_ACTIVE_ACCOUNT_PREFERENCES[auth_context.user_id] = platform_account_id
        try:
            record_audit_event(
                platform_account_id=platform_account_id,
                actor_type="user",
                actor_id=auth_context.user_id,
                action="account.context_switched",
                object_type="platform_account",
                object_id=platform_account_id,
                reason_codes=["ACTIVE_PLATFORM_ACCOUNT_SELECTED"],
                occurred_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
        except Exception:
            if previous_account_id is None:
                _LOCAL_ACTIVE_ACCOUNT_PREFERENCES.pop(auth_context.user_id, None)
            else:
                _LOCAL_ACTIVE_ACCOUNT_PREFERENCES[
                    auth_context.user_id
                ] = previous_account_id
            raise
    return current_me()


def list_platform_accounts() -> list[PlatformAccountResponse]:
    auth_context = get_current_auth_context()
    if settings.auth_mode == "supabase" and auth_context is not None:
        accounts = list_accessible_platform_accounts(auth_context)
    else:
        profile = current_user_profile()
        accounts = [
            account
            for account in PLATFORM_ACCOUNTS
            if account.id in profile.accessible_platform_account_ids
        ]

    return [
        account.model_copy(
            update={
                "kill_switch": _KILL_SWITCH_OVERRIDES.get(
                    account.id,
                    account.kill_switch,
                )
            }
        )
        for account in accounts
    ]


def get_platform_account(platform_account_id: str) -> PlatformAccountResponse:
    for account in list_platform_accounts():
        if account.id == platform_account_id:
            return account
    raise HTTPException(status_code=404, detail="PLATFORM_ACCOUNT_NOT_FOUND")


def set_platform_account_kill_switch(
    platform_account_id: str,
    *,
    armed: bool,
) -> PlatformAccountResponse:
    get_platform_account(platform_account_id)
    if settings.auth_mode == "supabase" and get_current_auth_context() is not None:
        update_platform_account_kill_switch(platform_account_id, armed=armed)
        return get_platform_account(platform_account_id)
    _KILL_SWITCH_OVERRIDES[platform_account_id] = "armed" if armed else "inactive"
    return get_platform_account(platform_account_id)


def reset_platform_account_kill_switch_overrides() -> None:
    _KILL_SWITCH_OVERRIDES.clear()


def reset_active_platform_account_preferences() -> None:
    _LOCAL_ACTIVE_ACCOUNT_PREFERENCES.clear()


def _effective_active_platform_account_id(
    profile: UserProfileResponse,
    accounts: list[PlatformAccountResponse],
) -> str | None:
    account_id = profile.active_platform_account_id
    if account_id is None or account_id not in profile.accessible_platform_account_ids:
        return None
    account = next((account for account in accounts if account.id == account_id), None)
    if account is None or account.status != "active":
        return None
    return account_id


def list_platform_account_users(platform_account_id: str) -> list[UserProfileResponse]:
    get_platform_account(platform_account_id)
    if settings.auth_mode == "supabase" and get_current_auth_context() is not None:
        return list_account_membership_profiles(platform_account_id)
    if not is_demo_mode_enabled():
        return []
    return [
        profile
        for profile in USER_PROFILES
        if platform_account_id in profile.accessible_platform_account_ids
    ]


def list_connected_accounts(
    platform_account_id: str,
) -> list[ConnectedAccountResponse]:
    from app.portfolio import list_connected_account_summaries

    return list_connected_account_summaries(platform_account_id)
