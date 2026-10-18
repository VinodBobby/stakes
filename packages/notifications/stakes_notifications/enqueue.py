"""Identifier-only worker envelopes for notification jobs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from .contacts import new_id

NotificationJobName = Literal["notification", "notification_fanout", "contact_import"]


def delivery_envelope(
    *,
    platform_account_id: str,
    requested_by_user_id: str,
    trace_id: str,
    delivery_id: str,
    notification_id: str,
    channel: str,
    correlation_id: str | None = None,
) -> dict[str, object]:
    return _envelope(
        job_name="notification",
        platform_account_id=platform_account_id,
        requested_by_user_id=requested_by_user_id,
        trace_id=trace_id,
        request_key=f"{platform_account_id}:{delivery_id}:notification",
        payload={
            "delivery_id": delivery_id,
            "notification_id": notification_id,
            "channel": channel,
        },
        correlation_id=correlation_id,
    )


def fanout_envelope(
    *,
    platform_account_id: str,
    requested_by_user_id: str,
    trace_id: str,
    broadcast_id: str,
    correlation_id: str | None = None,
) -> dict[str, object]:
    return _envelope(
        job_name="notification_fanout",
        platform_account_id=platform_account_id,
        requested_by_user_id=requested_by_user_id,
        trace_id=trace_id,
        request_key=f"{platform_account_id}:{broadcast_id}:notification_fanout",
        payload={"broadcast_id": broadcast_id},
        correlation_id=correlation_id,
    )


def import_envelope(
    *,
    platform_account_id: str,
    requested_by_user_id: str,
    trace_id: str,
    import_id: str,
    correlation_id: str | None = None,
) -> dict[str, object]:
    return _envelope(
        job_name="contact_import",
        platform_account_id=platform_account_id,
        requested_by_user_id=requested_by_user_id,
        trace_id=trace_id,
        request_key=f"{platform_account_id}:{import_id}:contact_import",
        payload={"import_id": import_id},
        correlation_id=correlation_id,
    )


def _envelope(
    *,
    job_name: NotificationJobName,
    platform_account_id: str,
    requested_by_user_id: str,
    trace_id: str,
    request_key: str,
    payload: Mapping[str, str],
    correlation_id: str | None,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "attempts": 0,
        "id": f"job-{new_id()}",
        "job_name": job_name,
        "queue_name": f"stakes:{job_name}",
        "platform_account_id": platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": correlation_id,
        "context": {
            "platform_account_id": platform_account_id,
            "requested_by_user_id": requested_by_user_id,
            "trace_id": trace_id,
            "correlation_id": correlation_id,
        },
        "request_key": request_key,
        "payload": dict(payload),
    }
