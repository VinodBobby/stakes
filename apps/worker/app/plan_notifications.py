"""Plan-transition and reposition notifications through the broadcast fan-out.

Each qualifying event writes one ``notification_broadcasts`` row on the
account's ``system.strategy_alerts`` list and publishes a
``notification_fanout`` job. The fan-out applies the shared eligibility rule to
every recipient, so list preferences, unsubscribe-all, suppressions, and
consent are honoured exactly as for any other system broadcast. The broadcast
idempotency key makes each event notify once; a broadcast left ``queued`` by a
failed publish is published again on the next run of the producing job.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_notifications.enqueue import fanout_envelope
from stakes_notifications.subscriptions import ensure_system_lists
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import stream_queue_name
from app.market_data_ingestion import PUBLISH_ONCE_SCRIPT

logger = logging.getLogger(__name__)

STRATEGY_ALERTS_LIST_KEY = "system.strategy_alerts"
NOTIFICATION_FANOUT_QUEUE = "stakes:notification_fanout"
FANOUT_MARKER_TTL_SECONDS = 7 * 24 * 60 * 60
SYSTEM_REQUESTER = "system"

PLAN_NOTIFICATION_TYPES: Mapping[str, str] = {
    "ARMED": "recommendations.plan_armed",
    "GAPPED_ABANDON": "recommendations.plan_gapped_abandon",
    "INVALIDATED": "recommendations.plan_invalidated",
}
REPOSITION_NOTIFICATION_TYPES: Mapping[str, str] = {
    "EXIT": "recommendations.reposition_exit",
    "TRIM": "recommendations.reposition_trim",
}
NOTIFIABLE_PLAN_STATES = frozenset(PLAN_NOTIFICATION_TYPES)
NOTIFIABLE_REPOSITION_STATES = frozenset(REPOSITION_NOTIFICATION_TYPES)

_PLAN_COPY: Mapping[str, tuple[str, str]] = {
    "ARMED": (
        "Plan armed: {symbol}",
        "The pre-market price for {symbol} is inside the entry zone of your "
        "{setup} plan, so the plan is now ARMED.",
    ),
    "GAPPED_ABANDON": (
        "Plan abandoned: {symbol}",
        "The pre-market price for {symbol} is more than the gap limit above the "
        "entry zone of your {setup} plan, so the plan was abandoned.",
    ),
    "INVALIDATED": (
        "Plan invalidated: {symbol}",
        "The pre-market price for {symbol} is below the invalidation level of "
        "your {setup} plan, so the plan is no longer valid.",
    ),
}
_REPOSITION_COPY: Mapping[str, tuple[str, str]] = {
    "EXIT": (
        "Exit proposed: {symbol}",
        "The daily holdings review proposes exiting {symbol}.",
    ),
    "TRIM": (
        "Trim proposed: {symbol}",
        "The daily holdings review proposes trimming {symbol}.",
    ),
}
_APPROVAL_NOTE = (
    " Review it in Stakes. This is not advice, and nothing is ordered without "
    "your explicit approval."
)


@dataclass(frozen=True)
class PlanNotification:
    platform_account_id: str
    idempotency_key: str
    notification_type: str
    title: str
    body: str
    correlation_id: str
    data: Mapping[str, Any] = field(default_factory=dict)

    @property
    def broadcast_id(self) -> str:
        return notification_broadcast_id(self.platform_account_id, self.idempotency_key)

    def template_data(self) -> dict[str, Any]:
        return {**self.data, "title": self.title, "body": self.body}


def notification_broadcast_id(platform_account_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(
        f"{platform_account_id}|{idempotency_key}".encode()
    ).hexdigest()[:32]
    return f"nb-{digest}"


def plan_transition_notification(
    *,
    platform_account_id: str,
    plan_id: str,
    event_id: str,
    to_state: str,
    symbol: str,
    setup_type: str,
    correlation_id: str,
) -> PlanNotification | None:
    """Notification for a recorded plan event, or ``None`` if not notifiable."""

    if to_state not in NOTIFIABLE_PLAN_STATES:
        return None
    title, body = _PLAN_COPY[to_state]
    setup = setup_type.replace("_", " ")
    return PlanNotification(
        platform_account_id=platform_account_id,
        idempotency_key=f"trade-plan-event:{event_id}",
        notification_type=PLAN_NOTIFICATION_TYPES[to_state],
        title=title.format(symbol=symbol),
        body=body.format(symbol=symbol, setup=setup) + _APPROVAL_NOTE,
        correlation_id=correlation_id,
        data={"plan_id": plan_id, "symbol": symbol, "state": to_state},
    )


def reposition_notification(
    proposal: Mapping[str, Any],
    *,
    correlation_id: str,
) -> PlanNotification | None:
    """Notification for an open ``EXIT`` or ``TRIM`` proposal, else ``None``."""

    state = proposal.get("state")
    if state not in NOTIFIABLE_REPOSITION_STATES:
        return None
    if proposal.get("status", "open") != "open":
        return None
    symbol = str(proposal["symbol"])
    title, body = _REPOSITION_COPY[state]
    return PlanNotification(
        platform_account_id=str(proposal["platform_account_id"]),
        idempotency_key=f"reposition:{proposal['id']}:{state}",
        notification_type=REPOSITION_NOTIFICATION_TYPES[state],
        title=title.format(symbol=symbol),
        body=body.format(symbol=symbol) + _APPROVAL_NOTE,
        correlation_id=correlation_id,
        data={"proposal_id": proposal["id"], "symbol": symbol, "state": state},
    )


class PlanNotificationStore(Protocol):
    def record(
        self, notification: PlanNotification, connection: Any | None = None
    ) -> bool:
        """Store the broadcast; ``True`` only when this call created it."""
        ...

    def queued(self, correlation_id: str) -> list[tuple[str, str]]:
        """``(platform_account_id, broadcast_id)`` still waiting for fan-out."""
        ...


class FanoutQueueClient(Protocol):
    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> Any: ...


class MemoryPlanNotificationStore:
    def __init__(self) -> None:
        self.broadcasts: dict[tuple[str, str], dict[str, Any]] = {}

    def record(
        self, notification: PlanNotification, connection: Any | None = None
    ) -> bool:
        key = (notification.platform_account_id, notification.idempotency_key)
        if key in self.broadcasts:
            return False
        self.broadcasts[key] = {
            "id": notification.broadcast_id,
            "platform_account_id": notification.platform_account_id,
            "notification_type": notification.notification_type,
            "correlation_id": notification.correlation_id,
            "template_data": notification.template_data(),
            "status": "queued",
        }
        return True

    def queued(self, correlation_id: str) -> list[tuple[str, str]]:
        return sorted(
            (row["platform_account_id"], row["id"])
            for row in self.broadcasts.values()
            if row["correlation_id"] == correlation_id and row["status"] == "queued"
        )


class PostgresPlanNotificationStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def record(
        self, notification: PlanNotification, connection: Any | None = None
    ) -> bool:
        with self._unit_of_work(connection) as active:
            list_id = ensure_system_lists(active, notification.platform_account_id)[
                STRATEGY_ALERTS_LIST_KEY
            ]
            with active.cursor() as cursor:
                cursor.execute(
                    """
                    insert into notification_broadcasts (
                      id, platform_account_id, requested_by_user_id,
                      idempotency_key, list_id, category, notification_type,
                      channels, audience, content_mode, template_key,
                      template_data, correlation_id
                    )
                    values (
                      %s, %s, %s, %s, %s, 'strategy_alerts', %s, %s, %s,
                      'template', 'system_notice', %s, %s
                    )
                    on conflict (platform_account_id, idempotency_key) do nothing
                    returning id
                    """,
                    (
                        notification.broadcast_id,
                        notification.platform_account_id,
                        SYSTEM_REQUESTER,
                        notification.idempotency_key,
                        list_id,
                        notification.notification_type,
                        ["email"],
                        Jsonb({"type": "subscribers"}),
                        Jsonb(notification.template_data()),
                        notification.correlation_id,
                    ),
                )
                return cursor.fetchone() is not None

    def queued(self, correlation_id: str) -> list[tuple[str, str]]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select platform_account_id, id
                    from notification_broadcasts
                    where correlation_id = %s
                      and status = 'queued'
                      and requested_by_user_id = %s
                    order by platform_account_id, id
                    """,
                    (correlation_id, SYSTEM_REQUESTER),
                )
                return [(str(row[0]), str(row[1])) for row in cursor.fetchall()]

    def _unit_of_work(self, connection: Any | None):
        if connection is not None:
            return nullcontext(connection)
        return self._connect()

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class FanoutPublisher:
    """Publish ``notification_fanout`` jobs with the atomic publish-once script."""

    def __init__(
        self, queue_client: FanoutQueueClient, *, stream_maxlen: int = 10_000
    ) -> None:
        self.queue_client = queue_client
        self.stream_maxlen = stream_maxlen

    def publish(
        self, platform_account_id: str, broadcast_id: str, correlation_id: str
    ) -> bool:
        envelope = fanout_envelope(
            platform_account_id=platform_account_id,
            requested_by_user_id=SYSTEM_REQUESTER,
            trace_id=f"notification-fanout-{broadcast_id}",
            broadcast_id=broadcast_id,
            correlation_id=correlation_id,
        )
        published = self.queue_client.eval(
            PUBLISH_ONCE_SCRIPT,
            2,
            stream_queue_name(NOTIFICATION_FANOUT_QUEUE),
            f"stakes:notification-fanout:enqueued:{broadcast_id}",
            str(self.stream_maxlen),
            str(envelope["id"]),
            json.dumps(envelope, sort_keys=True),
            str(FANOUT_MARKER_TTL_SECONDS),
        )
        return int(published or 0) == 1


def publish_queued(
    store: PlanNotificationStore,
    publisher: FanoutPublisher,
    correlation_id: str,
) -> int:
    """Publish fan-out for every broadcast of ``correlation_id`` still queued."""

    published = 0
    for platform_account_id, broadcast_id in store.queued(correlation_id):
        if publisher.publish(platform_account_id, broadcast_id, correlation_id):
            published += 1
    return published


def notify_reposition_proposal(
    *,
    store: PlanNotificationStore,
    publisher: FanoutPublisher,
    proposal: Mapping[str, Any],
    correlation_id: str,
) -> bool:
    """Notify once for a new open ``EXIT`` or ``TRIM`` proposal."""

    notification = reposition_notification(proposal, correlation_id=correlation_id)
    if notification is None:
        return False
    created = store.record(notification)
    publish_queued(store, publisher, correlation_id)
    return created


def notify_reposition_proposals(
    *,
    store: PlanNotificationStore,
    publisher: FanoutPublisher,
    proposals: Sequence[Mapping[str, Any]],
    correlation_id: str,
) -> int:
    """Best effort: a notification failure never fails the holdings review."""

    created = 0
    for proposal in proposals:
        try:
            if notify_reposition_proposal(
                store=store,
                publisher=publisher,
                proposal=proposal,
                correlation_id=correlation_id,
            ):
                created += 1
        except Exception:
            logger.exception(
                "reposition notification failed proposal_id=%s", proposal.get("id")
            )
    return created
