from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Query, Request, status

from app.audit_events import (
    list_audit_events as _list_audit_events,
)
from app.config import (
    settings,
)
from app.evaluations import (
    get_evaluation_scorecard as _get_evaluation_scorecard,
)
from app.identity import (
    current_user_profile as _current_user_profile,
)
from app.operations import (
    active_risk_overrides as _active_risk_overrides,
)
from app.operations import (
    create_automation_deployment as _create_automation_deployment,
)
from app.operations import (
    create_risk_override as _create_risk_override,
)
from app.operations import (
    get_account_settings as _get_account_settings,
)
from app.operations import (
    get_retention_policy as _get_retention_policy,
)
from app.operations import (
    get_job as _get_job,
)
from app.operations import (
    get_risk_policy as _get_risk_policy,
)
from app.operations import (
    get_supported_strategy_symbols as _get_supported_strategy_symbols,
)
from app.operations import (
    list_alerts as _list_alerts,
)
from app.operations import (
    list_automation_cycles as _list_automation_cycles,
)
from app.operations import (
    list_deployments as _list_deployments,
)
from app.operations import (
    list_jobs as _list_jobs,
)
from app.operations import (
    list_provider_requests as _list_provider_requests,
)
from app.operations import (
    list_risk_checks as _list_risk_checks,
)
from app.operations import (
    update_account_settings as _persist_account_settings,
)
from app.operations import (
    update_retention_policy as _persist_retention_policy,
)
from app.operations import (
    update_supported_strategy_symbols as _persist_supported_strategy_symbols,
)
from app.performance import (
    get_performance_attribution as _get_performance_attribution,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_ADMIN_DEPENDENCIES,
    ACCOUNT_AUDITOR_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
from app.schemas import (
    AccountSettingsResponse,
    AccountSettingsUpdateRequest,
    AlertResponse,
    AuditEventResponse,
    AutomationCyclePageResponse,
    AutomationCycleResponse,
    CreateDeploymentRequest,
    CreateRiskOverrideRequest,
    DeploymentResponse,
    EvaluationScorecardResponse,
    JobDetailResponse,
    JobResponse,
    PerformanceAttributionResponse,
    ProviderRequestResponse,
    RetentionPolicyResponse,
    RetentionPolicyUpdateRequest,
    RiskCheckResponse,
    RiskOverrideResponse,
    RiskPolicyResponse,
    SupportedStrategySymbolsResponse,
    SupportedStrategySymbolsUpdateRequest,
)
from app.supabase_profiles import (
    list_account_context_audit_events as _list_account_context_audit_events,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


active_risk_overrides = _proxy("active_risk_overrides", _active_risk_overrides)
create_automation_deployment = _proxy(
    "create_automation_deployment", _create_automation_deployment
)
create_risk_override = _proxy("create_risk_override", _create_risk_override)
current_user_profile = _proxy("current_user_profile", _current_user_profile)
get_account_settings = _proxy("get_account_settings", _get_account_settings)
get_evaluation_scorecard = _proxy("get_evaluation_scorecard", _get_evaluation_scorecard)
get_performance_attribution = _proxy(
    "get_performance_attribution", _get_performance_attribution
)
get_retention_policy = _proxy("get_retention_policy", _get_retention_policy)
get_risk_policy = _proxy("get_risk_policy", _get_risk_policy)
get_job = _proxy("get_job", _get_job)
get_supported_strategy_symbols = _proxy(
    "get_supported_strategy_symbols", _get_supported_strategy_symbols
)
list_account_context_audit_events = _proxy(
    "list_account_context_audit_events", _list_account_context_audit_events
)
list_alerts = _proxy("list_alerts", _list_alerts)
list_audit_events = _proxy("list_audit_events", _list_audit_events)
list_automation_cycles = _proxy("list_automation_cycles", _list_automation_cycles)
list_deployments = _proxy("list_deployments", _list_deployments)
list_jobs = _proxy("list_jobs", _list_jobs)
list_provider_requests = _proxy("list_provider_requests", _list_provider_requests)
list_risk_checks = _proxy("list_risk_checks", _list_risk_checks)
persist_account_settings = _proxy("persist_account_settings", _persist_account_settings)
persist_retention_policy = _proxy("persist_retention_policy", _persist_retention_policy)
persist_supported_strategy_symbols = _proxy(
    "persist_supported_strategy_symbols", _persist_supported_strategy_symbols
)


@router.get(
    "/accounts/{platform_account_id}/jobs",
    response_model=list[JobResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def jobs(platform_account_id: str) -> list[JobResponse]:
    return list_jobs(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/jobs/{job_id}",
    response_model=JobDetailResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def job_detail(platform_account_id: str, job_id: str) -> JobDetailResponse:
    return get_job(platform_account_id, job_id)


@router.get(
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


@router.get(
    "/accounts/{platform_account_id}/alerts",
    response_model=list[AlertResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def alerts(platform_account_id: str) -> list[AlertResponse]:
    return list_alerts(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/deployments",
    response_model=list[DeploymentResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def deployments(platform_account_id: str) -> list[DeploymentResponse]:
    return list_deployments(platform_account_id)


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/risk-policy",
    response_model=RiskPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def risk_policy(platform_account_id: str) -> RiskPolicyResponse:
    return get_risk_policy(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/risk-checks",
    response_model=list[RiskCheckResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def risk_checks(
    platform_account_id: str,
    connected_financial_account_id: str | None = Query(default=None),
) -> list[RiskCheckResponse]:
    return list_risk_checks(platform_account_id, connected_financial_account_id)


@router.get(
    "/accounts/{platform_account_id}/risk-overrides",
    response_model=list[RiskOverrideResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def risk_overrides(platform_account_id: str) -> list[RiskOverrideResponse]:
    return active_risk_overrides(platform_account_id)


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/provider-requests",
    response_model=list[ProviderRequestResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def provider_requests(platform_account_id: str) -> list[ProviderRequestResponse]:
    return list_provider_requests(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/settings",
    response_model=AccountSettingsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_settings(platform_account_id: str) -> AccountSettingsResponse:
    return get_account_settings(platform_account_id)


@router.patch(
    "/accounts/{platform_account_id}/settings",
    response_model=AccountSettingsResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def update_account_settings(
    platform_account_id: str,
    request: AccountSettingsUpdateRequest | None = None,
) -> AccountSettingsResponse:
    return persist_account_settings(platform_account_id, request)


@router.get(
    "/accounts/{platform_account_id}/supported-strategy-symbols",
    response_model=SupportedStrategySymbolsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def supported_strategy_symbols(
    platform_account_id: str,
) -> SupportedStrategySymbolsResponse:
    return get_supported_strategy_symbols(platform_account_id)


@router.patch(
    "/accounts/{platform_account_id}/supported-strategy-symbols",
    response_model=SupportedStrategySymbolsResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def update_supported_strategy_symbols(
    platform_account_id: str,
    request: SupportedStrategySymbolsUpdateRequest,
) -> SupportedStrategySymbolsResponse:
    return persist_supported_strategy_symbols(platform_account_id, request)


@router.get(
    "/accounts/{platform_account_id}/retention-policy",
    response_model=RetentionPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def retention_policy(platform_account_id: str) -> RetentionPolicyResponse:
    return get_retention_policy(platform_account_id)


@router.patch(
    "/accounts/{platform_account_id}/retention-policy",
    response_model=RetentionPolicyResponse,
    dependencies=ACCOUNT_ADMIN_DEPENDENCIES,
)
def update_retention_policy(
    platform_account_id: str,
    request: RetentionPolicyUpdateRequest | None = None,
) -> RetentionPolicyResponse:
    return persist_retention_policy(platform_account_id, request)


@router.get(
    "/accounts/{platform_account_id}/evaluations/{evaluation_id}",
    response_model=EvaluationScorecardResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def evaluation_scorecard(
    platform_account_id: str,
    evaluation_id: str,
) -> EvaluationScorecardResponse:
    return get_evaluation_scorecard(platform_account_id, evaluation_id)


@router.get(
    "/accounts/{platform_account_id}/performance/attribution",
    response_model=PerformanceAttributionResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def performance_attribution(
    platform_account_id: str,
) -> PerformanceAttributionResponse:
    return get_performance_attribution(platform_account_id)


@router.get(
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
