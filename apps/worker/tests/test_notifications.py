# ruff: noqa: E501

from __future__ import annotations

import json
import unittest
from dataclasses import replace

from app.jobs import WorkerAccountContextError, WorkerJobEnvelope
from app.notifications.delivery import DeliveryRecord, NotificationDeliveryHandler
from app.notifications.fanout import (
    BroadcastRecord,
    FanoutCandidate,
    NotificationFanoutHandler,
)
from app.notifications.imports import ContactImport, ContactImportHandler
from app.notifications.relay import NotificationOutboxRelay, UnpublishedDelivery
from app.notifications.senders import (
    EmailSenderError,
    OutboundEmail,
    SmtpEmailSender,
    _message,
)
from stakes_runtime.config import EnvReader, read_notification_settings


class NotificationDeliveryTests(unittest.TestCase):
    def test_delivery_sends_a_list_email_after_claiming(self) -> None:
        repository = FakeDeliveryRepository(_delivery())
        sender = FakeEmailSender()
        handler = NotificationDeliveryHandler(
            repository=repository,
            sender=sender,
            settings=notification_settings(),
        )

        result = handler(_envelope("notification", _delivery_payload()))

        self.assertEqual(result, {"delivery_id": "delivery-1", "status": "sent"})
        self.assertTrue(repository.claimed)
        self.assertEqual(repository.sent, [("console", "sender-1")])
        self.assertEqual(len(sender.messages), 1)
        self.assertIn("Unsubscribe", sender.messages[0].html)
        self.assertTrue(sender.messages[0].unsubscribe_url)

    def test_delivery_retries_temporary_sender_failures(self) -> None:
        repository = FakeDeliveryRepository(_delivery())
        handler = NotificationDeliveryHandler(
            repository=repository,
            sender=FakeEmailSender(error=EmailSenderError("SMTP_421", retryable=True)),
            settings=notification_settings(),
        )

        with self.assertRaises(EmailSenderError):
            handler(_envelope("notification", _delivery_payload()))

        self.assertEqual(repository.marked, [("failed_retryable", "SMTP_421")])

    def test_delivery_suppresses_permanent_sender_failures(self) -> None:
        repository = FakeDeliveryRepository(_delivery())
        handler = NotificationDeliveryHandler(
            repository=repository,
            sender=FakeEmailSender(error=EmailSenderError("SMTP_550", retryable=False)),
            settings=notification_settings(),
        )

        with self.assertRaises(EmailSenderError):
            handler(_envelope("notification", _delivery_payload()))

        self.assertEqual(repository.permanent, [("SMTP_550", "console")])

    def test_delivery_rejects_another_account(self) -> None:
        handler = NotificationDeliveryHandler(
            repository=FakeDeliveryRepository(_delivery()),
            sender=FakeEmailSender(),
            settings=notification_settings(),
        )
        envelope = _envelope("notification", _delivery_payload(), account_id="other")

        with self.assertRaises(WorkerAccountContextError):
            handler(envelope)

    def test_delivery_skips_a_paused_list(self) -> None:
        delivery = replace(_delivery(), list_status="paused")
        repository = FakeDeliveryRepository(delivery)
        handler = NotificationDeliveryHandler(
            repository=repository,
            sender=FakeEmailSender(),
            settings=notification_settings(),
        )

        result = handler(_envelope("notification", _delivery_payload()))

        self.assertEqual(result["status"], "skipped_cancelled")
        self.assertEqual(repository.marked, [("skipped_cancelled", None)])

    def test_delivery_renders_the_safe_system_notice_template(self) -> None:
        delivery = replace(
            _delivery(),
            template_key="system_notice",
            data={"title": "Trade call ready", "body": "Review <AAPL> now."},
            subject=None,
            html_body=None,
            text_body=None,
        )
        sender = FakeEmailSender()
        handler = NotificationDeliveryHandler(
            repository=FakeDeliveryRepository(delivery),
            sender=sender,
            settings=notification_settings(),
        )

        handler(_envelope("notification", _delivery_payload()))

        self.assertEqual(sender.messages[0].subject, "Trade call ready")
        self.assertIn("&lt;AAPL&gt;", sender.messages[0].html)


class NotificationFanoutTests(unittest.TestCase):
    def test_custom_fanout_processes_each_page_once(self) -> None:
        broadcast = _broadcast()
        repository = FakeFanoutRepository(
            broadcast,
            [
                [_candidate("contact-1"), _candidate("contact-2")],
                [_candidate("contact-3")],
            ],
        )
        handler = NotificationFanoutHandler(
            repository=repository,
            settings=notification_settings(NOTIFICATIONS_FANOUT_PAGE_SIZE="2"),
            audience_source=None,
        )

        result = handler(
            _envelope("notification_fanout", {"broadcast_id": broadcast.id})
        )

        self.assertEqual(result["status"], "dispatched")
        self.assertEqual(result["created"], 3)
        self.assertEqual(repository.materialized, [2, 1])
        self.assertEqual(repository.checkpoints, ["contact-2", "contact-3"])
        self.assertTrue(repository.dispatched)


class ContactImportTests(unittest.TestCase):
    def test_import_processes_pages_until_complete(self) -> None:
        contact_import = ContactImport(
            id="import-1",
            platform_account_id="account-1",
            list_id="list-1",
            mode="subscribe",
            require_confirmation=True,
            status="queued",
            cursor=0,
            requested_by_user_id="user-1",
            consent_basis="consent",
            consent_description="form",
        )
        repository = FakeImportRepository(contact_import, [1_000, 12])
        handler = ContactImportHandler(repository=repository)

        result = handler(_envelope("contact_import", {"import_id": "import-1"}))

        self.assertEqual(
            result, {"import_id": "import-1", "status": "completed", "processed": 1012}
        )
        self.assertTrue(repository.completed)


class NotificationRelayTests(unittest.TestCase):
    def test_relay_publishes_identifier_only_envelope(self) -> None:
        delivery = UnpublishedDelivery(
            delivery_id="delivery-1",
            notification_id="notification-1",
            platform_account_id="account-1",
            channel="email",
            requested_by_user_id="user-1",
            correlation_id="correlation-1",
        )
        repository = FakeRelayRepository([delivery])
        queue = FakeQueue()
        relay = NotificationOutboxRelay(
            repository=repository,
            queue_client=queue,
            stream_maxlen=100,
            backpressure_limit=10,
            email_enabled=True,
            proof_retention_days=None,
        )

        self.assertEqual(relay.republish_unpublished(), 1)
        payload = json.loads(queue.items[0][1]["payload"])
        self.assertEqual(payload["payload"]["delivery_id"], "delivery-1")
        self.assertNotIn("email", payload["payload"])
        self.assertEqual(repository.published, [delivery])


class SmtpEmailSenderTests(unittest.TestCase):
    def test_sender_uses_address_only_for_smtp_and_builds_multipart_email(self) -> None:
        smtp = FakeSmtp()
        sender = SmtpEmailSender(
            host="smtp.example.com",
            port=587,
            username="user",
            password="secret",
        )
        sender._connections.smtp = smtp
        outbound = OutboundEmail(
            delivery_id="delivery-1",
            recipient="person@example.com",
            subject="Subject",
            text="Plain",
            html="<p>HTML</p>",
            sender="Stakes <notes@example.com>",
            reply_to="reply@example.com",
            list_id_header="<weekly.account.notify>",
            unsubscribe_url="https://api.example.com/subscriptions/unsubscribe?token=x",
        )

        self.assertEqual(sender.send(outbound), "message-1")
        self.assertEqual(smtp.mail_from, "notes@example.com")
        message = _message(outbound)
        self.assertEqual(message.get_content_type(), "multipart/alternative")
        self.assertEqual(
            [part.get_content_type() for part in message.iter_parts()],
            ["text/plain", "text/html"],
        )
        self.assertEqual(message["X-Stakes-Delivery-Id"], "delivery-1")
        self.assertTrue(message["List-Unsubscribe"])


class FakeEmailSender:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.messages: list[OutboundEmail] = []

    def send(self, message: OutboundEmail) -> str:
        self.messages.append(message)
        if self.error is not None:
            raise self.error
        return "sender-1"


class FakeDeliveryRepository:
    def __init__(self, delivery: DeliveryRecord) -> None:
        self.delivery = delivery
        self.claimed = False
        self.marked: list[tuple[str, str | None]] = []
        self.sent: list[tuple[str, str]] = []
        self.permanent: list[tuple[str, str]] = []

    def load_delivery(self, _delivery_id: str) -> DeliveryRecord:
        return self.delivery

    def claim_delivery(self, _delivery: DeliveryRecord) -> bool:
        self.claimed = True
        return True

    def mark_delivery(
        self,
        _delivery: DeliveryRecord,
        status: str,
        *,
        error: str | None = None,
    ) -> None:
        self.marked.append((status, error))

    def mark_sent(
        self,
        _delivery: DeliveryRecord,
        provider: str,
        message_id: str,
    ) -> None:
        self.sent.append((provider, message_id))

    def mark_permanent_failure(
        self,
        _delivery: DeliveryRecord,
        *,
        error: str,
        provider: str,
    ) -> None:
        self.permanent.append((error, provider))


class FakeFanoutRepository:
    def __init__(
        self, broadcast: BroadcastRecord, pages: list[list[FanoutCandidate]]
    ) -> None:
        self.broadcast = broadcast
        self.pages = pages
        self.materialized: list[int] = []
        self.checkpoints: list[str] = []
        self.dispatched = False

    def load_broadcast(self, _broadcast_id: str) -> BroadcastRecord:
        return self.broadcast

    def custom_candidates(
        self,
        _broadcast: BroadcastRecord,
        *,
        after: str | None,
        limit: int,
    ) -> list[FanoutCandidate]:
        del after, limit
        return self.pages.pop(0) if self.pages else []

    def system_contact_candidates(
        self, *_args: object, **_kwargs: object
    ) -> list[FanoutCandidate]:
        return []

    def upsert_system_member(
        self, *_args: object, **_kwargs: object
    ) -> FanoutCandidate:
        raise AssertionError("Unexpected system audience")

    def materialize(
        self,
        _broadcast: BroadcastRecord,
        candidates: list[FanoutCandidate],
        *,
        settings: object,
    ) -> int:
        del settings
        self.materialized.append(len(candidates))
        return len(candidates)

    def mark_dispatched(self, _broadcast: BroadcastRecord) -> None:
        self.dispatched = True

    def checkpoint(self, _broadcast: BroadcastRecord, cursor: str) -> None:
        self.checkpoints.append(cursor)


class FakeImportRepository:
    def __init__(self, contact_import: ContactImport, pages: list[int]) -> None:
        self.contact_import = contact_import
        self.pages = pages
        self.completed = False

    def load_import(self, _import_id: str) -> ContactImport:
        return self.contact_import

    def process_page(self, _contact_import: ContactImport, *, limit: int) -> int:
        self.assert_limit(limit)
        return self.pages.pop(0) if self.pages else 0

    def assert_limit(self, limit: int) -> None:
        if limit != 1_000:
            raise AssertionError("Unexpected import page size")

    def complete(self, _contact_import: ContactImport) -> None:
        self.completed = True


class FakeRelayRepository:
    def __init__(self, deliveries: list[UnpublishedDelivery]) -> None:
        self.deliveries = deliveries
        self.published: list[UnpublishedDelivery] = []

    def unpublished_deliveries(self, **_kwargs: object) -> list[UnpublishedDelivery]:
        return self.deliveries

    def mark_published(self, delivery: UnpublishedDelivery) -> bool:
        self.published.append(delivery)
        return True

    def run_maintenance(self, **_kwargs: object) -> None:
        return None


class FakeQueue:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, str]]] = []
        self.lock: str | None = None

    def xadd(self, name: str, fields: dict[str, str], **_kwargs: object) -> str:
        self.items.append((name, fields))
        return "1-0"

    def xlen(self, _name: str) -> int:
        return len(self.items)

    def set(self, _name: str, value: str, **_kwargs: object) -> bool:
        if self.lock is not None:
            return False
        self.lock = value
        return True

    def eval(self, _script: str, _numkeys: int, _key: str, owner: str) -> int:
        if self.lock == owner:
            self.lock = None
            return 1
        return 0


class FakeSmtp:
    def __init__(self) -> None:
        self.mail_from: str | None = None

    def mail(self, sender: str) -> tuple[int, bytes]:
        self.mail_from = sender
        return 250, b"ok"

    def rcpt(self, _recipient: str) -> tuple[int, bytes]:
        return 250, b"ok"

    def data(self, _message: bytes) -> tuple[int, bytes]:
        return 250, b"message-1"


def notification_settings(**overrides: str):
    values = {
        "NOTIFICATIONS_EMAIL_ENABLED": "true",
        "NOTIFICATIONS_EMAIL_PROVIDER": "console",
        "NOTIFICATIONS_EMAIL_FROM": "Stakes <notes@example.com>",
        "NOTIFICATIONS_UNSUBSCRIBE_SECRETS": "k1:testing-secret",
        "NOTIFICATIONS_PUBLIC_API_BASE_URL": "http://api.example.com",
        "NOTIFICATIONS_WEB_BASE_URL": "http://app.example.com",
        "NOTIFICATIONS_POSTAL_ADDRESS": "1 Main Street",
    }
    values.update(overrides)
    return read_notification_settings(EnvReader(values))


def _delivery() -> DeliveryRecord:
    return DeliveryRecord(
        delivery_id="delivery-1",
        notification_id="notification-1",
        platform_account_id="account-1",
        channel="email",
        delivery_status="pending",
        contact_id="contact-1",
        address_hash="hash-1",
        email="person@example.com",
        contact_status="active",
        user_id=None,
        first_name="Person",
        last_name=None,
        attributes={},
        list_id="list-1",
        list_key="weekly",
        list_name="Weekly notes",
        list_kind="custom",
        list_category="marketing",
        list_status="active",
        subscription_status="subscribed",
        category="marketing",
        notification_type="newsletter.weekly",
        template_key=None,
        data={},
        broadcast_status="dispatched",
        subject="Hello {{first_name}}",
        html_body="<p>Welcome</p>",
        text_body=None,
        is_suppressed=False,
        jurisdiction="unknown",
        gdpr_lawful_basis="unknown",
        casl_consent_type="unknown",
        casl_implied_consent_expires_at=None,
    )


def _broadcast() -> BroadcastRecord:
    return BroadcastRecord(
        id="broadcast-1",
        platform_account_id="account-1",
        requested_by_user_id="user-1",
        list_id="list-1",
        list_kind="custom",
        list_category="marketing",
        category="marketing",
        notification_type="newsletter.weekly",
        channels=("email",),
        template_key=None,
        template_data={},
        status="queued",
        fanout_cursor=None,
    )


def _candidate(contact_id: str) -> FanoutCandidate:
    return FanoutCandidate(
        contact_id=contact_id,
        address_hash=f"hash-{contact_id}",
        contact_status="active",
        user_id=None,
        subscription_status="subscribed",
        is_active_account_member=False,
        is_suppressed=False,
        jurisdiction="unknown",
        gdpr_lawful_basis="unknown",
        casl_consent_type="unknown",
        casl_implied_consent_expires_at=None,
    )


def _delivery_payload() -> dict[str, str]:
    return {
        "delivery_id": "delivery-1",
        "notification_id": "notification-1",
        "channel": "email",
    }


def _envelope(
    job_name: str,
    payload: dict[str, str],
    *,
    account_id: str = "account-1",
) -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id=f"job-{job_name}",
        job_name=job_name,  # type: ignore[arg-type]
        queue_name=f"stakes:{job_name}",
        platform_account_id=account_id,
        requested_by_user_id="user-1",
        trace_id="trace-1",
        request_key=f"request-{job_name}",
        payload=payload,
    )
