"""Request defaults, risk policy, account inputs, and the verified trade-call job.

The API's trade-call enqueue and the worker's market-scan fan-out both build
their jobs here, so a scan finalist is evaluated exactly like a trade call
requested through the API.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from stakes_market_signals.strategy_limits import (
    MAX_STRATEGY_ALLOCATION_PCT,
    MAX_STRATEGY_DRAWDOWN_PCT,
    effective_strategy_allocation_limit_pct,
    effective_strategy_drawdown_limit_pct,
    evaluate_strategy_limits,
)
from stakes_market_signals.trade_call import AccountInputs

TRADE_CALL_JOB_KIND = "verified_trade_call"
DEFAULT_MINIMUM_RR = 2.0
DEFAULT_RISK_PER_TRADE_PCT = 0.5
DEFAULT_MAX_SPREAD_PCT = 0.5
RISK_POLICY_DEFAULT = "RISK_POLICY_DEFAULT"
RISK_POLICY_PERSISTED = "RISK_POLICY_PERSISTED"


def default_risk_policy(risk_limits: Mapping[str, str]) -> dict[str, Any]:
    """The policy of an account with no stored version.

    ``risk_limits`` are the platform account's display limits (``"10%"``);
    an absent or unparsable limit takes the platform default.
    """

    return {
        "no_margin": True,
        "no_shorting": True,
        "no_options": True,
        "paper_only": True,
        "cash_buffer_pct": _pct_value(risk_limits.get("minCashBuffer", ""), 5),
        "max_single_position_pct": _pct_value(
            risk_limits.get("maxSinglePosition", ""), 10
        ),
        "max_strategy_allocation_pct": _pct_value(
            risk_limits.get("maxStrategyAllocation", ""), MAX_STRATEGY_ALLOCATION_PCT
        ),
        "max_strategy_drawdown_pct": _pct_value(
            risk_limits.get("maxStrategyDrawdown", ""), MAX_STRATEGY_DRAWDOWN_PCT
        ),
        "data_freshness_tolerance_minutes": 15,
        "confidence_threshold": 40,
    }


def effective_policy_limits(policy: Mapping[str, Any]) -> dict[str, float]:
    """Strategy limits a stored or default policy applies, never above the cap."""

    return {
        "max_strategy_allocation_pct": effective_strategy_allocation_limit_pct(
            policy["max_strategy_allocation_pct"]
        ),
        "max_strategy_drawdown_pct": effective_strategy_drawdown_limit_pct(
            policy.get("max_strategy_drawdown_pct", MAX_STRATEGY_DRAWDOWN_PCT)
        ),
    }


@dataclass(frozen=True)
class PortfolioPosition:
    symbol: str
    holding_type: str
    quantity: float | None
    market_value: object


@dataclass(frozen=True)
class PortfolioState:
    as_of: str | None
    total_equity: object
    cash_balance: object
    holdings: Sequence[PortfolioPosition]


def trade_call_account_inputs(
    symbol: str,
    policy: Mapping[str, Any],
    *,
    asset_validated_at: str,
    asset_request_id: str,
    portfolio: PortfolioState | None,
) -> AccountInputs:
    """Account inputs from an effective policy and the portfolio, when read.

    Without a portfolio the shares held are unknown and sizing carries only the
    cash buffer.
    """

    tolerance = int(policy["data_freshness_tolerance_minutes"])
    sizing: dict[str, float | None] = {
        "cash_buffer_pct": float(policy["cash_buffer_pct"]),
    }
    quantity: float | None = None
    as_of: str | None = None
    if portfolio is not None:
        holdings = [
            holding
            for holding in portfolio.holdings
            if holding.holding_type == "stock" and holding.symbol.upper() == symbol
        ]
        sizing.update(_portfolio_sizing(portfolio, holdings, policy))
        as_of = portfolio.as_of
        if all(holding.quantity is not None for holding in holdings):
            quantity = float(sum(holding.quantity or 0 for holding in holdings))
    return AccountInputs(
        paper_only=bool(policy["paper_only"]),
        no_shorting=bool(policy["no_shorting"]),
        no_options=bool(policy["no_options"]),
        max_single_position_pct=float(policy["max_single_position_pct"]),
        data_freshness_tolerance_minutes=tolerance if tolerance > 0 else None,
        position_quantity=quantity,
        position_as_of=as_of,
        asset_validated_at=asset_validated_at,
        asset_request_id=asset_request_id,
        **sizing,
    )


def trade_call_job_id(run_id: str) -> str:
    """``worker_jobs.id`` is 64 characters; a full run ID can be 63."""

    return f"job-{hashlib.sha256(run_id.encode()).hexdigest()[:16]}"


def trade_call_job_envelope(
    *,
    platform_account_id: str,
    run_id: str,
    ticker: str,
    account_inputs: AccountInputs,
    request_key: str,
    queue_name: str,
    requested_by_user_id: str | None,
    trace_id: str,
    correlation_id: str | None,
    environment: str,
    timeframe: str = "swing",
    strategy_type: str = "long_only",
    minimum_rr: float = DEFAULT_MINIMUM_RR,
    risk_per_trade_pct: float = DEFAULT_RISK_PER_TRADE_PCT,
    max_spread_pct: float = DEFAULT_MAX_SPREAD_PCT,
    minimum_liquidity: int | None = None,
    minimum_dollar_volume: float | None = None,
    require_human_approval: bool = True,
    avoid_earnings_window: bool = True,
    extra_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The ``strategy_validation`` envelope of one verified trade call."""

    job_id = trade_call_job_id(run_id)
    context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": correlation_id,
        "environment": environment,
    }
    return {
        "schema_version": 1,
        "attempts": 0,
        "id": job_id,
        "job_id": job_id,
        "job_name": "strategy_validation",
        "queue_name": queue_name,
        **context,
        "context": dict(context),
        "request_key": request_key,
        "payload": {
            "kind": TRADE_CALL_JOB_KIND,
            "run_id": run_id,
            "ticker": ticker,
            "timeframe": timeframe,
            "strategy_type": strategy_type,
            "minimum_rr": minimum_rr,
            "risk_per_trade_pct": risk_per_trade_pct,
            "max_spread_pct": max_spread_pct,
            **(
                {"minimum_liquidity": minimum_liquidity}
                if minimum_liquidity is not None
                else {}
            ),
            **(
                {"minimum_dollar_volume": minimum_dollar_volume}
                if minimum_dollar_volume is not None
                else {}
            ),
            "require_human_approval": require_human_approval,
            "avoid_earnings_window": avoid_earnings_window,
            "account_inputs": account_inputs.as_payload(),
            **(extra_payload or {}),
        },
    }


def _portfolio_sizing(
    portfolio: PortfolioState,
    holdings: Sequence[PortfolioPosition],
    policy: Mapping[str, Any],
) -> dict[str, float | None]:
    equity = _finite_or_none(portfolio.total_equity)
    if equity is None or equity <= 0:
        return {}
    position_value = sum(
        _finite_or_none(holding.market_value) or 0.0 for holding in holdings
    )
    limits = evaluate_strategy_limits(
        total_equity=equity,
        current_strategy_value=position_value,
        proposed_strategy_value=position_value,
        policy_max_allocation_pct=policy["max_strategy_allocation_pct"],
        policy_max_drawdown_pct=policy.get(
            "max_strategy_drawdown_pct", MAX_STRATEGY_DRAWDOWN_PCT
        ),
    )
    return {
        "equity": equity,
        "cash_balance": _finite_or_none(portfolio.cash_balance),
        "position_market_value": position_value,
        "strategy_allocation_limit_pct": limits.allocation_limit_pct,
        "strategy_remaining_budget_value": limits.remaining_budget_value,
    }


def _finite_or_none(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _pct_value(percent: str, fallback: float) -> float:
    try:
        return float(percent.replace("%", ""))
    except ValueError:
        return fallback
