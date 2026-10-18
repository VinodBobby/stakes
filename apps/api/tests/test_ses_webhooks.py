from __future__ import annotations

import asyncio
import base64
import json
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from app.main import app
from app.ses_webhooks import (
    AwsSnsWebhookVerifier,
    PostgresSesFeedbackRepository,
    SesWebhookConfigurationError,
    SnsSignatureError,
    _canonical_message,
    process_ses_sns_webhook,
)
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from stakes_notifications.contacts import email_hash

TOPIC_ARN = "arn:aws:sns:us-east-1:123456789012:stakes-ses-feedback"


class SesSnsWebhookTests(unittest.TestCase):
    def test_permanent_bounce_suppresses_and_cleans_every_matching_contact(
        self,
    ) -> None:
        repository = FakeFeedbackRepository()

        result = asyncio.run(
            process_ses_sns_webhook(
                _notification_envelope(
                    {
                        "notificationType": "Bounce",
                        "bounce": {
                            "bounceType": "Permanent",
                            "bouncedRecipients": [
                                {"emailAddress": "Recipient@example.com"}
                            ],
                        },
                        "mail": {
                            "messageId": "ses-message-1",
                            "headers": [
                                {
                                    "name": "X-Stakes-Delivery-Id",
                                    "value": "delivery-1",
                                }
                            ],
                        },
                    }
                ),
                signature_verifier=FakeVerifier(),
                repository=repository,
                expected_topic_arn=TOPIC_ARN,
            )
        )

        self.assertEqual(result, "feedback_applied")
        self.assertEqual(
            repository.feedback,
            [
                (
                    email_hash("recipient@example.com"),
                    "permanent_bounce",
                    "ses-message-1",
                    "delivery-1",
                )
            ],
        )

    def test_complaint_marks_the_matching_delivery_for_broadcast_stats(self) -> None:
        repository = FakeFeedbackRepository()

        result = asyncio.run(
            process_ses_sns_webhook(
                _notification_envelope(
                    {
                        "notificationType": "Complaint",
                        "complaint": {
                            "complainedRecipients": [
                                {"emailAddress": "recipient@example.com"}
                            ],
                        },
                        "mail": {"messageId": "ses-message-2", "headers": []},
                    }
                ),
                signature_verifier=FakeVerifier(),
                repository=repository,
                expected_topic_arn=TOPIC_ARN,
            )
        )

        self.assertEqual(result, "feedback_applied")
        self.assertEqual(repository.feedback[0][1], "complaint")
        self.assertEqual(repository.feedback[0][2], "ses-message-2")
        self.assertIsNone(repository.feedback[0][3])

    def test_temporary_bounce_leaves_subscriptions_unchanged(self) -> None:
        repository = FakeFeedbackRepository()

        result = asyncio.run(
            process_ses_sns_webhook(
                _notification_envelope(
                    {
                        "notificationType": "Bounce",
                        "bounce": {
                            "bounceType": "Transient",
                            "bouncedRecipients": [
                                {"emailAddress": "recipient@example.com"}
                            ],
                        },
                        "mail": {"messageId": "ses-message-3"},
                    }
                ),
                signature_verifier=FakeVerifier(),
                repository=repository,
                expected_topic_arn=TOPIC_ARN,
            )
        )

        self.assertEqual(result, "ignored")
        self.assertEqual(repository.feedback, [])

    def test_subscription_confirmation_is_verified_before_confirmation(self) -> None:
        verifier = FakeVerifier()
        envelope = _envelope("SubscriptionConfirmation")
        envelope.update({"SubscribeURL": "https://sns.us-east-1.amazonaws.com/?x=1"})

        result = asyncio.run(
            process_ses_sns_webhook(
                envelope,
                signature_verifier=verifier,
                expected_topic_arn=TOPIC_ARN,
            )
        )

        self.assertEqual(result, "subscription_confirmed")
        self.assertEqual(verifier.topics, [TOPIC_ARN])
        self.assertEqual(verifier.confirmed, [envelope])

    def test_rejects_unconfigured_topic_before_processing(self) -> None:
        with self.assertRaises(SesWebhookConfigurationError):
            asyncio.run(
                process_ses_sns_webhook(
                    _notification_envelope({}),
                    signature_verifier=FakeVerifier(),
                    expected_topic_arn="",
                )
            )

    def test_verifies_a_v2_signature_from_an_aws_sns_certificate_url(self) -> None:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        certificate = _certificate(key)
        envelope = _notification_envelope({"SignatureVersion": "2"})
        envelope["Signature"] = base64.b64encode(
            key.sign(
                _canonical_message(envelope),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
        ).decode()

        with patch(
            "app.ses_webhooks._fetch_aws_document",
            new=AsyncMock(
                return_value=certificate.public_bytes(serialization.Encoding.PEM)
            ),
        ):
            asyncio.run(
                AwsSnsWebhookVerifier().verify(
                    envelope,
                    expected_topic_arn=TOPIC_ARN,
                )
            )

    def test_rejects_an_unexpected_topic_before_fetching_a_certificate(self) -> None:
        fetch_certificate = AsyncMock()
        envelope = _notification_envelope({})
        envelope["TopicArn"] = "arn:aws:sns:wrong"
        with patch("app.ses_webhooks._fetch_aws_document", new=fetch_certificate):
            with self.assertRaises(SnsSignatureError) as raised:
                asyncio.run(
                    AwsSnsWebhookVerifier().verify(
                        envelope,
                        expected_topic_arn=TOPIC_ARN,
                    )
                )

        self.assertEqual(str(raised.exception), "SNS_TOPIC_ARN_UNEXPECTED")
        fetch_certificate.assert_not_awaited()

    def test_public_route_requires_a_valid_signature_but_not_a_bearer_token(
        self,
    ) -> None:
        async def invalid_signature(_payload: object) -> str:
            raise SnsSignatureError("SNS_SIGNATURE_INVALID")

        client = TestClient(app)
        with patch("app.main.process_ses_sns_webhook", new=invalid_signature):
            response = client.post("/notifications/webhooks/ses", json={"Type": "x"})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "SNS_SIGNATURE_INVALID")


class PostgresSesFeedbackRepositoryTests(unittest.TestCase):
    def test_persists_suppression_delivery_failure_and_cleaned_events(self) -> None:
        cursor = RecordingCursor(
            [
                {
                    "platform_account_id": "account-1",
                    "contact_id": "contact-1",
                    "list_id": "list-1",
                }
            ]
        )
        repository = PostgresSesFeedbackRepository(
            "postgresql://unused",
            pool=RecordingPool(RecordingConnection(cursor)),
        )

        repository.apply_feedback(
            address_hash="address-hash",
            feedback_type="complaint",
            provider_message_id="ses-message-1",
            delivery_id="delivery-1",
        )

        queries = [query.lower() for query, _params in cursor.executed]
        self.assertIn("insert into notification_suppressions", queries[0])
        self.assertIn("update notification_deliveries", queries[1])
        self.assertIn("last_error_code = %s", queries[1])
        self.assertIn("update list_subscriptions subscription", queries[2])
        self.assertIn("insert into subscription_events", queries[3])
        self.assertEqual(cursor.executed[1][1][0], "SES_COMPLAINT")
        self.assertEqual(cursor.executed[3][1][-1], "complaint")


class FakeVerifier:
    def __init__(self) -> None:
        self.topics: list[str] = []
        self.confirmed: list[MappingEnvelope] = []

    async def verify(
        self,
        _envelope: MappingEnvelope,
        *,
        expected_topic_arn: str,
    ) -> None:
        self.topics.append(expected_topic_arn)

    async def confirm_subscription(self, envelope: MappingEnvelope) -> None:
        self.confirmed.append(envelope)


class FakeFeedbackRepository:
    def __init__(self) -> None:
        self.feedback: list[tuple[str, str, str | None, str | None]] = []

    def apply_feedback(
        self,
        *,
        address_hash: str,
        feedback_type: str,
        provider_message_id: str | None,
        delivery_id: str | None,
    ) -> None:
        self.feedback.append(
            (address_hash, feedback_type, provider_message_id, delivery_id)
        )


class RecordingCursor:
    def __init__(self, cleaned: list[dict[str, str]]) -> None:
        self.cleaned = cleaned
        self.executed: list[tuple[str, object]] = []
        self._last_query = ""

    def __enter__(self) -> RecordingCursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.executed.append((query, params))
        self._last_query = query

    def fetchall(self) -> list[dict[str, str]]:
        if "update list_subscriptions" in self._last_query.lower():
            return self.cleaned
        return []


class RecordingConnection:
    def __init__(self, cursor: RecordingCursor) -> None:
        self.cursor_instance = cursor

    def __enter__(self) -> RecordingConnection:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self, **_kwargs: object) -> RecordingCursor:
        return self.cursor_instance


class RecordingPool:
    def __init__(self, connection: RecordingConnection) -> None:
        self.connection_instance = connection

    def connection(self) -> RecordingConnection:
        return self.connection_instance


MappingEnvelope = dict[str, object]


def _notification_envelope(message: dict[str, object]) -> MappingEnvelope:
    envelope = _envelope("Notification")
    envelope["Message"] = json.dumps(message)
    return envelope


def _envelope(message_type: str) -> MappingEnvelope:
    return {
        "Type": message_type,
        "Message": "placeholder",
        "MessageId": "message-1",
        "Timestamp": "2026-10-18T00:00:00.000Z",
        "TopicArn": TOPIC_ARN,
        "SigningCertURL": (
            "https://sns.us-east-1.amazonaws.com/"
            "SimpleNotificationService-example.pem"
        ),
        "SignatureVersion": "2",
        "Signature": "placeholder",
    }


def _certificate(key: rsa.RSAPrivateKey) -> x509.Certificate:
    now = datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SNS test")])
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
