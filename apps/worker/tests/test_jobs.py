import unittest

from app.jobs import AccountSyncJob, JobContext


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

    def test_account_sync_job_request_key(self) -> None:
        context = JobContext(
            job_name="account_sync",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )
        job = AccountSyncJob(
            context=context,
            connected_financial_account_id="cfa-paper-lab",
            provider="Alpaca",
            provider_environment="paper",
        )

        self.assertEqual(job.context.queue_name(), "stakes:account_sync")
        self.assertEqual(
            job.request_key(),
            "platform-account-id:cfa-paper-lab:account_sync",
        )
