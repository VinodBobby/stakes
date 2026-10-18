"""Durable producers for account-owned system notifications.

Domain services use this module for one-recipient notifications.  It keeps the
notification row and its delivery together, then relies on the existing outbox
relay to publish the delivery.  The relay is deliberately the only Redis
publisher here, so a Redis outage cannot lose a domain event.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_notifications.contacts import email_hash, new_id, normalize_email
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import get_current_account_context
from app.config import settings
from app.schemas import UserProfileResponse

logger = logging.getLogger(__name__)

NotificationCategory = Literal["security", "trading_activity", "strategy_alerts"]

_SYSTEM_LIST_KEYS: dict[NotificationCategory, str | None] = {
    "security": None,
    "trading_activity": "system.trading_activity",
    "strategy_alerts": "system.strategy_alerts",
}


@dataclass(frozen=True)
class SystemNotification:
    """A single, idempotent message for one platform user."""

    platform_account_id: str
    recipient_user_id: str
    category: NotificationCategory
    notification_type: str
    dedupe_key: str
    title: str
    body: str
    correlation_id: str | None = None
    recipient: UserProfileResponse | None = None


class SystemNotificationProducer(Protocol):
    def enqueue(self, notification: SystemNotification) -> bool: ...


class PostgresSystemNotificationProducer:
    """Write system notifications to the existing notification outbox tables."""

    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def enqueue(self, notification: SystemNotification) -> bool:
        recipient = notification.recipient
        if recipient is None or recipient.user_id != notification.recipient_user_id:
            return False

        list_key = _SYSTEM_LIST_KEYS[notification.category]
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                list_id = self._system_list_id(
                    cursor,
                    notification.platform_account_id,
                    list_key,
                )
                if list_key is not None and list_id is None:
                    logger.warning(
                        "system notification list is missing account_id=%s list_key=%s",
                        notification.platform_account_id,
                        list_key,
                    )
                    return False
                contact = self._upsert_contact(cursor, notification, recipient)
                if contact is None:
                    return False

                notification_id = new_id()
                cursor.execute(
                    """
                    insert into notifications (
                      id, platform_account_id, contact_id, list_id, category,
                      notification_type, template_key, data, dedupe_key,
                      correlation_id
                    )
                    values (%s, %s, %s, %s, %s, %s, 'system_notice', %s, %s, %s)
                    on conflict (platform_account_id, dedupe_key) do nothing
                    returning id
                    """,
                    (
                        notification_id,
                        notification.platform_account_id,
                        contact["id"],
                        list_id,
                        notification.category,
                        notification.notification_type,
                        Jsonb(
                            {
                                "title": notification.title,
                                "body": notification.body,
                                "recipient_user_id": notification.recipient_user_id,
                                "display_name": recipient.display_name,
                            }
                        ),
                        notification.dedupe_key,
                        notification.correlation_id,
                    ),
                )
                if cursor.fetchone() is None:
                    return False
                cursor.execute(
                    """
                    insert into notification_deliveries (
                      id, notification_id, platform_account_id, channel, address_hash
                    )
                    values (%s, %s, %s, 'email', %s)
                    """,
                    (
                        new_id(),
                        notification_id,
                        notification.platform_account_id,
                        contact["email_hash"],
                    ),
                )
        return True

    def _upsert_contact(
        self,
        cursor: object,
        notification: SystemNotification,
        recipient: UserProfileResponse,
    ) -> dict[str, object] | None:
        normalized_email = normalize_email(str(recipient.email))
        digest = email_hash(normalized_email)
        cursor.execute(
            """
            insert into contacts (
              id, platform_account_id, email, email_normalized, email_hash,
              first_name, user_id, status, source
            )
            values (%s, %s, %s, %s, %s, %s, %s, 'active', 'user_sync')
            on conflict (platform_account_id, email_hash) do update
            set email = excluded.email,
                email_normalized = excluded.email_normalized,
                first_name = coalesce(excluded.first_name, contacts.first_name),
                user_id = excluded.user_id,
                updated_at = now()
            returning id, email_hash
            """,
            (
                new_id(),
                notification.platform_account_id,
                normalized_email,
                normalized_email,
                digest,
                recipient.display_name,
                notification.recipient_user_id,
            ),
        )
        row = cursor.fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _system_list_id(
        cursor: object,
        platform_account_id: str,
        list_key: str | None,
    ) -> str | None:
        if list_key is None:
            return None
        cursor.execute(
            """
            select id
            from subscription_lists
            where platform_account_id = %s
              and key = %s
              and kind = 'system'
              and status = 'active'
            """,
            (platform_account_id, list_key),
        )
        row = cursor.fetchone()
        return str(row["id"]) if row is not None else None

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_postgres_producer: PostgresSystemNotificationProducer | None = None


def emit_user_system_notification(
    *,
    platform_account_id: str,
    recipient_user_id: str,
    category: NotificationCategory,
    notification_type: str,
    dedupe_key: str,
    title: str,
    body: str,
    producer: SystemNotificationProducer | None = None,
) -> bool:
    """Queue a best-effort user notification without affecting the domain action."""

    context = get_current_account_context()
    recipient = _recipient_for_user(
        platform_account_id,
        recipient_user_id,
        context_profile=context.profile if context is not None else None,
    )
    notification = SystemNotification(
        platform_account_id=platform_account_id,
        recipient_user_id=recipient_user_id,
        category=category,
        notification_type=notification_type,
        dedupe_key=dedupe_key,
        title=title,
        body=body,
        correlation_id=context.correlation_id if context is not None else None,
        recipient=recipient,
    )
    if producer is not None:
        return producer.enqueue(notification)
    if context is None or recipient is None:
        return False
    try:
        return default_system_notification_producer().enqueue(notification)
    except Exception:
        logger.exception(
            "system notification enqueue failed account_id=%s type=%s",
            platform_account_id,
            notification_type,
        )
        return False


def default_system_notification_producer() -> SystemNotificationProducer:
    global _postgres_producer
    if _postgres_producer is None:
        from app.database import database_pool

        _postgres_producer = PostgresSystemNotificationProducer(
            settings.database_url,
            pool=database_pool,
        )
    return _postgres_producer


def _recipient_for_user(
    platform_account_id: str,
    user_id: str,
    *,
    context_profile: UserProfileResponse | None,
) -> UserProfileResponse | None:
    if context_profile is not None and context_profile.user_id == user_id:
        return context_profile
    if context_profile is None:
        return None
    try:
        from app.supabase_profiles import list_account_membership_profiles

        return next(
            (
                profile
                for profile in list_account_membership_profiles(platform_account_id)
                if profile.user_id == user_id
            ),
            None,
        )
    except Exception:
        logger.exception(
            "system notification recipient lookup failed account_id=%s user_id=%s",
            platform_account_id,
            user_id,
        )
        return None
