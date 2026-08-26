import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware

from app.account_context import (
    require_current_account_context,
)
from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaPortfolioGateway,
    default_alpaca_portfolio_gateway,
)
from app.audit_events import list_audit_events, record_audit_event
from app.auth import require_authenticated_request
from app.backtests import (
    get_backtest_equity_curve,
    get_backtest_result,
    get_backtest_trades,
    list_backtest_results,
    persist_backtest_result,
    run_single_stock_backtest,
)
from app.broker_integrations import list_broker_integration_setups
from app.comparisons import compare_strategies
from app.confidence import sample_strategy_confidence_history
from app.config import settings
from app.decisions import sample_strategy_decision
from app.demo import is_demo_mode_enabled
from app.evaluations import (
    create_evaluation_scorecard,
    get_evaluation_scorecard,
)
from app.execution_controls import (
    cancel_paper_order,
    create_manual_paper_order,
    get_execution_controls,
    replace_paper_order,
    update_emergency_stop,
)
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
from app.market_data import get_price_history
from app.operations import (
    active_risk_overrides,
    create_automation_deployment,
    create_risk_override,
    get_account_settings,
    get_retention_policy,
    get_risk_policy,
    get_supported_strategy_symbols,
    list_alerts,
    list_automation_cycles,
    list_connected_account_positions,
    list_deployments,
    list_jobs,
    list_provider_requests,
    list_risk_checks,
)
from app.operations import (
    update_account_settings as persist_account_settings,
)
from app.operations import (
    update_retention_policy as persist_retention_policy,
)
from app.operations import (
    update_supported_strategy_symbols as persist_supported_strategy_symbols,
)
from app.order_previews import (
    evaluate_order_preview_precondition_policy,
    record_order_preview_policy_audit,
    sample_paper_order_preview,
)
from app.paper_orders import (
    cancel_paper_order_recovery,
    confirm_paper_order_recovery,
    get_paper_order,
    get_paper_order_recovery,
    list_paper_order_recoveries,
    list_paper_orders,
    reconcile_paper_order,
    resolve_paper_order_recovery,
    retry_paper_order_recovery,
    submit_paper_order,
)
from app.performance import get_performance_attribution
from app.pilot_enrollment import (
    activate_pilot_enrollment,
    deactivate_pilot_enrollment,
    expire_pilot_enrollment,
    get_pilot_enrollment,
    list_pilot_enrollments,
    renew_pilot_enrollment,
)
from app.portfolio import (
    build_alpaca_portfolio_gateway,
    default_portfolio_snapshot_store,
    get_current_portfolio,
    get_current_portfolio_for_context,
    list_portfolio_snapshots,
    refresh_alpaca_portfolio,
    refresh_broker_credential_portfolio,
)
from app.prediction_market_integrations import (
    list_prediction_market_integration_setups,
)
from app.prediction_markets import (
    add_prediction_market_watchlist_item,
    create_prediction_market_metadata_sync_gate,
    create_prediction_market_orderbook_sync_gate,
    create_prediction_market_position_sync_gate,
    create_prediction_market_real_order_cancel_gate,
    create_prediction_market_real_order_preview_gate,
    create_prediction_market_real_order_reconciliation_gate,
    create_prediction_market_real_order_submit_gate,
    create_prediction_market_resolution_sync_gate,
    create_prediction_market_simulated_order_preview,
    evaluate_prediction_market_risk,
    get_prediction_market_compliance_gate,
    get_prediction_market_credential_readiness,
    get_prediction_market_detail,
    get_prediction_market_operations_readiness,
    get_prediction_market_orderbook,
    get_prediction_market_redemption_gate,
    get_prediction_market_risk_policy,
    list_prediction_market_positions,
    list_prediction_market_real_orders,
    list_prediction_market_simulated_order_previews,
    list_prediction_market_strategy_ideas,
    list_prediction_market_watchlist,
    remove_prediction_market_watchlist_item,
    search_prediction_markets,
    update_prediction_market_watchlist_item,
)
from app.rbac import (
    Role,
    require_account_context,
    require_account_role,
    roles_for_profile,
)
from app.release_gates import get_release_gate_readiness, sign_off_release_gates
from app.robinhood_crypto import discover_robinhood_crypto_accounts
from app.routes.backtests import register_routes as register_backtests_routes
from app.routes.backtests import router as backtests_router
from app.routes.brokers import register_routes as register_broker_routes
from app.routes.brokers import router as brokers_router
from app.routes.execution import register_routes as register_execution_routes
from app.routes.execution import router as execution_router
from app.routes.identity import register_routes as register_identity_routes
from app.routes.identity import router as identity_router
from app.routes.operations import register_routes as register_operations_routes
from app.routes.operations import router as operations_router
from app.routes.portfolio import register_routes as register_portfolio_routes
from app.routes.portfolio import router as portfolio_router
from app.routes.prediction_markets import (
    register_routes as register_prediction_market_routes,
)
from app.routes.prediction_markets import router as prediction_markets_router
from app.routes.registry import RouteRegistry
from app.routes.release_controls import register_routes as register_release_routes
from app.routes.release_controls import router as release_controls_router
from app.routes.strategies import register_routes as register_strategy_routes
from app.routes.strategies import router as strategies_router
from app.schemas import (
    AccountSettingsResponse,
    AccountSettingsUpdateRequest,
    ActiveAccountRequest,
    AlertResponse,
    AssetValidationResponse,
    AuditEventResponse,
    AutomationCyclePageResponse,
    AutomationCycleResponse,
    BacktestEquityCurvePointResponse,
    BacktestResultResponse,
    BacktestTradeResponse,
    BrokerCredentialResolutionRequest,
    BrokerCredentialResolutionResponse,
    BrokerCredentialResponse,
    BrokerCredentialValidationResponse,
    BrokerFallbackPolicyResponse,
    BrokerIntegrationSetupResponse,
    ConnectedAccountPositionResponse,
    ConnectedAccountResponse,
    CreateAlpacaBrokerCredentialRequest,
    CreateBacktestRequest,
    CreateDeploymentRequest,
    CreateEvaluationScorecardRequest,
    CreatePredictionMarketRealOrderPreviewRequest,
    CreatePredictionMarketRealOrderSubmitRequest,
    CreatePredictionMarketRiskEvaluationRequest,
    CreatePredictionMarketSimulatedOrderPreviewRequest,
    CreatePredictionMarketWatchlistItemRequest,
    CreateRiskOverrideRequest,
    CreateRobinhoodBrokerCredentialRequest,
    CreateRobinhoodBrokerCredentialsRequest,
    CreateSchwabBrokerCredentialRequest,
    CreateSchwabBrokerCredentialsRequest,
    CreateStrategyRequest,
    CreateTradeCallRequest,
    DecisionResponse,
    DeploymentResponse,
    EmergencyStopRequest,
    EvaluationScorecardResponse,
    ExecutionControlsResponse,
    HealthResponse,
    JobResponse,
    ManualPaperOrderRequest,
    MeResponse,
    PaperOrderActionRequest,
    PaperOrderApprovalRequest,
    PaperOrderPreviewResponse,
    PaperOrderRecoveryResponse,
    PaperOrderReplaceRequest,
    PaperOrderResponse,
    PerformanceAttributionResponse,
    PilotEnrollmentActivateRequest,
    PilotEnrollmentDeactivateRequest,
    PilotEnrollmentRenewRequest,
    PilotEnrollmentResponse,
    PlatformAccountResponse,
    PortfolioSnapshotResponse,
    PredictionMarketComplianceGateResponse,
    PredictionMarketCredentialReadinessResponse,
    PredictionMarketDetailResponse,
    PredictionMarketIntegrationSetupResponse,
    PredictionMarketMetadataSyncGateResponse,
    PredictionMarketOperationsReadinessResponse,
    PredictionMarketOrderbookResponse,
    PredictionMarketOrderbookSyncGateResponse,
    PredictionMarketPositionsResponse,
    PredictionMarketPositionStatus,
    PredictionMarketPositionSyncGateResponse,
    PredictionMarketRealOrderCancelGateResponse,
    PredictionMarketRealOrderPreviewGateResponse,
    PredictionMarketRealOrderReconciliationGateResponse,
    PredictionMarketRealOrdersResponse,
    PredictionMarketRealOrderStatus,
    PredictionMarketRealOrderSubmitGateResponse,
    PredictionMarketRedemptionGateResponse,
    PredictionMarketResolutionSyncGateResponse,
    PredictionMarketRiskEvaluationResponse,
    PredictionMarketRiskPolicyResponse,
    PredictionMarketSearchResponse,
    PredictionMarketSimulatedOrderPreviewsResponse,
    PredictionMarketStrategyIdeasResponse,
    PredictionMarketWatchlistResponse,
    PriceHistoryResponse,
    ProviderRequestResponse,
    ReadinessResponse,
    ReleaseGateReadinessResponse,
    ReleaseGateSignoffRequest,
    RetentionPolicyResponse,
    RetentionPolicyUpdateRequest,
    RiskCheckResponse,
    RiskOverrideResponse,
    RiskPolicyResponse,
    RobinhoodCryptoAccountDiscoveryRequest,
    RobinhoodCryptoAccountDiscoveryResponse,
    SchwabOAuthAccountDiscoveryRequest,
    SchwabOAuthAccountDiscoveryResponse,
    SchwabOAuthConnectDiscoveredAccountsRequest,
    SchwabOAuthConnectRequest,
    SchwabOAuthStartRequest,
    SchwabOAuthStartResponse,
    StrategyComparisonItemResponse,
    StrategyConfidenceAssessmentResponse,
    StrategyLifecycleEventResponse,
    StrategyLifecycleTransitionRequest,
    StrategyPolicyResponse,
    StrategyPolicyRevisionRequest,
    StrategyVersionResponse,
    SupportedStrategySymbolsResponse,
    SupportedStrategySymbolsUpdateRequest,
    TradeCallQueuedResponse,
    TradeCallResponse,
    UpdateBrokerFallbackPolicyRequest,
    UpdatePredictionMarketWatchlistItemRequest,
    UserProfileResponse,
    ValidateAlpacaAssetsRequest,
    ValidateAlpacaBrokerCredentialRequest,
)
from app.schwab import (
    build_schwab_oauth_start,
    consume_schwab_oauth_exchange,
    create_schwab_oauth_exchange,
    exchange_schwab_authorization_code,
    fetch_schwab_account_numbers,
    verify_schwab_oauth_state,
)
from app.strategies import (
    build_strategy_version,
    validate_strategy_assets,
)
from app.strategy_lifecycle import (
    backtest_strategy_definition,
    get_strategy_policy,
    list_strategy_policy_events,
    list_strategy_versions,
    register_strategy_policy,
    revise_strategy_policy,
    transition_strategy_lifecycle,
    validate_backtest_strategy,
)
from app.supabase_broker_credentials import (
    create_alpaca_broker_credential,
    create_robinhood_broker_credential,
    create_robinhood_broker_credentials,
    create_schwab_broker_credential,
    create_schwab_broker_credentials,
    get_broker_credential_secret_material,
    list_broker_credentials,
    validate_alpaca_broker_credential,
    validate_broker_credential,
)
from app.supabase_fallback_policies import (
    get_broker_fallback_policy,
    resolve_broker_credential_source,
    update_broker_fallback_policy,
)
from app.supabase_profiles import list_account_context_audit_events
from app.trade_calls import (
    create_trade_call_paper_preview,
    create_trade_call_submission,
    get_trade_call,
    list_trade_calls,
)

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(settings.app_name)
logger.setLevel(logging.INFO)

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

route_registry = RouteRegistry()

ACCOUNT_READ_DEPENDENCIES = [Depends(require_account_context)]
ACCOUNT_ADMIN_DEPENDENCIES = [Depends(require_account_role(Role.ADMIN))]
ACCOUNT_OPERATOR_DEPENDENCIES = [Depends(require_account_role(Role.OPERATOR))]
ACCOUNT_REVIEWER_DEPENDENCIES = [Depends(require_account_role(Role.REVIEWER))]
ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES = [
    Depends(require_account_role(Role.STRATEGY_AUTHOR))
]
ACCOUNT_TRADER_APPROVER_DEPENDENCIES = [
    Depends(require_account_role(Role.TRADER_APPROVER))
]
ACCOUNT_AUDITOR_DEPENDENCIES = [Depends(require_account_role(Role.AUDITOR))]
PREDICTION_MARKET_REAL_ORDER_STATUS_QUERY = Query(default=None, alias="status")
PREDICTION_MARKET_POSITION_STATUS_QUERY = Query(default=None, alias="status")


@app.middleware("http")
async def log_api_request(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    request.state.request_id = request_id
    request.state.correlation_id = request.headers.get("x-correlation-id") or request_id
    started_at = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "api request failed method=%s path=%s request_id=%s duration_ms=%.2f",
            request.method,
            request.url.path,
            request_id,
            _duration_ms(started_at),
        )
        raise

    response.headers["x-request-id"] = request_id
    _log_completed_request(request, response, request_id, started_at)
    return response


def _log_completed_request(
    request: Request,
    response: Response,
    request_id: str,
    started_at: float,
) -> None:
    log = logger.info
    if response.status_code >= 500:
        log = logger.error
    elif response.status_code >= 400:
        log = logger.warning

    log(
        "api request completed method=%s path=%s status_code=%s "
        "request_id=%s duration_ms=%.2f",
        request.method,
        request.url.path,
        response.status_code,
        request_id,
        _duration_ms(started_at),
    )


def _duration_ms(started_at: float) -> float:
    return (time.perf_counter() - started_at) * 1000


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


@route_registry.get("/me", response_model=MeResponse)
def me() -> MeResponse:
    return current_me()


@route_registry.get("/me/profile", response_model=UserProfileResponse)
def me_profile() -> UserProfileResponse:
    return current_user_profile()


@route_registry.get("/me/accounts", response_model=list[PlatformAccountResponse])
def me_accounts() -> list[PlatformAccountResponse]:
    return list_platform_accounts()


@route_registry.post("/me/active-account", response_model=MeResponse)
def me_active_account(request: ActiveAccountRequest) -> MeResponse:
    return set_active_platform_account(request.platform_account_id)


@route_registry.get(
    "/platform-accounts/{platform_account_id}",
    response_model=PlatformAccountResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def platform_account(platform_account_id: str) -> PlatformAccountResponse:
    return get_platform_account(platform_account_id)


@route_registry.get(
    "/platform-accounts/{platform_account_id}/users",
    response_model=list[UserProfileResponse],
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def platform_account_users(platform_account_id: str) -> list[UserProfileResponse]:
    return list_platform_account_users(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/connected-accounts",
    response_model=list[ConnectedAccountResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def connected_accounts(
    platform_account_id: str,
) -> list[ConnectedAccountResponse]:
    return list_connected_accounts(platform_account_id)


@route_registry.get(
    "/broker-integrations",
    response_model=list[BrokerIntegrationSetupResponse],
)
def broker_integrations() -> list[BrokerIntegrationSetupResponse]:
    return list_broker_integration_setups()


@route_registry.get(
    "/prediction-market-integrations",
    response_model=list[PredictionMarketIntegrationSetupResponse],
)
def prediction_market_integrations() -> list[PredictionMarketIntegrationSetupResponse]:
    return list_prediction_market_integration_setups()


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/search",
    response_model=PredictionMarketSearchResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_search(
    platform_account_id: str,
    query: str = "",
    prediction_market_status: Literal["open", "closed", "resolved"] | None = Query(
        default=None,
        alias="status",
    ),
    limit: int = Query(default=10, ge=1, le=25),
    category: str | None = None,
    tag: str | None = None,
    min_volume_usd: float | None = Query(
        default=None,
        ge=0,
        alias="minVolumeUsd",
    ),
    min_liquidity_usd: float | None = Query(
        default=None,
        ge=0,
        alias="minLiquidityUsd",
    ),
    close_after: str | None = Query(default=None, alias="closeAfter"),
    close_before: str | None = Query(default=None, alias="closeBefore"),
) -> PredictionMarketSearchResponse:
    return search_prediction_markets(
        platform_account_id=platform_account_id,
        query=query,
        status=prediction_market_status,
        limit=limit,
        category=category,
        tag=tag,
        min_volume_usd=min_volume_usd,
        min_liquidity_usd=min_liquidity_usd,
        close_after=close_after,
        close_before=close_before,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}",
    response_model=PredictionMarketDetailResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_detail(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketDetailResponse:
    detail = get_prediction_market_detail(
        platform_account_id=platform_account_id,
        market_id=market_id,
    )
    if detail is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return detail


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/sync",
    response_model=PredictionMarketMetadataSyncGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_metadata_sync_gate_route(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketMetadataSyncGateResponse:
    gate = create_prediction_market_metadata_sync_gate(
        platform_account_id=platform_account_id,
        market_id=market_id,
    )
    if gate is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return gate


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook",
    response_model=PredictionMarketOrderbookResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_orderbook(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketOrderbookResponse:
    orderbook = get_prediction_market_orderbook(
        platform_account_id=platform_account_id,
        market_id=market_id,
    )
    if orderbook is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return orderbook


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/markets/{market_id}/orderbook/sync",
    response_model=PredictionMarketOrderbookSyncGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_orderbook_sync_gate_route(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketOrderbookSyncGateResponse:
    gate = create_prediction_market_orderbook_sync_gate(
        platform_account_id=platform_account_id,
        market_id=market_id,
    )
    if gate is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return gate


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/credential-readiness",
    response_model=PredictionMarketCredentialReadinessResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_credential_readiness(
    platform_account_id: str,
) -> PredictionMarketCredentialReadinessResponse:
    return get_prediction_market_credential_readiness(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/compliance-gate",
    response_model=PredictionMarketComplianceGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_compliance_gate(
    platform_account_id: str,
) -> PredictionMarketComplianceGateResponse:
    return get_prediction_market_compliance_gate(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/redemption-gate",
    response_model=PredictionMarketRedemptionGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_redemption_gate(
    platform_account_id: str,
) -> PredictionMarketRedemptionGateResponse:
    return get_prediction_market_redemption_gate(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/resolutions/sync",
    response_model=PredictionMarketResolutionSyncGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_resolution_sync_gate_route(
    platform_account_id: str,
) -> PredictionMarketResolutionSyncGateResponse:
    return create_prediction_market_resolution_sync_gate(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/risk-policy",
    response_model=PredictionMarketRiskPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_risk_policy(
    platform_account_id: str,
) -> PredictionMarketRiskPolicyResponse:
    return get_prediction_market_risk_policy(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/risk-checks",
    response_model=PredictionMarketRiskEvaluationResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_risk_check(
    platform_account_id: str,
    request: CreatePredictionMarketRiskEvaluationRequest,
) -> PredictionMarketRiskEvaluationResponse:
    result = evaluate_prediction_market_risk(
        platform_account_id=platform_account_id,
        request=request,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return result


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/strategy-ideas",
    response_model=PredictionMarketStrategyIdeasResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_strategy_ideas(
    platform_account_id: str,
) -> PredictionMarketStrategyIdeasResponse:
    return list_prediction_market_strategy_ideas(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/operations-readiness",
    response_model=PredictionMarketOperationsReadinessResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_operations_readiness(
    platform_account_id: str,
) -> PredictionMarketOperationsReadinessResponse:
    return get_prediction_market_operations_readiness(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/real-order-previews",
    response_model=PredictionMarketRealOrderPreviewGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_real_order_preview_gate_route(
    platform_account_id: str,
    request: CreatePredictionMarketRealOrderPreviewRequest,
) -> PredictionMarketRealOrderPreviewGateResponse:
    preview = create_prediction_market_real_order_preview_gate(
        platform_account_id=platform_account_id,
        request=request,
    )
    if preview is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return preview


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/real-orders",
    response_model=PredictionMarketRealOrderSubmitGateResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def create_prediction_market_real_order_submit_gate_route(
    platform_account_id: str,
    request: CreatePredictionMarketRealOrderSubmitRequest,
) -> PredictionMarketRealOrderSubmitGateResponse:
    return create_prediction_market_real_order_submit_gate(
        platform_account_id=platform_account_id,
        request=request,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/real-orders/{order_id}/cancel",
    response_model=PredictionMarketRealOrderCancelGateResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def create_prediction_market_real_order_cancel_gate_route(
    platform_account_id: str,
    order_id: str,
) -> PredictionMarketRealOrderCancelGateResponse:
    return create_prediction_market_real_order_cancel_gate(
        platform_account_id=platform_account_id,
        order_id=order_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/real-orders/reconcile",
    response_model=PredictionMarketRealOrderReconciliationGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_real_order_reconciliation_gate_route(
    platform_account_id: str,
) -> PredictionMarketRealOrderReconciliationGateResponse:
    return create_prediction_market_real_order_reconciliation_gate(
        platform_account_id=platform_account_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/real-orders",
    response_model=PredictionMarketRealOrdersResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_real_orders(
    platform_account_id: str,
    market_id: str | None = None,
    real_order_status: PredictionMarketRealOrderStatus | None = (
        PREDICTION_MARKET_REAL_ORDER_STATUS_QUERY
    ),
) -> PredictionMarketRealOrdersResponse:
    return list_prediction_market_real_orders(
        platform_account_id=platform_account_id,
        market_id=market_id,
        status=real_order_status,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/positions",
    response_model=PredictionMarketPositionsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_positions(
    platform_account_id: str,
    position_status: PredictionMarketPositionStatus | None = (
        PREDICTION_MARKET_POSITION_STATUS_QUERY
    ),
) -> PredictionMarketPositionsResponse:
    return list_prediction_market_positions(
        platform_account_id=platform_account_id,
        status=position_status,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/positions/sync",
    response_model=PredictionMarketPositionSyncGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_position_sync_gate_route(
    platform_account_id: str,
) -> PredictionMarketPositionSyncGateResponse:
    return create_prediction_market_position_sync_gate(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
    response_model=PredictionMarketSimulatedOrderPreviewsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_simulated_order_previews(
    platform_account_id: str,
) -> PredictionMarketSimulatedOrderPreviewsResponse:
    return list_prediction_market_simulated_order_previews(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
    response_model=PredictionMarketSimulatedOrderPreviewsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_simulated_order_preview_route(
    platform_account_id: str,
    request: CreatePredictionMarketSimulatedOrderPreviewRequest,
) -> PredictionMarketSimulatedOrderPreviewsResponse:
    previews = create_prediction_market_simulated_order_preview(
        platform_account_id=platform_account_id,
        request=request,
    )
    if previews is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return previews


@route_registry.get(
    "/accounts/{platform_account_id}/prediction-markets/watchlist",
    response_model=PredictionMarketWatchlistResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_watchlist(
    platform_account_id: str,
) -> PredictionMarketWatchlistResponse:
    return list_prediction_market_watchlist(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/prediction-markets/watchlist",
    response_model=PredictionMarketWatchlistResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def add_prediction_market_watchlist(
    platform_account_id: str,
    request: CreatePredictionMarketWatchlistItemRequest,
) -> PredictionMarketWatchlistResponse:
    watchlist = add_prediction_market_watchlist_item(
        platform_account_id=platform_account_id,
        request=request,
    )
    if watchlist is None:
        raise HTTPException(status_code=404, detail="PREDICTION_MARKET_NOT_FOUND")
    return watchlist


@route_registry.patch(
    "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
    response_model=PredictionMarketWatchlistResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def update_prediction_market_watchlist(
    platform_account_id: str,
    market_id: str,
    request: UpdatePredictionMarketWatchlistItemRequest,
) -> PredictionMarketWatchlistResponse:
    watchlist = update_prediction_market_watchlist_item(
        platform_account_id=platform_account_id,
        market_id=market_id,
        request=request,
    )
    if watchlist is None:
        raise HTTPException(
            status_code=404,
            detail="PREDICTION_MARKET_WATCHLIST_ITEM_NOT_FOUND",
        )
    return watchlist


@route_registry.delete(
    "/accounts/{platform_account_id}/prediction-markets/watchlist/{market_id}",
    response_model=PredictionMarketWatchlistResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def remove_prediction_market_watchlist(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketWatchlistResponse:
    return remove_prediction_market_watchlist_item(
        platform_account_id=platform_account_id,
        market_id=market_id,
    )


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.post(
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


@route_registry.get(
    "/accounts/{platform_account_id}/broker-credentials",
    response_model=list[BrokerCredentialResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def broker_credentials(platform_account_id: str) -> list[BrokerCredentialResponse]:
    profile = current_user_profile()
    return list_broker_credentials(profile, platform_account_id)


@route_registry.post(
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


@route_registry.get(
    "/accounts/{platform_account_id}/broker-fallback-policy",
    response_model=BrokerFallbackPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def broker_fallback_policy(platform_account_id: str) -> BrokerFallbackPolicyResponse:
    profile = current_user_profile()
    return get_broker_fallback_policy(profile, platform_account_id)


@route_registry.patch(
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


@route_registry.post(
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


@route_registry.get(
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


@route_registry.get(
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


@route_registry.get(
    "/accounts/{platform_account_id}/portfolio/snapshots",
    response_model=list[PortfolioSnapshotResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def portfolio_snapshots(platform_account_id: str) -> list[PortfolioSnapshotResponse]:
    return list_portfolio_snapshots(platform_account_id)


@route_registry.post(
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


@route_registry.get(
    "/accounts/{platform_account_id}/strategies",
    response_model=list[StrategyVersionResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategies(platform_account_id: str) -> list[StrategyVersionResponse]:
    return list_strategy_versions(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/strategies",
    response_model=StrategyVersionResponse,
    status_code=201,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def create_strategy(
    platform_account_id: str,
    request: CreateStrategyRequest,
) -> StrategyVersionResponse:
    version = build_strategy_version(platform_account_id, request)
    register_strategy_policy(
        platform_account_id,
        version,
        request,
        owner_user_id=current_user_profile().user_id,
    )
    return version


@route_registry.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/policy",
    response_model=StrategyPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategy_policy(
    platform_account_id: str,
    strategy_id: str,
) -> StrategyPolicyResponse:
    return get_strategy_policy(platform_account_id, strategy_id)


@route_registry.patch(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/policy",
    response_model=StrategyPolicyResponse,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def update_strategy_policy(
    platform_account_id: str,
    strategy_id: str,
    request: StrategyPolicyRevisionRequest,
) -> StrategyPolicyResponse:
    return revise_strategy_policy(
        platform_account_id,
        strategy_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.patch(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/lifecycle",
    response_model=StrategyPolicyResponse,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def update_strategy_lifecycle(
    platform_account_id: str,
    strategy_id: str,
    request: StrategyLifecycleTransitionRequest,
) -> StrategyPolicyResponse:
    profile = current_user_profile()
    if request.lifecycle == "approved" and Role.REVIEWER not in roles_for_profile(
        profile
    ):
        raise HTTPException(status_code=403, detail="RBAC_REVIEWER_REQUIRED")
    return transition_strategy_lifecycle(
        platform_account_id,
        strategy_id,
        request,
        actor_user_id=profile.user_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/policy/history",
    response_model=list[StrategyLifecycleEventResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategy_policy_history(
    platform_account_id: str,
    strategy_id: str,
) -> list[StrategyLifecycleEventResponse]:
    return list_strategy_policy_events(platform_account_id, strategy_id)


@route_registry.post(
    "/accounts/{platform_account_id}/alpaca/assets/validate",
    response_model=list[AssetValidationResponse],
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def validate_assets(
    platform_account_id: str,
    request: ValidateAlpacaAssetsRequest,
) -> list[AssetValidationResponse]:
    return validate_strategy_assets(platform_account_id, request.symbols)


@route_registry.post(
    "/accounts/{platform_account_id}/backtests",
    response_model=BacktestResultResponse,
    status_code=201,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def create_backtest(
    platform_account_id: str,
    request: CreateBacktestRequest,
) -> BacktestResultResponse:
    policy = validate_backtest_strategy(
        platform_account_id,
        request.strategy_version_id,
        request.symbol,
    )
    result = run_single_stock_backtest(
        platform_account_id,
        request,
        strategy_id=policy.strategy_id,
        strategy_name=policy.name,
        strategy_definition=backtest_strategy_definition(policy),
    )
    return persist_backtest_result(result)


@route_registry.get(
    "/accounts/{platform_account_id}/backtests",
    response_model=list[BacktestResultResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtests(platform_account_id: str) -> list[BacktestResultResponse]:
    return list_backtest_results(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/trade-calls",
    response_model=TradeCallResponse | TradeCallQueuedResponse,
    status_code=201,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def create_account_trade_call(
    platform_account_id: str,
    http_request: Request,
    request: CreateTradeCallRequest,
) -> TradeCallResponse | TradeCallQueuedResponse:
    return create_trade_call_submission(
        platform_account_id,
        request,
        account_context=getattr(http_request.state, "account_context", None),
    )


@route_registry.get(
    "/accounts/{platform_account_id}/trade-calls",
    response_model=list[TradeCallResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_trade_calls(platform_account_id: str) -> list[TradeCallResponse]:
    return list_trade_calls(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/trade-calls/{run_id}",
    response_model=TradeCallResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_trade_call(
    platform_account_id: str,
    run_id: str,
) -> TradeCallResponse:
    return get_trade_call(platform_account_id, run_id)


@route_registry.post(
    "/accounts/{platform_account_id}/trade-calls/{run_id}/paper-preview",
    response_model=PaperOrderPreviewResponse,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def trade_call_paper_preview(
    platform_account_id: str,
    run_id: str,
    connected_financial_account_id: str | None = Query(default=None),
) -> PaperOrderPreviewResponse:
    return create_trade_call_paper_preview(
        platform_account_id,
        run_id,
        connected_financial_account_id=connected_financial_account_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/jobs",
    response_model=list[JobResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def jobs(platform_account_id: str) -> list[JobResponse]:
    return list_jobs(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/automation-cycles",
    response_model=AutomationCyclePageResponse | list[AutomationCycleResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def automation_cycles(
    platform_account_id: str,
    limit: int | None = Query(default=None, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=256),
) -> AutomationCyclePageResponse | list[AutomationCycleResponse]:
    page = list_automation_cycles(
        platform_account_id,
        limit=limit or 100,
        cursor=cursor,
    )
    if limit is None and cursor is None:
        return page.items
    return page


@route_registry.get(
    "/accounts/{platform_account_id}/alerts",
    response_model=list[AlertResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def alerts(platform_account_id: str) -> list[AlertResponse]:
    return list_alerts(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/deployments",
    response_model=list[DeploymentResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def deployments(platform_account_id: str) -> list[DeploymentResponse]:
    return list_deployments(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/deployments",
    response_model=DeploymentResponse,
    status_code=201,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def create_deployment(
    platform_account_id: str,
    http_request: Request,
    request: CreateDeploymentRequest,
) -> DeploymentResponse:
    return create_automation_deployment(
        platform_account_id,
        request,
        account_context=http_request.state.account_context,
        approved_by_user_id=current_user_profile().user_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/risk-policy",
    response_model=RiskPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def risk_policy(platform_account_id: str) -> RiskPolicyResponse:
    return get_risk_policy(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/risk-checks",
    response_model=list[RiskCheckResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def risk_checks(
    platform_account_id: str,
    connected_financial_account_id: str | None = Query(default=None),
) -> list[RiskCheckResponse]:
    return list_risk_checks(platform_account_id, connected_financial_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/risk-overrides",
    response_model=list[RiskOverrideResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def risk_overrides(platform_account_id: str) -> list[RiskOverrideResponse]:
    return active_risk_overrides(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/risk-overrides",
    response_model=RiskOverrideResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def create_account_risk_override(
    platform_account_id: str,
    http_request: Request,
    request: CreateRiskOverrideRequest,
) -> RiskOverrideResponse:
    return create_risk_override(
        platform_account_id,
        request,
        account_context=http_request.state.account_context,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/provider-requests",
    response_model=list[ProviderRequestResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def provider_requests(platform_account_id: str) -> list[ProviderRequestResponse]:
    return list_provider_requests(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/settings",
    response_model=AccountSettingsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_settings(platform_account_id: str) -> AccountSettingsResponse:
    return get_account_settings(platform_account_id)


@route_registry.patch(
    "/accounts/{platform_account_id}/settings",
    response_model=AccountSettingsResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def update_account_settings(
    platform_account_id: str,
    request: AccountSettingsUpdateRequest | None = None,
) -> AccountSettingsResponse:
    return persist_account_settings(platform_account_id, request)


@route_registry.get(
    "/accounts/{platform_account_id}/supported-strategy-symbols",
    response_model=SupportedStrategySymbolsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def supported_strategy_symbols(
    platform_account_id: str,
) -> SupportedStrategySymbolsResponse:
    return get_supported_strategy_symbols(platform_account_id)


@route_registry.patch(
    "/accounts/{platform_account_id}/supported-strategy-symbols",
    response_model=SupportedStrategySymbolsResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def update_supported_strategy_symbols(
    platform_account_id: str,
    request: SupportedStrategySymbolsUpdateRequest,
) -> SupportedStrategySymbolsResponse:
    return persist_supported_strategy_symbols(platform_account_id, request)


@route_registry.get(
    "/accounts/{platform_account_id}/retention-policy",
    response_model=RetentionPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def retention_policy(platform_account_id: str) -> RetentionPolicyResponse:
    return get_retention_policy(platform_account_id)


@route_registry.patch(
    "/accounts/{platform_account_id}/retention-policy",
    response_model=RetentionPolicyResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def update_retention_policy(
    platform_account_id: str,
    request: RetentionPolicyUpdateRequest | None = None,
) -> RetentionPolicyResponse:
    return persist_retention_policy(platform_account_id, request)


@route_registry.get(
    "/accounts/{platform_account_id}/release-gates",
    response_model=ReleaseGateReadinessResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def release_gates(platform_account_id: str) -> ReleaseGateReadinessResponse:
    return get_release_gate_readiness(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/release-gates/sign-off",
    response_model=ReleaseGateReadinessResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def release_gates_sign_off(
    platform_account_id: str,
    request: ReleaseGateSignoffRequest,
) -> ReleaseGateReadinessResponse:
    return sign_off_release_gates(
        platform_account_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/pilot-enrollment",
    response_model=list[PilotEnrollmentResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def pilot_enrollments(platform_account_id: str) -> list[PilotEnrollmentResponse]:
    return list_pilot_enrollments(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def pilot_enrollment(
    platform_account_id: str,
    enrollment_id: str,
) -> PilotEnrollmentResponse:
    return get_pilot_enrollment(platform_account_id, enrollment_id)


@route_registry.post(
    "/accounts/{platform_account_id}/pilot-enrollment/activate",
    response_model=PilotEnrollmentResponse,
    status_code=201,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def activate_pilot_enrollment_route(
    platform_account_id: str,
    request: PilotEnrollmentActivateRequest,
) -> PilotEnrollmentResponse:
    return activate_pilot_enrollment(
        platform_account_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/deactivate",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def deactivate_pilot_enrollment_route(
    platform_account_id: str,
    enrollment_id: str,
    request: PilotEnrollmentDeactivateRequest,
) -> PilotEnrollmentResponse:
    return deactivate_pilot_enrollment(
        platform_account_id,
        enrollment_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/expire",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def expire_pilot_enrollment_route(
    platform_account_id: str,
    enrollment_id: str,
) -> PilotEnrollmentResponse:
    return expire_pilot_enrollment(platform_account_id, enrollment_id)


@route_registry.post(
    "/accounts/{platform_account_id}/pilot-enrollment/{enrollment_id}/renew",
    response_model=PilotEnrollmentResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def renew_pilot_enrollment_route(
    platform_account_id: str,
    enrollment_id: str,
    request: PilotEnrollmentRenewRequest,
) -> PilotEnrollmentResponse:
    return renew_pilot_enrollment(
        platform_account_id,
        enrollment_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}",
    response_model=BacktestResultResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtest_detail(
    platform_account_id: str,
    backtest_id: str,
) -> BacktestResultResponse:
    return get_backtest_result(platform_account_id, backtest_id)


@route_registry.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}/trades",
    response_model=list[BacktestTradeResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtest_trades(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestTradeResponse]:
    return get_backtest_trades(platform_account_id, backtest_id)


@route_registry.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}/equity-curve",
    response_model=list[BacktestEquityCurvePointResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtest_equity_curve(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestEquityCurvePointResponse]:
    return get_backtest_equity_curve(platform_account_id, backtest_id)


@route_registry.get(
    "/accounts/{platform_account_id}/market-data/price-history",
    response_model=PriceHistoryResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def price_history(
    platform_account_id: str,
    symbol: str = Query(..., min_length=1, max_length=10),
    start_date: str = Query(..., min_length=10, max_length=10),
    end_date: str = Query(..., min_length=10, max_length=10),
    timeframe: Literal["1Day", "1Hour"] = "1Day",
    adjustment: Literal["raw", "split", "dividend", "all"] = "all",
) -> PriceHistoryResponse:
    return get_price_history(
        platform_account_id,
        symbol=symbol,
        start_date=start_date,
        end_date=end_date,
        timeframe=timeframe,
        adjustment=adjustment,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/strategy-comparisons",
    response_model=list[StrategyComparisonItemResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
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


@route_registry.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/confidence-history",
    response_model=list[StrategyConfidenceAssessmentResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategy_confidence_history(
    platform_account_id: str,
    strategy_id: str,
) -> list[StrategyConfidenceAssessmentResponse]:
    return sample_strategy_confidence_history(platform_account_id, strategy_id)


@route_registry.post(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/versions/"
    "{strategy_version_id}/evaluation",
    response_model=EvaluationScorecardResponse,
    status_code=201,
    dependencies=ACCOUNT_REVIEWER_DEPENDENCIES,
)
def create_strategy_evaluation(
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    request: CreateEvaluationScorecardRequest,
) -> EvaluationScorecardResponse:
    return create_evaluation_scorecard(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        request=request,
        reviewer=current_user_profile(),
    )


@route_registry.get(
    "/accounts/{platform_account_id}/evaluations/{evaluation_id}",
    response_model=EvaluationScorecardResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def evaluation_scorecard(
    platform_account_id: str,
    evaluation_id: str,
) -> EvaluationScorecardResponse:
    return get_evaluation_scorecard(platform_account_id, evaluation_id)


@route_registry.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/decision/current",
    response_model=DecisionResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def current_strategy_decision(
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: str | None = Query(default=None),
) -> DecisionResponse:
    return sample_strategy_decision(
        platform_account_id,
        strategy_id,
        connected_financial_account_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/order-preview",
    response_model=PaperOrderPreviewResponse,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def strategy_order_preview(
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: str | None = Query(default=None),
) -> PaperOrderPreviewResponse:
    try:
        preview = sample_paper_order_preview(
            platform_account_id,
            strategy_id,
            connected_financial_account_id,
        )
    except HTTPException as error:
        reason_code = (
            error.detail
            if isinstance(error.detail, str)
            else str(error.detail.get("code", "ORDER_PREVIEW_BLOCKED"))
        )
        decision = evaluate_order_preview_precondition_policy(
            platform_account_id,
            connected_financial_account_id=connected_financial_account_id,
            reason_code=reason_code,
        )
        record_order_preview_policy_audit(
            platform_account_id=platform_account_id,
            object_id=f"order-preview:{strategy_id}:blocked",
            decision=decision,
            reason_codes=[reason_code, *decision.reason_codes],
        )
        raise
    record_audit_event(
        platform_account_id=platform_account_id,
        action="order_preview.created",
        object_type="order_preview",
        object_id=preview.preview_id,
        outcome="succeeded" if preview.status == "approved" else "blocked",
        reason_codes=preview.rejection_reasons,
        evidence_fingerprint=preview.policy_evidence_fingerprint,
        policy_version=preview.policy_version,
        policy_evaluated_inputs=preview.policy_evaluated_inputs,
        policy_audit_evidence=(
            tuple(preview.policy_audit_evidence)
            if preview.policy_audit_evidence is not None
            else None
        ),
        occurred_at=preview.created_at,
    )
    return preview


@route_registry.post(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/paper-orders",
    response_model=PaperOrderResponse,
    status_code=201,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def submit_strategy_paper_order(
    platform_account_id: str,
    strategy_id: str,
    request: PaperOrderApprovalRequest,
    connected_financial_account_id: str | None = Query(default=None),
) -> PaperOrderResponse:
    return submit_paper_order(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        request=request,
        actor_user_id=current_user_profile().user_id,
        connected_financial_account_id=connected_financial_account_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/paper-orders",
    response_model=list[PaperOrderResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def list_account_paper_orders(
    platform_account_id: str,
) -> list[PaperOrderResponse]:
    return list_paper_orders(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}",
    response_model=PaperOrderResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def paper_order_detail(
    platform_account_id: str,
    paper_order_id: str,
) -> PaperOrderResponse:
    return get_paper_order(platform_account_id, paper_order_id)


@route_registry.post(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/reconcile",
    response_model=PaperOrderResponse,
    dependencies=ACCOUNT_OPERATOR_DEPENDENCIES,
)
def reconcile_account_paper_order(
    platform_account_id: str,
    paper_order_id: str,
) -> PaperOrderResponse:
    return reconcile_paper_order(
        platform_account_id=platform_account_id,
        paper_order_id=paper_order_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/paper-order-recoveries",
    response_model=list[PaperOrderRecoveryResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def list_account_paper_order_recoveries(
    platform_account_id: str,
) -> list[PaperOrderRecoveryResponse]:
    return list_paper_order_recoveries(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}",
    response_model=PaperOrderRecoveryResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def paper_order_recovery_detail(
    platform_account_id: str,
    recovery_id: str,
) -> PaperOrderRecoveryResponse:
    return get_paper_order_recovery(platform_account_id, recovery_id)


@route_registry.post(
    "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/retry",
    response_model=PaperOrderRecoveryResponse,
    dependencies=ACCOUNT_OPERATOR_DEPENDENCIES,
)
def retry_account_paper_order_recovery(
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
) -> PaperOrderRecoveryResponse:
    return retry_paper_order_recovery(
        platform_account_id=platform_account_id,
        recovery_id=recovery_id,
        request=request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/confirm",
    response_model=PaperOrderRecoveryResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def confirm_account_paper_order_recovery(
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
) -> PaperOrderRecoveryResponse:
    return confirm_paper_order_recovery(
        platform_account_id=platform_account_id,
        recovery_id=recovery_id,
        request=request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/cancel",
    response_model=PaperOrderRecoveryResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def cancel_account_paper_order_recovery(
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
) -> PaperOrderRecoveryResponse:
    return cancel_paper_order_recovery(
        platform_account_id=platform_account_id,
        recovery_id=recovery_id,
        request=request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}/resolve",
    response_model=PaperOrderRecoveryResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def resolve_account_paper_order_recovery(
    platform_account_id: str,
    recovery_id: str,
    request: PaperOrderActionRequest,
) -> PaperOrderRecoveryResponse:
    return resolve_paper_order_recovery(
        platform_account_id=platform_account_id,
        recovery_id=recovery_id,
        request=request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/execution-controls",
    response_model=ExecutionControlsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def execution_controls(platform_account_id: str) -> ExecutionControlsResponse:
    return get_execution_controls(platform_account_id)


@route_registry.post(
    "/accounts/{platform_account_id}/execution-controls/manual-orders",
    response_model=PaperOrderResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def submit_manual_paper_order(
    platform_account_id: str,
    request: ManualPaperOrderRequest,
) -> PaperOrderResponse:
    return create_manual_paper_order(
        platform_account_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/cancel",
    response_model=PaperOrderResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def cancel_account_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    request: PaperOrderActionRequest,
) -> PaperOrderResponse:
    return cancel_paper_order(
        platform_account_id,
        paper_order_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.post(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/replace",
    response_model=PaperOrderResponse,
    dependencies=ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
def replace_account_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    request: PaperOrderReplaceRequest,
) -> PaperOrderResponse:
    return replace_paper_order(
        platform_account_id,
        paper_order_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.patch(
    "/accounts/{platform_account_id}/execution-controls/emergency-stop",
    response_model=ExecutionControlsResponse,
    dependencies=ACCOUNT_OPERATOR_DEPENDENCIES,
)
def set_account_emergency_stop(
    platform_account_id: str,
    request: EmergencyStopRequest,
) -> ExecutionControlsResponse:
    return update_emergency_stop(
        platform_account_id,
        request,
        actor_user_id=current_user_profile().user_id,
    )


@route_registry.get(
    "/accounts/{platform_account_id}/performance/attribution",
    response_model=PerformanceAttributionResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def performance_attribution(
    platform_account_id: str,
) -> PerformanceAttributionResponse:
    return get_performance_attribution(platform_account_id)


@route_registry.get(
    "/accounts/{platform_account_id}/audit-events",
    response_model=list[AuditEventResponse],
    dependencies=ACCOUNT_AUDITOR_DEPENDENCIES,
)
def audit_events(
    platform_account_id: str,
    action: Literal[
        "account.context_switched",
        "strategy.created",
        "strategy.validation_completed",
        "strategy.lifecycle_changed",
        "strategy.policy_revised",
        "decision.evaluated",
        "backtest.completed",
        "confidence.changed",
        "paper_order.approved",
        "order_preview.created",
        "paper_order.submitted",
        "paper_order.reconciled",
        "paper_order.recovery_retried",
        "paper_order.recovery_confirmed",
        "paper_order.recovery_cancelled",
        "paper_order.recovery_resolved",
        "paper_order.cancelled",
        "paper_order.replaced",
        "execution.emergency_stop_armed",
        "execution.emergency_stop_released",
        "alpaca.request_recorded",
        "broker_fallback.used",
        "prediction_market.position_sync_blocked",
        "prediction_market.real_cancel_blocked",
        "prediction_market.real_preview_blocked",
        "prediction_market.real_reconciliation_blocked",
        "prediction_market.real_submit_blocked",
        "prediction_market.resolution_sync_blocked",
        "prediction_market.risk_evaluated",
        "prediction_market.simulated_preview_created",
        "prediction_market.watchlist_item_added",
        "prediction_market.watchlist_item_removed",
        "prediction_market.watchlist_research_updated",
        "risk.override_created",
        "release.gate_signed_off",
        "pilot.enrollment_activated",
        "pilot.enrollment_deactivated",
        "pilot.enrollment_expired",
        "pilot.enrollment_renewed",
    ]
    | None = None,
    object_type: Literal[
        "platform_account",
        "strategy",
        "validation",
        "decision",
        "backtest",
        "confidence",
        "order_preview",
        "paper_order",
        "execution_control",
        "alpaca_request",
        "broker_fallback_policy",
        "prediction_market_position_sync",
        "prediction_market_order_cancel",
        "prediction_market_order_preview",
        "prediction_market_order_reconciliation",
        "prediction_market_order_submit",
        "prediction_market_simulated_order_preview",
        "prediction_market_resolution_sync",
        "prediction_market_risk_evaluation",
        "prediction_market_watchlist_item",
        "risk_override",
        "release_gate",
        "pilot_enrollment",
    ]
    | None = None,
    outcome: Literal["succeeded", "blocked", "failed"] | None = None,
) -> list[AuditEventResponse]:
    events = list_audit_events(
        platform_account_id,
        action=action,
        object_type=object_type,
        outcome=outcome,
    )
    if (
        settings.auth_mode == "supabase"
        and (action is None or action == "account.context_switched")
        and (object_type is None or object_type == "platform_account")
        and (outcome is None or outcome == "succeeded")
    ):
        events.extend(list_account_context_audit_events(platform_account_id))
    return sorted(events, key=lambda event: (event.occurred_at, event.audit_event_id))


for register_routes, domain_router in (
    (register_identity_routes, identity_router),
    (register_broker_routes, brokers_router),
    (register_portfolio_routes, portfolio_router),
    (register_strategy_routes, strategies_router),
    (register_backtests_routes, backtests_router),
    (register_execution_routes, execution_router),
    (register_operations_routes, operations_router),
    (register_prediction_market_routes, prediction_markets_router),
    (register_release_routes, release_controls_router),
):
    register_routes(route_registry)
    app.include_router(domain_router)
