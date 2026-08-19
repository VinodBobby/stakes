from __future__ import annotations

import re
from typing import Protocol

import psycopg

from app.jobs import WorkerJobEnvelope


class StrategyExecutionBlockedError(RuntimeError):
    """Raised when a queued paper job no longer matches an approved policy."""


class StrategyExecutionGuard(Protocol):
    def ensure_allowed(self, envelope: WorkerJobEnvelope) -> None: ...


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
                           policy->>'execution_version_id'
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
            raise StrategyExecutionBlockedError("STRATEGY_POLICY_VERSION_NOT_FOUND")
        latest_policy_version, lifecycle, execution_version_id = row
        if latest_policy_version != policy_version:
            raise StrategyExecutionBlockedError("STRATEGY_POLICY_VERSION_STALE")
        if lifecycle not in {"approved", "pilot", "active"}:
            raise StrategyExecutionBlockedError("STRATEGY_LIFECYCLE_NOT_EXECUTABLE")
        if execution_version_id != strategy_version_id:
            raise StrategyExecutionBlockedError("STRATEGY_EXECUTION_VERSION_STALE")


def _strategy_id_from_version_id(strategy_version_id: str) -> str:
    base_version = re.sub(r"-policy-v\d+$", "", strategy_version_id)
    if "-v" not in base_version:
        return base_version
    return base_version.rsplit("-v", maxsplit=1)[0]
