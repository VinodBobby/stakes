from collections.abc import Callable

from fastapi import APIRouter, Query, Request

from app.execution_controls import (
    cancel_paper_order as _cancel_paper_order,
)
from app.execution_controls import (
    create_manual_paper_order as _create_manual_paper_order,
)
from app.execution_controls import (
    get_execution_controls as _get_execution_controls,
)
from app.execution_controls import (
    replace_paper_order as _replace_paper_order,
)
from app.execution_controls import (
    update_emergency_stop as _update_emergency_stop,
)
from app.identity import (
    current_user_profile as _current_user_profile,
)
from app.paper_orders import (
    cancel_paper_order_recovery as _cancel_paper_order_recovery,
)
from app.paper_orders import (
    confirm_paper_order_recovery as _confirm_paper_order_recovery,
)
from app.paper_orders import (
    get_paper_order as _get_paper_order,
)
from app.paper_orders import (
    get_paper_order_recovery as _get_paper_order_recovery,
)
from app.paper_orders import (
    list_paper_order_recoveries as _list_paper_order_recoveries,
)
from app.paper_orders import (
    list_paper_orders as _list_paper_orders,
)
from app.paper_orders import (
    reconcile_paper_order as _reconcile_paper_order,
)
from app.paper_orders import (
    resolve_paper_order_recovery as _resolve_paper_order_recovery,
)
from app.paper_orders import (
    retry_paper_order_recovery as _retry_paper_order_recovery,
)
from app.plan_outcomes import (
    enqueue_plan_outcome_run as _enqueue_plan_outcome_run,
)
from app.plan_outcomes import (
    list_setup_calibration as _list_setup_calibration,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_OPERATOR_DEPENDENCIES,
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
    ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
)
from app.schemas import (
    CreateTradeCallRequest,
    EmergencyStopRequest,
    ExecutionControlsResponse,
    ManualPaperOrderRequest,
    PaperOrderActionRequest,
    PaperOrderPreviewResponse,
    PaperOrderRecoveryResponse,
    PaperOrderReplaceRequest,
    PaperOrderResponse,
    PlanOutcomeRunQueuedResponse,
    PlanOutcomeRunRequest,
    SetupCalibrationListResponse,
    TradeCallQueuedResponse,
    TradeCallResponse,
)
from app.trade_calls import (
    create_trade_call_paper_preview as _create_trade_call_paper_preview,
)
from app.trade_calls import (
    create_trade_call_submission as _create_trade_call_submission,
)
from app.trade_calls import (
    get_trade_call as _get_trade_call,
)
from app.trade_calls import (
    list_trade_calls as _list_trade_calls,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


cancel_paper_order = _proxy("cancel_paper_order", _cancel_paper_order)
cancel_paper_order_recovery = _proxy(
    "cancel_paper_order_recovery", _cancel_paper_order_recovery
)
confirm_paper_order_recovery = _proxy(
    "confirm_paper_order_recovery", _confirm_paper_order_recovery
)
create_manual_paper_order = _proxy(
    "create_manual_paper_order", _create_manual_paper_order
)
create_trade_call_paper_preview = _proxy(
    "create_trade_call_paper_preview", _create_trade_call_paper_preview
)
create_trade_call_submission = _proxy(
    "create_trade_call_submission", _create_trade_call_submission
)
current_user_profile = _proxy("current_user_profile", _current_user_profile)
get_execution_controls = _proxy("get_execution_controls", _get_execution_controls)
get_paper_order = _proxy("get_paper_order", _get_paper_order)
get_paper_order_recovery = _proxy("get_paper_order_recovery", _get_paper_order_recovery)
get_trade_call = _proxy("get_trade_call", _get_trade_call)
enqueue_plan_outcome_run = _proxy("enqueue_plan_outcome_run", _enqueue_plan_outcome_run)
list_setup_calibration = _proxy("list_setup_calibration", _list_setup_calibration)
list_paper_order_recoveries = _proxy(
    "list_paper_order_recoveries", _list_paper_order_recoveries
)
list_paper_orders = _proxy("list_paper_orders", _list_paper_orders)
list_trade_calls = _proxy("list_trade_calls", _list_trade_calls)
reconcile_paper_order = _proxy("reconcile_paper_order", _reconcile_paper_order)
replace_paper_order = _proxy("replace_paper_order", _replace_paper_order)
resolve_paper_order_recovery = _proxy(
    "resolve_paper_order_recovery", _resolve_paper_order_recovery
)
retry_paper_order_recovery = _proxy(
    "retry_paper_order_recovery", _retry_paper_order_recovery
)
update_emergency_stop = _proxy("update_emergency_stop", _update_emergency_stop)


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/trade-calls",
    response_model=list[TradeCallResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_trade_calls(platform_account_id: str) -> list[TradeCallResponse]:
    return list_trade_calls(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/trade-calls/{run_id}",
    response_model=TradeCallResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_trade_call(
    platform_account_id: str,
    run_id: str,
) -> TradeCallResponse:
    return get_trade_call(platform_account_id, run_id)


@router.post(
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


@router.post(
    "/accounts/{platform_account_id}/plan-outcomes/runs",
    response_model=PlanOutcomeRunQueuedResponse,
    status_code=202,
    dependencies=ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
def create_account_plan_outcome_run(
    platform_account_id: str,
    http_request: Request,
    request: PlanOutcomeRunRequest | None = None,
) -> PlanOutcomeRunQueuedResponse:
    return enqueue_plan_outcome_run(
        platform_account_id,
        request,
        account_context=getattr(http_request.state, "account_context", None),
    )


@router.get(
    "/accounts/{platform_account_id}/setup-calibration",
    response_model=SetupCalibrationListResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_setup_calibration(
    platform_account_id: str,
) -> SetupCalibrationListResponse:
    return list_setup_calibration(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/paper-orders",
    response_model=list[PaperOrderResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def list_account_paper_orders(
    platform_account_id: str,
) -> list[PaperOrderResponse]:
    return list_paper_orders(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}",
    response_model=PaperOrderResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def paper_order_detail(
    platform_account_id: str,
    paper_order_id: str,
) -> PaperOrderResponse:
    return get_paper_order(platform_account_id, paper_order_id)


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/paper-order-recoveries",
    response_model=list[PaperOrderRecoveryResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def list_account_paper_order_recoveries(
    platform_account_id: str,
) -> list[PaperOrderRecoveryResponse]:
    return list_paper_order_recoveries(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/paper-order-recoveries/{recovery_id}",
    response_model=PaperOrderRecoveryResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def paper_order_recovery_detail(
    platform_account_id: str,
    recovery_id: str,
) -> PaperOrderRecoveryResponse:
    return get_paper_order_recovery(platform_account_id, recovery_id)


@router.post(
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


@router.post(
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


@router.post(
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


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/execution-controls",
    response_model=ExecutionControlsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def execution_controls(platform_account_id: str) -> ExecutionControlsResponse:
    return get_execution_controls(
        platform_account_id,
        refresh_paper_portfolios=False,
    )


@router.post(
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


@router.post(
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


@router.post(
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


@router.patch(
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
