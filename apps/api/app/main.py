from typing import Literal

from fastapi import Depends, FastAPI, Response, status
from fastapi.middleware.cors import CORSMiddleware

from app.alpaca import validate_alpaca_assets
from app.audit_events import list_audit_events
from app.auth import require_authenticated_request
from app.backtests import (
    get_backtest_equity_curve,
    get_backtest_result,
    get_backtest_trades,
    run_single_stock_backtest,
    sample_backtest_results,
)
from app.comparisons import compare_strategies
from app.confidence import sample_strategy_confidence_history
from app.config import settings
from app.decisions import sample_single_stock_decision
from app.health import build_readiness
from app.identity import (
    current_me,
    current_user_profile,
    get_platform_account,
    list_connected_accounts,
    list_platform_account_users,
    list_platform_accounts,
    set_active_platform_account,
)
from app.operations import (
    get_account_settings,
    get_retention_policy,
    get_risk_policy,
    list_alerts,
    list_connected_account_positions,
    list_deployments,
    list_jobs,
    list_provider_requests,
    list_risk_checks,
)
from app.order_previews import sample_paper_order_preview
from app.paper_orders import (
    get_paper_order,
    list_paper_orders,
    reconcile_paper_order,
    submit_paper_order,
)
from app.portfolio import refresh_alpaca_portfolio, sample_current_portfolio
from app.schemas import (
    AccountSettingsResponse,
    ActiveAccountRequest,
    AlertResponse,
    AssetValidationResponse,
    AuditEventResponse,
    BacktestEquityCurvePointResponse,
    BacktestResultResponse,
    BacktestTradeResponse,
    ConnectedAccountPositionResponse,
    ConnectedAccountResponse,
    CreateBacktestRequest,
    CreateStrategyRequest,
    DeploymentResponse,
    HealthResponse,
    JobResponse,
    MeResponse,
    PaperOrderApprovalRequest,
    PaperOrderPreviewResponse,
    PaperOrderResponse,
    PlatformAccountResponse,
    PortfolioSnapshotResponse,
    ProviderRequestResponse,
    ReadinessResponse,
    RetentionPolicyResponse,
    RiskCheckResponse,
    RiskPolicyResponse,
    SingleStockDecisionResponse,
    StrategyComparisonItemResponse,
    StrategyConfidenceAssessmentResponse,
    StrategyVersionResponse,
    UserProfileResponse,
    ValidateAlpacaAssetsRequest,
)
from app.strategies import (
    build_strategy_version,
    sample_strategy_versions,
)

app = FastAPI(
    title="Stakes API",
    version=settings.app_version,
    dependencies=[Depends(require_authenticated_request)],
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3001",
        "https://stakes-app.vercel.app",
        "https://stakes.vinod.one",
        "https://www.stakes.vinod.one",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        service=settings.app_name,
        status="ok",
        version=settings.app_version,
    )


@app.get("/health/ready", response_model=ReadinessResponse)
def readiness(response: Response) -> ReadinessResponse:
    readiness_response = build_readiness()
    if readiness_response.status == "fail":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return readiness_response


@app.get("/me", response_model=MeResponse)
def me() -> MeResponse:
    return current_me()


@app.get("/me/profile", response_model=UserProfileResponse)
def me_profile() -> UserProfileResponse:
    return current_user_profile()


@app.get("/me/accounts", response_model=list[PlatformAccountResponse])
def me_accounts() -> list[PlatformAccountResponse]:
    return list_platform_accounts()


@app.post("/me/active-account", response_model=MeResponse)
def me_active_account(request: ActiveAccountRequest) -> MeResponse:
    return set_active_platform_account(request.platform_account_id)


@app.get(
    "/platform-accounts/{platform_account_id}",
    response_model=PlatformAccountResponse,
)
def platform_account(platform_account_id: str) -> PlatformAccountResponse:
    return get_platform_account(platform_account_id)


@app.get(
    "/platform-accounts/{platform_account_id}/users",
    response_model=list[UserProfileResponse],
)
def platform_account_users(platform_account_id: str) -> list[UserProfileResponse]:
    return list_platform_account_users(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/connected-accounts",
    response_model=list[ConnectedAccountResponse],
)
def connected_accounts(
    platform_account_id: str,
) -> list[ConnectedAccountResponse]:
    return list_connected_accounts(platform_account_id)


@app.post(
    "/accounts/{platform_account_id}/connected-accounts/alpaca/connect",
    response_model=ConnectedAccountResponse,
    status_code=201,
)
def connect_alpaca_paper_account(
    platform_account_id: str,
) -> ConnectedAccountResponse:
    return list_connected_accounts(platform_account_id)[0]


@app.get(
    "/accounts/{platform_account_id}/connected-accounts/"
    "{connected_financial_account_id}/positions",
    response_model=list[ConnectedAccountPositionResponse],
)
def connected_account_positions(
    platform_account_id: str,
    connected_financial_account_id: str,
) -> list[ConnectedAccountPositionResponse]:
    return list_connected_account_positions(
        platform_account_id,
        connected_financial_account_id,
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


@app.post(
    "/accounts/{platform_account_id}/backtests",
    response_model=BacktestResultResponse,
    status_code=201,
)
def create_backtest(
    platform_account_id: str,
    request: CreateBacktestRequest,
) -> BacktestResultResponse:
    return run_single_stock_backtest(platform_account_id, request)


@app.get(
    "/accounts/{platform_account_id}/backtests",
    response_model=list[BacktestResultResponse],
)
def backtests(platform_account_id: str) -> list[BacktestResultResponse]:
    return sample_backtest_results(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/jobs",
    response_model=list[JobResponse],
)
def jobs(platform_account_id: str) -> list[JobResponse]:
    return list_jobs(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/alerts",
    response_model=list[AlertResponse],
)
def alerts(platform_account_id: str) -> list[AlertResponse]:
    return list_alerts(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/deployments",
    response_model=list[DeploymentResponse],
)
def deployments(platform_account_id: str) -> list[DeploymentResponse]:
    return list_deployments(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/risk-policy",
    response_model=RiskPolicyResponse,
)
def risk_policy(platform_account_id: str) -> RiskPolicyResponse:
    return get_risk_policy(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/risk-checks",
    response_model=list[RiskCheckResponse],
)
def risk_checks(platform_account_id: str) -> list[RiskCheckResponse]:
    return list_risk_checks(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/provider-requests",
    response_model=list[ProviderRequestResponse],
)
def provider_requests(platform_account_id: str) -> list[ProviderRequestResponse]:
    return list_provider_requests(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/settings",
    response_model=AccountSettingsResponse,
)
def account_settings(platform_account_id: str) -> AccountSettingsResponse:
    return get_account_settings(platform_account_id)


@app.patch(
    "/accounts/{platform_account_id}/settings",
    response_model=AccountSettingsResponse,
)
def update_account_settings(platform_account_id: str) -> AccountSettingsResponse:
    return get_account_settings(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/retention-policy",
    response_model=RetentionPolicyResponse,
)
def retention_policy(platform_account_id: str) -> RetentionPolicyResponse:
    return get_retention_policy(platform_account_id)


@app.patch(
    "/accounts/{platform_account_id}/retention-policy",
    response_model=RetentionPolicyResponse,
)
def update_retention_policy(platform_account_id: str) -> RetentionPolicyResponse:
    return get_retention_policy(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}",
    response_model=BacktestResultResponse,
)
def backtest_detail(
    platform_account_id: str,
    backtest_id: str,
) -> BacktestResultResponse:
    return get_backtest_result(platform_account_id, backtest_id)


@app.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}/trades",
    response_model=list[BacktestTradeResponse],
)
def backtest_trades(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestTradeResponse]:
    return get_backtest_trades(platform_account_id, backtest_id)


@app.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}/equity-curve",
    response_model=list[BacktestEquityCurvePointResponse],
)
def backtest_equity_curve(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestEquityCurvePointResponse]:
    return get_backtest_equity_curve(platform_account_id, backtest_id)


@app.get(
    "/accounts/{platform_account_id}/strategy-comparisons",
    response_model=list[StrategyComparisonItemResponse],
)
def strategy_comparisons(
    platform_account_id: str,
    sort_by: Literal[
        "total_return_pct",
        "max_drawdown_pct",
        "turnover_pct",
        "time_in_cash_pct",
        "confidence_score",
    ] = "total_return_pct",
    sort_direction: Literal["asc", "desc"] = "desc",
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    | None = None,
    min_confidence_score: int | None = None,
) -> list[StrategyComparisonItemResponse]:
    return compare_strategies(
        platform_account_id,
        sort_by=sort_by,
        sort_direction=sort_direction,
        status=status,
        min_confidence_score=min_confidence_score,
    )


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


@app.post(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/order-preview",
    response_model=PaperOrderPreviewResponse,
)
def strategy_order_preview(
    platform_account_id: str,
    strategy_id: str,
) -> PaperOrderPreviewResponse:
    return sample_paper_order_preview(platform_account_id, strategy_id)


@app.post(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/paper-orders",
    response_model=PaperOrderResponse,
    status_code=201,
)
def submit_strategy_paper_order(
    platform_account_id: str,
    strategy_id: str,
    request: PaperOrderApprovalRequest,
) -> PaperOrderResponse:
    return submit_paper_order(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        request=request,
    )


@app.get(
    "/accounts/{platform_account_id}/paper-orders",
    response_model=list[PaperOrderResponse],
)
def list_account_paper_orders(
    platform_account_id: str,
) -> list[PaperOrderResponse]:
    return list_paper_orders(platform_account_id)


@app.get(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}",
    response_model=PaperOrderResponse,
)
def paper_order_detail(
    platform_account_id: str,
    paper_order_id: str,
) -> PaperOrderResponse:
    return get_paper_order(platform_account_id, paper_order_id)


@app.post(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/reconcile",
    response_model=PaperOrderResponse,
)
def reconcile_account_paper_order(
    platform_account_id: str,
    paper_order_id: str,
) -> PaperOrderResponse:
    return reconcile_paper_order(
        platform_account_id=platform_account_id,
        paper_order_id=paper_order_id,
    )


@app.get(
    "/accounts/{platform_account_id}/audit-events",
    response_model=list[AuditEventResponse],
)
def audit_events(
    platform_account_id: str,
    action: Literal[
        "strategy.created",
        "strategy.validation_completed",
        "decision.evaluated",
        "backtest.completed",
        "confidence.changed",
        "order_preview.created",
        "paper_order.submitted",
        "alpaca.request_recorded",
    ]
    | None = None,
    object_type: Literal[
        "strategy",
        "validation",
        "decision",
        "backtest",
        "confidence",
        "order_preview",
        "paper_order",
        "alpaca_request",
    ]
    | None = None,
    outcome: Literal["succeeded", "blocked", "failed"] | None = None,
) -> list[AuditEventResponse]:
    return list_audit_events(
        platform_account_id,
        action=action,
        object_type=object_type,
        outcome=outcome,
    )
