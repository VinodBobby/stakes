from collections.abc import Callable

from fastapi import APIRouter

from app.identity import (
    current_me as _current_me,
)
from app.identity import (
    current_user_profile as _current_user_profile,
)
from app.identity import (
    get_platform_account as _get_platform_account,
)
from app.identity import (
    list_platform_account_users as _list_platform_account_users,
)
from app.identity import (
    list_platform_accounts as _list_platform_accounts,
)
from app.identity import (
    set_active_platform_account as _set_active_platform_account,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
)
from app.schemas import (
    ActiveAccountRequest,
    MeResponse,
    PlatformAccountResponse,
    UserProfileResponse,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


current_me = _proxy("current_me", _current_me)
current_user_profile = _proxy("current_user_profile", _current_user_profile)
get_platform_account = _proxy("get_platform_account", _get_platform_account)
list_platform_account_users = _proxy(
    "list_platform_account_users", _list_platform_account_users
)
list_platform_accounts = _proxy("list_platform_accounts", _list_platform_accounts)
set_active_platform_account = _proxy(
    "set_active_platform_account", _set_active_platform_account
)


@router.get("/me", response_model=MeResponse)
def me() -> MeResponse:
    return current_me()


@router.get("/me/profile", response_model=UserProfileResponse)
def me_profile() -> UserProfileResponse:
    return current_user_profile()


@router.get("/me/accounts", response_model=list[PlatformAccountResponse])
def me_accounts() -> list[PlatformAccountResponse]:
    return list_platform_accounts()


@router.post("/me/active-account", response_model=MeResponse)
def me_active_account(request: ActiveAccountRequest) -> MeResponse:
    return set_active_platform_account(request.platform_account_id)


@router.get(
    "/platform-accounts/{platform_account_id}",
    response_model=PlatformAccountResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def platform_account(platform_account_id: str) -> PlatformAccountResponse:
    return get_platform_account(platform_account_id)


@router.get(
    "/platform-accounts/{platform_account_id}/users",
    response_model=list[UserProfileResponse],
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def platform_account_users(platform_account_id: str) -> list[UserProfileResponse]:
    return list_platform_account_users(platform_account_id)
