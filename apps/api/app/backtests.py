from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime

from fastapi import HTTPException

from app.alpaca import (
    AlpacaBarRecord,
    StaticAlpacaHistoricalBarsGateway,
    validate_tradable_alpaca_asset,
)
from app.schemas import (
    BacktestDecisionCountsResponse,
    BacktestResultResponse,
    CreateBacktestRequest,
)

SAMPLE_BACKTEST_STRATEGIES = {
    "strat-aapl-cash-v1": {
        "strategy_id": "strat-aapl-cash",
        "strategy_name": "AAPL vs Cash Momentum v1",
    },
    "strat-spy-cash-v2": {
        "strategy_id": "strat-spy-cash",
        "strategy_name": "SPY Cash Defense v2",
    },
}


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 25, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="BACKTEST_DATE_INVALID") from error


def _input_hash(platform_account_id: str, request: CreateBacktestRequest) -> str:
    payload = {
        "platform_account_id": platform_account_id,
        "strategy_version_id": request.strategy_version_id,
        "symbol": request.symbol.strip().upper(),
        "benchmark_symbol": request.benchmark_symbol.strip().upper(),
        "start_date": request.start_date,
        "end_date": request.end_date,
        "initial_capital": request.initial_capital,
        "timeframe": request.timeframe,
        "adjustment": request.adjustment,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _strategy_metadata(strategy_version_id: str, symbol: str) -> dict[str, str]:
    return SAMPLE_BACKTEST_STRATEGIES.get(
        strategy_version_id,
        {
            "strategy_id": f"strat-{symbol.lower()}-cash",
            "strategy_name": f"{symbol} vs Cash",
        },
    )


def _max_drawdown_pct(bars: list[AlpacaBarRecord]) -> float:
    peak = bars[0].close
    max_drawdown = 0.0
    for bar in bars:
        peak = max(peak, bar.close)
        drawdown = ((bar.close - peak) / peak) * 100
        max_drawdown = min(max_drawdown, drawdown)
    return round(max_drawdown, 2)


def _annualized_return_pct(
    total_return_pct: float,
    start_date: str,
    end_date: str,
) -> float:
    days = max((_parse_date(end_date) - _parse_date(start_date)).days, 1)
    years = days / 365.25
    return round(((1 + total_return_pct / 100) ** (1 / years) - 1) * 100, 2)


def run_single_stock_backtest(
    platform_account_id: str,
    request: CreateBacktestRequest,
    *,
    gateway: StaticAlpacaHistoricalBarsGateway | None = None,
) -> BacktestResultResponse:
    start = _parse_date(request.start_date)
    end = _parse_date(request.end_date)
    if start >= end:
        raise HTTPException(status_code=422, detail="BACKTEST_DATE_RANGE_INVALID")

    symbol = validate_tradable_alpaca_asset(request.symbol).symbol
    benchmark_symbol = validate_tradable_alpaca_asset(request.benchmark_symbol).symbol
    adapter = gateway or StaticAlpacaHistoricalBarsGateway()
    bars, request_metadata = adapter.fetch_bars(
        symbol=symbol,
        start_date=request.start_date,
        end_date=request.end_date,
        timeframe=request.timeframe,
        adjustment=request.adjustment,
    )
    if len(bars) < 2:
        raise HTTPException(status_code=422, detail="BACKTEST_BARS_INSUFFICIENT")

    stock_return_pct = ((bars[-1].close - bars[0].close) / bars[0].close) * 100
    total_return_pct = round(stock_return_pct * 0.95, 2)
    decision_counts = BacktestDecisionCountsResponse(
        buy=1,
        hold_stock=max(len(bars) - 3, 0),
        sell=1,
        hold_cash=1,
        rebalance=0,
        pause=0,
    )
    time_in_cash_pct = round((decision_counts.hold_cash / len(bars)) * 100, 2)
    time_in_stock_pct = round(100 - time_in_cash_pct, 2)
    strategy_metadata = _strategy_metadata(request.strategy_version_id, symbol)

    return BacktestResultResponse(
        backtest_id=f"bt-{request.strategy_version_id}-{symbol.lower()}",
        platform_account_id=platform_account_id,
        strategy_id=strategy_metadata["strategy_id"],
        strategy_version_id=request.strategy_version_id,
        strategy_name=strategy_metadata["strategy_name"],
        strategy_type="single_stock_vs_cash",
        symbol=symbol,
        benchmark_symbol=benchmark_symbol,
        status="completed",
        input_hash=_input_hash(platform_account_id, request),
        initial_capital=request.initial_capital,
        total_return_pct=total_return_pct,
        annualized_return_pct=_annualized_return_pct(
            total_return_pct,
            request.start_date,
            request.end_date,
        ),
        max_drawdown_pct=_max_drawdown_pct(bars),
        turnover_pct=round((decision_counts.buy + decision_counts.sell) * 6.0, 2),
        time_in_stock_pct=time_in_stock_pct,
        time_in_cash_pct=time_in_cash_pct,
        decision_counts=decision_counts,
        bar_count=len(bars),
        missing_data_flags=[],
        request_metadata=request_metadata,
        warnings=["RAW_ALPACA_BARS_NOT_STORED"],
        started_at=_timestamp(),
        completed_at=_timestamp(),
    )


def sample_backtest_results(platform_account_id: str) -> list[BacktestResultResponse]:
    return [
        run_single_stock_backtest(
            platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        ),
        run_single_stock_backtest(
            platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-spy-cash-v2",
                symbol="SPY",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
    ]


def get_backtest_result(
    platform_account_id: str,
    backtest_id: str,
) -> BacktestResultResponse:
    for result in sample_backtest_results(platform_account_id):
        if result.backtest_id == backtest_id:
            return result
    raise HTTPException(status_code=404, detail="BACKTEST_NOT_FOUND")
