"""Queue an AI explanation after the API persists a verified trade call.

The explanation runs in the worker and only rewrites thesis text, so the call
result never waits on it: publishing is best effort with short Redis timeouts,
and any failure is logged and ignored.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Protocol

import redis
from stakes_market_signals.explanation import explanation_job

from app.account_context import AccountContext
from app.config import settings
from app.demo import is_demo_mode_enabled

EXPLANATION_ENQUEUE_TIMEOUT_SECONDS = 1.0

logger = logging.getLogger(__name__)


class ExplanationQueueProducer(Protocol):
    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None: ...


class RedisExplanationQueueProducer:
    def __init__(
        self,
        redis_url: str,
        *,
        stream_maxlen: int = 10_000,
        timeout_seconds: float = EXPLANATION_ENQUEUE_TIMEOUT_SECONDS,
    ) -> None:
        self.redis_url = redis_url
        self.stream_maxlen = stream_maxlen
        self.timeout_seconds = timeout_seconds

    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None:
        client = redis.Redis.from_url(
            self.redis_url,
            decode_responses=True,
            socket_connect_timeout=self.timeout_seconds,
            socket_timeout=self.timeout_seconds,
        )
        try:
            client.xadd(
                queue_name.replace("stakes:", "stakes:stream:", 1),
                {
                    "event_id": envelope["job_id"],
                    "payload": json.dumps(envelope, sort_keys=True),
                },
                maxlen=self.stream_maxlen,
                approximate=True,
            )
        finally:
            client.close()


def default_explanation_queue_producer() -> ExplanationQueueProducer:
    return RedisExplanationQueueProducer(
        settings.redis_url, stream_maxlen=settings.queue_stream_maxlen
    )


def explanation_enqueue_enabled(account_context: AccountContext | None) -> bool:
    """Whether ``enqueue_trade_call_explanation`` will try to publish a job."""

    return (
        settings.ai.explanations_enabled
        and not is_demo_mode_enabled()
        and account_context is not None
    )


def enqueue_trade_call_explanation(
    *,
    platform_account_id: str,
    run_id: str,
    account_context: AccountContext | None,
    producer: ExplanationQueueProducer | None = None,
) -> bool:
    """Publish one ``ai_generation`` job; returns whether it was published."""

    if account_context is None or not explanation_enqueue_enabled(account_context):
        return False
    try:
        job = explanation_job(
            platform_account_id=platform_account_id,
            requested_by_user_id=account_context.actor.user_id,
            run_id=run_id,
            trace_id=f"trace-{uuid.uuid4().hex}",
            correlation_id=account_context.correlation_id,
            environment=account_context.environment,
        )
        (producer or default_explanation_queue_producer()).enqueue(
            job["queue_name"], job
        )
    except Exception:
        logger.exception("trade call explanation enqueue failed run_id=%s", run_id)
        return False
    return True
