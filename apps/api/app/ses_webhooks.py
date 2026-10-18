"""Verified SES delivery feedback received through Amazon SNS."""

from __future__ import annotations

import base64
import binascii
import hmac
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

import httpx
import psycopg
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from psycopg.rows import dict_row
from stakes_notifications.contacts import ContactValueError, email_hash
from stakes_runtime.database import PostgresConnectionPool

from app.config import settings

_MAX_SNS_MESSAGE_BYTES = 262_144
_MAX_SNS_CERTIFICATE_BYTES = 65_536
_AWS_SNS_HOST_SUFFIXES = (".amazonaws.com", ".amazonaws.com.cn")
_NOTIFICATION_FIELDS = (
    "Message",
    "MessageId",
    "Subject",
    "Timestamp",
    "TopicArn",
    "Type",
)
_CONFIRMATION_FIELDS = (
    "Message",
    "MessageId",
    "SubscribeURL",
    "Timestamp",
    "Token",
    "TopicArn",
    "Type",
)


class SesWebhookError(ValueError):
    """The request cannot be safely processed."""


class SesWebhookConfigurationError(SesWebhookError):
    """The endpoint has no configured SNS topic to trust."""


class SnsSignatureError(SesWebhookError):
    """The SNS envelope is not authentic."""


class SnsConfirmationError(SesWebhookError):
    """A verified subscription confirmation could not be completed."""


class SesFeedbackRepository(Protocol):
    def apply_feedback(
        self,
        *,
        address_hash: str,
        feedback_type: str,
        provider_message_id: str | None,
        delivery_id: str | None,
    ) -> None: ...


class SnsWebhookVerifier(Protocol):
    async def verify(
        self,
        envelope: Mapping[str, object],
        *,
        expected_topic_arn: str,
    ) -> None: ...

    async def confirm_subscription(self, envelope: Mapping[str, object]) -> None: ...


class AwsSnsWebhookVerifier:
    """Verify SNS signatures before using any payload field."""

    async def verify(
        self,
        envelope: Mapping[str, object],
        *,
        expected_topic_arn: str,
    ) -> None:
        topic_arn = _required_string(envelope, "TopicArn")
        if not hmac.compare_digest(topic_arn, expected_topic_arn):
            raise SnsSignatureError("SNS_TOPIC_ARN_UNEXPECTED")
        if len(_required_string(envelope, "Message").encode()) > _MAX_SNS_MESSAGE_BYTES:
            raise SnsSignatureError("SNS_MESSAGE_TOO_LARGE")
        certificate_url = _required_string(envelope, "SigningCertURL")
        _validate_sns_url(certificate_url, certificate=True)
        certificate_pem = await _fetch_aws_document(certificate_url)
        _verify_signature(envelope, certificate_pem)

    async def confirm_subscription(self, envelope: Mapping[str, object]) -> None:
        subscribe_url = _required_string(envelope, "SubscribeURL")
        _validate_sns_url(subscribe_url, certificate=False)
        try:
            async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
                response = await client.get(subscribe_url)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise SnsConfirmationError("SNS_SUBSCRIPTION_CONFIRMATION_FAILED") from exc


class PostgresSesFeedbackRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def apply_feedback(
        self,
        *,
        address_hash: str,
        feedback_type: str,
        provider_message_id: str | None,
        delivery_id: str | None,
    ) -> None:
        reason, error_code = _feedback_values(feedback_type)
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    insert into notification_suppressions (
                      channel, address_hash, reason, provider
                    )
                    values ('email', %s, %s, 'ses')
                    on conflict (channel, address_hash) do nothing
                    """,
                    (address_hash, reason),
                )
                cursor.execute(
                    """
                    update notification_deliveries
                    set status = 'failed_permanent',
                        provider = 'ses',
                        last_error_code = %s,
                        updated_at = now()
                    where channel = 'email'
                      and address_hash = %s
                      and (
                        provider_message_id = %s
                        or id = %s
                      )
                    """,
                    (error_code, address_hash, provider_message_id, delivery_id),
                )
                cursor.execute(
                    """
                    update list_subscriptions subscription
                    set status = 'cleaned',
                        last_source = 'provider',
                        unsubscribed_at = now(),
                        updated_at = now()
                    from contacts contact
                    where subscription.contact_id = contact.id
                      and contact.email_hash = %s
                      and subscription.status in ('pending', 'subscribed')
                    returning subscription.platform_account_id,
                              subscription.contact_id,
                              subscription.list_id
                    """,
                    (address_hash,),
                )
                cleaned = cursor.fetchall()
                for subscription in cleaned:
                    cursor.execute(
                        """
                        insert into subscription_events (
                          platform_account_id, contact_id, list_id, event, source
                        )
                        values (%s, %s, %s, 'cleaned', %s)
                        """,
                        (
                            subscription["platform_account_id"],
                            subscription["contact_id"],
                            subscription["list_id"],
                            reason,
                        ),
                    )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


@dataclass(frozen=True)
class SesFeedback:
    feedback_type: str
    address_hashes: tuple[str, ...]
    provider_message_id: str | None
    delivery_id: str | None


_postgres_repository: PostgresSesFeedbackRepository | None = None


async def process_ses_sns_webhook(
    envelope: Mapping[str, object],
    *,
    signature_verifier: SnsWebhookVerifier | None = None,
    repository: SesFeedbackRepository | None = None,
    expected_topic_arn: str | None = None,
) -> str:
    """Verify an SNS envelope and apply permanent SES feedback idempotently."""

    topic_arn = (
        expected_topic_arn
        if expected_topic_arn is not None
        else settings.notifications.ses_sns_topic_arn
    )
    if not topic_arn:
        raise SesWebhookConfigurationError("NOTIFICATIONS_SES_SNS_TOPIC_ARN_REQUIRED")

    verifier = signature_verifier or AwsSnsWebhookVerifier()
    await verifier.verify(envelope, expected_topic_arn=topic_arn)
    message_type = _required_string(envelope, "Type")
    if message_type == "SubscriptionConfirmation":
        await verifier.confirm_subscription(envelope)
        return "subscription_confirmed"
    if message_type != "Notification":
        return "ignored"

    feedback = _ses_feedback_from_message(_required_string(envelope, "Message"))
    if feedback is None:
        return "ignored"
    active_repository = repository or default_ses_feedback_repository()
    for recipient_hash in feedback.address_hashes:
        active_repository.apply_feedback(
            address_hash=recipient_hash,
            feedback_type=feedback.feedback_type,
            provider_message_id=feedback.provider_message_id,
            delivery_id=feedback.delivery_id,
        )
    return "feedback_applied"


def default_ses_feedback_repository() -> SesFeedbackRepository:
    global _postgres_repository
    if _postgres_repository is None:
        from app.database import database_pool

        _postgres_repository = PostgresSesFeedbackRepository(
            settings.database_url,
            pool=database_pool,
        )
    return _postgres_repository


async def _fetch_aws_document(url: str) -> bytes:
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            response = await client.get(url)
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise SnsSignatureError("SNS_CERTIFICATE_FETCH_FAILED") from exc
    if len(response.content) > _MAX_SNS_CERTIFICATE_BYTES:
        raise SnsSignatureError("SNS_CERTIFICATE_TOO_LARGE")
    return response.content


def _verify_signature(envelope: Mapping[str, object], certificate_pem: bytes) -> None:
    signature_version = _required_string(envelope, "SignatureVersion")
    algorithm = {"1": hashes.SHA1(), "2": hashes.SHA256()}.get(signature_version)
    if algorithm is None:
        raise SnsSignatureError("SNS_SIGNATURE_VERSION_UNSUPPORTED")
    try:
        signature = base64.b64decode(
            _required_string(envelope, "Signature"),
            validate=True,
        )
        certificate = x509.load_pem_x509_certificate(certificate_pem)
        public_key = certificate.public_key()
    except (ValueError, binascii.Error) as exc:
        raise SnsSignatureError("SNS_SIGNATURE_INVALID") from exc
    if not isinstance(public_key, rsa.RSAPublicKey):
        raise SnsSignatureError("SNS_SIGNING_KEY_UNSUPPORTED")
    try:
        public_key.verify(
            signature,
            _canonical_message(envelope),
            padding.PKCS1v15(),
            algorithm,
        )
    except InvalidSignature as exc:
        raise SnsSignatureError("SNS_SIGNATURE_INVALID") from exc


def _canonical_message(envelope: Mapping[str, object]) -> bytes:
    message_type = _required_string(envelope, "Type")
    if message_type == "Notification":
        fields = _NOTIFICATION_FIELDS
    elif message_type in {"SubscriptionConfirmation", "UnsubscribeConfirmation"}:
        fields = _CONFIRMATION_FIELDS
    else:
        raise SnsSignatureError("SNS_MESSAGE_TYPE_UNSUPPORTED")
    parts: list[str] = []
    for field in fields:
        value = envelope.get(field)
        if field == "Subject" and value is None:
            continue
        if not isinstance(value, str):
            raise SnsSignatureError(f"SNS_{field.upper()}_INVALID")
        parts.extend((field, value))
    return ("\n".join(parts) + "\n").encode()


def _ses_feedback_from_message(message: str) -> SesFeedback | None:
    if len(message.encode()) > _MAX_SNS_MESSAGE_BYTES:
        raise SesWebhookError("SES_MESSAGE_TOO_LARGE")
    try:
        payload = json.loads(message)
    except json.JSONDecodeError as exc:
        raise SesWebhookError("SES_MESSAGE_INVALID") from exc
    if not isinstance(payload, Mapping):
        raise SesWebhookError("SES_MESSAGE_INVALID")
    notification_type = payload.get("notificationType")
    if notification_type == "Bounce":
        details = payload.get("bounce")
        if not isinstance(details, Mapping):
            raise SesWebhookError("SES_BOUNCE_INVALID")
        if details.get("bounceType") != "Permanent":
            return None
        recipient_field = "bouncedRecipients"
        feedback_type = "permanent_bounce"
    elif notification_type == "Complaint":
        details = payload.get("complaint")
        if not isinstance(details, Mapping):
            raise SesWebhookError("SES_COMPLAINT_INVALID")
        recipient_field = "complainedRecipients"
        feedback_type = "complaint"
    else:
        return None
    recipients = details.get(recipient_field)
    if not isinstance(recipients, list):
        raise SesWebhookError("SES_RECIPIENTS_INVALID")
    address_hashes = tuple(
        recipient_hash
        for recipient in recipients
        if isinstance(recipient, Mapping)
        and (recipient_hash := _recipient_hash(recipient.get("emailAddress")))
    )
    if not address_hashes:
        return None
    mail = payload.get("mail")
    if not isinstance(mail, Mapping):
        raise SesWebhookError("SES_MAIL_INVALID")
    return SesFeedback(
        feedback_type=feedback_type,
        address_hashes=tuple(dict.fromkeys(address_hashes)),
        provider_message_id=_optional_string(mail.get("messageId"), max_length=256),
        delivery_id=_stake_delivery_id(mail.get("headers")),
    )


def _feedback_values(feedback_type: str) -> tuple[str, str]:
    if feedback_type == "permanent_bounce":
        return "hard_bounce", "SES_PERMANENT_BOUNCE"
    if feedback_type == "complaint":
        return "complaint", "SES_COMPLAINT"
    raise SesWebhookError("SES_FEEDBACK_TYPE_INVALID")


def _recipient_hash(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 320:
        return None
    try:
        return email_hash(value)
    except ContactValueError:
        return None


def _stake_delivery_id(headers: object) -> str | None:
    if not isinstance(headers, list):
        return None
    for header in headers:
        if not isinstance(header, Mapping):
            continue
        name = header.get("name")
        value = header.get("value")
        if (
            isinstance(name, str)
            and name.casefold() == "x-stakes-delivery-id"
            and isinstance(value, str)
            and 0 < len(value) <= 64
        ):
            return value
    return None


def _validate_sns_url(url: str, *, certificate: bool) -> None:
    parsed = urlparse(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise SnsSignatureError("SNS_URL_INVALID")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SnsSignatureError("SNS_URL_INVALID") from exc
    host = parsed.hostname.casefold()
    if (
        port not in {None, 443}
        or not host.startswith("sns.")
        or not host.endswith(_AWS_SNS_HOST_SUFFIXES)
    ):
        raise SnsSignatureError("SNS_URL_INVALID")
    if certificate and (
        parsed.query
        or not parsed.path.startswith("/SimpleNotificationService-")
        or not parsed.path.endswith(".pem")
    ):
        raise SnsSignatureError("SNS_CERTIFICATE_URL_INVALID")


def _required_string(payload: Mapping[str, object], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value:
        raise SnsSignatureError(f"SNS_{name.upper()}_INVALID")
    return value


def _optional_string(value: object, *, max_length: int) -> str | None:
    if not isinstance(value, str) or not value or len(value) > max_length:
        return None
    return value
