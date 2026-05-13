from __future__ import annotations

import re
from datetime import UTC, datetime

from fastapi import HTTPException

from app.schemas import (
    AssetValidationResponse,
    CreateSingleStockStrategyRequest,
    SingleStockStrategyVersionResponse,
    StrategyRuleResponse,
)

SUPPORTED_US_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 0, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def normalize_strategy_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not SUPPORTED_US_SYMBOL_PATTERN.fullmatch(normalized) or normalized == "CASH":
        raise HTTPException(
            status_code=422,
            detail="SUPPORTED_US_EQUITY_OR_ETF_SYMBOL_REQUIRED",
        )
    return normalized


def validate_asset(symbol: str) -> AssetValidationResponse:
    return AssetValidationResponse(
        provider="ALPACA",
        symbol=symbol,
        asset_class="us_equity",
        status="validated",
        active=True,
        tradable=True,
        fractional_tradable=True,
        validated_at=_timestamp(),
        warnings=[],
    )


def build_single_stock_strategy_version(
    platform_account_id: str,
    request: CreateSingleStockStrategyRequest,
) -> SingleStockStrategyVersionResponse:
    symbol = normalize_strategy_symbol(request.symbol)
    if request.max_stock_allocation_pct > 100 - request.cash_buffer_pct:
        raise HTTPException(
            status_code=422,
            detail="MAX_STOCK_ALLOCATION_EXCEEDS_CASH_BUFFER_POLICY",
        )

    source = "AI_GENERATED" if request.ai_generated else "MANUAL"
    strategy_id = f"strat-{symbol.lower()}-cash"

    return SingleStockStrategyVersionResponse(
        strategy_id=strategy_id,
        strategy_version_id=f"{strategy_id}-v1",
        platform_account_id=platform_account_id,
        name=request.name.strip(),
        version="v1",
        strategy_type="single_stock_vs_cash",
        lifecycle="validated",
        source=source,
        universe_symbols=[symbol, "CASH"],
        cash_buffer_pct=request.cash_buffer_pct,
        max_stock_allocation_pct=request.max_stock_allocation_pct,
        target_stock_allocation_pct=request.max_stock_allocation_pct,
        target_cash_allocation_pct=round(100 - request.max_stock_allocation_pct, 2),
        entry_rule=StrategyRuleResponse(
            rule_type="trend_following",
            condition="price_above_moving_average",
            moving_average_days=request.entry_moving_average_days,
        ),
        exit_rule=StrategyRuleResponse(
            rule_type="trend_following_exit",
            condition="price_below_moving_average",
            moving_average_days=request.exit_moving_average_days,
        ),
        rebalance_rule=StrategyRuleResponse(
            rule_type="rebalance",
            condition="allocation_drift_exceeds_threshold",
            drift_threshold_pct=request.rebalance_drift_threshold_pct,
        ),
        risk_rules=[
            "NO_MARGIN",
            "NO_SHORTING",
            "US_EQUITIES_AND_ETFS_ONLY",
            "CASH_BUFFER_REQUIRED",
        ],
        asset_validation=validate_asset(symbol),
        version_immutable=True,
        created_at=_timestamp(),
    )


def sample_single_stock_strategies(
    platform_account_id: str,
) -> list[SingleStockStrategyVersionResponse]:
    return [
        build_single_stock_strategy_version(
            platform_account_id,
            CreateSingleStockStrategyRequest(
                name="AAPL vs Cash Momentum",
                symbol="AAPL",
                ai_generated=True,
                cash_buffer_pct=5,
                max_stock_allocation_pct=95,
                entry_moving_average_days=50,
                exit_moving_average_days=50,
                rebalance_drift_threshold_pct=5,
            ),
        )
    ]
