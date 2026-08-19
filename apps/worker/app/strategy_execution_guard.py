from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Protocol

import psycopg

from app.jobs import WorkerJobEnvelope

MAX_STRATEGY_ALLOCATION_PCT = 10.0
MAX_STRATEGY_DRAWDOWN_PCT = 30.0


class StrategyExecutionBlockedError(RuntimeError):
    """Raised when a queued paper job no longer matches an approved policy."""


class StrategyExecutionGuard(Protocol):
    def ensure_allowed(self, envelope: WorkerJobEnvelope) -> None: ...


class _Cursor(Protocol):
    def execute(self, query: str, params: object) -> None: ...

    def fetchone(self) -> tuple[object, ...] | None: ...


class PostgresStrategyExecutionGuard:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def ensure_allowed(self, envelope: WorkerJobEnvelope) -> None:
        if envelope.job_name != "paper_execution":
            return

        deployment_id = envelope.payload.get("automation_deployment_id")
        strategy_version_id = envelope.payload.get("strategy_version_id")
        policy_version = envelope.payload.get("strategy_policy_version")
        if not all(
            isinstance(value, str) and value
            for value in (deployment_id, strategy_version_id)
        ) or not isinstance(policy_version, int) or isinstance(policy_version, bool):
            raise StrategyExecutionBlockedError("STRATEGY_POLICY_CONTEXT_REQUIRED")

        strategy_id = _strategy_id_from_version_id(strategy_version_id)
        with psycopg.connect(self.database_url, connect_timeout=2) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select strategy_version_id, environment, status
                    from automation_deployments
                    where id = %s
                      and platform_account_id = %s
                    limit 1
                    """,
                    (deployment_id, envelope.platform_account_id),
                )
                deployment_row = cursor.fetchone()
                if deployment_row is None:
                    raise StrategyExecutionBlockedError(
                        "AUTOMATION_DEPLOYMENT_NOT_FOUND"
                    )
                deployed_version_id, environment, deployment_status = deployment_row
                if deployed_version_id != strategy_version_id:
                    raise StrategyExecutionBlockedError(
                        "AUTOMATION_DEPLOYMENT_STRATEGY_MISMATCH"
                    )
                if environment != "paper" or deployment_status != "active":
                    raise StrategyExecutionBlockedError(
                        "AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE"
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
                    """,
                    (envelope.platform_account_id, strategy_id),
                )
                row = cursor.fetchone()
                if row is None:
                    raise StrategyExecutionBlockedError(
                        "STRATEGY_POLICY_VERSION_NOT_FOUND"
                    )
                latest_policy_version, lifecycle, execution_version_id, policy = row
                if latest_policy_version != policy_version:
                    raise StrategyExecutionBlockedError("STRATEGY_POLICY_VERSION_STALE")
                if lifecycle not in {"approved", "pilot", "active"}:
                    raise StrategyExecutionBlockedError(
                        "STRATEGY_LIFECYCLE_NOT_EXECUTABLE"
                    )
                if execution_version_id != strategy_version_id:
                    raise StrategyExecutionBlockedError(
                        "STRATEGY_EXECUTION_VERSION_STALE"
                    )
                _ensure_current_risk_limits(
                    cursor,
                    envelope.platform_account_id,
                    policy,
                )


def _ensure_current_risk_limits(
    cursor: _Cursor,
    platform_account_id: str,
    policy: object,
) -> None:
    cursor.execute(
        """
        select policy
        from risk_policy_versions
        where platform_account_id = %s
          and status = 'active'
        order by version_number desc
        limit 1
        """,
        (platform_account_id,),
    )
    row = cursor.fetchone()
    if row is None or not isinstance(row[0], Mapping):
        raise StrategyExecutionBlockedError("RISK_POLICY_CONTEXT_REQUIRED")
    risk_policy = row[0]

    limits: dict[str, float] = {}
    for field in (
        "cash_buffer_pct",
        "max_single_position_pct",
        "max_strategy_allocation_pct",
    ):
        value = risk_policy.get(field)
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(float(value))
            or value < 0
            or value > 100
        ):
            raise StrategyExecutionBlockedError("RISK_POLICY_CONTEXT_INVALID")
        limits[field] = float(value)

    drawdown_limit = risk_policy.get(
        "max_strategy_drawdown_pct",
        MAX_STRATEGY_DRAWDOWN_PCT,
    )
    if (
        isinstance(drawdown_limit, bool)
        or not isinstance(drawdown_limit, int | float)
        or not math.isfinite(float(drawdown_limit))
        or drawdown_limit < 0
        or drawdown_limit > MAX_STRATEGY_DRAWDOWN_PCT
    ):
        raise StrategyExecutionBlockedError("RISK_POLICY_CONTEXT_INVALID")
    limits["max_strategy_allocation_pct"] = min(
        limits["max_strategy_allocation_pct"],
        MAX_STRATEGY_ALLOCATION_PCT,
    )

    if not isinstance(policy, Mapping):
        raise StrategyExecutionBlockedError("STRATEGY_POLICY_CONTEXT_INVALID")
    allocations = policy.get("position_size_by_symbol")
    if not isinstance(allocations, Mapping) or not allocations:
        raise StrategyExecutionBlockedError("STRATEGY_POLICY_CONTEXT_INVALID")

    total_allocation = 0.0
    for symbol, allocation in allocations.items():
        if (
            not isinstance(symbol, str)
            or not symbol
            or isinstance(allocation, bool)
            or not isinstance(allocation, int | float)
            or not math.isfinite(float(allocation))
            or allocation < 0
        ):
            raise StrategyExecutionBlockedError("STRATEGY_POLICY_CONTEXT_INVALID")
        allocation_value = float(allocation)
        if allocation_value > limits["max_single_position_pct"]:
            raise StrategyExecutionBlockedError("RISK_POLICY_LIMIT_EXCEEDED")
        total_allocation += allocation_value

    if total_allocation > limits["max_strategy_allocation_pct"]:
        raise StrategyExecutionBlockedError("RISK_POLICY_LIMIT_EXCEEDED")
    if 100 - total_allocation < limits["cash_buffer_pct"]:
        raise StrategyExecutionBlockedError("RISK_POLICY_LIMIT_EXCEEDED")


def _strategy_id_from_version_id(strategy_version_id: str) -> str:
    base_version = re.sub(r"-policy-v\d+$", "", strategy_version_id)
    if "-v" not in base_version:
        return base_version
    return base_version.rsplit("-v", maxsplit=1)[0]
