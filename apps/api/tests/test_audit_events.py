import unittest

from app.audit_events import list_audit_events, record_audit_event
from app.main import app
from fastapi.testclient import TestClient


class AuditEventTests(unittest.TestCase):
    def test_sample_events_cover_required_audit_actions(self) -> None:
        events = list_audit_events("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1")

        self.assertEqual(len(events), 8)
        self.assertEqual(
            {event.action for event in events},
            {
                "strategy.created",
                "strategy.validation_completed",
                "decision.evaluated",
                "backtest.completed",
                "confidence.changed",
                "order_preview.created",
                "paper_order.submitted",
                "alpaca.request_recorded",
            },
        )
        self.assertTrue(
            all(
                event.platform_account_id == "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
                for event in events
            )
        )
        self.assertEqual(len({event.idempotency_key for event in events}), len(events))

    def test_records_deterministic_account_scoped_audit_event(self) -> None:
        event = record_audit_event(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            actor_type="system",
            actor_id="stakes-api",
            action="decision.evaluated",
            object_type="decision",
            object_id="dec-001",
            outcome="blocked",
            reason_codes=["PORTFOLIO_STALE_OR_UNRECONCILED"],
            occurred_at="2026-05-13T15:40:00Z",
        )
        duplicate = record_audit_event(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            actor_type="system",
            actor_id="stakes-api",
            action="decision.evaluated",
            object_type="decision",
            object_id="dec-001",
            outcome="blocked",
            reason_codes=["PORTFOLIO_STALE_OR_UNRECONCILED"],
            occurred_at="2026-05-13T15:40:00Z",
        )

        self.assertEqual(event.audit_event_id, duplicate.audit_event_id)
        self.assertEqual(event.outcome, "blocked")
        self.assertEqual(event.reason_codes, ["PORTFOLIO_STALE_OR_UNRECONCILED"])

    def test_endpoint_filters_and_omits_raw_alpaca_payloads(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/audit-events",
            params={"action": "alpaca.request_recorded"},
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["object_type"], "alpaca_request")
        self.assertEqual(body[0]["request_metadata"]["provider"], "ALPACA")
        self.assertFalse(body[0]["request_metadata"]["raw_payload_stored"])
        self.assertNotIn("secret", response.text.lower())

    def test_endpoint_filters_blocked_events(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/audit-events",
            params={"outcome": "blocked"},
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            {event["action"] for event in body},
            {"decision.evaluated", "order_preview.created"},
        )
