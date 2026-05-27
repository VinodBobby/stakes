from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from fastapi import HTTPException, Path, status

from app.identity import current_user_profile
from app.schemas import UserProfileResponse


class Role(StrEnum):
    ADMIN = "admin"
    STRATEGY_AUTHOR = "strategy_author"
    REVIEWER = "reviewer"
    OPERATOR = "operator"
    TRADER_APPROVER = "trader_approver"
    AUDITOR = "auditor"


PROFILE_ROLES = {
    "admin": frozenset(
        {
            Role.ADMIN,
            Role.STRATEGY_AUTHOR,
            Role.REVIEWER,
            Role.OPERATOR,
            Role.TRADER_APPROVER,
            Role.AUDITOR,
        }
    ),
    "regular_user": frozenset({Role.STRATEGY_AUTHOR, Role.AUDITOR}),
}


def roles_for_profile(profile: UserProfileResponse) -> frozenset[Role]:
    return PROFILE_ROLES[profile.profile_type]


def require_role(*allowed_roles: Role) -> Callable[[], UserProfileResponse]:
    def dependency() -> UserProfileResponse:
        profile = current_user_profile()
        _require_role(profile, set(allowed_roles))
        return profile

    return dependency


def require_account_access(
    platform_account_id: str = Path(min_length=1),
) -> UserProfileResponse:
    profile = current_user_profile()
    if platform_account_id not in profile.accessible_platform_account_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="PLATFORM_ACCOUNT_NOT_ALLOWED",
        )
    return profile


def require_account_role(
    *allowed_roles: Role,
) -> Callable[[str], UserProfileResponse]:
    def dependency(
        platform_account_id: str = Path(min_length=1),
    ) -> UserProfileResponse:
        profile = require_account_access(platform_account_id)
        _require_role(profile, set(allowed_roles))
        return profile

    return dependency


def _require_role(profile: UserProfileResponse, allowed_roles: set[Role]) -> None:
    if not roles_for_profile(profile).intersection(allowed_roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="RBAC_ROLE_REQUIRED",
        )
