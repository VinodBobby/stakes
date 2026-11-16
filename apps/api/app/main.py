# The route modules import these symbols from this module to preserve the
# existing test seams and application-level dependency setup.
# ruff: noqa: F401

import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from stakes_runtime.errors import StakesError, legacy_http_payload, sanitize_details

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
from app.database import close_database_pool, open_database_pool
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
from app.notifications import (
    cancel_notification_broadcast,
    create_notification_broadcast,
    get_notification_broadcast,
    list_notification_broadcasts,
    preview_notification,
)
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
    get_portfolio_snapshot_at,
    list_portfolio_snapshot_history,
    list_portfolio_snapshots,
    maintain_portfolio_snapshot_history,
    rebuild_current_portfolio_projection,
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
from app.release_gates import get_release_gate_readiness, sign_off_release_gates
from app.robinhood_crypto import discover_robinhood_crypto_accounts
from app.routes.dependencies import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    ACCOUNT_AUDITOR_DEPENDENCIES,
    ACCOUNT_OPERATOR_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_REVIEWER_DEPENDENCIES,
    ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
    ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
    PREDICTION_MARKET_POSITION_STATUS_QUERY,
    PREDICTION_MARKET_REAL_ORDER_STATUS_QUERY,
)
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
from app.service_principals import (
    create_service_principal,
    list_service_principals,
    pause_service_principal,
    revoke_service_principal,
    rotate_service_principal,
)
from app.ses_webhooks import process_ses_sns_webhook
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
from app.subscriptions import (
    confirm_public_subscription,
    create_account_contact_import,
    create_account_subscription_list,
    erase_account_contact,
    export_account_contact,
    find_account_contacts_by_email,
    get_account_contact,
    get_account_contact_import,
    get_account_contact_import_rows,
    get_account_subscription_list,
    list_account_subscription_lists,
    my_subscriptions,
    preview_public_unsubscribe,
    public_subscription_preferences,
    record_public_unsubscribe_reason,
    resubscribe_public_subscription,
    subscribe_from_public_form,
    unsubscribe_account_subscriptions,
    unsubscribe_public_subscription,
    update_account_subscription_list,
    update_my_subscriptions,
    update_public_subscription_preferences,
    upsert_account_subscriptions,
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


def _load_api_contract_version() -> int:
    module_path = Path(__file__).resolve()
    candidate_paths = [
        module_path.parents[1] / "contracts" / "api-contract-version.json",
    ]
    if len(module_path.parents) > 3:
        candidate_paths.append(
            module_path.parents[3]
            / "packages"
            / "contracts"
            / "src"
            / "api-contract-version.json"
        )
    for path in candidate_paths:
        if not path.is_file():
            continue
        version = json.loads(path.read_text())["version"]
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise RuntimeError(f"Invalid API contract version in {path}")
        return version
    raise RuntimeError(
        "API contract version artifact is missing from the repository or container"
    )


API_CONTRACT_VERSION = _load_api_contract_version()

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(settings.app_name)
logger.setLevel(logging.INFO)

app = FastAPI(
    title="Stakes API",
    description=(
        "Stakes application API. Public subscription lifecycle endpoints do not "
        "require a bearer token. All account and user settings endpoints require "
        "a Supabase session token or a scoped service-principal key. "
        "See `docs/notifications-api.md` in the repository for request examples "
        "and access requirements."
    ),
    version=settings.app_version,
    openapi_tags=[
        {
            "name": "Public subscriptions",
            "description": (
                "Double-opt-in signup, confirmation, unsubscribe, and "
                "preference-center routes."
            ),
        },
        {
            "name": "Subscription settings",
            "description": (
                "Signed-in users manage their own account subscription choices."
            ),
        },
        {
            "name": "Subscription administration",
            "description": (
                "Account administrators manage lists, contacts, and CSV imports."
            ),
        },
        {
            "name": "Notification broadcasts",
            "description": "Preview, send, monitor, and cancel list broadcasts.",
        },
        {
            "name": "Notification provider webhooks",
            "description": "Signed SES delivery feedback received through Amazon SNS.",
        },
        {
            "name": "Notification service principals",
            "description": (
                "Account administrators create and manage narrowly scoped "
                "notification keys."
            ),
        },
    ],
    dependencies=[Depends(require_authenticated_request)],
)


@app.on_event("startup")
async def validate_runtime_configuration() -> None:
    settings.validate_startup()
    open_database_pool()


@app.on_event("shutdown")
async def close_runtime_resources() -> None:
    close_database_pool()


@app.exception_handler(StakesError)
async def handle_stakes_error(_request: Request, error: StakesError) -> JSONResponse:
    payload = error.http_detail()
    return JSONResponse(
        status_code=error.descriptor.http_status,
        content={"error": payload, "detail": payload},
    )


@app.exception_handler(HTTPException)
async def handle_http_error(_request: Request, error: HTTPException) -> JSONResponse:
    payload = legacy_http_payload(
        error.detail,
        status_code=error.status_code,
    )
    return JSONResponse(
        status_code=error.status_code,
        headers=error.headers,
        content={
            "detail": error.detail,
            "error": payload,
        },
    )


@app.exception_handler(RequestValidationError)
async def handle_request_validation_error(
    _request: Request,
    error: RequestValidationError,
) -> JSONResponse:
    validation_details = sanitize_details(jsonable_encoder(error.errors()))
    payload = {
        "code": "REQUEST_VALIDATION_FAILED",
        "category": "validation",
        "message": "The request could not be validated.",
        "retryable": False,
        "details": {"errors": validation_details},
    }
    return JSONResponse(
        status_code=422,
        content={"error": payload, "detail": validation_details},
    )


def _unexpected_error_response(
    error: Exception,
    request_id: str | None,
) -> JSONResponse:
    reference = f"{type(error).__name__}"
    if request_id:
        reference = f"{reference}, request {request_id}"
    payload = {
        "code": "INTERNAL_SERVER_ERROR",
        "category": "internal",
        "message": f"The server could not complete the request ({reference}).",
        "retryable": True,
        "details": {
            "exception_type": type(error).__name__,
            "request_id": request_id,
        },
    }
    response = JSONResponse(
        status_code=500,
        content={"error": payload, "detail": payload},
    )
    if request_id:
        response.headers["x-request-id"] = request_id
    return response


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, error: Exception) -> JSONResponse:
    return _unexpected_error_response(
        error,
        getattr(request.state, "request_id", None),
    )


# Registered before CORSMiddleware so it runs inside it: Starlette's
# Exception handler runs in the outermost ServerErrorMiddleware, whose 500s
# carry no CORS headers and reach browsers as opaque "Failed to fetch" errors.
@app.middleware("http")
async def convert_unexpected_errors(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    try:
        return await call_next(request)
    except Exception as error:
        request_id = getattr(request.state, "request_id", None)
        logger.exception(
            "api request raised method=%s path=%s request_id=%s",
            request.method,
            request.url.path,
            request_id,
        )
        return _unexpected_error_response(error, request_id)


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
    expose_headers=["x-stakes-contract-version"],
)


@app.middleware("http")
async def log_api_request(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    request.state.request_id = request_id
    request.state.correlation_id = request.headers.get("x-correlation-id") or request_id
    started_at = time.perf_counter()
    requested_contract_version = request.headers.get("x-stakes-contract-version")
    if requested_contract_version not in (None, str(API_CONTRACT_VERSION)):
        response = JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "API_CONTRACT_VERSION_UNSUPPORTED",
                    "category": "contract",
                    "message": "The requested API contract version is unsupported.",
                    "retryable": False,
                    "details": {
                        "expected": API_CONTRACT_VERSION,
                        "received": requested_contract_version,
                    },
                }
            },
        )
        response.headers["x-request-id"] = request_id
        response.headers["x-stakes-contract-version"] = str(API_CONTRACT_VERSION)
        _log_completed_request(request, response, request_id, started_at)
        return response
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
    response.headers["x-stakes-contract-version"] = str(API_CONTRACT_VERSION)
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


def _register_domain_routers() -> None:
    from app.routes.backtests import router as backtests_router
    from app.routes.brokers import router as brokers_router
    from app.routes.execution import router as execution_router
    from app.routes.identity import router as identity_router
    from app.routes.notifications import router as notifications_router
    from app.routes.operations import router as operations_router
    from app.routes.portfolio import router as portfolio_router
    from app.routes.prediction_markets import router as prediction_markets_router
    from app.routes.release_controls import router as release_controls_router
    from app.routes.reposition_proposals import router as reposition_router
    from app.routes.scans import router as scans_router
    from app.routes.strategies import router as strategies_router
    from app.routes.subscriptions import router as subscriptions_router
    from app.routes.trade_plans import router as trade_plans_router

    for domain_router in (
        identity_router,
        notifications_router,
        subscriptions_router,
        brokers_router,
        portfolio_router,
        strategies_router,
        backtests_router,
        execution_router,
        scans_router,
        trade_plans_router,
        operations_router,
        prediction_markets_router,
        release_controls_router,
        reposition_router,
    ):
        app.include_router(domain_router)


_register_domain_routers()

# Keep the endpoint available for existing direct-call test seams.
from app.routes.operations import audit_events  # noqa: E402,F401
