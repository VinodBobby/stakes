from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from fastapi import HTTPException, status

from app.alpaca_validation import build_alpaca_capability_report
from app.audit_events import list_audit_events, record_audit_event
from app.backtests import list_backtest_results
from app.execution_controls import get_execution_controls
from app.identity import (
    current_user_profile,
    get_platform_account,
    list_connected_accounts,
)
from app.operations import (
    get_retention_policy,
    get_risk_policy,
    list_alerts,
    list_jobs,
    list_risk_checks,
)
from app.schemas import (
    AuditEventResponse,
    ReleaseGateApprovalResponse,
    ReleaseGateCapitalLimitResponse,
    ReleaseGateCheckResponse,
    ReleaseGateReadinessResponse,
    ReleaseGateScopeResponse,
    ReleaseGateSignoffRequest,
    RiskCheckResponse,
)
from app.strategy_lifecycle import list_strategy_versions

PILOT_DURATION_DAYS = 30
PILOT_MAX_STRATEGY_ALLOCATION_PCT = 10.0
PILOT_MAX_STRATEGY_DRAWDOWN_PCT = 30.0


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _check(
    *,
    check_id: str,
    label: str,
    owner: str,
    required_for: list[str],
    passed: bool,
    message: str,
    evidence: list[str],
    reason_codes: list[str] | None = None,
) -> ReleaseGateCheckResponse:
    return ReleaseGateCheckResponse(
        id=check_id,
        label=label,
        owner=owner,
        required_for=required_for,  # type: ignore[arg-type]
        decision="pass" if passed else "fail",
        message=message,
        evidence=evidence,
        reason_codes=[] if passed else (reason_codes or ["RELEASE_GATE_NOT_MET"]),
    )


def _readiness_fingerprint(
    scope: ReleaseGateScopeResponse,
    checks: list[ReleaseGateCheckResponse],
) -> str:
    payload = {
        "scope": scope.model_dump(mode="json"),
        "checks": [check.model_dump(mode="json") for check in checks],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _current_risk_reason_codes(
    *,
    strategy_ids: set[str],
    account_ids: set[str],
    checks: list[RiskCheckResponse],
    errors: list[str],
) -> list[str]:
    reasons = list(errors)
    if not strategy_ids or not account_ids:
        reasons.append("CURRENT_STRATEGY_RISK_CHECK_MISSING")

    for strategy_id in strategy_ids:
        for account_id in account_ids:
            for gate in ("strategy_allocation", "strategy_drawdown"):
                matching_checks = [
                    check
                    for check in checks
                    if check.strategy_id == strategy_id
                    and check.connected_financial_account_id == account_id
                    and check.gate == gate
                ]
                if len(matching_checks) != 1:
                    reasons.append("CURRENT_STRATEGY_RISK_CHECK_INCOMPLETE")
                    continue
                check = matching_checks[0]
                if check.status != "passed":
                    reasons.extend(
                        check.reason_codes or ["CURRENT_STRATEGY_RISK_CHECK_BLOCKED"]
                    )
                if check.override_id is not None:
                    reasons.append("RISK_OVERRIDE_ACTIVE")

    return sorted(set(reasons))


def _latest_approval(
    events: list[AuditEventResponse],
    *,
    evidence_fingerprint: str,
) -> ReleaseGateApprovalResponse:
    events = [
        event
        for event in events
        if event.action == "release.gate_signed_off"
        and event.object_type == "release_gate"
    ]
    if not events:
        return ReleaseGateApprovalResponse(status="not_approved")

    event = max(events, key=lambda item: item.occurred_at)
    if (
        event.outcome == "succeeded"
        and event.evidence_fingerprint == evidence_fingerprint
    ):
        return ReleaseGateApprovalResponse(
            status="approved",
            actor_user_id=event.actor_id,
            reason=event.reason,
            approved_at=event.occurred_at,
            audit_event_id=event.audit_event_id,
            evidence_fingerprint=event.evidence_fingerprint,
        )
    if event.outcome == "succeeded":
        return ReleaseGateApprovalResponse(
            status="not_approved",
            actor_user_id=event.actor_id,
            reason="The prior approval is stale because release evidence changed.",
            audit_event_id=event.audit_event_id,
            evidence_fingerprint=event.evidence_fingerprint,
        )
    return ReleaseGateApprovalResponse(
        status="blocked",
        actor_user_id=event.actor_id,
        reason=event.reason,
        approved_at=None,
        audit_event_id=event.audit_event_id,
        evidence_fingerprint=event.evidence_fingerprint,
    )


def get_release_gate_readiness(
    platform_account_id: str,
    *,
    refresh_paper_portfolios: bool = True,
) -> ReleaseGateReadinessResponse:
    account = get_platform_account(platform_account_id)
    connected_accounts = list_connected_accounts(platform_account_id)
    strategies = list_strategy_versions(platform_account_id)
    approved_strategies = [
        strategy
        for strategy in strategies
        if strategy.lifecycle in {"approved", "pilot", "active"}
    ]
    live_account_candidates = [
        connected_account
        for connected_account in connected_accounts
        if connected_account.kind == "live_executable"
    ]
    live_accounts = [
        connected_account
        for connected_account in live_account_candidates
        if connected_account.status == "active"
        and connected_account.provider == "Alpaca"
        and connected_account.provider_account_id
        and connected_account.equity > 0
        and "order_submit" in connected_account.capabilities
    ]
    capital_limits = [
        ReleaseGateCapitalLimitResponse(
            connected_financial_account_id=connected_account.id,
            account_name=connected_account.nickname,
            equity_usd=round(max(0, connected_account.equity), 2),
            max_strategy_allocation_pct=PILOT_MAX_STRATEGY_ALLOCATION_PCT,
            max_capital_usd=round(
                max(0, connected_account.equity)
                * PILOT_MAX_STRATEGY_ALLOCATION_PCT
                / 100,
                2,
            ),
        )
        for connected_account in live_accounts
    ]
    scope = ReleaseGateScopeResponse(
        environment="live",
        asset_class="US equities and ETFs",
        account_ids=[connected_account.id for connected_account in live_accounts],
        account_names=[
            connected_account.nickname for connected_account in live_accounts
        ],
        strategy_ids=[strategy.strategy_version_id for strategy in approved_strategies],
        strategy_names=[strategy.name for strategy in approved_strategies],
        duration_days=PILOT_DURATION_DAYS,
        max_capital_usd=round(sum(item.max_capital_usd for item in capital_limits), 2),
        max_strategy_allocation_pct=PILOT_MAX_STRATEGY_ALLOCATION_PCT,
        max_strategy_drawdown_pct=PILOT_MAX_STRATEGY_DRAWDOWN_PCT,
        capital_limits=capital_limits,
    )

    capability_report = build_alpaca_capability_report()
    blocked_capability_findings = [
        finding.operation
        for finding in capability_report.findings
        if finding.status != "supported"
    ]
    provider_check = _check(
        check_id="provider_capability",
        label="Provider capability",
        owner="Broker integration owner",
        required_for=["pilot", "production"],
        passed=capability_report.pilot_decision == "go",
        message=(
            "The provider capability assessment allows a pilot."
            if capability_report.pilot_decision == "go"
            else "The provider capability assessment is no-go for live pilot use."
        ),
        evidence=[
            f"Alpaca {capability_report.environment} capability report: "
            f"{capability_report.pilot_decision}.",
            *(
                f"Unsupported or incomplete operation: {operation}."
                for operation in blocked_capability_findings
            ),
            *capability_report.limitations,
        ],
        reason_codes=(
            []
            if capability_report.pilot_decision == "go"
            else ["PROVIDER_LIVE_PILOT_NO_GO"]
        ),
    )

    account_issues: list[str] = []
    if not live_accounts:
        account_issues.append("LIVE_ALPACA_EXECUTABLE_ACCOUNT_REQUIRED")
    if len(live_accounts) != len(live_account_candidates):
        account_issues.append("LIVE_ACCOUNT_SCOPE_INVALID")
    for connected_account in live_accounts:
        if connected_account.freshness != "fresh":
            account_issues.append("PORTFOLIO_DATA_NOT_FRESH")
        if connected_account.reconciliation_status != "reconciled":
            account_issues.append("PORTFOLIO_UNRECONCILED")
        if connected_account.sync_status != "synced":
            account_issues.append("PORTFOLIO_SYNC_NOT_COMPLETE")
    account_check = _check(
        check_id="account_portfolio_truth",
        label="Account and portfolio truth",
        owner="Portfolio operations owner",
        required_for=["pilot", "production"],
        passed=bool(live_accounts) and not account_issues,
        message=(
            "At least one live-executable account is fresh, synced, and reconciled."
            if live_accounts and not account_issues
            else (
                "A live-executable account with fresh, reconciled portfolio truth "
                "is required."
            )
        ),
        evidence=[
            f"{connected_account.nickname} ({connected_account.id}): "
            f"provider={connected_account.provider}, "
            f"status={connected_account.status}, "
            f"kind={connected_account.kind}, provider_account_id="
            f"{'present' if connected_account.provider_account_id else 'missing'}, "
            f"equity={connected_account.equity:.2f}, capabilities="
            f"{', '.join(connected_account.capabilities) or 'none'}, "
            f"freshness={connected_account.freshness}, "
            f"reconciliation={connected_account.reconciliation_status}, "
            f"sync={connected_account.sync_status}."
            for connected_account in connected_accounts
        ],
        reason_codes=(
            []
            if live_accounts and not account_issues
            else sorted(set(account_issues))
        ),
    )

    backtests = list_backtest_results(platform_account_id)
    completed_backtest_versions = {
        backtest.strategy_version_id
        for backtest in backtests
        if backtest.status == "completed" and not backtest.failure_cases
    }
    missing_strategy_evidence = [
        strategy.strategy_version_id
        for strategy in approved_strategies
        if strategy.strategy_version_id not in completed_backtest_versions
    ]
    strategy_check = _check(
        check_id="strategy_evidence",
        label="Strategy evidence",
        owner="Strategy review owner",
        required_for=["pilot", "production"],
        passed=bool(approved_strategies) and not missing_strategy_evidence,
        message=(
            (
                "Every selected strategy has an approved lifecycle and completed "
                "backtest evidence."
            )
            if approved_strategies and not missing_strategy_evidence
            else (
                "Every selected strategy needs approved lifecycle and completed "
                "backtest evidence."
            )
        ),
        evidence=[
            f"Selected strategies: {', '.join(scope.strategy_names) or 'none'}.",
            "Completed backtest versions: "
            f"{', '.join(sorted(completed_backtest_versions)) or 'none'}.",
        ],
        reason_codes=(
            []
            if approved_strategies and not missing_strategy_evidence
            else [
                "STRATEGY_EVIDENCE_MISSING"
                if not missing_strategy_evidence
                else "STRATEGY_BACKTEST_EVIDENCE_MISSING"
            ]
        ),
    )

    current_risk_checks: list[RiskCheckResponse] = []
    current_risk_check_errors: list[str] = []
    for connected_account in live_accounts:
        try:
            current_risk_checks.extend(
                check
                for check in list_risk_checks(
                    platform_account_id,
                    connected_account.id,
                )
                if check.gate in {"strategy_allocation", "strategy_drawdown"}
            )
        except HTTPException:
            current_risk_check_errors.append("CURRENT_STRATEGY_RISK_CHECK_FAILED")

    current_risk_reasons = _current_risk_reason_codes(
        strategy_ids={strategy.strategy_id for strategy in approved_strategies},
        account_ids={connected_account.id for connected_account in live_accounts},
        checks=current_risk_checks,
        errors=current_risk_check_errors,
    )

    risk_policy = get_risk_policy(platform_account_id)
    risk_reasons: list[str] = []
    if risk_policy.max_strategy_allocation_pct > PILOT_MAX_STRATEGY_ALLOCATION_PCT:
        risk_reasons.append("STRATEGY_ALLOCATION_LIMIT_EXCEEDS_10_PERCENT")
    if risk_policy.max_strategy_drawdown_pct > PILOT_MAX_STRATEGY_DRAWDOWN_PCT:
        risk_reasons.append("STRATEGY_DRAWDOWN_LIMIT_EXCEEDS_30_PERCENT")
    if not risk_policy.no_margin:
        risk_reasons.append("MARGIN_POLICY_NOT_DISABLED")
    if not risk_policy.no_shorting:
        risk_reasons.append("SHORTING_POLICY_NOT_DISABLED")
    if not risk_policy.no_options:
        risk_reasons.append("OPTIONS_POLICY_NOT_DISABLED")
    if risk_policy.paper_only:
        risk_reasons.append("PAPER_ONLY_POLICY_ACTIVE")
    risk_reasons.extend(current_risk_reasons)
    risk_check = _check(
        check_id="risk_limits",
        label="Allocation and drawdown limits",
        owner="Risk owner",
        required_for=["pilot", "production"],
        passed=not risk_reasons,
        message=(
            "The live pilot policy enforces the 10% allocation and 30% drawdown limits."
            if not risk_reasons
            else "The live pilot policy is not enabled; paper-only mode remains active."
        ),
        evidence=[
            "Effective strategy allocation limit: "
            f"{risk_policy.max_strategy_allocation_pct:.2f}%.",
            "Effective strategy drawdown limit: "
            f"{risk_policy.max_strategy_drawdown_pct:.2f}%.",
            f"No margin={risk_policy.no_margin}, "
            f"no shorting={risk_policy.no_shorting}, "
            f"no options={risk_policy.no_options}, "
            f"paper only={risk_policy.paper_only}.",
            "Current allocation and drawdown checks: "
            f"{len(current_risk_checks)} evaluated.",
            *(
                f"{check.strategy_id} {check.gate}: {check.status}; "
                f"current={check.current_value}, limit={check.limit_value}; "
                f"reasons={', '.join(check.reason_codes) or 'none'}."
                for check in current_risk_checks
            ),
        ],
        reason_codes=risk_reasons,
    )

    execution_controls = get_execution_controls(
        platform_account_id,
        refresh_paper_portfolios=refresh_paper_portfolios,
    )
    execution_reasons: list[str] = []
    if not execution_controls.live_execution_enabled:
        execution_reasons.append("LIVE_EXECUTION_DISABLED")
    if execution_controls.selected_environment != "live":
        execution_reasons.append("LIVE_ENVIRONMENT_NOT_SELECTED")
    if execution_controls.reconciliation.status != "reconciled":
        execution_reasons.append("EXECUTION_RECONCILIATION_BLOCKED")
    execution_check = _check(
        check_id="execution_controls",
        label="Execution controls",
        owner="Execution operations owner",
        required_for=["pilot", "production"],
        passed=not execution_reasons,
        message=(
            "Live execution controls are enabled and reconciled."
            if not execution_reasons
            else "Live execution remains disabled until the release gates pass."
        ),
        evidence=[
            execution_controls.live_execution_label,
            f"Selected environment: {execution_controls.selected_environment}.",
            f"Reconciliation: {execution_controls.reconciliation.status} "
            "(" + ", ".join(execution_controls.reconciliation.reason_codes)
            + ").",
        ],
        reason_codes=execution_reasons,
    )

    retention_policy = get_retention_policy(platform_account_id)
    def is_stock_execution_finding(text: str) -> bool:
        normalized = text.lower()
        if any(
            term in normalized
            for term in ("polymarket", "prediction market", "crypto")
        ):
            return False
        return any(
            term in normalized
            for term in (
                "alpaca",
                "portfolio",
                "execution",
                "order",
                "risk",
                "strategy",
                "broker",
            )
        )

    failed_jobs = [
        job
        for job in list_jobs(platform_account_id)
        if job.status == "failed"
        and job.result_summary.get("acknowledged", "false").lower() != "true"
        and job.result_summary.get("resolved", "false").lower() != "true"
        and is_stock_execution_finding(
            " ".join([job.name, *job.result_summary.values()])
        )
    ]
    alerts = [
        alert
        for alert in list_alerts(platform_account_id)
        if alert.severity == "critical"
        and not alert.acknowledged
        and is_stock_execution_finding(
            " ".join([alert.title, *alert.reason_codes])
        )
    ]
    monitoring_reasons: list[str] = []
    if retention_policy.audit_events_days < 365:
        monitoring_reasons.append("AUDIT_RETENTION_BELOW_365_DAYS")
    if failed_jobs:
        monitoring_reasons.append("FAILED_OPERATIONAL_JOBS_PRESENT")
    if alerts:
        monitoring_reasons.append("CRITICAL_OPERATIONAL_ALERTS_PRESENT")
    monitoring_check = _check(
        check_id="monitoring_incident_response",
        label="Monitoring and incident response",
        owner="Operations owner",
        required_for=["pilot", "production"],
        passed=not monitoring_reasons,
        message=(
            (
                "Monitoring has the required retention and no open critical "
                "operational findings."
            )
            if not monitoring_reasons
            else "Monitoring or incident-response findings require operator review."
        ),
        evidence=[
            f"Audit retention: {retention_policy.audit_events_days} days.",
            f"Failed jobs: {len(failed_jobs)}; critical alerts: {len(alerts)}.",
            "Incident response owner: Operations owner.",
        ],
        reason_codes=monitoring_reasons,
    )

    audit_events = list_audit_events(platform_account_id)
    rollback_test_events = [
        event
        for event in audit_events
        if event.outcome == "succeeded"
        and event.object_type == "execution_control"
        and event.object_id == f"kill-switch-{platform_account_id}"
        and event.action
        in {
            "execution.emergency_stop_armed",
            "execution.emergency_stop_released",
        }
        and {
            "EMERGENCY_STOP_TEST_PASSED",
            "ROLLBACK_TEST_PASSED",
            "INCIDENT_RESPONSE_TESTED",
        }.issubset(event.reason_codes)
        and event.test_run_id is not None
    ]
    paired_rollback_test = any(
        armed.actor_id == released.actor_id
        and armed.actor_type == released.actor_type == "user"
        and armed.test_run_id == released.test_run_id
        and armed.occurred_at < released.occurred_at
        for armed in rollback_test_events
        if armed.action == "execution.emergency_stop_armed"
        for released in rollback_test_events
        if released.action == "execution.emergency_stop_released"
    )
    rollback_reasons: list[str] = []
    if account.kill_switch != "inactive":
        rollback_reasons.append("KILL_SWITCH_ARMED")
    if not paired_rollback_test:
        rollback_reasons.append("ROLLBACK_AND_KILL_SWITCH_TEST_NOT_EVIDENCED")
    rollback_check = _check(
        check_id="rollback_kill_switch",
        label="Rollback and kill switch",
        owner="Incident response owner",
        required_for=["pilot", "production"],
        passed=not rollback_reasons,
        message=(
            "Rollback and kill-switch procedures have recorded test evidence."
            if not rollback_reasons
            else "Rollback and kill-switch tests must be recorded before launch."
        ),
        evidence=[
            "Required successful test evidence: paired arm/release events with "
            "EMERGENCY_STOP_TEST_PASSED, ROLLBACK_TEST_PASSED, and "
            "INCIDENT_RESPONSE_TESTED.",
            f"Recorded qualifying test events: {len(rollback_test_events)}.",
        ],
        reason_codes=rollback_reasons,
    )

    profile = current_user_profile()
    ownership_check = _check(
        check_id="operator_ownership",
        label="Operator ownership and sign-off",
        owner="Release owner",
        required_for=["pilot", "production"],
        passed=profile.status == "active" and profile.profile_type == "admin",
        message=(
            "An active admin release owner is available for conscious sign-off."
            if profile.status == "active" and profile.profile_type == "admin"
            else "An active admin release owner is required for conscious sign-off."
        ),
        evidence=[
            f"Current release owner: {profile.display_name} ({profile.user_id}).",
            "Sign-off requires explicit confirmation and a reason.",
        ],
        reason_codes=(
            []
            if profile.status == "active" and profile.profile_type == "admin"
            else ["ACTIVE_ADMIN_RELEASE_OWNER_REQUIRED"]
        ),
    )

    checks = [
        provider_check,
        account_check,
        strategy_check,
        risk_check,
        execution_check,
        monitoring_check,
        rollback_check,
        ownership_check,
    ]
    evidence_fingerprint = _readiness_fingerprint(scope, checks)
    return ReleaseGateReadinessResponse(
        platform_account_id=platform_account_id,
        generated_at=_timestamp(),
        status=(
            "ready" if all(check.decision == "pass" for check in checks) else "blocked"
        ),
        scope=scope,
        checks=checks,
        approval=_latest_approval(
            audit_events,
            evidence_fingerprint=evidence_fingerprint,
        ),
        warnings=[
            "This report defines release readiness; it does not enable live execution.",
            "Provider capability checks use deterministic metadata and do not "
            "contact a live broker.",
            "Paper, mock, and test accounts remain the only permitted execution "
            "fixtures.",
        ],
    )


def sign_off_release_gates(
    platform_account_id: str,
    request: ReleaseGateSignoffRequest,
    *,
    actor_user_id: str,
) -> ReleaseGateReadinessResponse:
    readiness = get_release_gate_readiness(platform_account_id)
    reason = request.reason.strip()
    evidence_fingerprint = _readiness_fingerprint(readiness.scope, readiness.checks)
    if readiness.status != "ready":
        blocked_reason_codes = sorted(
            {
                reason_code
                for check in readiness.checks
                if check.decision == "fail"
                for reason_code in check.reason_codes
            }
        )
        event = record_audit_event(
            platform_account_id=platform_account_id,
            actor_type="user",
            actor_id=actor_user_id,
            action="release.gate_signed_off",
            object_type="release_gate",
            object_id=f"release-gates-{platform_account_id}",
            outcome="blocked",
            reason_codes=["RELEASE_GATE_SIGNOFF_BLOCKED", *blocked_reason_codes],
            reason=reason,
            evidence_fingerprint=evidence_fingerprint,
            occurred_at=_timestamp(),
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "RELEASE_GATES_NOT_READY",
                "message": "Release gates must pass before production approval.",
                "reason_codes": blocked_reason_codes,
                "audit_event_id": event.audit_event_id,
            },
        )

    event = record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="release.gate_signed_off",
        object_type="release_gate",
        object_id=f"release-gates-{platform_account_id}",
        reason_codes=["RELEASE_GATE_SIGNED_OFF"],
        reason=reason,
        evidence_fingerprint=evidence_fingerprint,
        occurred_at=_timestamp(),
    )
    return readiness.model_copy(
        update={
            "approval": ReleaseGateApprovalResponse(
                status="approved",
                actor_user_id=actor_user_id,
                reason=reason,
                approved_at=event.occurred_at,
                audit_event_id=event.audit_event_id,
                evidence_fingerprint=evidence_fingerprint,
            )
        }
    )
