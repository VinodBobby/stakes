from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from fastapi import HTTPException, Path, Request, status

from app.account_context import AccountContext
from app.identity import current_user_profile, resolve_account_context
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
    request: Request,
    platform_account_id: str = Path(min_length=1),
) -> AccountContext:
    connected_financial_account_id = (
        request.path_params.get("connected_financial_account_id")
        or request.query_params.get("connected_financial_account_id")
    )
    request_id = getattr(request.state, "request_id", None) or request.headers.get(
        "x-request-id"
    ) or "account-request"
    correlation_id = request.headers.get("x-correlation-id") or request_id
    context = resolve_account_context(
        platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        request_id=request_id,
        correlation_id=correlation_id,
        job_id=request.headers.get("x-job-id"),
    )
    request.state.account_context = context
    return context


def require_account_context(
    request: Request,
    platform_account_id: str = Path(min_length=1),
) -> AccountContext:
    return require_account_access(request, platform_account_id)


def require_account_role(
    *allowed_roles: Role,
) -> Callable[[str], UserProfileResponse]:
    def dependency(
        request: Request,
        platform_account_id: str = Path(min_length=1),
    ) -> UserProfileResponse:
        context = require_account_context(request, platform_account_id)
        profile = context.profile
        _require_role(profile, set(allowed_roles))
        return profile

    return dependency


def _require_role(profile: UserProfileResponse, allowed_roles: set[Role]) -> None:
    if not roles_for_profile(profile).intersection(allowed_roles):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="RBAC_ROLE_REQUIRED",
        )
