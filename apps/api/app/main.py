from fastapi import FastAPI

from app.alpaca import validate_alpaca_assets
from app.confidence import sample_strategy_confidence_history
from app.config import settings
from app.decisions import sample_single_stock_decision
from app.portfolio import refresh_alpaca_portfolio, sample_current_portfolio
from app.schemas import (
    AssetValidationResponse,
    CreateStrategyRequest,
    HealthResponse,
    MeResponse,
    PortfolioSnapshotResponse,
    SingleStockDecisionResponse,
    StrategyConfidenceAssessmentResponse,
    StrategyVersionResponse,
    ValidateAlpacaAssetsRequest,
)
from app.strategies import (
    build_strategy_version,
    sample_strategy_versions,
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


@app.post(
    "/accounts/{platform_account_id}/connected-accounts/"
    "{connected_financial_account_id}/sync",
    response_model=PortfolioSnapshotResponse,
)
def sync_connected_account(
    platform_account_id: str,
    connected_financial_account_id: str,
) -> PortfolioSnapshotResponse:
    return refresh_alpaca_portfolio(
        platform_account_id,
        connected_financial_account_id,
    )


@app.get(
    "/accounts/{platform_account_id}/strategies",
    response_model=list[StrategyVersionResponse],
)
def strategies(platform_account_id: str) -> list[StrategyVersionResponse]:
    return sample_strategy_versions(platform_account_id)


@app.post(
    "/accounts/{platform_account_id}/strategies",
    response_model=StrategyVersionResponse,
    status_code=201,
)
def create_strategy(
    platform_account_id: str,
    request: CreateStrategyRequest,
) -> StrategyVersionResponse:
    return build_strategy_version(platform_account_id, request)


@app.post(
    "/accounts/{platform_account_id}/alpaca/assets/validate",
    response_model=list[AssetValidationResponse],
)
def validate_assets(
    platform_account_id: str,
    request: ValidateAlpacaAssetsRequest,
) -> list[AssetValidationResponse]:
    return validate_alpaca_assets(request.symbols)


@app.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/confidence-history",
    response_model=list[StrategyConfidenceAssessmentResponse],
)
def strategy_confidence_history(
    platform_account_id: str,
    strategy_id: str,
) -> list[StrategyConfidenceAssessmentResponse]:
    return sample_strategy_confidence_history(platform_account_id, strategy_id)


@app.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/decision/current",
    response_model=SingleStockDecisionResponse,
)
def current_strategy_decision(
    platform_account_id: str,
    strategy_id: str,
) -> SingleStockDecisionResponse:
    return sample_single_stock_decision(platform_account_id, strategy_id)
