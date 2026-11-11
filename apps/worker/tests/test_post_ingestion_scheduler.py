import unittest

from app.jobs import parse_worker_job
from app.market_scan import (
    MarketScanScheduler,
    MemoryScanAccountSource,
    ScanAccountContext,
)
from app.post_ingestion_scheduler import (
    MemoryDailyAccountSource,
    PostIngestionScheduler,
    build_plan_outcomes_job,
)

SESSION = "2026-11-10"


class FakeRedis:
    def __init__(self, fail_xadd: bool = False) -> None:
        self.keys: dict[str, str] = {}
        self.items: list[tuple[str, dict[str, str]]] = []
        self.fail_xadd = fail_xadd

    def xlen(self, name):
        return 0

    def eval(self, script, numkeys, *keys_and_args):
        stream, marker = keys_and_args[:numkeys]
        _maxlen, event_id, payload, _ttl = keys_and_args[numkeys:]
        if marker in self.keys:
            return 0
        if self.fail_xadd:
            raise ConnectionError("redis unavailable")
        self.items.append((stream, {"event_id": event_id, "payload": payload}))
        self.keys[marker] = event_id
        return 1


def build(redis: FakeRedis) -> PostIngestionScheduler:
    scans = MarketScanScheduler(
        queue_client=redis,
        accounts=MemoryScanAccountSource(
            {
                "acct-a": ScanAccountContext(
                    {"recommendations_enabled": True}, None, None
                ),
                "acct-b": ScanAccountContext(
                    {"recommendations_enabled": False}, None, None
                ),
            }
        ),
        universe_id="platform_default",
    )
    return PostIngestionScheduler(
        queue_client=redis,
        scans=scans,
        accounts=MemoryDailyAccountSource(
            holdings=[("acct-a", "cfa-2"), ("acct-a", "cfa-1")],
            outcomes=["acct-b", "acct-a"],
        ),
    )


class PostIngestionSchedulerTests(unittest.TestCase):
    def test_publishes_scans_reviews_and_outcomes_with_stable_keys(self) -> None:
        redis = FakeRedis()

        self.assertEqual(build(redis).enqueue_for_session(SESSION), 5)

        jobs = [
            (stream, parse_worker_job(fields["payload"]))
            for stream, fields in redis.items
        ]
        self.assertEqual(
            [(stream, job.job_name, job.request_key) for stream, job in jobs],
            [
                (
                    "stakes:stream:market_scan",
                    "market_scan",
                    f"acct-a:market-scan:{SESSION}",
                ),
                (
                    "stakes:stream:holdings_review",
                    "holdings_review",
                    f"acct-a:cfa-1:{SESSION}:holdings_review",
                ),
                (
                    "stakes:stream:holdings_review",
                    "holdings_review",
                    f"acct-a:cfa-2:{SESSION}:holdings_review",
                ),
                (
                    "stakes:stream:plan_outcomes",
                    "plan_outcomes",
                    f"acct-a:plan-outcomes:{SESSION}",
                ),
                (
                    "stakes:stream:plan_outcomes",
                    "plan_outcomes",
                    f"acct-b:plan-outcomes:{SESSION}",
                ),
            ],
        )
        review = jobs[1][1]
        self.assertEqual(
            review.payload,
            {"connected_financial_account_id": "cfa-1", "session_date": SESSION},
        )
        self.assertEqual(review.connected_financial_account_id, "cfa-1")
        self.assertEqual(review.requested_by_user_id, "system")
        outcome = jobs[3][1]
        self.assertEqual(outcome.payload, {"session_date": SESSION})
        self.assertEqual(outcome.platform_account_id, "acct-a")

    def test_rerun_after_a_retried_ingestion_publishes_nothing(self) -> None:
        redis = FakeRedis()
        scheduler = build(redis)
        scheduler.enqueue_for_session(SESSION)

        self.assertEqual(scheduler.enqueue_for_session(SESSION), 0)
        self.assertEqual(len(redis.items), 5)

    def test_next_session_gets_new_jobs(self) -> None:
        redis = FakeRedis()
        scheduler = build(redis)
        scheduler.enqueue_for_session(SESSION)
        self.assertEqual(scheduler.enqueue_for_session("2026-11-11"), 5)

    def test_failed_publish_does_not_suppress_retry(self) -> None:
        redis = FakeRedis(fail_xadd=True)
        scheduler = build(redis)
        with self.assertRaises(ConnectionError):
            scheduler.enqueue_for_session(SESSION)
        self.assertEqual(redis.keys, {})
        redis.fail_xadd = False
        self.assertEqual(scheduler.enqueue_for_session(SESSION), 5)

    def test_plan_outcomes_job_identity_is_deterministic(self) -> None:
        first = build_plan_outcomes_job(
            platform_account_id="acct", session_date=SESSION
        )
        second = build_plan_outcomes_job(
            platform_account_id="acct", session_date=SESSION
        )
        self.assertEqual(first, second)
        self.assertNotEqual(
            first["job_id"],
            build_plan_outcomes_job(
                platform_account_id="acct", session_date="2026-11-11"
            )["job_id"],
        )


if __name__ == "__main__":
    unittest.main()
