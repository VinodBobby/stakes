from __future__ import annotations

import json
import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import psycopg
import redis
from app.consumer import JobHandlerRegistration, RedisQueueConsumer
from app.job_store import PostgresWorkerJobStore
from app.jobs import WorkerJobEnvelope, parse_worker_job
from stakes_runtime.errors import ErrorCategory, ErrorDescriptor, StakesError

RUN_INTEGRATION = os.getenv("STAKES_RUN_INTEGRATION") == "1"


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Redis/Postgres integration tests",
)
class WorkerArchitectureIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        self.redis_client = redis.Redis.from_url(
            os.environ["STAKES_TEST_REDIS_URL"],
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        self.redis_client.ping()
        self.prefix = f"integration-{uuid.uuid4().hex}"
        self.queue = f"stakes:stream:{self.prefix}"
        self.dead_letter_queue = f"stakes:stream:{self.prefix}:dead-letter"
        self.group = f"group-{self.prefix}"
        self.account_ids: set[str] = set()

    def tearDown(self) -> None:
        keys = [self.queue, self.dead_letter_queue]
        keys.extend(self.redis_client.scan_iter(match=f"stakes:lock:*{self.prefix}*"))
        if keys:
            self.redis_client.delete(*keys)
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                for account_id in self.account_ids:
                    cursor.execute(
                        "delete from worker_jobs where platform_account_id = %s",
                        (account_id,),
                    )
        self.redis_client.close()

    def test_retry_dead_letter_and_durable_failure_state(self) -> None:
        account_id = self._account_id()
        job = self._job(account_id)
        job.payload["input"] = {"api_secret": "fixture-secret"}
        self._enqueue(job)
        handled: list[str] = []

        def fail_handler(envelope: WorkerJobEnvelope) -> None:
            handled.append(envelope.job_id)
            raise RuntimeError("fixture provider timeout")

        consumer = self._consumer(fail_handler, max_attempts=2)
        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())
        self.assertEqual(handled, [job.job_id, job.job_id])
        dead_letters = self.redis_client.xrange(self.dead_letter_queue)
        self.assertEqual(len(dead_letters), 1)
        dead_letter = json.loads(dead_letters[0][1][b"payload"])
        self.assertEqual(dead_letter["error"], "fixture provider timeout")
        self.assertNotIn("fixture-secret", json.dumps(dead_letter))
        self.assertIn("[REDACTED]", json.dumps(dead_letter))

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select status, attempts, result from worker_jobs "
                    "where platform_account_id = %s",
                    (account_id,),
                )
                status, attempts, result = cursor.fetchone()
        self.assertEqual((status, attempts), ("failed", 2))
        self.assertEqual(result["retry_scheduled"], False)

    def test_transient_failure_retries_then_succeeds_once(self) -> None:
        account_id = self._account_id()
        job = self._job(account_id)
        self._enqueue(job)
        attempts = 0

        def retry_once(_envelope: WorkerJobEnvelope) -> dict[str, str]:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("fixture rate limit")
            return {"status": "fixture-complete"}

        consumer = self._consumer(retry_once, max_attempts=3)
        self.assertTrue(consumer.poll_once())
        self.assertTrue(consumer.poll_once())
        self.assertEqual(attempts, 2)
        terminal = PostgresWorkerJobStore(self.database_url).terminal(job)
        self.assertIsNotNone(terminal)
        assert terminal is not None
        status, result = terminal
        self.assertEqual(status, "succeeded")
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["job_id"], job.job_id)
        self.assertEqual(result["status"], "fixture-complete")

    def test_provider_timeout_rate_limit_and_malformed_response_are_classified(
        self,
    ) -> None:
        failures = (
            ErrorDescriptor(
                "PROVIDER_TIMEOUT",
                ErrorCategory.PROVIDER,
                "The provider request timed out.",
                retryable=True,
            ),
            ErrorDescriptor(
                "PROVIDER_RATE_LIMITED",
                ErrorCategory.PROVIDER,
                "The provider rate limit was reached.",
                retryable=True,
            ),
            ErrorDescriptor(
                "PROVIDER_RESPONSE_INVALID",
                ErrorCategory.CONTRACT,
                "The provider response was invalid.",
                retryable=False,
            ),
        )

        for descriptor in failures:
            with self.subTest(error_code=descriptor.code):
                account_id = self._account_id()
                job = self._job(account_id)
                self._enqueue(job)
                consumer = self._consumer(
                    lambda _envelope, descriptor=descriptor: (_ for _ in ()).throw(
                        StakesError(descriptor)
                    ),
                    max_attempts=2,
                )
                self.assertTrue(consumer.poll_once())
                if descriptor.retryable:
                    self.assertTrue(consumer.poll_once())
                dead_letters = self.redis_client.xrange(self.dead_letter_queue)
                self.assertEqual(
                    json.loads(dead_letters[-1][1][b"payload"])["error_code"],
                    descriptor.code,
                )

    def test_pending_stream_message_is_reclaimed_after_consumer_crash(self) -> None:
        account_id = self._account_id()
        job = self._job(account_id)
        self.redis_client.xgroup_create(
            self.queue,
            self.group,
            id="0-0",
            mkstream=True,
        )
        message_id = self.redis_client.xadd(
            self.queue,
            {"payload": json.dumps(self._wire_payload(job))},
        )
        claimed = self.redis_client.xreadgroup(
            self.group,
            "crashed-consumer",
            {self.queue: ">"},
            count=1,
            block=100,
        )
        self.assertEqual(claimed[0][1][0][0], message_id)
        handled: list[str] = []
        consumer = self._consumer(
            lambda envelope: handled.append(envelope.job_id),
            visibility_timeout_seconds=0,
        )
        for _attempt in range(100):
            if consumer.poll_once() and handled:
                break
        self.assertEqual(handled, [job.job_id])
        terminal = PostgresWorkerJobStore(self.database_url).terminal(job)
        self.assertIsNotNone(terminal)
        assert terminal is not None
        self.assertEqual(terminal[0], "succeeded")

    def test_same_request_key_is_concurrent_and_account_scoped(self) -> None:
        request_key = f"request-{self.prefix}"
        account_ids = (self._account_id(), self._account_id())
        barrier = Barrier(2)
        store = PostgresWorkerJobStore(self.database_url)

        def start(account_id: str) -> int | None:
            barrier.wait()
            return store.start(
                self._job(account_id, request_key=request_key),
                worker_id=f"worker-{account_id}",
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            starts = list(executor.map(start, account_ids))
        self.assertEqual(starts, [1, 1])

        for account_id in account_ids:
            job = self._job(account_id, request_key=request_key)
            store.succeed(job, worker_id=f"worker-{account_id}", result={"ok": True})
            self.assertIsNone(store.start(job, worker_id=f"duplicate-{account_id}"))

    def test_api_wire_payload_is_parsed_and_consumed_by_worker(self) -> None:
        account_id = self._account_id()
        job = WorkerJobEnvelope(
            job_id=f"job-{uuid.uuid4().hex}",
            job_name="strategy_validation",
            queue_name="stakes:stream:strategy_validation",
            platform_account_id=account_id,
            requested_by_user_id=f"user-{account_id}",
            trace_id=f"trace-{uuid.uuid4().hex}",
            request_key=f"{account_id}:run-integration:verified_trade_call",
            payload={
                "kind": "verified_trade_call",
                "run_id": "run-integration",
                "ticker": "NVDA",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2.0,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
            },
        )
        parsed = parse_worker_job(json.dumps(self._wire_payload(job)))
        self.assertEqual(parsed.platform_account_id, job.platform_account_id)
        self.assertEqual(parsed.request_key, job.request_key)
        self._enqueue(job)
        handled: list[WorkerJobEnvelope] = []
        consumer = self._consumer(lambda envelope: handled.append(envelope))

        self.assertTrue(consumer.poll_once())
        self.assertEqual(len(handled), 1)
        self.assertEqual(handled[0].job_id, job.job_id)

    def _account_id(self) -> str:
        account_id = f"integration-{uuid.uuid4().hex[:24]}"
        self.account_ids.add(account_id)
        return account_id

    def _job(
        self,
        account_id: str,
        *,
        request_key: str | None = None,
    ) -> WorkerJobEnvelope:
        job_id = f"job-{uuid.uuid4().hex}"
        return WorkerJobEnvelope(
            job_id=job_id,
            job_name="ai_generation",
            queue_name=self.queue,
            platform_account_id=account_id,
            requested_by_user_id=f"user-{account_id}",
            trace_id=f"trace-{job_id}",
            request_key=request_key or f"request-{job_id}",
            payload={"prompt": "static integration fixture"},
        )

    def _wire_payload(self, job: WorkerJobEnvelope) -> dict[str, Any]:
        return {
            "schema_version": job.schema_version,
            "attempts": 0,
            "id": job.job_id,
            "job_id": job.job_id,
            "job_name": job.job_name,
            "queue_name": job.queue_name,
            "platform_account_id": job.platform_account_id,
            "requested_by_user_id": job.requested_by_user_id,
            "trace_id": job.trace_id,
            "correlation_id": f"correlation-{job.job_id}",
            "environment": "paper",
            "context": {
                "platform_account_id": job.platform_account_id,
                "requested_by_user_id": job.requested_by_user_id,
                "trace_id": job.trace_id,
                "correlation_id": f"correlation-{job.job_id}",
                "environment": "paper",
            },
            "request_key": job.request_key,
            "payload": job.payload,
        }

    def _enqueue(self, job: WorkerJobEnvelope) -> None:
        self.redis_client.xadd(
            self.queue,
            {"payload": json.dumps(self._wire_payload(job))},
        )

    def _consumer(
        self,
        handler: Any,
        *,
        max_attempts: int = 3,
        visibility_timeout_seconds: float = 1,
    ) -> RedisQueueConsumer:
        return RedisQueueConsumer(
            client=self.redis_client,
            queues=[self.queue],
            handlers={
                "ai_generation": JobHandlerRegistration(
                    handler=handler,
                    supported_schema_versions=frozenset({1}),
                ),
                "strategy_validation": JobHandlerRegistration(
                    handler=handler,
                    supported_schema_versions=frozenset({1}),
                ),
            },
            poll_timeout_seconds=0.1,
            worker_id=f"worker-{uuid.uuid4().hex}",
            max_attempts=max_attempts,
            visibility_timeout_seconds=visibility_timeout_seconds,
            consumer_group=self.group,
            job_store=PostgresWorkerJobStore(self.database_url),
            dead_letter_queue=self.dead_letter_queue,
        )
