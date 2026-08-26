import unittest
from unittest.mock import patch

from app.audit_events import (
    MemoryAuditEventStore,
    PostgresAuditEventStore,
    list_audit_events,
    record_audit_event,
    reset_audit_event_store,
)
from app.config import settings
from app.main import app, audit_events
from app.schemas import AuditEventResponse
from fastapi.testclient import TestClient
from stakes_runtime.errors import ErrorCategory, ErrorDescriptor, StakesError


class AuditEventTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_audit_event_store()

    def test_sample_events_cover_required_audit_actions(self) -> None:
        events = list_audit_events("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1")

        self.assertEqual(len(events), 9)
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
                "prediction_market.real_preview_blocked",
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

    def test_records_persisted_account_scoped_audit_event(self) -> None:
        store = MemoryAuditEventStore()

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
            store=store,
        )
        listed = list_audit_events(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            outcome="blocked",
            store=store,
        )

        self.assertEqual(
            [persisted.audit_event_id for persisted in listed],
            [event.audit_event_id],
        )
        self.assertEqual(listed[0].platform_account_id, event.platform_account_id)

    def test_persists_canonical_error_fields_at_audit_boundary(self) -> None:
        store = MemoryAuditEventStore()
        error = StakesError(
            ErrorDescriptor(
                code="PROVIDER_UNAVAILABLE",
                category=ErrorCategory.PROVIDER,
                message="The provider is temporarily unavailable.",
                retryable=True,
                http_status=503,
            ),
            details={"api_secret": "should-not-leak"},
        )

        record_audit_event(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            action="broker_fallback.used",
            object_type="broker_fallback_policy",
            object_id="fallback-policy-error",
            outcome="failed",
            error=error,
            store=store,
        )

        event = list_audit_events(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            action="broker_fallback.used",
            store=store,
        )[0]
        self.assertEqual(event.reason_codes, ["PROVIDER_UNAVAILABLE"])
        self.assertEqual(event.error["category"], "provider")
        self.assertTrue(event.error["retryable"])
        self.assertEqual(event.error["details"]["[REDACTED]"], "[REDACTED]")

    def test_postgres_store_writes_audit_event_without_raw_secret_data(self) -> None:
        state: dict[str, object] = {"events": {}, "executed": []}
        store = PostgresAuditEventStore("postgresql://db/stakes")

        with patch("app.audit_events.psycopg.connect", _connect_stub(state)):
            event = record_audit_event(
                platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                actor_type="system",
                actor_id="stakes-api",
                action="broker_fallback.used",
                object_type="broker_fallback_policy",
                object_id="fallback-policy-001",
                reason_codes=["ENV_PAPER_FALLBACK_SELECTED"],
                occurred_at="2026-05-13T15:40:00Z",
                store=store,
            )
            listed = list_audit_events(
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                action="broker_fallback.used",
                store=store,
            )

        self.assertEqual(
            [persisted.audit_event_id for persisted in listed],
            [event.audit_event_id],
        )
        insert_params = [
            params
            for query, params in state["executed"]
            if "insert into audit_events" in query.lower()
        ][0]
        self.assertEqual(insert_params["credential_source"], "env_paper_fallback")
        self.assertEqual(
            insert_params["metadata"].obj["audit_event_id"],
            event.audit_event_id,
        )
        self.assertNotIn("secret", str(insert_params["metadata"].obj).lower())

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

    def test_endpoint_filters_prediction_market_audit_events(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/audit-events",
            params={"action": "prediction_market.real_preview_blocked"},
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["object_type"], "prediction_market_order_preview")
        self.assertEqual(body[0]["outcome"], "blocked")
        self.assertIn("GEOBLOCK_NOT_CHECKED", body[0]["reason_codes"])
        self.assertFalse(body[0]["request_metadata"])
        self.assertNotIn("secret", response.text.lower())

    def test_supabase_account_context_audits_are_visible_in_canonical_history(
        self,
    ) -> None:
        original_auth_mode = settings.auth_mode
        try:
            settings.auth_mode = "supabase"
            event = AuditEventResponse(
                audit_event_id="aud-account-context-row-1",
                platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                actor_type="user",
                actor_id="supabase-user-1",
                action="account.context_switched",
                object_type="platform_account",
                object_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                outcome="succeeded",
                reason_codes=["ACTIVE_PLATFORM_ACCOUNT_SELECTED"],
                request_metadata=None,
                idempotency_key="audit:account-context-row-1",
                occurred_at="2026-08-23T23:00:00Z",
            )
            with patch(
                "app.main.list_account_context_audit_events",
                return_value=[event],
            ):
                events = audit_events(
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    action="account.context_switched",
                )
        finally:
            settings.auth_mode = original_auth_mode

        self.assertEqual(
            [audit.audit_event_id for audit in events],
            [event.audit_event_id],
        )
        self.assertEqual(events[0].object_type, "platform_account")

    def test_endpoint_accepts_pilot_enrollment_object_type(self) -> None:
        record_audit_event(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            action="pilot.enrollment_activated",
            object_type="pilot_enrollment",
            object_id="pilot-enrollment-test",
            reason_codes=["PILOT_ENROLLMENT_ACTIVATED"],
        )
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/audit-events",
            params={"object_type": "pilot_enrollment"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["object_type"], "pilot_enrollment")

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
            {
                "decision.evaluated",
                "order_preview.created",
                "prediction_market.real_preview_blocked",
            },
        )


class _CursorStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state
        self._rows: list[tuple[dict[str, object]]] = []

    def __enter__(self) -> "_CursorStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.state["executed"].append((query, params))
        normalized = " ".join(query.lower().split())
        events = self.state["events"]

        if "insert into audit_events" in normalized:
            assert isinstance(params, dict)
            events[params["id"]] = {
                "platform_account_id": params["platform_account_id"],
                "metadata": params["metadata"].obj,
            }
            self._rows = []
            return

        if normalized.startswith("select metadata"):
            assert isinstance(params, tuple)
            platform_account_id = params[0]
            self._rows = [
                (event["metadata"],)
                for event in events.values()
                if event["platform_account_id"] == platform_account_id
            ]

    def fetchall(self) -> list[tuple[dict[str, object]]]:
        return self._rows


class _ConnectionStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state

    def __enter__(self) -> "_ConnectionStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self) -> _CursorStub:
        return _CursorStub(self.state)


def _connect_stub(state: dict[str, object]):
    def connect(*_args: object, **_kwargs: object) -> _ConnectionStub:
        return _ConnectionStub(state)

    return connect
