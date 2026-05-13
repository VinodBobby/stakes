import unittest

from app.jobs import JobContext


class JobContextTests(unittest.TestCase):
    def test_job_context_queue_name(self) -> None:
        context = JobContext(
            job_name="backtest",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )

        self.assertEqual(context.queue_name(), "stakes:backtest")

    def test_strategy_validation_queue_name(self) -> None:
        context = JobContext(
            job_name="strategy_validation",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )

        self.assertEqual(context.queue_name(), "stakes:strategy_validation")
