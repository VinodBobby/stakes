from collections.abc import Callable

from fastapi import APIRouter

from app.backtests import (
    get_backtest_equity_curve as _get_backtest_equity_curve,
)
from app.backtests import (
    get_backtest_result as _get_backtest_result,
)
from app.backtests import (
    get_backtest_trades as _get_backtest_trades,
)
from app.backtests import (
    list_backtest_results as _list_backtest_results,
)
from app.backtests import (
    persist_backtest_result as _persist_backtest_result,
)
from app.backtests import (
    run_single_stock_backtest as _run_single_stock_backtest,
)
from app.route_compat import resolve_service
from app.routes.dependencies import (
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
)
from app.schemas import (
    BacktestEquityCurvePointResponse,
    BacktestResultResponse,
    BacktestTradeResponse,
    CreateBacktestRequest,
)
from app.strategy_lifecycle import (
    backtest_strategy_definition as _backtest_strategy_definition,
)
from app.strategy_lifecycle import (
    validate_backtest_strategy as _validate_backtest_strategy,
)

router = APIRouter()


def _proxy(name: str, fallback: Callable[..., object]) -> Callable[..., object]:
    def call(*args: object, **kwargs: object) -> object:
        return resolve_service(name, fallback)(*args, **kwargs)

    return call


backtest_strategy_definition = _proxy(
    "backtest_strategy_definition", _backtest_strategy_definition
)
get_backtest_equity_curve = _proxy(
    "get_backtest_equity_curve", _get_backtest_equity_curve
)
get_backtest_result = _proxy("get_backtest_result", _get_backtest_result)
get_backtest_trades = _proxy("get_backtest_trades", _get_backtest_trades)
list_backtest_results = _proxy("list_backtest_results", _list_backtest_results)
persist_backtest_result = _proxy("persist_backtest_result", _persist_backtest_result)
run_single_stock_backtest = _proxy(
    "run_single_stock_backtest", _run_single_stock_backtest
)
validate_backtest_strategy = _proxy(
    "validate_backtest_strategy", _validate_backtest_strategy
)


@router.post(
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


@router.get(
    "/accounts/{platform_account_id}/backtests",
    response_model=list[BacktestResultResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtests(platform_account_id: str) -> list[BacktestResultResponse]:
    return list_backtest_results(platform_account_id)


@router.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}",
    response_model=BacktestResultResponse,
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtest_detail(
    platform_account_id: str,
    backtest_id: str,
) -> BacktestResultResponse:
    return get_backtest_result(platform_account_id, backtest_id)


@router.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}/trades",
    response_model=list[BacktestTradeResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtest_trades(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestTradeResponse]:
    return get_backtest_trades(platform_account_id, backtest_id)


@router.get(
    "/accounts/{platform_account_id}/backtests/{backtest_id}/equity-curve",
    response_model=list[BacktestEquityCurvePointResponse],
    dependencies=ACCOUNT_READ_DEPENDENCIES,
)
def backtest_equity_curve(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestEquityCurvePointResponse]:
    return get_backtest_equity_curve(platform_account_id, backtest_id)
