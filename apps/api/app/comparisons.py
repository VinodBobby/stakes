from __future__ import annotations

from typing import Literal

from app.backtests import list_backtest_results
from app.schemas import BacktestResultResponse, StrategyComparisonItemResponse

ComparisonSort = Literal[
    "total_return_pct",
    "max_drawdown_pct",
    "turnover_pct",
    "time_in_cash_pct",
]
SortDirection = Literal["asc", "desc"]
JobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]


def _comparison_item(
    platform_account_id: str,
    backtest: BacktestResultResponse,
) -> StrategyComparisonItemResponse:
    return StrategyComparisonItemResponse(
        rank=1,
        platform_account_id=platform_account_id,
        strategy_id=backtest.strategy_id,
        strategy_version_id=backtest.strategy_version_id,
        strategy_name=backtest.strategy_name,
        backtest_id=backtest.backtest_id,
        symbol=backtest.symbol,
        status=backtest.status,
        total_return_pct=backtest.total_return_pct,
        annualized_return_pct=backtest.annualized_return_pct,
        max_drawdown_pct=backtest.max_drawdown_pct,
        turnover_pct=backtest.turnover_pct,
        time_in_cash_pct=backtest.time_in_cash_pct,
        confidence_score=None,
        confidence_label=None,
        warnings=[
            *backtest.warnings,
            (
                "Investment confidence unavailable until an assessment policy "
                "is calibrated"
            ),
        ],
        input_hash=backtest.input_hash,
    )


def compare_strategies(
    platform_account_id: str,
    *,
    sort_by: ComparisonSort = "total_return_pct",
    sort_direction: SortDirection = "desc",
    status: JobStatus | None = None,
) -> list[StrategyComparisonItemResponse]:
    items = [
        _comparison_item(platform_account_id, backtest)
        for backtest in list_backtest_results(platform_account_id)
    ]

    if status is not None:
        items = [item for item in items if item.status == status]
    items.sort(
        key=lambda item: getattr(item, sort_by),
        reverse=sort_direction == "desc",
    )

    return [
        item.model_copy(update={"rank": index + 1})
        for index, item in enumerate(items)
    ]
