"""Account-scoped notification broadcast APIs.

The worker owns recipient fan-out and SMTP. This module only validates and
stores a broadcast before it publishes the identifier-only fan-out job.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from html.parser import HTMLParser
from typing import Protocol
from urllib.parse import urlparse

import psycopg
import redis
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import AccountContext, require_current_account_context
from app.audit_events import record_audit_event
from app.config import settings
from app.schemas import (
    NotificationBroadcastResponse,
    NotificationHtmlContentRequest,
    NotificationPreviewResponse,
    NotificationSendRequest,
)

logger = logging.getLogger(__name__)

_ALLOWED_TAGS = frozenset(
    {
        "a",
        "b",
        "blockquote",
        "br",
        "div",
        "em",
        "h1",
        "h2",
        "h3",
        "h4",
        "hr",
        "i",
        "img",
        "li",
        "ol",
        "p",
        "span",
        "strong",
        "table",
        "tbody",
        "td",
        "th",
        "thead",
        "tr",
        "u",
        "ul",
    }
)
_VOID_TAGS = frozenset({"br", "hr", "img"})
_SKIPPED_TAGS = frozenset({"iframe", "script", "style", "form"})
_COMMON_ATTRIBUTES = frozenset({"align", "height", "width"})
_TABLE_ATTRIBUTES = frozenset({"border", "cellpadding", "cellspacing"})
_CELL_ATTRIBUTES = frozenset({"colspan", "rowspan", "valign"})


@dataclass(frozen=True)
class NotificationList:
    id: str
    platform_account_id: str
    key: str
    name: str
    category: str


@dataclass(frozen=True)
class StoredBroadcast:
    id: str
    platform_account_id: str
    status: str
    audience_type: str
    service_principal_id: str | None = None
    total_recipients: int = 0
    sent_count: int = 0
    complaint_count: int = 0


class NotificationBroadcastRepository(Protocol):
    def active_list(
        self, platform_account_id: str, list_key: str
    ) -> NotificationList | None: ...

    def save_broadcast(
        self,
        *,
        platform_account_id: str,
        requested_by_user_id: str,
        request: NotificationSendRequest,
        notification_list: NotificationList,
        sanitized_html: str,
        correlation_id: str,
        service_principal_id: str | None,
    ) -> tuple[StoredBroadcast, bool]: ...

    def get_broadcast(
        self,
        platform_account_id: str,
        broadcast_id: str,
        *,
        service_principal_id: str | None = None,
    ) -> StoredBroadcast | None: ...

    def list_broadcasts(
        self,
        platform_account_id: str,
        *,
        limit: int,
        after: str | None,
        service_principal_id: str | None = None,
    ) -> list[StoredBroadcast]: ...

    def cancel_broadcast(
        self,
        platform_account_id: str,
        broadcast_id: str,
        *,
        service_principal_id: str | None = None,
    ) -> StoredBroadcast | None: ...


class NotificationQueueProducer(Protocol):
    def enqueue(self, queue_name: str, envelope: dict[str, object]) -> None: ...


class RedisNotificationQueueProducer:
    def __init__(self, redis_url: str, *, stream_maxlen: int) -> None:
        self.redis_url = redis_url
        self.stream_maxlen = stream_maxlen

    def enqueue(self, queue_name: str, envelope: dict[str, object]) -> None:
        stream_name = queue_name.replace("stakes:", "stakes:stream:", 1)
        client = redis.Redis.from_url(self.redis_url, decode_responses=True)
        client.xadd(stream_name, {"payload": json.dumps(envelope, sort_keys=True)})
        client.xtrim(stream_name, maxlen=self.stream_maxlen, approximate=True)


class PostgresNotificationBroadcastRepository:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def active_list(
        self, platform_account_id: str, list_key: str
    ) -> NotificationList | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, key, name, category
                    from subscription_lists
                    where platform_account_id = %s and key = %s and status = 'active'
                    """,
                    (platform_account_id, list_key),
                )
                row = cursor.fetchone()
        return _list_from_row(row)

    def save_broadcast(
        self,
        *,
        platform_account_id: str,
        requested_by_user_id: str,
        request: NotificationSendRequest,
        notification_list: NotificationList,
        sanitized_html: str,
        correlation_id: str,
        service_principal_id: str | None,
    ) -> tuple[StoredBroadcast, bool]:
        broadcast_id = _new_broadcast_id()
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    insert into notification_broadcasts (
                      id, platform_account_id, requested_by_user_id,
                      service_principal_id,
                      idempotency_key,
                      list_id, category, notification_type, channels, audience,
                      content_mode, subject, preheader, html_body, text_body,
                      correlation_id
                    )
                    values (
                      %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'html', %s,
                      %s, %s, %s, %s
                    )
                    on conflict (platform_account_id, idempotency_key) do nothing
                    returning id, platform_account_id, status, audience,
                      service_principal_id
                    """,
                    (
                        broadcast_id,
                        platform_account_id,
                        requested_by_user_id,
                        service_principal_id,
                        request.idempotency_key,
                        notification_list.id,
                        notification_list.category,
                        request.notification_type,
                        request.channels,
                        Jsonb(request.audience.model_dump()),
                        request.content.subject,
                        request.content.preheader,
                        sanitized_html,
                        request.content.text,
                        correlation_id,
                    ),
                )
                row = cursor.fetchone()
                if row is not None:
                    return _broadcast_from_row(row), True
                cursor.execute(
                    """
                    select id, platform_account_id, status, audience,
                      service_principal_id
                    from notification_broadcasts
                    where platform_account_id = %s and idempotency_key = %s
                      and (%s::text is null or service_principal_id = %s)
                    """,
                    (
                        platform_account_id,
                        request.idempotency_key,
                        service_principal_id,
                        service_principal_id,
                    ),
                )
                existing = cursor.fetchone()
        if existing is None:
            if service_principal_id is not None:
                raise _conflict("NOTIFICATION_IDEMPOTENCY_KEY_IN_USE")
            raise RuntimeError("NOTIFICATION_BROADCAST_IDEMPOTENCY_LOOKUP_FAILED")
        return _broadcast_from_row(existing), False

    def get_broadcast(
        self,
        platform_account_id: str,
        broadcast_id: str,
        *,
        service_principal_id: str | None = None,
    ) -> StoredBroadcast | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select b.id, b.platform_account_id, b.status, b.audience,
                      b.service_principal_id, b.total_recipients,
                      coalesce(stats.sent_count, 0) as sent_count,
                      coalesce(stats.complaint_count, 0) as complaint_count
                    from notification_broadcasts b
                    left join lateral (
                      select count(*) filter (where d.sent_at is not null)
                               as sent_count,
                             count(*) filter (where d.last_error_code = 'SES_COMPLAINT')
                               as complaint_count
                      from notifications n
                      join notification_deliveries d on d.notification_id = n.id
                      where n.broadcast_id = b.id
                    ) stats on true
                    where b.platform_account_id = %s and b.id = %s
                      and (%s::text is null or service_principal_id = %s)
                    """,
                    (
                        platform_account_id,
                        broadcast_id,
                        service_principal_id,
                        service_principal_id,
                    ),
                )
                row = cursor.fetchone()
        return _broadcast_from_row(row)

    def list_broadcasts(
        self,
        platform_account_id: str,
        *,
        limit: int,
        after: str | None,
        service_principal_id: str | None = None,
    ) -> list[StoredBroadcast]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select b.id, b.platform_account_id, b.status, b.audience,
                      b.service_principal_id, b.total_recipients,
                      coalesce(stats.sent_count, 0) as sent_count,
                      coalesce(stats.complaint_count, 0) as complaint_count
                    from notification_broadcasts b
                    left join lateral (
                      select count(*) filter (where d.sent_at is not null)
                               as sent_count,
                             count(*) filter (where d.last_error_code = 'SES_COMPLAINT')
                               as complaint_count
                      from notifications n
                      join notification_deliveries d on d.notification_id = n.id
                      where n.broadcast_id = b.id
                    ) stats on true
                    where b.platform_account_id = %s
                      and (%s::text is null or b.id < %s)
                      and (%s::text is null or b.service_principal_id = %s)
                    order by b.id desc
                    limit %s
                    """,
                    (
                        platform_account_id,
                        after,
                        after,
                        service_principal_id,
                        service_principal_id,
                        limit,
                    ),
                )
                rows = cursor.fetchall()
        return [_broadcast_from_row(row) for row in rows]

    def cancel_broadcast(
        self,
        platform_account_id: str,
        broadcast_id: str,
        *,
        service_principal_id: str | None = None,
    ) -> StoredBroadcast | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    update notification_broadcasts
                    set status = 'cancelled', updated_at = now()
                    where platform_account_id = %s and id = %s
                      and status in ('queued', 'fanning_out')
                      and (%s::text is null or service_principal_id = %s)
                    returning id, platform_account_id, status, audience,
                      service_principal_id
                    """,
                    (
                        platform_account_id,
                        broadcast_id,
                        service_principal_id,
                        service_principal_id,
                    ),
                )
                row = cursor.fetchone()
        return _broadcast_from_row(row)

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_postgres_repository: PostgresNotificationBroadcastRepository | None = None
_redis_producer: RedisNotificationQueueProducer | None = None


def create_notification_broadcast(
    platform_account_id: str,
    request: NotificationSendRequest,
    *,
    repository: NotificationBroadcastRepository | None = None,
    queue_producer: NotificationQueueProducer | None = None,
    account_context: AccountContext | None = None,
) -> tuple[NotificationBroadcastResponse, bool]:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    active_repository = repository or default_notification_repository()
    notification_list = active_repository.active_list(
        platform_account_id, request.list_key
    )
    if notification_list is None:
        raise _not_found("NOTIFICATION_LIST_NOT_FOUND")
    service_principal_id = _enforce_service_policy(context, notification_list)
    _enforce_service_rate_limit(context)
    sanitized_html = sanitize_notification_html(request.content.html)
    _validate_content(request.content, notification_list)
    stored, created = active_repository.save_broadcast(
        platform_account_id=platform_account_id,
        requested_by_user_id=context.actor.user_id,
        request=request,
        notification_list=notification_list,
        sanitized_html=sanitized_html,
        correlation_id=context.correlation_id,
        service_principal_id=service_principal_id,
    )
    if created:
        from stakes_notifications.enqueue import fanout_envelope

        envelope = fanout_envelope(
            platform_account_id=platform_account_id,
            requested_by_user_id=context.actor.user_id,
            trace_id=context.request_id,
            broadcast_id=stored.id,
            correlation_id=context.correlation_id,
        )
        try:
            (queue_producer or default_notification_queue_producer()).enqueue(
                "stakes:notification_fanout", envelope
            )
        except redis.RedisError as exc:
            logger.exception(
                "notification fan-out publication failed broadcast_id=%s", stored.id
            )
            raise _service_unavailable("NOTIFICATION_FANOUT_QUEUE_UNAVAILABLE") from exc
        record_audit_event(
            platform_account_id=platform_account_id,
            actor_type=(
                "service"
                if service_principal_id is not None
                else "user"
            ),
            actor_id=context.actor.user_id,
            action="notification.broadcast_queued",
            object_type="notification_broadcast",
            object_id=stored.id,
            outcome="succeeded",
            reason_codes=["NOTIFICATION_LIST_BROADCAST"],
        )
    return _broadcast_response(stored), created


def preview_notification(
    platform_account_id: str,
    *,
    list_key: str,
    content: NotificationHtmlContentRequest,
    repository: NotificationBroadcastRepository | None = None,
    account_context: AccountContext | None = None,
) -> NotificationPreviewResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    notification_list = (repository or default_notification_repository()).active_list(
        platform_account_id, list_key
    )
    if notification_list is None:
        raise _not_found("NOTIFICATION_LIST_NOT_FOUND")
    _enforce_service_policy(context, notification_list)
    _validate_content(content, notification_list)
    from stakes_notifications.render import (
        EmailRenderContext,
        RenderError,
        render_email,
    )

    try:
        rendered = render_email(
            subject=content.subject,
            html_body=sanitize_notification_html(content.html),
            text_body=content.text,
            context=EmailRenderContext(
                values={"first_name": "Preview", "account_name": "Stakes"},
                attributes={},
                list_name=notification_list.name,
                unsubscribe_url="https://preview.invalid/unsubscribe",
                preferences_url="https://preview.invalid/preferences",
                postal_address=_postal_address(),
            ),
            max_html_bytes=settings.notifications.max_html_bytes,
        )
    except RenderError as exc:
        raise _unprocessable("NOTIFICATION_CONTENT_INVALID") from exc
    return NotificationPreviewResponse(
        subject=rendered.subject,
        html=rendered.html,
        text=rendered.text,
    )


def get_notification_broadcast(
    platform_account_id: str,
    broadcast_id: str,
    *,
    repository: NotificationBroadcastRepository | None = None,
    account_context: AccountContext | None = None,
) -> NotificationBroadcastResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    stored = (repository or default_notification_repository()).get_broadcast(
        platform_account_id,
        broadcast_id,
        service_principal_id=_service_principal_id(context),
    )
    if stored is None:
        raise _not_found("NOTIFICATION_BROADCAST_NOT_FOUND")
    return _broadcast_response(stored)


def list_notification_broadcasts(
    platform_account_id: str,
    *,
    limit: int,
    cursor: str | None,
    repository: NotificationBroadcastRepository | None = None,
    account_context: AccountContext | None = None,
) -> tuple[list[NotificationBroadcastResponse], str | None]:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    records = (repository or default_notification_repository()).list_broadcasts(
        platform_account_id,
        limit=limit + 1,
        after=cursor,
        service_principal_id=_service_principal_id(context),
    )
    page = records[:limit]
    next_cursor = page[-1].id if len(records) > limit and page else None
    return [_broadcast_response(record) for record in page], next_cursor


def cancel_notification_broadcast(
    platform_account_id: str,
    broadcast_id: str,
    *,
    repository: NotificationBroadcastRepository | None = None,
    account_context: AccountContext | None = None,
) -> NotificationBroadcastResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    stored = (repository or default_notification_repository()).cancel_broadcast(
        platform_account_id,
        broadcast_id,
        service_principal_id=_service_principal_id(context),
    )
    if stored is None:
        raise _not_found("NOTIFICATION_BROADCAST_NOT_CANCELLABLE")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type=("service" if _service_principal_id(context) else "user"),
        actor_id=context.actor.user_id,
        action="notification.broadcast_cancelled",
        object_type="notification_broadcast",
        object_id=broadcast_id,
        outcome="succeeded",
        reason_codes=["NOTIFICATION_BROADCAST_CANCELLED"],
    )
    return _broadcast_response(stored)


def default_notification_repository() -> NotificationBroadcastRepository:
    global _postgres_repository
    if _postgres_repository is None:
        from app.database import database_pool

        _postgres_repository = PostgresNotificationBroadcastRepository(
            settings.database_url, pool=database_pool
        )
    return _postgres_repository


def default_notification_queue_producer() -> NotificationQueueProducer:
    global _redis_producer
    if _redis_producer is None:
        _redis_producer = RedisNotificationQueueProducer(
            settings.redis_url,
            stream_maxlen=settings.queue_stream_maxlen,
        )
    return _redis_producer


def sanitize_notification_html(value: str) -> str:
    return _NotificationHtmlSanitizer().sanitize(value)


def _validate_content(
    content: NotificationHtmlContentRequest, notification_list: NotificationList
) -> None:
    from stakes_notifications.render import (
        EmailRenderContext,
        RenderError,
        render_email,
    )

    try:
        render_email(
            subject=content.subject,
            html_body=sanitize_notification_html(content.html),
            text_body=content.text,
            context=EmailRenderContext(
                values={},
                attributes={},
                list_name=notification_list.name,
                unsubscribe_url="https://preview.invalid/unsubscribe",
                preferences_url="https://preview.invalid/preferences",
                postal_address=_postal_address(),
            ),
            max_html_bytes=settings.notifications.max_html_bytes,
        )
    except RenderError as exc:
        raise _unprocessable("NOTIFICATION_CONTENT_INVALID") from exc


def _postal_address() -> str:
    address = settings.notifications.postal_address
    if not address:
        raise _unprocessable("NOTIFICATIONS_POSTAL_ADDRESS_REQUIRED")
    return address


def _list_from_row(row: Mapping[str, object] | None) -> NotificationList | None:
    if row is None:
        return None
    return NotificationList(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        key=str(row["key"]),
        name=str(row["name"]),
        category=str(row["category"]),
    )


def _broadcast_from_row(row: Mapping[str, object]) -> StoredBroadcast:
    audience = row["audience"]
    if not isinstance(audience, Mapping) or audience.get("type") != "subscribers":
        raise RuntimeError("NOTIFICATION_BROADCAST_AUDIENCE_INVALID")
    return StoredBroadcast(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        status=str(row["status"]),
        audience_type="subscribers",
        service_principal_id=(
            str(row["service_principal_id"])
            if row.get("service_principal_id") is not None
            else None
        ),
        total_recipients=int(row.get("total_recipients") or 0),
        sent_count=int(row.get("sent_count") or 0),
        complaint_count=int(row.get("complaint_count") or 0),
    )


def _broadcast_response(stored: StoredBroadcast) -> NotificationBroadcastResponse:
    complaint_rate = (
        stored.complaint_count / stored.sent_count if stored.sent_count else 0
    )
    return NotificationBroadcastResponse(
        broadcast_id=stored.id,
        platform_account_id=stored.platform_account_id,
        status=stored.status,
        audience_type=stored.audience_type,
        total_recipients=stored.total_recipients,
        sent_count=stored.sent_count,
        complaint_count=stored.complaint_count,
        complaint_rate=complaint_rate,
    )


def _new_broadcast_id() -> str:
    from stakes_notifications.contacts import new_id

    return new_id()


def _enforce_service_policy(
    context: AccountContext, notification_list: NotificationList
) -> str | None:
    actor = context.actor
    if getattr(actor, "principal_type", "user") != "service":
        return None
    allowed_list_ids = actor.allowed_list_ids
    if allowed_list_ids is not None and notification_list.id not in allowed_list_ids:
        raise _forbidden("LIST_NOT_ALLOWED")
    if "subscribers" not in actor.allowed_audience_types:
        raise _forbidden("AUDIENCE_NOT_ALLOWED")
    if not actor.allow_raw_html:
        raise _forbidden("RAW_HTML_NOT_ALLOWED")
    if actor.service_principal_id is None:
        raise RuntimeError("SERVICE_PRINCIPAL_ID_REQUIRED")
    return actor.service_principal_id


def _service_principal_id(context: AccountContext) -> str | None:
    actor = context.actor
    if getattr(actor, "principal_type", "user") == "service":
        return actor.service_principal_id
    return None


def _enforce_service_rate_limit(context: AccountContext) -> None:
    actor = context.actor
    if getattr(actor, "principal_type", "user") != "service":
        return
    if actor.service_key_id is None:
        raise RuntimeError("SERVICE_PRINCIPAL_KEY_ID_REQUIRED")
    now = datetime.now(UTC)
    key = f"stakes:svc:rl:{actor.service_key_id}:{now:%Y%m%d%H%M}"
    try:
        client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
        request_count = int(client.incr(key))
        if request_count == 1:
            client.expire(key, max(1, 60 - now.second))
    except redis.RedisError as exc:
        raise _service_unavailable("SERVICE_PRINCIPAL_RATE_LIMIT_UNAVAILABLE") from exc
    if request_count > actor.rate_limit_per_minute:
        raise _rate_limited("SERVICE_PRINCIPAL_RATE_LIMIT_EXCEEDED")


def _not_found(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=404, detail=code)


def _unprocessable(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=422, detail=code)


def _forbidden(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=403, detail=code)


def _conflict(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=409, detail=code)


def _rate_limited(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(
        status_code=429,
        detail=code,
        headers={"Retry-After": "60"},
    )


def _service_unavailable(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=503, detail=code)


class _NotificationHtmlSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def sanitize(self, value: str) -> str:
        self.feed(value)
        self.close()
        return "".join(self.parts)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _SKIPPED_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth or tag not in _ALLOWED_TAGS:
            return
        safe = _safe_attributes(tag, attrs)
        attributes = "".join(
            f' {key}="{escape(value, quote=True)}"' for key, value in safe
        )
        self.parts.append(f"<{tag}{attributes}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIPPED_TAGS and self._skip_depth:
            self._skip_depth -= 1
            return
        if not self._skip_depth and tag in _ALLOWED_TAGS and tag not in _VOID_TAGS:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(escape(data))


def _safe_attributes(
    tag: str, attrs: list[tuple[str, str | None]]
) -> list[tuple[str, str]]:
    allowed = set(_COMMON_ATTRIBUTES)
    if tag == "a":
        allowed.update({"href", "title"})
    if tag == "img":
        allowed.update({"src", "alt"})
    if tag in {"td", "th"}:
        allowed.update(_CELL_ATTRIBUTES)
    if tag == "table":
        allowed.update(_TABLE_ATTRIBUTES)
    safe: list[tuple[str, str]] = []
    for name, value in attrs:
        name = name.lower()
        if name not in allowed or value is None:
            continue
        if name in {"href", "src"} and not _safe_url(value):
            continue
        safe.append((name, value))
    return safe


def _safe_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"https", "mailto"}
