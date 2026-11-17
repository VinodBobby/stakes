from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.audit_events import (
    record_audit_event as _record_audit_event,
)
from app.comparisons import (
    compare_strategies as _compare_strategies,
)
from app.confidence import strategy_evidence_history as _strategy_evidence_history
from app.decisions import (
    sample_strategy_decision as _sample_strategy_decision,
)
from app.evaluations import (
    create_evaluation_scorecard as _create_evaluation_scorecard,
)
from app.identity import (
    current_user_profile as _current_user_profile,
)
from app.market_data import (
    get_price_history as _get_price_history,
)
from app.order_previews import (
    evaluate_order_preview_precondition_policy as _evaluate_order_preview_precondition_policy,  # noqa: E501
)
from app.order_previews import (
    record_order_preview_policy_audit as _record_order_preview_policy_audit,
)
from app.order_previews import (
    sample_paper_order_preview as _sample_paper_order_preview,
)
from app.paper_orders import (
    submit_paper_order as _submit_paper_order,
)
from app.rbac import Role
from app.rbac import (
    roles_for_profile as _roles_for_profile,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_REVIEWER_DEPENDENCIES,
    ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
    ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
from app.schemas import (
    AssetValidationResponse,
    CreateEvaluationScorecardRequest,
    CreateStrategyRequest,
    DecisionResponse,
    EvaluationScorecardResponse,
    PaperOrderApprovalRequest,
    PaperOrderPreviewResponse,
    PaperOrderResponse,
    PriceHistoryResponse,
    StrategyComparisonItemResponse,
    StrategyEvidenceAssessmentResponse,
    StrategyLifecycleEventResponse,
    StrategyLifecycleTransitionRequest,
    StrategyPolicyResponse,
    StrategyPolicyRevisionRequest,
    StrategyVersionResponse,
    UpdateStrategyDraftRequest,
    ValidateAlpacaAssetsRequest,
)
from app.strategies import (
    build_strategy_version as _build_strategy_version,
)
from app.strategies import (
    validate_strategy_assets as _validate_strategy_assets,
)
from app.strategy_lifecycle import (
    get_strategy_policy as _get_strategy_policy,
)
from app.strategy_lifecycle import (
    list_strategy_policy_events as _list_strategy_policy_events,
)
from app.strategy_lifecycle import (
    list_strategy_versions as _list_strategy_versions,
)
from app.strategy_lifecycle import (
    register_strategy_policy as _register_strategy_policy,
)
from app.strategy_lifecycle import (
    revise_strategy_policy as _revise_strategy_policy,
)
from app.strategy_lifecycle import (
    transition_strategy_lifecycle as _transition_strategy_lifecycle,
)
from app.strategy_lifecycle import update_strategy_draft as _update_strategy_draft

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


build_strategy_version = _proxy("build_strategy_version", _build_strategy_version)
compare_strategies = _proxy("compare_strategies", _compare_strategies)
create_evaluation_scorecard = _proxy(
    "create_evaluation_scorecard", _create_evaluation_scorecard
)
current_user_profile = _proxy("current_user_profile", _current_user_profile)
evaluate_order_preview_precondition_policy = _proxy(
    "evaluate_order_preview_precondition_policy",
    _evaluate_order_preview_precondition_policy,
)
get_price_history = _proxy("get_price_history", _get_price_history)
get_strategy_policy = _proxy("get_strategy_policy", _get_strategy_policy)
list_strategy_policy_events = _proxy(
    "list_strategy_policy_events", _list_strategy_policy_events
)
list_strategy_versions = _proxy("list_strategy_versions", _list_strategy_versions)
record_audit_event = _proxy("record_audit_event", _record_audit_event)
record_order_preview_policy_audit = _proxy(
    "record_order_preview_policy_audit", _record_order_preview_policy_audit
)
register_strategy_policy = _proxy("register_strategy_policy", _register_strategy_policy)
revise_strategy_policy = _proxy("revise_strategy_policy", _revise_strategy_policy)
roles_for_profile = _proxy("roles_for_profile", _roles_for_profile)
sample_paper_order_preview = _proxy(
    "sample_paper_order_preview", _sample_paper_order_preview
)
strategy_evidence_history = _proxy(
    "strategy_evidence_history", _strategy_evidence_history
)
sample_strategy_decision = _proxy("sample_strategy_decision", _sample_strategy_decision)
submit_paper_order = _proxy("submit_paper_order", _submit_paper_order)
transition_strategy_lifecycle = _proxy(
    "transition_strategy_lifecycle", _transition_strategy_lifecycle
)
update_strategy_draft = _proxy("update_strategy_draft", _update_strategy_draft)
validate_strategy_assets = _proxy("validate_strategy_assets", _validate_strategy_assets)


@router.get(
    "/accounts/{platform_account_id}/strategies",
    response_model=list[StrategyVersionResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategies(platform_account_id: str) -> list[StrategyVersionResponse]:
    return list_strategy_versions(platform_account_id)


@router.post(
    "/accounts/{platform_account_id}/strategies",
    response_model=StrategyVersionResponse,
    status_code=201,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def create_strategy(
    platform_account_id: str,
    request: CreateStrategyRequest,
) -> StrategyVersionResponse:
    if request.ai_generated:
        raise HTTPException(
            status_code=422, detail="STRATEGY_GENERATION_NOT_CONFIGURED"
        )
    version = build_strategy_version(platform_account_id, request)
    register_strategy_policy(
        platform_account_id,
        version,
        request,
        owner_user_id=current_user_profile().user_id,
    )
    return version


@router.patch(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/draft",
    response_model=StrategyPolicyResponse,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def edit_strategy_draft(
    platform_account_id: str,
    strategy_id: str,
    request: UpdateStrategyDraftRequest,
) -> StrategyPolicyResponse:
    return update_strategy_draft(
        platform_account_id,
        strategy_id,
        request.strategy,
        expected_policy_version=request.expected_policy_version,
        actor_user_id=current_user_profile().user_id,
    )


@router.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/policy",
    response_model=StrategyPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategy_policy(
    platform_account_id: str,
    strategy_id: str,
) -> StrategyPolicyResponse:
    return get_strategy_policy(platform_account_id, strategy_id)


@router.patch(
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


@router.patch(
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


@router.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/policy/history",
    response_model=list[StrategyLifecycleEventResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategy_policy_history(
    platform_account_id: str,
    strategy_id: str,
) -> list[StrategyLifecycleEventResponse]:
    return list_strategy_policy_events(platform_account_id, strategy_id)


@router.post(
    "/accounts/{platform_account_id}/alpaca/assets/validate",
    response_model=list[AssetValidationResponse],
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def validate_assets(
    platform_account_id: str,
    request: ValidateAlpacaAssetsRequest,
) -> list[AssetValidationResponse]:
    return validate_strategy_assets(platform_account_id, request.symbols)


@router.get(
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


@router.get(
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


@router.get(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/confidence-history",
    response_model=list[StrategyEvidenceAssessmentResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def strategy_confidence_history(
    platform_account_id: str,
    strategy_id: str,
) -> list[StrategyEvidenceAssessmentResponse]:
    return strategy_evidence_history(platform_account_id, strategy_id)


@router.post(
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


@router.get(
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


@router.post(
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


@router.post(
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
