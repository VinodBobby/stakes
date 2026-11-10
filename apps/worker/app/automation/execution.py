from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_execution_policy import (
    ExecutionPolicyContext,
    ExecutionPolicyDecision,
    evaluate_execution_policy,
)
from stakes_portfolio_rules import BandPosition, plan_band_rebalance
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope
from app.kill_switch import (
    KillSwitchActiveError,
    KillSwitchStateReader,
    KillSwitchUnavailableError,
    evaluate_kill_switch_policy,
)
from app.strategy_execution_guard import (
    StrategyExecutionBlockedError,
    _ensure_current_risk_limits,
)


class PaperExecutionEngine(Protocol):
    def execute(self, envelope: WorkerJobEnvelope) -> dict[str, Any]: ...


_EXECUTION_CONTEXT_FAILURES = frozenset(
    {
        "PAPER_EXECUTION_REQUIRED",
        "STRATEGY_POLICY_CONTEXT_REQUIRED",
        "AUTOMATION_DEPLOYMENT_AUTHORIZATION_REQUIRED",
        "AUTOMATION_DEPLOYMENT_STRATEGY_MISMATCH",
        "AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE",
        "STRATEGY_POLICY_CONTEXT_NOT_EXECUTABLE",
        "DEPLOYMENT_CAPS_REQUIRED",
        "PORTFOLIO_RISK_CONTEXT_REQUIRED",
        "AUTOMATION_DEPLOYMENT_ID_REQUIRED",
        "STRATEGY_VERSION_ID_REQUIRED",
    }
)


class PostgresPaperExecutionEngine:
    """Evaluate and submit only deterministic paper-simulator orders."""

    def __init__(
        self,
        database_url: str,
        *,
        kill_switch_reader: KillSwitchStateReader | None = None,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.kill_switch_reader = kill_switch_reader
        self.pool = pool

    def execute(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        try:
            return self._execute(envelope)
        except StrategyExecutionBlockedError:
            raise
        except RuntimeError as error:
            reason_code = str(error)
            if reason_code not in _EXECUTION_CONTEXT_FAILURES:
                raise
            decision = _context_blocked_policy_decision(
                envelope,
                reason_code,
                kill_switch=(
                    envelope.payload.get("kill_switch")
                    if isinstance(envelope.payload.get("kill_switch"), str)
                    else None
                ),
                environment=(
                    envelope.payload.get("environment")
                    if isinstance(envelope.payload.get("environment"), str)
                    else None
                ),
            )
            raise StrategyExecutionBlockedError(
                decision.reason_code,
                policy_decision=decision,
            ) from error

    def _execute(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        payload = envelope.payload
        if payload.get("environment") != "paper":
            raise StrategyExecutionBlockedError(
                "PAPER_EXECUTION_REQUIRED",
                policy_decision=_context_blocked_policy_decision(
                    envelope,
                    "PAPER_EXECUTION_REQUIRED",
                    kill_switch=(
                        payload.get("kill_switch")
                        if isinstance(payload.get("kill_switch"), str)
                        else None
                    ),
                    environment=(
                        payload.get("environment")
                        if isinstance(payload.get("environment"), str)
                        else None
                    ),
                ),
            )

        deployment_id = _required_str(payload, "automation_deployment_id")
        strategy_version_id = _required_str(payload, "strategy_version_id")
        policy_version = payload.get("strategy_policy_version")
        if not isinstance(policy_version, int) or isinstance(policy_version, bool):
            raise StrategyExecutionBlockedError(
                "STRATEGY_POLICY_CONTEXT_REQUIRED",
                policy_decision=_context_blocked_policy_decision(
                    envelope,
                    "STRATEGY_POLICY_CONTEXT_REQUIRED",
                    kill_switch=(
                        payload.get("kill_switch")
                        if isinstance(payload.get("kill_switch"), str)
                        else None
                    ),
                    environment="paper",
                ),
            )

        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute("set transaction isolation level serializable")
                (
                    account_id,
                    deployment_environment,
                    deployment_mode,
                    persisted_caps,
                    policy,
                    snapshot,
                    policy_context,
                    policy_decision,
                ) = (
                    _load_cycle_context(
                        cursor,
                        envelope,
                        deployment_id,
                        strategy_version_id,
                        policy_version,
                        kill_switch_reader=self.kill_switch_reader,
                    )
                )
                if not policy_decision.allowed:
                    return _policy_blocked_evaluation(policy_decision)
                if deployment_environment != "paper":
                    raise StrategyExecutionBlockedError(
                        "PAPER_EXECUTION_REQUIRED",
                        policy_decision=_policy_precondition_decision(
                            policy_context,
                            "PAPER_EXECUTION_REQUIRED",
                        ),
                    )
                if deployment_mode != "automatic":
                    return _attach_policy_evidence(
                        {
                            "decision": {
                                "status": "blocked",
                                "action": "REBALANCE",
                                "reason_codes": [
                                    "AUTOMATION_DEPLOYMENT_SUPERVISED"
                                ],
                            },
                            "action": {
                                "status": "skipped",
                                "type": "paper_order",
                                "reason": "AUTOMATION_DEPLOYMENT_SUPERVISED",
                            },
                            "result": {
                                "status": "skipped",
                                "simulated": True,
                            },
                        },
                        policy_decision,
                    )
                try:
                    evaluation = evaluate_paper_cycle(
                        envelope,
                        policy=policy,
                        snapshot=snapshot,
                    )
                except RuntimeError as error:
                    raise StrategyExecutionBlockedError(
                        str(error),
                        policy_decision=_policy_precondition_decision(
                            policy_context,
                            str(error),
                        ),
                    ) from error
                evaluation = _attach_policy_evidence(evaluation, policy_decision)
                if evaluation["action"]["status"] != "eligible":
                    return evaluation

                policy_context, policy_decision = (
                    _revalidate_policy_before_side_effect(
                        envelope,
                        policy_context,
                        kill_switch_reader=self.kill_switch_reader,
                    )
                )
                evaluation = _attach_policy_evidence(evaluation, policy_decision)
                if not isinstance(persisted_caps, Mapping):
                    raise RuntimeError("DEPLOYMENT_CAPS_REQUIRED")
                if evaluation["action"].get("type") == "paper_order_set":
                    orders, block_reason = _upsert_paper_order_set(
                        cursor,
                        envelope,
                        account_id=account_id,
                        strategy_version_id=strategy_version_id,
                        evaluation=evaluation,
                        caps=persisted_caps,
                        policy_context=policy_context,
                        kill_switch_reader=self.kill_switch_reader,
                    )
                    if block_reason is not None:
                        return _blocked_evaluation(
                            evaluation,
                            block_reason,
                            result_status="rejected",
                        )
                    if orders is None:
                        raise RuntimeError("PAPER_ORDER_PERSISTENCE_FAILED")
                    result_status = _coordinated_result_status(orders)
                    action_status = {
                        "accepted": "submitted",
                        "partial_failure": "partial",
                        "rejected": "rejected",
                    }[result_status]
                    evaluation["action"] = {
                        **evaluation["action"],
                        "status": action_status,
                        "orders": orders,
                    }
                    evaluation["result"] = {
                        "status": result_status,
                        "simulated": True,
                        "idempotency_key": envelope.idempotency_key,
                        "action_set_id": orders[0]["action_set_id"],
                        "order_outcomes": orders,
                        "account_data_as_of": snapshot.get("as_of"),
                    }
                    return evaluation

                order, block_reason = _upsert_paper_order(
                    cursor,
                    envelope,
                    account_id=account_id,
                    strategy_version_id=strategy_version_id,
                    evaluation=evaluation,
                    caps=persisted_caps,
                    policy_context=policy_context,
                    kill_switch_reader=self.kill_switch_reader,
                )
                if block_reason is not None:
                    return _blocked_evaluation(
                        evaluation,
                        block_reason,
                    )
                if order is None:
                    raise RuntimeError("PAPER_ORDER_PERSISTENCE_FAILED")
                evaluation["action"] = {
                    **evaluation["action"],
                    "status": "submitted",
                    **order,
                }
                evaluation["result"] = {
                    "status": "accepted",
                    "simulated": True,
                    **order,
                    "account_data_as_of": snapshot.get("as_of"),
                }
                return evaluation

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


def _context_blocked_policy_decision(
    envelope: WorkerJobEnvelope,
    reason_code: str,
    *,
    kill_switch: str | None = None,
    lifecycle: str | None = None,
    available_capabilities: tuple[str, ...] | None = None,
    freshness_status: str | None = None,
    reconciliation_status: str | None = None,
    sync_status: str | None = None,
    permission_granted: bool | None = None,
    environment: str | None = None,
    execution_mode: str | None = None,
    risk_allowed: bool | None = None,
) -> ExecutionPolicyDecision:
    """Attach shared fail-closed evidence without inventing unavailable inputs."""

    return evaluate_execution_policy(
        ExecutionPolicyContext(
            action="worker_execution",
            platform_account_id=envelope.platform_account_id,
            kill_switch=kill_switch,
            lifecycle=lifecycle,
            available_capabilities=available_capabilities,
            required_capabilities=(),
            freshness_status=freshness_status,
            reconciliation_status=reconciliation_status,
            sync_status=sync_status,
            permission_granted=permission_granted,
            environment=environment,
            execution_mode=execution_mode,
            risk_allowed=risk_allowed,
            require_kill_switch_inactive=False,
            require_strategy_lifecycle=False,
            require_freshness=False,
            require_execution_mode=False,
            precondition_reason_codes=(reason_code,),
            audit_context={
                "source": "paper_execution_engine",
                "context_failure": reason_code,
            },
        )
    )


def _attach_policy_evidence(
    evaluation: dict[str, Any],
    policy_decision: ExecutionPolicyDecision,
) -> dict[str, Any]:
    evidence = policy_decision.as_dict()
    decision = evaluation.get("decision")
    result = evaluation.get("result")
    return {
        **evaluation,
        "decision": {
            **(decision if isinstance(decision, Mapping) else {}),
            "execution_policy": evidence,
        },
        "result": {
            **(result if isinstance(result, Mapping) else {}),
            "execution_policy": evidence,
        },
    }


def _policy_precondition_decision(
    policy_context: ExecutionPolicyContext,
    reason_code: str,
) -> ExecutionPolicyDecision:
    return evaluate_execution_policy(
        replace(
            policy_context,
            precondition_reason_codes=(reason_code,),
        )
    )


def _revalidate_policy_before_side_effect(
    envelope: WorkerJobEnvelope,
    policy_context: ExecutionPolicyContext,
    *,
    kill_switch_reader: KillSwitchStateReader | None,
) -> tuple[ExecutionPolicyContext, ExecutionPolicyDecision]:
    """Re-read the authoritative switch immediately before persistence."""

    kill_switch_error: str | None = None
    try:
        if kill_switch_reader is None:
            raise KillSwitchUnavailableError("WORKER_KILL_SWITCH_READER_REQUIRED")
        kill_switch = kill_switch_reader.read_state(envelope.platform_account_id)
    except KillSwitchUnavailableError as error:
        kill_switch = "unknown"
        kill_switch_error = str(error)

    audit_context = dict(policy_context.audit_context or {})
    audit_context["kill_switch_revalidated"] = True
    if kill_switch_error is not None:
        audit_context["kill_switch_revalidation_error"] = kill_switch_error
    refreshed_context = replace(
        policy_context,
        kill_switch=kill_switch,
        audit_context=audit_context,
    )
    decision = evaluate_execution_policy(refreshed_context)
    if not decision.allowed:
        raise StrategyExecutionBlockedError(
            decision.reason_code,
            policy_decision=decision,
        )
    return refreshed_context, decision


def _evaluate_deployment_caps(
    policy_context: ExecutionPolicyContext,
    *,
    caps: Mapping[str, Any],
    order_notional: float,
    daily_notional: float,
    daily_order_count: int,
    order_count: int,
    batch_notional: float | None = None,
) -> ExecutionPolicyDecision:
    return evaluate_execution_policy(
        replace(
            policy_context,
            require_deployment_caps=True,
            cap_order_notional=order_notional,
            cap_batch_notional=(
                order_notional if batch_notional is None else batch_notional
            ),
            cap_max_order_notional=_optional_positive_number(
                caps.get("max_notional_per_order")
            ),
            cap_daily_notional=daily_notional,
            cap_max_daily_notional=_optional_positive_number(
                caps.get("max_daily_notional")
            ),
            cap_daily_order_count=daily_order_count,
            cap_max_daily_order_count=_optional_positive_integer(
                caps.get("max_daily_orders")
            ),
            cap_order_count=order_count,
        )
    )


def _policy_blocked_evaluation(
    policy_decision: ExecutionPolicyDecision,
) -> dict[str, Any]:
    return _attach_policy_evidence(
        {
            "decision": {
                "status": "blocked",
                "action": "REBALANCE",
                "reason_codes": list(policy_decision.reason_codes),
            },
            "action": {
                "status": "skipped",
                "type": "paper_execution",
                "reason": policy_decision.reason_code,
            },
            "result": {
                "status": "skipped",
                "simulated": True,
            },
        },
        policy_decision,
    )


def evaluate_paper_cycle(
    envelope: WorkerJobEnvelope,
    *,
    policy: Mapping[str, Any],
    snapshot: Mapping[str, Any],
) -> dict[str, Any]:
    _ensure_fresh_snapshot(snapshot)
    total_equity = _positive_number(snapshot.get("total_equity"))
    allocations = policy.get("position_size_by_symbol")
    holdings = snapshot.get("holdings")
    if not isinstance(allocations, Mapping) or not allocations:
        raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")
    if not isinstance(holdings, list):
        raise RuntimeError("PORTFOLIO_RISK_CONTEXT_INVALID")
    drift_threshold_pct = _policy_drift_threshold_pct(policy)
    available_cash, cash_reason_codes = _available_cash(snapshot)
    if len(allocations) != 1:
        return _evaluate_coordinated_cycle(
            envelope,
            allocations=allocations,
            holdings=holdings,
            total_equity=total_equity,
            as_of=snapshot.get("as_of"),
            available_cash=available_cash,
            drift_threshold_pct=drift_threshold_pct,
            cash_reason_codes=cash_reason_codes,
        )

    symbol, allocation = next(iter(allocations.items()))
    if not isinstance(symbol, str) or not symbol:
        raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")
    allocation_pct = _positive_number(allocation, allow_zero=True)
    if allocation_pct > 100:
        raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")
    current_value = _holding_value(holdings, symbol)
    plan = plan_band_rebalance(
        [BandPosition(symbol, current_value, allocation_pct)],
        total_equity=total_equity,
        available_cash=available_cash,
        drift_threshold_pct=drift_threshold_pct,
    )
    evaluation = plan.evaluations[0]
    band_details = {
        "band": evaluation.band.as_dict(),
        "current_weight_pct": evaluation.current_weight_pct,
        "band_position": evaluation.position,
        "band_edge_value": evaluation.edge_value,
        "cash_available": plan.cash_available,
    }
    if not plan.trades:
        reason = (
            "WITHIN_TOLERANCE_BAND"
            if evaluation.position == "within"
            else "INSUFFICIENT_CASH_FOR_BAND_BUY"
        )
        return {
            "decision": {
                "status": "evaluated",
                "action": "HOLD",
                "reason_codes": [reason, *cash_reason_codes],
                "symbol": symbol,
                **band_details,
            },
            "action": {
                "status": "skipped",
                "type": "paper_order",
                "reason": reason,
            },
            "result": {
                "status": "completed",
                "simulated": True,
                "account_data_as_of": snapshot.get("as_of"),
            },
        }

    trade = plan.trades[0]
    return {
        "decision": {
            "status": "evaluated",
            "action": "REBALANCE",
            "reason_codes": [
                "ALLOCATION_OUTSIDE_TOLERANCE_BAND",
                *trade.reason_codes,
                *cash_reason_codes,
            ],
            "symbol": symbol,
            "target_allocation_pct": float(allocation),
            "current_value": current_value,
            **band_details,
            "cash_applied": plan.cash_applied,
        },
        "action": {
            "status": "eligible",
            "type": "paper_order",
            "side": trade.side,
            "symbol": symbol,
            "notional": trade.notional,
        },
        "result": {
            "status": "pending",
            "simulated": True,
            "account_data_as_of": snapshot.get("as_of"),
        },
    }


def _evaluate_coordinated_cycle(
    envelope: WorkerJobEnvelope,
    *,
    allocations: Mapping[str, Any],
    holdings: list[Any],
    total_equity: float,
    as_of: object,
    available_cash: float = 0.0,
    drift_threshold_pct: float | None = None,
    cash_reason_codes: tuple[str, ...] = (),
) -> dict[str, Any]:
    normalized_allocations: dict[str, float] = {}
    for raw_symbol, raw_allocation in allocations.items():
        if not isinstance(raw_symbol, str) or not raw_symbol.strip():
            raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")
        symbol = raw_symbol.strip().upper()
        if symbol in normalized_allocations:
            raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")
        allocation = _positive_number(raw_allocation, allow_zero=True)
        if allocation > 100:
            raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")
        normalized_allocations[symbol] = allocation
    if sum(normalized_allocations.values()) > 100:
        raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")

    holding_values = _holding_values(holdings)
    plan = plan_band_rebalance(
        [
            BandPosition(symbol, holding_values.get(symbol, 0.0), allocation)
            for symbol, allocation in normalized_allocations.items()
        ],
        total_equity=total_equity,
        available_cash=available_cash,
        drift_threshold_pct=drift_threshold_pct,
    )
    allocation_drift: list[dict[str, Any]] = []
    for evaluation in plan.evaluations:
        target_value = total_equity * normalized_allocations[evaluation.symbol] / 100
        allocation_drift.append(
            {
                "symbol": evaluation.symbol,
                "target_allocation_pct": normalized_allocations[evaluation.symbol],
                "target_value": target_value,
                "current_value": evaluation.current_value,
                "notional_delta": round(target_value - evaluation.current_value, 2),
                "current_weight_pct": evaluation.current_weight_pct,
                "band": evaluation.band.as_dict(),
                "band_position": evaluation.position,
                "band_edge_value": evaluation.edge_value,
            }
        )
    order_actions: list[dict[str, float | str]] = [
        {"symbol": trade.symbol, "side": trade.side, "notional": trade.notional}
        for trade in plan.trades
    ]

    if not order_actions:
        hold_reason = (
            "WITHIN_TOLERANCE_BAND"
            if all(evaluation.position == "within" for evaluation in plan.evaluations)
            else "INSUFFICIENT_CASH_FOR_BAND_BUY"
        )
        return {
            "decision": {
                "status": "evaluated",
                "action": "HOLD",
                "reason_codes": [
                    hold_reason,
                    *plan.reason_codes,
                    *cash_reason_codes,
                ],
                "symbols": sorted(normalized_allocations),
                "allocation_drift": allocation_drift,
                "cash_available": plan.cash_available,
            },
            "action": {
                "status": "skipped",
                "type": "paper_order_set",
                "reason": hold_reason,
                "orders": [],
            },
            "result": {
                "status": "completed",
                "simulated": True,
                "order_outcomes": [
                    {
                        "symbol": drift["symbol"],
                        "status": "skipped",
                        "reason": (
                            "WITHIN_TOLERANCE_BAND"
                            if drift["band_position"] == "within"
                            else "INSUFFICIENT_CASH_FOR_BAND_BUY"
                        ),
                    }
                    for drift in allocation_drift
                ],
                "account_data_as_of": as_of,
            },
        }

    return {
        "decision": {
            "status": "evaluated",
            "action": "REBALANCE",
            "reason_codes": [
                "ALLOCATION_OUTSIDE_TOLERANCE_BAND",
                *plan.reason_codes,
                *cash_reason_codes,
            ],
            "symbols": sorted(normalized_allocations),
            "allocation_drift": allocation_drift,
            "cash_available": plan.cash_available,
            "cash_applied": plan.cash_applied,
            "sale_proceeds_applied": plan.sale_proceeds_applied,
        },
        "action": {
            "status": "eligible",
            "type": "paper_order_set",
            "idempotency_key": envelope.idempotency_key,
            "orders": order_actions,
        },
        "result": {
            "status": "pending",
            "simulated": True,
            "idempotency_key": envelope.idempotency_key,
            "order_outcomes": [
                {
                    **order,
                    "status": "pending",
                }
                for order in order_actions
            ],
            "account_data_as_of": as_of,
        },
    }


def _policy_drift_threshold_pct(policy: Mapping[str, Any]) -> float | None:
    rules = policy.get("execution_rules")
    rebalance = rules.get("rebalance") if isinstance(rules, Mapping) else None
    value = (
        rebalance.get("drift_threshold_pct")
        if isinstance(rebalance, Mapping)
        else None
    )
    return _optional_positive_number(value)


def _available_cash(snapshot: Mapping[str, Any]) -> tuple[float, tuple[str, ...]]:
    value = snapshot.get("cash_balance")
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
    ):
        return 0.0, ("CASH_BALANCE_UNAVAILABLE",)
    return max(0.0, float(value)), ()


def _holding_values(holdings: list[Any]) -> dict[str, float]:
    values: dict[str, float] = {}
    for holding in holdings:
        if not isinstance(holding, Mapping):
            raise RuntimeError("PORTFOLIO_RISK_CONTEXT_INVALID")
        raw_symbol = holding.get("symbol")
        if not isinstance(raw_symbol, str) or not raw_symbol.strip():
            raise RuntimeError("PORTFOLIO_RISK_CONTEXT_INVALID")
        symbol = raw_symbol.strip().upper()
        market_value = _positive_number(
            holding.get("market_value"),
            allow_zero=True,
        )
        values[symbol] = values.get(symbol, 0.0) + market_value
    return values


def _load_cycle_context(
    cursor: Any,
    envelope: WorkerJobEnvelope,
    deployment_id: str,
    strategy_version_id: str,
    policy_version: int,
    *,
    kill_switch_reader: KillSwitchStateReader | None,
) -> tuple[
    str,
    str,
    str,
    Mapping[str, Any],
    Mapping[str, Any],
    Mapping[str, Any],
    ExecutionPolicyContext,
    ExecutionPolicyDecision,
]:
    strategy_id = _strategy_id_from_version_id(strategy_version_id)
    kill_switch_error: str | None = None
    try:
        if kill_switch_reader is None:
            raise KillSwitchUnavailableError("WORKER_KILL_SWITCH_READER_REQUIRED")
        kill_switch = kill_switch_reader.read_state(envelope.platform_account_id)
    except KillSwitchUnavailableError as error:
        kill_switch = "unknown"
        kill_switch_error = str(error)
    cursor.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (
            f"stakes:strategy-policy:{envelope.platform_account_id}:"
            f"{strategy_id}",
        ),
    )
    cursor.execute(
        """
        select strategy_version_id, connected_broker_account_id,
               environment, status, mode, caps, deployment_config
        from automation_deployments
        where id = %s and platform_account_id = %s
        limit 1
        for update
        """,
        (deployment_id, envelope.platform_account_id),
    )
    deployment_row = cursor.fetchone()
    if (
        deployment_row is None
        or not isinstance(deployment_row[0], str)
        or not isinstance(deployment_row[1], str)
        or not isinstance(deployment_row[2], str)
        or not isinstance(deployment_row[3], str)
        or not isinstance(deployment_row[4], str)
        or not isinstance(deployment_row[5], Mapping)
        or not isinstance(deployment_row[6], Mapping)
    ):
        reason_code = "AUTOMATION_DEPLOYMENT_AUTHORIZATION_REQUIRED"
        raise StrategyExecutionBlockedError(
            reason_code,
            policy_decision=_context_blocked_policy_decision(
                envelope,
                reason_code,
                kill_switch=kill_switch,
                environment=(
                    envelope.payload.get("environment")
                    if isinstance(envelope.payload.get("environment"), str)
                    else None
                ),
            ),
        )
    (
        deployed_version_id,
        account_id,
        deployment_environment,
        deployment_status,
        deployment_mode,
        persisted_caps,
        deployment_config,
    ) = deployment_row
    if deployed_version_id != strategy_version_id:
        reason_code = "AUTOMATION_DEPLOYMENT_STRATEGY_MISMATCH"
        raise StrategyExecutionBlockedError(
            reason_code,
            policy_decision=_context_blocked_policy_decision(
                envelope,
                reason_code,
                kill_switch=kill_switch,
                environment=deployment_environment,
                execution_mode=deployment_mode,
                permission_granted=(deployment_status == "active"),
            ),
        )
    if deployment_environment != "paper":
        reason_code = "PAPER_EXECUTION_REQUIRED"
        raise StrategyExecutionBlockedError(
            reason_code,
            policy_decision=_context_blocked_policy_decision(
                envelope,
                reason_code,
                kill_switch=kill_switch,
                environment=deployment_environment,
                execution_mode=deployment_mode,
                permission_granted=(deployment_status == "active"),
            ),
        )
    if deployment_status != "active":
        reason_code = "AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE"
        raise StrategyExecutionBlockedError(
            reason_code,
            policy_decision=_context_blocked_policy_decision(
                envelope,
                reason_code,
                kill_switch=kill_switch,
                environment=deployment_environment,
                execution_mode=deployment_mode,
                permission_granted=(deployment_status == "active"),
            ),
        )
    cursor.execute(
        """
        select policy_version, lifecycle_status,
               policy->>'execution_version_id', policy
        from strategy_policy_versions
        where platform_account_id = %s
          and strategy_id = %s
        order by policy_version desc
        limit 1
        for update
        """,
        (
            envelope.platform_account_id,
            strategy_id,
        ),
    )
    policy_row = cursor.fetchone()
    if (
        policy_row is None
        or policy_row[0] != policy_version
        or policy_row[1] not in {"approved", "pilot", "active"}
        or policy_row[2] != strategy_version_id
        or not isinstance(policy_row[3], Mapping)
    ):
        reason_code = "STRATEGY_POLICY_CONTEXT_NOT_EXECUTABLE"
        raise StrategyExecutionBlockedError(
            reason_code,
            policy_decision=_context_blocked_policy_decision(
                envelope,
                reason_code,
                kill_switch=kill_switch,
                lifecycle=(
                    policy_row[1]
                    if (
                        policy_row is not None
                        and len(policy_row) > 1
                        and isinstance(policy_row[1], str)
                    )
                    else None
                ),
                environment=deployment_environment,
                execution_mode=deployment_mode,
                permission_granted=(deployment_status == "active"),
            ),
        )
    policy = policy_row[3]
    policy_lifecycle = policy_row[1]
    risk_allowed = True
    risk_reason_codes: tuple[str, ...] = ()
    if deployment_mode == "automatic":
        cursor.execute(
            """
            select policy
            from risk_policy_versions
            where platform_account_id = %s
              and status = 'active'
            order by version_number desc
            limit 1
            for update
            """,
            (envelope.platform_account_id,),
        )
        risk_policy_row = cursor.fetchone()
        if risk_policy_row is None or not isinstance(risk_policy_row[0], Mapping):
            risk_allowed = False
            risk_reason_codes = ("RISK_POLICY_CONTEXT_REQUIRED",)
        else:
            try:
                _ensure_current_risk_limits(
                    cursor,
                    envelope.platform_account_id,
                    strategy_id,
                    account_id,
                    policy,
                    deployment_config,
                    risk_policy=risk_policy_row[0],
                )
            except StrategyExecutionBlockedError as error:
                risk_allowed = False
                risk_reason_codes = (str(error),)
    cursor.execute(
        """
        select snapshot_payload, as_of
        from portfolio_snapshots
        where platform_account_id = %s
          and connected_financial_account_id = %s
        order by sync_started_at desc nulls last, as_of desc, id
        limit 1
        """,
        (envelope.platform_account_id, account_id),
    )
    snapshot_row = cursor.fetchone()
    if snapshot_row is None or not isinstance(snapshot_row[0], Mapping):
        reason_code = "PORTFOLIO_RISK_CONTEXT_REQUIRED"
        raise StrategyExecutionBlockedError(
            reason_code,
            policy_decision=_context_blocked_policy_decision(
                envelope,
                reason_code,
                kill_switch=kill_switch,
                lifecycle=policy_lifecycle,
                environment=deployment_environment,
                execution_mode=deployment_mode,
                permission_granted=(deployment_status == "active"),
            ),
        )
    snapshot = dict(snapshot_row[0])
    snapshot["as_of"] = snapshot_row[1].isoformat() if snapshot_row[1] else None
    policy_context = ExecutionPolicyContext(
        action="worker_execution",
        platform_account_id=envelope.platform_account_id,
        kill_switch=kill_switch,
        lifecycle=policy_lifecycle,
        available_capabilities=_capabilities(snapshot.get("broker_capabilities")),
        required_capabilities=("order_submit", "paper_trading"),
        freshness_status=snapshot.get("freshness_status"),
        reconciliation_status=snapshot.get("reconciliation_status"),
        sync_status=snapshot.get("sync_status"),
        permission_granted=(deployment_status == "active"),
        environment=deployment_environment,
        execution_mode=deployment_mode,
        risk_allowed=risk_allowed,
        risk_reason_codes=risk_reason_codes,
        require_freshness=True,
        require_execution_mode=True,
        freshness_reason_code="PORTFOLIO_RISK_DATA_NOT_ELIGIBLE",
        environment_reason_code="PAPER_EXECUTION_REQUIRED",
        audit_context={
            "automation_deployment_id": deployment_id,
            "strategy_version_id": strategy_version_id,
            **(
                {"kill_switch_error": kill_switch_error}
                if kill_switch_error is not None
                else {}
            ),
        },
    )
    policy_decision = evaluate_execution_policy(policy_context)
    return (
        account_id,
        deployment_environment,
        deployment_mode,
        persisted_caps,
        policy,
        snapshot,
        policy_context,
        policy_decision,
    )


def _capabilities(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list | tuple) or any(
        not isinstance(capability, str) or not capability
        for capability in value
    ):
        return None
    return tuple(value)


def _ensure_kill_switch_inactive(
    kill_switch: str | None,
    platform_account_id: str,
) -> None:
    decision = evaluate_kill_switch_policy(kill_switch, platform_account_id)
    if decision.allowed:
        return
    if kill_switch == "armed":
        raise KillSwitchActiveError(
            platform_account_id,
            policy_decision=decision,
        )
    raise KillSwitchUnavailableError(
        "KILL_SWITCH_UNAVAILABLE",
        policy_decision=decision,
    )


def _upsert_paper_order(
    cursor: Any,
    envelope: WorkerJobEnvelope,
    *,
    account_id: str,
    strategy_version_id: str,
    evaluation: dict[str, Any],
    caps: Mapping[str, Any],
    policy_context: ExecutionPolicyContext | None = None,
    kill_switch_reader: KillSwitchStateReader | None = None,
    kill_switch_context: ExecutionPolicyContext | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    action = evaluation["action"]
    digest = hashlib.sha256(envelope.idempotency_key.encode()).hexdigest()[:16]
    submitted_at = _timestamp()
    order = {
        "paper_order_id": f"po-{digest}",
        "client_order_id": f"co-{digest}",
        "automation_deployment_id": envelope.payload["automation_deployment_id"],
    }
    max_daily = (
        _positive_number(caps.get("max_daily_notional"))
        if policy_context is None
        else 0.0
    )
    max_daily_orders = (
        _positive_integer(caps.get("max_daily_orders"))
        if policy_context is None
        else 0
    )
    cursor.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (envelope.platform_account_id,),
    )
    cursor.execute(
        """
        select status
        from paper_orders
        where platform_account_id = %s
          and client_order_id = %s
        limit 1
        """,
        (envelope.platform_account_id, order["client_order_id"]),
    )
    existing_order = cursor.fetchone()
    if existing_order is not None:
        if isinstance(existing_order[0], str):
            order["status"] = existing_order[0]
        return order, None
    max_order = (
        _positive_number(caps.get("max_notional_per_order"))
        if policy_context is None
        else 0.0
    )
    if policy_context is None and float(action["notional"]) > max_order:
        return None, "MAX_NOTIONAL_PER_ORDER_EXCEEDED"
    cursor.execute(
        """
        select coalesce(sum(notional), 0), count(*)
        from paper_orders
        where platform_account_id = %s
          and submitted_at >= current_date
          and status not in ('rejected', 'cancelled')
        """,
        (envelope.platform_account_id,),
    )
    daily_notional, daily_orders = cursor.fetchone()
    if policy_context is not None:
        policy_decision = _evaluate_deployment_caps(
            policy_context,
            caps=caps,
            order_notional=float(action["notional"]),
            daily_notional=float(daily_notional),
            daily_order_count=int(daily_orders),
            order_count=1,
        )
        evaluation.update(_attach_policy_evidence(evaluation, policy_decision))
        if not policy_decision.allowed:
            return None, policy_decision.reason_code
    else:
        if float(daily_notional) + float(action["notional"]) > max_daily:
            return None, "MAX_DAILY_NOTIONAL_EXCEEDED"
        if int(daily_orders) >= max_daily_orders:
            return None, "MAX_DAILY_ORDERS_EXCEEDED"
    if kill_switch_reader is not None and (
        kill_switch_context is not None or policy_context is not None
    ):
        refreshed_context, refreshed_decision = (
            _revalidate_policy_before_side_effect(
                envelope,
                kill_switch_context or policy_context,
                kill_switch_reader=kill_switch_reader,
            )
        )
        evaluation.update(_attach_policy_evidence(evaluation, refreshed_decision))
        if policy_context is not None:
            policy_context = refreshed_context
    cursor.execute(
        """
        insert into paper_orders (
          id, platform_account_id, connected_broker_account_id,
          credential_source, client_order_id, provider, provider_order_id,
          strategy_id, strategy_version_id, decision_id, preview_id,
          confidence_id, connected_financial_account_id, symbol, side,
          notional, status, provider_response, order_payload,
          risk_check_status
        )
        values (
          %s, %s, %s, 'none', %s, 'paper-simulator', %s,
          %s, %s, %s, %s, %s, %s, %s, %s, %s, 'accepted', %s, %s, 'passed'
        )
        on conflict (platform_account_id, client_order_id) do nothing
        """,
        (
            order["paper_order_id"],
            envelope.platform_account_id,
            account_id,
            order["client_order_id"],
            f"paper-{digest}",
            _strategy_id_from_version_id(strategy_version_id),
            strategy_version_id,
            f"dec-{digest}",
            f"preview-{digest}",
            f"confidence-{digest}",
            account_id,
            action["symbol"],
            action["side"],
            action["notional"],
            Jsonb({"simulated": True, "mode": "paper"}),
            Jsonb(
                {
                    "paper_order_id": order["paper_order_id"],
                    "client_order_id": order["client_order_id"],
                    "provider_order_id": f"paper-{digest}",
                    "platform_account_id": envelope.platform_account_id,
                    "strategy_id": _strategy_id_from_version_id(strategy_version_id),
                    "strategy_version_id": strategy_version_id,
                    "automation_deployment_id": envelope.payload[
                        "automation_deployment_id"
                    ],
                    "decision_id": f"dec-{digest}",
                    "preview_id": f"preview-{digest}",
                    "confidence_id": f"confidence-{digest}",
                    "connected_financial_account_id": account_id,
                    "symbol": action["symbol"],
                    "side": action["side"],
                    "notional": action["notional"],
                    "status": "accepted",
                    "filled": {
                        "filled_quantity": 0,
                        "average_fill_price": None,
                        "filled_at": None,
                    },
                    "risk_check_status": "passed",
                    "gate_summary": [
                        {
                            "gate": "decision",
                            "status": "passed",
                            "reason_codes": [],
                        },
                        {"gate": "risk", "status": "passed", "reason_codes": []},
                        {
                            "gate": "account",
                            "status": "passed",
                            "reason_codes": [],
                        },
                    ],
                    "approval": {
                        "approval_id": f"appr-{digest}",
                        "approver_user_id": "system",
                        "approved_at": submitted_at,
                    },
                    "provider_request_metadata": [],
                    "submitted_at": submitted_at,
                    "reconciled_at": None,
                }
            ),
        ),
    )
    return order, None


def _upsert_paper_order_set(
    cursor: Any,
    envelope: WorkerJobEnvelope,
    *,
    account_id: str,
    strategy_version_id: str,
    evaluation: dict[str, Any],
    caps: Mapping[str, Any],
    policy_context: ExecutionPolicyContext | None = None,
    kill_switch_reader: KillSwitchStateReader | None = None,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    actions = evaluation.get("action", {}).get("orders")
    if not isinstance(actions, list) or not actions:
        return None, "COORDINATED_ACTION_SET_REQUIRED"
    normalized_actions = _normalized_order_actions(actions)
    action_set_id = _action_set_id(envelope.idempotency_key)
    order_records = [
        {
            "symbol": action["symbol"],
            "side": action["side"],
            "notional": action["notional"],
            "client_order_id": f"co-{_order_digest(envelope, action['symbol'])}",
        }
        for action in normalized_actions
    ]

    cursor.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (envelope.platform_account_id,),
    )
    existing_client_order_ids: set[str] = set()
    existing_order_statuses: dict[str, str] = {}
    for record in order_records:
        cursor.execute(
            """
            select status
            from paper_orders
            where platform_account_id = %s
              and client_order_id = %s
            limit 1
            """,
            (envelope.platform_account_id, record["client_order_id"]),
        )
        existing_order = cursor.fetchone()
        if existing_order is not None:
            existing_client_order_ids.add(record["client_order_id"])
            if isinstance(existing_order[0], str):
                existing_order_statuses[record["client_order_id"]] = existing_order[0]

    new_records = [
        record
        for record in order_records
        if record["client_order_id"] not in existing_client_order_ids
    ]
    if new_records:
        max_order = (
            _positive_number(caps.get("max_notional_per_order"))
            if policy_context is None
            else 0.0
        )
        if policy_context is None:
            for record in new_records:
                if float(record["notional"]) > max_order:
                    return None, "MAX_NOTIONAL_PER_ORDER_EXCEEDED"

        max_daily = (
            _positive_number(caps.get("max_daily_notional"))
            if policy_context is None
            else 0.0
        )
        max_daily_orders = (
            _positive_integer(caps.get("max_daily_orders"))
            if policy_context is None
            else 0
        )
        cursor.execute(
            """
            select coalesce(sum(notional), 0), count(*)
            from paper_orders
            where platform_account_id = %s
              and submitted_at >= current_date
              and status not in ('rejected', 'cancelled')
            """,
            (envelope.platform_account_id,),
        )
        daily_notional, daily_orders = cursor.fetchone()
        new_notional = sum(float(record["notional"]) for record in new_records)
        if policy_context is not None:
            policy_decision = _evaluate_deployment_caps(
                policy_context,
                caps=caps,
                order_notional=max(
                    float(record["notional"]) for record in new_records
                ),
                daily_notional=float(daily_notional),
                daily_order_count=int(daily_orders),
                order_count=len(new_records),
                batch_notional=new_notional,
            )
            evaluation.update(
                _attach_policy_evidence(evaluation, policy_decision)
            )
            if not policy_decision.allowed:
                return None, policy_decision.reason_code
        else:
            if float(daily_notional) + new_notional > max_daily:
                return None, "MAX_DAILY_NOTIONAL_EXCEEDED"
            if int(daily_orders) + len(new_records) > max_daily_orders:
                return None, "MAX_DAILY_ORDERS_EXCEEDED"

    orders: list[dict[str, Any]] = []
    for index, record in enumerate(order_records, start=1):
        symbol = str(record["symbol"])
        order_key = f"{envelope.idempotency_key}:{symbol}"
        order_envelope = _envelope_with_request_key(envelope, order_key)
        order_evaluation = {
            **evaluation,
            "action": {
                "status": "eligible",
                "type": "paper_order",
                "symbol": symbol,
                "side": record["side"],
                "notional": record["notional"],
            },
        }
        savepoint = f"coordinated_order_{index}"
        cursor.execute(f"savepoint {savepoint}")
        try:
            order, block_reason = _upsert_paper_order(
                cursor,
                order_envelope,
                account_id=account_id,
                strategy_version_id=strategy_version_id,
                evaluation=order_evaluation,
                caps=caps,
                policy_context=None,
                kill_switch_reader=kill_switch_reader,
                kill_switch_context=policy_context,
            )
        except StrategyExecutionBlockedError:
            raise
        except Exception as error:
            cursor.execute(f"rollback to savepoint {savepoint}")
            cursor.execute(f"release savepoint {savepoint}")
            orders.append(
                _order_outcome(
                    action_set_id=action_set_id,
                    action_index=index,
                    action_count=len(order_records),
                    idempotency_key=envelope.idempotency_key,
                    symbol=symbol,
                    side=record["side"],
                    notional=record["notional"],
                    status="failed",
                    reason="PAPER_ORDER_SUBMISSION_FAILED",
                    error_type=error.__class__.__name__,
                )
            )
            continue
        cursor.execute(f"release savepoint {savepoint}")
        if block_reason is not None or order is None:
            orders.append(
                _order_outcome(
                    action_set_id=action_set_id,
                    action_index=index,
                    action_count=len(order_records),
                    idempotency_key=envelope.idempotency_key,
                    symbol=symbol,
                    side=record["side"],
                    notional=record["notional"],
                    status="rejected",
                    reason=block_reason or "PAPER_ORDER_PERSISTENCE_FAILED",
                )
            )
            continue
        orders.append(
            _order_outcome(
                action_set_id=action_set_id,
                action_index=index,
                action_count=len(order_records),
                idempotency_key=envelope.idempotency_key,
                symbol=symbol,
                side=record["side"],
                notional=record["notional"],
                status=(
                    str(order.get("status"))
                    if order.get("status") is not None
                    else existing_order_statuses.get(
                        record["client_order_id"],
                        "accepted",
                    )
                ),
                order=order,
            )
        )
    return orders, None


def _order_outcome(
    *,
    action_set_id: str,
    action_index: int,
    action_count: int,
    idempotency_key: str,
    symbol: str,
    side: object,
    notional: object,
    status: str,
    reason: str | None = None,
    error_type: str | None = None,
    order: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    outcome: dict[str, Any] = {
        **(dict(order) if order is not None else {}),
        "action_set_id": action_set_id,
        "action_index": action_index,
        "action_count": action_count,
        "idempotency_key": idempotency_key,
        "symbol": symbol,
        "side": side,
        "notional": notional,
        "status": status,
    }
    if reason is not None:
        outcome["reason"] = reason
    if error_type is not None:
        outcome["error_type"] = error_type
    return outcome


def _coordinated_result_status(orders: list[Mapping[str, Any]]) -> str:
    successful_statuses = {"submitted", "accepted", "filled"}
    if any(order.get("status") == "partially_filled" for order in orders):
        return "partial_failure"
    failures = [
        order
        for order in orders
        if order.get("status") not in successful_statuses
    ]
    if not failures:
        return "accepted"
    if len(failures) == len(orders):
        return "rejected"
    return "partial_failure"


def _normalized_order_actions(actions: list[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen_symbols: set[str] = set()
    for action in actions:
        if not isinstance(action, Mapping):
            raise RuntimeError("COORDINATED_ACTION_SET_INVALID")
        raw_symbol = action.get("symbol")
        side = action.get("side")
        if (
            not isinstance(raw_symbol, str)
            or not raw_symbol.strip()
            or side not in {"buy", "sell"}
        ):
            raise RuntimeError("COORDINATED_ACTION_SET_INVALID")
        symbol = raw_symbol.strip().upper()
        if symbol in seen_symbols:
            raise RuntimeError("COORDINATED_ACTION_SET_INVALID")
        seen_symbols.add(symbol)
        normalized.append(
            {
                "symbol": symbol,
                "side": side,
                "notional": _positive_number(action.get("notional")),
            }
        )
    normalized.sort(key=lambda action: action["symbol"])
    return normalized


def _action_set_id(idempotency_key: str) -> str:
    return f"pas-{hashlib.sha256(idempotency_key.encode()).hexdigest()[:16]}"


def _order_digest(envelope: WorkerJobEnvelope, symbol: str) -> str:
    return hashlib.sha256(
        f"{envelope.idempotency_key}:{symbol}".encode()
    ).hexdigest()[:16]


def _envelope_with_request_key(
    envelope: WorkerJobEnvelope,
    request_key: str,
) -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id=envelope.job_id,
        job_name=envelope.job_name,
        queue_name=envelope.queue_name,
        platform_account_id=envelope.platform_account_id,
        requested_by_user_id=envelope.requested_by_user_id,
        trace_id=envelope.trace_id,
        request_key=request_key,
        payload=envelope.payload,
        attempts=envelope.attempts,
        schema_version=envelope.schema_version,
        environment=envelope.environment,
        connected_financial_account_id=envelope.connected_financial_account_id,
        correlation_id=envelope.correlation_id,
    )


def _blocked_evaluation(
    evaluation: dict[str, Any],
    reason: str,
    *,
    result_status: str = "skipped",
) -> dict[str, Any]:
    action_status = "rejected" if result_status == "rejected" else "skipped"
    action = evaluation["action"]
    order_outcomes = [
        {
            **order,
            "status": action_status,
            "reason": reason,
        }
        for order in action.get("orders", [])
        if isinstance(order, Mapping)
    ]
    blocked_evaluation = {
        **evaluation,
        "decision": {
            **evaluation["decision"],
            "status": "blocked",
            "reason_codes": [*evaluation["decision"]["reason_codes"], reason],
        },
        "action": {
            **action,
            "status": action_status,
            "reason": reason,
        },
        "result": {
            "status": result_status,
            "reason": reason,
            "simulated": True,
            "order_outcomes": order_outcomes,
        },
    }
    return blocked_evaluation


def _ensure_fresh_snapshot(snapshot: Mapping[str, Any]) -> None:
    if (
        snapshot.get("freshness_status") != "fresh"
        or snapshot.get("reconciliation_status") != "reconciled"
        or snapshot.get("sync_status") not in {"succeeded", "synced"}
    ):
        raise RuntimeError("PORTFOLIO_RISK_DATA_NOT_ELIGIBLE")


def _holding_value(holdings: list[Any], symbol: str) -> float:
    for holding in holdings:
        if (
            isinstance(holding, Mapping)
            and isinstance(holding.get("symbol"), str)
            and holding["symbol"].upper() == symbol.upper()
        ):
            return _positive_number(holding.get("market_value"), allow_zero=True)
    return 0.0


def _positive_number(value: object, *, allow_zero: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise RuntimeError("NUMERIC_EXECUTION_INPUT_REQUIRED")
    number = float(value)
    if not math.isfinite(number) or number < 0 or (number == 0 and not allow_zero):
        raise RuntimeError("NUMERIC_EXECUTION_INPUT_INVALID")
    return number


def _optional_positive_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        return None
    return number


def _positive_integer(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RuntimeError("NUMERIC_EXECUTION_INPUT_INVALID")
    return value


def _optional_positive_integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _required_str(values: Mapping[str, Any], key: str) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"{key.upper()}_REQUIRED")
    return value


def _strategy_id_from_version_id(strategy_version_id: str) -> str:
    base_version = re.sub(r"-policy-v\d+$", "", strategy_version_id)
    if "-v" not in base_version:
        return base_version
    return base_version.rsplit("-v", maxsplit=1)[0]


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
