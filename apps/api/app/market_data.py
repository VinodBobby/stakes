from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import HTTPException

from app.account_alpaca_gateways import resolve_account_historical_bars_gateway
from app.alpaca import (
    AlpacaBarRecord,
    StaticAlpacaHistoricalBarsGateway,
    historical_bars_have_complete_coverage,
    normalize_alpaca_symbol,
)
from app.schemas import PriceHistoryBarResponse, PriceHistoryResponse


def _parse_date(value: str, detail: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=detail) from error


def _bar_response(
    bar: AlpacaBarRecord,
    previous_close: float | None,
) -> PriceHistoryBarResponse:
    open_price = bar.open or previous_close or bar.close
    high = max(bar.high or bar.close, open_price, bar.close)
    low = min(bar.low or bar.close, open_price, bar.close)
    return PriceHistoryBarResponse(
        symbol=bar.symbol,
        timestamp=bar.timestamp,
        open=open_price,
        high=high,
        low=low,
        close=bar.close,
    )


def get_price_history(
    platform_account_id: str,
    *,
    symbol: str,
    start_date: str,
    end_date: str,
    timeframe: Literal["1Day", "1Hour"] = "1Day",
    adjustment: Literal["raw", "split", "dividend", "all"] = "all",
) -> PriceHistoryResponse:
    normalized_symbol = normalize_alpaca_symbol(symbol)
    start = _parse_date(start_date, "MARKET_DATA_START_DATE_INVALID")
    end = _parse_date(end_date, "MARKET_DATA_END_DATE_INVALID")
    if end < start:
        raise HTTPException(status_code=422, detail="MARKET_DATA_DATE_RANGE_INVALID")

    gateway = resolve_account_historical_bars_gateway(platform_account_id)
    if isinstance(gateway, StaticAlpacaHistoricalBarsGateway):
        bars, request_metadata = gateway.fetch_bars(
            symbol=normalized_symbol,
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            adjustment=adjustment,
        )
    else:
        bars, request_metadata = gateway.fetch_bars(
            symbol=normalized_symbol,
            start_date=start_date,
            end_date=end_date,
            timeframe=timeframe,
            adjustment=adjustment,
            require_complete_coverage=False,
        )
    bars.sort(key=lambda bar: bar.timestamp)
    coverage_complete = historical_bars_have_complete_coverage(
        bars,
        symbol=normalized_symbol,
        timeframe=timeframe,
        start=start,
        end=end,
        request_id=request_metadata.request_id,
    )
    response_bars: list[PriceHistoryBarResponse] = []
    previous_close: float | None = None
    for bar in bars:
        response_bars.append(_bar_response(bar, previous_close))
        previous_close = bar.close

    warnings: list[str] = []
    if isinstance(gateway, StaticAlpacaHistoricalBarsGateway):
        warnings.append("STATIC_MARKET_DATA_FALLBACK")
    if not response_bars:
        warnings.append("MARKET_DATA_NOT_AVAILABLE")
    elif not coverage_complete:
        warnings.append("MARKET_DATA_COVERAGE_INCOMPLETE")

    if not response_bars:
        data_status: Literal[
            "fresh", "stale", "incomplete", "missing"
        ] = "missing"
    elif isinstance(gateway, StaticAlpacaHistoricalBarsGateway):
        data_status = "stale"
    else:
        data_status = "fresh" if coverage_complete else "incomplete"

    return PriceHistoryResponse(
        platform_account_id=platform_account_id,
        symbol=normalized_symbol,
        start_date=start_date,
        end_date=end_date,
        timeframe=timeframe,
        adjustment=adjustment,
        data_status=data_status,
        bars=response_bars,
        request_metadata=request_metadata,
        warnings=warnings,
    )
