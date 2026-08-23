"""Pure, shared execution safety policy primitives.

The API and worker build this context from their own stores.  This module owns
the ordering and shape of the decision so both runtimes make the same choice
for the same safety inputs.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

POLICY_VERSION = 1
ALLOWED_LIFECYCLES = frozenset({"approved", "pilot", "active"})

ExecutionAction = Literal[
    "manual_order",
    "order_preview",
    "scheduled_execution",
    "reconciliation",
    "worker_execution",
]


@dataclass(frozen=True)
class ExecutionPolicyContext:
    """Safe, non-secret inputs required to evaluate one execution action."""

    action: ExecutionAction
    platform_account_id: str | None
    kill_switch: str | None = None
    lifecycle: str | None = None
    available_capabilities: tuple[str, ...] | None = None
    required_capabilities: tuple[str, ...] = ()
    freshness_status: str | None = None
    reconciliation_status: str | None = None
    sync_status: str | None = None
    permission_granted: bool | None = None
    environment: str | None = None
    execution_mode: str | None = None
    risk_allowed: bool | None = None
    risk_reason_codes: tuple[str, ...] = ()
    expected_environment: str = "paper"
    require_kill_switch_inactive: bool | None = None
    require_strategy_lifecycle: bool | None = None
    require_freshness: bool | None = None
    require_execution_mode: bool | None = None
    freshness_reason_code: str = "PORTFOLIO_STALE_OR_UNRECONCILED"
    environment_reason_code: str = "LIVE_EXECUTION_DISABLED"
    precondition_reason_codes: tuple[str, ...] = ()
    require_deployment_caps: bool = False
    cap_order_notional: float | None = None
    cap_batch_notional: float | None = None
    cap_max_order_notional: float | None = None
    cap_daily_notional: float | None = None
    cap_max_daily_notional: float | None = None
    cap_daily_order_count: int | None = None
    cap_max_daily_order_count: int | None = None
    cap_order_count: int | None = None
    audit_context: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ExecutionPolicyDecision:
    """The durable result returned by the shared policy."""

    allowed: bool
    reason_code: str
    reason_codes: tuple[str, ...]
    policy_version: int
    evaluated_inputs: Mapping[str, Any]
    audit_evidence: tuple[Mapping[str, Any], ...]
    failed_check: str | None = None

    @property
    def audit_evidence_fingerprint(self) -> str:
        payload = {
            "policy_version": self.policy_version,
            "evaluated_inputs": self.evaluated_inputs,
            "audit_evidence": self.audit_evidence,
        }
        return hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8")
        ).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason_code": self.reason_code,
            "reason_codes": list(self.reason_codes),
            "policy_version": self.policy_version,
            "evaluated_inputs": dict(self.evaluated_inputs),
            "audit_evidence": [dict(item) for item in self.audit_evidence],
            "audit_evidence_fingerprint": self.audit_evidence_fingerprint,
            "failed_check": self.failed_check,
        }


def evaluate_execution_policy(
    context: ExecutionPolicyContext,
) -> ExecutionPolicyDecision:
    """Evaluate execution controls in one deterministic, fail-closed order."""

    require_kill_switch = (
        context.require_kill_switch_inactive
        if context.require_kill_switch_inactive is not None
        else context.action != "reconciliation"
    )
    require_lifecycle = (
        context.require_strategy_lifecycle
        if context.require_strategy_lifecycle is not None
        else context.action in {"scheduled_execution", "worker_execution"}
    )
    require_freshness = (
        context.require_freshness
        if context.require_freshness is not None
        else context.action != "reconciliation"
    )
    require_execution_mode = (
        context.require_execution_mode
        if context.require_execution_mode is not None
        else context.action in {"scheduled_execution", "worker_execution"}
    )

    evaluated_inputs = {
        "action": context.action,
        "platform_account_id": context.platform_account_id,
        "kill_switch": context.kill_switch,
        "lifecycle": context.lifecycle,
        "available_capabilities": sorted(context.available_capabilities or ()),
        "required_capabilities": sorted(context.required_capabilities),
        "freshness_status": context.freshness_status,
        "reconciliation_status": context.reconciliation_status,
        "sync_status": context.sync_status,
        "permission_granted": context.permission_granted,
        "environment": context.environment,
        "execution_mode": context.execution_mode,
        "risk_allowed": context.risk_allowed,
        "risk_reason_codes": list(context.risk_reason_codes),
        "expected_environment": context.expected_environment,
        "precondition_reason_codes": list(context.precondition_reason_codes),
        "deployment_caps": {
            "order_notional": context.cap_order_notional,
            "batch_notional": context.cap_batch_notional,
            "max_order_notional": context.cap_max_order_notional,
            "daily_notional": context.cap_daily_notional,
            "max_daily_notional": context.cap_max_daily_notional,
            "daily_order_count": context.cap_daily_order_count,
            "max_daily_order_count": context.cap_max_daily_order_count,
            "order_count": context.cap_order_count,
            "required": context.require_deployment_caps,
        },
        "requirements": {
            "kill_switch_inactive": require_kill_switch,
            "strategy_lifecycle": require_lifecycle,
            "freshness": require_freshness,
            "execution_mode": require_execution_mode,
            "deployment_caps": context.require_deployment_caps,
        },
    }
    if context.audit_context:
        evaluated_inputs["audit_context"] = _safe_mapping(context.audit_context)

    required_inputs = ["platform_account_id", "permission_granted"]
    if require_kill_switch:
        required_inputs.append("kill_switch")
    if require_lifecycle:
        required_inputs.append("lifecycle")
    if require_freshness:
        required_inputs.extend(
            ["freshness_status", "reconciliation_status", "sync_status"]
        )
    if require_execution_mode:
        required_inputs.append("execution_mode")
    if context.environment is not None or context.action != "reconciliation":
        required_inputs.append("environment")
    if context.risk_allowed is not None or context.action != "reconciliation":
        required_inputs.append("risk_allowed")
    if context.required_capabilities:
        required_inputs.append("available_capabilities")
    if context.require_deployment_caps:
        required_inputs.extend(
            [
                "cap_order_notional",
                "cap_batch_notional",
                "cap_max_order_notional",
                "cap_daily_notional",
                "cap_max_daily_notional",
                "cap_daily_order_count",
                "cap_max_daily_order_count",
                "cap_order_count",
            ]
        )

    missing_inputs = [
        name
        for name in required_inputs
        if _is_missing(getattr(context, name))
    ]
    if (
        context.precondition_reason_codes
        and require_kill_switch
        and context.kill_switch in {"armed", "unknown"}
    ):
        kill_switch_reason_code = (
            "KILL_SWITCH_ACTIVE"
            if context.kill_switch == "armed"
            else "KILL_SWITCH_STATE_INVALID"
        )
        precondition_reason_codes = tuple(
            dict.fromkeys(context.precondition_reason_codes)
        )
        evidence = (
            {
                "check": "kill_switch",
                "status": "blocked",
                "reason_codes": [kill_switch_reason_code],
            },
            {
                "check": "preconditions",
                "status": "blocked",
                "reason_codes": list(precondition_reason_codes),
                "missing_inputs": missing_inputs,
            },
        )
        return _decision(
            allowed=False,
            reason_codes=(kill_switch_reason_code, *precondition_reason_codes),
            evaluated_inputs=evaluated_inputs,
            audit_evidence=evidence,
            failed_check="kill_switch",
        )
    if context.precondition_reason_codes:
        reason_codes = tuple(dict.fromkeys(context.precondition_reason_codes))
        evidence = (
            {
                "check": "preconditions",
                "status": "blocked",
                "reason_codes": list(reason_codes),
                "missing_inputs": missing_inputs,
            },
        )
        return _decision(
            allowed=False,
            reason_codes=reason_codes,
            evaluated_inputs=evaluated_inputs,
            audit_evidence=evidence,
            failed_check="preconditions",
        )

    if missing_inputs:
        reason_codes = (
            "EXECUTION_POLICY_INPUT_MISSING",
            *tuple(
                f"EXECUTION_POLICY_{name.upper()}_MISSING"
                for name in missing_inputs
            ),
        )
        evidence = (
            {
                "check": "required_inputs",
                "status": "blocked",
                "reason_codes": list(reason_codes),
                "missing_inputs": missing_inputs,
            },
        )
        return _decision(
            allowed=False,
            reason_codes=reason_codes,
            evaluated_inputs=evaluated_inputs,
            audit_evidence=evidence,
            failed_check="required_inputs",
        )

    failures: list[tuple[str, str]] = []
    evidence: list[Mapping[str, Any]] = []

    kill_switch_blocked = require_kill_switch and context.kill_switch != "inactive"
    kill_switch_reason_code = (
        "KILL_SWITCH_ACTIVE"
        if context.kill_switch == "armed"
        else "KILL_SWITCH_STATE_INVALID"
    )
    _evaluate_check(
        evidence,
        failures,
        "kill_switch",
        kill_switch_blocked,
        kill_switch_reason_code,
        skipped=not require_kill_switch,
    )
    _evaluate_check(
        evidence,
        failures,
        "lifecycle",
        require_lifecycle and context.lifecycle not in ALLOWED_LIFECYCLES,
        "STRATEGY_LIFECYCLE_NOT_EXECUTABLE",
        skipped=not require_lifecycle,
    )

    missing_capabilities = sorted(
        set(context.required_capabilities)
        - set(context.available_capabilities or ())
    )
    _evaluate_check(
        evidence,
        failures,
        "capability",
        bool(missing_capabilities),
        "EXECUTION_CAPABILITY_REQUIRED",
        details={"missing_capabilities": missing_capabilities},
        skipped=not context.required_capabilities,
    )

    stale = require_freshness and (
        context.freshness_status != "fresh"
        or context.reconciliation_status != "reconciled"
        or context.sync_status not in {"succeeded", "synced"}
    )
    _evaluate_check(
        evidence,
        failures,
        "freshness",
        stale,
        context.freshness_reason_code,
        skipped=not require_freshness,
    )
    _evaluate_check(
        evidence,
        failures,
        "permission",
        context.permission_granted is False,
        "EXECUTION_PERMISSION_DENIED",
    )
    _evaluate_check(
        evidence,
        failures,
        "environment",
        context.environment != context.expected_environment,
        context.environment_reason_code,
    )
    _evaluate_check(
        evidence,
        failures,
        "execution_mode",
        require_execution_mode and context.execution_mode != "automatic",
        "AUTOMATION_DEPLOYMENT_SUPERVISED",
        skipped=not require_execution_mode,
    )
    risk_failure = context.risk_allowed is False
    risk_code = next(iter(context.risk_reason_codes), "RISK_POLICY_LIMIT_EXCEEDED")
    _evaluate_check(
        evidence,
        failures,
        "risk_limits",
        risk_failure,
        risk_code,
    )
    cap_blocked = False
    cap_reason_code = "DEPLOYMENT_CAPS_ALLOWED"
    cap_details: dict[str, Any] = {}
    if context.require_deployment_caps:
        order_notional = context.cap_order_notional or 0.0
        batch_notional = (
            context.cap_batch_notional
            if context.cap_batch_notional is not None
            else order_notional
        )
        max_order_notional = context.cap_max_order_notional or 0.0
        daily_notional = context.cap_daily_notional or 0.0
        max_daily_notional = context.cap_max_daily_notional or 0.0
        daily_order_count = context.cap_daily_order_count or 0
        max_daily_order_count = context.cap_max_daily_order_count or 0
        order_count = context.cap_order_count or 0
        cap_details = {
            "order_notional": order_notional,
            "batch_notional": batch_notional,
            "max_order_notional": max_order_notional,
            "daily_notional": daily_notional,
            "projected_daily_notional": daily_notional + batch_notional,
            "max_daily_notional": max_daily_notional,
            "daily_order_count": daily_order_count,
            "max_daily_order_count": max_daily_order_count,
            "order_count": order_count,
        }
        if order_notional > max_order_notional:
            cap_blocked = True
            cap_reason_code = "MAX_NOTIONAL_PER_ORDER_EXCEEDED"
        elif daily_notional + batch_notional > max_daily_notional:
            cap_blocked = True
            cap_reason_code = "MAX_DAILY_NOTIONAL_EXCEEDED"
        elif daily_order_count + order_count > max_daily_order_count:
            cap_blocked = True
            cap_reason_code = "MAX_DAILY_ORDERS_EXCEEDED"
    _evaluate_check(
        evidence,
        failures,
        "deployment_caps",
        cap_blocked,
        cap_reason_code,
        details=cap_details,
        skipped=not context.require_deployment_caps,
    )

    reason_codes = tuple(dict.fromkeys(code for _check, code in failures))
    return _decision(
        allowed=not failures,
        reason_codes=reason_codes,
        evaluated_inputs=evaluated_inputs,
        audit_evidence=tuple(evidence),
        failed_check=failures[0][0] if failures else None,
    )


def _decision(
    *,
    allowed: bool,
    reason_codes: tuple[str, ...],
    evaluated_inputs: Mapping[str, Any],
    audit_evidence: tuple[Mapping[str, Any], ...],
    failed_check: str | None,
) -> ExecutionPolicyDecision:
    return ExecutionPolicyDecision(
        allowed=allowed,
        reason_code=reason_codes[0] if reason_codes else "EXECUTION_POLICY_ALLOWED",
        reason_codes=reason_codes,
        policy_version=POLICY_VERSION,
        evaluated_inputs=evaluated_inputs,
        audit_evidence=audit_evidence,
        failed_check=failed_check,
    )


def _evaluate_check(
    evidence: list[Mapping[str, Any]],
    failures: list[tuple[str, str]],
    check: str,
    blocked: bool,
    reason_code: str,
    *,
    details: Mapping[str, Any] | None = None,
    skipped: bool = False,
) -> None:
    if skipped:
        status = "skipped"
    elif blocked:
        status = "blocked"
        failures.append((check, reason_code))
    else:
        status = "passed"
    item: dict[str, Any] = {
        "check": check,
        "status": status,
        "reason_codes": [reason_code] if blocked else [],
    }
    if details:
        item.update(_safe_mapping(details))
    evidence.append(item)


def _is_missing(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value)


def _safe_mapping(values: Mapping[str, Any]) -> dict[str, Any]:
    return {str(key): _safe_value(value) for key, value in values.items()}


def _safe_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return _safe_mapping(value)
    if isinstance(value, set | frozenset):
        return [_safe_value(item) for item in sorted(value, key=str)]
    if isinstance(value, list | tuple):
        return [_safe_value(item) for item in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


__all__ = [
    "ALLOWED_LIFECYCLES",
    "ExecutionAction",
    "ExecutionPolicyContext",
    "ExecutionPolicyDecision",
    "POLICY_VERSION",
    "evaluate_execution_policy",
]
