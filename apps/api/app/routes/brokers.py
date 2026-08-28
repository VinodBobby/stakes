from collections.abc import Callable

from fastapi import APIRouter, HTTPException

from app.broker_integrations import (
    list_broker_integration_setups as _list_broker_integration_setups,
)
from app.identity import (
    current_user_profile as _current_user_profile,
)
from app.identity import (
    list_connected_accounts as _list_connected_accounts,
)
from app.portfolio import (
    refresh_broker_credential_portfolio as _refresh_broker_credential_portfolio,
)
from app.robinhood_crypto import (
    discover_robinhood_crypto_accounts as _discover_robinhood_crypto_accounts,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    ACCOUNT_OPERATOR_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
)
from app.schemas import (
    BrokerCredentialResolutionRequest,
    BrokerCredentialResolutionResponse,
    BrokerCredentialResponse,
    BrokerCredentialValidationResponse,
    BrokerFallbackPolicyResponse,
    BrokerIntegrationSetupResponse,
    ConnectedAccountResponse,
    CreateAlpacaBrokerCredentialRequest,
    CreateRobinhoodBrokerCredentialRequest,
    CreateRobinhoodBrokerCredentialsRequest,
    CreateSchwabBrokerCredentialRequest,
    CreateSchwabBrokerCredentialsRequest,
    PortfolioSnapshotResponse,
    RobinhoodCryptoAccountDiscoveryRequest,
    RobinhoodCryptoAccountDiscoveryResponse,
    SchwabOAuthAccountDiscoveryRequest,
    SchwabOAuthAccountDiscoveryResponse,
    SchwabOAuthConnectDiscoveredAccountsRequest,
    SchwabOAuthConnectRequest,
    SchwabOAuthStartRequest,
    SchwabOAuthStartResponse,
    UpdateBrokerCredentialRequest,
    UpdateBrokerFallbackPolicyRequest,
    ValidateAlpacaBrokerCredentialRequest,
)
from app.schwab import (
    build_schwab_oauth_start as _build_schwab_oauth_start,
)
from app.schwab import (
    consume_schwab_oauth_exchange as _consume_schwab_oauth_exchange,
)
from app.schwab import (
    create_schwab_oauth_exchange as _create_schwab_oauth_exchange,
)
from app.schwab import (
    exchange_schwab_authorization_code as _exchange_schwab_authorization_code,
)
from app.schwab import (
    fetch_schwab_account_numbers as _fetch_schwab_account_numbers,
)
from app.schwab import (
    verify_schwab_oauth_state as _verify_schwab_oauth_state,
)
from app.supabase_broker_credentials import (
    create_alpaca_broker_credential as _create_alpaca_broker_credential,
)
from app.supabase_broker_credentials import (
    create_robinhood_broker_credential as _create_robinhood_broker_credential,
)
from app.supabase_broker_credentials import (
    create_robinhood_broker_credentials as _create_robinhood_broker_credentials,
)
from app.supabase_broker_credentials import (
    create_schwab_broker_credential as _create_schwab_broker_credential,
)
from app.supabase_broker_credentials import (
    create_schwab_broker_credentials as _create_schwab_broker_credentials,
)
from app.supabase_broker_credentials import (
    list_broker_credentials as _list_broker_credentials,
)
from app.supabase_broker_credentials import (
    remove_broker_credential as _remove_broker_credential,
)
from app.supabase_broker_credentials import (
    update_broker_credential as _update_broker_credential,
)
from app.supabase_broker_credentials import (
    validate_alpaca_broker_credential as _validate_alpaca_broker_credential,
)
from app.supabase_broker_credentials import (
    validate_broker_credential as _validate_broker_credential,
)
from app.supabase_fallback_policies import (
    get_broker_fallback_policy as _get_broker_fallback_policy,
)
from app.supabase_fallback_policies import (
    resolve_broker_credential_source as _resolve_broker_credential_source,
)
from app.supabase_fallback_policies import (
    update_broker_fallback_policy as _update_broker_fallback_policy,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


build_schwab_oauth_start = _proxy("build_schwab_oauth_start", _build_schwab_oauth_start)
consume_schwab_oauth_exchange = _proxy(
    "consume_schwab_oauth_exchange", _consume_schwab_oauth_exchange
)
create_alpaca_broker_credential = _proxy(
    "create_alpaca_broker_credential", _create_alpaca_broker_credential
)
create_robinhood_broker_credential = _proxy(
    "create_robinhood_broker_credential", _create_robinhood_broker_credential
)
create_robinhood_broker_credentials = _proxy(
    "create_robinhood_broker_credentials", _create_robinhood_broker_credentials
)
create_schwab_broker_credential = _proxy(
    "create_schwab_broker_credential", _create_schwab_broker_credential
)
create_schwab_broker_credentials = _proxy(
    "create_schwab_broker_credentials", _create_schwab_broker_credentials
)
create_schwab_oauth_exchange = _proxy(
    "create_schwab_oauth_exchange", _create_schwab_oauth_exchange
)
current_user_profile = _proxy("current_user_profile", _current_user_profile)
discover_robinhood_crypto_accounts = _proxy(
    "discover_robinhood_crypto_accounts", _discover_robinhood_crypto_accounts
)
exchange_schwab_authorization_code = _proxy(
    "exchange_schwab_authorization_code", _exchange_schwab_authorization_code
)
fetch_schwab_account_numbers = _proxy(
    "fetch_schwab_account_numbers", _fetch_schwab_account_numbers
)
get_broker_fallback_policy = _proxy(
    "get_broker_fallback_policy", _get_broker_fallback_policy
)
list_broker_credentials = _proxy("list_broker_credentials", _list_broker_credentials)
update_broker_credential = _proxy(
    "update_broker_credential", _update_broker_credential
)
remove_broker_credential = _proxy(
    "remove_broker_credential", _remove_broker_credential
)
list_broker_integration_setups = _proxy(
    "list_broker_integration_setups", _list_broker_integration_setups
)
list_connected_accounts = _proxy("list_connected_accounts", _list_connected_accounts)
refresh_broker_credential_portfolio = _proxy(
    "refresh_broker_credential_portfolio", _refresh_broker_credential_portfolio
)
resolve_broker_credential_source = _proxy(
    "resolve_broker_credential_source", _resolve_broker_credential_source
)
update_broker_fallback_policy = _proxy(
    "update_broker_fallback_policy", _update_broker_fallback_policy
)
validate_alpaca_broker_credential = _proxy(
    "validate_alpaca_broker_credential", _validate_alpaca_broker_credential
)
validate_broker_credential = _proxy(
    "validate_broker_credential", _validate_broker_credential
)
verify_schwab_oauth_state = _proxy(
    "verify_schwab_oauth_state", _verify_schwab_oauth_state
)


@router.get(
    "/accounts/{platform_account_id}/connected-accounts",
    response_model=list[ConnectedAccountResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def connected_accounts(
    platform_account_id: str,
) -> list[ConnectedAccountResponse]:
    return list_connected_accounts(platform_account_id)


@router.get(
    "/broker-integrations",
    response_model=list[BrokerIntegrationSetupResponse],
)
def broker_integrations() -> list[BrokerIntegrationSetupResponse]:
    return list_broker_integration_setups()


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/alpaca/validate",
    response_model=BrokerCredentialValidationResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def validate_alpaca_paper_account(
    platform_account_id: str,
    request: ValidateAlpacaBrokerCredentialRequest,
) -> BrokerCredentialValidationResponse:
    profile = current_user_profile()
    return validate_alpaca_broker_credential(profile, platform_account_id, request)


@router.post(
    "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/validate",
    response_model=BrokerCredentialValidationResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def validate_stored_broker_credential(
    platform_account_id: str,
    broker_credential_id: str,
) -> BrokerCredentialValidationResponse:
    profile = current_user_profile()
    return validate_broker_credential(
        profile,
        platform_account_id,
        broker_credential_id,
    )


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/alpaca/connect",
    response_model=BrokerCredentialResponse,
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def connect_alpaca_paper_account(
    platform_account_id: str,
    request: CreateAlpacaBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    profile = current_user_profile()
    return create_alpaca_broker_credential(profile, platform_account_id, request)


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/schwab/connect",
    response_model=BrokerCredentialResponse,
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def connect_schwab_account(
    platform_account_id: str,
    request: CreateSchwabBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    profile = current_user_profile()
    return create_schwab_broker_credential(profile, platform_account_id, request)


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/schwab/connect-batch",
    response_model=list[BrokerCredentialResponse],
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def connect_schwab_accounts(
    platform_account_id: str,
    request: CreateSchwabBrokerCredentialsRequest,
) -> list[BrokerCredentialResponse]:
    profile = current_user_profile()
    return create_schwab_broker_credentials(profile, platform_account_id, request)


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/start",
    response_model=SchwabOAuthStartResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def start_schwab_oauth(
    platform_account_id: str,
    request: SchwabOAuthStartRequest,
) -> SchwabOAuthStartResponse:
    profile = current_user_profile()
    return build_schwab_oauth_start(
        profile=profile,
        platform_account_id=platform_account_id,
        request=request,
    )


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/discover",
    response_model=SchwabOAuthAccountDiscoveryResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def discover_schwab_oauth_accounts(
    platform_account_id: str,
    request: SchwabOAuthAccountDiscoveryRequest,
) -> SchwabOAuthAccountDiscoveryResponse:
    profile = current_user_profile()
    app_key = request.app_key.get_secret_value()
    app_secret = request.app_secret.get_secret_value()
    verify_schwab_oauth_state(
        profile=profile,
        platform_account_id=platform_account_id,
        app_key=app_key,
        redirect_uri=request.redirect_uri,
        state=request.state,
    )
    tokens = exchange_schwab_authorization_code(
        app_key=app_key,
        app_secret=app_secret,
        code=request.code.get_secret_value(),
        redirect_uri=request.redirect_uri,
    )
    if not tokens.refresh_token:
        raise HTTPException(
            status_code=502,
            detail="SCHWAB_OAUTH_REFRESH_TOKEN_MISSING",
        )
    accounts = fetch_schwab_account_numbers(access_token=tokens.access_token)
    exchange_token, expires_at = create_schwab_oauth_exchange(
        profile=profile,
        platform_account_id=platform_account_id,
        app_key=app_key,
        app_secret=app_secret,
        refresh_token=tokens.refresh_token,
        redirect_uri=request.redirect_uri,
    )
    return SchwabOAuthAccountDiscoveryResponse(
        provider="schwab",
        environment=request.environment,
        oauth_exchange_token=exchange_token,
        accounts=accounts,
        expires_at=expires_at,
    )


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect-discovered",
    response_model=list[BrokerCredentialResponse],
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def connect_discovered_schwab_oauth_accounts(
    platform_account_id: str,
    request: SchwabOAuthConnectDiscoveredAccountsRequest,
) -> list[BrokerCredentialResponse]:
    profile = current_user_profile()
    exchange = consume_schwab_oauth_exchange(
        profile=profile,
        platform_account_id=platform_account_id,
        oauth_exchange_token=request.oauth_exchange_token.get_secret_value(),
    )
    return create_schwab_broker_credentials(
        profile,
        platform_account_id,
        CreateSchwabBrokerCredentialsRequest(
            environment=request.environment,
            nickname=request.nickname,
            app_key=exchange.app_key,
            app_secret=exchange.app_secret,
            refresh_token=exchange.refresh_token,
            redirect_uri=exchange.redirect_uri,
            accounts=request.accounts,
            default_account_hash=request.default_account_hash,
        ),
    )


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect",
    response_model=list[BrokerCredentialResponse],
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def connect_schwab_oauth_accounts(
    platform_account_id: str,
    request: SchwabOAuthConnectRequest,
) -> list[BrokerCredentialResponse]:
    profile = current_user_profile()
    app_key = request.app_key.get_secret_value()
    app_secret = request.app_secret.get_secret_value()
    verify_schwab_oauth_state(
        profile=profile,
        platform_account_id=platform_account_id,
        app_key=app_key,
        redirect_uri=request.redirect_uri,
        state=request.state,
    )
    tokens = exchange_schwab_authorization_code(
        app_key=app_key,
        app_secret=app_secret,
        code=request.code.get_secret_value(),
        redirect_uri=request.redirect_uri,
    )
    if not tokens.refresh_token:
        raise HTTPException(
            status_code=502,
            detail="SCHWAB_OAUTH_REFRESH_TOKEN_MISSING",
        )
    return create_schwab_broker_credentials(
        profile,
        platform_account_id,
        CreateSchwabBrokerCredentialsRequest(
            environment=request.environment,
            nickname=request.nickname,
            app_key=app_key,
            app_secret=app_secret,
            refresh_token=tokens.refresh_token,
            redirect_uri=request.redirect_uri,
            accounts=request.accounts,
            default_account_hash=request.default_account_hash,
        ),
    )


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/robinhood/discover",
    response_model=RobinhoodCryptoAccountDiscoveryResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def discover_robinhood_accounts(
    platform_account_id: str,
    request: RobinhoodCryptoAccountDiscoveryRequest,
) -> RobinhoodCryptoAccountDiscoveryResponse:
    current_user_profile()
    discovery = discover_robinhood_crypto_accounts(
        api_key=request.api_key.get_secret_value(),
        base64_private_key=request.base64_private_key.get_secret_value(),
    )
    return RobinhoodCryptoAccountDiscoveryResponse(
        provider="robinhood",
        environment=request.environment,
        accounts=discovery.accounts,
        request_metadata=discovery.request_metadata,
    )


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/robinhood/connect",
    response_model=BrokerCredentialResponse,
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def connect_robinhood_account(
    platform_account_id: str,
    request: CreateRobinhoodBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    profile = current_user_profile()
    return create_robinhood_broker_credential(profile, platform_account_id, request)


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/robinhood/connect-batch",
    response_model=list[BrokerCredentialResponse],
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def connect_robinhood_accounts(
    platform_account_id: str,
    request: CreateRobinhoodBrokerCredentialsRequest,
) -> list[BrokerCredentialResponse]:
    profile = current_user_profile()
    return create_robinhood_broker_credentials(profile, platform_account_id, request)


@router.get(
    "/accounts/{platform_account_id}/broker-credentials",
    response_model=list[BrokerCredentialResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def broker_credentials(platform_account_id: str) -> list[BrokerCredentialResponse]:
    profile = current_user_profile()
    return list_broker_credentials(profile, platform_account_id)


@router.patch(
    "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
    response_model=BrokerCredentialResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def patch_broker_credential(
    platform_account_id: str,
    broker_credential_id: str,
    request: UpdateBrokerCredentialRequest,
) -> BrokerCredentialResponse:
    profile = current_user_profile()
    return update_broker_credential(
        profile,
        platform_account_id,
        broker_credential_id,
        request,
    )


@router.delete(
    "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}",
    response_model=BrokerCredentialResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def delete_broker_credential(
    platform_account_id: str,
    broker_credential_id: str,
) -> BrokerCredentialResponse:
    profile = current_user_profile()
    return remove_broker_credential(profile, platform_account_id, broker_credential_id)


@router.post(
    "/accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/sync",
    response_model=PortfolioSnapshotResponse,
    dependencies=ACCOUNT_OPERATOR_DEPENDENCIES,
)
def sync_broker_credential(
    platform_account_id: str,
    broker_credential_id: str,
) -> PortfolioSnapshotResponse:
    profile = current_user_profile()
    return refresh_broker_credential_portfolio(
        profile,
        platform_account_id,
        broker_credential_id,
    )


@router.get(
    "/accounts/{platform_account_id}/broker-fallback-policy",
    response_model=BrokerFallbackPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def broker_fallback_policy(platform_account_id: str) -> BrokerFallbackPolicyResponse:
    profile = current_user_profile()
    return get_broker_fallback_policy(profile, platform_account_id)


@router.patch(
    "/accounts/{platform_account_id}/broker-fallback-policy",
    response_model=BrokerFallbackPolicyResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def patch_broker_fallback_policy(
    platform_account_id: str,
    request: UpdateBrokerFallbackPolicyRequest,
) -> BrokerFallbackPolicyResponse:
    profile = current_user_profile()
    return update_broker_fallback_policy(profile, platform_account_id, request)


@router.post(
    "/accounts/{platform_account_id}/broker-credential-resolution",
    response_model=BrokerCredentialResolutionResponse,
    dependencies=ACCOUNT_OPERATOR_DEPENDENCIES,
)
def broker_credential_resolution(
    platform_account_id: str,
    request: BrokerCredentialResolutionRequest | None = None,
) -> BrokerCredentialResolutionResponse:
    profile = current_user_profile()
    return resolve_broker_credential_source(profile, platform_account_id, request)
