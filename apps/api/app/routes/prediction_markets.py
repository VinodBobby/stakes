from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from app.prediction_market_integrations import (
    list_prediction_market_integration_setups as _list_prediction_market_integration_setups,  # noqa: E501
)
from app.prediction_markets import (
    add_prediction_market_watchlist_item as _add_prediction_market_watchlist_item,
)
from app.prediction_markets import (
    create_prediction_market_metadata_sync_gate as _create_prediction_market_metadata_sync_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_orderbook_sync_gate as _create_prediction_market_orderbook_sync_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_position_sync_gate as _create_prediction_market_position_sync_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_real_order_cancel_gate as _create_prediction_market_real_order_cancel_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_real_order_preview_gate as _create_prediction_market_real_order_preview_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_real_order_reconciliation_gate as _create_prediction_market_real_order_reconciliation_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_real_order_submit_gate as _create_prediction_market_real_order_submit_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_resolution_sync_gate as _create_prediction_market_resolution_sync_gate,  # noqa: E501
)
from app.prediction_markets import (
    create_prediction_market_simulated_order_preview as _create_prediction_market_simulated_order_preview,  # noqa: E501
)
from app.prediction_markets import (
    evaluate_prediction_market_risk as _evaluate_prediction_market_risk,
)
from app.prediction_markets import (
    get_prediction_market_compliance_gate as _get_prediction_market_compliance_gate,
)
from app.prediction_markets import (
    get_prediction_market_credential_readiness as _get_prediction_market_credential_readiness,  # noqa: E501
)
from app.prediction_markets import (
    get_prediction_market_detail as _get_prediction_market_detail,
)
from app.prediction_markets import (
    get_prediction_market_operations_readiness as _get_prediction_market_operations_readiness,  # noqa: E501
)
from app.prediction_markets import (
    get_prediction_market_orderbook as _get_prediction_market_orderbook,
)
from app.prediction_markets import (
    get_prediction_market_redemption_gate as _get_prediction_market_redemption_gate,
)
from app.prediction_markets import (
    get_prediction_market_risk_policy as _get_prediction_market_risk_policy,
)
from app.prediction_markets import (
    list_prediction_market_positions as _list_prediction_market_positions,
)
from app.prediction_markets import (
    list_prediction_market_real_orders as _list_prediction_market_real_orders,
)
from app.prediction_markets import (
    list_prediction_market_simulated_order_previews as _list_prediction_market_simulated_order_previews,  # noqa: E501
)
from app.prediction_markets import (
    list_prediction_market_strategy_ideas as _list_prediction_market_strategy_ideas,
)
from app.prediction_markets import (
    list_prediction_market_watchlist as _list_prediction_market_watchlist,
)
from app.prediction_markets import (
    remove_prediction_market_watchlist_item as _remove_prediction_market_watchlist_item,
)
from app.prediction_markets import (
    search_prediction_markets as _search_prediction_markets,
)
from app.prediction_markets import (
    update_prediction_market_watchlist_item as _update_prediction_market_watchlist_item,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_TRADER_APPROVER_DEPENDENCIES,
    PREDICTION_MARKET_POSITION_STATUS_QUERY,
    PREDICTION_MARKET_REAL_ORDER_STATUS_QUERY,
)
from app.schemas import (
    CreatePredictionMarketRealOrderPreviewRequest,
    CreatePredictionMarketRealOrderSubmitRequest,
    CreatePredictionMarketRiskEvaluationRequest,
    CreatePredictionMarketSimulatedOrderPreviewRequest,
    CreatePredictionMarketWatchlistItemRequest,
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
    UpdatePredictionMarketWatchlistItemRequest,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


add_prediction_market_watchlist_item = _proxy(
    "add_prediction_market_watchlist_item", _add_prediction_market_watchlist_item
)
create_prediction_market_metadata_sync_gate = _proxy(
    "create_prediction_market_metadata_sync_gate",
    _create_prediction_market_metadata_sync_gate,
)
create_prediction_market_orderbook_sync_gate = _proxy(
    "create_prediction_market_orderbook_sync_gate",
    _create_prediction_market_orderbook_sync_gate,
)
create_prediction_market_position_sync_gate = _proxy(
    "create_prediction_market_position_sync_gate",
    _create_prediction_market_position_sync_gate,
)
create_prediction_market_real_order_cancel_gate = _proxy(
    "create_prediction_market_real_order_cancel_gate",
    _create_prediction_market_real_order_cancel_gate,
)
create_prediction_market_real_order_preview_gate = _proxy(
    "create_prediction_market_real_order_preview_gate",
    _create_prediction_market_real_order_preview_gate,
)
create_prediction_market_real_order_reconciliation_gate = _proxy(
    "create_prediction_market_real_order_reconciliation_gate",
    _create_prediction_market_real_order_reconciliation_gate,
)
create_prediction_market_real_order_submit_gate = _proxy(
    "create_prediction_market_real_order_submit_gate",
    _create_prediction_market_real_order_submit_gate,
)
create_prediction_market_resolution_sync_gate = _proxy(
    "create_prediction_market_resolution_sync_gate",
    _create_prediction_market_resolution_sync_gate,
)
create_prediction_market_simulated_order_preview = _proxy(
    "create_prediction_market_simulated_order_preview",
    _create_prediction_market_simulated_order_preview,
)
evaluate_prediction_market_risk = _proxy(
    "evaluate_prediction_market_risk", _evaluate_prediction_market_risk
)
get_prediction_market_compliance_gate = _proxy(
    "get_prediction_market_compliance_gate", _get_prediction_market_compliance_gate
)
get_prediction_market_credential_readiness = _proxy(
    "get_prediction_market_credential_readiness",
    _get_prediction_market_credential_readiness,
)
get_prediction_market_detail = _proxy(
    "get_prediction_market_detail", _get_prediction_market_detail
)
get_prediction_market_operations_readiness = _proxy(
    "get_prediction_market_operations_readiness",
    _get_prediction_market_operations_readiness,
)
get_prediction_market_orderbook = _proxy(
    "get_prediction_market_orderbook", _get_prediction_market_orderbook
)
get_prediction_market_redemption_gate = _proxy(
    "get_prediction_market_redemption_gate", _get_prediction_market_redemption_gate
)
get_prediction_market_risk_policy = _proxy(
    "get_prediction_market_risk_policy", _get_prediction_market_risk_policy
)
list_prediction_market_integration_setups = _proxy(
    "list_prediction_market_integration_setups",
    _list_prediction_market_integration_setups,
)
list_prediction_market_positions = _proxy(
    "list_prediction_market_positions", _list_prediction_market_positions
)
list_prediction_market_real_orders = _proxy(
    "list_prediction_market_real_orders", _list_prediction_market_real_orders
)
list_prediction_market_simulated_order_previews = _proxy(
    "list_prediction_market_simulated_order_previews",
    _list_prediction_market_simulated_order_previews,
)
list_prediction_market_strategy_ideas = _proxy(
    "list_prediction_market_strategy_ideas", _list_prediction_market_strategy_ideas
)
list_prediction_market_watchlist = _proxy(
    "list_prediction_market_watchlist", _list_prediction_market_watchlist
)
remove_prediction_market_watchlist_item = _proxy(
    "remove_prediction_market_watchlist_item", _remove_prediction_market_watchlist_item
)
search_prediction_markets = _proxy(
    "search_prediction_markets", _search_prediction_markets
)
update_prediction_market_watchlist_item = _proxy(
    "update_prediction_market_watchlist_item", _update_prediction_market_watchlist_item
)


@router.get(
    "/prediction-market-integrations",
    response_model=list[PredictionMarketIntegrationSetupResponse],
)
def prediction_market_integrations() -> list[PredictionMarketIntegrationSetupResponse]:
    return list_prediction_market_integration_setups()


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/search",
    response_model=PredictionMarketSearchResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_search(
    platform_account_id: str,
    query: str = "",
    prediction_market_status: Literal["open", "closed", "resolved"] | None = Query(  # noqa: B008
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


@router.get(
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


@router.post(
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


@router.get(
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


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/credential-readiness",
    response_model=PredictionMarketCredentialReadinessResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_credential_readiness(
    platform_account_id: str,
) -> PredictionMarketCredentialReadinessResponse:
    return get_prediction_market_credential_readiness(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/compliance-gate",
    response_model=PredictionMarketComplianceGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_compliance_gate(
    platform_account_id: str,
) -> PredictionMarketComplianceGateResponse:
    return get_prediction_market_compliance_gate(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/redemption-gate",
    response_model=PredictionMarketRedemptionGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_redemption_gate(
    platform_account_id: str,
) -> PredictionMarketRedemptionGateResponse:
    return get_prediction_market_redemption_gate(platform_account_id)


@router.post(
    "/accounts/{platform_account_id}/prediction-markets/resolutions/sync",
    response_model=PredictionMarketResolutionSyncGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_resolution_sync_gate_route(
    platform_account_id: str,
) -> PredictionMarketResolutionSyncGateResponse:
    return create_prediction_market_resolution_sync_gate(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/risk-policy",
    response_model=PredictionMarketRiskPolicyResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_risk_policy(
    platform_account_id: str,
) -> PredictionMarketRiskPolicyResponse:
    return get_prediction_market_risk_policy(platform_account_id)


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/strategy-ideas",
    response_model=PredictionMarketStrategyIdeasResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_strategy_ideas(
    platform_account_id: str,
) -> PredictionMarketStrategyIdeasResponse:
    return list_prediction_market_strategy_ideas(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/operations-readiness",
    response_model=PredictionMarketOperationsReadinessResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_operations_readiness(
    platform_account_id: str,
) -> PredictionMarketOperationsReadinessResponse:
    return get_prediction_market_operations_readiness(platform_account_id)


@router.post(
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


@router.post(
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


@router.post(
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


@router.post(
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


@router.get(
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


@router.get(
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


@router.post(
    "/accounts/{platform_account_id}/prediction-markets/positions/sync",
    response_model=PredictionMarketPositionSyncGateResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def create_prediction_market_position_sync_gate_route(
    platform_account_id: str,
) -> PredictionMarketPositionSyncGateResponse:
    return create_prediction_market_position_sync_gate(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/simulated-order-previews",
    response_model=PredictionMarketSimulatedOrderPreviewsResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_simulated_order_previews(
    platform_account_id: str,
) -> PredictionMarketSimulatedOrderPreviewsResponse:
    return list_prediction_market_simulated_order_previews(platform_account_id)


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/prediction-markets/watchlist",
    response_model=PredictionMarketWatchlistResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def prediction_market_watchlist(
    platform_account_id: str,
) -> PredictionMarketWatchlistResponse:
    return list_prediction_market_watchlist(platform_account_id)


@router.post(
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


@router.patch(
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


@router.delete(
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
