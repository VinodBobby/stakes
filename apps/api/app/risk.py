from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping

from stakes_market_signals.strategy_limits import (
    MAX_STRATEGY_ALLOCATION_PCT,
    MAX_STRATEGY_DRAWDOWN_PCT,
    StrategyRiskEvaluation,
    effective_strategy_allocation_limit_pct,
    effective_strategy_drawdown_limit_pct,
    evaluate_strategy_limits,
)

__all__ = [
    "MAX_STRATEGY_ALLOCATION_PCT",
    "MAX_STRATEGY_DRAWDOWN_PCT",
    "StrategyRiskEvaluation",
    "effective_strategy_allocation_limit_pct",
    "effective_strategy_drawdown_limit_pct",
    "evaluate_strategy_limits",
    "live_strategy_drawdown_pct",
]


def live_strategy_drawdown_pct(
    holdings: Iterable[Mapping[str, object]],
    strategy_symbols: Collection[str],
) -> float | None:
    """Calculate current mark-to-market loss from the live portfolio snapshot."""
    symbols = {symbol.upper() for symbol in strategy_symbols}
    cost_basis = 0.0
    market_value = 0.0
    matched_holding = False
    for holding in holdings:
        symbol = holding.get("symbol")
        holding_type = holding.get("holding_type", "stock")
        if (
            not isinstance(symbol, str)
            or holding_type != "stock"
            or symbol.upper() not in symbols
        ):
            continue
        matched_holding = True
        quantity = holding.get("quantity")
        average_entry_price = holding.get("average_entry_price")
        current_market_value = holding.get("market_value")
        if (
            isinstance(quantity, bool)
            or not isinstance(quantity, int | float)
            or not math.isfinite(float(quantity))
            or quantity <= 0
            or isinstance(average_entry_price, bool)
            or not isinstance(average_entry_price, int | float)
            or not math.isfinite(float(average_entry_price))
            or average_entry_price <= 0
            or isinstance(current_market_value, bool)
            or not isinstance(current_market_value, int | float)
            or not math.isfinite(float(current_market_value))
            or current_market_value < 0
        ):
            return None
        cost_basis += float(quantity) * float(average_entry_price)
        market_value += float(current_market_value)
    if not matched_holding:
        return 0.0
    if cost_basis <= 0:
        return None
    return round(max(0.0, (cost_basis - market_value) / cost_basis * 100), 2)
