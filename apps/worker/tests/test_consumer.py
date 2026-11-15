import json
import logging
import threading
import unittest
from datetime import UTC, datetime

from app.automation.cycles import (
    AutomationCycleCorrelationError,
    MemoryAutomationCycleStore,
)
from app.consumer import (
    JobHandlerRegistration,
    default_job_handlers,
)
from app.consumer import (
    RedisQueueConsumer as ProductionRedisQueueConsumer,
)
from app.job_store import MemoryWorkerJobStore, WorkerJobRecord
from app.jobs import (
    SUPPORTED_JOB_NAMES,
    WorkerJobEnvelope,
    WorkerQueueClass,
    parse_worker_job,
)
from app.kill_switch import KillSwitchActiveError
from app.strategy_execution_guard import StrategyExecutionBlockedError
from redis.exceptions import TimeoutError as RedisTimeoutError
from stakes_runtime.database import DatabasePoolSettings, PostgresConnectionPool


class RedisQueueConsumer(ProductionRedisQueueConsumer):
    """Adapt concise test callables to the production registration contract."""

    def __init__(self, *, handlers, **kwargs):
        registered_handlers = {
            job_name: handler
            if isinstance(handler, JobHandlerRegistration)
            else JobHandlerRegistration(
                handler=handler,
                supported_schema_versions=frozenset({1}),
            )
            for job_name, handler in handlers.items()
        }
        super().__init__(handlers=registered_handlers, **kwargs)


class RedisQueueConsumerTests(unittest.TestCase):
    def test_queue_metrics_report_depth_age_and_class(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:stream:notification",
                    json.dumps(_job_payload("notification")),
                )
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:notification"],
            handlers={},
            poll_timeout_seconds=1,
            queue_class=WorkerQueueClass.NOTIFICATIONS,
            queue_backpressure_limit=1,
            logger=test_logger(),
        )

        metrics = consumer.collect_queue_metrics(
            now=datetime.fromtimestamp(2, tz=UTC)
        )

        self.assertEqual(
            metrics[0].queue_name,
            "stakes:stream:notification",
        )
        self.assertEqual(metrics[0].queue_class, "notifications")
        self.assertEqual(metrics[0].depth, 1)
        self.assertEqual(metrics[0].pending, 0)
        self.assertAlmostEqual(metrics[0].oldest_job_age_seconds or 0, 1.999, places=3)
        self.assertTrue(metrics[0].overloaded)

    def test_queue_class_capacity_can_be_polled_concurrently(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:stream:notification",
                    json.dumps(_job_payload("notification", request_key="one")),
                ),
                (
                    "stakes:stream:notification",
                    json.dumps(_job_payload("notification", request_key="two")),
                ),
            ]
        )
        handled: list[str] = []
        stop_event = threading.Event()

        def handle_notification(envelope: WorkerJobEnvelope) -> None:
            handled.append(envelope.idempotency_key)
            if len(handled) >= 2:
                stop_event.set()

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:notification"],
            handlers={"notification": handle_notification},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        consumer.run_forever(
            idle_sleep_seconds=0,
            concurrency=2,
            stop_event=stop_event,
        )

        self.assertCountEqual(handled, ["one", "two"])

    def test_queue_class_mismatch_is_dead_lettered_without_dispatch(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:stream:paper_execution",
                    json.dumps(_job_payload("paper_execution")),
                )
            ]
        )
        handled: list[str] = []
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:paper_execution"],
            handlers={
                "paper_execution": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            queue_class=WorkerQueueClass.COMPUTE,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, [])
        self.assertEqual(len(client.dead_letters), 1)
        dead_letter = json.loads(client.dead_letters[0][1])
        self.assertEqual(
            dead_letter["error_type"],
            "WorkerQueueClassMismatchError",
        )
        self.assertEqual(client.items, [])

    def test_retry_waits_for_capacity_and_keeps_the_message_pending(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:stream:backtest",
                    json.dumps(_job_payload("backtest")),
                ),
                (
                    "stakes:stream:backtest",
                    json.dumps(_job_payload("backtest", request_key="other")),
                ),
            ]
        )

        def fail(_envelope: WorkerJobEnvelope) -> None:
            raise RuntimeError("handler failed")

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            handlers={"backtest": fail},
            poll_timeout_seconds=1,
            queue_backpressure_limit=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(len(client.items), 1)
        self.assertEqual(
            json.loads(client.items[0][1])["request_key"],
            "other",
        )
        self.assertEqual(len(client.pending), 1)
        self.assertEqual(client.dead_letters, [])

    def test_backpressure_redelivery_does_not_consume_retry_attempts(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:stream:backtest",
                    json.dumps(_job_payload("backtest", request_key="retry")),
                ),
                (
                    "stakes:stream:backtest",
                    json.dumps(_job_payload("backtest", request_key="other")),
                ),
            ]
        )
        store = MemoryWorkerJobStore()

        def fail(_envelope: WorkerJobEnvelope) -> None:
            raise RuntimeError("handler failed")

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            handlers={"backtest": fail},
            poll_timeout_seconds=1,
            queue_backpressure_limit=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(store.records["retry"].attempts, 1)

        client.expired_pending_ids.add("1-0")
        self.assertTrue(consumer.poll_once())

        self.assertEqual(store.records["retry"].attempts, 1)
        self.assertEqual(store.records["retry"].status, "queued")

    def test_reclaimed_retry_with_only_current_entry_can_dispatch(self) -> None:
        client = FakeRedisClient([])
        client.pending["1-0"] = (
            "stakes:stream:backtest",
            json.dumps(_job_payload("backtest")),
        )
        client.expired_pending_ids.add("1-0")
        handled: list[str] = []
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            handlers={"backtest": lambda envelope: handled.append(envelope.job_id)},
            poll_timeout_seconds=1,
            queue_backpressure_limit=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, ["job-backtest"])
        self.assertEqual(client.pending, {})

    def test_polling_rotates_queue_order_for_fair_scheduling(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:stream:backtest",
                    json.dumps(_job_payload("backtest")),
                ),
                (
                    "stakes:stream:optimization",
                    json.dumps(_job_payload("optimization")),
                ),
            ]
        )
        handled: list[str] = []
        consumer = RedisQueueConsumer(
            client=client,
            queues=[
                "stakes:stream:backtest",
                "stakes:stream:optimization",
            ],
            handlers={
                "backtest": lambda _envelope: handled.append("backtest"),
                "optimization": lambda _envelope: handled.append("optimization"),
            },
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, ["backtest", "optimization"])

    def test_plain_handler_registration_is_rejected(self) -> None:
        with self.assertRaisesRegex(TypeError, "explicit JobHandlerRegistration"):
            ProductionRedisQueueConsumer(
                client=FakeRedisClient([]),
                queues=["stakes:backtest"],
                handlers={"backtest": lambda _envelope: None},
                poll_timeout_seconds=1,
                logger=test_logger(),
            )

    def test_unregistered_job_is_rejected_before_lock_acquisition(self) -> None:
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload("backtest")))]
        )
        consumer = ProductionRedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertFalse(
            any(key.startswith("stakes:lock:") for key in client.locks)
        )
        self.assertEqual(
            json.loads(client.dead_letters[0][1])["error_code"],
            "JOB_NOT_IMPLEMENTED",
        )

    def test_handler_schema_versions_are_checked_before_dispatch(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps({
                **_job_payload("backtest"),
                "schema_version": 2,
            }))]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={
                "backtest": JobHandlerRegistration(
                    handler=lambda envelope: handled.append(envelope.job_id),
                    supported_schema_versions=frozenset({1}),
                )
            },
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(handled, [])
        self.assertEqual(
            json.loads(client.dead_letters[0][1])["error_code"],
            "JOB_MALFORMED",
        )

    def test_poll_once_dispatches_job_to_handler(self) -> None:
        handled: list[WorkerJobEnvelope] = []
        client = FakeRedisClient(
            [
                (
                    b"stakes:backtest",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "backtest",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "symbol": "AAPL",
                                "strategy_version_id": "version-1",
                            },
                        }
                    ).encode(),
                )
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        did_work = consumer.poll_once()

        self.assertTrue(did_work)
        self.assertEqual(len(handled), 1)
        self.assertEqual(handled[0].job_id, "job-1")
        self.assertEqual(
            handled[0].payload,
            {"symbol": "AAPL", "strategy_version_id": "version-1"},
        )
        self.assertEqual(client.dead_letters, [])

    def test_legacy_list_is_drained_into_the_stream_cutover(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload("backtest")))]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            legacy_queues=["stakes:backtest"],
            handlers={
                "backtest": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(handled, ["job-backtest"])
        self.assertEqual(client.items, [])
        self.assertEqual(client.acknowledged_ids, ["1-0"])

    def test_legacy_list_cutover_preserves_fifo_order(self) -> None:
        first = _job_payload("backtest")
        first["id"] = "job-first"
        second = _job_payload("backtest")
        second["id"] = "job-second"
        handled: list[str] = []
        client = FakeRedisClient(
            [
                ("stakes:backtest", json.dumps(first)),
                ("stakes:backtest", json.dumps(second)),
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            legacy_queues=["stakes:backtest"],
            handlers={
                "backtest": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, ["job-first", "job-second"])

    def test_legacy_list_is_reclaimed_after_handler_crash(self) -> None:
        payload = json.dumps(_job_payload("backtest"))
        client = FakeRedisClient([("stakes:backtest", payload)])
        first = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            legacy_queues=["stakes:backtest"],
            handlers={
                "backtest": lambda _envelope: (_ for _ in ()).throw(
                    KeyboardInterrupt()
                )
            },
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        with self.assertRaises(KeyboardInterrupt):
            first.poll_once()

        client.expire_pending()
        handled: list[WorkerJobEnvelope] = []
        second = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            legacy_queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(second.poll_once())
        self.assertEqual([job.job_id for job in handled], ["job-backtest"])
        self.assertEqual(client.items, [])

    def test_stream_trim_preserves_undispatched_entries(self) -> None:
        client = FakeRedisClient([])
        client.group_last_delivered[
            ("stakes:stream:backtest", "stakes-workers")
        ] = "10-0"
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:stream:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            stream_maxlen=1,
            logger=test_logger(),
        )

        consumer._trim_stream("stakes:stream:backtest")

        self.assertEqual(
            client.trimmed_streams,
            [("stakes:stream:backtest", None, "10-0")],
        )

    def test_successful_job_logs_lifecycle(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:backtest",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "backtest",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {"strategy_version_id": "version-1"},
                        }
                    ),
                )
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda _envelope: None},
            poll_timeout_seconds=1,
            logger=enabled_test_logger(),
        )

        with self.assertLogs("worker-consumer-log-tests", level="INFO") as captured:
            self.assertTrue(consumer.poll_once())

        log_output = "\n".join(captured.output)
        self.assertIn("worker job started", log_output)
        self.assertIn("worker job succeeded", log_output)
        self.assertIn("job_id=job-1", log_output)
        self.assertIn("job_name=backtest", log_output)
        self.assertIn("trace_id=trace-id", log_output)

    def test_missing_handler_fails_closed_and_persists_reason(self) -> None:
        job_store = MemoryWorkerJobStore()
        cycle_store = MemoryAutomationCycleStore()
        cycle_store.seed(
            "cycle-1",
            platform_account_id="platform-account-id",
            status="queued",
            attempt=0,
        )
        payload = _job_payload(
            "backtest",
            request_key="request-key",
            payload={"automation_cycle_id": "cycle-1"},
        )
        client = FakeRedisClient([("stakes:backtest", json.dumps(payload))])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            max_attempts=3,
            job_store=job_store,
            automation_cycle_store=cycle_store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(job_store.records["request-key"].status, "failed")
        self.assertEqual(
            job_store.records["request-key"].result["error_code"],
            "JOB_NOT_IMPLEMENTED",
        )
        self.assertEqual(
            cycle_store.cycles["cycle-1"]["status"],
            "failed",
        )
        self.assertEqual(
            cycle_store.cycles["cycle-1"]["result"]["error_code"],
            "JOB_NOT_IMPLEMENTED",
        )
        self.assertEqual(client.items, [])
        self.assertEqual(
            json.loads(client.dead_letters[0][1])["error_code"],
            "JOB_NOT_IMPLEMENTED",
        )

    def test_default_handlers_fail_closed_for_each_unimplemented_job(self) -> None:
        handlers = default_job_handlers(test_logger())
        self.assertEqual(
            set(handlers),
            {"paper_execution", "strategy_validation"},
        )

        for job_name in sorted(SUPPORTED_JOB_NAMES - set(handlers)):
            with self.subTest(job_name=job_name):
                store = MemoryWorkerJobStore()
                client = FakeRedisClient(
                    [(f"stakes:{job_name}", json.dumps(_job_payload(job_name)))]
                )
                consumer = RedisQueueConsumer(
                    client=client,
                    queues=[f"stakes:{job_name}"],
                    handlers=handlers,
                    poll_timeout_seconds=1,
                    max_attempts=3,
                    job_store=store,
                    logger=test_logger(),
                )

                self.assertTrue(consumer.poll_once())
                record = store.records[f"job-{job_name}"]
                self.assertEqual(record.status, "failed")
                self.assertEqual(
                    record.result["error_code"],
                    "JOB_NOT_IMPLEMENTED",
                )
                self.assertEqual(client.items, [])

    def test_default_paper_execution_without_engine_is_disabled(self) -> None:
        disabled_job_names: set[str] = set()
        store = MemoryWorkerJobStore()
        client = FakeRedisClient(
            [("stakes:paper_execution", json.dumps(_job_payload("paper_execution")))]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:paper_execution"],
            handlers=default_job_handlers(
                test_logger(),
                disabled_job_names=disabled_job_names,
            ),
            poll_timeout_seconds=1,
            max_attempts=3,
            job_store=store,
            disabled_job_names=disabled_job_names,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        result = store.records["job-paper_execution"].result
        self.assertEqual(result["error_code"], "JOB_DISABLED")
        self.assertEqual(result["failure_category"], "disabled")
        self.assertEqual(client.items, [])

    def test_invalid_utf8_payload_is_dead_lettered_as_malformed(self) -> None:
        client = FakeRedisClient([("stakes:backtest", b"\xff")])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda _envelope: None},
            poll_timeout_seconds=1,
            job_store=MemoryWorkerJobStore(),
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        dead_letter = json.loads(client.dead_letters[0][1])
        self.assertEqual(dead_letter["error_code"], "JOB_MALFORMED")
        self.assertIn("�", dead_letter["raw_payload"])

    def test_invalid_typed_payload_is_persisted_and_not_dispatched(self) -> None:
        handled: list[str] = []
        payload = _job_payload("backtest")
        payload["payload"] = []
        store = MemoryWorkerJobStore()
        client = FakeRedisClient([("stakes:backtest", json.dumps(payload))])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda envelope: handled.append(envelope.job_id)},
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, [])
        self.assertEqual(store.records["job-backtest"].status, "failed")
        self.assertEqual(
            store.records["job-backtest"].result["error_code"],
            "JOB_MALFORMED",
        )
        self.assertEqual(
            json.loads(client.dead_letters[0][1])["error_code"],
            "JOB_MALFORMED",
        )

    def test_unknown_job_failure_is_persisted_with_cycle_correlation(self) -> None:
        payload = _job_payload(
            "unknown_job",
            request_key="unknown-request-key",
            payload={"automation_cycle_id": "unknown-cycle"},
        )
        store = MemoryWorkerJobStore()
        cycle_store = MemoryAutomationCycleStore()
        cycle_store.seed(
            "unknown-cycle",
            platform_account_id="platform-account-id",
            status="queued",
            attempt=0,
        )
        client = FakeRedisClient([("stakes:unknown_job", json.dumps(payload))])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:unknown_job"],
            handlers={},
            poll_timeout_seconds=1,
            job_store=store,
            automation_cycle_store=cycle_store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(store.records["unknown-request-key"].status, "failed")
        self.assertEqual(
            store.records["unknown-request-key"].result["error_code"],
            "JOB_UNKNOWN",
        )
        self.assertEqual(cycle_store.cycles["unknown-cycle"]["status"], "failed")
        self.assertEqual(
            cycle_store.cycles["unknown-cycle"]["result"]["error_code"],
            "JOB_UNKNOWN",
        )
        dead_letter = json.loads(client.dead_letters[0][1])
        self.assertNotIn("unknown_job", dead_letter["error"])

    def test_duplicate_terminal_failures_are_dead_lettered_once_without_store(
        self,
    ) -> None:
        payload = json.dumps(_job_payload("unknown_job"))
        client = FakeRedisClient(
            [
                ("stakes:unknown_job", payload),
                ("stakes:unknown_job", payload),
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:unknown_job"],
            handlers={},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())

        self.assertEqual(len(client.dead_letters), 1)

    def test_duplicate_malformed_failures_are_dead_lettered_once(self) -> None:
        client = FakeRedisClient(
            [("stakes:backtest", b"\xff"), ("stakes:backtest", b"\xff")]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())

        self.assertEqual(len(client.dead_letters), 1)

    def test_missing_job_account_does_not_match_another_account(self) -> None:
        handled: list[str] = []
        store = MemoryWorkerJobStore()
        store.records["request-key"] = WorkerJobRecord(
            request_key="request-key",
            status="running",
            attempts=1,
            job_id="job-1",
        )
        client = FakeRedisClient(
            [
                (
                    "stakes:backtest",
                    json.dumps(
                        _job_payload("backtest", request_key="request-key")
                    ),
                )
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda envelope: handled.append(envelope.job_id)},
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, [])
        self.assertEqual(store.records["request-key"].platform_account_id, "")

    def test_same_request_key_is_independent_per_account(self) -> None:
        store = MemoryWorkerJobStore()
        first = WorkerJobEnvelope(
            job_id="job-first",
            job_name="backtest",
            queue_name="stakes:backtest",
            platform_account_id="platform-account-one",
            requested_by_user_id="user-one",
            trace_id="trace-one",
            request_key="shared-request-key",
            payload={},
        )
        second = WorkerJobEnvelope(
            job_id="job-second",
            job_name="backtest",
            queue_name="stakes:backtest",
            platform_account_id="platform-account-two",
            requested_by_user_id="user-two",
            trace_id="trace-two",
            request_key="shared-request-key",
            payload={},
        )

        self.assertEqual(store.start(first, "worker-one"), 1)
        self.assertEqual(store.start(second, "worker-two"), 1)
        self.assertEqual(
            store.records[("platform-account-one", "shared-request-key")].job_id,
            "job-first",
        )
        self.assertEqual(
            store.records[("platform-account-two", "shared-request-key")].job_id,
            "job-second",
        )

    def test_cycle_only_terminal_failure_is_dead_lettered(self) -> None:
        payload = _job_payload(
            "backtest",
            payload={"automation_cycle_id": "terminal-cycle"},
        )
        payload["attempts"] = "invalid"
        cycle_store = MemoryAutomationCycleStore()
        cycle_store.seed(
            "terminal-cycle",
            platform_account_id="platform-account-id",
            status="failed",
        )
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(payload))]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            automation_cycle_store=cycle_store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(len(client.dead_letters), 1)
        self.assertEqual(
            json.loads(client.dead_letters[0][1])["error_code"],
            "JOB_MALFORMED",
        )

    def test_missing_cycle_correlation_fails_closed(self) -> None:
        handled: list[str] = []
        payload = _job_payload(
            "backtest",
            payload={"automation_cycle_id": "missing-cycle"},
        )
        store = MemoryWorkerJobStore()
        cycle_store = MemoryAutomationCycleStore()
        client = FakeRedisClient([("stakes:backtest", json.dumps(payload))])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={
                "backtest": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            job_store=store,
            automation_cycle_store=cycle_store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, [])
        self.assertEqual(store.records["job-backtest"].status, "failed")
        self.assertEqual(
            store.records["job-backtest"].result["error_code"],
            "AUTOMATION_CYCLE_CORRELATION",
        )
        self.assertEqual(len(client.dead_letters), 1)

    def test_missing_cycle_rolls_back_shared_start_transaction(self) -> None:
        class Connection:
            commits = 0
            rollbacks = 0

            def commit(self) -> None:
                self.commits += 1

            def rollback(self) -> None:
                self.rollbacks += 1

            def close(self) -> None:
                return None

        connection = Connection()
        pool = PostgresConnectionPool(
            "postgresql://db/stakes",
            DatabasePoolSettings(
                min_size=1,
                max_size=1,
                connection_retry_backoff_seconds=0,
            ),
            connect_factory=lambda _database_url, **_: connection,
        )
        pool.open()

        class JobStore:
            def __init__(self) -> None:
                self.pool = pool

            def start(
                self,
                _envelope: WorkerJobEnvelope,
                _worker_id: str,
                *,
                connection: object,
            ) -> int:
                return 1

        class CycleStore:
            def __init__(self) -> None:
                self.pool = pool

            def start(
                self,
                _envelope: WorkerJobEnvelope,
                *,
                connection: object,
            ) -> str:
                return "missing"

        consumer = RedisQueueConsumer(
            client=FakeRedisClient([]),
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            job_store=JobStore(),  # type: ignore[arg-type]
            automation_cycle_store=CycleStore(),  # type: ignore[arg-type]
            database_pool=pool,
            logger=test_logger(),
        )

        with self.assertRaises(AutomationCycleCorrelationError):
            consumer._start_job_and_cycle(
                parse_worker_job(json.dumps(_job_payload(
                    "backtest",
                    payload={"automation_cycle_id": "missing-cycle"},
                ))),
                "worker-1",
                rollback_on_cycle_error=True,
            )

        self.assertEqual(connection.commits, 0)
        self.assertEqual(connection.rollbacks, 1)

    def test_terminal_job_redelivery_reconciles_cycle_after_partial_failure(
        self,
    ) -> None:
        class FailOnceCycleStore(MemoryAutomationCycleStore):
            failed = False

            def fail(self, *args: object, **kwargs: object) -> None:
                if not self.failed:
                    self.failed = True
                    raise RuntimeError("cycle update unavailable")
                super().fail(*args, **kwargs)  # type: ignore[arg-type]

        job_store = MemoryWorkerJobStore()
        cycle_store = FailOnceCycleStore()
        cycle_store.seed(
            "cycle-1",
            platform_account_id="platform-account-id",
            status="queued",
            attempt=0,
        )
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload(
                "backtest",
                request_key="request-key",
                payload={"automation_cycle_id": "cycle-1"},
            )))]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            max_attempts=1,
            visibility_timeout_seconds=1,
            job_store=job_store,
            automation_cycle_store=cycle_store,
            logger=test_logger(),
        )

        with self.assertRaises(RuntimeError):
            consumer.poll_once()

        client.expire_pending()
        self.assertTrue(consumer.poll_once())

        self.assertEqual(job_store.records["request-key"].status, "failed")
        self.assertEqual(cycle_store.cycles["cycle-1"]["status"], "failed")
        self.assertEqual(client.pending, {})

    def test_job_without_cycle_correlation_remains_supported(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload("backtest")))]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={
                "backtest": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            automation_cycle_store=MemoryAutomationCycleStore(),
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, ["job-backtest"])
        self.assertEqual(client.dead_letters, [])

    def test_unknown_job_cannot_fail_another_account_cycle(self) -> None:
        payload = _job_payload(
            "unknown_job",
            request_key="cross-account-request-key",
            payload={"automation_cycle_id": "other-account-cycle"},
        )
        store = MemoryWorkerJobStore()
        cycle_store = MemoryAutomationCycleStore()
        cycle_store.seed(
            "other-account-cycle",
            platform_account_id="other-platform-account-id",
            status="queued",
            attempt=0,
        )
        client = FakeRedisClient([("stakes:unknown_job", json.dumps(payload))])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:unknown_job"],
            handlers={},
            poll_timeout_seconds=1,
            job_store=store,
            automation_cycle_store=cycle_store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(
            cycle_store.cycles["other-account-cycle"]["status"],
            "queued",
        )
        self.assertEqual(
            store.records["cross-account-request-key"].status,
            "failed",
        )

    def test_stale_worker_cannot_overwrite_terminal_job(self) -> None:
        envelope = WorkerJobEnvelope(
            job_id="job-terminal",
            job_name="backtest",
            queue_name="stakes:backtest",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
            request_key="terminal-request-key",
            payload={},
        )
        store = MemoryWorkerJobStore()
        self.assertTrue(store.start(envelope, "worker-1"))
        store.succeed(
            envelope,
            worker_id="worker-1",
            result={"status": "completed"},
        )

        store.fail(
            envelope,
            RuntimeError("late failure"),
            worker_id="worker-1",
            attempts=1,
            final=True,
        )

        self.assertEqual(
            store.records["terminal-request-key"].status,
            "succeeded",
        )

        failed_store = MemoryWorkerJobStore()
        self.assertTrue(failed_store.start(envelope, "worker-1"))
        failed_store.fail(
            envelope,
            RuntimeError("terminal failure"),
            worker_id="worker-1",
            attempts=1,
            final=True,
        )
        failed_store.succeed(
            envelope,
            worker_id="worker-1",
            result={"status": "late-success"},
        )

        self.assertEqual(
            failed_store.records["terminal-request-key"].status,
            "failed",
        )

    def test_stale_worker_attempt_cannot_update_new_lock(self) -> None:
        envelope = WorkerJobEnvelope(
            job_id="job-fenced",
            job_name="backtest",
            queue_name="stakes:backtest",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
            request_key="fenced-request-key",
            payload={},
        )
        store = MemoryWorkerJobStore()
        self.assertTrue(store.start(envelope, "worker-1"))
        self.assertTrue(store.start(envelope, "worker-2"))

        store.succeed(envelope, worker_id="worker-1", result={"winner": "one"})
        self.assertEqual(store.records["fenced-request-key"].status, "running")

        store.fail(
            envelope,
            RuntimeError("current worker failed"),
            worker_id="worker-2",
            attempts=2,
            final=True,
        )
        self.assertEqual(store.records["fenced-request-key"].status, "failed")

    def test_duplicate_unknown_job_is_dead_lettered_once(self) -> None:
        payload = _job_payload(
            "unknown_job",
            request_key="duplicate-unknown-request-key",
        )
        store = MemoryWorkerJobStore()
        client = FakeRedisClient(
            [
                ("stakes:unknown_job", json.dumps(payload)),
                ("stakes:unknown_job", json.dumps(payload)),
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:unknown_job"],
            handlers={},
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())

        self.assertEqual(len(client.dead_letters), 1)
        self.assertEqual(
            store.records["duplicate-unknown-request-key"].status,
            "failed",
        )

    def test_unimplemented_strategy_validation_payload_fails_closed(self) -> None:
        store = MemoryWorkerJobStore()
        client = FakeRedisClient(
            [
                (
                    "stakes:strategy_validation",
                    json.dumps(
                        _job_payload(
                            "strategy_validation",
                            payload={"kind": "strategy_schema"},
                        )
                    ),
                )
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:strategy_validation"],
            handlers=default_job_handlers(test_logger()),
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(
            store.records["job-strategy_validation"].result["error_code"],
            "JOB_MALFORMED",
        )
        self.assertEqual(client.items, [])

    def test_automation_cycle_records_completion_result(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:paper_execution",
                    json.dumps(
                        {
                            "id": "job-cycle-1",
                            "job_name": "paper_execution",
                            "request_key": "cycle-request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "system",
                            "trace_id": "cycle-trace",
                            "payload": {
                                "automation_cycle_id": "cycle-1",
                                "automation_deployment_id": "deployment-1",
                                "strategy_version_id": "version-1",
                            },
                        }
                    ),
                )
            ]
        )
        cycle_store = MemoryAutomationCycleStore()
        cycle_store.seed(
            "cycle-1",
            platform_account_id="platform-account-id",
            status="queued",
            attempt=0,
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:paper_execution"],
            handlers={"paper_execution": lambda _envelope: {"orders": 0}},
            poll_timeout_seconds=1,
            automation_cycle_store=cycle_store,
            strategy_execution_guard=MutableStrategyExecutionGuard(),
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(cycle_store.cycles["cycle-1"]["status"], "completed")
        self.assertEqual(cycle_store.cycles["cycle-1"]["attempt"], 1)
        self.assertEqual(cycle_store.cycles["cycle-1"]["result"], {"orders": 0})

    def test_terminal_automation_cycle_does_not_run_handler(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [
                (
                    "stakes:paper_execution",
                    json.dumps(
                        {
                            "id": "job-terminal-cycle-1",
                            "job_name": "paper_execution",
                            "request_key": "terminal-cycle-request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "system",
                            "trace_id": "terminal-cycle-trace",
                            "payload": {
                                "automation_cycle_id": "cycle-terminal-1",
                                "automation_deployment_id": "deployment-1",
                                "strategy_version_id": "version-1",
                            },
                        }
                    ).encode(),
                )
            ]
        )
        cycle_store = MemoryAutomationCycleStore()
        cycle_store.seed(
            "cycle-terminal-1",
            platform_account_id="platform-account-id",
            status="failed",
            attempt=3,
        )
        job_store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:paper_execution"],
            handlers={
                "paper_execution": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            job_store=job_store,
            automation_cycle_store=cycle_store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(handled, [])
        self.assertEqual(cycle_store.cycles["cycle-terminal-1"]["status"], "failed")
        self.assertEqual(
            job_store.records["terminal-cycle-request-key"].status,
            "succeeded",
        )
        self.assertEqual(client.dead_letters, [])

    def test_poll_once_returns_false_when_queue_is_empty(self) -> None:
        client = FakeRedisClient([])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertFalse(consumer.poll_once())

    def test_poll_once_returns_false_when_redis_poll_times_out(self) -> None:
        client = FakeRedisClient([], timeout_on_stream_read=True)
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=10,
            logger=test_logger(),
        )

        self.assertFalse(consumer.poll_once())

    def test_crash_before_ack_is_reclaimed_after_visibility_timeout(self) -> None:
        payload = _job_payload("backtest", request_key="recoverable-request")
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(payload))],
        )
        first = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda _envelope: (_ for _ in ()).throw(
                KeyboardInterrupt()
            )},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        with self.assertRaises(KeyboardInterrupt):
            first.poll_once()

        client.expire_pending()
        handled: list[WorkerJobEnvelope] = []
        second = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(second.poll_once())
        self.assertEqual([job.job_id for job in handled], ["job-backtest"])
        self.assertEqual(client.pending, {})

    def test_reclaimed_delivery_takes_over_stale_account_lock(self) -> None:
        payload = _job_payload("backtest", request_key="stale-lock-request")
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(payload))],
        )
        first = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={
                "backtest": lambda _envelope: (_ for _ in ()).throw(
                    KeyboardInterrupt()
                )
            },
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )
        with self.assertRaises(KeyboardInterrupt):
            first.poll_once()
        lock_key = "stakes:lock:platform-account-id:stale-lock-request"
        client.locks[lock_key] = "terminated-worker"
        client.expire_pending()
        # The lock TTL is shorter than visibility, so the stale lock expires
        # before the delivery becomes reclaimable.
        client.locks.pop(lock_key)

        handled: list[WorkerJobEnvelope] = []
        second = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(second.poll_once())
        self.assertEqual([job.job_id for job in handled], ["job-backtest"])
        self.assertEqual(client.pending, {})

    def test_reclaimed_delivery_does_not_take_over_active_account_lock(self) -> None:
        payload = _job_payload("backtest", request_key="active-lock-request")
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(payload))],
        )
        first = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={
                "backtest": lambda _envelope: (_ for _ in ()).throw(
                    KeyboardInterrupt()
                )
            },
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )
        with self.assertRaises(KeyboardInterrupt):
            first.poll_once()
        lock_key = "stakes:lock:platform-account-id:active-lock-request"
        client.locks[lock_key] = "active-worker"
        client.expire_pending()

        handled: list[WorkerJobEnvelope] = []
        second = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(second.poll_once())
        self.assertEqual(handled, [])
        self.assertEqual(client.pending, {
            "1-0": ("stakes:backtest", json.dumps(payload)),
        })
        self.assertEqual(client.locks[lock_key], "active-worker")

    def test_crash_before_job_start_is_reclaimed(self) -> None:
        class CrashBeforeStartStore:
            def start(self, _envelope: WorkerJobEnvelope, _worker_id: str) -> bool:
                raise KeyboardInterrupt()

        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload("backtest")))],
        )
        first = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda _envelope: None},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            job_store=CrashBeforeStartStore(),  # type: ignore[arg-type]
            logger=test_logger(),
        )

        with self.assertRaises(KeyboardInterrupt):
            first.poll_once()

        client.expire_pending()
        handled: list[WorkerJobEnvelope] = []
        second = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(second.poll_once())
        self.assertEqual(len(handled), 1)

    def test_ack_failure_releases_lock_for_visibility_recovery(self) -> None:
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload("backtest")))],
            xack_failures=1,
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda _envelope: None},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        with self.assertRaises(RuntimeError):
            consumer.poll_once()

        self.assertEqual(client.locks, {})

        client.expire_pending()
        handled: list[WorkerJobEnvelope] = []
        recovery_consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            visibility_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(recovery_consumer.poll_once())
        self.assertEqual([job.job_id for job in handled], ["job-backtest"])

    def test_stream_trim_failure_does_not_keep_lock(self) -> None:
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload("backtest")))],
            xtrim_failures=1,
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda _envelope: None},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(client.locks, {})

    def test_duplicate_delivery_is_acknowledged_after_idempotency_skip(self) -> None:
        payload = _job_payload("backtest", request_key="duplicate-request")
        store = MemoryWorkerJobStore()
        client = FakeRedisClient(
            [
                ("stakes:backtest", json.dumps(payload)),
                ("stakes:backtest", json.dumps(payload)),
            ],
        )
        handled: list[WorkerJobEnvelope] = []
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": handled.append},
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())
        self.assertEqual(len(handled), 1)
        self.assertEqual(client.pending, {})

    def test_failed_job_is_written_to_dead_letter_queue(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:backtest",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "backtest",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {"strategy_version_id": "version-1"},
                        }
                    ),
                )
            ]
        )

        def fail(_envelope: WorkerJobEnvelope) -> None:
            raise RuntimeError("handler failed")

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": fail},
            poll_timeout_seconds=1,
            max_attempts=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(len(client.dead_letters), 1)
        queue_name, payload = client.dead_letters[0]
        dead_letter = json.loads(payload)
        self.assertEqual(queue_name, "stakes:stream:dead_letter")
        self.assertEqual(dead_letter["queue_name"], "stakes:backtest")
        self.assertEqual(dead_letter["error_type"], "RuntimeError")
        self.assertEqual(dead_letter["error"], "handler failed")
        self.assertIn('"job-1"', dead_letter["raw_payload"])

    def test_failed_job_logs_retry(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:backtest",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "backtest",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {"strategy_version_id": "version-1"},
                        }
                    ),
                )
            ]
        )

        def fail(_envelope: WorkerJobEnvelope) -> None:
            raise RuntimeError("handler failed")

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": fail},
            poll_timeout_seconds=1,
            max_attempts=2,
            logger=enabled_test_logger(),
        )

        with self.assertLogs("worker-consumer-log-tests", level="ERROR") as captured:
            self.assertTrue(consumer.poll_once())

        log_output = "\n".join(captured.output)
        self.assertIn("worker job retry scheduled", log_output)
        self.assertIn("job_id=job-1", log_output)
        self.assertIn("attempt=1", log_output)
        self.assertEqual(len(client.items), 1)

    def test_invalid_job_payload_logs_rejection(self) -> None:
        client = FakeRedisClient([("stakes:backtest", "not-json")])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={},
            poll_timeout_seconds=1,
            logger=enabled_test_logger(),
        )

        with self.assertLogs("worker-consumer-log-tests", level="ERROR") as captured:
            self.assertTrue(consumer.poll_once())

        log_output = "\n".join(captured.output)
        self.assertIn("worker job rejected", log_output)
        self.assertIn("queue=stakes:backtest", log_output)
        self.assertEqual(len(client.dead_letters), 1)

    def test_failed_job_is_requeued_until_max_attempts(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:backtest",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "backtest",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {"strategy_version_id": "version-1"},
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()

        def fail(_envelope: WorkerJobEnvelope) -> None:
            raise RuntimeError("handler failed")

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": fail},
            poll_timeout_seconds=1,
            max_attempts=2,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(client.dead_letters, [])
        self.assertEqual(store.records["request-key"].status, "queued")
        self.assertEqual(store.records["request-key"].attempts, 1)
        self.assertEqual(len(client.items), 1)
        self.assertEqual(json.loads(client.items[0][1])["attempts"], 1)

        self.assertTrue(consumer.poll_once())
        self.assertEqual(store.records["request-key"].status, "failed")
        self.assertEqual(store.records["request-key"].attempts, 2)
        self.assertEqual(len(client.dead_letters), 1)

    def test_retry_uses_authoritative_persisted_attempt(self) -> None:
        client = FakeRedisClient(
            [("stakes:backtest", json.dumps(_job_payload("backtest")))]
        )
        store = MemoryWorkerJobStore()
        store.records["job-backtest"] = WorkerJobRecord(
            request_key="job-backtest",
            status="queued",
            attempts=2,
            job_id="job-backtest",
            platform_account_id="platform-account-id",
        )

        def fail(_envelope: WorkerJobEnvelope) -> None:
            raise RuntimeError("handler failed")

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": fail},
            poll_timeout_seconds=1,
            max_attempts=3,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(store.records["job-backtest"].status, "failed")
        self.assertEqual(store.records["job-backtest"].attempts, 3)
        self.assertEqual(len(client.dead_letters), 1)

    def test_completed_job_with_same_request_key_is_skipped(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [
                (
                    "stakes:backtest",
                    json.dumps(
                        {
                            "id": "job-2",
                            "job_name": "backtest",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()
        store.records["request-key"] = WorkerJobRecord(
            request_key="request-key",
            status="succeeded",
            attempts=1,
            job_id="job-1",
            platform_account_id="platform-account-id",
        )

        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda envelope: handled.append(envelope.job_id)},
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, [])
        self.assertEqual(store.records["request-key"].job_id, "job-1")

    def test_verified_trade_call_job_result_is_stored(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:strategy_validation",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "strategy_validation",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "kind": "verified_trade_call",
                                "run_id": "tc-platform-account-id-nvda-20260621",
                                "ticker": "nvda",
                                "timeframe": "swing",
                                "strategy_type": "long_only",
                                "minimum_rr": 2,
                                "risk_per_trade_pct": 0.5,
                                "max_spread_pct": 0.5,
                                "minimum_liquidity": 1_000_000,
                                "require_human_approval": True,
                            },
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:strategy_validation"],
            handlers=default_job_handlers(test_logger()),
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        record = store.records["request-key"]
        self.assertEqual(record.status, "succeeded")
        self.assertIsNotNone(record.result)
        self.assertEqual(record.result["kind"], "verified_trade_call")
        self.assertEqual(record.result["ticker"], "NVDA")
        self.assertEqual(record.result["result_summary"]["paper_execution"], "disabled")

    def test_invalid_verified_trade_call_job_fails(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:strategy_validation",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "strategy_validation",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "kind": "verified_trade_call",
                                "run_id": "tc-platform-account-id-bad-20260621",
                                "ticker": "BAD!",
                                "timeframe": "swing",
                                "strategy_type": "long_only",
                                "minimum_rr": 2,
                                "risk_per_trade_pct": 0.5,
                                "max_spread_pct": 0.5,
                                "minimum_liquidity": 1_000_000,
                                "require_human_approval": True,
                            },
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:strategy_validation"],
            handlers=default_job_handlers(test_logger()),
            poll_timeout_seconds=1,
            max_attempts=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(store.records["request-key"].status, "failed")
        self.assertEqual(len(client.dead_letters), 1)
        dead_letter = json.loads(client.dead_letters[0][1])
        self.assertEqual(dead_letter["error_type"], "VerifiedTradeCallPayloadError")

    def test_invalid_verified_trade_call_job_is_not_retried(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:strategy_validation",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "strategy_validation",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "kind": "verified_trade_call",
                                "run_id": "tc-platform-account-id-bad-20260621",
                                "ticker": "BAD!",
                                "timeframe": "swing",
                                "strategy_type": "long_only",
                                "minimum_rr": 2,
                                "risk_per_trade_pct": 0.5,
                                "max_spread_pct": 0.5,
                                "minimum_liquidity": 1_000_000,
                                "require_human_approval": True,
                            },
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:strategy_validation"],
            handlers=default_job_handlers(test_logger()),
            poll_timeout_seconds=1,
            max_attempts=3,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(store.records["request-key"].status, "failed")
        self.assertEqual(store.records["request-key"].attempts, 1)
        self.assertEqual(client.items, [])
        self.assertEqual(len(client.dead_letters), 1)

    def test_retryable_verified_trade_call_verifier_failure_requeues(self) -> None:
        client = FakeRedisClient(
            [
                (
                    "stakes:strategy_validation",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "strategy_validation",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "kind": "verified_trade_call",
                                "run_id": "tc-platform-account-id-nvda-20260621",
                                "ticker": "NVDA",
                                "timeframe": "swing",
                                "strategy_type": "long_only",
                                "minimum_rr": 2,
                                "risk_per_trade_pct": 0.5,
                                "max_spread_pct": 0.5,
                                "minimum_liquidity": 1_000_000,
                                "require_human_approval": True,
                                "retryable_verifier_fields": ["market_data"],
                            },
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:strategy_validation"],
            handlers=default_job_handlers(test_logger()),
            poll_timeout_seconds=1,
            max_attempts=2,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(store.records["request-key"].status, "queued")
        self.assertEqual(store.records["request-key"].attempts, 1)
        self.assertEqual(len(client.items), 1)
        self.assertEqual(json.loads(client.items[0][1])["attempts"], 1)
        self.assertEqual(client.dead_letters, [])

        self.assertTrue(consumer.poll_once())
        self.assertEqual(store.records["request-key"].status, "failed")
        self.assertEqual(store.records["request-key"].attempts, 2)
        self.assertEqual(len(client.dead_letters), 1)
        dead_letter = json.loads(client.dead_letters[0][1])
        self.assertEqual(
            dead_letter["error_type"],
            "RetryableTradeCallVerificationError",
        )

    def test_locked_job_is_skipped(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [
                (
                    "stakes:backtest",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "backtest",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                        }
                    ),
                )
            ],
            blocked_locks={
                "stakes:lock:platform-account-id:request-key"
            },
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:backtest"],
            handlers={"backtest": lambda envelope: handled.append(envelope.job_id)},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, [])
        self.assertEqual(client.deleted_locks, [])

    def test_run_forever_stops_after_max_jobs_for_tests(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [
                (
                    "stakes:notification",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "notification",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "delivery_id": "delivery-1",
                                "notification_id": "notification-1",
                                "channel": "email",
                            },
                        }
                    ),
                ),
                (
                    "stakes:notification",
                    json.dumps(
                        {
                            "id": "job-2",
                            "job_name": "notification",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "delivery_id": "delivery-2",
                                "notification_id": "notification-2",
                                "channel": "email",
                            },
                        }
                    ),
                ),
            ]
        )
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:notification"],
            handlers={"notification": lambda envelope: handled.append(envelope.job_id)},
            poll_timeout_seconds=1,
            logger=test_logger(),
        )

        consumer.run_forever(idle_sleep_seconds=0, max_jobs=2)

        self.assertEqual(handled, ["job-1", "job-2"])

    def test_paper_execution_job_is_blocked_when_kill_switch_is_armed(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [
                (
                    "stakes:paper_execution",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "paper_execution",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "automation_deployment_id": "deployment-1",
                                "strategy_version_id": "version-1",
                            },
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:paper_execution"],
            handlers={
                "paper_execution": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            job_store=store,
            kill_switch_guard=ArmedKillSwitchGuard(),
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(handled, [])
        self.assertEqual(store.records["request-key"].status, "failed")
        self.assertEqual(store.records["request-key"].attempts, 1)
        self.assertEqual(len(client.dead_letters), 1)
        dead_letter = json.loads(client.dead_letters[0][1])
        self.assertEqual(dead_letter["error_type"], "StrategyExecutionBlockedError")
        self.assertEqual(dead_letter["error_code"], "StrategyExecutionBlockedError")
        self.assertEqual(
            dead_letter["execution_policy"]["reason_code"],
            "KILL_SWITCH_ACTIVE",
        )
        self.assertEqual(
            dead_letter["execution_policy"]["evaluated_inputs"]["kill_switch"],
            "armed",
        )

    def test_queued_paper_tick_is_revalidated_after_policy_revocation(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [
                (
                    "stakes:paper_execution",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "paper_execution",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "automation_deployment_id": "dep-1",
                                "strategy_version_id": "strat-aapl-cash-v1",
                                "strategy_policy_version": 1,
                            },
                        }
                    ),
                )
            ]
        )
        guard = MutableStrategyExecutionGuard()
        guard.allowed = False
        store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:paper_execution"],
            handlers={
                "paper_execution": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            job_store=store,
            strategy_execution_guard=guard,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(handled, [])
        self.assertEqual(store.records["request-key"].status, "failed")
        self.assertEqual(len(client.dead_letters), 1)
        self.assertEqual(
            json.loads(client.dead_letters[0][1])["error_type"],
            "StrategyExecutionBlockedError",
        )

    def test_paper_execution_fails_closed_without_strategy_guard(self) -> None:
        handled: list[str] = []
        client = FakeRedisClient(
            [
                (
                    "stakes:paper_execution",
                    json.dumps(
                        {
                            "id": "job-1",
                            "job_name": "paper_execution",
                            "request_key": "request-key",
                            "platform_account_id": "platform-account-id",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                            "payload": {
                                "automation_deployment_id": "deployment-1",
                                "strategy_version_id": "version-1",
                            },
                        }
                    ),
                )
            ]
        )
        store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:paper_execution"],
            handlers={
                "paper_execution": lambda envelope: handled.append(envelope.job_id)
            },
            poll_timeout_seconds=1,
            job_store=store,
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(handled, [])
        self.assertEqual(store.records["request-key"].status, "failed")
        self.assertEqual(
            json.loads(client.dead_letters[0][1])["error_type"],
            "StrategyExecutionBlockedError",
        )


def test_logger() -> logging.Logger:
    logger = logging.getLogger("worker-consumer-tests")
    logger.disabled = True
    return logger


def enabled_test_logger() -> logging.Logger:
    logger = logging.getLogger("worker-consumer-log-tests")
    logger.disabled = False
    return logger


def _job_payload(
    job_name: str,
    *,
    request_key: str | None = None,
    payload: dict[str, object] | None = None,
) -> dict[str, object]:
    default_payloads: dict[str, dict[str, object]] = {
        "account_sync": {"provider": "paper"},
        "ai_generation": {"prompt": "test prompt"},
        "backtest": {"strategy_version_id": "version-1"},
        "contact_import": {"import_id": "import-1"},
        "connector_sandbox": {"connector": "test", "operation": "check"},
        "data_ingestion": {"symbol": "SPY"},
        "market_scan": {
            "session_date": "2026-11-10",
            "universe_id": "platform_default",
        },
        "notification": {
            "delivery_id": "delivery-1",
            "notification_id": "notification-1",
            "channel": "email",
        },
        "notification_fanout": {"broadcast_id": "broadcast-1"},
        "optimization": {"optimization_run_id": "optimization-1"},
        "paper_execution": {
            "automation_deployment_id": "deployment-1",
            "strategy_version_id": "version-1",
        },
        "pre_open_check": {"session_date": "2026-11-10"},
        "reconciliation": {"paper_order_id": "order-1"},
        "strategy_validation": {"kind": "verified_trade_call"},
    }
    effective_payload = default_payloads.get(job_name, {})
    if payload is not None:
        effective_payload = {**effective_payload, **payload}
    return {
        "schema_version": 1,
        "attempts": 0,
        "id": f"job-{job_name}",
        "job_name": job_name,
        "request_key": request_key or f"job-{job_name}",
        "platform_account_id": "platform-account-id",
        "requested_by_user_id": "user-id",
        "trace_id": "trace-id",
        "payload": effective_payload,
    }


class ArmedKillSwitchGuard:
    def read_state(self, _platform_account_id: str) -> str:
        return "armed"

    def ensure_not_armed(self, platform_account_id: str) -> None:
        raise KillSwitchActiveError(platform_account_id)


class MutableStrategyExecutionGuard:
    def __init__(self) -> None:
        self.allowed = True

    def ensure_allowed(self, _envelope: WorkerJobEnvelope) -> None:
        if not self.allowed:
            raise StrategyExecutionBlockedError("STRATEGY_POLICY_VERSION_STALE")


class FakeRedisClient:
    def __init__(
        self,
        items: list[tuple[bytes | str, bytes | str]],
        *,
        blocked_locks: set[str] | None = None,
        timeout_on_stream_read: bool = False,
        xack_failures: int = 0,
        xtrim_failures: int = 0,
    ) -> None:
        self.items = list(items)
        self.dead_letters: list[tuple[str, str]] = []
        self.locks: dict[str, str] = {}
        self.blocked_locks = blocked_locks or set()
        self.deleted_locks: list[str] = []
        self.timeout_on_stream_read = timeout_on_stream_read
        self.xack_failures = xack_failures
        self.xtrim_failures = xtrim_failures
        self.pending: dict[str, tuple[str, bytes | str]] = {}
        self.expired_pending_ids: set[str] = set()
        self.acknowledged_ids: list[str] = []
        self.trimmed_streams: list[tuple[str, int | None, str | None]] = []
        self.group_last_delivered: dict[tuple[str, str], str] = {}
        self.legacy_staging: dict[str, list[bytes | str]] = {}
        self.next_message_id = 0

    def xgroup_create(
        self,
        _name: str,
        _groupname: str,
        id: str = "$",
        mkstream: bool = False,
    ) -> bool:
        self.group_last_delivered.setdefault(
            (_decode(_name), _groupname),
            "0-0",
        )
        return True

    def xreadgroup(
        self,
        groupname: str,
        _consumername: str,
        streams: dict[str, str],
        count: int | None = None,
        block: int | None = None,
    ) -> list[tuple[str, list[tuple[str, dict[str, bytes | str]]]]]:
        if self.timeout_on_stream_read:
            raise RedisTimeoutError("Timeout reading from socket")
        for queue_name in streams:
            for index, (item_queue, raw_payload) in enumerate(self.items):
                if _decode(item_queue) != queue_name:
                    continue
                self.items.pop(index)
                message_id = self._next_message_id()
                self.pending[message_id] = (queue_name, raw_payload)
                self.group_last_delivered[(queue_name, groupname)] = message_id
                return [
                    (
                        queue_name,
                        [(message_id, {"payload": raw_payload})],
                    )
                ]
        return []

    def xautoclaim(
        self,
        name: str,
        _groupname: str,
        _consumername: str,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int | None = None,
    ) -> tuple[str, list[tuple[str, dict[str, bytes | str]]], list[str]]:
        for message_id in list(self.expired_pending_ids):
            queue_name, raw_payload = self.pending.get(message_id, ("", ""))
            if queue_name != name:
                continue
            self.expired_pending_ids.remove(message_id)
            return (
                message_id,
                [(message_id, {"payload": raw_payload})],
                [],
            )
        return ("0-0", [], [])

    def xack(self, _name: str, _groupname: str, *ids: str) -> int:
        if self.xack_failures:
            self.xack_failures -= 1
            raise RuntimeError("ack unavailable")
        acknowledged = 0
        for message_id in ids:
            self.acknowledged_ids.append(message_id)
            if self.pending.pop(message_id, None) is not None:
                acknowledged += 1
        return acknowledged

    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str:
        message_id = self._next_message_id()
        if name.endswith(":dead_letter"):
            self.dead_letters.append((name, fields["payload"]))
        else:
            self.items.append((name, fields["payload"]))
        return message_id

    def xpending(self, name: str, _groupname: str) -> dict[str, object]:
        pending_ids = [
            message_id
            for message_id, (queue_name, _payload) in self.pending.items()
            if queue_name == name
        ]
        return {
            "pending": len(pending_ids),
            "min": min(pending_ids) if pending_ids else None,
            "max": max(pending_ids) if pending_ids else None,
        }

    def xlen(self, name: str) -> int:
        unread = sum(
            _decode(queue_name) == name for queue_name, _payload in self.items
        )
        pending = sum(
            queue_name == name for queue_name, _payload in self.pending.values()
        )
        return unread + pending

    def xrange(
        self,
        name: str,
        min: str = "-",
        max: str = "+",
        count: int | None = None,
    ) -> list[tuple[str, dict[str, bytes | str]]]:
        del min, max
        entries = [
            ("1-0", {"payload": raw_payload})
            for queue_name, raw_payload in self.items
            if _decode(queue_name) == name
        ]
        entries.extend(
            (
                message_id,
                {"payload": raw_payload},
            )
            for message_id, (queue_name, raw_payload) in self.pending.items()
            if queue_name == name
        )
        entries.sort(key=lambda item: _stream_id_key(item[0]))
        return entries[:count] if count is not None else entries

    def xinfo_groups(self, name: str) -> list[dict[str, object]]:
        groups = [
            (groupname, last_delivered)
            for (queue_name, groupname), last_delivered
            in self.group_last_delivered.items()
            if queue_name == name
        ]
        return [
            {"name": groupname, "last-delivered-id": last_delivered}
            for groupname, last_delivered in groups
        ]

    def xtrim(
        self,
        name: str,
        maxlen: int | None = None,
        approximate: bool = True,
        minid: str | None = None,
    ) -> int:
        if self.xtrim_failures:
            self.xtrim_failures -= 1
            raise RuntimeError("trim unavailable")
        self.trimmed_streams.append((name, maxlen, minid))
        return 0

    def get(self, name: str) -> str | None:
        return self.locks.get(name)

    def eval(self, script: str, _numkeys: int, *keys_and_args: str) -> int:
        if "'EX'" in script and "redis.call('set'" in script:
            key, token = keys_and_args[:2]
            self.locks[key] = token
            return 1
        if "LMOVE" in script:
            legacy_queue, staging_queue, stream_queue = keys_and_args[:3]
            staged = self.legacy_staging.setdefault(staging_queue, [])
            if not staged:
                for index, (item_queue, raw_payload) in enumerate(self.items):
                    if _decode(item_queue) == legacy_queue:
                        self.items.pop(index)
                        staged.append(raw_payload)
                        break
            if not staged:
                return 0
            self.items.append((stream_queue, staged.pop(0)))
            if not staged:
                self.legacy_staging.pop(staging_queue, None)
            return 1
        key, token = keys_and_args[:2]
        if self.locks.get(key) != token:
            return 0
        if "pexpire" in script:
            return 1
        del self.locks[key]
        return 1

    def expire_pending(self) -> None:
        self.expired_pending_ids.update(self.pending)

    def _next_message_id(self) -> str:
        self.next_message_id += 1
        return f"{self.next_message_id}-0"

    def set(
        self,
        name: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool | None:
        if name in self.blocked_locks:
            return None
        if nx and name in self.locks:
            return None
        self.locks[name] = value
        return True

    def delete(self, *names: str) -> int:
        deleted = 0
        for name in names:
            self.deleted_locks.append(name)
            if name in self.locks:
                deleted += 1
                del self.locks[name]
        return deleted


def _decode(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


def _stream_id_key(message_id: str) -> tuple[int, int]:
    major, _separator, minor = message_id.partition("-")
    return int(major), int(minor)
