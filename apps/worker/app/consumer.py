from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Protocol

from app.jobs import JobName, WorkerJobEnvelope, parse_worker_job

JobHandler = Callable[[WorkerJobEnvelope], None]


class RedisQueueClient(Protocol):
    def blpop(
        self,
        keys: Sequence[str],
        timeout: float = 0,
    ) -> tuple[bytes | str, bytes | str] | None: ...

    def rpush(self, name: str, value: str) -> object: ...


class RedisQueueConsumer:
    def __init__(
        self,
        *,
        client: RedisQueueClient,
        queues: Sequence[str],
        handlers: dict[JobName, JobHandler],
        poll_timeout_seconds: float,
        dead_letter_queue: str = "stakes:dead_letter",
        logger: logging.Logger | None = None,
    ) -> None:
        if not queues:
            raise ValueError("At least one queue is required")
        self.client = client
        self.queues = list(queues)
        self.handlers = handlers
        self.poll_timeout_seconds = poll_timeout_seconds
        self.dead_letter_queue = dead_letter_queue
        self.logger = logger or logging.getLogger(__name__)

    def poll_once(self) -> bool:
        item = self.client.blpop(self.queues, timeout=self.poll_timeout_seconds)
        if item is None:
            return False

        queue_name = _decode(item[0])
        raw_payload = item[1]
        try:
            envelope = parse_worker_job(raw_payload)
            handler = self.handlers.get(envelope.job_name)
            if handler is None:
                raise ValueError(f"No handler registered for {envelope.job_name}")
            handler(envelope)
        except Exception as error:
            self._dead_letter(queue_name, raw_payload, error)
            self.logger.exception("worker job failed")
        return True

    def run_forever(
        self,
        *,
        idle_sleep_seconds: float,
        max_jobs: int | None = None,
    ) -> None:
        processed = 0
        while max_jobs is None or processed < max_jobs:
            did_work = self.poll_once()
            if did_work:
                processed += 1
                continue
            if idle_sleep_seconds > 0:
                time.sleep(idle_sleep_seconds)

    def _dead_letter(
        self,
        queue_name: str,
        raw_payload: bytes | str,
        error: Exception,
    ) -> None:
        payload = {
            "queue_name": queue_name,
            "error_type": error.__class__.__name__,
            "error": str(error),
            "raw_payload": _decode(raw_payload),
            "failed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        try:
            self.client.rpush(
                self.dead_letter_queue,
                json.dumps(payload, sort_keys=True),
            )
        except Exception:
            self.logger.exception("failed to write worker dead letter")


def default_job_handlers(logger: logging.Logger) -> dict[JobName, JobHandler]:
    def handle(envelope: WorkerJobEnvelope) -> None:
        logger.info(
            "accepted worker job job_id=%s job_name=%s trace_id=%s",
            envelope.job_id,
            envelope.job_name,
            envelope.trace_id,
        )

    return {
        "account_sync": handle,
        "ai_generation": handle,
        "backtest": handle,
        "connector_sandbox": handle,
        "data_ingestion": handle,
        "notification": handle,
        "paper_execution": handle,
        "reconciliation": handle,
        "strategy_validation": handle,
    }


def _decode(value: bytes | str) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else value
