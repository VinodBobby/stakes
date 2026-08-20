from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb

from app.jobs import WorkerJobEnvelope
from app.kill_switch import KillSwitchActiveError, KillSwitchUnavailableError
from app.strategy_execution_guard import (
    StrategyExecutionBlockedError,
    _ensure_current_risk_limits,
)


class PaperExecutionEngine(Protocol):
    def execute(self, envelope: WorkerJobEnvelope) -> dict[str, Any]: ...


class PostgresPaperExecutionEngine:
    """Evaluate and submit only deterministic paper-simulator orders."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def execute(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        payload = envelope.payload
        if payload.get("environment") != "paper":
            raise RuntimeError("PAPER_EXECUTION_REQUIRED")

        deployment_id = _required_str(payload, "automation_deployment_id")
        strategy_version_id = _required_str(payload, "strategy_version_id")
        policy_version = payload.get("strategy_policy_version")
        if not isinstance(policy_version, int) or isinstance(policy_version, bool):
            raise RuntimeError("STRATEGY_POLICY_CONTEXT_REQUIRED")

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
                ) = (
                    _load_cycle_context(
                        cursor,
                        envelope,
                        deployment_id,
                        strategy_version_id,
                        policy_version,
                    )
                )
                if deployment_environment != "paper":
                    raise RuntimeError("PAPER_EXECUTION_REQUIRED")
                if deployment_mode != "automatic":
                    return {
                        "decision": {
                            "status": "blocked",
                            "action": "REBALANCE",
                            "reason_codes": ["AUTOMATION_DEPLOYMENT_SUPERVISED"],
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
                    }
                evaluation = evaluate_paper_cycle(
                    envelope,
                    policy=policy,
                    snapshot=snapshot,
                )
                if evaluation["action"]["status"] != "eligible":
                    return evaluation

                if not isinstance(persisted_caps, Mapping):
                    raise RuntimeError("DEPLOYMENT_CAPS_REQUIRED")
                order, block_reason = _upsert_paper_order(
                    cursor,
                    envelope,
                    account_id=account_id,
                    strategy_version_id=strategy_version_id,
                    evaluation=evaluation,
                    caps=persisted_caps,
                )
                if block_reason is not None:
                    return _blocked_evaluation(evaluation, block_reason)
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

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, connect_timeout=2)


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
    if len(allocations) != 1:
        return {
            "decision": {
                "status": "evaluated",
                "action": "REBALANCE",
                "reason_codes": [
                    "MULTI_SYMBOL_REBALANCE_REQUIRES_COORDINATED_ACTION"
                ],
            },
            "action": {
                "status": "skipped",
                "type": "paper_order",
                "reason": "MULTI_SYMBOL_REBALANCE_REQUIRES_COORDINATED_ACTION",
            },
            "result": {
                "status": "skipped",
                "simulated": True,
            },
        }

    symbol, allocation = next(iter(allocations.items()))
    if not isinstance(symbol, str) or not symbol:
        raise RuntimeError("STRATEGY_POLICY_CONTEXT_INVALID")
    target_value = total_equity * _positive_number(allocation, allow_zero=True) / 100
    current_value = _holding_value(holdings, symbol)
    notional_delta = round(target_value - current_value, 2)
    if abs(notional_delta) < 0.01:
        return {
            "decision": {
                "status": "evaluated",
                "action": "HOLD",
                "reason_codes": ["TARGET_ALLOCATION_REACHED"],
                "symbol": symbol,
            },
            "action": {
                "status": "skipped",
                "type": "paper_order",
                "reason": "NO_REBALANCE_REQUIRED",
            },
            "result": {
                "status": "completed",
                "simulated": True,
                "account_data_as_of": snapshot.get("as_of"),
            },
        }

    side = "buy" if notional_delta > 0 else "sell"
    return {
        "decision": {
            "status": "evaluated",
            "action": "REBALANCE",
            "reason_codes": ["TARGET_ALLOCATION_DRIFT"],
            "symbol": symbol,
            "target_allocation_pct": float(allocation),
            "current_value": current_value,
        },
        "action": {
            "status": "eligible",
            "type": "paper_order",
            "side": side,
            "symbol": symbol,
            "notional": abs(notional_delta),
        },
        "result": {
            "status": "pending",
            "simulated": True,
            "account_data_as_of": snapshot.get("as_of"),
        },
    }


def _load_cycle_context(
    cursor: Any,
    envelope: WorkerJobEnvelope,
    deployment_id: str,
    strategy_version_id: str,
    policy_version: int,
) -> tuple[
    str,
    str,
    str,
    Mapping[str, Any],
    Mapping[str, Any],
    Mapping[str, Any],
]:
    strategy_id = _strategy_id_from_version_id(strategy_version_id)
    _ensure_kill_switch_inactive(cursor, envelope.platform_account_id)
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
        raise RuntimeError("AUTOMATION_DEPLOYMENT_AUTHORIZATION_REQUIRED")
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
        raise RuntimeError("AUTOMATION_DEPLOYMENT_STRATEGY_MISMATCH")
    if deployment_environment != "paper":
        raise RuntimeError("PAPER_EXECUTION_REQUIRED")
    if deployment_status != "active":
        raise RuntimeError("AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE")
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
        raise RuntimeError("STRATEGY_POLICY_CONTEXT_NOT_EXECUTABLE")
    policy = policy_row[3]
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
            raise StrategyExecutionBlockedError("RISK_POLICY_CONTEXT_REQUIRED")
        _ensure_current_risk_limits(
            cursor,
            envelope.platform_account_id,
            strategy_id,
            account_id,
            policy,
            deployment_config,
            risk_policy=risk_policy_row[0],
        )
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
        raise RuntimeError("PORTFOLIO_RISK_CONTEXT_REQUIRED")
    snapshot = dict(snapshot_row[0])
    snapshot["as_of"] = snapshot_row[1].isoformat() if snapshot_row[1] else None
    return (
        account_id,
        deployment_environment,
        deployment_mode,
        persisted_caps,
        policy,
        snapshot,
    )


def _ensure_kill_switch_inactive(cursor: Any, platform_account_id: str) -> None:
    cursor.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (platform_account_id,),
    )
    cursor.execute(
        """
        select kill_switch
        from platform_accounts
        where id = %s
        for update
        """,
        (platform_account_id,),
    )
    account_row = cursor.fetchone()
    if account_row is None or account_row[0] != "inactive":
        if account_row is not None and account_row[0] == "armed":
            raise KillSwitchActiveError(platform_account_id)
        raise KillSwitchUnavailableError("KILL_SWITCH_UNAVAILABLE")


def _upsert_paper_order(
    cursor: Any,
    envelope: WorkerJobEnvelope,
    *,
    account_id: str,
    strategy_version_id: str,
    evaluation: dict[str, Any],
    caps: Mapping[str, Any],
) -> tuple[dict[str, str] | None, str | None]:
    action = evaluation["action"]
    digest = hashlib.sha256(envelope.idempotency_key.encode()).hexdigest()[:16]
    submitted_at = _timestamp()
    order = {
        "paper_order_id": f"po-{digest}",
        "client_order_id": f"co-{digest}",
        "automation_deployment_id": envelope.payload["automation_deployment_id"],
    }
    max_daily = _positive_number(caps.get("max_daily_notional"))
    max_daily_orders = _positive_integer(caps.get("max_daily_orders"))
    cursor.execute(
        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (envelope.platform_account_id,),
    )
    cursor.execute(
        "select 1 from paper_orders where client_order_id = %s limit 1",
        (order["client_order_id"],),
    )
    if cursor.fetchone() is not None:
        return order, None
    max_order = _positive_number(caps.get("max_notional_per_order"))
    if float(action["notional"]) > max_order:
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
    if float(daily_notional) + float(action["notional"]) > max_daily:
        return None, "MAX_DAILY_NOTIONAL_EXCEEDED"
    if int(daily_orders) >= max_daily_orders:
        return None, "MAX_DAILY_ORDERS_EXCEEDED"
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
        on conflict (client_order_id) do nothing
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


def _blocked_evaluation(evaluation: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        **evaluation,
        "decision": {
            **evaluation["decision"],
            "status": "blocked",
            "reason_codes": [*evaluation["decision"]["reason_codes"], reason],
        },
        "action": {
            **evaluation["action"],
            "status": "skipped",
            "reason": reason,
        },
        "result": {"status": "skipped", "reason": reason, "simulated": True},
    }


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


def _positive_integer(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RuntimeError("NUMERIC_EXECUTION_INPUT_INVALID")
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
