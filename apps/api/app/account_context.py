from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fastapi import HTTPException, status

from app.schemas import (
    ConnectedAccountResponse,
    PlatformAccountResponse,
    UserProfileResponse,
)

if TYPE_CHECKING:
    from app.auth import AuthContext


PROFILE_ROLE_NAMES: dict[str, frozenset[str]] = {
    "admin": frozenset(
        {
            "admin",
            "strategy_author",
            "reviewer",
            "operator",
            "trader_approver",
            "auditor",
        }
    ),
    "regular_user": frozenset({"strategy_author", "auditor"}),
}


@dataclass(frozen=True)
class AccountContext:
    """The authorized identity and tenant scope for one request or job."""

    actor: AuthContext
    profile: UserProfileResponse
    platform_account: PlatformAccountResponse
    roles: frozenset[str]
    environment: str
    connected_financial_account: ConnectedAccountResponse | None
    request_id: str
    correlation_id: str
    job_id: str | None = None

    @property
    def platform_account_id(self) -> str:
        return self.platform_account.id

    @property
    def connected_financial_account_id(self) -> str | None:
        if self.connected_financial_account is None:
            return None
        return self.connected_financial_account.id

    def require_platform_account(self, platform_account_id: str) -> None:
        if platform_account_id != self.platform_account_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="PLATFORM_ACCOUNT_CONTEXT_MISMATCH",
            )

    def require_connected_financial_account(
        self,
        connected_financial_account_id: str,
    ) -> ConnectedAccountResponse:
        connected_account = self.connected_financial_account
        if (
            connected_account is None
            or connected_account.id != connected_financial_account_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CONNECTED_ACCOUNT_NOT_ALLOWED",
            )
        if connected_account.platform_account_id != self.platform_account_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CONNECTED_ACCOUNT_NOT_ALLOWED",
            )
        return connected_account


_current_account_context: ContextVar[AccountContext | None] = ContextVar(
    "current_account_context",
    default=None,
)


def get_current_account_context() -> AccountContext | None:
    return _current_account_context.get()


def require_current_account_context() -> AccountContext:
    context = get_current_account_context()
    if context is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="ACCOUNT_CONTEXT_REQUIRED",
        )
    return context


def set_current_account_context(context: AccountContext) -> object:
    return _current_account_context.set(context)


def clear_current_account_context() -> None:
    _current_account_context.set(None)


def role_names_for_profile(profile: UserProfileResponse) -> frozenset[str]:
    return PROFILE_ROLE_NAMES[profile.profile_type]
