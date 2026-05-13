from fastapi import FastAPI

from app.config import settings
from app.portfolio import sample_current_portfolio
from app.schemas import (
    CreateSingleStockStrategyRequest,
    HealthResponse,
    MeResponse,
    PortfolioSnapshotResponse,
    SingleStockStrategyVersionResponse,
)
from app.strategies import (
    build_single_stock_strategy_version,
    sample_single_stock_strategies,
)

app = FastAPI(title="Stakes API", version=settings.app_version)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        service=settings.app_name,
        status="ok",
        version=settings.app_version,
    )


@app.get("/me", response_model=MeResponse)
def me() -> MeResponse:
    return MeResponse(
        user_id="00000000-0000-0000-0000-000000000000",
        email="local@example.com",
        profile_type="admin",
        active_platform_account_id=None,
        accessible_platform_account_ids=[],
    )


@app.get(
    "/accounts/{platform_account_id}/portfolio/current",
    response_model=PortfolioSnapshotResponse,
)
def current_portfolio(platform_account_id: str) -> PortfolioSnapshotResponse:
    return sample_current_portfolio(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/portfolio/snapshots",
    response_model=list[PortfolioSnapshotResponse],
)
def portfolio_snapshots(platform_account_id: str) -> list[PortfolioSnapshotResponse]:
    return [sample_current_portfolio(platform_account_id)]


@app.get(
    "/accounts/{platform_account_id}/strategies",
    response_model=list[SingleStockStrategyVersionResponse],
)
def strategies(platform_account_id: str) -> list[SingleStockStrategyVersionResponse]:
    return sample_single_stock_strategies(platform_account_id)


@app.post(
    "/accounts/{platform_account_id}/strategies",
    response_model=SingleStockStrategyVersionResponse,
    status_code=201,
)
def create_strategy(
    platform_account_id: str,
    request: CreateSingleStockStrategyRequest,
) -> SingleStockStrategyVersionResponse:
    return build_single_stock_strategy_version(platform_account_id, request)
