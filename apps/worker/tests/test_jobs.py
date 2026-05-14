import unittest

from app.jobs import (
    AccountSyncJob,
    BacktestJob,
    JobContext,
    OrderPreviewJob,
    PaperOrderReconcileJob,
    PaperOrderSubmitJob,
)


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

    def test_backtest_job_request_key(self) -> None:
        context = JobContext(
            job_name="backtest",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )
        job = BacktestJob(
            context=context,
            strategy_version_id="strat-aapl-cash-v1",
            symbol="aapl",
            start_date="2021-01-01",
            end_date="2025-12-31",
        )

        self.assertEqual(job.context.queue_name(), "stakes:backtest")
        self.assertEqual(
            job.request_key(),
            "platform-account-id:strat-aapl-cash-v1:AAPL:1Day:backtest",
        )

    def test_order_preview_job_request_key(self) -> None:
        context = JobContext(
            job_name="paper_execution",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )
        job = OrderPreviewJob(
            context=context,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            decision_id="dec-strat-aapl-cash-v1",
            connected_financial_account_id="cfa-paper-lab",
        )

        self.assertEqual(job.context.queue_name(), "stakes:paper_execution")
        self.assertEqual(
            job.request_key(),
            "platform-account-id:strat-aapl-cash-v1:"
            "dec-strat-aapl-cash-v1:order_preview",
        )

    def test_paper_order_submit_job_request_key(self) -> None:
        context = JobContext(
            job_name="paper_execution",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )
        job = PaperOrderSubmitJob(
            context=context,
            strategy_id="strat-aapl-cash",
            strategy_version_id="strat-aapl-cash-v1",
            decision_id="dec-strat-aapl-cash-v1",
            preview_id="op-dec-strat-aapl-cash-v1",
            connected_financial_account_id="cfa-paper-lab",
        )

        self.assertEqual(job.context.queue_name(), "stakes:paper_execution")
        self.assertEqual(
            job.request_key(),
            "platform-account-id:op-dec-strat-aapl-cash-v1:paper_order_submit",
        )

    def test_paper_order_reconcile_job_request_key(self) -> None:
        context = JobContext(
            job_name="paper_execution",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )
        job = PaperOrderReconcileJob(
            context=context,
            paper_order_id="po-op-dec-strat-aapl-cash-v1",
            client_order_id="co-op-dec-strat-aapl-cash-v1",
        )

        self.assertEqual(job.context.queue_name(), "stakes:paper_execution")
        self.assertEqual(
            job.request_key(),
            "platform-account-id:co-op-dec-strat-aapl-cash-v1:paper_order_reconcile",
        )
