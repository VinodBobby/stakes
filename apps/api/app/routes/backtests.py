from fastapi import APIRouter

from app import main as main_module
from app.main import (
    ACCOUNT_READ_DEPENDENCIES,
    ACCOUNT_STRATEGY_AUTHOR_DEPENDENCIES,
    BacktestEquityCurvePointResponse,
    BacktestResultResponse,
    BacktestTradeResponse,
    CreateBacktestRequest,
)

router = APIRouter()


def _call_main(name: str, *args: object, **kwargs: object) -> object:
    return getattr(main_module, name)(*args, **kwargs)


def _proxy(name: str):
    def call(*args: object, **kwargs: object) -> object:
        return _call_main(name, *args, **kwargs)

    return call


backtest_strategy_definition = _proxy("backtest_strategy_definition")
get_backtest_equity_curve = _proxy("get_backtest_equity_curve")
get_backtest_result = _proxy("get_backtest_result")
get_backtest_trades = _proxy("get_backtest_trades")
list_backtest_results = _proxy("list_backtest_results")
persist_backtest_result = _proxy("persist_backtest_result")
run_single_stock_backtest = _proxy("run_single_stock_backtest")
validate_backtest_strategy = _proxy("validate_backtest_strategy")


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
