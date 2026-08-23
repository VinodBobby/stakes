import unittest

from stakes_execution_policy import (
    ExecutionPolicyContext,
    evaluate_execution_policy,
)


class ExecutionPolicyTests(unittest.TestCase):
    def test_policy_fails_closed_when_required_inputs_are_missing(self) -> None:
        decision = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="manual_order",
                platform_account_id="account-1",
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, "EXECUTION_POLICY_INPUT_MISSING")
        self.assertIn("kill_switch", decision.evaluated_inputs)
        self.assertEqual(decision.audit_evidence[0]["check"], "required_inputs")

    def test_policy_uses_deterministic_reason_order_and_audit_evidence(self) -> None:
        context = ExecutionPolicyContext(
            action="manual_order",
            platform_account_id="account-1",
            kill_switch="armed",
            freshness_status="stale",
            reconciliation_status="unreconciled",
            sync_status="failed",
            permission_granted=True,
            environment="live",
            risk_allowed=False,
            risk_reason_codes=("RISK_POLICY_LIMIT_EXCEEDED",),
        )

        first = evaluate_execution_policy(context)
        second = evaluate_execution_policy(context)

        self.assertFalse(first.allowed)
        self.assertEqual(
            first.reason_codes,
            (
                "KILL_SWITCH_ACTIVE",
                "PORTFOLIO_STALE_OR_UNRECONCILED",
                "LIVE_EXECUTION_DISABLED",
                "RISK_POLICY_LIMIT_EXCEEDED",
            ),
        )
        self.assertEqual(first.as_dict(), second.as_dict())
        self.assertEqual(
            first.audit_evidence_fingerprint,
            second.audit_evidence_fingerprint,
        )

    def test_api_and_worker_contexts_share_the_same_decision_contract(self) -> None:
        context = ExecutionPolicyContext(
            action="worker_execution",
            platform_account_id="account-1",
            kill_switch="inactive",
            lifecycle="active",
            freshness_status="fresh",
            reconciliation_status="reconciled",
            sync_status="succeeded",
            permission_granted=True,
            environment="paper",
            execution_mode="automatic",
            risk_allowed=True,
        )

        api_decision = evaluate_execution_policy(context)
        worker_decision = evaluate_execution_policy(context)

        self.assertTrue(api_decision.allowed)
        self.assertEqual(api_decision.as_dict(), worker_decision.as_dict())

