from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Protocol

from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError
from stakes_runtime.database import PostgresConnectionPool
from stakes_runtime.errors import sanitize_details

from app.automation.cycles import (
    AutomationCycleCorrelationError,
    AutomationCycleStore,
    CycleStartResult,
)
from app.automation.execution import PaperExecutionEngine
from app.job_store import WorkerJobStore
from app.jobs import (
    WORKER_JOB_SCHEMA_VERSION,
    JobDisabledError,
    JobName,
    JobNotImplementedError,
    WorkerJobEnvelope,
    WorkerJobPayloadError,
    WorkerQueueClass,
    build_worker_job_envelope_for_failure,
    job_queue_class,
    parse_worker_job,
    queue_class_for_queue_name,
    stream_queue_name,
    worker_job_failure_details,
    worker_job_retry_payload,
)
from app.kill_switch import (
    KillSwitchActiveError,
    KillSwitchGuard,
    KillSwitchUnavailableError,
    evaluate_kill_switch_policy,
)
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


@dataclass(frozen=True)
class JobHandlerRegistration:
    handler: JobHandler
    supported_schema_versions: frozenset[int]
    # The handler sees ``attempts`` as the consumer's persisted count, which
    # runs ahead of the envelope after a crash-reclaimed delivery.
    receives_resolved_attempt: bool = False


@dataclass(frozen=True)
class WorkerQueueMetrics:
    queue_name: str
    queue_class: str
    depth: int | None
    pending: int | None
    oldest_job_age_seconds: float | None
    overloaded: bool


class _WorkerRateLimiter:
    def __init__(self, rate_per_minute: int | None) -> None:
        if rate_per_minute is not None and rate_per_minute <= 0:
            raise ValueError("Worker rate limit must be positive")
        self.rate_per_minute = rate_per_minute
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def wait(self, stop_event: threading.Event | None) -> bool:
        if self.rate_per_minute is None:
            return True
        window_seconds = 60.0
        while True:
            now = time.monotonic()
            with self._lock:
                while (
                    self._timestamps
                    and now - self._timestamps[0] >= window_seconds
                ):
                    self._timestamps.popleft()
                if len(self._timestamps) < self.rate_per_minute:
                    self._timestamps.append(now)
                    return True
                delay = max(0.01, window_seconds - (now - self._timestamps[0]))
            if stop_event is None:
                time.sleep(delay)
            elif stop_event.wait(delay):
                return False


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

    def xpending(self, name: str, groupname: str) -> object: ...

    def xinfo_groups(self, name: str) -> list[Mapping[bytes | str, object]]: ...

    def xrange(
        self,
        name: str,
        min: str = "-",
        max: str = "+",
        count: int | None = None,
    ) -> list[
        tuple[
            bytes | str,
            Mapping[bytes | str, bytes | str],
        ]
    ]: ...

    def xlen(self, name: str) -> int: ...

    def xtrim(
        self,
        name: str,
        maxlen: int | None = None,
        approximate: bool = True,
        minid: str | None = None,
    ) -> int: ...

    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> object: ...

    def set(
        self,
        name: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
    ) -> object: ...

    def get(self, name: str) -> bytes | str | None: ...

    def delete(self, *names: str) -> object: ...


class LeaseLostError(RuntimeError):
    retryable = True


class WorkerQueueClassMismatchError(RuntimeError):
    """A job was delivered to a worker process for another queue class."""

    retryable = False


class WorkerRetryBackpressureError(RuntimeError):
    """A failed job must wait for retry queue capacity."""

    retryable = True


class _LockLease:
    _RENEW_SCRIPT = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end"
    )

    def __init__(
        self,
        client: RedisQueueClient,
        lock_key: str,
        owner_token: str,
        ttl_seconds: int,
    ) -> None:
        self.client = client
        self.lock_key = lock_key
        self.owner_token = owner_token
        self.ttl_seconds = ttl_seconds
        self.lost = threading.Event()
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=self._renew_until_stopped,
            name="stakes-worker-lock-renewer",
            daemon=True,
        )
        self.thread.start()

    def ensure_held(self) -> None:
        if self.lost.is_set():
            raise LeaseLostError("Worker lock lease was lost")

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=1)

    def _renew_until_stopped(self) -> None:
        interval = max(0.05, self.ttl_seconds / 3)
        while not self.stop.wait(interval):
            try:
                renewed = self.client.eval(
                    self._RENEW_SCRIPT,
                    1,
                    self.lock_key,
                    self.owner_token,
                    str(self.ttl_seconds * 1000),
                )
            except Exception:
                self.lost.set()
                return
            if not renewed:
                self.lost.set()
                return


class RedisQueueConsumer:
    _MIGRATE_LEGACY_SCRIPT = (
        "local staged = redis.call('LINDEX', KEYS[2], 0) "
        "if not staged then "
        "staged = redis.call('LMOVE', KEYS[1], KEYS[2], 'LEFT', 'RIGHT') "
        "end "
        "if not staged then return 0 end "
        "redis.call('XADD', KEYS[3], '*', 'payload', staged) "
        "redis.call('LREM', KEYS[2], 1, staged) "
        "return 1"
    )

    def __init__(
        self,
        *,
        client: RedisQueueClient,
        queues: Sequence[str],
        handlers: Mapping[JobName, JobHandlerRegistration],
        poll_timeout_seconds: float,
        worker_id: str = "stakes-worker",
        max_attempts: int = 3,
        lock_ttl_seconds: int = 240,
        visibility_timeout_seconds: float = 300,
        consumer_group: str = "stakes-workers",
        legacy_queues: Sequence[str] = (),
        stream_maxlen: int = 10_000,
        job_store: WorkerJobStore | None = None,
        automation_cycle_store: AutomationCycleStore | None = None,
        database_pool: PostgresConnectionPool | None = None,
        kill_switch_guard: KillSwitchGuard | None = None,
        strategy_execution_guard: StrategyExecutionGuard | None = None,
        disabled_job_names: Collection[JobName] = (),
        dead_letter_queue: str = "stakes:stream:dead_letter",
        queue_class: WorkerQueueClass | str | None = None,
        rate_limit_per_minute: int | None = None,
        queue_backpressure_limit: int | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if not queues:
            raise ValueError("At least one queue is required")
        if any(
            not isinstance(handler, JobHandlerRegistration)
            for handler in handlers.values()
        ):
            raise TypeError(
                "Worker handlers must use explicit JobHandlerRegistration metadata"
            )
        self.client = client
        self.queues = list(queues)
        self.handlers = dict(handlers)
        self.poll_timeout_seconds = poll_timeout_seconds
        self.worker_id = worker_id
        self.max_attempts = max_attempts
        self.lock_ttl_seconds = lock_ttl_seconds
        self.visibility_timeout_seconds = visibility_timeout_seconds
        self.consumer_group = consumer_group
        self.legacy_queues = list(legacy_queues)
        self.stream_maxlen = stream_maxlen
        self.job_store = job_store
        self.automation_cycle_store = automation_cycle_store
        self.database_pool = database_pool
        self.kill_switch_guard = kill_switch_guard
        self.strategy_execution_guard = strategy_execution_guard
        self.disabled_job_names = frozenset(disabled_job_names)
        self.dead_letter_queue = dead_letter_queue
        self.queue_class = (
            WorkerQueueClass(queue_class) if queue_class is not None else None
        )
        self._rate_limiter = _WorkerRateLimiter(rate_limit_per_minute)
        self.queue_backpressure_limit = queue_backpressure_limit
        self.logger = logger or logging.getLogger(__name__)
        self._consumer_groups_ready = False
        self._consumer_groups_lock = threading.Lock()
        self._queue_order_lock = threading.Lock()
        self._queue_order_cursor = 0

    def poll_once(self, *, consumer_id: str | None = None) -> bool:
        self._ensure_consumer_groups()
        active_consumer_id = consumer_id or self.worker_id
        queue_order, legacy_order = self._ordered_queues()
        try:
            item = (
                self._claim_expired(active_consumer_id, queue_order)
                or self._read_legacy(active_consumer_id, legacy_order, queue_order)
                or self._read_new(active_consumer_id, queue_order)
            )
        except RedisTimeoutError:
            self.logger.warning(
                "redis stream poll timed out queues=%s poll_timeout_seconds=%s",
                ",".join(self.queues),
                self.poll_timeout_seconds,
            )
            return False
        if item is None:
            return False

        queue_name, message_id, raw_payload, reclaimed = item
        envelope: WorkerJobEnvelope | None = None
        lock_key: str | None = None
        lock_acquired = False
        release_lock = True
        acknowledge = False
        lock_lease: _LockLease | None = None
        worker_attempt_id = uuid.uuid4().hex
        cycle_claim_attempt: int | None = None
        failure_attempt: int | None = None
        attempt: int | None = None
        try:
            envelope = parse_worker_job(raw_payload)
            if self.queue_class is not None:
                expected_queue_class = job_queue_class(envelope.job_name)
                if expected_queue_class != self.queue_class:
                    failure_attempt, cycle_claim_attempt = self._start_failure(
                        envelope,
                        worker_attempt_id,
                    )
                    if failure_attempt is None:
                        self._reconcile_terminal_job(envelope)
                        acknowledge = True
                        return True
                    attempt = failure_attempt
                    raise WorkerQueueClassMismatchError(
                        f"Worker job {envelope.job_name} belongs to queue class "
                        f"{expected_queue_class.value}, not {self.queue_class.value}"
                    )
            if reclaimed and self._queue_is_at_backpressure_limit(
                queue_name,
                current_queue_name=queue_name,
            ):
                self.logger.warning(
                    "worker retry deferred by backpressure job_id=%s "
                    "job_name=%s queue=%s limit=%s",
                    envelope.job_id,
                    envelope.job_name,
                    queue_name,
                    self.queue_backpressure_limit,
                )
                return True
            registration = self.handlers.get(envelope.job_name)
            if registration is None:
                if (
                    self.job_store is not None
                    or self.automation_cycle_store is not None
                ):
                    failure_attempt, cycle_claim_attempt = self._start_failure(
                        envelope,
                        worker_attempt_id,
                    )
                    if failure_attempt is None:
                        self._reconcile_terminal_job(envelope)
                        acknowledge = True
                        return True
                    attempt = failure_attempt
                raise JobNotImplementedError(envelope.job_name)
            if envelope.schema_version not in registration.supported_schema_versions:
                raise WorkerJobPayloadError(
                    f"Worker job {envelope.job_name} does not support schema_version "
                    f"{envelope.schema_version}"
                )
            attempt = envelope.attempts + 1
            lock_key = self._lock_key(envelope)
            if not self._acquire_lock(
                lock_key,
                worker_attempt_id,
                takeover=reclaimed,
            ):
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
            lock_lease = _LockLease(
                self.client,
                lock_key,
                worker_attempt_id,
                self.lock_ttl_seconds,
            )

            cycle_started: CycleStartResult | None = None
            if self.job_store is not None:
                persisted_attempt, cycle_started = self._start_job_and_cycle(
                    envelope,
                    worker_attempt_id,
                    rollback_on_cycle_error=True,
                )
                if persisted_attempt is None:
                    self._reconcile_terminal_job(envelope)
                    self.logger.info(
                        "worker job skipped already_completed job_id=%s "
                        "job_name=%s queue=%s trace_id=%s request_key=%s",
                        envelope.job_id,
                        envelope.job_name,
                        queue_name,
                        envelope.trace_id,
                        envelope.idempotency_key,
                    )
                    acknowledge = True
                    return True
                attempt = persisted_attempt

            if self.automation_cycle_store is not None:
                if cycle_started is None:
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
            if lock_lease is not None:
                lock_lease.ensure_held()
            self._enforce_kill_switch(envelope)
            self._enforce_strategy_execution(envelope)
            result = registration.handler(
                replace(envelope, attempts=attempt - 1)
                if registration.receives_resolved_attempt
                else envelope
            )
            if lock_lease is not None:
                lock_lease.ensure_held()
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
                        if not self._acquire_lock(
                            lock_key,
                            worker_attempt_id,
                            takeover=reclaimed,
                        ):
                            return True
                        lock_acquired = True
                        lock_lease = _LockLease(
                            self.client,
                            lock_key,
                            worker_attempt_id,
                            self.lock_ttl_seconds,
                        )
                    failure_attempt, cycle_claim_attempt = self._start_failure(
                        failure_envelope,
                        worker_attempt_id,
                    )
                    if failure_attempt is None:
                        acknowledge = True
                        return True
                else:
                    lock_key = self._raw_payload_lock_key(queue_name, raw_payload)
                    if not self._acquire_lock(
                        lock_key,
                        worker_attempt_id,
                        takeover=reclaimed,
                    ):
                        return True
                    lock_acquired = True
                    lock_lease = _LockLease(
                        self.client,
                        lock_key,
                        worker_attempt_id,
                        self.lock_ttl_seconds,
                    )
            try:
                acknowledge, release_lock = self._retry_or_dead_letter(
                    queue_name,
                    raw_payload,
                    error,
                    envelope=failure_envelope,
                    worker_id=worker_attempt_id,
                    cycle_claim_attempt=cycle_claim_attempt,
                    attempt=(
                        failure_attempt
                        if failure_attempt is not None
                        else (attempt if failure_envelope is not None else None)
                    ),
                )
            except Exception:
                self.logger.exception(
                    "worker job failure handling failed queue=%s error_type=%s",
                    queue_name,
                    error.__class__.__name__,
                )
                raise
        finally:
            try:
                if acknowledge and message_id is not None:
                    self.client.xack(queue_name, self.consumer_group, message_id)
                    try:
                        self._trim_stream(queue_name)
                    except Exception:
                        self.logger.exception(
                            "worker stream trim failed queue=%s message_id=%s",
                            queue_name,
                            message_id,
                        )
            finally:
                try:
                    if lock_lease is not None:
                        lock_lease.close()
                finally:
                    if lock_acquired and lock_key is not None and release_lock:
                        self._release_lock(lock_key, worker_attempt_id)
        return True

    def _start_failure(
        self,
        envelope: WorkerJobEnvelope,
        worker_id: str,
    ) -> tuple[int | None, int | None]:
        persisted_attempt, cycle_started = self._start_job_and_cycle(
            envelope,
            worker_id,
        )
        if self.job_store is not None and persisted_attempt is None:
            return None, None
        if self.automation_cycle_store is None:
            return persisted_attempt or envelope.attempts + 1, None
        if isinstance(cycle_started, int) and not isinstance(
            cycle_started,
            bool,
        ):
            return persisted_attempt or envelope.attempts + 1, cycle_started
        return persisted_attempt or envelope.attempts + 1, None

    def _reconcile_terminal_job(self, envelope: WorkerJobEnvelope) -> None:
        terminal_reader = getattr(self.job_store, "terminal", None)
        terminal_state = (
            terminal_reader(envelope) if terminal_reader is not None else None
        )
        reconcile = getattr(
            self.automation_cycle_store,
            "reconcile_terminal",
            None,
        )
        if terminal_state is not None and reconcile is not None:
            terminal_status, terminal_result = terminal_state
            reconcile(envelope, terminal_status, terminal_result)

    def _start_job_and_cycle(
        self,
        envelope: WorkerJobEnvelope,
        worker_id: str,
        *,
        rollback_on_cycle_error: bool = False,
    ) -> tuple[int | None, CycleStartResult | None]:
        if self.job_store is None:
            return (
                None,
                self.automation_cycle_store.start(envelope)
                if self.automation_cycle_store is not None
                else None,
            )
        if not self._can_share_start_transaction():
            persisted_attempt = self.job_store.start(envelope, worker_id)
            if persisted_attempt is None:
                return None, None
            cycle_started = (
                self.automation_cycle_store.start(envelope)
                if self.automation_cycle_store is not None
                else None
            )
            return persisted_attempt, cycle_started

        with self.database_pool.unit_of_work() as unit_of_work:
            persisted_attempt = self.job_store.start(
                envelope,
                worker_id,
                connection=unit_of_work.connection,
            )
            if persisted_attempt is None:
                return None, None
            cycle_started = self.automation_cycle_store.start(
                envelope,
                connection=unit_of_work.connection,
            )
            if rollback_on_cycle_error and cycle_started == "missing":
                raise AutomationCycleCorrelationError()
            return persisted_attempt, cycle_started

    def _can_share_start_transaction(self) -> bool:
        return bool(
            self.database_pool is not None
            and self.automation_cycle_store is not None
            and getattr(self.job_store, "pool", None) is self.database_pool
            and getattr(self.automation_cycle_store, "pool", None)
            is self.database_pool
        )

    def run_forever(
        self,
        *,
        idle_sleep_seconds: float,
        max_jobs: int | None = None,
        concurrency: int = 1,
        stop_event: threading.Event | None = None,
    ) -> None:
        if concurrency <= 0:
            raise ValueError("Worker concurrency must be positive")
        if max_jobs is not None and concurrency != 1:
            raise ValueError("max_jobs is only supported with one worker slot")
        if concurrency == 1:
            self._run_polling_slot(
                idle_sleep_seconds=idle_sleep_seconds,
                max_jobs=max_jobs,
                stop_event=stop_event,
                consumer_id=self.worker_id,
            )
            return

        with ThreadPoolExecutor(
            max_workers=concurrency,
            thread_name_prefix=f"{self.worker_id}-slot",
        ) as executor:
            futures = [
                executor.submit(
                    self._run_polling_slot,
                    idle_sleep_seconds=idle_sleep_seconds,
                    max_jobs=None,
                    stop_event=stop_event,
                    consumer_id=f"{self.worker_id}-{slot_index}",
                )
                for slot_index in range(concurrency)
            ]
            for future in futures:
                future.result()

    def _run_polling_slot(
        self,
        *,
        idle_sleep_seconds: float,
        max_jobs: int | None,
        stop_event: threading.Event | None,
        consumer_id: str,
    ) -> None:
        processed = 0
        while max_jobs is None or processed < max_jobs:
            if stop_event is not None and stop_event.is_set():
                return
            if not self._rate_limiter.wait(stop_event):
                return
            did_work = self.poll_once(consumer_id=consumer_id)
            if did_work:
                processed += 1
                continue
            if idle_sleep_seconds <= 0:
                continue
            if stop_event is None:
                time.sleep(idle_sleep_seconds)
            elif stop_event.wait(idle_sleep_seconds):
                return

    def collect_queue_metrics(
        self,
        *,
        now: datetime | None = None,
    ) -> list[WorkerQueueMetrics]:
        observed_at = (now or datetime.now(UTC)).astimezone(UTC)
        metrics: list[WorkerQueueMetrics] = []
        for queue_name in self.queues:
            depth: int | None = None
            pending: int | None = None
            oldest_job_age_seconds: float | None = None
            try:
                depth = int(self.client.xlen(queue_name))
            except Exception:
                self.logger.exception(
                    "worker queue depth metric failed queue=%s",
                    queue_name,
                )
            try:
                pending = _pending_count(
                    self.client.xpending(queue_name, self.consumer_group)
                )
            except Exception:
                self.logger.exception(
                    "worker queue pending metric failed queue=%s",
                    queue_name,
                )
            try:
                entries = self.client.xrange(queue_name, count=1)
                if entries:
                    oldest_job_age_seconds = _stream_entry_age_seconds(
                        _decode(entries[0][0]),
                        observed_at,
                    )
            except Exception:
                self.logger.exception(
                    "worker queue age metric failed queue=%s",
                    queue_name,
                )
            overloaded = bool(
                self.queue_backpressure_limit is not None
                and depth is not None
                and depth >= self.queue_backpressure_limit
            )
            queue_class = self.queue_class or queue_class_for_queue_name(queue_name)
            metrics.append(
                WorkerQueueMetrics(
                    queue_name=queue_name,
                    queue_class=(
                        queue_class.value if queue_class is not None else "unknown"
                    ),
                    depth=depth,
                    pending=pending,
                    oldest_job_age_seconds=oldest_job_age_seconds,
                    overloaded=overloaded,
                )
            )
        return metrics

    def log_queue_metrics(
        self,
        *,
        now: datetime | None = None,
    ) -> list[WorkerQueueMetrics]:
        metrics = self.collect_queue_metrics(now=now)
        for metric in metrics:
            self.logger.info(
                "worker_queue_metrics queue=%s queue_class=%s depth=%s "
                "pending=%s oldest_job_age_seconds=%s overloaded=%s",
                metric.queue_name,
                metric.queue_class,
                metric.depth,
                metric.pending,
                metric.oldest_job_age_seconds,
                metric.overloaded,
            )
        return metrics

    def _dead_letter(
        self,
        queue_name: str,
        raw_payload: bytes | str,
        error: Exception,
    ) -> bool:
        payload = {
            "queue_name": queue_name,
            "raw_payload": _redacted_raw_payload(raw_payload),
            "failed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        payload.update(
            worker_job_failure_details(error, retry_scheduled=False)
        )
        dedupe_key = "stakes:dead-letter:" + hashlib.sha256(
            (queue_name + "\0" + payload["raw_payload"] + "\0" + payload["error_code"])
            .encode("utf-8")
        ).hexdigest()
        if not self.client.set(
            dedupe_key,
            "pending",
            ex=max(1, int(self.visibility_timeout_seconds * 2)),
            nx=True,
        ):
            return _decode(self.client.get(dedupe_key)) == "published"
        try:
            self.client.xadd(
                self.dead_letter_queue,
                {
                    "queue_name": queue_name,
                    "payload": json.dumps(payload, sort_keys=True),
                },
                maxlen=self.stream_maxlen,
                approximate=True,
            )
            self.logger.info(
                "worker dead letter written queue=%s dead_letter_queue=%s "
                "error_type=%s",
                queue_name,
                self.dead_letter_queue,
                error.__class__.__name__,
            )
            self.client.set(
                dedupe_key,
                "published",
                ex=max(1, int(self.visibility_timeout_seconds * 2)),
            )
            return True
        except Exception:
            self.client.delete(dedupe_key)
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
        attempt: int | None = None,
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

        attempts = attempt or envelope.attempts + 1
        final = (
            isinstance(error, KillSwitchActiveError)
            or isinstance(error, StrategyExecutionBlockedError)
            or isinstance(error, VerifiedTradeCallPayloadError)
            or getattr(error, "retryable", True) is False
            or attempts >= self.max_attempts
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
            if not self._dead_letter(queue_name, raw_payload, error):
                return False, True
            if self.job_store is not None:
                self.job_store.fail(
                    envelope,
                    error,
                    worker_id=worker_id,
                    attempts=attempts,
                    final=True,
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
                    final=True,
                )
            return True, True

        retry_payload = worker_job_retry_payload(raw_payload, attempts)
        retry_queue = (
            stream_queue_name(queue_name)
            if queue_name in self.legacy_queues
            else queue_name
        )
        if (
            self.queue_backpressure_limit is not None
            and self._queue_is_at_backpressure_limit(
                retry_queue,
                current_queue_name=queue_name,
            )
        ):
            backpressure_error = WorkerRetryBackpressureError(
                f"Queue {retry_queue} reached its backpressure limit"
            )
            if self.job_store is not None:
                self.job_store.fail(
                    envelope,
                    backpressure_error,
                    worker_id=worker_id,
                    attempts=attempts,
                    final=False,
                )
            if (
                self.automation_cycle_store is not None
                and cycle_claim_attempt is not None
            ):
                self.automation_cycle_store.fail(
                    envelope,
                    backpressure_error,
                    claim_attempt=cycle_claim_attempt,
                    attempts=attempts,
                    final=False,
                )
            self.logger.warning(
                "worker retry deferred by backpressure job_id=%s job_name=%s "
                "queue=%s limit=%s",
                envelope.job_id,
                envelope.job_name,
                retry_queue,
                self.queue_backpressure_limit,
            )
            return False, True
        self.client.xadd(
            retry_queue,
            {"payload": retry_payload},
            maxlen=self.stream_maxlen,
            approximate=True,
        )
        if self.job_store is not None:
            self.job_store.fail(
                envelope,
                error,
                worker_id=worker_id,
                attempts=attempts,
                final=False,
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
                final=False,
            )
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
        with self._consumer_groups_lock:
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

    def _ordered_queues(self) -> tuple[list[str], list[str]]:
        with self._queue_order_lock:
            offset = self._queue_order_cursor
            self._queue_order_cursor += 1

        def rotate(queues: Sequence[str]) -> list[str]:
            if not queues:
                return []
            start = offset % len(queues)
            return [*queues[start:], *queues[:start]]

        return rotate(self.queues), rotate(self.legacy_queues)

    def _queue_is_at_backpressure_limit(
        self,
        queue_name: str,
        *,
        current_queue_name: str | None = None,
    ) -> bool:
        if self.queue_backpressure_limit is None:
            return False
        depth = int(self.client.xlen(queue_name))
        if (
            current_queue_name is not None
            and stream_queue_name(current_queue_name) == queue_name
        ):
            # The current pending entry is replaced by the retry entry.
            depth -= 1
        return depth >= self.queue_backpressure_limit

    def _claim_expired(
        self,
        consumer_id: str,
        queues: Sequence[str],
    ) -> tuple[str, str | None, bytes | str, bool] | None:
        min_idle_time = max(1, int(self.visibility_timeout_seconds * 1000))
        for queue_name in queues:
            _next_id, messages, _deleted_ids = self.client.xautoclaim(
                queue_name,
                self.consumer_group,
                consumer_id,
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
                    True,
                )
        return None

    def _read_new(
        self,
        consumer_id: str,
        queues: Sequence[str],
    ) -> tuple[str, str | None, bytes | str, bool] | None:
        response = self.client.xreadgroup(
            self.consumer_group,
            consumer_id,
            {queue_name: ">" for queue_name in queues},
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
            False,
        )

    def _read_legacy(
        self,
        consumer_id: str,
        legacy_queues: Sequence[str],
        stream_queues: Sequence[str],
    ) -> tuple[str, str | None, bytes | str, bool] | None:
        for queue_name in legacy_queues:
            migrated = self.client.eval(
                self._MIGRATE_LEGACY_SCRIPT,
                3,
                queue_name,
                f"{queue_name}:processing",
                stream_queue_name(queue_name),
            )
            if migrated:
                return self._read_new(consumer_id, stream_queues)
        return None

    def _lock_key(self, envelope: WorkerJobEnvelope) -> str:
        return (
            f"stakes:lock:{envelope.platform_account_id}:"
            f"{envelope.idempotency_key}"
        )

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

    def _acquire_lock(
        self,
        lock_key: str,
        owner_token: str,
        *,
        takeover: bool = False,
    ) -> bool:
        if takeover:
            return bool(
                self.client.set(
                    lock_key,
                    owner_token,
                    ex=self.lock_ttl_seconds,
                    nx=True,
                )
            )
        return bool(
            self.client.set(
                lock_key,
                owner_token,
                ex=self.lock_ttl_seconds,
                nx=True,
            )
        )

    def _release_lock(self, lock_key: str, owner_token: str) -> None:
        self.client.eval(
            "if redis.call('get', KEYS[1]) == ARGV[1] then "
            "return redis.call('del', KEYS[1]) else return 0 end",
            1,
            lock_key,
            owner_token,
        )

    def _trim_stream(self, queue_name: str) -> None:
        minimum = _safe_stream_trim_boundary(
            self.client,
            queue_name,
            self.consumer_group,
        )
        if minimum is not None:
            self.client.xtrim(
                queue_name,
                minid=minimum,
                approximate=True,
            )

    def _enforce_kill_switch(self, envelope: WorkerJobEnvelope) -> None:
        if envelope.job_name != "paper_execution" or self.kill_switch_guard is None:
            return
        try:
            kill_switch = self.kill_switch_guard.read_state(
                envelope.platform_account_id
            )
        except KillSwitchUnavailableError as error:
            decision = evaluate_kill_switch_policy(
                "unknown",
                envelope.platform_account_id,
                audit_context={"kill_switch_error": str(error)},
            )
            error.policy_decision = decision
            raise StrategyExecutionBlockedError(
                decision.reason_code,
                policy_decision=decision,
            ) from error
        decision = evaluate_kill_switch_policy(
            kill_switch,
            envelope.platform_account_id,
        )
        if not decision.allowed:
            raise StrategyExecutionBlockedError(
                decision.reason_code,
                policy_decision=decision,
            )
        envelope.payload["kill_switch"] = kill_switch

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
    notification_delivery_handler: JobHandler | None = None,
    notification_fanout_handler: JobHandler | None = None,
    contact_import_handler: JobHandler | None = None,
    data_ingestion_handler: JobHandler | None = None,
    holdings_review_handler: JobHandler | None = None,
    verified_trade_call_handler: JobHandler | None = None,
    market_scan_handler: JobHandler | None = None,
    plan_outcomes_handler: JobHandler | None = None,
    ai_generation_handler: JobHandler | None = None,
    pre_open_check_handler: JobHandler | None = None,
) -> dict[JobName, JobHandlerRegistration]:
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

        result = (
            verified_trade_call_handler(envelope)
            if verified_trade_call_handler is not None
            else build_verified_trade_call_job_result(envelope)
        )
        if result is None:
            return None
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

    handlers: dict[JobName, JobHandlerRegistration] = {
        "paper_execution": (
            JobHandlerRegistration(
                handler=(
                    paper_execution_engine.execute
                    if paper_execution_engine is not None
                    else handle_disabled_paper_execution
                ),
                supported_schema_versions=frozenset({WORKER_JOB_SCHEMA_VERSION}),
            )
        ),
        "strategy_validation": JobHandlerRegistration(
            handler=handle_strategy_validation,
            supported_schema_versions=frozenset({WORKER_JOB_SCHEMA_VERSION}),
            receives_resolved_attempt=True,
        ),
    }
    if paper_execution_engine is None and disabled_job_names is not None:
        disabled_job_names.add("paper_execution")
    for job_name, handler in (
        ("notification", notification_delivery_handler),
        ("notification_fanout", notification_fanout_handler),
        ("contact_import", contact_import_handler),
        ("data_ingestion", data_ingestion_handler),
        ("holdings_review", holdings_review_handler),
        ("market_scan", market_scan_handler),
        ("plan_outcomes", plan_outcomes_handler),
        ("pre_open_check", pre_open_check_handler),
    ):
        if handler is not None:
            handlers[job_name] = JobHandlerRegistration(
                handler=handler,
                supported_schema_versions=frozenset({WORKER_JOB_SCHEMA_VERSION}),
            )
    if ai_generation_handler is not None:
        handlers["ai_generation"] = JobHandlerRegistration(
            handler=ai_generation_handler,
            supported_schema_versions=frozenset({WORKER_JOB_SCHEMA_VERSION}),
            receives_resolved_attempt=True,
        )
    logger.info(
        "worker job handlers configured implemented=%s",
        ",".join(sorted(handlers)),
    )
    return handlers


def _decode(value: bytes | str | None) -> str | None:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _redacted_raw_payload(raw_payload: bytes | str) -> str:
    decoded = _decode(raw_payload) or ""
    try:
        parsed = json.loads(decoded)
    except json.JSONDecodeError:
        sanitized = sanitize_details(decoded)
        return sanitized if isinstance(sanitized, str) else str(sanitized)
    return json.dumps(sanitize_details(parsed), sort_keys=True)


def _stream_payload(
    fields: Mapping[bytes | str, bytes | str],
) -> bytes | str:
    for key, value in fields.items():
        if _decode(key) == "payload":
            return value
    return ""


def _safe_stream_trim_boundary(
    client: RedisQueueClient,
    queue_name: str,
    consumer_group: str,
) -> str | None:
    """Return a MINID that preserves pending and undispatched entries."""

    try:
        groups = client.xinfo_groups(queue_name)
        group = next(
            (
                group
                for group in groups
                if _text_value(_mapping_value(group, "name")) == consumer_group
            ),
            None,
        )
        if group is None:
            return None
        last_delivered = _mapping_value(group, "last-delivered-id")
        if last_delivered is None:
            return None
        boundaries = [_text_value(last_delivered)]
        pending = client.xpending(queue_name, consumer_group)
        if isinstance(pending, Mapping):
            pending_min = pending.get("min") or pending.get(b"min")
            if pending_min:
                boundaries.append(_text_value(pending_min))
        return min(boundaries, key=_stream_id_key)
    except Exception:
        # Retention is best effort. Inspection errors must not affect an ack.
        return None


def _mapping_value(
    mapping: Mapping[bytes | str, object],
    key: str,
) -> object | None:
    return mapping.get(key) or mapping.get(key.encode())


def _text_value(value: object | None) -> str:
    if isinstance(value, bytes):
        return value.decode()
    if isinstance(value, str):
        return value
    raise ValueError("Redis response value is not text")


def _stream_id_key(message_id: str) -> tuple[int, int]:
    major, separator, minor = message_id.partition("-")
    if not separator:
        raise ValueError(f"Invalid Redis stream ID: {message_id}")
    return int(major), int(minor)


def _pending_count(pending: object) -> int | None:
    if isinstance(pending, int):
        return pending
    if not isinstance(pending, Mapping):
        return None
    value = pending.get("pending")
    if value is None:
        value = pending.get(b"pending")
    return int(value) if value is not None else None


def _stream_entry_age_seconds(message_id: str | None, now: datetime) -> float | None:
    if not message_id:
        return None
    try:
        timestamp_ms = int(message_id.partition("-")[0])
    except (TypeError, ValueError):
        return None
    created_at = datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)
    return max(0.0, (now - created_at).total_seconds())
