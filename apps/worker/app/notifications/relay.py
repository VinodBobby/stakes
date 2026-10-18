# ruff: noqa: E501

"""Durable notification outbox relay and retention maintenance."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

import psycopg
from psycopg.rows import dict_row
from stakes_notifications.enqueue import delivery_envelope
from stakes_runtime.database import PostgresConnectionPool


class NotificationQueueClient(Protocol):
    def xadd(
        self,
        name: str,
        fields: Mapping[str, str],
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str: ...

    def xlen(self, name: str) -> int: ...

    def set(
        self,
        name: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
    ) -> object: ...

    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> object: ...


@dataclass(frozen=True)
class UnpublishedDelivery:
    delivery_id: str
    notification_id: str
    platform_account_id: str
    channel: str
    requested_by_user_id: str
    correlation_id: str | None


class NotificationRelayRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def unpublished_deliveries(
        self,
        *,
        older_than: datetime,
        limit: int,
    ) -> list[UnpublishedDelivery]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select d.id as delivery_id, d.notification_id,
                           d.platform_account_id, d.channel,
                           coalesce(b.requested_by_user_id, 'system:notifications')
                             as requested_by_user_id,
                           coalesce(n.correlation_id, b.correlation_id) as correlation_id
                    from notification_deliveries d
                    join notifications n on n.id = d.notification_id
                    left join notification_broadcasts b on b.id = n.broadcast_id
                    where d.published_at is null
                      and d.status = 'pending'
                      and d.created_at < %s
                    order by d.created_at, d.id
                    limit %s
                    """,
                    (older_than, limit),
                )
                rows = cursor.fetchall()
        return [
            UnpublishedDelivery(
                delivery_id=str(row["delivery_id"]),
                notification_id=str(row["notification_id"]),
                platform_account_id=str(row["platform_account_id"]),
                channel=str(row["channel"]),
                requested_by_user_id=str(row["requested_by_user_id"]),
                correlation_id=(
                    row["correlation_id"]
                    if isinstance(row.get("correlation_id"), str)
                    else None
                ),
            )
            for row in rows
        ]

    def mark_published(self, delivery: UnpublishedDelivery) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update notification_deliveries
                    set published_at = now(), updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and published_at is null
                      and status = 'pending'
                    """,
                    (delivery.delivery_id, delivery.platform_account_id),
                )
                return cursor.rowcount == 1

    def run_maintenance(self, *, proof_retention_days: int | None) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "delete from notifications where created_at < now() - interval '180 days'"
                )
                cursor.execute(
                    """
                    delete from contact_import_rows row
                    using contact_imports contact_import
                    where row.import_id = contact_import.id
                      and contact_import.created_at < now() - interval '30 days'
                    """
                )
                cursor.execute(
                    """
                    delete from list_subscriptions
                    where status = 'pending'
                      and updated_at < now() - interval '7 days'
                    """
                )
                if proof_retention_days is not None:
                    cursor.execute(
                        """
                        update subscription_events
                        set ip = null,
                            user_agent = null,
                            page_url = null,
                            consent_text_version = null,
                            consent_text_sha256 = null,
                            consent_description = null
                        where occurred_at < now() - (%s * interval '1 day')
                        """,
                        (proof_retention_days,),
                    )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class NotificationOutboxRelay:
    _RELEASE_SCRIPT = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('del', KEYS[1]) else return 0 end"
    )

    def __init__(
        self,
        *,
        repository: NotificationRelayRepository,
        queue_client: NotificationQueueClient,
        stream_maxlen: int,
        backpressure_limit: int | None,
        email_enabled: bool,
        proof_retention_days: int | None,
        lease_ttl_seconds: int = 30,
    ) -> None:
        self.repository = repository
        self.queue_client = queue_client
        self.stream_maxlen = stream_maxlen
        self.backpressure_limit = backpressure_limit
        self.email_enabled = email_enabled
        self.proof_retention_days = proof_retention_days
        self.lease_ttl_seconds = lease_ttl_seconds
        self._last_maintenance_at: datetime | None = None

    def republish_unpublished(self, *, limit: int = 200) -> int:
        if not self.email_enabled or not self._acquire_lease():
            return 0
        try:
            queue_name = "stakes:stream:notification"
            if self._at_backpressure(queue_name):
                return 0
            deliveries = self.repository.unpublished_deliveries(
                older_than=datetime.now(UTC) - timedelta(seconds=30),
                limit=limit,
            )
            published = 0
            for delivery in deliveries:
                envelope = delivery_envelope(
                    platform_account_id=delivery.platform_account_id,
                    requested_by_user_id=delivery.requested_by_user_id,
                    trace_id=f"trace-notification-{delivery.delivery_id}",
                    delivery_id=delivery.delivery_id,
                    notification_id=delivery.notification_id,
                    channel=delivery.channel,
                    correlation_id=delivery.correlation_id,
                )
                self.queue_client.xadd(
                    queue_name,
                    {"payload": json.dumps(envelope, sort_keys=True)},
                    maxlen=self.stream_maxlen,
                    approximate=True,
                )
                if self.repository.mark_published(delivery):
                    published += 1
            return published
        finally:
            self._release_lease()

    def run_maintenance_if_due(self, *, now: datetime | None = None) -> bool:
        current = now or datetime.now(UTC)
        if (
            self._last_maintenance_at is not None
            and current - self._last_maintenance_at < timedelta(days=1)
        ):
            return False
        if not self._acquire_lease():
            return False
        try:
            self.repository.run_maintenance(
                proof_retention_days=self.proof_retention_days
            )
            self._last_maintenance_at = current
            return True
        finally:
            self._release_lease()

    def _at_backpressure(self, queue_name: str) -> bool:
        return bool(
            self.backpressure_limit is not None
            and self.queue_client.xlen(queue_name) >= self.backpressure_limit
        )

    def _acquire_lease(self) -> bool:
        self._lease_owner = f"relay-{uuid.uuid4().hex}"
        return bool(
            self.queue_client.set(
                "stakes:notifications:relay:lease",
                self._lease_owner,
                ex=self.lease_ttl_seconds,
                nx=True,
            )
        )

    def _release_lease(self) -> None:
        self.queue_client.eval(
            self._RELEASE_SCRIPT,
            1,
            "stakes:notifications:relay:lease",
            self._lease_owner,
        )
