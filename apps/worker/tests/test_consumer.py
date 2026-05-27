import json
import logging
import unittest

from app.consumer import RedisQueueConsumer
from app.jobs import WorkerJobEnvelope


class RedisQueueConsumerTests(unittest.TestCase):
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
                            "payload": {"symbol": "AAPL"},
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
        self.assertEqual(handled[0].payload, {"symbol": "AAPL"})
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
            logger=test_logger(),
        )

        self.assertTrue(consumer.poll_once())

        self.assertEqual(len(client.dead_letters), 1)
        queue_name, payload = client.dead_letters[0]
        dead_letter = json.loads(payload)
        self.assertEqual(queue_name, "stakes:dead_letter")
        self.assertEqual(dead_letter["queue_name"], "stakes:backtest")
        self.assertEqual(dead_letter["error_type"], "RuntimeError")
        self.assertEqual(dead_letter["error"], "handler failed")
        self.assertIn('"job-1"', dead_letter["raw_payload"])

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


def test_logger() -> logging.Logger:
    logger = logging.getLogger("worker-consumer-tests")
    logger.disabled = True
    return logger


class FakeRedisClient:
    def __init__(self, items: list[tuple[bytes | str, bytes | str]]) -> None:
        self.items = list(items)
        self.dead_letters: list[tuple[str, str]] = []

    def blpop(
        self,
        keys: list[str],
        timeout: float = 0,
    ) -> tuple[bytes | str, bytes | str] | None:
        if not self.items:
            return None
        return self.items.pop(0)

    def rpush(self, name: str, value: str) -> int:
        self.dead_letters.append((name, value))
        return len(self.dead_letters)
