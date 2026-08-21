import unittest
from unittest.mock import patch

from app.audit_events import list_audit_events, reset_audit_event_store
from app.main import app
from app.release_gates import get_release_gate_readiness, sign_off_release_gates
from app.schemas import ReleaseGateSignoffRequest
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


if __name__ == "__main__":
    unittest.main()
