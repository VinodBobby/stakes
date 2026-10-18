import unittest
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import patch

from app.main import app
from app.notifications import (
    NotificationList,
    StoredBroadcast,
    create_notification_broadcast,
    preview_notification,
)
from app.schemas import NotificationHtmlContentRequest, NotificationSendRequest
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class NotificationApiTests(unittest.TestCase):
    def test_send_persists_sanitized_broadcast_and_enqueues_only_its_id(self) -> None:
        repository = FakeNotificationRepository()
        queue = FakeNotificationQueue()

        with (
            patch("app.notifications._postal_address", return_value="123 Market St"),
            patch("app.notifications.record_audit_event"),
        ):
            response, created = create_notification_broadcast(
                ACCOUNT_ID,
                _send_request('<h1>Hello {{first_name}}</h1><script>bad()</script>'),
                repository=repository,
                queue_producer=queue,
                account_context=FakeAccountContext(),
            )

        self.assertTrue(created)
        self.assertEqual(response.status, "queued")
        self.assertNotIn("script", repository.sanitized_html)
        self.assertEqual(queue.envelopes[0]["payload"], {"broadcast_id": "broadcast-1"})
        self.assertNotIn("html", str(queue.envelopes[0]))

    def test_preview_uses_sanitized_html_and_the_shared_email_layout(self) -> None:
        repository = FakeNotificationRepository()
        with patch("app.notifications._postal_address", return_value="123 Market St"):
            preview = preview_notification(
                ACCOUNT_ID,
                list_key="weekly-notes",
                content=NotificationHtmlContentRequest(
                    mode="html",
                    subject="Notes for {{first_name}}",
                    html='<p onclick="bad()">Hi {{first_name}}</p>',
                ),
                repository=repository,
                account_context=FakeAccountContext(),
            )

        self.assertEqual(preview.subject, "Notes for Preview")
        self.assertIn("Hi Preview", preview.html)
        self.assertNotIn("onclick", preview.html)
        self.assertIn("Unsubscribe", preview.html)

    def test_existing_idempotency_key_returns_the_existing_broadcast(self) -> None:
        repository = FakeNotificationRepository(created=False)
        queue = FakeNotificationQueue()
        with (
            patch("app.notifications._postal_address", return_value="123 Market St"),
            patch("app.notifications.record_audit_event") as audit_event,
        ):
            response, created = create_notification_broadcast(
                ACCOUNT_ID,
                _send_request("<p>Hello</p>"),
                repository=repository,
                queue_producer=queue,
                account_context=FakeAccountContext(),
            )

        self.assertFalse(created)
        self.assertEqual(response.broadcast_id, "broadcast-1")
        self.assertEqual(len(queue.envelopes), 1)
        audit_event.assert_not_called()

    def test_routes_return_202_then_200_for_an_idempotent_retry(self) -> None:
        responses = [
            (StoredBroadcast("broadcast-1", ACCOUNT_ID, "queued", "subscribers"), True),
            (
                StoredBroadcast("broadcast-1", ACCOUNT_ID, "queued", "subscribers"),
                False,
            ),
        ]

        def create(*_args, **_kwargs):
            stored, created = responses.pop(0)
            from app.notifications import _broadcast_response

            return _broadcast_response(stored), created

        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        payload = _send_request("<p>Hello</p>").model_dump()
        with patch("app.main.create_notification_broadcast", side_effect=create):
            path = f"/accounts/{ACCOUNT_ID}/notifications/send"
            first = client.post(path, json=payload)
            second = client.post(path, json=payload)

        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["broadcast_id"], "broadcast-1")


@dataclass
class FakeAccountContext:
    request_id: str = "request-1"
    correlation_id: str = "correlation-1"
    actor: object = field(default_factory=lambda: SimpleNamespace(user_id="user-1"))

    def require_platform_account(self, platform_account_id: str) -> None:
        if platform_account_id != ACCOUNT_ID:
            raise AssertionError("unexpected account")


class FakeNotificationRepository:
    def __init__(self, *, created: bool = True) -> None:
        self.created = created
        self.sanitized_html = ""
        self.notification_list = NotificationList(
            id="list-1",
            platform_account_id=ACCOUNT_ID,
            key="weekly-notes",
            name="Weekly notes",
            category="marketing",
        )

    def active_list(self, _account_id: str, _list_key: str) -> NotificationList:
        return self.notification_list

    def save_broadcast(self, *, sanitized_html: str, **_kwargs):
        self.sanitized_html = sanitized_html
        return (
            StoredBroadcast("broadcast-1", ACCOUNT_ID, "queued", "subscribers"),
            self.created,
        )

    def get_broadcast(self, *_args):
        return None

    def list_broadcasts(self, *_args, **_kwargs):
        return []

    def cancel_broadcast(self, *_args):
        return None


class FakeNotificationQueue:
    def __init__(self) -> None:
        self.envelopes: list[dict[str, object]] = []

    def enqueue(self, _queue_name: str, envelope: dict[str, object]) -> None:
        self.envelopes.append(envelope)


def _send_request(html: str) -> NotificationSendRequest:
    return NotificationSendRequest.model_validate(
        {
            "idempotency_key": "weekly-2026-10-18",
            "list_key": "weekly-notes",
            "notification_type": "newsletter.weekly",
            "channels": ["email"],
            "audience": {"type": "subscribers"},
            "content": {"mode": "html", "subject": "Weekly notes", "html": html},
        }
    )
