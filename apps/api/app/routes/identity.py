from fastapi import APIRouter

from app import main as main_module
from app.main import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
    ActiveAccountRequest,
    MeResponse,
    PlatformAccountResponse,
    UserProfileResponse,
)

router = APIRouter()


def _call_main(name: str, *args: object, **kwargs: object) -> object:
    return getattr(main_module, name)(*args, **kwargs)


def _proxy(name: str):
    def call(*args: object, **kwargs: object) -> object:
        return _call_main(name, *args, **kwargs)

    return call


current_me = _proxy("current_me")
current_user_profile = _proxy("current_user_profile")
get_platform_account = _proxy("get_platform_account")
list_platform_account_users = _proxy("list_platform_account_users")
list_platform_accounts = _proxy("list_platform_accounts")
set_active_platform_account = _proxy("set_active_platform_account")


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
