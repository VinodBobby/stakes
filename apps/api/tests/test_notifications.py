import unittest
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import patch

from app.auth import AuthContext
from app.main import app
from app.notifications import (
    NotificationList,
    StoredBroadcast,
    _broadcast_response,
    create_notification_broadcast,
    preview_notification,
)
from app.schemas import NotificationHtmlContentRequest, NotificationSendRequest
from fastapi import HTTPException
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class NotificationApiTests(unittest.TestCase):
    def test_openapi_groups_notification_routes_for_swagger(self) -> None:
        schema = app.openapi()

        self.assertEqual(schema["info"]["title"], "Stakes API")
        self.assertIn(
            "Notification broadcasts",
            {tag["name"] for tag in schema["tags"]},
        )
        self.assertEqual(
            schema["paths"][
                "/accounts/{platform_account_id}/notifications/send"
            ]["post"]["summary"],
            "Queue a notification broadcast to subscribed contacts",
        )
        self.assertEqual(
            schema["paths"]["/subscriptions/subscribe"]["post"]["tags"],
            ["Public subscriptions"],
        )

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
        self.assertEqual(len(queue.envelopes), 0)
        audit_event.assert_not_called()

    def test_broadcast_response_exposes_complaint_rate(self) -> None:
        response = _broadcast_response(
            StoredBroadcast(
                "broadcast-1",
                ACCOUNT_ID,
                "dispatched",
                "subscribers",
                total_recipients=10,
                sent_count=8,
                complaint_count=1,
            )
        )

        self.assertEqual(response.total_recipients, 10)
        self.assertEqual(response.sent_count, 8)
        self.assertEqual(response.complaint_count, 1)
        self.assertEqual(response.complaint_rate, 0.125)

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

    def test_service_principal_cannot_send_raw_html_without_permission(self) -> None:
        repository = FakeNotificationRepository()
        context = FakeAccountContext(
            actor=AuthContext(
                user_id="service:service-1",
                email="",
                role="service",
                claims={},
                principal_type="service",
                service_principal_id="service-1",
                platform_account_id=ACCOUNT_ID,
                scopes=frozenset({"notifications:broadcast"}),
                allowed_audience_types=frozenset({"subscribers"}),
            )
        )

        with self.assertRaises(HTTPException) as raised:
            create_notification_broadcast(
                ACCOUNT_ID,
                _send_request("<p>Hello</p>"),
                repository=repository,
                queue_producer=FakeNotificationQueue(),
                account_context=context,
            )

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.detail, "RAW_HTML_NOT_ALLOWED")

    def test_service_principal_send_respects_its_request_rate_limit(self) -> None:
        context = FakeAccountContext(
            actor=AuthContext(
                user_id="service:service-1",
                email="",
                role="service",
                claims={},
                principal_type="service",
                service_principal_id="service-1",
                service_key_id="ABCDEF234567",
                platform_account_id=ACCOUNT_ID,
                scopes=frozenset(
                    {"notifications:send", "notifications:broadcast"}
                ),
                allowed_audience_types=frozenset({"subscribers"}),
                allow_raw_html=True,
                rate_limit_per_minute=1,
            )
        )

        with (
            patch(
                "app.notifications.redis.Redis.from_url",
                return_value=FakeRateLimitClient(request_count=2),
            ),
            self.assertRaises(HTTPException) as raised,
        ):
            create_notification_broadcast(
                ACCOUNT_ID,
                _send_request("<p>Hello</p>"),
                repository=FakeNotificationRepository(),
                queue_producer=FakeNotificationQueue(),
                account_context=context,
            )

        self.assertEqual(raised.exception.status_code, 429)
        self.assertEqual(
            raised.exception.detail, "SERVICE_PRINCIPAL_RATE_LIMIT_EXCEEDED"
        )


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


@dataclass
class FakeRateLimitClient:
    request_count: int

    def incr(self, _key: str) -> int:
        return self.request_count

    def expire(self, _key: str, _seconds: int) -> None:
        return None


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
