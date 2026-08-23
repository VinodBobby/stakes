from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException

from app.alpaca import (
    StaticAlpacaAssetGateway,
    normalize_alpaca_symbol,
    validate_tradable_alpaca_asset,
)
from app.confidence import latest_strategy_confidence
from app.demo import is_demo_mode_enabled
from app.schemas import (
    AlpacaRequestMetadataResponse,
    AssetValidationResponse,
    CreateSingleStockStrategyRequest,
    CreateStrategyRequest,
    CreateTwoStockStrategyRequest,
    SingleStockStrategyVersionResponse,
    StrategyRuleResponse,
    StrategyVersionResponse,
    TwoStockStrategyVersionResponse,
)


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 0, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def normalize_strategy_symbol(symbol: str) -> str:
    return normalize_alpaca_symbol(symbol)


def validate_asset(
    symbol: str,
    *,
    gateway: StaticAlpacaAssetGateway | None = None,
    platform_account_id: str | None = None,
    use_configured_symbols: bool = True,
) -> AssetValidationResponse:
    if platform_account_id and use_configured_symbols:
        from app.operations import get_account_settings

        settings = get_account_settings(platform_account_id)
        configured_symbols = settings.supported_strategy_symbols
        if configured_symbols:
            if symbol in configured_symbols:
                return _configured_asset_validation(symbol)
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "ASSET_NOT_FOUND",
                    "provider": "ALPACA",
                    "provider_status_code": 404,
                    "symbol": symbol,
                    "message": (
                        f"{symbol} is not configured as a supported strategy "
                        "symbol for this account."
                    ),
                },
            )

    return validate_tradable_alpaca_asset(symbol, gateway=gateway)


def _configured_asset_validation(symbol: str) -> AssetValidationResponse:
    return AssetValidationResponse(
        provider="ALPACA",
        provider_asset_id=f"configured-{symbol.lower()}",
        symbol=symbol,
        name=symbol,
        asset_class="us_equity",
        exchange="configured",
        status="validated",
        active=True,
        tradable=True,
        fractional_tradable=True,
        marginable=True,
        shortable=True,
        easy_to_borrow=True,
        validated_at=_timestamp(),
        request_metadata=AlpacaRequestMetadataResponse(
            provider="ALPACA",
            provider_environment="paper",
            request_id=f"account-supported-symbol-{symbol.lower()}",
            endpoint=f"/account-settings/supported-strategy-symbols/{symbol}",
            requested_at=_timestamp(),
            raw_payload_stored=False,
        ),
        warnings=[],
    )


def validate_two_stock_allocations(
    stock_allocations_pct: list[float],
    target_cash_allocation_pct: float,
    cash_buffer_pct: float,
) -> None:
    if any(allocation <= 0 for allocation in stock_allocations_pct):
        raise HTTPException(
            status_code=422,
            detail="TARGET_STOCK_ALLOCATIONS_MUST_BE_POSITIVE",
        )

    total_allocation = round(
        sum(stock_allocations_pct) + target_cash_allocation_pct,
        6,
    )
    if total_allocation != 100:
        raise HTTPException(
            status_code=422,
            detail="TARGET_ALLOCATIONS_MUST_SUM_TO_100",
        )

    if target_cash_allocation_pct < cash_buffer_pct:
        raise HTTPException(
            status_code=422,
            detail="TARGET_CASH_ALLOCATION_BELOW_BUFFER_POLICY",
        )


def validate_strategy_assets(
    platform_account_id: str,
    symbols: list[str],
) -> list[AssetValidationResponse]:
    return [
        validate_asset(
            normalize_strategy_symbol(symbol),
            platform_account_id=platform_account_id,
        )
        for symbol in symbols
    ]


def build_single_stock_strategy_version(
    platform_account_id: str,
    request: CreateSingleStockStrategyRequest,
    *,
    asset_gateway: StaticAlpacaAssetGateway | None = None,
    use_configured_symbols: bool = True,
    lifecycle: Literal[
        "draft",
        "review",
        "approved",
        "pilot",
        "active",
        "paused",
        "retired",
    ] = "draft",
) -> SingleStockStrategyVersionResponse:
    symbol = normalize_strategy_symbol(request.symbol)
    if request.max_stock_allocation_pct > 100 - request.cash_buffer_pct:
        raise HTTPException(
            status_code=422,
            detail="MAX_STOCK_ALLOCATION_EXCEEDS_CASH_BUFFER_POLICY",
        )

    source = "AI_GENERATED" if request.ai_generated else "MANUAL"
    strategy_id = f"strat-{symbol.lower()}-cash"
    strategy_version_id = f"{strategy_id}-v1"

    return SingleStockStrategyVersionResponse(
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        platform_account_id=platform_account_id,
        name=request.name.strip(),
        version="v1",
        strategy_type="single_stock_vs_cash",
        lifecycle=lifecycle,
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
        asset_validation=validate_asset(
            symbol,
            gateway=asset_gateway,
            platform_account_id=platform_account_id,
            use_configured_symbols=use_configured_symbols,
        ),
        latest_confidence=latest_strategy_confidence(
            platform_account_id=platform_account_id,
            strategy_id=strategy_id,
            strategy_version_id=strategy_version_id,
            source=source,
        ),
        version_immutable=True,
        created_at=_timestamp(),
    )


def build_two_stock_strategy_version(
    platform_account_id: str,
    request: CreateTwoStockStrategyRequest,
    *,
    asset_gateway: StaticAlpacaAssetGateway | None = None,
    use_configured_symbols: bool = True,
    lifecycle: Literal[
        "draft",
        "review",
        "approved",
        "pilot",
        "active",
        "paused",
        "retired",
    ] = "draft",
) -> TwoStockStrategyVersionResponse:
    symbols = [normalize_strategy_symbol(symbol) for symbol in request.symbols]
    if symbols[0] == symbols[1]:
        raise HTTPException(
            status_code=422,
            detail="TWO_DISTINCT_SUPPORTED_SYMBOLS_REQUIRED",
        )

    validate_two_stock_allocations(
        request.target_stock_allocations_pct,
        request.target_cash_allocation_pct,
        request.cash_buffer_pct,
    )

    source = "AI_GENERATED" if request.ai_generated else "MANUAL"
    strategy_id = f"strat-{symbols[0].lower()}-{symbols[1].lower()}-cash"
    strategy_version_id = f"{strategy_id}-v1"

    return TwoStockStrategyVersionResponse(
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        platform_account_id=platform_account_id,
        name=request.name.strip(),
        version="v1",
        strategy_type="two_stock_relative_strength_vs_cash",
        lifecycle=lifecycle,
        source=source,
        universe_symbols=[symbols[0], symbols[1], "CASH"],
        cash_buffer_pct=request.cash_buffer_pct,
        target_stock_allocations_pct=[
            round(request.target_stock_allocations_pct[0], 2),
            round(request.target_stock_allocations_pct[1], 2),
        ],
        target_cash_allocation_pct=round(request.target_cash_allocation_pct, 2),
        switch_rule=StrategyRuleResponse(
            rule_type="relative_strength_switch",
            condition="primary_relative_strength_above_secondary",
            lookback_days=request.relative_strength_lookback_days,
        ),
        cash_defense_rule=StrategyRuleResponse(
            rule_type="cash_defense",
            condition="cash_defense_price_below_moving_average",
            moving_average_days=request.cash_defense_moving_average_days,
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
            "MAX_TWO_STOCKS_PLUS_CASH",
            "CASH_BUFFER_REQUIRED",
        ],
        asset_validations=[
            validate_asset(
                symbols[0],
                gateway=asset_gateway,
                platform_account_id=platform_account_id,
                use_configured_symbols=use_configured_symbols,
            ),
            validate_asset(
                symbols[1],
                gateway=asset_gateway,
                platform_account_id=platform_account_id,
                use_configured_symbols=use_configured_symbols,
            ),
        ],
        latest_confidence=latest_strategy_confidence(
            platform_account_id=platform_account_id,
            strategy_id=strategy_id,
            strategy_version_id=strategy_version_id,
            source=source,
        ),
        version_immutable=True,
        created_at=_timestamp(),
    )


def build_strategy_version(
    platform_account_id: str,
    request: CreateStrategyRequest,
) -> StrategyVersionResponse:
    if isinstance(request, CreateTwoStockStrategyRequest):
        version = build_two_stock_strategy_version(platform_account_id, request)
    else:
        version = build_single_stock_strategy_version(platform_account_id, request)
    slug = re.sub(r"[^a-z0-9]+", "-", request.name.lower()).strip("-")[:40]
    strategy_id = f"{version.strategy_id}-{slug or 'strategy'}"
    strategy_version_id = f"{strategy_id}-v1"
    return version.model_copy(
        update={
            "strategy_id": strategy_id,
            "strategy_version_id": strategy_version_id,
            "latest_confidence": version.latest_confidence.model_copy(
                update={
                    "strategy_id": strategy_id,
                    "strategy_version_id": strategy_version_id,
                    "confidence_id": f"conf-{strategy_version_id}",
                }
            ),
        }
    )


def sample_strategy_versions(
    platform_account_id: str,
) -> list[StrategyVersionResponse]:
    if not is_demo_mode_enabled():
        return []
    asset_gateway = StaticAlpacaAssetGateway()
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
            asset_gateway=asset_gateway,
            use_configured_symbols=False,
            lifecycle="approved",
        ),
        build_two_stock_strategy_version(
            platform_account_id,
            CreateTwoStockStrategyRequest(
                name="AAPL MSFT Relative Strength",
                symbols=["AAPL", "MSFT"],
                ai_generated=False,
                cash_buffer_pct=5,
                target_stock_allocations_pct=[50, 45],
                target_cash_allocation_pct=5,
                relative_strength_lookback_days=63,
                cash_defense_moving_average_days=100,
                rebalance_drift_threshold_pct=5,
            ),
            asset_gateway=asset_gateway,
            use_configured_symbols=False,
            lifecycle="approved",
        ),
    ]
