import unittest

from stakes_execution_policy import (
    ExecutionPolicyContext,
    evaluate_execution_policy,
)


class WorkerExecutionPolicyTests(unittest.TestCase):
    def test_policy_blocks_unknown_kill_switch_state(self) -> None:
        decision = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="manual_order",
                platform_account_id="account-1",
                kill_switch="paused",
                freshness_status="fresh",
                reconciliation_status="reconciled",
                sync_status="succeeded",
                permission_granted=True,
                environment="paper",
                risk_allowed=True,
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, "KILL_SWITCH_STATE_INVALID")

    def test_worker_policy_requires_lifecycle_and_execution_mode(self) -> None:
        decision = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="worker_execution",
                platform_account_id="account-1",
                kill_switch="inactive",
                freshness_status="fresh",
                reconciliation_status="reconciled",
                sync_status="succeeded",
                permission_granted=True,
                environment="paper",
                risk_allowed=True,
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, "EXECUTION_POLICY_INPUT_MISSING")
        self.assertIn("lifecycle", decision.as_dict()["evaluated_inputs"])

    def test_reconciliation_remains_observable_when_kill_switch_is_armed(self) -> None:
        decision = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="reconciliation",
                platform_account_id="account-1",
                kill_switch="armed",
                permission_granted=True,
                environment="paper",
                risk_allowed=True,
                require_kill_switch_inactive=False,
                require_freshness=False,
            )
        )

        self.assertTrue(decision.allowed)
        evidence = next(
            item
            for item in decision.audit_evidence
            if item["check"] == "kill_switch"
        )
        self.assertEqual(evidence["status"], "skipped")
