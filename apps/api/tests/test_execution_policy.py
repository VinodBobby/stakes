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

    def test_deployment_caps_are_part_of_the_policy_decision(self) -> None:
        decision = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="worker_execution",
                platform_account_id="account-1",
                kill_switch="inactive",
                lifecycle="active",
                available_capabilities=("order_submit", "paper_trading"),
                required_capabilities=("order_submit", "paper_trading"),
                freshness_status="fresh",
                reconciliation_status="reconciled",
                sync_status="succeeded",
                permission_granted=True,
                environment="paper",
                execution_mode="automatic",
                risk_allowed=True,
                require_deployment_caps=True,
                cap_order_notional=2_000,
                cap_batch_notional=2_000,
                cap_max_order_notional=1_000,
                cap_daily_notional=2_000,
                cap_max_daily_notional=10_000,
                cap_daily_order_count=1,
                cap_max_daily_order_count=5,
                cap_order_count=1,
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(
            decision.reason_code,
            "MAX_NOTIONAL_PER_ORDER_EXCEEDED",
        )
        self.assertEqual(
            decision.evaluated_inputs["deployment_caps"]["order_notional"],
            2_000,
        )
        self.assertEqual(
            decision.audit_evidence[-1]["check"],
            "deployment_caps",
        )

    def test_precondition_blocks_keep_the_original_reason_and_evidence(self) -> None:
        decision = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="worker_execution",
                platform_account_id="account-1",
                kill_switch=None,
                lifecycle=None,
                available_capabilities=None,
                required_capabilities=(),
                freshness_status=None,
                reconciliation_status=None,
                sync_status=None,
                permission_granted=None,
                environment=None,
                execution_mode=None,
                risk_allowed=None,
                precondition_reason_codes=(
                    "PORTFOLIO_RISK_CONTEXT_REQUIRED",
                ),
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(
            decision.reason_code,
            "PORTFOLIO_RISK_CONTEXT_REQUIRED",
        )
        self.assertEqual(decision.audit_evidence[0]["check"], "preconditions")
        self.assertIsNone(decision.evaluated_inputs["kill_switch"])
        self.assertIn(
            "permission_granted",
            decision.audit_evidence[0]["missing_inputs"],
        )

    def test_kill_switch_precedes_manual_preconditions(self) -> None:
        for kill_switch, expected_reason in (
            ("armed", "KILL_SWITCH_ACTIVE"),
            ("unknown", "KILL_SWITCH_STATE_INVALID"),
        ):
            with self.subTest(kill_switch=kill_switch):
                decision = evaluate_execution_policy(
                    ExecutionPolicyContext(
                        action="manual_order",
                        platform_account_id="account-1",
                        kill_switch=kill_switch,
                        permission_granted=None,
                        environment="live",
                        risk_allowed=True,
                        precondition_reason_codes=(
                            "EXECUTION_POLICY_PRECONDITION_BLOCKED",
                        ),
                        audit_context={
                            "legacy_code": "LIVE_EXECUTION_DISABLED",
                        },
                    )
                )

                self.assertFalse(decision.allowed)
                self.assertEqual(decision.reason_code, expected_reason)
                self.assertEqual(
                    decision.reason_codes,
                    (
                        expected_reason,
                        "EXECUTION_POLICY_PRECONDITION_BLOCKED",
                    ),
                )
                self.assertEqual(
                    decision.audit_evidence[0]["check"],
                    "kill_switch",
                )
                self.assertEqual(
                    decision.evaluated_inputs["audit_context"]["legacy_code"],
                    "LIVE_EXECUTION_DISABLED",
                )

        inactive = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="manual_order",
                platform_account_id="account-1",
                kill_switch="inactive",
                permission_granted=None,
                environment="live",
                risk_allowed=True,
                precondition_reason_codes=(
                    "EXECUTION_POLICY_PRECONDITION_BLOCKED",
                ),
            )
        )
        self.assertEqual(
            inactive.reason_code,
            "EXECUTION_POLICY_PRECONDITION_BLOCKED",
        )
