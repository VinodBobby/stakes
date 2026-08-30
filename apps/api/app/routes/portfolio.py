from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request

from app.account_context import (
    require_current_account_context as _require_current_account_context,
)
from app.alpaca import AlpacaPaperTradingGateway, StaticAlpacaPortfolioGateway
from app.alpaca import (
    default_alpaca_portfolio_gateway as _default_alpaca_portfolio_gateway,
)
from app.demo import (
    is_demo_mode_enabled as _is_demo_mode_enabled,
)
from app.identity import (
    current_user_profile as _current_user_profile,
)
from app.operations import (
    list_connected_account_positions as _list_connected_account_positions,
)
from app.portfolio import (
    build_alpaca_portfolio_gateway as _build_alpaca_portfolio_gateway,
)
from app.portfolio import (
    default_portfolio_snapshot_store as _default_portfolio_snapshot_store,
)
from app.portfolio import (
    get_current_portfolio as _get_current_portfolio,
)
from app.portfolio import (
    get_current_portfolio_for_context as _get_current_portfolio_for_context,
)
from app.portfolio import (
    get_portfolio_snapshot_at as _get_portfolio_snapshot_at,
)
from app.portfolio import (
    list_portfolio_snapshot_history as _list_portfolio_snapshot_history,
)
from app.portfolio import (
    list_portfolio_snapshots as _list_portfolio_snapshots,
)
from app.portfolio import (
    maintain_portfolio_snapshot_history as _maintain_portfolio_snapshot_history,
)
from app.portfolio import (
    rebuild_current_portfolio_projection as _rebuild_current_portfolio_projection,
)
from app.portfolio import (
    refresh_alpaca_portfolio as _refresh_alpaca_portfolio,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    ACCOUNT_OPERATOR_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
)
from app.schemas import (
    ConnectedAccountPositionResponse,
    PortfolioSnapshotHistoryPageResponse,
    PortfolioSnapshotMaintenanceResponse,
    PortfolioSnapshotProjectionRebuildResponse,
    PortfolioSnapshotResponse,
)
from app.supabase_broker_credentials import (
    get_broker_credential_secret_material as _get_broker_credential_secret_material,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


build_alpaca_portfolio_gateway = _proxy(
    "build_alpaca_portfolio_gateway", _build_alpaca_portfolio_gateway
)
current_user_profile = _proxy("current_user_profile", _current_user_profile)
default_alpaca_portfolio_gateway = _proxy(
    "default_alpaca_portfolio_gateway", _default_alpaca_portfolio_gateway
)
default_portfolio_snapshot_store = _proxy(
    "default_portfolio_snapshot_store", _default_portfolio_snapshot_store
)
get_broker_credential_secret_material = _proxy(
    "get_broker_credential_secret_material", _get_broker_credential_secret_material
)
get_current_portfolio = _proxy("get_current_portfolio", _get_current_portfolio)
get_current_portfolio_for_context = _proxy(
    "get_current_portfolio_for_context", _get_current_portfolio_for_context
)
get_portfolio_snapshot_at = _proxy(
    "get_portfolio_snapshot_at", _get_portfolio_snapshot_at
)
is_demo_mode_enabled = _proxy("is_demo_mode_enabled", _is_demo_mode_enabled)
list_connected_account_positions = _proxy(
    "list_connected_account_positions", _list_connected_account_positions
)
list_portfolio_snapshot_history = _proxy(
    "list_portfolio_snapshot_history", _list_portfolio_snapshot_history
)
list_portfolio_snapshots = _proxy("list_portfolio_snapshots", _list_portfolio_snapshots)
maintain_portfolio_snapshot_history = _proxy(
    "maintain_portfolio_snapshot_history", _maintain_portfolio_snapshot_history
)
rebuild_current_portfolio_projection = _proxy(
    "rebuild_current_portfolio_projection", _rebuild_current_portfolio_projection
)
refresh_alpaca_portfolio = _proxy("refresh_alpaca_portfolio", _refresh_alpaca_portfolio)
require_current_account_context = _proxy(
    "require_current_account_context", _require_current_account_context
)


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


def _require_portfolio_context(
    request: Request,
    platform_account_id: str,
    connected_financial_account_id: str | None = None,
):
    context = getattr(request.state, "account_context", None)
    if context is None:
        context = require_current_account_context()
    context.require_platform_account(platform_account_id)
    if connected_financial_account_id is not None:
        context.require_connected_financial_account(connected_financial_account_id)
    return context


@router.get(
    "/accounts/{platform_account_id}/portfolio/snapshot-history",
    response_model=(
        PortfolioSnapshotHistoryPageResponse | list[PortfolioSnapshotResponse]
    ),
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def portfolio_snapshot_history(
    platform_account_id: str,
    request: Request,
    connected_financial_account_id: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=500),
    cursor: str | None = Query(default=None, max_length=512),
) -> PortfolioSnapshotHistoryPageResponse | list[PortfolioSnapshotResponse]:
    _require_portfolio_context(
        request,
        platform_account_id,
        connected_financial_account_id,
    )
    page = list_portfolio_snapshot_history(
        platform_account_id,
        connected_financial_account_id,
        limit=limit or 100,
        cursor=cursor,
    )
    if isinstance(page, list):
        return page
    if limit is None and cursor is None:
        return page.items
    return page


@router.get(
    "/accounts/{platform_account_id}/portfolio/snapshot-history/at",
    response_model=PortfolioSnapshotResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def portfolio_snapshot_history_at(
    platform_account_id: str,
    request: Request,
    observed_at: datetime,
    connected_financial_account_id: str = Query(min_length=1),
) -> PortfolioSnapshotResponse:
    _require_portfolio_context(
        request,
        platform_account_id,
        connected_financial_account_id,
    )
    snapshot = get_portfolio_snapshot_at(
        platform_account_id,
        connected_financial_account_id,
        observed_at,
    )
    if snapshot is None:
        raise HTTPException(status_code=404, detail="PORTFOLIO_SNAPSHOT_NOT_FOUND")
    return snapshot


@router.post(
    "/accounts/{platform_account_id}/portfolio/snapshot-history/rebuild",
    response_model=PortfolioSnapshotProjectionRebuildResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def rebuild_portfolio_snapshot_projection(
    platform_account_id: str,
    request: Request,
    connected_financial_account_id: str | None = Query(default=None),
) -> PortfolioSnapshotProjectionRebuildResponse:
    _require_portfolio_context(
        request,
        platform_account_id,
        connected_financial_account_id,
    )
    rebuild_current_portfolio_projection(
        platform_account_id,
        connected_financial_account_id,
    )
    return PortfolioSnapshotProjectionRebuildResponse(
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
    )


@router.post(
    "/accounts/{platform_account_id}/portfolio/snapshot-history/maintenance",
    response_model=PortfolioSnapshotMaintenanceResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def maintain_portfolio_snapshot_history_route(
    platform_account_id: str,
    request: Request,
) -> PortfolioSnapshotMaintenanceResponse:
    _require_portfolio_context(request, platform_account_id)
    return maintain_portfolio_snapshot_history(platform_account_id)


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
