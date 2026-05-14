from __future__ import annotations

from typing import Literal

from app.backtests import sample_backtest_results
from app.confidence import latest_strategy_confidence
from app.schemas import BacktestResultResponse, StrategyComparisonItemResponse

ComparisonSort = Literal[
    "total_return_pct",
    "max_drawdown_pct",
    "turnover_pct",
    "time_in_cash_pct",
    "confidence_score",
]
SortDirection = Literal["asc", "desc"]
JobStatus = Literal["queued", "running", "completed", "failed", "cancelled"]

STRATEGY_CONFIDENCE_SOURCES = {
    "strat-aapl-cash": "AI_GENERATED",
    "strat-spy-cash": "MANUAL",
}


def _confidence_source(strategy_id: str) -> str:
    return STRATEGY_CONFIDENCE_SOURCES.get(strategy_id, "MANUAL")


def _comparison_item(
    platform_account_id: str,
    backtest: BacktestResultResponse,
) -> StrategyComparisonItemResponse:
    confidence = latest_strategy_confidence(
        platform_account_id=platform_account_id,
        strategy_id=backtest.strategy_id,
        strategy_version_id=backtest.strategy_version_id,
        source=_confidence_source(backtest.strategy_id),
    )
    warnings = [*backtest.warnings, *confidence.limitations]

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
        confidence_score=confidence.score,
        confidence_label=confidence.label,
        warnings=warnings,
        input_hash=backtest.input_hash,
    )


def compare_strategies(
    platform_account_id: str,
    *,
    sort_by: ComparisonSort = "total_return_pct",
    sort_direction: SortDirection = "desc",
    status: JobStatus | None = None,
    min_confidence_score: int | None = None,
) -> list[StrategyComparisonItemResponse]:
    items = [
        _comparison_item(platform_account_id, backtest)
        for backtest in sample_backtest_results(platform_account_id)
    ]

    if status is not None:
        items = [item for item in items if item.status == status]
    if min_confidence_score is not None:
        items = [
            item
            for item in items
            if item.confidence_score >= min_confidence_score
        ]

    items.sort(
        key=lambda item: getattr(item, sort_by),
        reverse=sort_direction == "desc",
    )

    return [
        item.model_copy(update={"rank": index + 1})
        for index, item in enumerate(items)
    ]
