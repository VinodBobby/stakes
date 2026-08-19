from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

MAX_STRATEGY_ALLOCATION_PCT = 10.0
MAX_STRATEGY_DRAWDOWN_PCT = 30.0


@dataclass(frozen=True)
class StrategyRiskEvaluation:
    total_equity: float
    allocation_limit_pct: float
    current_strategy_value: float
    current_allocation_pct: float
    projected_strategy_value: float
    projected_allocation_pct: float
    remaining_budget_pct: float
    remaining_budget_value: float
    drawdown_limit_pct: float
    drawdown_pct: float | None
    remaining_drawdown_budget_pct: float | None
    reason_codes: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.reason_codes


def effective_strategy_allocation_limit_pct(policy_limit_pct: float) -> float:
    """Return the effective allocation limit without allowing policy drift."""
    return min(float(policy_limit_pct), MAX_STRATEGY_ALLOCATION_PCT)


def effective_strategy_drawdown_limit_pct(policy_limit_pct: float) -> float:
    """Return the effective drawdown limit without allowing policy drift."""
    return min(float(policy_limit_pct), MAX_STRATEGY_DRAWDOWN_PCT)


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


def evaluate_strategy_limits(
    *,
    total_equity: float,
    current_strategy_value: float,
    proposed_strategy_value: float,
    policy_max_allocation_pct: float = MAX_STRATEGY_ALLOCATION_PCT,
    policy_max_drawdown_pct: float = MAX_STRATEGY_DRAWDOWN_PCT,
    drawdown_pct: float | None = None,
) -> StrategyRiskEvaluation:
    if not math.isfinite(total_equity) or total_equity <= 0:
        raise ValueError("total_equity must be finite and positive")
    if not math.isfinite(current_strategy_value) or current_strategy_value < 0:
        raise ValueError("current_strategy_value must be finite and non-negative")
    if not math.isfinite(proposed_strategy_value) or proposed_strategy_value < 0:
        raise ValueError("proposed_strategy_value must be finite and non-negative")
    if drawdown_pct is not None and (
        not math.isfinite(drawdown_pct) or drawdown_pct < 0
    ):
        raise ValueError("drawdown_pct must be finite and non-negative")

    allocation_limit_pct = effective_strategy_allocation_limit_pct(
        policy_max_allocation_pct
    )
    drawdown_limit_pct = effective_strategy_drawdown_limit_pct(
        policy_max_drawdown_pct
    )
    current_allocation_pct = _allocation_pct(current_strategy_value, total_equity)
    projected_allocation_pct = _allocation_pct(proposed_strategy_value, total_equity)
    remaining_budget_pct = round(
        max(0.0, allocation_limit_pct - current_allocation_pct),
        2,
    )
    remaining_budget_value = round(
        max(0.0, total_equity * remaining_budget_pct / 100),
        2,
    )
    remaining_drawdown_budget_pct = (
        round(max(0.0, drawdown_limit_pct - drawdown_pct), 2)
        if drawdown_pct is not None
        else None
    )

    reason_codes: list[str] = []
    if projected_allocation_pct > allocation_limit_pct:
        reason_codes.append("STRATEGY_ALLOCATION_LIMIT_EXCEEDED")
    if drawdown_pct is not None and drawdown_pct > drawdown_limit_pct:
        reason_codes.append("STRATEGY_DRAWDOWN_LIMIT_EXCEEDED")

    return StrategyRiskEvaluation(
        total_equity=round(total_equity, 2),
        allocation_limit_pct=allocation_limit_pct,
        current_strategy_value=round(current_strategy_value, 2),
        current_allocation_pct=current_allocation_pct,
        projected_strategy_value=round(proposed_strategy_value, 2),
        projected_allocation_pct=projected_allocation_pct,
        remaining_budget_pct=remaining_budget_pct,
        remaining_budget_value=remaining_budget_value,
        drawdown_limit_pct=drawdown_limit_pct,
        drawdown_pct=(round(drawdown_pct, 2) if drawdown_pct is not None else None),
        remaining_drawdown_budget_pct=remaining_drawdown_budget_pct,
        reason_codes=tuple(reason_codes),
    )


def _allocation_pct(value: float, total_equity: float) -> float:
    if total_equity <= 0:
        return 0.0
    return round(value / total_equity * 100, 2)
