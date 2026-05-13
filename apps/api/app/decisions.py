from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException

from app.portfolio import sample_current_portfolio
from app.schemas import (
    DecisionAllocationResponse,
    DecisionConfidenceSnapshotResponse,
    PortfolioSnapshotResponse,
    SingleStockDecisionResponse,
    SingleStockStrategyVersionResponse,
)
from app.strategies import sample_strategy_versions


@dataclass(frozen=True)
class SingleStockDecisionSignal:
    price_above_entry_moving_average: bool = True
    price_below_exit_moving_average: bool = False
    risk_checks_passed: bool = True
    confidence_score: int | None = None


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 5, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _confidence_label(score: int) -> str:
    if score >= 85:
        return "VERY_HIGH"
    if score >= 70:
        return "HIGH"
    if score >= 40:
        return "MEDIUM"
    return "LOW"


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
    if any(holding.data_status != "fresh" for holding in portfolio.holdings):
        reason_codes.append("HOLDING_DATA_NOT_FRESH")
    if not signal.risk_checks_passed:
        reason_codes.append("RISK_CHECK_FAILED")
    return reason_codes


def _confidence_snapshot(
    strategy: SingleStockStrategyVersionResponse,
    signal: SingleStockDecisionSignal,
) -> DecisionConfidenceSnapshotResponse:
    score = signal.confidence_score
    if score is None:
        score = 45 if strategy.source == "AI_GENERATED" else 55

    reason_codes = ["STRATEGY_RULES_VALIDATED", "BACKTEST_EVIDENCE_PENDING"]
    if strategy.source == "AI_GENERATED":
        reason_codes.append("AI_INITIAL_ESTIMATE")

    return DecisionConfidenceSnapshotResponse(
        score=score,
        label=_confidence_label(score),  # type: ignore[arg-type]
        status=strategy.lifecycle,  # type: ignore[arg-type]
        source="AI_INITIAL"
        if strategy.source == "AI_GENERATED"
        else "SYSTEM_VALIDATION",
        reason_codes=reason_codes,
    )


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
    elif decision_signal.price_below_exit_moving_average:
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
        reason_codes = ["POSITION_HELD", "NO_EXIT_SIGNAL", "DRIFT_WITHIN_THRESHOLD"]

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
        confidence_snapshot=_confidence_snapshot(strategy, decision_signal),
        evaluated_at=_timestamp(),
    )


def sample_single_stock_decision(
    platform_account_id: str,
    strategy_id: str,
) -> SingleStockDecisionResponse:
    strategy = next(
        (
            strategy
            for strategy in sample_strategy_versions(platform_account_id)
            if strategy.strategy_id == strategy_id
        ),
        None,
    )
    if strategy is None:
        raise HTTPException(status_code=404, detail="STRATEGY_NOT_FOUND")
    if strategy.strategy_type != "single_stock_vs_cash":
        raise HTTPException(status_code=422, detail="SINGLE_STOCK_STRATEGY_REQUIRED")

    return build_single_stock_decision(
        platform_account_id=platform_account_id,
        strategy=strategy,
        portfolio=sample_current_portfolio(platform_account_id),
    )
