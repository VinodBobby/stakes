import unittest
from unittest.mock import patch

from app.audit_events import list_audit_events, reset_audit_event_store
from app.main import app
from app.release_gates import (
    _current_risk_reason_codes,
    get_release_gate_readiness,
    sign_off_release_gates,
)
from app.schemas import ReleaseGateSignoffRequest, RiskCheckResponse
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class ReleaseGateTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_audit_event_store()

    def test_readiness_exposes_scope_owners_evidence_and_decisions(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{ACCOUNT_ID}/release-gates")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "blocked")
        self.assertEqual(body["scope"]["environment"], "live")
        self.assertEqual(body["scope"]["duration_days"], 30)
        self.assertEqual(body["scope"]["max_strategy_allocation_pct"], 10)
        self.assertEqual(body["scope"]["max_strategy_drawdown_pct"], 30)
        self.assertEqual(body["scope"]["max_capital_usd"], 0)
        self.assertEqual(body["scope"]["account_ids"], [])
        self.assertIn(
            "LIVE_ALPACA_EXECUTABLE_ACCOUNT_REQUIRED",
            " ".join(
                code
                for check in body["checks"]
                for code in check["reason_codes"]
            ),
        )
        self.assertGreaterEqual(len(body["checks"]), 8)
        self.assertTrue(
            all(
                check["owner"]
                and check["evidence"]
                and check["decision"] in {"pass", "fail"}
                for check in body["checks"]
            )
        )
        self.assertIn("PROVIDER_LIVE_PILOT_NO_GO", " ".join(
            code
            for check in body["checks"]
            for code in check["reason_codes"]
        ))

    def test_blocked_signoff_is_audited_and_rejected(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            f"/accounts/{ACCOUNT_ID}/release-gates/sign-off",
            json={
                "confirmed": True,
                "reason": "Reviewed the current live pilot blockers.",
            },
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "RELEASE_GATES_NOT_READY")
        events = list_audit_events(
            ACCOUNT_ID,
            action="release.gate_signed_off",
            object_type="release_gate",
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].outcome, "blocked")
        self.assertEqual(events[0].actor_id, "usr-admin")
        self.assertIn("RELEASE_GATE_SIGNOFF_BLOCKED", events[0].reason_codes)

    def test_ready_signoff_records_successful_approval(self) -> None:
        readiness = get_release_gate_readiness(ACCOUNT_ID)
        ready = readiness.model_copy(
            update={
                "status": "ready",
                "checks": [
                    check.model_copy(update={"decision": "pass", "reason_codes": []})
                    for check in readiness.checks
                ],
            }
        )

        with patch("app.release_gates.get_release_gate_readiness", return_value=ready):
            result = sign_off_release_gates(
                ACCOUNT_ID,
                ReleaseGateSignoffRequest(
                    confirmed=True,
                    reason="All release evidence was reviewed by the release owner.",
                ),
                actor_user_id="usr-admin",
            )

        self.assertEqual(result.approval.status, "approved")
        self.assertEqual(result.approval.actor_user_id, "usr-admin")
        self.assertIsNotNone(result.approval.audit_event_id)
        events = list_audit_events(
            ACCOUNT_ID,
            action="release.gate_signed_off",
            object_type="release_gate",
        )
        self.assertEqual(events[-1].outcome, "succeeded")

    def test_signoff_requires_explicit_confirmation(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            f"/accounts/{ACCOUNT_ID}/release-gates/sign-off",
            json={"confirmed": False, "reason": "Not ready"},
        )

        self.assertEqual(response.status_code, 422)
        self.assertNotIn("release.gate_signed_off", response.text)

    def test_signoff_rejects_whitespace_only_reason(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            f"/accounts/{ACCOUNT_ID}/release-gates/sign-off",
            json={"confirmed": True, "reason": "   "},
        )

        self.assertEqual(response.status_code, 422)
        self.assertNotIn("release.gate_signed_off", response.text)

    def test_approval_is_invalidated_when_readiness_evidence_changes(self) -> None:
        readiness = get_release_gate_readiness(ACCOUNT_ID)
        ready = readiness.model_copy(
            update={
                "status": "ready",
                "checks": [
                    check.model_copy(update={"decision": "pass", "reason_codes": []})
                    for check in readiness.checks
                ],
            }
        )

        with patch("app.release_gates.get_release_gate_readiness", return_value=ready):
            sign_off_release_gates(
                ACCOUNT_ID,
                ReleaseGateSignoffRequest(
                    confirmed=True,
                    reason="Approved this exact readiness evidence.",
                ),
                actor_user_id="usr-admin",
            )

        current = get_release_gate_readiness(ACCOUNT_ID)
        self.assertEqual(current.approval.status, "not_approved")
        self.assertIn("stale", current.approval.reason or "")

    def test_current_risk_evidence_requires_both_strategy_checks(self) -> None:
        allocation_check = RiskCheckResponse(
            id="risk-allocation",
            platform_account_id=ACCOUNT_ID,
            scope="account",
            gate="strategy_allocation",
            status="passed",
            object_type="automation_deployment",
            object_id="deployment-1",
            reason_codes=[],
            evaluated_at="2026-08-20T15:00:00Z",
            strategy_id="strategy-1",
            connected_financial_account_id="account-1",
        )

        reasons = _current_risk_reason_codes(
            strategy_ids={"strategy-1"},
            account_ids={"account-1"},
            checks=[allocation_check],
            errors=[],
        )

        self.assertIn("CURRENT_STRATEGY_RISK_CHECK_INCOMPLETE", reasons)

    def test_blocked_current_risk_evidence_without_reason_codes_fails_closed(
        self,
    ) -> None:
        checks = [
            RiskCheckResponse(
                id="risk-allocation",
                platform_account_id=ACCOUNT_ID,
                scope="account",
                gate="strategy_allocation",
                status="passed",
                object_type="automation_deployment",
                object_id="deployment-1",
                reason_codes=[],
                evaluated_at="2026-08-20T15:00:00Z",
                strategy_id="strategy-1",
                connected_financial_account_id="account-1",
            ),
            RiskCheckResponse(
                id="risk-drawdown",
                platform_account_id=ACCOUNT_ID,
                scope="account",
                gate="strategy_drawdown",
                status="blocked",
                object_type="automation_deployment",
                object_id="deployment-1",
                reason_codes=[],
                evaluated_at="2026-08-20T15:00:00Z",
                strategy_id="strategy-1",
                connected_financial_account_id="account-1",
            ),
        ]

        reasons = _current_risk_reason_codes(
            strategy_ids={"strategy-1"},
            account_ids={"account-1"},
            checks=checks,
            errors=[],
        )

        self.assertIn("CURRENT_STRATEGY_RISK_CHECK_BLOCKED", reasons)

    def test_rollback_test_evidence_requires_correlated_run_id(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        for armed, reason in (
            (True, "Start rollback drill"),
            (False, "End rollback drill"),
        ):
            response = client.patch(
                f"/accounts/{ACCOUNT_ID}/execution-controls/emergency-stop",
                json={
                    "armed": armed,
                    "reason": reason,
                    "confirmed": True,
                    "test_run_id": "rollback-drill-1",
                    "test_evidence_confirmed": True,
                },
            )
            self.assertEqual(response.status_code, 200)

        events = list_audit_events(
            ACCOUNT_ID,
            action="execution.emergency_stop_armed",
        ) + list_audit_events(
            ACCOUNT_ID,
            action="execution.emergency_stop_released",
        )
        self.assertEqual(len(events), 2)
        self.assertEqual({event.test_run_id for event in events}, {"rollback-drill-1"})
        self.assertTrue(
            all(
                {
                    "EMERGENCY_STOP_TEST_PASSED",
                    "ROLLBACK_TEST_PASSED",
                    "INCIDENT_RESPONSE_TESTED",
                }.issubset(event.reason_codes)
                for event in events
            )
        )
        rollback_check = next(
            check
            for check in get_release_gate_readiness(ACCOUNT_ID).checks
            if check.id == "rollback_kill_switch"
        )
        self.assertEqual(rollback_check.decision, "pass")


if __name__ == "__main__":
    unittest.main()
