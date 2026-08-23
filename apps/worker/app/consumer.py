from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.automation.cycles import (
    AutomationCycleCorrelationError,
    AutomationCycleStore,
)
from app.automation.execution import PaperExecutionEngine
from app.job_store import WorkerJobStore
from app.jobs import (
    JobDisabledError,
    JobName,
    JobNotImplementedError,
    WorkerJobEnvelope,
    build_worker_job_envelope_for_failure,
    parse_worker_job,
    worker_job_failure_details,
    worker_job_retry_payload,
)
from app.kill_switch import KillSwitchActiveError, KillSwitchGuard
from app.strategy_execution_guard import (
    StrategyExecutionBlockedError,
    StrategyExecutionGuard,
)
from app.trade_calls import (
    VerifiedTradeCallPayloadError,
    build_verified_trade_call_job_result,
    is_verified_trade_call_job,
)

JobHandler = Callable[[WorkerJobEnvelope], dict[str, Any] | None]


class RedisQueueClient(Protocol):
    def xgroup_create(
        self,
        name: str,
        groupname: str,
        id: str = "$",
        mkstream: bool = False,
    ) -> object: ...

    def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: Mapping[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> list[
        tuple[
            bytes | str,
            list[
                tuple[
                    bytes | str,
                    Mapping[bytes | str, bytes | str],
                ]
            ],
        ]
    ]: ...

    def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int | None = None,
    ) -> tuple[
        str,
        list[tuple[bytes | str, Mapping[bytes | str, bytes | str]]],
        list[str],
    ]: ...

    def xack(self, name: str, groupname: str, *ids: str) -> int: ...

    def xadd(
        self,
        name: str,
        fields: Mapping[str, str],
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str: ...

    def set(
        self,
        name: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
    ) -> object: ...

    def delete(self, *names: str) -> object: ...


class RedisQueueConsumer:
    def __init__(
        self,
        *,
        client: RedisQueueClient,
        queues: Sequence[str],
        handlers: dict[JobName, JobHandler],
        poll_timeout_seconds: float,
        worker_id: str = "stakes-worker",
        max_attempts: int = 3,
        lock_ttl_seconds: int = 300,
        visibility_timeout_seconds: float = 300,
        consumer_group: str = "stakes-workers",
        job_store: WorkerJobStore | None = None,
        automation_cycle_store: AutomationCycleStore | None = None,
        kill_switch_guard: KillSwitchGuard | None = None,
        strategy_execution_guard: StrategyExecutionGuard | None = None,
        disabled_job_names: Collection[JobName] = (),
        dead_letter_queue: str = "stakes:dead_letter",
        logger: logging.Logger | None = None,
    ) -> None:
        if not queues:
            raise ValueError("At least one queue is required")
        self.client = client
        self.queues = list(queues)
        self.handlers = handlers
        self.poll_timeout_seconds = poll_timeout_seconds
        self.worker_id = worker_id
        self.max_attempts = max_attempts
        self.lock_ttl_seconds = lock_ttl_seconds
        self.visibility_timeout_seconds = visibility_timeout_seconds
        self.consumer_group = consumer_group
        self.job_store = job_store
        self.automation_cycle_store = automation_cycle_store
        self.kill_switch_guard = kill_switch_guard
        self.strategy_execution_guard = strategy_execution_guard
        self.disabled_job_names = frozenset(disabled_job_names)
        self.dead_letter_queue = dead_letter_queue
        self.logger = logger or logging.getLogger(__name__)
        self._consumer_groups_ready = False

    def poll_once(self) -> bool:
        self._ensure_consumer_groups()
        try:
            item = self._claim_expired() or self._read_new()
        except RedisTimeoutError:
            self.logger.warning(
                "redis stream poll timed out queues=%s poll_timeout_seconds=%s",
                ",".join(self.queues),
                self.poll_timeout_seconds,
            )
            return False
        if item is None:
            return False

        queue_name, message_id, raw_payload = item
        envelope: WorkerJobEnvelope | None = None
        lock_key: str | None = None
        lock_acquired = False
        release_lock = True
        acknowledge = False
        worker_attempt_id = uuid.uuid4().hex
        cycle_claim_attempt: int | None = None
        try:
            envelope = parse_worker_job(raw_payload)
            attempt = envelope.attempts + 1
            lock_key = self._lock_key(envelope)
            if not self._acquire_lock(lock_key):
                self.logger.info(
                    "worker job skipped lock_held job_id=%s job_name=%s "
                    "queue=%s trace_id=%s request_key=%s",
                    envelope.job_id,
                    envelope.job_name,
                    queue_name,
                    envelope.trace_id,
                    envelope.idempotency_key,
                )
                return True
            lock_acquired = True

            if self.job_store is not None and not self.job_store.start(
                envelope,
                worker_attempt_id,
            ):
                self.logger.info(
                    "worker job skipped already_completed job_id=%s job_name=%s "
                    "queue=%s trace_id=%s request_key=%s",
                    envelope.job_id,
                    envelope.job_name,
                    queue_name,
                    envelope.trace_id,
                    envelope.idempotency_key,
                )
                acknowledge = True
                return True

            if self.automation_cycle_store is not None:
                cycle_started = self.automation_cycle_store.start(envelope)
                if cycle_started == "terminal":
                    self.logger.info(
                        "worker job skipped terminal_automation_cycle "
                        "job_id=%s job_name=%s queue=%s trace_id=%s request_key=%s",
                        envelope.job_id,
                        envelope.job_name,
                        queue_name,
                        envelope.trace_id,
                        envelope.idempotency_key,
                    )
                    if self.job_store is not None:
                        self.job_store.succeed(
                            envelope,
                            worker_id=worker_attempt_id,
                            result={
                                "status": "skipped",
                                "reason": "AUTOMATION_CYCLE_TERMINAL",
                            },
                        )
                    acknowledge = True
                    return True
                if cycle_started == "missing":
                    raise AutomationCycleCorrelationError()
                if isinstance(cycle_started, int):
                    cycle_claim_attempt = cycle_started

            handler = self.handlers.get(envelope.job_name)
            if handler is None:
                raise JobNotImplementedError(envelope.job_name)
            if envelope.job_name in self.disabled_job_names:
                raise JobDisabledError(envelope.job_name)
            self.logger.info(
                "worker job started job_id=%s job_name=%s queue=%s "
                "trace_id=%s attempt=%s",
                envelope.job_id,
                envelope.job_name,
                queue_name,
                envelope.trace_id,
                attempt,
            )
            self._enforce_kill_switch(envelope)
            self._enforce_strategy_execution(envelope)
            result = handler(envelope)
            if (
                self.automation_cycle_store is not None
                and cycle_claim_attempt is not None
            ):
                self.automation_cycle_store.complete(
                    envelope,
                    result,
                    claim_attempt=cycle_claim_attempt,
                )
            if self.job_store is not None:
                self.job_store.succeed(
                    envelope,
                    worker_id=worker_attempt_id,
                    result=result,
                )
            self.logger.info(
                "worker job succeeded job_id=%s job_name=%s queue=%s "
                "trace_id=%s attempt=%s",
                envelope.job_id,
                envelope.job_name,
                queue_name,
                envelope.trace_id,
                attempt,
            )
            acknowledge = True
        except Exception as error:
            failure_envelope = envelope
            if failure_envelope is None:
                failure_envelope = build_worker_job_envelope_for_failure(
                    raw_payload,
                    queue_name,
                )
                if failure_envelope is not None:
                    if not lock_acquired:
                        lock_key = self._lock_key(failure_envelope)
                        if not self._acquire_lock(lock_key):
                            return True
                        lock_acquired = True
                    failure_started, cycle_claim_attempt = self._start_failure(
                        failure_envelope,
                        worker_attempt_id,
                    )
                    if not failure_started:
                        acknowledge = True
                        return True
                else:
                    lock_key = self._raw_payload_lock_key(queue_name, raw_payload)
                    if not self._acquire_lock(lock_key):
                        return True
                    lock_acquired = True
            try:
                acknowledge, release_lock = self._retry_or_dead_letter(
                    queue_name,
                    raw_payload,
                    error,
                    envelope=failure_envelope,
                    worker_id=worker_attempt_id,
                    cycle_claim_attempt=cycle_claim_attempt,
                )
            except Exception:
                self.logger.exception(
                    "worker job failure handling failed queue=%s error_type=%s",
                    queue_name,
                    error.__class__.__name__,
                )
                raise
        finally:
            if acknowledge:
                self.client.xack(queue_name, self.consumer_group, message_id)
            if lock_acquired and lock_key is not None and release_lock:
                self.client.delete(lock_key)
        return True

    def _start_failure(
        self,
        envelope: WorkerJobEnvelope,
        worker_id: str,
    ) -> tuple[bool, int | None]:
        if self.job_store is not None and not self.job_store.start(
            envelope,
            worker_id,
        ):
            return False, None
        if self.automation_cycle_store is None:
            return True, None
        cycle_started = self.automation_cycle_store.start(envelope)
        if isinstance(cycle_started, int) and not isinstance(
            cycle_started,
            bool,
        ):
            return True, cycle_started
        return True, None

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
    ) -> bool:
        payload = {
            "queue_name": queue_name,
            "raw_payload": _decode(raw_payload),
            "failed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        payload.update(
            worker_job_failure_details(error, retry_scheduled=False)
        )
        try:
            self.client.xadd(
                self.dead_letter_queue,
                {
                    "queue_name": queue_name,
                    "payload": json.dumps(payload, sort_keys=True),
                },
            )
            self.logger.info(
                "worker dead letter written queue=%s dead_letter_queue=%s "
                "error_type=%s",
                queue_name,
                self.dead_letter_queue,
                error.__class__.__name__,
            )
            return True
        except Exception:
            self.logger.exception("failed to write worker dead letter")
            return False

    def _retry_or_dead_letter(
        self,
        queue_name: str,
        raw_payload: bytes | str,
        error: Exception,
        *,
        envelope: WorkerJobEnvelope | None = None,
        worker_id: str,
        cycle_claim_attempt: int | None,
    ) -> tuple[bool, bool]:
        if envelope is None:
            try:
                envelope = parse_worker_job(raw_payload)
            except ValueError:
                self.logger.exception(
                    "worker job rejected queue=%s error_type=%s",
                    queue_name,
                    error.__class__.__name__,
                )
                return self._dead_letter(queue_name, raw_payload, error), False

        attempts = envelope.attempts + 1
        final = (
            isinstance(error, KillSwitchActiveError)
            or isinstance(error, StrategyExecutionBlockedError)
            or isinstance(error, VerifiedTradeCallPayloadError)
            or getattr(error, "retryable", True) is False
            or attempts >= self.max_attempts
        )
        if self.job_store is not None:
            self.job_store.fail(
                envelope,
                error,
                worker_id=worker_id,
                attempts=attempts,
                final=final,
            )
        if (
            self.automation_cycle_store is not None
            and cycle_claim_attempt is not None
        ):
            self.automation_cycle_store.fail(
                envelope,
                error,
                claim_attempt=cycle_claim_attempt,
                attempts=attempts,
                final=final,
            )

        if final:
            self.logger.exception(
                "worker job failed permanently job_id=%s job_name=%s queue=%s "
                "trace_id=%s attempt=%s max_attempts=%s error_type=%s",
                envelope.job_id,
                envelope.job_name,
                queue_name,
                envelope.trace_id,
                attempts,
                self.max_attempts,
                error.__class__.__name__,
            )
            return self._dead_letter(queue_name, raw_payload, error), False

        retry_payload = worker_job_retry_payload(raw_payload, attempts)
        self.client.xadd(queue_name, {"payload": retry_payload})
        self.logger.exception(
            "worker job retry scheduled job_id=%s job_name=%s queue=%s "
            "trace_id=%s attempt=%s next_attempt=%s max_attempts=%s error_type=%s",
            envelope.job_id,
            envelope.job_name,
            queue_name,
            envelope.trace_id,
            attempts,
            attempts + 1,
            self.max_attempts,
            error.__class__.__name__,
        )
        return True, True

    def _ensure_consumer_groups(self) -> None:
        if self._consumer_groups_ready:
            return
        for queue_name in self.queues:
            try:
                self.client.xgroup_create(
                    queue_name,
                    self.consumer_group,
                    id="0-0",
                    mkstream=True,
                )
            except ResponseError as error:
                if "BUSYGROUP" not in str(error):
                    raise
        self._consumer_groups_ready = True

    def _claim_expired(self) -> tuple[str, str, bytes | str] | None:
        min_idle_time = max(1, int(self.visibility_timeout_seconds * 1000))
        for queue_name in self.queues:
            _next_id, messages, _deleted_ids = self.client.xautoclaim(
                queue_name,
                self.consumer_group,
                self.worker_id,
                min_idle_time,
                start_id="0-0",
                count=1,
            )
            if messages:
                message_id, fields = messages[0]
                return (
                    _decode(queue_name),
                    _decode(message_id),
                    _stream_payload(fields),
                )
        return None

    def _read_new(self) -> tuple[str, str, bytes | str] | None:
        response = self.client.xreadgroup(
            self.consumer_group,
            self.worker_id,
            {queue_name: ">" for queue_name in self.queues},
            count=1,
            block=max(1, int(self.poll_timeout_seconds * 1000)),
        )
        if not response:
            return None
        queue_name, messages = response[0]
        if not messages:
            return None
        message_id, fields = messages[0]
        return (
            _decode(queue_name),
            _decode(message_id),
            _stream_payload(fields),
        )

    def _lock_key(self, envelope: WorkerJobEnvelope) -> str:
        return f"stakes:lock:{envelope.idempotency_key}"

    def _raw_payload_lock_key(
        self,
        queue_name: str,
        raw_payload: bytes | str,
    ) -> str:
        payload_bytes = (
            raw_payload
            if isinstance(raw_payload, bytes)
            else raw_payload.encode("utf-8")
        )
        digest = hashlib.sha256(
            queue_name.encode("utf-8") + b"\0" + payload_bytes
        ).hexdigest()
        return f"stakes:lock:malformed:{digest}"

    def _acquire_lock(self, lock_key: str) -> bool:
        return bool(
            self.client.set(
                lock_key,
                self.worker_id,
                ex=self.lock_ttl_seconds,
                nx=True,
            )
        )

    def _enforce_kill_switch(self, envelope: WorkerJobEnvelope) -> None:
        if envelope.job_name != "paper_execution" or self.kill_switch_guard is None:
            return
        self.kill_switch_guard.ensure_not_armed(envelope.platform_account_id)

    def _enforce_strategy_execution(self, envelope: WorkerJobEnvelope) -> None:
        if envelope.job_name != "paper_execution":
            return
        if self.strategy_execution_guard is None:
            raise StrategyExecutionBlockedError("STRATEGY_EXECUTION_GUARD_REQUIRED")
        self.strategy_execution_guard.ensure_allowed(envelope)


def default_job_handlers(
    logger: logging.Logger,
    *,
    paper_execution_engine: PaperExecutionEngine | None = None,
    disabled_job_names: set[JobName] | None = None,
) -> dict[JobName, JobHandler]:
    def handle_strategy_validation(
        envelope: WorkerJobEnvelope,
    ) -> dict[str, Any] | None:
        if not is_verified_trade_call_job(envelope):
            raise JobNotImplementedError(
                envelope.job_name,
                detail=(
                    "Only verified_trade_call strategy validation is "
                    "implemented"
                ),
            )

        result = build_verified_trade_call_job_result(envelope)
        logger.info(
            "accepted verified trade call job job_id=%s run_id=%s ticker=%s",
            envelope.job_id,
            result["run_id"],
            result["ticker"],
        )
        return result

    def handle_disabled_paper_execution(
        envelope: WorkerJobEnvelope,
    ) -> dict[str, Any] | None:
        raise JobDisabledError(
            envelope.job_name,
            detail="Paper execution engine is not configured",
        )

    handlers: dict[JobName, JobHandler] = {
        "paper_execution": (
            paper_execution_engine.execute
            if paper_execution_engine is not None
            else handle_disabled_paper_execution
        ),
        "strategy_validation": handle_strategy_validation,
    }
    if paper_execution_engine is None and disabled_job_names is not None:
        disabled_job_names.add("paper_execution")
    logger.info(
        "worker job handlers configured implemented=%s",
        ",".join(sorted(handlers)),
    )
    return handlers


def _decode(value: bytes | str) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _stream_payload(
    fields: Mapping[bytes | str, bytes | str],
) -> bytes | str:
    for key, value in fields.items():
        if _decode(key) == "payload":
            return value
    return ""
