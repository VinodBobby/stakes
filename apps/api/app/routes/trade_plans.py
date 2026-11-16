from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, Query

from app.route_compat import resolve_service
from app.routes.dependencies import ACCOUNT_READ_DEPENDENCIES
from app.schemas import TradePlanEventResponse, TradePlanResponse
from app.trade_plans import (
    get_trade_plan as _get_trade_plan,
)
from app.trade_plans import (
    get_trade_plan_events as _get_trade_plan_events,
)
from app.trade_plans import (
    list_trade_plans as _list_trade_plans,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


get_trade_plan = _proxy("get_trade_plan", _get_trade_plan)
get_trade_plan_events = _proxy("get_trade_plan_events", _get_trade_plan_events)
list_trade_plans = _proxy("list_trade_plans", _list_trade_plans)


@router.get(
    "/accounts/{platform_account_id}/trade-plans",
    response_model=list[TradePlanResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_trade_plans(
    platform_account_id: str,
    state: Literal[
        "WAITING", "ARMED", "GAPPED_ABANDON", "EXPIRED", "INVALIDATED", "CONVERTED"
    ]
    | None = Query(default=None),
    scan_run_id: str | None = Query(default=None),
) -> list[TradePlanResponse]:
    return list_trade_plans(
        platform_account_id,
        state=state,
        scan_run_id=scan_run_id,
    )


@router.get(
    "/accounts/{platform_account_id}/trade-plans/{plan_id}",
    response_model=TradePlanResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def account_trade_plan(
    platform_account_id: str,
    plan_id: str,
) -> TradePlanResponse:
    return get_trade_plan(platform_account_id, plan_id)


@router.get(
    "/accounts/{platform_account_id}/trade-plans/{plan_id}/events",
    response_model=list[TradePlanEventResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def trade_plan_events(
    platform_account_id: str,
    plan_id: str,
) -> list[TradePlanEventResponse]:
    return get_trade_plan_events(platform_account_id, plan_id)
