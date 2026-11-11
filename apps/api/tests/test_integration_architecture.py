from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

import psycopg
import redis
from app.alpaca import (
    AlpacaCredentials,
    AlpacaPaperTradingGateway,
    StaticAlpacaPaperOrdersGateway,
)
from app.audit_events import MemoryAuditEventStore
from app.config import settings
from app.paper_orders import (
    PostgresPaperOrderStore,
    get_paper_order,
    list_paper_orders,
    submit_paper_order,
)
from app.portfolio import PostgresPortfolioSnapshotStore
from app.schemas import (
    CreateTradeCallRequest,
    OrderPreviewAllocationResponse,
    OrderPreviewGateResponse,
    PaperOrderApprovalRequest,
    PaperOrderApprovalResponse,
    PaperOrderFillResponse,
    PaperOrderPreviewResponse,
    PaperOrderResponse,
    ProviderRequestMetadataResponse,
    TradeCallResponse,
)
from app.trade_calls import (
    DemoTradeCallAdapter,
    PostgresTradeCallStore,
    RedisTradeCallQueueProducer,
    compute_trade_call_for_request,
    enqueue_trade_call,
)
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_market_signals.explanation import (
    ENQUEUE_FAILED,
    mark_explanation_failed,
    mark_explanation_pending,
)

RUN_INTEGRATION = os.getenv("STAKES_RUN_INTEGRATION") == "1"


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Postgres integration tests",
)
class PostgresArchitectureIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        self.account_ids = (
            f"integration-{uuid.uuid4().hex[:24]}",
            f"integration-{uuid.uuid4().hex[:24]}",
        )
        self.redis_url = os.environ["STAKES_TEST_REDIS_URL"]
        self.redis_queue = f"stakes:stream:integration-{uuid.uuid4().hex}"

    def tearDown(self) -> None:
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                for account_id in self.account_ids:
                    cursor.execute(
                        "delete from worker_jobs where platform_account_id = %s",
                        (account_id,),
                    )
                    cursor.execute(
                        "delete from provider_requests where platform_account_id = %s",
                        (account_id,),
                    )
                    cursor.execute(
                        "delete from audit_events where platform_account_id = %s",
                        (account_id,),
                    )
                    cursor.execute(
                        "delete from paper_orders where platform_account_id = %s",
                        (account_id,),
                    )
                    cursor.execute(
                        "delete from decision_runs where platform_account_id = %s",
                        (account_id,),
                    )
        redis.Redis.from_url(self.redis_url).delete(self.redis_queue)

    def test_api_producer_publishes_worker_contract_to_redis(self) -> None:
        account_id = self.account_ids[0]
        account_context = SimpleNamespace(
            actor=SimpleNamespace(user_id="integration-user"),
            correlation_id="integration-correlation",
            environment="paper",
            require_platform_account=lambda requested: self.assertEqual(
                requested, account_id
            ),
        )
        with (
            patch("app.trade_calls.validate_asset"),
            patch("app.trade_calls.get_risk_policy"),
            patch(
                "app.portfolio.default_portfolio_snapshot_store",
                return_value=PostgresPortfolioSnapshotStore(self.database_url),
            ),
            patch.object(settings, "trade_call_queue_name", self.redis_queue),
        ):
            queued = enqueue_trade_call(
                account_id,
                CreateTradeCallRequest(ticker="NVDA"),
                queue_producer=RedisTradeCallQueueProducer(self.redis_url),
                account_context=account_context,
            )

        entries = redis.Redis.from_url(self.redis_url).xrange(self.redis_queue)
        self.assertEqual(len(entries), 1)
        envelope = json.loads(entries[0][1][b"payload"])
        self.assertEqual(envelope["job_id"], queued.job_id)
        self.assertEqual(envelope["platform_account_id"], account_id)
        self.assertEqual(envelope["requested_by_user_id"], "integration-user")
        self.assertEqual(envelope["payload"]["kind"], "verified_trade_call")
        self.assertEqual(
            envelope["payload"]["account_inputs"]["position"],
            {"quantity": None, "as_of": None},
        )

    def test_queued_trade_call_for_four_letter_ticker_persists_through_worker(
        self,
    ) -> None:
        account_id = self.account_ids[0]
        account_context = SimpleNamespace(
            actor=SimpleNamespace(user_id="integration-user"),
            correlation_id="integration-correlation",
            environment="paper",
            connected_financial_account_id=None,
            require_platform_account=lambda requested: None,
        )
        with (
            patch("app.trade_calls.validate_asset"),
            patch("app.trade_calls.get_risk_policy"),
            patch(
                "app.portfolio.default_portfolio_snapshot_store",
                return_value=PostgresPortfolioSnapshotStore(self.database_url),
            ),
            patch.object(settings, "trade_call_queue_name", self.redis_queue),
        ):
            queued = enqueue_trade_call(
                account_id,
                CreateTradeCallRequest(ticker="AAPL"),
                queue_producer=RedisTradeCallQueueProducer(self.redis_url),
                account_context=account_context,
            )

        worker = _run_worker_consumer(
            queue=self.redis_queue,
            database_url=self.database_url,
            redis_url=self.redis_url,
        )
        self.assertEqual(worker.returncode, 0, worker.stderr)

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select status, attempts from worker_jobs where id = %s",
                    (queued.job_id,),
                )
                job_row = cursor.fetchone()
                cursor.execute(
                    "select decision_payload from decision_runs where id = %s",
                    (queued.run_id,),
                )
                decision_row = cursor.fetchone()
        self.assertEqual(job_row, ("succeeded", 1))
        self.assertIsNotNone(decision_row)
        self.assertLessEqual(len(queued.job_id), 64)
        trade_call = decision_row[0]["trade_call"]
        self.assertEqual(trade_call["ticker"], "AAPL")
        self.assertEqual(trade_call["final_call"], "DATA_REJECTED")

    def test_trade_call_replace_applies_only_to_the_expected_payload(self) -> None:
        account_id = self.account_ids[0]
        request = CreateTradeCallRequest(ticker="NVDA")
        with (
            patch("app.trade_calls.validate_asset"),
            patch("app.trade_calls.get_risk_policy"),
            patch(
                "app.portfolio.default_portfolio_snapshot_store",
                return_value=PostgresPortfolioSnapshotStore(self.database_url),
            ),
        ):
            computation = compute_trade_call_for_request(
                account_id, request, market=DemoTradeCallAdapter().sources()
            )
        template = TradeCallResponse.model_validate(computation.payload)
        pending = TradeCallResponse.model_validate(
            mark_explanation_pending(computation.payload)
        )
        failed = TradeCallResponse.model_validate(
            mark_explanation_failed(pending.model_dump(mode="json"), ENQUEUE_FAILED)
        )
        store = PostgresTradeCallStore(self.database_url)
        store.upsert(pending, request)

        self.assertFalse(store.replace(template, failed))
        self.assertEqual(store.get(account_id, pending.run_id), pending)
        self.assertTrue(store.replace(pending, failed))
        self.assertEqual(store.get(account_id, pending.run_id), failed)
        self.assertFalse(store.replace(pending, template))

    def test_paper_order_submission_is_concurrent_and_idempotent(self) -> None:
        account_id = self.account_ids[0]
        preview = self._paper_order_preview(account_id)
        store = PostgresPaperOrderStore(self.database_url)
        gateway = StaticAlpacaPaperOrdersGateway()
        audit_store = MemoryAuditEventStore()
        approval = PaperOrderApprovalRequest(
            preview_id=preview.preview_id,
            approver_user_id="integration-user",
            approved_at="2026-05-13T15:35:00Z",
        )

        def submit() -> PaperOrderResponse:
            return submit_paper_order(
                platform_account_id=account_id,
                strategy_id=preview.strategy_id,
                request=approval,
                actor_user_id="integration-user",
                preview_builder=lambda *_args, **_kwargs: preview,
                store=store,
                audit_store=audit_store,
                gateway=gateway,
            )

        with (
            patch(
                "app.paper_orders.get_platform_account",
                return_value=SimpleNamespace(kill_switch="inactive"),
            ),
            patch(
                "app.paper_orders.ensure_strategy_can_execute",
                return_value=SimpleNamespace(lifecycle="approved"),
            ),
            patch(
                "app.paper_orders.get_current_portfolio",
                return_value=SimpleNamespace(
                    broker_capabilities=["order_submit", "paper_trading"]
                ),
            ),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            results = list(executor.map(lambda _index: submit(), range(2)))

        self.assertEqual(results[0].paper_order_id, results[1].paper_order_id)
        self.assertEqual(results[0].client_order_id, results[1].client_order_id)
        self.assertEqual(len(gateway.submitted_orders), 1)
        self.assertEqual(len(store.list_for_account(account_id)), 1)

    def test_paper_order_repository_and_api_reads_are_account_scoped(self) -> None:
        account_id, other_account_id = self.account_ids
        store = PostgresPaperOrderStore(self.database_url)
        first = self._paper_order(account_id, "shared-client-order")
        second = self._paper_order(other_account_id, "shared-client-order")
        store.upsert(first)
        store.upsert(second)

        self.assertEqual(list_paper_orders(account_id, store=store), [first])
        self.assertEqual(list_paper_orders(other_account_id, store=store), [second])
        self.assertEqual(
            get_paper_order(account_id, first.paper_order_id, store=store),
            first,
        )
        with self.assertRaises(HTTPException) as error:
            get_paper_order(other_account_id, first.paper_order_id, store=store)
        self.assertEqual(error.exception.status_code, 404)

    def test_alpaca_adapter_classifies_provider_failures_without_network_calls(
        self,
    ) -> None:
        gateway = AlpacaPaperTradingGateway(
            AlpacaCredentials(
                api_key="paper-key",
                api_secret="paper-secret",
                api_url="https://paper.example.test",
            )
        )

        class Response:
            def __init__(self, body: bytes) -> None:
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *_args) -> None:
                return None

            def read(self) -> bytes:
                return self.body

        failures = (
            (TimeoutError(), "ALPACA_REQUEST_UNAVAILABLE", 503),
            (
                HTTPError(
                    "https://paper.example.test/v2/orders",
                    429,
                    "rate limited",
                    {},
                    None,
                ),
                "ALPACA_REQUEST_FAILED",
                502,
            ),
            (Response(b"[]"), "ALPACA_RESPONSE_INVALID", 502),
        )
        for provider_failure, code, status_code in failures:
            def provider_call(request, failure=provider_failure, **_kwargs):
                if isinstance(failure, Exception):
                    raise failure
                if request.get_method() == "GET":
                    raise HTTPError(
                        request.full_url,
                        404,
                        "order not found",
                        {},
                        None,
                    )
                return failure

            with self.subTest(code=code), patch(
                "app.alpaca.urlopen", side_effect=provider_call
            ):
                with self.assertRaises(HTTPException) as error:
                    gateway.submit_order(
                        client_order_id=f"co-{code.lower()}",
                        symbol="AAPL",
                        side="buy",
                        notional=100,
                    )
            self.assertEqual(error.exception.status_code, status_code)
            detail = error.exception.detail
            self.assertEqual(detail["code"], code)

    def _paper_order_preview(self, account_id: str) -> PaperOrderPreviewResponse:
        return PaperOrderPreviewResponse(
            preview_id=f"preview-{uuid.uuid4().hex}",
            platform_account_id=account_id,
            strategy_id="strategy-integration",
            strategy_version_id="strategy-version-integration",
            strategy_policy_version=1,
            decision_id="decision-integration",
            confidence_id="confidence-integration",
            connected_financial_account_id="connected-integration",
            symbol="AAPL",
            side="buy",
            status="approved",
            estimated_notional=100,
            estimated_cash_impact=100,
            projected_cash_balance=99_900,
            projected_cash_allocation_pct=99.9,
            projected_allocation=OrderPreviewAllocationResponse(
                symbol="AAPL",
                current_allocation_pct=0,
                projected_allocation_pct=0.1,
                target_allocation_pct=10,
            ),
            gates=[
                OrderPreviewGateResponse(
                    gate=gate,
                    status="passed",
                    reason_codes=[],
                )
                for gate in (
                    "decision",
                    "confidence",
                    "portfolio",
                    "account",
                    "cash",
                    "asset",
                    "risk",
                )
            ],
            rejection_reasons=[],
            policy_version=1,
            policy_evaluated_inputs={},
            policy_audit_evidence=[],
            policy_evidence_fingerprint="integration-fingerprint",
            submitted=False,
            created_at="2026-05-13T15:30:00Z",
        )

    def _paper_order(self, account_id: str, client_order_id: str) -> PaperOrderResponse:
        return PaperOrderResponse(
            paper_order_id=f"po-{account_id}",
            client_order_id=client_order_id,
            provider_order_id=f"alpaca-{account_id}",
            platform_account_id=account_id,
            strategy_id="strategy-integration",
            strategy_version_id="strategy-version-integration",
            decision_id="decision-integration",
            preview_id=f"preview-{account_id}",
            confidence_id="confidence-integration",
            connected_financial_account_id=f"connected-{account_id}",
            symbol="AAPL",
            side="buy",
            notional=100,
            status="accepted",
            filled=PaperOrderFillResponse(
                filled_quantity=0,
                average_fill_price=None,
                filled_at=None,
            ),
            risk_check_status="passed",
            gate_summary=[],
            approval=PaperOrderApprovalResponse(
                approval_id=f"approval-{account_id}",
                approver_user_id="integration-user",
                approved_at="2026-05-13T15:35:00Z",
            ),
            provider_request_metadata=[
                ProviderRequestMetadataResponse(
                    provider="ALPACA",
                    provider_environment="paper",
                    request_id=f"request-{account_id}",
                    endpoint="/v2/orders",
                    requested_at="2026-05-13T15:35:00Z",
                    raw_payload_stored=False,
                    source="static_fixture",
                )
            ],
            submitted_at="2026-05-13T15:35:00Z",
            reconciled_at=None,
        )

    def test_migrated_schema_has_tenant_scoped_runtime_tables(self) -> None:
        expected_tables = {
            "strategy_specs",
            "strategy_versions",
            "backtest_runs",
            "paper_orders",
            "provider_requests",
            "audit_events",
            "worker_jobs",
        }
        tenant_tables = {
            "strategy_specs",
            "strategy_versions",
            "backtest_runs",
            "paper_orders",
            "provider_requests",
            "audit_events",
            "worker_jobs",
        }

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select table_name
                    from information_schema.tables
                    where table_schema = 'public'
                      and table_name = any(%s)
                    """,
                    (list(expected_tables),),
                )
                self.assertEqual(
                    expected_tables,
                    {row[0] for row in cursor.fetchall()},
                )
                cursor.execute(
                    """
                    select table_name, is_nullable
                    from information_schema.columns
                    where table_schema = 'public'
                      and column_name = 'platform_account_id'
                      and table_name = any(%s)
                    """,
                    (list(tenant_tables),),
                )
                self.assertEqual(
                    {
                        (table_name, "NO")
                        for table_name in tenant_tables
                    },
                    set(cursor.fetchall()),
                )

    def test_same_request_key_isolated_by_account_and_terminal_is_idempotent(
        self,
    ) -> None:
        request_key = f"integration-request-{uuid.uuid4().hex}"

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                for index, account_id in enumerate(self.account_ids):
                    cursor.execute(
                        """
                        insert into worker_jobs (
                          id, platform_account_id, supabase_user_id,
                          queue_name, job_type, request_key, status, payload
                        ) values (%s, %s, %s, %s, %s, %s, 'succeeded', %s)
                        """,
                        (
                            f"integration-job-{uuid.uuid4().hex}",
                            account_id,
                            f"user-{index}",
                            "stakes:stream:integration",
                            "ai_generation",
                            request_key,
                            Jsonb({"fixture": True, "account": account_id}),
                        ),
                    )

                cursor.execute(
                    """
                    select count(*)
                    from worker_jobs
                    where request_key = %s
                    """,
                    (request_key,),
                )
                self.assertEqual(cursor.fetchone()[0], 2)

                with self.assertRaises(psycopg.errors.UniqueViolation):
                    cursor.execute(
                        """
                        insert into worker_jobs (
                          id, platform_account_id, supabase_user_id,
                          queue_name, job_type, request_key, status, payload
                        ) values (%s, %s, %s, %s, %s, %s, 'queued', %s)
                        """,
                        (
                            f"integration-duplicate-{uuid.uuid4().hex}",
                            self.account_ids[0],
                            "user-duplicate",
                            "stakes:stream:integration",
                            "ai_generation",
                            request_key,
                            Jsonb({"fixture": True}),
                        ),
                    )
                connection.rollback()

    def test_provider_and_audit_failure_evidence_is_account_scoped_and_safe(
        self,
    ) -> None:
        account_id, other_account_id = self.account_ids
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into provider_requests (
                      id, platform_account_id, provider, operation,
                      request_metadata, error_category
                    ) values (%s, %s, 'fixture', 'timeout', %s, 'provider')
                    """,
                    (
                        f"integration-provider-{uuid.uuid4().hex}",
                        account_id,
                        Jsonb({"source": "static_fixture", "retryable": True}),
                    ),
                )
                cursor.execute(
                    """
                    insert into audit_events (
                      id, platform_account_id, event_type, action,
                      resource_type, resource_id, metadata
                    ) values (%s, %s, 'provider_failure', 'retry', %s, %s, %s)
                    """,
                    (
                        f"integration-audit-{uuid.uuid4().hex}",
                        account_id,
                        "provider_request",
                        "fixture-timeout",
                        Jsonb({"category": "provider", "retryable": True}),
                    ),
                )
                cursor.execute(
                    """
                    select count(*)
                    from provider_requests
                    where platform_account_id = %s
                    """,
                    (other_account_id,),
                )
                self.assertEqual(cursor.fetchone()[0], 0)
                cursor.execute(
                    """
                    select metadata->>'category'
                    from audit_events
                    where platform_account_id = %s
                    """,
                    (account_id,),
                )
                self.assertEqual(cursor.fetchone()[0], "provider")


WORKER_CONSUMER_SCRIPT = """
import logging, sys
import redis
from app.consumer import RedisQueueConsumer, default_job_handlers
from app.job_store import PostgresWorkerJobStore
from app.market_calendar import MarketCalendar
from app.trade_calls import (
    PostgresTradeCallMarketInputs, PostgresTradeCallResultStore,
    UnavailableLatestQuoteGateway, VerifiedTradeCallHandler,
)

queue, database_url, redis_url = sys.argv[1:4]
logger = logging.getLogger("integration-worker")
handler = VerifiedTradeCallHandler(
    inputs=PostgresTradeCallMarketInputs(database_url),
    quotes=UnavailableLatestQuoteGateway(),
    calendar=MarketCalendar(),
    store=PostgresTradeCallResultStore(database_url),
    max_attempts=1,
)
consumer = RedisQueueConsumer(
    client=redis.Redis.from_url(redis_url),
    queues=[queue],
    handlers=default_job_handlers(logger, verified_trade_call_handler=handler),
    poll_timeout_seconds=1,
    max_attempts=1,
    consumer_group="integration-trade-call",
    job_store=PostgresWorkerJobStore(database_url),
    logger=logger,
)
assert consumer.poll_once()
"""


def _run_worker_consumer(
    *,
    queue: str,
    database_url: str,
    redis_url: str,
) -> subprocess.CompletedProcess[str]:
    repo_root = Path(__file__).resolve().parents[3]
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            str(repo_root / path)
            for path in (
                "apps/worker",
                "packages/execution-policy",
                "packages/market-signals",
                "packages/notifications",
            "packages/portfolio-rules",
                "packages/runtime-config",
            )
        ),
    }
    return subprocess.run(
        [
            sys.executable,
            "-c",
            WORKER_CONSUMER_SCRIPT,
            queue,
            database_url,
            redis_url,
        ],
        cwd=repo_root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Postgres integration tests",
)
class ScanRunStoreIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        self.account_id = f"integration-scan-{uuid.uuid4().hex[:16]}"

    def tearDown(self) -> None:
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "delete from scan_runs where platform_account_id = %s",
                    (self.account_id,),
                )
                cursor.execute(
                    "delete from account_settings where platform_account_id = %s",
                    (self.account_id,),
                )
                cursor.execute(
                    "delete from market_regime_snapshots "
                    "where feed = 'static' and session_date = '2026-11-06'"
                )

    def test_queued_scan_is_idempotent_account_scoped_and_readable(self) -> None:
        from app.market_regime import PostgresRegimeReader
        from app.scans import PostgresScanRunStore
        from app.schemas import ScanRunResponse

        store = PostgresScanRunStore(self.database_url)
        run = ScanRunResponse(
            scan_run_id=f"scan-{uuid.uuid4().hex}",
            platform_account_id=self.account_id,
            session_date="2026-11-06",
            universe_id="platform_default",
            universe_size=None,
            universe_sources={},
            feed=None,
            regime=None,
            regime_inputs_hash=None,
            max_finalists=10,
            filter_overrides={"min_close": 20.0},
            filters={},
            match_count=None,
            exclusions=[],
            candidates=[],
            finalists=[],
            fan_out=[],
            status="queued",
            error_code=None,
            started_at=None,
            completed_at=None,
            created_at="2026-11-10T14:00:00Z",
        )

        first = store.create_queued(
            run, requested_by_user_id="usr-1", job_id="job-1", request_key="key-1"
        )
        again = store.create_queued(
            run, requested_by_user_id="usr-1", job_id="job-1", request_key="key-1"
        )

        self.assertEqual(first, again)
        self.assertEqual(first.status, "queued")
        self.assertEqual(first.filter_overrides, {"min_close": 20.0})
        self.assertEqual(
            [item.scan_run_id for item in store.list(self.account_id)],
            [run.scan_run_id],
        )
        self.assertIsNone(store.get("integration-other", run.scan_run_id))

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into market_regime_snapshots (
                      id, session_date, feed, spy_close, breadth_symbols,
                      breadth_excluded_null_sma50, regime, inputs_hash,
                      missing_inputs, regime_version, computed_at
                    )
                    values (%s, '2026-11-06', 'static', 600, 3, 1, 'neutral',
                            %s, '["spy_sma_200"]'::jsonb, 1, now())
                    """,
                    (uuid.uuid4().hex, "b" * 64),
                )
        snapshot = PostgresRegimeReader(self.database_url)("2026-11-06")
        self.assertEqual(snapshot.regime, "neutral")
        self.assertEqual(snapshot.missing_inputs, ("spy_sma_200",))
        self.assertEqual(snapshot.breadth_excluded_null_sma50, 1)

    def test_settings_save_keeps_the_recommendation_keys(self) -> None:
        from app.operations import PostgresOperationsStore
        from app.schemas import AccountSettingsResponse

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into account_settings (id, platform_account_id, settings)
                    values (%s, %s, %s)
                    """,
                    (
                        f"settings-{self.account_id}",
                        self.account_id,
                        Jsonb(
                            {
                                "recommendations_enabled": True,
                                "recommendation_watchlist": ["AAPL", "MSFT"],
                                "risk_settings": {"maxSinglePosition": "10%"},
                            }
                        ),
                    ),
                )
        store = PostgresOperationsStore(self.database_url)

        store.upsert_account_settings(
            AccountSettingsResponse(
                platform_account_id=self.account_id,
                decision_settings={"paperOnly": "Yes"},
                risk_settings={"maxSinglePosition": "8%"},
                alpaca_data_settings={},
                confidence_thresholds={},
                cache_ttls={},
                supported_strategy_symbols=["AAPL"],
                raw_debug_payloads_enabled=False,
            )
        )

        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select settings from account_settings "
                    "where platform_account_id = %s",
                    (self.account_id,),
                )
                stored = cursor.fetchone()[0]
        self.assertIs(stored["recommendations_enabled"], True)
        self.assertEqual(stored["recommendation_watchlist"], ["AAPL", "MSFT"])
        self.assertEqual(stored["risk_settings"], {"maxSinglePosition": "8%"})
        self.assertEqual(stored["supported_strategy_symbols"], ["AAPL"])
        self.assertEqual(
            store.get_account_settings(self.account_id).supported_strategy_symbols,
            ["AAPL"],
        )
