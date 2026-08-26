from fastapi import APIRouter, HTTPException, Query, Request

from app import main as main_module
from app.alpaca import AlpacaPaperTradingGateway, StaticAlpacaPortfolioGateway
from app.main import (
    ACCOUNT_OPERATOR_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
    ConnectedAccountPositionResponse,
    PortfolioSnapshotResponse,
)

router = APIRouter()


def _call_main(name: str, *args: object, **kwargs: object) -> object:
    return getattr(main_module, name)(*args, **kwargs)


def _proxy(name: str):
    def call(*args: object, **kwargs: object) -> object:
        return _call_main(name, *args, **kwargs)

    return call


build_alpaca_portfolio_gateway = _proxy("build_alpaca_portfolio_gateway")
current_user_profile = _proxy("current_user_profile")
default_alpaca_portfolio_gateway = _proxy("default_alpaca_portfolio_gateway")
default_portfolio_snapshot_store = _proxy("default_portfolio_snapshot_store")
get_broker_credential_secret_material = _proxy("get_broker_credential_secret_material")
get_current_portfolio = _proxy("get_current_portfolio")
get_current_portfolio_for_context = _proxy("get_current_portfolio_for_context")
is_demo_mode_enabled = _proxy("is_demo_mode_enabled")
list_connected_account_positions = _proxy("list_connected_account_positions")
list_portfolio_snapshots = _proxy("list_portfolio_snapshots")
refresh_alpaca_portfolio = _proxy("refresh_alpaca_portfolio")
require_current_account_context = _proxy("require_current_account_context")


@router.get(
    "/accounts/{platform_account_id}/connected-accounts/"
    "{connected_financial_account_id}/positions",
    response_model=list[ConnectedAccountPositionResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def connected_account_positions(
    platform_account_id: str,
    connected_financial_account_id: str,
) -> list[ConnectedAccountPositionResponse]:
    return list_connected_account_positions(
        platform_account_id,
        connected_financial_account_id,
    )


@router.get(
    "/accounts/{platform_account_id}/portfolio/current",
    response_model=PortfolioSnapshotResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def current_portfolio(
    platform_account_id: str,
    request: Request,
    connected_financial_account_id: str | None = Query(default=None),
) -> PortfolioSnapshotResponse:
    context = getattr(request.state, "account_context", None)
    if context is None:
        context = require_current_account_context()
    context.require_platform_account(platform_account_id)
    if connected_financial_account_id is not None:
        context.require_connected_financial_account(connected_financial_account_id)
    if connected_financial_account_id is None:
        return get_current_portfolio_for_context(context)
    return get_current_portfolio(
        context.platform_account_id,
        connected_financial_account_id,
    )


def _resolve_alpaca_paper_sync_context(
    platform_account_id: str,
    connected_financial_account_id: str,
) -> tuple[
    StaticAlpacaPortfolioGateway | AlpacaPaperTradingGateway,
    str | None,
]:
    if is_demo_mode_enabled():
        if connected_financial_account_id == "cfa-paper-lab":
            return default_alpaca_portfolio_gateway(), None
        raise HTTPException(status_code=404, detail="CONNECTED_ACCOUNT_NOT_FOUND")
    profile = current_user_profile()
    try:
        material = get_broker_credential_secret_material(
            profile,
            platform_account_id,
            connected_broker_account_id=connected_financial_account_id,
            provider="alpaca",
            environment="paper",
        )
    except HTTPException as error:
        if error.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail="CONNECTED_ACCOUNT_NOT_FOUND",
            ) from error
        raise
    if material.status != "active" or not material.provider_account_id:
        raise HTTPException(status_code=404, detail="CONNECTED_ACCOUNT_NOT_FOUND")
    return (
        build_alpaca_portfolio_gateway(material),
        material.provider_account_id,
    )


@router.get(
    "/accounts/{platform_account_id}/portfolio/snapshots",
    response_model=list[PortfolioSnapshotResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def portfolio_snapshots(platform_account_id: str) -> list[PortfolioSnapshotResponse]:
    return list_portfolio_snapshots(platform_account_id)


@router.post(
    "/accounts/{platform_account_id}/connected-accounts/"
    "{connected_financial_account_id}/sync",
    response_model=PortfolioSnapshotResponse,
    dependencies=ACCOUNT_OPERATOR_DEPENDENCIES,
)
def sync_connected_account(
    platform_account_id: str,
    connected_financial_account_id: str,
) -> PortfolioSnapshotResponse:
    gateway, expected_provider_account_id = _resolve_alpaca_paper_sync_context(
        platform_account_id,
        connected_financial_account_id,
    )
    return refresh_alpaca_portfolio(
        platform_account_id,
        connected_financial_account_id,
        gateway=gateway,
        store=default_portfolio_snapshot_store(),
        expected_provider_account_id=expected_provider_account_id,
    )
