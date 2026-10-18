# ruff: noqa: E501

"""Idempotent account-scoped notification email delivery."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from typing import Protocol
from urllib.parse import urlencode

import psycopg
from psycopg.rows import dict_row
from stakes_notifications.compliance import compliance_skip_reason
from stakes_notifications.eligibility import EligibilityInput, check_eligibility
from stakes_notifications.render import EmailRenderContext, RenderError, render_email
from stakes_notifications.tokens import (
    parse_token_secrets,
    sign_confirmation_token,
    sign_unsubscribe_token,
)
from stakes_runtime.config import NotificationRuntimeSettings
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import JobDisabledError, WorkerJobEnvelope
from app.notifications.audience import AudienceSource
from app.notifications.senders import EmailSender, EmailSenderError, OutboundEmail

_TERMINAL_DELIVERY_STATUSES = frozenset(
    {
        "sent",
        "failed_permanent",
        "skipped_unsubscribed",
        "skipped_suppressed",
        "skipped_no_recipient",
        "skipped_cancelled",
        "skipped_rate_limited",
        "skipped_consent_expired",
        "skipped_consent_unknown",
    }
)


class NotificationDeliveryError(RuntimeError):
    retryable = False


@dataclass(frozen=True)
class DeliveryRecord:
    delivery_id: str
    notification_id: str
    platform_account_id: str
    channel: str
    delivery_status: str
    contact_id: str | None
    address_hash: str | None
    email: str | None
    contact_status: str | None
    user_id: str | None
    first_name: str | None
    last_name: str | None
    attributes: dict[str, object]
    list_id: str | None
    list_key: str | None
    list_name: str | None
    list_kind: str | None
    list_category: str | None
    list_status: str | None
    subscription_status: str | None
    category: str
    notification_type: str
    template_key: str | None
    data: dict[str, object]
    broadcast_status: str | None
    subject: str | None
    html_body: str | None
    text_body: str | None
    is_suppressed: bool
    jurisdiction: str
    gdpr_lawful_basis: str
    casl_consent_type: str
    casl_implied_consent_expires_at: datetime | None


class DeliveryRepository(Protocol):
    def load_delivery(self, delivery_id: str) -> DeliveryRecord | None: ...

    def claim_delivery(self, delivery: DeliveryRecord) -> bool: ...

    def mark_delivery(
        self, delivery: DeliveryRecord, status: str, *, error: str | None = None
    ) -> None: ...

    def mark_sent(
        self, delivery: DeliveryRecord, provider: str, message_id: str
    ) -> None: ...

    def mark_permanent_failure(
        self,
        delivery: DeliveryRecord,
        *,
        error: str,
        provider: str,
    ) -> None: ...


class PostgresDeliveryRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def load_delivery(self, delivery_id: str) -> DeliveryRecord | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select
                      d.id as delivery_id,
                      d.notification_id,
                      d.platform_account_id,
                      d.channel,
                      d.status as delivery_status,
                      d.address_hash,
                      n.contact_id,
                      n.list_id,
                      n.category,
                      n.notification_type,
                      n.template_key,
                      n.data,
                      c.email,
                      c.status as contact_status,
                      c.user_id,
                      c.first_name,
                      c.last_name,
                      c.attributes,
                      l.key as list_key,
                      l.name as list_name,
                      l.kind as list_kind,
                      l.category as list_category,
                      l.status as list_status,
                      s.status as subscription_status,
                      b.status as broadcast_status,
                      b.subject,
                      b.html_body,
                      b.text_body,
                      exists (
                        select 1
                        from notification_suppressions suppression
                        where suppression.channel = d.channel
                          and suppression.address_hash = d.address_hash
                      ) as is_suppressed,
                      coalesce(compliance.jurisdiction, 'unknown') as jurisdiction,
                      coalesce(compliance.gdpr_lawful_basis, 'unknown') as gdpr_lawful_basis,
                      coalesce(compliance.casl_consent_type, 'unknown') as casl_consent_type,
                      compliance.casl_implied_consent_expires_at
                    from notification_deliveries d
                    join notifications n on n.id = d.notification_id
                    left join contacts c on c.id = n.contact_id
                    left join subscription_lists l on l.id = n.list_id
                    left join list_subscriptions s
                      on s.list_id = n.list_id and s.contact_id = n.contact_id
                    left join notification_broadcasts b on b.id = n.broadcast_id
                    left join contact_compliance compliance on compliance.contact_id = c.id
                    where d.id = %s
                    """,
                    (delivery_id,),
                )
                row = cursor.fetchone()
        return _delivery_from_row(row) if row is not None else None

    def claim_delivery(self, delivery: DeliveryRecord) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update notification_deliveries
                    set status = 'sending',
                        attempts = attempts + 1,
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and (
                        status in ('pending', 'failed_retryable')
                        or (
                          status = 'sending'
                          and updated_at < now() - interval '10 minutes'
                        )
                      )
                    """,
                    (delivery.delivery_id, delivery.platform_account_id),
                )
                return cursor.rowcount == 1

    def mark_delivery(
        self,
        delivery: DeliveryRecord,
        status: str,
        *,
        error: str | None = None,
    ) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update notification_deliveries
                    set status = %s, last_error_code = %s, updated_at = now()
                    where id = %s and platform_account_id = %s
                    """,
                    (status, error, delivery.delivery_id, delivery.platform_account_id),
                )

    def mark_sent(
        self,
        delivery: DeliveryRecord,
        provider: str,
        message_id: str,
    ) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update notification_deliveries
                    set status = 'sent',
                        provider = %s,
                        provider_message_id = %s,
                        sent_at = now(),
                        last_error_code = null,
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status = 'sending'
                    """,
                    (
                        provider,
                        message_id,
                        delivery.delivery_id,
                        delivery.platform_account_id,
                    ),
                )

    def mark_permanent_failure(
        self,
        delivery: DeliveryRecord,
        *,
        error: str,
        provider: str,
    ) -> None:
        if not delivery.address_hash:
            self.mark_delivery(delivery, "failed_permanent", error=error)
            return
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update notification_deliveries
                    set status = 'failed_permanent',
                        provider = %s,
                        last_error_code = %s,
                        updated_at = now()
                    where id = %s and platform_account_id = %s
                    """,
                    (
                        provider,
                        error,
                        delivery.delivery_id,
                        delivery.platform_account_id,
                    ),
                )
                cursor.execute(
                    """
                    insert into notification_suppressions (channel, address_hash, reason, provider)
                    values (%s, %s, 'hard_bounce', %s)
                    on conflict (channel, address_hash) do nothing
                    """,
                    (delivery.channel, delivery.address_hash, provider),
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
                    """,
                    (delivery.address_hash,),
                )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class NotificationDeliveryHandler:
    def __init__(
        self,
        *,
        repository: DeliveryRepository,
        sender: EmailSender,
        settings: NotificationRuntimeSettings,
        audience_source: AudienceSource | None = None,
    ) -> None:
        self.repository = repository
        self.sender = sender
        self.settings = settings
        self.audience_source = audience_source

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, object]:
        payload = envelope.payload
        delivery_id = _required_string(payload, "delivery_id")
        notification_id = _required_string(payload, "notification_id")
        channel = _required_string(payload, "channel")
        if channel != "email":
            raise NotificationDeliveryError("NOTIFICATION_CHANNEL_NOT_SUPPORTED")
        delivery = self.repository.load_delivery(delivery_id)
        if delivery is None:
            raise NotificationDeliveryError("NOTIFICATION_DELIVERY_NOT_FOUND")
        envelope.account_context.require_platform_account(delivery.platform_account_id)
        if delivery.notification_id != notification_id or delivery.channel != channel:
            raise NotificationDeliveryError("NOTIFICATION_DELIVERY_CONTEXT_MISMATCH")
        if delivery.delivery_status in _TERMINAL_DELIVERY_STATUSES:
            return {"delivery_id": delivery_id, "status": delivery.delivery_status}
        if delivery.broadcast_status == "cancelled":
            self.repository.mark_delivery(delivery, "skipped_cancelled")
            return {"delivery_id": delivery_id, "status": "skipped_cancelled"}
        if delivery.list_id and delivery.list_status != "active":
            self.repository.mark_delivery(delivery, "skipped_cancelled")
            return {"delivery_id": delivery_id, "status": "skipped_cancelled"}

        decision = check_eligibility(
            EligibilityInput(
                category=delivery.category,
                contact_status=delivery.contact_status or "erased",
                is_suppressed=delivery.is_suppressed,
                list_kind=delivery.list_kind,
                stored_subscription_status=delivery.subscription_status,
                is_user_linked=bool(delivery.user_id),
                is_active_account_member=self._is_active_account_member(delivery),
                security_event_matches_contact=(
                    delivery.data.get("recipient_user_id") == delivery.user_id
                ),
                compliance_skip_reason=self._compliance_skip_reason(delivery),
            )
        )
        if not decision.allowed:
            self.repository.mark_delivery(delivery, decision.result.value)
            return {"delivery_id": delivery_id, "status": decision.result.value}
        if not delivery.email:
            self.repository.mark_delivery(delivery, "skipped_no_recipient")
            return {"delivery_id": delivery_id, "status": "skipped_no_recipient"}
        if not self.settings.email_enabled:
            raise JobDisabledError(
                "notification", detail="Notification email is disabled"
            )
        if not self.repository.claim_delivery(delivery):
            return {"delivery_id": delivery_id, "status": "claimed_elsewhere"}
        try:
            outbound = self._render(delivery)
            provider_message_id = self.sender.send(outbound)
        except EmailSenderError as error:
            if error.retryable:
                self.repository.mark_delivery(
                    delivery, "failed_retryable", error=error.code
                )
                raise
            self.repository.mark_permanent_failure(
                delivery,
                error=error.code,
                provider=self.settings.email_provider.value,
            )
            raise
        except RenderError as error:
            self.repository.mark_delivery(
                delivery, "failed_permanent", error="RENDER_FAILED"
            )
            raise NotificationDeliveryError("NOTIFICATION_RENDER_FAILED") from error
        self.repository.mark_sent(
            delivery,
            self.settings.email_provider.value,
            provider_message_id,
        )
        return {"delivery_id": delivery_id, "status": "sent"}

    def _is_active_account_member(self, delivery: DeliveryRecord) -> bool:
        if delivery.list_kind != "system" or not delivery.user_id:
            return False
        if self.audience_source is None:
            return False
        return self.audience_source.is_active_member(
            delivery.platform_account_id,
            delivery.user_id,
        )

    def _compliance_skip_reason(self, delivery: DeliveryRecord) -> str | None:
        if delivery.list_kind is None or delivery.list_category is None:
            return None
        return compliance_skip_reason(
            enforce=self.settings.enforce_jurisdiction_rules,
            list_kind=delivery.list_kind,  # type: ignore[arg-type]
            list_category=delivery.list_category,  # type: ignore[arg-type]
            jurisdiction=delivery.jurisdiction,  # type: ignore[arg-type]
            gdpr_lawful_basis=delivery.gdpr_lawful_basis,  # type: ignore[arg-type]
            casl_consent_type=delivery.casl_consent_type,  # type: ignore[arg-type]
            casl_implied_consent_expires_at=delivery.casl_implied_consent_expires_at,
            now=datetime.now(UTC),
        )

    def _render(self, delivery: DeliveryRecord) -> OutboundEmail:
        subject, html_body, text_body = _content_for(delivery, self.settings)
        security = delivery.category == "security"
        unsubscribe_url = None
        preferences_url = None
        if not security:
            if not delivery.contact_id or not delivery.list_id:
                raise RenderError("List delivery is missing contact or list context.")
            secrets = parse_token_secrets(self.settings.unsubscribe_secrets)
            token = sign_unsubscribe_token(
                contact_id=delivery.contact_id,
                list_id=delivery.list_id,
                delivery_id=delivery.delivery_id,
                channel=delivery.channel,
                secrets=secrets,
            )
            unsubscribe_url = _url(
                self.settings.public_api_base_url,
                "/subscriptions/unsubscribe",
                token,
            )
            preferences_url = _url(
                self.settings.web_base_url,
                "/preferences",
                token,
            )
        rendered = render_email(
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            context=EmailRenderContext(
                values={
                    "first_name": delivery.first_name or "",
                    "last_name": delivery.last_name or "",
                    "display_name": str(delivery.data.get("display_name") or ""),
                    "account_name": str(delivery.data.get("account_name") or ""),
                    "app_url": self.settings.web_base_url,
                },
                attributes={
                    key: str(value)
                    for key, value in delivery.attributes.items()
                    if isinstance(key, str)
                },
                list_name=delivery.list_name,
                unsubscribe_url=unsubscribe_url,
                preferences_url=preferences_url,
                postal_address=self.settings.postal_address,
                is_security=security,
            ),
            max_html_bytes=self.settings.max_html_bytes,
        )
        return OutboundEmail(
            delivery_id=delivery.delivery_id,
            recipient=delivery.email or "",
            subject=rendered.subject,
            text=rendered.text,
            html=rendered.html,
            sender=self.settings.email_from,
            reply_to=self.settings.reply_to,
            list_id_header=(
                f"<{delivery.list_key}.{delivery.platform_account_id}.notify>"
                if delivery.list_key and not security
                else None
            ),
            unsubscribe_url=unsubscribe_url,
        )


def _content_for(
    delivery: DeliveryRecord,
    settings: NotificationRuntimeSettings,
) -> tuple[str, str, str | None]:
    if delivery.template_key == "subscription_confirm":
        if not delivery.contact_id or not delivery.list_id:
            raise RenderError(
                "Confirmation delivery is missing contact or list context."
            )
        token = sign_confirmation_token(
            contact_id=delivery.contact_id,
            list_id=delivery.list_id,
            secrets=parse_token_secrets(settings.unsubscribe_secrets),
        )
        url = _url(settings.web_base_url, "/subscribe/confirm", token)
        return (
            f"Confirm your subscription to {delivery.list_name or 'Stakes'}",
            "<h1>Confirm your subscription</h1>"
            f'<p><a href="{url}">Confirm subscription</a></p>'
            "<p>If you did not request this, you can ignore this email.</p>",
            None,
        )
    if delivery.template_key == "system_notice":
        title = _template_text(delivery.data, "title")
        body = _template_text(delivery.data, "body")
        return (
            title,
            f"<h1>{escape(title)}</h1><p>{escape(body).replace(chr(10), '<br>')}</p>",
            body,
        )
    if not delivery.subject or not delivery.html_body:
        raise RenderError("Notification delivery has no renderable content.")
    return delivery.subject, delivery.html_body, delivery.text_body


def _url(base_url: str, path: str, token: str) -> str:
    if not base_url:
        raise RenderError("Notification URL base is not configured.")
    return f"{base_url.rstrip('/')}{path}?{urlencode({'token': token})}"


def _required_string(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise NotificationDeliveryError(f"NOTIFICATION_{key.upper()}_INVALID")
    return value


def _template_text(data: Mapping[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RenderError(f"System template requires {key}.")
    return value.strip()


def _delivery_from_row(row: Mapping[str, object]) -> DeliveryRecord:
    return DeliveryRecord(
        delivery_id=str(row["delivery_id"]),
        notification_id=str(row["notification_id"]),
        platform_account_id=str(row["platform_account_id"]),
        channel=str(row["channel"]),
        delivery_status=str(row["delivery_status"]),
        contact_id=_optional_string(row.get("contact_id")),
        address_hash=_optional_string(row.get("address_hash")),
        email=_optional_string(row.get("email")),
        contact_status=_optional_string(row.get("contact_status")),
        user_id=_optional_string(row.get("user_id")),
        first_name=_optional_string(row.get("first_name")),
        last_name=_optional_string(row.get("last_name")),
        attributes=_mapping(row.get("attributes")),
        list_id=_optional_string(row.get("list_id")),
        list_key=_optional_string(row.get("list_key")),
        list_name=_optional_string(row.get("list_name")),
        list_kind=_optional_string(row.get("list_kind")),
        list_category=_optional_string(row.get("list_category")),
        list_status=_optional_string(row.get("list_status")),
        subscription_status=_optional_string(row.get("subscription_status")),
        category=str(row["category"]),
        notification_type=str(row["notification_type"]),
        template_key=_optional_string(row.get("template_key")),
        data=_mapping(row.get("data")),
        broadcast_status=_optional_string(row.get("broadcast_status")),
        subject=_optional_string(row.get("subject")),
        html_body=_optional_string(row.get("html_body")),
        text_body=_optional_string(row.get("text_body")),
        is_suppressed=bool(row.get("is_suppressed")),
        jurisdiction=str(row.get("jurisdiction") or "unknown"),
        gdpr_lawful_basis=str(row.get("gdpr_lawful_basis") or "unknown"),
        casl_consent_type=str(row.get("casl_consent_type") or "unknown"),
        casl_implied_consent_expires_at=(
            row.get("casl_implied_consent_expires_at")
            if isinstance(row.get("casl_implied_consent_expires_at"), datetime)
            else None
        ),
    )


def _mapping(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, Mapping) else {}


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
