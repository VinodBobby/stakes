from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException

from app.portfolio import get_current_portfolio
from app.schemas import (
    DecisionAllocationResponse,
    DecisionResponse,
    PortfolioSnapshotResponse,
    SingleStockDecisionResponse,
    SingleStockStrategyVersionResponse,
    TwoStockDecisionResponse,
    TwoStockStrategyVersionResponse,
)


@dataclass(frozen=True)
class SingleStockDecisionSignal:
    price_above_entry_moving_average: bool = True
    price_below_exit_moving_average: bool = False
    risk_checks_passed: bool = True


@dataclass(frozen=True)
class TwoStockDecisionSignal:
    primary_relative_strength_above_secondary: bool = True
    cash_defense_active: bool = False
    risk_checks_passed: bool = True


def _policy_exit_signal_enabled(
    policy_exit_plan: list[str],
    *,
    two_stock: bool,
) -> bool:
    if not policy_exit_plan:
        return True
    plan_text = " ".join(policy_exit_plan).lower()
    if two_stock:
        return "cash_defense" in plan_text or "price_below" in plan_text
    return "moving_average" in plan_text or "price_below" in plan_text


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 5, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _holding_allocation_pct(
    portfolio: PortfolioSnapshotResponse,
    symbol: str,
) -> float:
    for holding in portfolio.holdings:
        if holding.symbol == symbol:
            return holding.allocation_pct
    return 0


def _risk_reason_codes(
    portfolio: PortfolioSnapshotResponse,
    signal: SingleStockDecisionSignal,
) -> list[str]:
    reason_codes: list[str] = []
    if portfolio.freshness_status != "fresh":
        reason_codes.append("PORTFOLIO_DATA_NOT_FRESH")
    if portfolio.reconciliation_status != "reconciled":
        reason_codes.append("PORTFOLIO_UNRECONCILED")
    if portfolio.sync_status != "succeeded":
        reason_codes.append("PORTFOLIO_SYNC_NOT_COMPLETE")
    if any(holding.data_status != "fresh" for holding in portfolio.holdings):
        reason_codes.append("HOLDING_DATA_NOT_FRESH")
    if not signal.risk_checks_passed:
        reason_codes.append("RISK_CHECK_FAILED")
    return reason_codes


def build_single_stock_decision(
    *,
    platform_account_id: str,
    strategy: SingleStockStrategyVersionResponse,
    portfolio: PortfolioSnapshotResponse,
    signal: SingleStockDecisionSignal | None = None,
) -> SingleStockDecisionResponse:
    decision_signal = signal or SingleStockDecisionSignal()
    symbol = strategy.universe_symbols[0]
    current_stock_allocation_pct = _holding_allocation_pct(portfolio, symbol)
    current_cash_allocation_pct = portfolio.cash_allocation_pct
    target_stock_allocation_pct = strategy.target_stock_allocation_pct
    target_cash_allocation_pct = strategy.target_cash_allocation_pct
    drift_pct = round(target_stock_allocation_pct - current_stock_allocation_pct, 2)
    cash_drift_pct = round(target_cash_allocation_pct - current_cash_allocation_pct, 2)
    risk_reason_codes = _risk_reason_codes(portfolio, decision_signal)
    risk_check_status = "blocked" if risk_reason_codes else "passed"
    exit_signal_enabled = _policy_exit_signal_enabled(
        strategy.policy_exit_plan,
        two_stock=False,
    )

    if risk_reason_codes:
        action = "PAUSE"
        reason_codes = ["DECISION_BLOCKED", *risk_reason_codes]
        order_intent_allowed = False
    elif current_stock_allocation_pct <= 0:
        order_intent_allowed = decision_signal.price_above_entry_moving_average
        if order_intent_allowed:
            action = "BUY"
            reason_codes = [
                "NO_CURRENT_STOCK_POSITION",
                "ENTRY_SIGNAL_ACTIVE",
                "TARGET_STOCK_ALLOCATION_ABOVE_CURRENT",
            ]
        else:
            action = "HOLD_CASH"
            reason_codes = ["NO_CURRENT_STOCK_POSITION", "ENTRY_SIGNAL_INACTIVE"]
    elif decision_signal.price_below_exit_moving_average and exit_signal_enabled:
        action = "SELL"
        order_intent_allowed = True
        reason_codes = ["EXIT_SIGNAL_ACTIVE", "MOVE_STOCK_TO_CASH"]
    elif abs(drift_pct) >= (strategy.rebalance_rule.drift_threshold_pct or 5):
        action = "REBALANCE"
        order_intent_allowed = True
        reason_codes = ["ALLOCATION_DRIFT_EXCEEDS_THRESHOLD"]
    else:
        action = "HOLD_STOCK"
        order_intent_allowed = False
        reason_codes = [
            "POSITION_HELD",
            "POLICY_EXIT_PLAN_NOT_ACTIVE"
            if decision_signal.price_below_exit_moving_average
            and not exit_signal_enabled
            else "NO_EXIT_SIGNAL",
            "DRIFT_WITHIN_THRESHOLD",
        ]

    return SingleStockDecisionResponse(
        decision_id=f"dec-{strategy.strategy_version_id}",
        platform_account_id=platform_account_id,
        strategy_id=strategy.strategy_id,
        strategy_version_id=strategy.strategy_version_id,
        strategy_type="single_stock_vs_cash",
        action=action,  # type: ignore[arg-type]
        current_stock_allocation_pct=current_stock_allocation_pct,
        target_stock_allocation_pct=target_stock_allocation_pct,
        current_cash_allocation_pct=current_cash_allocation_pct,
        target_cash_allocation_pct=target_cash_allocation_pct,
        drift_pct=drift_pct,
        allocation_drift=[
            DecisionAllocationResponse(
                symbol=symbol,
                current_allocation_pct=current_stock_allocation_pct,
                target_allocation_pct=target_stock_allocation_pct,
                drift_pct=drift_pct,
            ),
            DecisionAllocationResponse(
                symbol="CASH",
                current_allocation_pct=current_cash_allocation_pct,
                target_allocation_pct=target_cash_allocation_pct,
                drift_pct=cash_drift_pct,
            ),
        ],
        data_freshness_status=portfolio.freshness_status,
        risk_check_status=risk_check_status,  # type: ignore[arg-type]
        order_intent_allowed=order_intent_allowed,
        reason_codes=reason_codes,
        risk_reason_codes=risk_reason_codes,
        confidence_snapshot=strategy.latest_confidence,
        evaluated_at=_timestamp(),
    )


def build_two_stock_decision(
    *,
    platform_account_id: str,
    strategy: TwoStockStrategyVersionResponse,
    portfolio: PortfolioSnapshotResponse,
    signal: TwoStockDecisionSignal | None = None,
) -> TwoStockDecisionResponse:
    decision_signal = signal or TwoStockDecisionSignal()
    primary_symbol, secondary_symbol = strategy.universe_symbols[:2]
    primary_target_allocation_pct, secondary_target_allocation_pct = (
        strategy.target_stock_allocations_pct
    )
    current_primary_allocation_pct = _holding_allocation_pct(
        portfolio,
        primary_symbol,
    )
    current_secondary_allocation_pct = _holding_allocation_pct(
        portfolio,
        secondary_symbol,
    )
    current_cash_allocation_pct = portfolio.cash_allocation_pct
    target_stock_allocation_pct = round(
        primary_target_allocation_pct + secondary_target_allocation_pct,
        2,
    )
    current_stock_allocation_pct = round(
        current_primary_allocation_pct + current_secondary_allocation_pct,
        2,
    )
    primary_drift_pct = round(
        primary_target_allocation_pct - current_primary_allocation_pct,
        2,
    )
    secondary_drift_pct = round(
        secondary_target_allocation_pct - current_secondary_allocation_pct,
        2,
    )
    drift_pct = round(target_stock_allocation_pct - current_stock_allocation_pct, 2)
    cash_drift_pct = round(
        strategy.target_cash_allocation_pct - current_cash_allocation_pct,
        2,
    )
    risk_reason_codes = _risk_reason_codes(
        portfolio,
        SingleStockDecisionSignal(risk_checks_passed=decision_signal.risk_checks_passed),
    )
    risk_check_status = "blocked" if risk_reason_codes else "passed"
    cash_defense_signal_enabled = _policy_exit_signal_enabled(
        strategy.policy_exit_plan,
        two_stock=True,
    )

    if risk_reason_codes:
        action = "PAUSE"
        reason_codes = ["DECISION_BLOCKED", *risk_reason_codes]
    elif decision_signal.cash_defense_active and cash_defense_signal_enabled:
        action = "HOLD_CASH"
        reason_codes = ["CASH_DEFENSE_ACTIVE"]
    elif (
        abs(primary_drift_pct) >= (strategy.rebalance_rule.drift_threshold_pct or 5)
        or abs(secondary_drift_pct)
        >= (strategy.rebalance_rule.drift_threshold_pct or 5)
    ):
        action = "REBALANCE"
        reason_codes = [
            "ALLOCATION_DRIFT_EXCEEDS_THRESHOLD",
            "MULTI_STOCK_ORDER_PREVIEW_REQUIRED",
        ]
    else:
        action = "HOLD_STOCK"
        reason_codes = [
            "POLICY_EXIT_PLAN_NOT_ACTIVE"
            if decision_signal.cash_defense_active and not cash_defense_signal_enabled
            else (
                "RELATIVE_STRENGTH_SIGNAL_ACTIVE"
                if decision_signal.primary_relative_strength_above_secondary
                else "SECONDARY_RELATIVE_STRENGTH_ACTIVE"
            ),
            "DRIFT_WITHIN_THRESHOLD",
        ]

    return TwoStockDecisionResponse(
        decision_id=f"dec-{strategy.strategy_version_id}",
        platform_account_id=platform_account_id,
        strategy_id=strategy.strategy_id,
        strategy_version_id=strategy.strategy_version_id,
        strategy_type="two_stock_relative_strength_vs_cash",
        action=action,  # type: ignore[arg-type]
        current_stock_allocation_pct=current_stock_allocation_pct,
        target_stock_allocation_pct=target_stock_allocation_pct,
        current_cash_allocation_pct=current_cash_allocation_pct,
        target_cash_allocation_pct=strategy.target_cash_allocation_pct,
        drift_pct=drift_pct,
        primary_symbol=primary_symbol,
        primary_current_allocation_pct=current_primary_allocation_pct,
        primary_target_allocation_pct=primary_target_allocation_pct,
        primary_drift_pct=primary_drift_pct,
        secondary_symbol=secondary_symbol,
        secondary_current_allocation_pct=current_secondary_allocation_pct,
        secondary_target_allocation_pct=secondary_target_allocation_pct,
        secondary_drift_pct=secondary_drift_pct,
        allocation_drift=[
            DecisionAllocationResponse(
                symbol=primary_symbol,
                current_allocation_pct=current_primary_allocation_pct,
                target_allocation_pct=primary_target_allocation_pct,
                drift_pct=primary_drift_pct,
            ),
            DecisionAllocationResponse(
                symbol=secondary_symbol,
                current_allocation_pct=current_secondary_allocation_pct,
                target_allocation_pct=secondary_target_allocation_pct,
                drift_pct=secondary_drift_pct,
            ),
            DecisionAllocationResponse(
                symbol="CASH",
                current_allocation_pct=current_cash_allocation_pct,
                target_allocation_pct=strategy.target_cash_allocation_pct,
                drift_pct=cash_drift_pct,
            ),
        ],
        data_freshness_status=portfolio.freshness_status,
        risk_check_status=risk_check_status,  # type: ignore[arg-type]
        order_intent_allowed=False,
        reason_codes=reason_codes,
        risk_reason_codes=risk_reason_codes,
        confidence_snapshot=strategy.latest_confidence,
        evaluated_at=_timestamp(),
    )


def sample_single_stock_decision(
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: str | None = None,
) -> SingleStockDecisionResponse:
    from app.strategy_lifecycle import (
        ensure_strategy_can_execute,
        strategy_for_execution,
    )

    policy = ensure_strategy_can_execute(platform_account_id, strategy_id)
    strategy = strategy_for_execution(policy)
    if strategy.strategy_type != "single_stock_vs_cash":
        raise HTTPException(status_code=422, detail="SINGLE_STOCK_STRATEGY_REQUIRED")

    return build_single_stock_decision(
        platform_account_id=platform_account_id,
        strategy=strategy,
        portfolio=get_current_portfolio(
            platform_account_id,
            connected_financial_account_id,
        ),
    )


def sample_strategy_decision(
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: str | None = None,
) -> DecisionResponse:
    from app.strategy_lifecycle import (
        ensure_strategy_can_execute,
        strategy_for_execution,
    )

    strategy = strategy_for_execution(
        ensure_strategy_can_execute(platform_account_id, strategy_id)
    )

    portfolio = get_current_portfolio(
        platform_account_id,
        connected_financial_account_id,
    )
    if strategy.strategy_type == "single_stock_vs_cash":
        return build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
        )
    return build_two_stock_decision(
        platform_account_id=platform_account_id,
        strategy=strategy,
        portfolio=portfolio,
    )
