import json
import unittest
from types import SimpleNamespace

from app.jobs import (
    AccountSyncJob,
    BacktestJob,
    JobContext,
    OptimizationJob,
    OrderPreviewJob,
    PaperOrderReconcileJob,
    PaperOrderSubmitJob,
    UnknownWorkerJobError,
    VerifiedTradeCallJob,
    WorkerJobPayloadError,
    job_queue_class,
    legacy_queue_names,
    parse_worker_job,
    queue_classes_for_profile,
    supported_queue_names,
    worker_job_failure_details,
)
from app.strategy_execution_guard import StrategyExecutionBlockedError
from app.trade_calls import VerifiedTradeCallPayloadError
from stakes_execution_policy import (
    ExecutionPolicyContext,
    evaluate_execution_policy,
)


class JobContextTests(unittest.TestCase):
    def test_legacy_failures_use_safe_messages_and_policy_details(self) -> None:
        error = RuntimeError("api_secret=LEAKED")
        error.error_code = "PROVIDER_REQUEST_FAILED"
        error.failure_category = "provider"
        error.policy_decision = SimpleNamespace(
            as_dict=lambda: {"api_secret": "POLICY_LEAKED", "allowed": False}
        )

        details = worker_job_failure_details(error, retry_scheduled=False)

        self.assertEqual(details["error"], "Worker job failed.")
        self.assertNotIn("LEAKED", repr(details))
        self.assertEqual(details["execution_policy"]["[REDACTED]"], "[REDACTED]")

    def test_policy_evidence_is_retained_on_guard_failures(self) -> None:
        decision = evaluate_execution_policy(
            ExecutionPolicyContext(
                action="scheduled_execution",
                platform_account_id="platform-account-id",
                kill_switch="inactive",
                lifecycle="approved",
                available_capabilities=("order_submit", "paper_trading"),
                required_capabilities=("order_submit", "paper_trading"),
                freshness_status="stale",
                reconciliation_status="reconciled",
                sync_status="succeeded",
                permission_granted=True,
                environment="paper",
                execution_mode="automatic",
                risk_allowed=False,
                risk_reason_codes=("PORTFOLIO_RISK_DATA_NOT_ELIGIBLE",),
            )
        )
        details = worker_job_failure_details(
            StrategyExecutionBlockedError(
                "PORTFOLIO_RISK_DATA_NOT_ELIGIBLE",
                policy_decision=decision,
            ),
            retry_scheduled=False,
        )

        self.assertEqual(
            details["execution_policy"]["reason_code"],
            "PORTFOLIO_STALE_OR_UNRECONCILED",
        )
        self.assertTrue(details["execution_policy"]["audit_evidence"])

    def test_supported_queue_names_are_stable(self) -> None:
        self.assertEqual(
            supported_queue_names(),
            [
                "stakes:stream:account_sync",
                "stakes:stream:ai_generation",
                "stakes:stream:backtest",
                "stakes:stream:connector_sandbox",
                "stakes:stream:contact_import",
                "stakes:stream:data_ingestion",
                "stakes:stream:holdings_review",
                "stakes:stream:market_scan",
                "stakes:stream:notification",
                "stakes:stream:notification_fanout",
                "stakes:stream:optimization",
                "stakes:stream:paper_execution",
                "stakes:stream:plan_outcomes",
                "stakes:stream:pre_open_check",
                "stakes:stream:reconciliation",
                "stakes:stream:strategy_validation",
            ],
        )

    def test_worker_profiles_keep_job_streams_in_separate_classes(self) -> None:
        self.assertEqual(
            supported_queue_names(profile="execution"),
            [
                "stakes:stream:paper_execution",
                "stakes:stream:reconciliation",
            ],
        )
        self.assertEqual(
            supported_queue_names(profile="compute"),
            [
                "stakes:stream:ai_generation",
                "stakes:stream:backtest",
                "stakes:stream:connector_sandbox",
                "stakes:stream:holdings_review",
                "stakes:stream:market_scan",
                "stakes:stream:optimization",
                "stakes:stream:plan_outcomes",
                "stakes:stream:pre_open_check",
                "stakes:stream:strategy_validation",
            ],
        )
        self.assertEqual(
            supported_queue_names(profile="lightweight"),
            [
                "stakes:stream:account_sync",
                "stakes:stream:ai_generation",
                "stakes:stream:connector_sandbox",
                "stakes:stream:contact_import",
                "stakes:stream:data_ingestion",
                "stakes:stream:holdings_review",
                "stakes:stream:market_scan",
                "stakes:stream:notification",
                "stakes:stream:notification_fanout",
                "stakes:stream:paper_execution",
                "stakes:stream:plan_outcomes",
                "stakes:stream:pre_open_check",
                "stakes:stream:reconciliation",
                "stakes:stream:strategy_validation",
            ],
        )
        self.assertEqual(
            supported_queue_names(profile="lean_compute"),
            [
                "stakes:stream:backtest",
                "stakes:stream:optimization",
            ],
        )
        self.assertEqual(
            legacy_queue_names(profile="synchronization"),
            ["stakes:account_sync", "stakes:data_ingestion"],
        )
        self.assertEqual(
            queue_classes_for_profile("all"),
            ("execution", "synchronization", "notifications", "compute"),
        )
        self.assertEqual(
            queue_classes_for_profile("lightweight"),
            ("execution", "synchronization", "notifications", "compute"),
        )
        self.assertEqual(job_queue_class("paper_execution"), "execution")

    def test_parse_worker_job_accepts_context_payload(self) -> None:
        envelope = parse_worker_job(
            b"""
            {
              "id": "job-1",
              "job_name": "backtest",
              "context": {
                "platform_account_id": "platform-account-id",
                "requested_by_user_id": "user-id",
                "trace_id": "trace-id"
              },
              "request_key": "request-key",
              "payload": {"strategy_version_id": "version-id"},
              "attempts": 2
            }
            """
        )

        self.assertEqual(envelope.job_id, "job-1")
        self.assertEqual(envelope.job_name, "backtest")
        self.assertEqual(envelope.queue_name, "stakes:backtest")
        self.assertEqual(envelope.platform_account_id, "platform-account-id")
        self.assertEqual(envelope.requested_by_user_id, "user-id")
        self.assertEqual(envelope.trace_id, "trace-id")
        self.assertEqual(envelope.request_key, "request-key")
        self.assertEqual(envelope.payload, {"strategy_version_id": "version-id"})
        self.assertEqual(envelope.attempts, 2)

    def test_parse_worker_job_accepts_complete_ai_generation_payload(self) -> None:
        envelope = parse_worker_job(
            json.dumps(
                {
                    "id": "job-ai-1",
                    "job_name": "ai_generation",
                    "platform_account_id": "platform-account-id",
                    "requested_by_user_id": "user-id",
                    "trace_id": "trace-ai-1",
                    "payload": {
                        "prompt": "Summarize the paper fixture.",
                        "model": "fixture-model",
                        "input": {"symbol": "AAPL"},
                        "output": {"summary": "Fixture output"},
                    },
                }
            )
        )

        self.assertEqual(envelope.job_name, "ai_generation")
        self.assertEqual(envelope.payload["input"], {"symbol": "AAPL"})
        self.assertEqual(envelope.payload["output"], {"summary": "Fixture output"})

    def test_parse_worker_job_preserves_delivery_metadata(self) -> None:
        envelope = parse_worker_job(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": "job-1",
                    "job_name": "backtest",
                    "platform_account_id": "platform-account-id",
                    "requested_by_user_id": "user-id",
                    "trace_id": "trace-id",
                    "correlation_id": "correlation-id",
                    "payload": {"strategy_version_id": "version-id"},
                }
            )
        )

        self.assertEqual(envelope.schema_version, 1)
        self.assertEqual(envelope.effective_correlation_id, "correlation-id")

    def test_worker_envelope_exposes_validated_account_context(self) -> None:
        envelope = parse_worker_job(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": "job-1",
                    "job_name": "paper_execution",
                    "platform_account_id": "platform-account-id",
                    "requested_by_user_id": "user-id",
                    "trace_id": "trace-id",
                    "correlation_id": "correlation-id",
                    "environment": "paper",
                    "connected_financial_account_id": "cfa-paper-lab",
                    "payload": {
                        "automation_deployment_id": "deployment-1",
                        "strategy_version_id": "version-id",
                    },
                }
            )
        )

        context = envelope.account_context
        self.assertEqual(context.job_id, "job-1")
        self.assertEqual(context.platform_account_id, "platform-account-id")
        self.assertEqual(context.environment, "paper")
        self.assertEqual(context.connected_financial_account_id, "cfa-paper-lab")
        self.assertEqual(context.correlation_id, "correlation-id")
        context.require_connected_financial_account("cfa-paper-lab")

    def test_parse_worker_job_rejects_conflicting_context_identity(self) -> None:
        with self.assertRaises(WorkerJobPayloadError) as error:
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "backtest",
                        "platform_account_id": "account-one",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "context": {
                            "platform_account_id": "account-two",
                            "requested_by_user_id": "user-id",
                            "trace_id": "trace-id",
                        },
                    }
                )
            )
        self.assertIn("platform_account_id", str(error.exception))

    def test_parse_worker_job_rejects_conflicting_aliases(self) -> None:
        for aliases in (
            {"id": "job-one", "job_id": "job-two"},
            {"type": "backtest", "job_name": "notification"},
        ):
            with self.subTest(aliases=aliases):
                payload = {
                    "id": "job-1",
                    "job_name": "backtest",
                    "platform_account_id": "platform-account-id",
                    "requested_by_user_id": "user-id",
                    "trace_id": "trace-id",
                    **aliases,
                }
                with self.assertRaises(WorkerJobPayloadError):
                    parse_worker_job(json.dumps(payload))

    def test_parse_worker_job_rejects_unknown_payload_fields(self) -> None:
        with self.assertRaises(WorkerJobPayloadError):
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "paper_execution",
                        "platform_account_id": "platform-account-id",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "payload": {"untrusted_command": "execute"},
                    }
                )
            )

    def test_parse_worker_job_rejects_conflicting_payload_account_identity(
        self,
    ) -> None:
        with self.assertRaises(WorkerJobPayloadError) as error:
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "backtest",
                        "platform_account_id": "account-one",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "environment": "paper",
                        "payload": {
                            "platform_account_id": "account-two",
                            "environment": "paper",
                        },
                    }
                )
            )
        self.assertIn(
            "payload platform_account_id conflicts",
            str(error.exception),
        )

    def test_job_context_builds_account_context(self) -> None:
        context = JobContext(
            job_name="paper_execution",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
            environment="paper",
            connected_financial_account_id="cfa-paper-lab",
        )

        worker_context = context.account_context("job-1")
        self.assertEqual(worker_context.platform_account_id, "platform-account-id")
        self.assertEqual(
            worker_context.connected_financial_account_id,
            "cfa-paper-lab",
        )

    def test_parse_worker_job_rejects_invalid_schema_version(self) -> None:
        with self.assertRaises(WorkerJobPayloadError) as context:
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "backtest",
                        "platform_account_id": "platform-account-id",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "schema_version": 0,
                    }
                )
            )
        self.assertEqual(context.exception.error_code, "JOB_MALFORMED")

    def test_parse_worker_job_rejects_unsupported_schema_version(self) -> None:
        with self.assertRaises(WorkerJobPayloadError) as context:
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "backtest",
                        "platform_account_id": "platform-account-id",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "schema_version": 2,
                    }
                )
            )
        self.assertEqual(context.exception.error_code, "JOB_MALFORMED")

    def test_parse_worker_job_rejects_unknown_job_name(self) -> None:
        with self.assertRaises(UnknownWorkerJobError) as context:
            parse_worker_job(
                """
                {
                  "id": "job-1",
                  "job_name": "unsupported",
                  "platform_account_id": "platform-account-id",
                  "requested_by_user_id": "user-id",
                  "trace_id": "trace-id"
                }
                """
            )
        self.assertEqual(context.exception.error_code, "JOB_UNKNOWN")

    def test_parse_worker_job_rejects_missing_fields_as_malformed(self) -> None:
        with self.assertRaises(WorkerJobPayloadError) as context:
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "backtest",
                        "platform_account_id": "platform-account-id",
                        "requested_by_user_id": "user-id",
                    }
                )
            )
        self.assertEqual(context.exception.error_code, "JOB_MALFORMED")

    def test_parse_worker_job_rejects_invalid_attempts_as_malformed(self) -> None:
        with self.assertRaises(WorkerJobPayloadError) as context:
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "backtest",
                        "platform_account_id": "platform-account-id",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "attempts": -1,
                    }
                )
            )
        self.assertEqual(context.exception.error_code, "JOB_MALFORMED")

    def test_parse_worker_job_rejects_invalid_field_types_as_malformed(self) -> None:
        for key, value in (
            ("context", []),
            ("payload", []),
            ("queue_name", 42),
            ("request_key", 42),
        ):
            with self.subTest(key=key):
                payload = {
                    "id": "job-1",
                    "job_name": "backtest",
                    "platform_account_id": "platform-account-id",
                    "requested_by_user_id": "user-id",
                    "trace_id": "trace-id",
                    key: value,
                }
                with self.assertRaises(WorkerJobPayloadError) as context:
                    parse_worker_job(json.dumps(payload))
                self.assertEqual(context.exception.error_code, "JOB_MALFORMED")

    def test_parse_worker_job_rejects_invalid_utf8_as_malformed(self) -> None:
        with self.assertRaises(WorkerJobPayloadError) as context:
            parse_worker_job(b"\xff")
        self.assertEqual(context.exception.error_code, "JOB_MALFORMED")

    def test_parse_worker_job_rejects_invalid_typed_payload_before_dispatch(
        self,
    ) -> None:
        with self.assertRaises(VerifiedTradeCallPayloadError):
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "strategy_validation",
                        "platform_account_id": "platform-account-id",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "payload": {
                            "kind": "verified_trade_call",
                            "run_id": "run-1",
                            "ticker": "BAD!",
                            "timeframe": "swing",
                            "strategy_type": "long_only",
                            "minimum_rr": 2,
                            "risk_per_trade_pct": 0.5,
                            "max_spread_pct": 0.5,
                            "minimum_liquidity": 1_000_000,
                        },
                    }
                )
            )

    def test_parse_worker_job_rejects_unknown_typed_payload_fields(self) -> None:
        with self.assertRaises(VerifiedTradeCallPayloadError):
            parse_worker_job(
                json.dumps(
                    {
                        "id": "job-1",
                        "job_name": "strategy_validation",
                        "platform_account_id": "platform-account-id",
                        "requested_by_user_id": "user-id",
                        "trace_id": "trace-id",
                        "payload": {
                            "kind": "verified_trade_call",
                            "run_id": "run-1",
                            "ticker": "NVDA",
                            "timeframe": "swing",
                            "strategy_type": "long_only",
                            "minimum_rr": 2,
                            "risk_per_trade_pct": 0.5,
                            "max_spread_pct": 0.5,
                            "minimum_liquidity": 1_000_000,
                            "unexpected": True,
                        },
                    }
                )
            )

    def test_parse_worker_job_rejects_invalid_optional_typed_fields(self) -> None:
        cases = (
            ("account_sync", {"provider": "alpaca", "provider_environment": 7}),
            ("backtest", {"strategy_version_id": "version-1", "timeframe": []}),
            ("data_ingestion", {"symbol": "AAPL", "symbols": ["AAPL", 7]}),
            (
                "paper_execution",
                {
                    "automation_deployment_id": "deployment-1",
                    "strategy_version_id": "version-1",
                    "strategy_policy_version": [],
                },
            ),
            (
                "paper_execution",
                {
                    "automation_deployment_id": "deployment-1",
                    "strategy_version_id": "version-1",
                    "caps": {
                        "max_notional_per_order": 100,
                        "max_daily_notional": 1000,
                    },
                },
            ),
        )
        for job_name, job_payload in cases:
            with self.subTest(job_name=job_name, job_payload=job_payload):
                with self.assertRaises(WorkerJobPayloadError):
                    parse_worker_job(
                        json.dumps(
                            {
                                "id": "job-1",
                                "job_name": job_name,
                                "platform_account_id": "platform-account-id",
                                "requested_by_user_id": "user-id",
                                "trace_id": "trace-id",
                                "payload": job_payload,
                            }
                        )
                    )

    def test_parse_worker_job_accepts_empty_retryable_verifier_fields(self) -> None:
        envelope = parse_worker_job(
            json.dumps(
                {
                    "id": "job-1",
                    "job_name": "strategy_validation",
                    "platform_account_id": "platform-account-id",
                    "requested_by_user_id": "user-id",
                    "trace_id": "trace-id",
                    "payload": {
                        "kind": "verified_trade_call",
                        "run_id": "run-1",
                        "ticker": "NVDA",
                        "timeframe": "swing",
                        "strategy_type": "long_only",
                        "minimum_rr": 2,
                        "risk_per_trade_pct": 0.5,
                        "max_spread_pct": 0.5,
                        "minimum_liquidity": 1_000_000,
                        "retryable_verifier_fields": [],
                    },
                }
            )
        )

        self.assertEqual(envelope.payload["retryable_verifier_fields"], [])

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

    def test_optimization_job_request_key(self) -> None:
        context = JobContext(
            job_name="optimization",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )
        job = OptimizationJob(
            context=context,
            optimization_run_id="opt-strat-aapl-cash-v1",
            strategy_version_id="strat-aapl-cash-v1",
        )

        self.assertEqual(job.context.queue_name(), "stakes:optimization")
        self.assertEqual(
            job.request_key(),
            "platform-account-id:opt-strat-aapl-cash-v1:optimization",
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

    def test_verified_trade_call_job_request_key_and_payload(self) -> None:
        context = JobContext(
            job_name="strategy_validation",
            platform_account_id="platform-account-id",
            requested_by_user_id="user-id",
            trace_id="trace-id",
        )
        job = VerifiedTradeCallJob(
            context=context,
            run_id="tc-platform-account-id-nvda-20260621",
            ticker="nvda",
            minimum_rr=2.5,
            retryable_verifier_fields=("market_data",),
        )

        self.assertEqual(job.context.queue_name(), "stakes:strategy_validation")
        self.assertEqual(
            job.request_key(),
            "platform-account-id:tc-platform-account-id-nvda-20260621:"
            "verified_trade_call",
        )
        self.assertEqual(
            job.payload(),
            {
                "kind": "verified_trade_call",
                "run_id": "tc-platform-account-id-nvda-20260621",
                "ticker": "NVDA",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2.5,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
                "retryable_verifier_fields": ["market_data"],
            },
        )
