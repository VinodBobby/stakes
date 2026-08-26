from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_execution_policy import (
    ExecutionPolicyContext,
    ExecutionPolicyDecision,
    evaluate_execution_policy,
)
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope
from app.kill_switch import KillSwitchStateReader, KillSwitchUnavailableError

MAX_STRATEGY_ALLOCATION_PCT = 10.0
MAX_STRATEGY_DRAWDOWN_PCT = 30.0
REQUIRED_RELEASE_GATE_CHECK_IDS = frozenset(
    {
        "provider_capability",
        "account_portfolio_truth",
        "strategy_evidence",
        "risk_limits",
        "execution_controls",
        "monitoring_incident_response",
        "rollback_kill_switch",
        "operator_ownership",
    }
)


class StrategyExecutionBlockedError(RuntimeError):
    """Raised when a queued execution no longer meets safety controls."""

    def __init__(
        self,
        message: str,
        *,
        policy_decision: ExecutionPolicyDecision | None = None,
    ) -> None:
        self.policy_decision = policy_decision
        super().__init__(message)


class StrategyExecutionGuard(Protocol):
    def ensure_allowed(self, envelope: WorkerJobEnvelope) -> None: ...


class _Cursor(Protocol):
    def execute(self, query: str, params: object) -> None: ...

    def fetchone(self) -> tuple[object, ...] | None: ...


class PostgresStrategyExecutionGuard:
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

    def ensure_allowed(self, envelope: WorkerJobEnvelope) -> None:
        try:
            self._ensure_allowed(envelope)
        except StrategyExecutionBlockedError as error:
            if error.policy_decision is not None:
                raise
            decision = _context_blocked_policy_decision(
                envelope,
                str(error),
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

    def _ensure_allowed(self, envelope: WorkerJobEnvelope) -> None:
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
        connection_context = (
            self.pool.connection()
            if self.pool is not None
            else psycopg.connect(self.database_url, connect_timeout=2)
        )
        with connection_context as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select strategy_version_id, environment, status,
                           connected_broker_account_id, deployment_config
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
                (
                    deployed_version_id,
                    environment,
                    deployment_status,
                    connected_financial_account_id,
                    deployment_config,
                ) = deployment_row
                if deployed_version_id != strategy_version_id:
                    raise StrategyExecutionBlockedError(
                        "AUTOMATION_DEPLOYMENT_STRATEGY_MISMATCH"
                    )
                if deployment_status != "active":
                    raise StrategyExecutionBlockedError(
                        "AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE"
                    )
                if environment == "live":
                    policy = _load_current_strategy_policy(
                        cursor,
                        envelope.platform_account_id,
                        strategy_id,
                        strategy_version_id,
                        policy_version,
                    )
                    _ensure_pilot_enrollment_allowed(
                        cursor,
                        envelope,
                        connected_financial_account_id,
                        strategy_version_id,
                        strategy_id=strategy_id,
                        policy=policy,
                        deployment_config=deployment_config,
                        database_url=self.database_url,
                        pool=self.pool,
                    )
                    raise StrategyExecutionBlockedError("LIVE_EXECUTION_DISABLED")
                if environment != "paper":
                    raise StrategyExecutionBlockedError("PAPER_EXECUTION_REQUIRED")
                policy = _load_current_strategy_policy(
                    cursor,
                    envelope.platform_account_id,
                    strategy_id,
                    strategy_version_id,
                    policy_version,
                )
                kill_switch_error: str | None = None
                try:
                    if self.kill_switch_reader is None:
                        raise KillSwitchUnavailableError(
                            "WORKER_KILL_SWITCH_READER_REQUIRED"
                        )
                    kill_switch = self.kill_switch_reader.read_state(
                        envelope.platform_account_id
                    )
                except KillSwitchUnavailableError as error:
                    kill_switch = "unknown"
                    kill_switch_error = str(error)
                risk_failure_code: str | None = None
                try:
                    risk_context = _ensure_current_risk_limits(
                        cursor,
                        envelope.platform_account_id,
                        strategy_id,
                        connected_financial_account_id,
                        policy,
                        deployment_config,
                    )
                    risk_snapshot = risk_context.get("snapshot")
                except StrategyExecutionBlockedError as error:
                    risk_failure_code = str(error)
                    risk_snapshot = _latest_risk_snapshot(
                        cursor,
                        envelope,
                        connected_financial_account_id,
                    )
                if not isinstance(risk_snapshot, Mapping):
                    risk_snapshot = {}
                available_capabilities = _capabilities(
                    risk_snapshot.get("broker_capabilities")
                )
                execution_mode = envelope.payload.get("mode")
                policy_decision = evaluate_execution_policy(
                    ExecutionPolicyContext(
                        action="scheduled_execution",
                        platform_account_id=envelope.platform_account_id,
                        kill_switch=kill_switch,
                        lifecycle=(
                            policy.get("lifecycle", "approved")
                            if isinstance(policy, Mapping)
                            else "approved"
                        ),
                        available_capabilities=available_capabilities,
                        required_capabilities=("order_submit", "paper_trading"),
                        freshness_status=risk_snapshot.get("freshness_status"),
                        reconciliation_status=risk_snapshot.get(
                            "reconciliation_status"
                        ),
                        sync_status=risk_snapshot.get("sync_status"),
                        permission_granted=(deployment_status == "active"),
                        environment=environment,
                        execution_mode=(
                            execution_mode
                            if isinstance(execution_mode, str)
                            else None
                        ),
                        risk_allowed=risk_failure_code is None,
                        risk_reason_codes=(
                            (risk_failure_code,)
                            if risk_failure_code is not None
                            else ()
                        ),
                        require_execution_mode=True,
                        freshness_reason_code="PORTFOLIO_RISK_DATA_NOT_ELIGIBLE",
                        environment_reason_code="PAPER_PROVIDER_ENVIRONMENT_REQUIRED",
                        audit_context=(
                            {
                                **(
                                    {"kill_switch_error": kill_switch_error}
                                    if kill_switch_error is not None
                                    else {}
                                ),
                                **(
                                    {"risk_failure_code": risk_failure_code}
                                    if risk_failure_code is not None
                                    else {}
                                ),
                            }
                            or None
                        ),
                    )
                )
                if not policy_decision.allowed:
                    raise StrategyExecutionBlockedError(
                        policy_decision.reason_code,
                        policy_decision=policy_decision,
                    )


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
            action="scheduled_execution",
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
                "source": "strategy_execution_guard",
                "context_failure": reason_code,
            },
        )
    )


def _capabilities(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list | tuple) or any(
        not isinstance(capability, str) or not capability
        for capability in value
    ):
        return None
    return tuple(value)


def _latest_risk_snapshot(
    cursor: _Cursor,
    envelope: WorkerJobEnvelope,
    connected_financial_account_id: object,
) -> Mapping[str, object] | None:
    cursor.execute(
        """
        select snapshot_payload
        from portfolio_snapshots
        where platform_account_id = %s
          and connected_financial_account_id = %s
        order by sync_started_at desc nulls last, as_of desc, id
        limit 1
        """,
        (
            envelope.platform_account_id,
            connected_financial_account_id,
        ),
    )
    row = cursor.fetchone()
    return row[0] if row is not None and isinstance(row[0], Mapping) else None


def _load_current_strategy_policy(
    cursor: _Cursor,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    policy_version: int,
) -> object:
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
        (platform_account_id, strategy_id),
    )
    row = cursor.fetchone()
    if row is None:
        raise StrategyExecutionBlockedError("STRATEGY_POLICY_VERSION_NOT_FOUND")
    latest_policy_version, lifecycle, execution_version_id, policy = row
    if latest_policy_version != policy_version:
        raise StrategyExecutionBlockedError("STRATEGY_POLICY_VERSION_STALE")
    if lifecycle not in {"approved", "pilot", "active"}:
        raise StrategyExecutionBlockedError("STRATEGY_LIFECYCLE_NOT_EXECUTABLE")
    if execution_version_id != strategy_version_id:
        raise StrategyExecutionBlockedError("STRATEGY_EXECUTION_VERSION_STALE")
    if not isinstance(policy, Mapping):
        raise StrategyExecutionBlockedError("STRATEGY_POLICY_CONTEXT_INVALID")
    return {**policy, "lifecycle": lifecycle}


def _ensure_pilot_enrollment_allowed(
    cursor: _Cursor,
    envelope: WorkerJobEnvelope,
    connected_financial_account_id: object,
    strategy_version_id: str,
    *,
    strategy_id: str,
    policy: object,
    deployment_config: object,
    database_url: str,
    pool: PostgresConnectionPool | None = None,
) -> None:
    if (
        not isinstance(connected_financial_account_id, str)
        or not connected_financial_account_id
    ):
        raise StrategyExecutionBlockedError("PILOT_ACCOUNT_SCOPE_REQUIRED")

    cursor.execute(
        """
        select id,
               status,
               connected_financial_account_ids,
               strategy_version_ids,
               expires_at,
               capital_limit_usd,
               max_strategy_allocation_pct,
               max_drawdown_pct,
               account_limits,
               release_gate_evidence,
               approval_fingerprint
        from pilot_enrollments
        where platform_account_id = %s
          and status = 'active'
          and connected_financial_account_ids @> %s::jsonb
          and strategy_version_ids @> %s::jsonb
        order by updated_at desc, id desc
        limit 1
        """,
        (
            envelope.platform_account_id,
            json.dumps([connected_financial_account_id]),
            json.dumps([strategy_version_id]),
        ),
    )
    enrollment_row = cursor.fetchone()
    if enrollment_row is None:
        raise StrategyExecutionBlockedError("PILOT_ENROLLMENT_REQUIRED")
    if len(enrollment_row) >= 11:
        (
            enrollment_id,
            enrollment_status,
            account_ids,
            strategy_ids,
            expires_at,
            capital_limit_usd,
            max_strategy_allocation_pct,
            max_drawdown_pct,
            account_limits,
            release_gate_evidence,
            approval_fingerprint,
        ) = enrollment_row[:11]
    elif len(enrollment_row) == 9:
        (
            enrollment_id,
            enrollment_status,
            account_ids,
            strategy_ids,
            expires_at,
            capital_limit_usd,
            max_strategy_allocation_pct,
            max_drawdown_pct,
            approval_fingerprint,
        ) = enrollment_row
        account_limits = None
        release_gate_evidence = None
    else:
        raise StrategyExecutionBlockedError("PILOT_ENROLLMENT_RECORD_INVALID")
    if not _is_current_timestamp(expires_at):
        _persist_worker_expiry(
            database_url,
            envelope.platform_account_id,
            str(enrollment_id),
            expires_at,
            str(approval_fingerprint),
            pool=pool,
        )
        raise StrategyExecutionBlockedError("PILOT_ENROLLMENT_EXPIRED")
    if (
        not isinstance(account_ids, list)
        or connected_financial_account_id not in account_ids
    ):
        raise StrategyExecutionBlockedError("PILOT_ACCOUNT_SCOPE_OUT_OF_RANGE")
    if not isinstance(strategy_ids, list) or strategy_version_id not in strategy_ids:
        raise StrategyExecutionBlockedError("PILOT_STRATEGY_SCOPE_OUT_OF_RANGE")

    account_limit = _account_limit_for(account_limits, connected_financial_account_id)
    if not isinstance(account_limits, list) or account_limit is None:
        raise StrategyExecutionBlockedError("PILOT_ACCOUNT_LIMIT_MISSING")
    account_capital_limit = (
        account_limit.get("max_capital_usd")
        if account_limit is not None
        else capital_limit_usd
    )
    account_allocation_limit = (
        account_limit.get("max_strategy_allocation_pct")
        if account_limit is not None
        else max_strategy_allocation_pct
    )
    account_drawdown_limit = (
        account_limit.get("max_drawdown_pct")
        if account_limit is not None
        else max_drawdown_pct
    )

    _validate_release_gate_evidence(
        release_gate_evidence,
        str(approval_fingerprint),
        envelope.platform_account_id,
        connected_financial_account_id,
        strategy_version_id,
    )

    # RedisQueueConsumer already checks the Supabase-owned kill-switch store.
    # Keep this Postgres guard focused on application-owned execution state.
    cursor.execute(
        """
        select account_payload,
               freshness_status,
               reconciliation_status,
               sync_status
        from connected_financial_accounts
        where platform_account_id = %s
          and connected_financial_account_id = %s
        limit 1
        """,
        (envelope.platform_account_id, connected_financial_account_id),
    )
    account_row = cursor.fetchone()
    account_payload = account_row[0] if account_row else None
    if not isinstance(account_payload, Mapping):
        raise StrategyExecutionBlockedError("PILOT_CONNECTED_ACCOUNT_NOT_FOUND")
    if account_payload.get("kind") != "live_executable":
        raise StrategyExecutionBlockedError("PILOT_LIVE_ACCOUNT_REQUIRED")
    if account_payload.get("status") != "active":
        raise StrategyExecutionBlockedError("PILOT_ACCOUNT_INACTIVE")
    if account_payload.get("provider") != "Alpaca":
        raise StrategyExecutionBlockedError("PILOT_PROVIDER_NOT_ALLOWED")
    capabilities = account_payload.get("capabilities")
    if not isinstance(capabilities, list) or "order_submit" not in capabilities:
        raise StrategyExecutionBlockedError("PILOT_ORDER_SUBMIT_CAPABILITY_REQUIRED")
    if (
        account_row is None
        or len(account_row) < 4
        or account_row[1] != "fresh"
        or account_row[2] != "reconciled"
        or account_row[3] != "synced"
    ):
        raise StrategyExecutionBlockedError("PILOT_RECONCILIATION_BLOCKED")

    cursor.execute(
        """
        select snapshot_payload
        from portfolio_snapshots
        where platform_account_id = %s
          and connected_financial_account_id = %s
        order by sync_started_at desc nulls last, as_of desc, id
        limit 1
        """,
        (envelope.platform_account_id, connected_financial_account_id),
    )
    snapshot_row = cursor.fetchone()
    if snapshot_row is None or not isinstance(snapshot_row[0], Mapping):
        raise StrategyExecutionBlockedError("PILOT_RECONCILIATION_BLOCKED")
    snapshot = snapshot_row[0]
    if (
        snapshot.get("freshness_status") != "fresh"
        or snapshot.get("reconciliation_status") != "reconciled"
        or snapshot.get("sync_status") not in {"succeeded", "synced"}
    ):
        raise StrategyExecutionBlockedError("PILOT_RECONCILIATION_BLOCKED")
    cursor.execute(
        """
        select
          exists(
            select 1
            from (
              select distinct on (recovery_id) status
              from paper_order_recovery_events
              where platform_account_id = %s
              order by recovery_id, event_sequence desc
            ) latest_recovery
            where latest_recovery.status = 'open'
          ),
          exists(
            select 1
            from paper_orders
            where platform_account_id = %s
              and (
                provider_order_id is null
                or status = 'rejected'
                or reconciled_at is null
              )
          )
        """,
        (envelope.platform_account_id, envelope.platform_account_id),
    )
    reconciliation_row = cursor.fetchone()
    if reconciliation_row and any(bool(value) for value in reconciliation_row[:2]):
        raise StrategyExecutionBlockedError("PILOT_RECONCILIATION_BLOCKED")

    payload = envelope.payload
    deployment_values = (
        deployment_config if isinstance(deployment_config, Mapping) else {}
    )
    requested_capital = payload.get("pilot_capital_limit_usd")
    if requested_capital is None:
        requested_capital = _deployment_allocation_usd(
            deployment_values.get("allocation"),
            snapshot.get("total_equity"),
        )
    if _exceeds_limit(requested_capital, account_capital_limit):
        raise StrategyExecutionBlockedError("PILOT_CAPITAL_LIMIT_EXCEEDED")
    caps = payload.get("caps")
    if not isinstance(caps, Mapping):
        raise StrategyExecutionBlockedError("PILOT_EXECUTION_CAPS_REQUIRED")
    requested_order_notional = caps.get("max_notional_per_order")
    if _exceeds_limit(requested_order_notional, account_capital_limit):
        raise StrategyExecutionBlockedError("PILOT_NOTIONAL_LIMIT_EXCEEDED")
    requested_daily_notional = caps.get("max_daily_notional")
    if _exceeds_limit(requested_daily_notional, account_capital_limit):
        raise StrategyExecutionBlockedError("PILOT_DAILY_NOTIONAL_LIMIT_EXCEEDED")
    total_equity = snapshot.get("total_equity")
    if (
        isinstance(total_equity, bool)
        or not isinstance(total_equity, int | float)
        or not math.isfinite(float(total_equity))
        or float(total_equity) <= 0
    ):
        raise StrategyExecutionBlockedError("PILOT_CAPITAL_CONTEXT_INVALID")
    requested_allocation = float(requested_capital) / float(total_equity) * 100
    if _exceeds_limit(requested_allocation, account_allocation_limit):
        raise StrategyExecutionBlockedError("PILOT_ALLOCATION_LIMIT_EXCEEDED")
    if not isinstance(policy, Mapping):
        raise StrategyExecutionBlockedError("PILOT_STRATEGY_POLICY_REQUIRED")
    allocations = policy.get("position_size_by_symbol")
    if not isinstance(allocations, Mapping) or not allocations:
        raise StrategyExecutionBlockedError("PILOT_STRATEGY_POLICY_REQUIRED")
    strategy_symbols = {
        symbol.upper() for symbol in allocations if isinstance(symbol, str)
    }
    holdings = snapshot.get("holdings")
    if not isinstance(holdings, list):
        raise StrategyExecutionBlockedError("PILOT_DRAWDOWN_CONTEXT_REQUIRED")
    requested_drawdown = _live_strategy_drawdown_pct(holdings, strategy_symbols)
    if requested_drawdown is None or _exceeds_limit(
        requested_drawdown,
        account_drawdown_limit,
    ):
        raise StrategyExecutionBlockedError("PILOT_DRAWDOWN_LIMIT_EXCEEDED")

    cursor.execute(
        """
        select metadata, created_at
        from audit_events
        where platform_account_id = %s
          and action = 'release.gate_signed_off'
          and resource_type = 'release_gate'
        order by created_at desc, id desc
        limit 1
        """,
        (envelope.platform_account_id,),
    )
    approval_row = cursor.fetchone()
    approval = approval_row[0] if approval_row else None
    if (
        not isinstance(approval, Mapping)
        or approval.get("outcome") != "succeeded"
        or approval.get("evidence_fingerprint") != approval_fingerprint
    ):
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    _ensure_current_release_evidence(
        cursor,
        envelope.platform_account_id,
        approval,
        approval_row[1] if approval_row and len(approval_row) > 1 else None,
    )


def _account_limit_for(
    account_limits: object,
    connected_financial_account_id: str,
) -> Mapping[str, object] | None:
    if not isinstance(account_limits, list):
        return None
    return next(
        (
            item
            for item in account_limits
            if isinstance(item, Mapping)
            and item.get("connected_financial_account_id")
            == connected_financial_account_id
        ),
        None,
    )


def _validate_release_gate_evidence(
    evidence: object,
    approval_fingerprint: str,
    platform_account_id: str,
    connected_financial_account_id: str,
    strategy_version_id: str,
) -> None:
    if not isinstance(evidence, Mapping):
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    if evidence.get("platform_account_id") != platform_account_id:
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    if evidence.get("status") != "ready":
        raise StrategyExecutionBlockedError("PILOT_RELEASE_GATES_BLOCKED")
    scope = evidence.get("scope")
    checks = evidence.get("checks")
    if not isinstance(scope, Mapping) or not isinstance(checks, list):
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    check_ids = [
        check.get("id")
        for check in checks
        if isinstance(check, Mapping)
    ]
    if (
        len(check_ids) != len(checks)
        or not all(isinstance(check_id, str) for check_id in check_ids)
        or len(set(check_ids)) != len(check_ids)
        or set(check_ids) != REQUIRED_RELEASE_GATE_CHECK_IDS
    ):
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    account_ids = scope.get("account_ids")
    strategy_ids = scope.get("strategy_ids")
    if not isinstance(account_ids, list) or not isinstance(strategy_ids, list):
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    if connected_financial_account_id not in account_ids:
        raise StrategyExecutionBlockedError("PILOT_ACCOUNT_SCOPE_OUT_OF_RANGE")
    if strategy_version_id not in strategy_ids:
        raise StrategyExecutionBlockedError("PILOT_STRATEGY_SCOPE_OUT_OF_RANGE")
    if any(
        not isinstance(check, Mapping) or check.get("decision") != "pass"
        for check in checks
    ):
        raise StrategyExecutionBlockedError("PILOT_RELEASE_GATES_BLOCKED")
    execution_check = next(
        check for check in checks if check.get("id") == "execution_controls"
    )
    execution_evidence = execution_check.get("evidence")
    if not isinstance(execution_evidence, list) or not any(
        isinstance(item, str) and item.startswith("Reconciliation: reconciled")
        for item in execution_evidence
    ):
        raise StrategyExecutionBlockedError("PILOT_RECONCILIATION_BLOCKED")
    fingerprint = hashlib.sha256(
        json.dumps(
            {"scope": scope, "checks": checks},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    if fingerprint != approval_fingerprint:
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    approval = evidence.get("approval")
    if (
        not isinstance(approval, Mapping)
        or approval.get("status") != "approved"
        or not isinstance(approval.get("approved_at"), str)
        or not isinstance(approval.get("audit_event_id"), str)
        or approval.get("evidence_fingerprint") != approval_fingerprint
    ):
        raise StrategyExecutionBlockedError("PILOT_APPROVAL_REQUIRED")


def _deployment_allocation_usd(value: object, total_equity: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value) if math.isfinite(float(value)) and value >= 0 else None
    if not isinstance(value, str):
        return None
    normalized = value.strip().replace("$", "").replace(",", "")
    try:
        parsed = float(normalized.rstrip("%"))
    except ValueError:
        return None
    if not math.isfinite(parsed) or parsed < 0:
        return None
    if normalized.endswith("%"):
        if (
            isinstance(total_equity, bool)
            or not isinstance(total_equity, int | float)
            or not math.isfinite(float(total_equity))
            or total_equity < 0
        ):
            return None
        return float(total_equity) * parsed / 100
    return parsed


def _persist_worker_expiry(
    database_url: str,
    platform_account_id: str,
    enrollment_id: str,
    expires_at: object,
    approval_fingerprint: str,
    *,
    pool: PostgresConnectionPool | None = None,
) -> None:
    """Persist expiry before attempting its audit, so audit retries are durable."""
    expiry_key = _expiry_idempotency_key(expires_at)
    transition_id = _transition_id(
        platform_account_id,
        enrollment_id,
        "expired",
        expiry_key,
    )

    connection_context = (
        pool.connection()
        if pool is not None
        else psycopg.connect(database_url, connect_timeout=2)
    )
    with connection_context as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                select audit_payload, audit_recorded
                from pilot_enrollment_transitions
                where platform_account_id = %s
                  and enrollment_id = %s
                  and transition = 'expired'
                  and idempotency_key = %s
                limit 1
                """,
                (platform_account_id, enrollment_id, expiry_key),
            )
            transition_row = cursor.fetchone()
            if transition_row is None:
                cursor.execute(
                    """
                    select status
                    from pilot_enrollments
                    where platform_account_id = %s and id = %s
                    for update
                    """,
                    (platform_account_id, enrollment_id),
                )
                enrollment_state = cursor.fetchone()
                if enrollment_state is None or enrollment_state[0] != "active":
                    return
                occurred_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
                audit_event_id = "aud-" + hashlib.sha256(
                    "|".join(
                        (
                            platform_account_id,
                            "pilot.enrollment_expired",
                            "pilot_enrollment",
                            enrollment_id,
                            "succeeded",
                            occurred_at,
                        )
                    ).encode()
                ).hexdigest()[:16]
                metadata = {
                    "audit_event_id": audit_event_id,
                    "platform_account_id": platform_account_id,
                    "actor_type": "system",
                    "actor_id": "stakes-worker",
                    "action": "pilot.enrollment_expired",
                    "object_type": "pilot_enrollment",
                    "object_id": enrollment_id,
                    "outcome": "succeeded",
                    "reason_codes": ["PILOT_ENROLLMENT_EXPIRED"],
                    "reason": (
                        "Pilot enrollment expired at its configured expiry time."
                    ),
                    "evidence_fingerprint": approval_fingerprint,
                    "test_run_id": None,
                    "request_metadata": None,
                    "idempotency_key": f"audit:{audit_event_id[4:]}",
                    "occurred_at": occurred_at,
                }
                cursor.execute(
                    """
                    insert into pilot_enrollment_transitions (
                      id,
                      platform_account_id,
                      enrollment_id,
                      transition,
                      idempotency_key,
                      audit_event_id,
                      audit_recorded,
                      audit_payload
                    )
                    values (%s, %s, %s, 'expired', %s, %s, false, %s)
                    on conflict (
                      platform_account_id, enrollment_id, transition, idempotency_key
                    ) do nothing
                    """,
                    (
                        transition_id,
                        platform_account_id,
                        enrollment_id,
                        expiry_key,
                        audit_event_id,
                        Jsonb(metadata),
                    ),
                )
                cursor.execute(
                    """
                    select audit_payload, audit_recorded
                    from pilot_enrollment_transitions
                    where platform_account_id = %s
                      and enrollment_id = %s
                      and transition = 'expired'
                      and idempotency_key = %s
                    limit 1
                    """,
                    (platform_account_id, enrollment_id, expiry_key),
                )
                transition_row = cursor.fetchone()
                if transition_row is None:
                    raise RuntimeError("PILOT_ENROLLMENT_TRANSITION_PERSISTENCE_FAILED")
                cursor.execute(
                    """
                    update pilot_enrollments
                    set status = 'expired',
                        blocker_reason_codes = %s::jsonb,
                        last_transition = 'expired',
                        last_transition_idempotency_key = %s,
                        payload = jsonb_set(
                                  jsonb_set(
                                    jsonb_set(
                                      jsonb_set(
                                        payload,
                                        '{status}',
                                        '"expired"'::jsonb,
                                        true
                                      ),
                                      '{blocker_reason_codes}',
                                      %s::jsonb,
                                      true
                                    ),
                                    '{last_transition}',
                                    '"expired"'::jsonb,
                                    true
                                  ),
                                  '{last_transition_idempotency_key}',
                                  %s::jsonb,
                                  true
                                ),
                        updated_at = now()
                    where platform_account_id = %s
                      and id = %s
                      and status = 'active'
                    returning id
                    """,
                    (
                        json.dumps(["PILOT_ENROLLMENT_EXPIRED"]),
                        expiry_key,
                        json.dumps(["PILOT_ENROLLMENT_EXPIRED"]),
                        json.dumps(expiry_key),
                        platform_account_id,
                        enrollment_id,
                    ),
                )
                if cursor.fetchone() is None:
                    return

    stored_payload = transition_row[0]
    audit_recorded = bool(transition_row[1])
    if audit_recorded or not isinstance(stored_payload, Mapping):
        return

    connection_context = (
        pool.connection()
        if pool is not None
        else psycopg.connect(database_url, connect_timeout=2)
    )
    with connection_context as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                insert into audit_events (
                  id,
                  platform_account_id,
                  supabase_user_id,
                  supabase_profile_id,
                  connected_broker_account_id,
                  broker_credential_id,
                  credential_source,
                  event_type,
                  actor_user_id,
                  action,
                  resource_type,
                  resource_id,
                  metadata,
                  created_at
                )
                values (
                  %s, %s, null, null, null, null, 'none',
                  'pilot.enrollment_expired', 'stakes-worker',
                  'pilot.enrollment_expired', 'pilot_enrollment', %s, %s, now()
                )
                on conflict (id) do nothing
                """,
                (
                    str(stored_payload["audit_event_id"]),
                    platform_account_id,
                    enrollment_id,
                    Jsonb(dict(stored_payload)),
                ),
            )
            cursor.execute(
                """
                update pilot_enrollment_transitions
                set audit_recorded = true
                where platform_account_id = %s
                  and enrollment_id = %s
                  and transition = 'expired'
                  and idempotency_key = %s
                """,
                (platform_account_id, enrollment_id, expiry_key),
            )


def _transition_id(
    platform_account_id: str,
    enrollment_id: str,
    transition: str,
    idempotency_key: str,
) -> str:
    digest = hashlib.sha256(
        f"{platform_account_id}|{enrollment_id}|{transition}|{idempotency_key}".encode()
    ).hexdigest()[:32]
    return f"pilot-transition-{digest}"


def _expiry_idempotency_key(expires_at: object) -> str:
    timestamp = _parse_timestamp(expires_at)
    if timestamp is None:
        raise StrategyExecutionBlockedError("PILOT_ENROLLMENT_EXPIRY_INVALID")
    return f"expiry:{timestamp.astimezone(UTC).isoformat().replace('+00:00', 'Z')}"


def _ensure_current_release_evidence(
    cursor: _Cursor,
    platform_account_id: str,
    approval: object,
    approval_created_at: object,
) -> None:
    """Fail closed when durable release-gate inputs changed after sign-off."""
    if not isinstance(approval, Mapping):
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")
    approval_time = _parse_timestamp(
        approval.get("occurred_at") or approval_created_at
    )
    if approval_time is None:
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")

    try:
        cursor.execute(
            """
            select max(source_updated_at)
            from (
              select max(updated_at) as source_updated_at
              from connected_financial_accounts
              where platform_account_id = %s
              union all
              select max(updated_at)
              from portfolio_snapshots
              where platform_account_id = %s
              union all
              select max(updated_at)
              from strategy_policy_versions
              where platform_account_id = %s
              union all
              select max(created_at)
              from strategy_policy_events
              where platform_account_id = %s
              union all
              select max(created_at)
              from risk_policy_versions
              where platform_account_id = %s
              union all
              select max(created_at)
              from risk_limit_overrides
              where platform_account_id = %s
              union all
              select max(coalesce(completed_at, created_at))
              from backtest_runs
              where platform_account_id = %s
              union all
              select max(created_at)
              from paper_order_recovery_events
              where platform_account_id = %s
              union all
              select max(coalesce(reconciled_at, filled_at, submitted_at))
              from paper_orders
              where platform_account_id = %s
              union all
              select max(updated_at)
              from worker_jobs
              where platform_account_id = %s
                and status = 'failed'
              union all
              select max(updated_at)
              from retention_policies
              where platform_account_id = %s
            ) source_versions
            """,
            (
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
                platform_account_id,
            ),
        )
    except psycopg.Error as error:
        raise StrategyExecutionBlockedError(
            "PILOT_RELEASE_EVIDENCE_UNAVAILABLE"
        ) from error
    source_row = cursor.fetchone()
    if source_row is None or source_row[0] is None:
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_UNAVAILABLE")
    latest_source_update = _parse_timestamp(source_row[0])
    if latest_source_update is None:
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_UNAVAILABLE")
    if latest_source_update > approval_time:
        raise StrategyExecutionBlockedError("PILOT_RELEASE_EVIDENCE_STALE")


def _parse_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return None


def _is_current_timestamp(value: object) -> bool:
    if isinstance(value, datetime):
        timestamp = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return timestamp > datetime.now(UTC)
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return timestamp > datetime.now(UTC)
        except ValueError:
            return False
    return False


def _exceeds_limit(value: object, limit: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return True
    try:
        value_number = float(value)
        limit_value = float(limit)
    except (TypeError, ValueError):
        return True
    return (
        not math.isfinite(value_number)
        or not math.isfinite(limit_value)
        or value_number < 0
        or value_number > limit_value
    )


def _ensure_current_risk_limits(
    cursor: _Cursor,
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: object,
    policy: object,
    deployment_config: object,
    *,
    risk_policy: Mapping[str, object] | None = None,
) -> dict[str, object]:
    if (
        not isinstance(connected_financial_account_id, str)
        or not connected_financial_account_id
    ):
        raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_REQUIRED")
    if risk_policy is None:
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

    cursor.execute(
        """
        select snapshot_payload
        from portfolio_snapshots
        where platform_account_id = %s
          and connected_financial_account_id = %s
        order by sync_started_at desc nulls last, as_of desc, id
        limit 1
        """,
        (platform_account_id, connected_financial_account_id),
    )
    snapshot_row = cursor.fetchone()
    if snapshot_row is None or not isinstance(snapshot_row[0], Mapping):
        raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_REQUIRED")
    snapshot = snapshot_row[0]
    if (
        snapshot.get("freshness_status") != "fresh"
        or snapshot.get("reconciliation_status") != "reconciled"
        or snapshot.get("sync_status") != "succeeded"
    ):
        raise StrategyExecutionBlockedError("PORTFOLIO_RISK_DATA_NOT_ELIGIBLE")
    if snapshot.get("provider_environment") != "paper":
        raise StrategyExecutionBlockedError("PAPER_PROVIDER_ENVIRONMENT_REQUIRED")
    cursor.execute(
        """
        select coalesce(
                 jsonb_agg(snapshot_payload order by sync_started_at desc nulls last,
                           as_of desc, id),
                 '[]'::jsonb
               )
        from portfolio_snapshots
        where platform_account_id = %s
        """,
        (platform_account_id,),
    )
    aggregate_row = cursor.fetchone()
    if aggregate_row is None or not isinstance(aggregate_row[0], list):
        raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_REQUIRED")
    aggregate_snapshots = aggregate_row[0]
    if not aggregate_snapshots or any(
        not isinstance(aggregate_snapshot, Mapping)
        for aggregate_snapshot in aggregate_snapshots
    ):
        raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_REQUIRED")
    for aggregate_snapshot in aggregate_snapshots:
        if (
            aggregate_snapshot.get("freshness_status") != "fresh"
            or aggregate_snapshot.get("reconciliation_status") != "reconciled"
            or aggregate_snapshot.get("sync_status") != "succeeded"
        ):
            raise StrategyExecutionBlockedError("PORTFOLIO_RISK_DATA_NOT_ELIGIBLE")
    total_equity = snapshot.get("total_equity")
    holdings = snapshot.get("holdings")
    if (
        isinstance(total_equity, bool)
        or not isinstance(total_equity, int | float)
        or not math.isfinite(float(total_equity))
        or total_equity <= 0
        or not isinstance(holdings, list)
    ):
        raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
    strategy_symbols = {symbol.upper() for symbol in allocations}
    current_strategy_value = 0.0
    for holding in holdings:
        if not isinstance(holding, Mapping):
            raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
        symbol = holding.get("symbol")
        market_value = holding.get("market_value")
        if not isinstance(symbol, str):
            raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
        if symbol.upper() in strategy_symbols:
            if (
                not isinstance(market_value, int | float)
                or isinstance(market_value, bool)
                or not math.isfinite(float(market_value))
                or market_value < 0
            ):
                raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
            current_strategy_value += float(market_value)
    current_allocation_pct = current_strategy_value / float(total_equity) * 100

    aggregate_total_equity = 0.0
    aggregate_strategy_value = 0.0
    aggregate_holdings: list[object] = []
    for aggregate_snapshot in aggregate_snapshots:
        aggregate_equity = aggregate_snapshot.get("total_equity")
        aggregate_snapshot_holdings = aggregate_snapshot.get("holdings")
        if (
            isinstance(aggregate_equity, bool)
            or not isinstance(aggregate_equity, int | float)
            or not math.isfinite(float(aggregate_equity))
            or aggregate_equity <= 0
            or not isinstance(aggregate_snapshot_holdings, list)
        ):
            raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
        aggregate_total_equity += float(aggregate_equity)
        aggregate_holdings.extend(aggregate_snapshot_holdings)
        for holding in aggregate_snapshot_holdings:
            if not isinstance(holding, Mapping):
                raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
            symbol = holding.get("symbol")
            market_value = holding.get("market_value")
            if not isinstance(symbol, str):
                raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
            if symbol.upper() in strategy_symbols:
                if (
                    not isinstance(market_value, int | float)
                    or isinstance(market_value, bool)
                    or not math.isfinite(float(market_value))
                    or market_value < 0
                ):
                    raise StrategyExecutionBlockedError(
                        "PORTFOLIO_RISK_CONTEXT_INVALID"
                    )
                aggregate_strategy_value += float(market_value)
    if aggregate_total_equity <= 0:
        raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
    aggregate_allocation_pct = (
        aggregate_strategy_value / aggregate_total_equity * 100
    )

    drawdown_pct = _live_strategy_drawdown_pct(holdings, strategy_symbols)
    if drawdown_pct is None:
        raise StrategyExecutionBlockedError("STRATEGY_DRAWDOWN_CONTEXT_REQUIRED")
    aggregate_drawdown_pct = _live_strategy_drawdown_pct(
        aggregate_holdings,
        strategy_symbols,
    )
    if aggregate_drawdown_pct is None:
        raise StrategyExecutionBlockedError("STRATEGY_DRAWDOWN_CONTEXT_REQUIRED")

    cursor.execute(
        """
        select
          exists(
            select 1
            from risk_limit_overrides
            where platform_account_id = %s
              and strategy_id = %s
              and scope in ('allocation', 'both')
              and expires_at > now()
              and connected_financial_account_id is null
          ),
          exists(
            select 1
            from risk_limit_overrides
            where platform_account_id = %s
              and strategy_id = %s
              and scope in ('drawdown', 'both')
              and expires_at > now()
              and connected_financial_account_id is null
          ),
          exists(
            select 1
            from risk_limit_overrides
            where platform_account_id = %s
              and strategy_id = %s
              and scope in ('allocation', 'both')
              and expires_at > now()
              and connected_financial_account_id = %s
          ),
          exists(
            select 1
            from risk_limit_overrides
            where platform_account_id = %s
              and strategy_id = %s
              and scope in ('drawdown', 'both')
              and expires_at > now()
              and connected_financial_account_id = %s
          ),
          exists(
            select 1
            from (
              select distinct on (recovery_id) status
              from paper_order_recovery_events
              where platform_account_id = %s
              order by recovery_id, event_sequence desc
            ) latest_recovery
            where latest_recovery.status = 'open'
          )
        """,
        (
            platform_account_id,
            strategy_id,
            platform_account_id,
            strategy_id,
            platform_account_id,
            strategy_id,
            connected_financial_account_id,
            platform_account_id,
            strategy_id,
            connected_financial_account_id,
            platform_account_id,
        ),
    )
    override_row = cursor.fetchone()
    global_allocation_override = bool(override_row and override_row[0])
    global_drawdown_override = bool(override_row and override_row[1])
    account_allocation_override = bool(
        override_row and len(override_row) > 2 and override_row[2]
    )
    account_drawdown_override = bool(
        override_row and len(override_row) > 3 and override_row[3]
    )
    unresolved_recovery = bool(
        override_row and len(override_row) > 4 and override_row[4]
    )
    if unresolved_recovery:
        raise StrategyExecutionBlockedError("PAPER_ORDER_RECOVERY_UNRESOLVED")
    allocation_override = global_allocation_override or account_allocation_override
    drawdown_override = global_drawdown_override or account_drawdown_override
    if (
        current_allocation_pct > limits["max_strategy_allocation_pct"]
        and not allocation_override
    ):
        raise StrategyExecutionBlockedError("RISK_POLICY_LIMIT_EXCEEDED")
    if float(drawdown_pct) > float(drawdown_limit) and not drawdown_override:
        raise StrategyExecutionBlockedError("RISK_POLICY_LIMIT_EXCEEDED")
    if (
        aggregate_allocation_pct > limits["max_strategy_allocation_pct"]
        and not global_allocation_override
    ):
        raise StrategyExecutionBlockedError("RISK_POLICY_LIMIT_EXCEEDED")
    if (
        float(aggregate_drawdown_pct) > float(drawdown_limit)
        and not global_drawdown_override
    ):
        raise StrategyExecutionBlockedError("RISK_POLICY_LIMIT_EXCEEDED")
    return {"snapshot": snapshot}


def _live_strategy_drawdown_pct(
    holdings: list[object],
    strategy_symbols: set[str],
) -> float | None:
    """Use the current portfolio snapshot as the worker's drawdown source."""
    cost_basis = 0.0
    market_value = 0.0
    matched_holding = False
    for holding in holdings:
        if not isinstance(holding, Mapping):
            raise StrategyExecutionBlockedError("PORTFOLIO_RISK_CONTEXT_INVALID")
        symbol = holding.get("symbol")
        if not isinstance(symbol, str) or symbol.upper() not in strategy_symbols:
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


def _strategy_id_from_version_id(strategy_version_id: str) -> str:
    base_version = re.sub(r"-policy-v\d+$", "", strategy_version_id)
    if "-v" not in base_version:
        return base_version
    return base_version.rsplit("-v", maxsplit=1)[0]
