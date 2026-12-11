from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from stakes_execution_policy import (
    ExecutionPolicyContext,
    ExecutionPolicyDecision,
    evaluate_execution_policy,
)

from app.audit_events import AuditEventRepository, record_audit_event
from app.decisions import build_single_stock_decision, single_stock_decision_signal
from app.demo import is_demo_mode_enabled
from app.identity import get_platform_account
from app.kill_switch import kill_switch_reason_codes
from app.portfolio import (
    get_current_portfolio,
    list_portfolio_snapshots,
    paper_trading_connected_account_id,
)
from app.risk import evaluate_strategy_limits, live_strategy_drawdown_pct
from app.schemas import (
    OrderPreviewAllocationResponse,
    OrderPreviewGateResponse,
    PaperOrderPreviewResponse,
    PortfolioSnapshotResponse,
    SingleStockDecisionResponse,
    SingleStockStrategyVersionResponse,
    StrategyPolicyResponse,
)
from app.strategies import sample_strategy_versions
from app.strategy_lifecycle import (
    ensure_current_strategy_can_execute,
    strategy_for_execution,
)


MIN_PREVIEW_CONFIDENCE_SCORE = 40


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 30, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def evaluate_order_preview_precondition_policy(
    platform_account_id: str,
    *,
    connected_financial_account_id: str | None,
    reason_code: str,
) -> ExecutionPolicyDecision:
    """Build fail-closed policy evidence when preview setup is rejected."""

    try:
        account = get_platform_account(platform_account_id)
    except Exception:
        account = None
    try:
        portfolio = get_current_portfolio(
            platform_account_id,
            paper_trading_connected_account_id(
                platform_account_id,
                connected_financial_account_id,
            ),
        )
    except Exception:
        portfolio = None
    return evaluate_execution_policy(
        ExecutionPolicyContext(
            action="order_preview",
            platform_account_id=platform_account_id,
            kill_switch=getattr(account, "kill_switch", None),
            lifecycle=None,
            available_capabilities=(
                tuple(portfolio.broker_capabilities)
                if portfolio is not None
                else None
            ),
            required_capabilities=("order_submit", "paper_trading"),
            freshness_status=getattr(portfolio, "freshness_status", None),
            reconciliation_status=getattr(
                portfolio,
                "reconciliation_status",
                None,
            ),
            sync_status=getattr(portfolio, "sync_status", None),
            permission_granted=True,
            environment=getattr(portfolio, "provider_environment", None),
            risk_allowed=False,
            risk_reason_codes=(reason_code,),
            require_strategy_lifecycle=True,
            audit_context={"precondition_reason": reason_code},
        )
    )


def record_order_preview_policy_audit(
    *,
    platform_account_id: str,
    object_id: str,
    decision: ExecutionPolicyDecision,
    reason_codes: list[str],
    store: AuditEventRepository | None = None,
) -> None:
    record_audit_event(
        platform_account_id=platform_account_id,
        action="order_preview.created",
        object_type="order_preview",
        object_id=object_id,
        outcome="blocked",
        reason_codes=reason_codes,
        evidence_fingerprint=decision.audit_evidence_fingerprint,
        policy_version=decision.policy_version,
        policy_evaluated_inputs=decision.evaluated_inputs,
        policy_audit_evidence=decision.audit_evidence,
        store=store,
    )


def _holding_market_value(portfolio: PortfolioSnapshotResponse, symbol: str) -> float:
    for holding in portfolio.holdings:
        if holding.symbol == symbol:
            return holding.market_value
    return 0


def _allocation_pct(market_value: float, total_equity: float) -> float:
    if total_equity <= 0:
        return 0
    return round((market_value / total_equity) * 100, 2)


def _strategy_market_value(
    snapshots: list[PortfolioSnapshotResponse],
    symbols: set[str],
) -> float | None:
    if not snapshots or not symbols:
        return None
    total = 0.0
    for snapshot in snapshots:
        for holding in snapshot.holdings:
            if holding.holding_type != "stock" or holding.symbol.upper() not in symbols:
                continue
            if holding.market_value < 0:
                return None
            total += holding.market_value
    return round(total, 2)


def _risk_snapshots_usable(snapshots: list[PortfolioSnapshotResponse]) -> bool:
    return bool(snapshots) and all(
        snapshot.total_equity > 0
        and snapshot.freshness_status == "fresh"
        and snapshot.reconciliation_status == "reconciled"
        and snapshot.sync_status == "succeeded"
        and all(holding.data_status == "fresh" for holding in snapshot.holdings)
        for snapshot in snapshots
    )


def _apply_policy_target(
    strategy: SingleStockStrategyVersionResponse,
    policy: StrategyPolicyResponse,
    portfolio: PortfolioSnapshotResponse,
) -> SingleStockStrategyVersionResponse:
    target = policy.target
    if target.unit != "portfolio_value":
        return strategy
    if portfolio.total_equity <= 0 or (
        target.value is None
        and target.range_min is None
        and target.range_max is None
    ):
        return strategy
    target_value = target.value
    if target_value is None:
        target_value = (
            target.range_min
            if target.range_max is None
            else target.range_max
            if target.range_min is None
            else (target.range_min + target.range_max) / 2
        )
    target_allocation = min(
        max(0, round(target_value / portfolio.total_equity * 100, 2)),
        policy.position_size_by_symbol[strategy.universe_symbols[0]],
    )
    return strategy.model_copy(
        update={
            "target_stock_allocation_pct": target_allocation,
            "target_cash_allocation_pct": round(100 - target_allocation, 2),
        }
    )


def _gate(
    gate: Literal[
        "decision",
        "confidence",
        "portfolio",
        "account",
        "cash",
        "asset",
        "risk",
    ],
    reason_codes: list[str],
    informational_reason_codes: set[str] | None = None,
) -> OrderPreviewGateResponse:
    informational = informational_reason_codes or set()
    return OrderPreviewGateResponse(
        gate=gate,
        status="blocked"
        if any(reason_code not in informational for reason_code in reason_codes)
        else "passed",
        reason_codes=reason_codes,
    )


def _strategy_for(
    platform_account_id: str,
    strategy_id: str,
) -> SingleStockStrategyVersionResponse:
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
    return strategy


def build_paper_order_preview(
    *,
    platform_account_id: str,
    connected_financial_account_id: str,
    strategy: SingleStockStrategyVersionResponse,
    decision: SingleStockDecisionResponse,
    portfolio: PortfolioSnapshotResponse,
    policy: StrategyPolicyResponse | None = None,
) -> PaperOrderPreviewResponse:
    symbol = strategy.universe_symbols[0]
    current_market_value = _holding_market_value(portfolio, symbol)
    target_market_value = round(
        portfolio.total_equity * strategy.target_stock_allocation_pct / 100,
        2,
    )
    notional_delta = round(target_market_value - current_market_value, 2)

    side: Literal["buy", "sell"] | None
    if notional_delta > 0:
        side = "buy"
    elif notional_delta < 0:
        side = "sell"
    else:
        side = None

    estimated_notional = abs(notional_delta)
    estimated_cash_impact = estimated_notional if side == "buy" else -estimated_notional
    projected_cash_balance = round(portfolio.cash_balance - estimated_cash_impact, 2)
    projected_symbol_market_value = round(current_market_value + notional_delta, 2)
    projected_cash_allocation_pct = _allocation_pct(
        projected_cash_balance,
        portfolio.total_equity,
    )
    minimum_cash_balance = round(
        portfolio.total_equity * strategy.cash_buffer_pct / 100,
        2,
    )
    from app.operations import active_risk_overrides, get_risk_policy

    risk_policy = get_risk_policy(platform_account_id)
    risk_reason_codes: list[str] = []
    risk_evaluation = None
    drawdown_pct = live_strategy_drawdown_pct(
        (holding.model_dump(mode="python") for holding in portfolio.holdings),
        strategy.universe_symbols,
    )
    if portfolio.total_equity <= 0:
        risk_reason_codes.append("STRATEGY_RISK_DATA_UNAVAILABLE")
    elif drawdown_pct is None:
        risk_reason_codes.append("STRATEGY_DRAWDOWN_DATA_UNAVAILABLE")
    else:
        try:
            risk_evaluation = evaluate_strategy_limits(
                total_equity=portfolio.total_equity,
                current_strategy_value=current_market_value,
                proposed_strategy_value=projected_symbol_market_value,
                policy_max_allocation_pct=risk_policy.max_strategy_allocation_pct,
                policy_max_drawdown_pct=risk_policy.max_strategy_drawdown_pct,
                drawdown_pct=drawdown_pct,
            )
            risk_reason_codes.extend(risk_evaluation.reason_codes)
        except ValueError:
            risk_reason_codes.append("STRATEGY_RISK_DATA_UNAVAILABLE")
    active_overrides = active_risk_overrides(
        platform_account_id,
        strategy_id=strategy.strategy_id,
        connected_financial_account_id=connected_financial_account_id,
    )
    allocation_override = next(
        (
            override
            for override in active_overrides
            if override.scope in {"allocation", "both"}
        ),
        None,
    )
    drawdown_override = next(
        (
            override
            for override in active_overrides
            if override.scope in {"drawdown", "both"}
        ),
        None,
    )
    if (
        "STRATEGY_ALLOCATION_LIMIT_EXCEEDED" in risk_reason_codes
        and allocation_override
    ):
        risk_reason_codes = [
            reason_code
            for reason_code in risk_reason_codes
            if reason_code != "STRATEGY_ALLOCATION_LIMIT_EXCEEDED"
        ]
        risk_reason_codes.append("RISK_OVERRIDE_ACTIVE")
    if "STRATEGY_DRAWDOWN_LIMIT_EXCEEDED" in risk_reason_codes and drawdown_override:
        risk_reason_codes = [
            reason_code
            for reason_code in risk_reason_codes
            if reason_code != "STRATEGY_DRAWDOWN_LIMIT_EXCEEDED"
        ]
        risk_reason_codes.append("RISK_OVERRIDE_ACTIVE")

    aggregate_snapshots = list_portfolio_snapshots(
        platform_account_id,
        include_sample=False,
    )
    if not any(
        snapshot.connected_financial_account_id == connected_financial_account_id
        for snapshot in aggregate_snapshots
    ):
        if is_demo_mode_enabled():
            aggregate_snapshots = [*aggregate_snapshots, portfolio]
        else:
            aggregate_snapshots = []
    aggregate_reason_codes: list[str] = []
    aggregate_evaluation = None
    aggregate_symbols = {symbol.upper() for symbol in strategy.universe_symbols}
    if not _risk_snapshots_usable(aggregate_snapshots):
        aggregate_reason_codes.extend(
            [
                "STRATEGY_AGGREGATE_ALLOCATION_DATA_UNAVAILABLE",
                "STRATEGY_AGGREGATE_DRAWDOWN_DATA_UNAVAILABLE",
            ]
        )
    else:
        aggregate_total_equity = round(
            sum(snapshot.total_equity for snapshot in aggregate_snapshots),
            2,
        )
        aggregate_current_value = _strategy_market_value(
            aggregate_snapshots,
            aggregate_symbols,
        )
        aggregate_drawdown_pct = live_strategy_drawdown_pct(
            (
                holding.model_dump(mode="python")
                for snapshot in aggregate_snapshots
                for holding in snapshot.holdings
            ),
            aggregate_symbols,
        )
        if aggregate_current_value is None:
            aggregate_reason_codes.append(
                "STRATEGY_AGGREGATE_ALLOCATION_DATA_UNAVAILABLE"
            )
        if aggregate_drawdown_pct is None:
            aggregate_reason_codes.append(
                "STRATEGY_AGGREGATE_DRAWDOWN_DATA_UNAVAILABLE"
            )
        if not aggregate_reason_codes:
            try:
                aggregate_evaluation = evaluate_strategy_limits(
                    total_equity=aggregate_total_equity,
                    current_strategy_value=aggregate_current_value,
                    proposed_strategy_value=(
                        aggregate_current_value
                        - current_market_value
                        + projected_symbol_market_value
                    ),
                    policy_max_allocation_pct=risk_policy.max_strategy_allocation_pct,
                    policy_max_drawdown_pct=risk_policy.max_strategy_drawdown_pct,
                    drawdown_pct=aggregate_drawdown_pct,
                )
                if (
                    "STRATEGY_ALLOCATION_LIMIT_EXCEEDED"
                    in aggregate_evaluation.reason_codes
                ):
                    aggregate_reason_codes.append(
                        "STRATEGY_AGGREGATE_ALLOCATION_LIMIT_EXCEEDED"
                    )
                if (
                    "STRATEGY_DRAWDOWN_LIMIT_EXCEEDED"
                    in aggregate_evaluation.reason_codes
                ):
                    aggregate_reason_codes.append(
                        "STRATEGY_AGGREGATE_DRAWDOWN_LIMIT_EXCEEDED"
                    )
            except ValueError:
                aggregate_reason_codes.extend(
                    [
                        "STRATEGY_AGGREGATE_ALLOCATION_DATA_UNAVAILABLE",
                        "STRATEGY_AGGREGATE_DRAWDOWN_DATA_UNAVAILABLE",
                    ]
                )
    global_allocation_override = next(
        (
            override
            for override in active_overrides
            if override.connected_financial_account_id is None
            and override.scope in {"allocation", "both"}
        ),
        None,
    )
    global_drawdown_override = next(
        (
            override
            for override in active_overrides
            if override.connected_financial_account_id is None
            and override.scope in {"drawdown", "both"}
        ),
        None,
    )
    if (
        "STRATEGY_AGGREGATE_ALLOCATION_LIMIT_EXCEEDED" in aggregate_reason_codes
        and global_allocation_override
    ):
        aggregate_reason_codes.remove("STRATEGY_AGGREGATE_ALLOCATION_LIMIT_EXCEEDED")
        aggregate_reason_codes.append("RISK_OVERRIDE_ACTIVE")
    if (
        "STRATEGY_AGGREGATE_DRAWDOWN_LIMIT_EXCEEDED" in aggregate_reason_codes
        and global_drawdown_override
    ):
        aggregate_reason_codes.remove("STRATEGY_AGGREGATE_DRAWDOWN_LIMIT_EXCEEDED")
        aggregate_reason_codes.append("RISK_OVERRIDE_ACTIVE")
    for reason_code in aggregate_reason_codes:
        if reason_code not in risk_reason_codes:
            risk_reason_codes.append(reason_code)

    portfolio_is_eligible = (
        portfolio.freshness_status == "fresh"
        and portfolio.reconciliation_status == "reconciled"
        and portfolio.sync_status == "succeeded"
        and all(holding.data_status == "fresh" for holding in portfolio.holdings)
    )
    account_reason_codes = kill_switch_reason_codes(platform_account_id)
    if (
        portfolio.provider != "Alpaca"
        or portfolio.provider_environment != "paper"
        or portfolio.connected_financial_account_id != connected_financial_account_id
    ):
        account_reason_codes.append("ALPACA_PAPER_ACCOUNT_REQUIRED")

    policy_decision = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="order_preview",
            platform_account_id=platform_account_id,
            kill_switch=get_platform_account(platform_account_id).kill_switch,
            lifecycle=policy.lifecycle if policy is not None else None,
            available_capabilities=tuple(portfolio.broker_capabilities),
            required_capabilities=("order_submit", "paper_trading"),
            freshness_status=portfolio.freshness_status,
            reconciliation_status=portfolio.reconciliation_status,
            sync_status=portfolio.sync_status,
            permission_granted=True,
            environment=portfolio.provider_environment,
            risk_allowed=all(
                reason_code == "RISK_OVERRIDE_ACTIVE"
                for reason_code in risk_reason_codes
            ),
            risk_reason_codes=tuple(risk_reason_codes),
            require_strategy_lifecycle=policy is not None,
            freshness_reason_code="PORTFOLIO_STATE_NOT_ELIGIBLE",
            environment_reason_code="ALPACA_PAPER_ACCOUNT_REQUIRED",
            audit_context={
                "strategy_id": strategy.strategy_id,
                "connected_financial_account_id": connected_financial_account_id,
            },
        )
    )

    decision_reason_codes = (
        []
        if decision.order_intent_allowed and decision.risk_check_status == "passed"
        else ["DECISION_ORDER_INTENT_NOT_ALLOWED", *decision.risk_reason_codes]
    )
    for evidence in policy_decision.audit_evidence:
        if evidence.get("status") != "blocked":
            continue
        check = evidence.get("check")
        codes = [
            code
            for code in evidence.get("reason_codes", [])
            if isinstance(code, str)
        ]
        if check == "freshness":
            # The portfolio gate owns freshness and reconciliation failures.
            continue
        elif check in {"kill_switch", "environment", "permission", "capability"}:
            account_reason_codes.extend(
                code for code in codes if code not in account_reason_codes
            )
        elif check == "risk_limits":
            risk_reason_codes.extend(
                code for code in codes if code not in risk_reason_codes
            )
        elif check == "lifecycle":
            decision_reason_codes.extend(
                code for code in codes if code not in decision_reason_codes
            )

    gates = [
        _gate(
            "decision",
            decision_reason_codes,
        ),
        _gate(
            "confidence",
            []
            if (
                decision.confidence_snapshot is not None
                and decision.confidence_snapshot.score >= MIN_PREVIEW_CONFIDENCE_SCORE
            )
            else [
                "INVESTMENT_CONFIDENCE_UNAVAILABLE"
                if decision.confidence_snapshot is None
                else "CONFIDENCE_BELOW_PREVIEW_THRESHOLD"
            ],
        ),
        _gate(
            "portfolio",
            []
            if portfolio_is_eligible and policy_decision.failed_check != "freshness"
            else [
                "PORTFOLIO_STATE_NOT_ELIGIBLE",
                *(
                    code
                    for evidence in policy_decision.audit_evidence
                    if evidence.get("check") == "freshness"
                    and evidence.get("status") == "blocked"
                    for code in evidence.get("reason_codes", [])
                    if isinstance(code, str)
                ),
            ],
        ),
        _gate(
            "account",
            account_reason_codes,
        ),
        _gate(
            "cash",
            []
            if side != "buy" or projected_cash_balance >= minimum_cash_balance
            else ["INSUFFICIENT_CASH_AFTER_BUFFER"],
        ),
        _gate(
            "asset",
            []
            if strategy.asset_validation.status == "validated"
            and strategy.asset_validation.tradable
            else ["ASSET_VALIDATION_BLOCKED"],
        ),
        _gate(
            "risk",
            risk_reason_codes,
            informational_reason_codes={"RISK_OVERRIDE_ACTIVE"},
        ),
    ]
    rejection_reasons = [
        reason_code
        for gate in gates
        if gate.status == "blocked"
        for reason_code in gate.reason_codes
    ]

    if side is None and not rejection_reasons:
        rejection_reasons.append("NO_ORDER_NEEDED")

    return PaperOrderPreviewResponse(
        preview_id=(
            f"op-{decision.decision_id}"
            if policy is None or policy.policy_version == 1
            else f"op-{decision.decision_id}-p{policy.policy_version}"
        ),
        platform_account_id=platform_account_id,
        strategy_id=strategy.strategy_id,
        strategy_version_id=strategy.strategy_version_id,
        strategy_policy_version=policy.policy_version if policy else None,
        policy_target=policy.target if policy else None,
        policy_exit_plan=policy.exit_plan if policy else [],
        decision_id=decision.decision_id,
        confidence_id=(
            decision.confidence_snapshot.confidence_id
            if decision.confidence_snapshot is not None
            else None
        ),
        connected_financial_account_id=connected_financial_account_id,
        symbol=symbol,
        side=side,
        status="rejected" if rejection_reasons else "approved",
        estimated_notional=round(estimated_notional, 2),
        estimated_cash_impact=round(estimated_cash_impact, 2),
        projected_cash_balance=projected_cash_balance,
        projected_cash_allocation_pct=projected_cash_allocation_pct,
        projected_allocation=OrderPreviewAllocationResponse(
            symbol=symbol,
            current_allocation_pct=decision.current_stock_allocation_pct,
            projected_allocation_pct=_allocation_pct(
                projected_symbol_market_value,
                portfolio.total_equity,
            ),
            target_allocation_pct=decision.target_stock_allocation_pct,
        ),
        gates=gates,
        rejection_reasons=rejection_reasons,
        policy_version=policy_decision.policy_version,
        policy_evaluated_inputs=dict(policy_decision.evaluated_inputs),
        policy_audit_evidence=[
            dict(item) for item in policy_decision.audit_evidence
        ],
        policy_evidence_fingerprint=policy_decision.audit_evidence_fingerprint,
        submitted=False,
        created_at=_timestamp(),
    )


def sample_paper_order_preview(
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: str | None = None,
) -> PaperOrderPreviewResponse:
    policy = ensure_current_strategy_can_execute(platform_account_id, strategy_id)
    strategy = strategy_for_execution(policy)
    if strategy.strategy_type != "single_stock_vs_cash":
        raise HTTPException(status_code=422, detail="SINGLE_STOCK_STRATEGY_REQUIRED")
    portfolio = get_current_portfolio(
        platform_account_id,
        paper_trading_connected_account_id(
            platform_account_id,
            connected_financial_account_id,
        ),
    )
    strategy = _apply_policy_target(strategy, policy, portfolio)
    decision = build_single_stock_decision(
        platform_account_id=platform_account_id,
        strategy=strategy,
        portfolio=portfolio,
        signal=single_stock_decision_signal(strategy),
    )
    return build_paper_order_preview(
        platform_account_id=platform_account_id,
        connected_financial_account_id=portfolio.connected_financial_account_id,
        strategy=strategy,
        decision=decision,
        portfolio=portfolio,
        policy=policy,
    )
