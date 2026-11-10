from __future__ import annotations

import json
import os
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Barrier
from typing import Any

import psycopg
import redis
from app.consumer import JobHandlerRegistration, RedisQueueConsumer
from app.job_store import PostgresWorkerJobStore
from app.jobs import WorkerJobEnvelope, parse_worker_job
from app.market_data_ingestion import (
    MarketFeatureRow,
    MarketInputSnapshot,
    PostgresMarketFeatureRepository,
)
from app.plan_outcomes import PlanOutcomeHandler, PostgresPlanOutcomeRepository
from psycopg.types.json import Jsonb
from stakes_market_signals import DailyBar, compute_daily_features, snapshot_key
from stakes_market_signals.outcomes import CalibrationAggregate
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


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Redis/Postgres integration tests",
)
class MarketScanIntegrationTests(unittest.TestCase):
    """Ingestion, regime, scheduled scan, persistence, and fan-out end to end."""

    SESSION = "2026-11-10"

    def setUp(self) -> None:
        from datetime import UTC, date, datetime

        from app.market_calendar import static_sessions_between
        from psycopg.types.json import Jsonb

        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        self.redis_client = redis.Redis.from_url(
            os.environ["STAKES_TEST_REDIS_URL"],
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        self.account_id = f"integration-scan-{uuid.uuid4().hex[:16]}"
        self.trade_call_queue = f"stakes:stream:integration-{uuid.uuid4().hex}"
        self.now = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)
        self.days = [
            session.session_date.isoformat()
            for session in static_sessions_between(
                date(2025, 6, 1), date.fromisoformat(self.SESSION)
            )
        ][-280:]
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "insert into account_settings (id, platform_account_id, settings) "
                    "values (%s, %s, %s)",
                    (
                        f"settings-{self.account_id}",
                        self.account_id,
                        Jsonb(
                            {
                                "recommendations_enabled": True,
                                "recommendation_watchlist": ["MSFT"],
                            }
                        ),
                    ),
                )
                cursor.execute(
                    "insert into risk_policy_versions "
                    "(id, platform_account_id, version_number, status, policy) "
                    "values (%s, %s, 1, 'active', %s)",
                    (
                        f"risk-{self.account_id}",
                        self.account_id,
                        Jsonb(
                            {
                                "platform_account_id": self.account_id,
                                "no_margin": True,
                                "paper_only": True,
                                "no_shorting": True,
                                "no_options": True,
                                "max_single_position_pct": 10,
                                "cash_buffer_pct": 5,
                                "max_strategy_allocation_pct": 25,
                                "max_strategy_drawdown_pct": 20,
                                "data_freshness_tolerance_minutes": 15,
                                "confidence_threshold": 40,
                            }
                        ),
                    ),
                )

    def tearDown(self) -> None:
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                for table in (
                    "scan_runs",
                    "audit_events",
                    "account_settings",
                    "risk_policy_versions",
                ):
                    cursor.execute(
                        f"delete from {table} where platform_account_id = %s",
                        (self.account_id,),
                    )
                cursor.execute(
                    "delete from market_daily_features where feed = 'static' "
                    "and session_date = %s and symbol in ('SPY', 'MSFT')",
                    (self.SESSION,),
                )
                cursor.execute(
                    "delete from market_regime_snapshots where feed = 'static' "
                    "and session_date = %s",
                    (self.SESSION,),
                )
        for stream in ("stakes:stream:market_scan", self.trade_call_queue):
            for entry_id, fields in self.redis_client.xrange(stream):
                if self.account_id.encode() in fields.get(b"payload", b""):
                    self.redis_client.xdel(stream, entry_id)
        markers = list(
            self.redis_client.scan_iter(match=f"stakes:market-scan:*{self.account_id}*")
        )
        if markers:
            self.redis_client.delete(*markers)
        self.redis_client.close()

    def test_scheduled_scan_persists_run_and_fans_out_once(self) -> None:
        from app.alpaca import AlpacaBarRecord, StaticAlpacaHistoricalBarsGateway
        from app.market_calendar import MarketCalendar
        from app.market_data_ingestion import (
            DataIngestionHandler,
            PostgresMarketFeatureRepository,
            PostgresMarketRegimeRepository,
        )
        from app.market_scan import (
            AssetValidation,
            MarketScanHandler,
            MarketScanScheduler,
            PostgresMarketScanStore,
            PostgresScanAccountSource,
            PostgresScanMarketInputs,
            TradeCallFanOut,
            market_scan_audit_event,
        )
        from stakes_market_signals.setup_fixtures import pullback_trend_bars

        def records(symbol, bars):
            return [
                AlpacaBarRecord(
                    symbol=symbol,
                    timestamp=f"{bar.session_date}T05:00:00Z",
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                )
                for bar in bars
            ]

        class Assets:
            def validate(self, symbol):
                return AssetValidation("2026-11-10T21:59:00Z", f"assets-{symbol}")

        accounts = PostgresScanAccountSource(self.database_url)
        self.assertIn(self.account_id, accounts.enabled_accounts())
        scheduled: list[str] = []
        scheduler = MarketScanScheduler(
            queue_client=self.redis_client,
            accounts=accounts,
            universe_id="platform_default",
        )

        def post_ingestion(session, snapshot):
            scheduled.append(session)
            return scheduler.enqueue_for_session(session, snapshot)

        ingestion = DataIngestionHandler(
            repository=PostgresMarketFeatureRepository(self.database_url),
            gateway=StaticAlpacaHistoricalBarsGateway(
                {
                    "SPY": records("SPY", pullback_trend_bars(self.days, start=300.0)),
                    "MSFT": records("MSFT", pullback_trend_bars(self.days)),
                }
            ),
            calendar=MarketCalendar(),
            feed="iex",
            now=lambda: self.now,
            regime_repository=PostgresMarketRegimeRepository(self.database_url),
            post_ingestion=post_ingestion,
        )
        ingest = ingestion(
            parse_worker_job(
                json.dumps(
                    {
                        "schema_version": 1,
                        "job_id": "job-ingest",
                        "job_name": "data_ingestion",
                        "platform_account_id": "integration-market",
                        "requested_by_user_id": "system",
                        "trace_id": "trace-ingest",
                        "payload": {"universe_id": "platform_default"},
                    }
                )
            )
        )
        self.assertEqual(scheduled, [self.SESSION])
        self.assertGreaterEqual(ingest["market_scans_enqueued"], 1)

        scan_jobs = [
            parse_worker_job(fields[b"payload"])
            for _entry, fields in self.redis_client.xrange("stakes:stream:market_scan")
            if self.account_id.encode() in fields[b"payload"]
        ]
        self.assertEqual(len(scan_jobs), 1)
        self.assertEqual(
            scan_jobs[0].request_key, f"{self.account_id}:market-scan:{self.SESSION}"
        )

        handler = MarketScanHandler(
            market=PostgresScanMarketInputs(self.database_url),
            accounts=accounts,
            store=PostgresMarketScanStore(self.database_url),
            fan_out=TradeCallFanOut(
                queue_client=self.redis_client,
                assets=Assets(),
                queue_name=self.trade_call_queue,
            ),
            calendar=MarketCalendar(),
            now=lambda: self.now,
        )
        first = handler(scan_jobs[0])
        second = handler(scan_jobs[0])

        self.assertEqual(first["scan_run_id"], second["scan_run_id"])
        self.assertEqual(second["fan_out"]["enqueued"], 0)
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select status, regime, universe_size, match_count, finalists, "
                    "jsonb_array_length(exclusions), fan_out "
                    "from scan_runs where platform_account_id = %s",
                    (self.account_id,),
                )
                rows = cursor.fetchall()
                cursor.execute(
                    "select count(*) from audit_events where platform_account_id = %s "
                    "and action = 'market_scan.completed'",
                    (self.account_id,),
                )
                audits = cursor.fetchone()[0]
        self.assertEqual(len(rows), 1)
        status, regime, universe_size, match_count, finalists, excluded, fan_out = (
            rows[0]
        )
        self.assertEqual(status, "completed")
        self.assertNotEqual(regime, "not_configured")
        self.assertEqual(match_count, 1)
        self.assertEqual(finalists, ["MSFT"])
        self.assertEqual(excluded, universe_size - 1)
        self.assertEqual([item["status"] for item in fan_out], ["duplicate"])
        self.assertEqual(audits, 1)
        trade_jobs = [
            parse_worker_job(fields[b"payload"])
            for _entry, fields in self.redis_client.xrange(self.trade_call_queue)
        ]
        self.assertEqual(
            [job.request_key for job in trade_jobs],
            [f"{self.account_id}:{first['scan_run_id']}:MSFT"],
        )
        self.assertEqual(trade_jobs[0].payload["scan_run_id"], first["scan_run_id"])

        store = PostgresMarketScanStore(self.database_url)
        stored = store.completed(self.account_id, first["scan_run_id"])
        racing = {
            **stored,
            "session_date": stored["session_date"].isoformat(),
            "started_at": "2026-11-10T23:00:00Z",
            "completed_at": "2026-11-10T23:00:01Z",
            "finalists": [],
            "candidates": [],
        }
        kept = store.save_completed(racing, market_scan_audit_event(racing))
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select count(*) from audit_events where platform_account_id = %s "
                    "and action = 'market_scan.completed'",
                    (self.account_id,),
                )
                self.assertEqual(cursor.fetchone()[0], 1)
        self.assertEqual(kept["finalists"], ["MSFT"])
        self.assertEqual(kept["completed_at"], stored["completed_at"])

@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Redis/Postgres integration tests",
)
class PlanOutcomeIntegrationTests(unittest.TestCase):
    """The outcome tracker against the migrated schema."""

    def setUp(self) -> None:
        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        suffix = uuid.uuid4().hex[:8]
        self.account_id = f"acct-po-{suffix}"
        self.symbol = f"P{suffix[:5].upper()}"
        self.plan_id = f"tp-po-{suffix}"
        self.now = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)

    def tearDown(self) -> None:
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "delete from setup_calibration where platform_account_id = %s"
                    " or (source = 'backtest' and parameters_version = 999)",
                    (self.account_id,),
                )
                cursor.execute(
                    "delete from plan_outcomes where platform_account_id = %s",
                    (self.account_id,),
                )

    def test_tracker_writes_immutable_outcomes_and_separate_calibration(
        self,
    ) -> None:
        sessions = self._sessions(31)
        bars = [DailyBar(day, 100, 101, 99, 100, 1_000_000) for day in sessions[:30]]
        bars.append(DailyBar(sessions[30], 100, 106, 96, 97.5, 1_000_000))
        self._store_bars(bars)
        self._store_plan(created_session=sessions[29])
        repository = PostgresPlanOutcomeRepository(self.database_url)
        handler = PlanOutcomeHandler(repository=repository, now=lambda: self.now)

        first = handler(self._envelope())
        second = handler(self._envelope())

        self.assertEqual(first["outcomes_written"], 1)
        self.assertEqual(second["plans_evaluated"], 0)
        self.assertEqual(second["outcomes_written"], 0)
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select outcome, ambiguous_bar, mae_r, regime_at_entry,"
                    " bars_snapshot_hash from plan_outcomes where plan_id = %s",
                    (self.plan_id,),
                )
                outcome, ambiguous, mae_r, regime, snapshot = cursor.fetchone()
                cursor.execute(
                    "select source, n, stop_rate from setup_calibration"
                    " where platform_account_id = %s",
                    (self.account_id,),
                )
                calibration = cursor.fetchall()
        self.assertEqual(outcome, "stopped")
        self.assertTrue(ambiguous)
        self.assertEqual(float(mae_r), 1.0)
        self.assertEqual(regime, "not_configured")
        self.assertIsNotNone(snapshot)
        self.assertEqual(
            [(source, n, float(rate)) for source, n, rate in calibration],
            [("live", 1, 1.0)],
        )
        self.assertIsNone(repository.regime(sessions[29]))

        with self.assertRaisesRegex(psycopg.Error, "immutable"):
            with psycopg.connect(self.database_url) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "update plan_outcomes set outcome = 't1_hit'"
                        " where plan_id = %s",
                        (self.plan_id,),
                    )

        written = repository.replace_backtest_calibration(
            [self._backtest_aggregate()],
            reference={"optimization_run_id": "opt-integration"},
            computed_at=self.now,
        )
        self.assertEqual(written, 1)
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select platform_account_id, n from setup_calibration"
                    " where source = 'backtest' and parameters_version = 999"
                )
                self.assertEqual(cursor.fetchall(), [(None, 120)])
                with self.assertRaises(psycopg.errors.CheckViolation):
                    cursor.execute(
                        "insert into setup_calibration (id, platform_account_id,"
                        " source, setup_type, regime_at_entry, parameters_version,"
                        " n, entered_n, fill_rate, t1_before_stop_rate, stop_rate,"
                        " expired_unfilled_rate, horizon_expiry_rate,"
                        " abandoned_rate, computed_at) values"
                        " ('cal-bad', null, 'live', 'reclaim', 'not_configured',"
                        " 1, 1, 1, 1, 0, 0, 0, 0, 0, now())"
                    )

    def _sessions(self, count: int) -> list[str]:
        days: list[str] = []
        current = date(2026, 9, 14)
        while len(days) < count:
            if current.weekday() < 5:
                days.append(current.isoformat())
            current += timedelta(days=1)
        return days

    def _store_bars(self, bars: list[DailyBar]) -> None:
        snapshot_hash = snapshot_key(
            provider="ALPACA",
            feed="iex",
            adjustment="all",
            symbol=self.symbol,
            bars=bars,
        )
        PostgresMarketFeatureRepository(self.database_url).write(
            [
                MarketFeatureRow(
                    provider="ALPACA",
                    feed="iex",
                    adjustment="all",
                    features=compute_daily_features(self.symbol, bars),
                    bars_snapshot_hash=snapshot_hash,
                    benchmark_snapshot_hash=None,
                    request_fingerprint="fingerprint-integration",
                    provider_request_ids=("request-integration",),
                    data_status="fresh",
                    computed_at=self.now,
                )
            ],
            [
                MarketInputSnapshot(
                    snapshot_hash=snapshot_hash,
                    provider="ALPACA",
                    feed="iex",
                    adjustment="all",
                    symbol=self.symbol,
                    bars=tuple(bars),
                )
            ],
        )

    def _store_plan(self, *, created_session: str) -> None:
        created_at = datetime.fromisoformat(f"{created_session}T21:30:00+00:00")
        run_id = f"tc-{self.plan_id}"
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "insert into decision_runs (id, platform_account_id)"
                    " values (%s, %s)",
                    (run_id, self.account_id),
                )
                cursor.execute(
                    """
                    insert into trade_plans (
                      id, platform_account_id, decision_run_id, symbol,
                      setup_type, trigger, entry_low, entry_high,
                      invalidation_price, invalidation_basis, targets, size_hint,
                      event_check, state, valid_until, parameters_version,
                      created_at, updated_at
                    ) values (
                      %s, %s, %s, %s, 'pullback_trend', %s, 100, 101, 97,
                      'PULLBACK_SWING_LOW_MINUS_ATR', %s, '{}'::jsonb,
                      'NOT_CONFIGURED', 'ARMED', %s, 1, %s, %s
                    )
                    """,
                    (
                        self.plan_id,
                        self.account_id,
                        run_id,
                        self.symbol,
                        Jsonb(
                            {"session_date": created_session, "observed_close": 100.0}
                        ),
                        Jsonb(
                            [
                                {"label": "T1", "price": 105.0},
                                {"label": "T2", "price": 110.0},
                            ]
                        ),
                        date.fromisoformat(created_session) + timedelta(days=14),
                        created_at,
                        created_at,
                    ),
                )
                cursor.execute(
                    """
                    insert into trade_plan_events (
                      id, plan_id, platform_account_id, from_state, to_state,
                      reason_code, observed_at
                    ) values (%s, %s, %s, null, 'ARMED', 'PLAN_CREATED', %s)
                    """,
                    (f"tpe-{self.plan_id}", self.plan_id, self.account_id, created_at),
                )

    def _envelope(self) -> WorkerJobEnvelope:
        return WorkerJobEnvelope(
            job_id=f"job-{self.plan_id}",
            job_name="plan_outcomes",
            queue_name="stakes:plan_outcomes",
            platform_account_id=self.account_id,
            requested_by_user_id="user-integration",
            trace_id="trace-integration",
            request_key=f"{self.account_id}:po:plan_outcomes",
            payload={},
        )

    def _backtest_aggregate(self) -> CalibrationAggregate:
        return CalibrationAggregate(
            source="backtest",
            setup_type="reclaim",
            regime_at_entry="not_configured",
            parameters_version=999,
            n=120,
            entered_n=120,
            fill_rate=1.0,
            t1_before_stop_rate=0.5,
            stop_rate=0.4,
            expired_unfilled_rate=0.0,
            horizon_expiry_rate=0.1,
            abandoned_rate=0.0,
            median_mfe_pct=2.0,
            median_mae_pct=1.0,
            median_mfe_r=1.0,
            median_mae_r=0.5,
            window_start="2021-01-04",
            window_end="2025-12-31",
            outcome_counts={"t1_hit": 60, "stopped": 48, "expired": 12},
        )


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Redis/Postgres integration tests",
)
class AiArtifactPersistenceIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        from tests.test_ai_generation import RUN_ID, persisted_runs

        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        self.account_id = f"integration-{uuid.uuid4().hex[:24]}"
        self.run_id = f"tc-{self.account_id}-nvda-20261110"
        trade_call = persisted_runs()[RUN_ID]["decision_payload"]["trade_call"]
        self.trade_call = {
            **trade_call,
            "run_id": self.run_id,
            "platform_account_id": self.account_id,
        }
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into decision_runs (
                      id, platform_account_id, credential_source, status,
                      decision_payload
                    )
                    values (%s, %s, 'none', 'approved', %s)
                    """,
                    (
                        self.run_id,
                        self.account_id,
                        Jsonb(
                            {
                                "kind": "verified_trade_call",
                                "trade_call": self.trade_call,
                            }
                        ),
                    ),
                )

    def tearDown(self) -> None:
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "delete from ai_artifacts where platform_account_id = %s",
                    (self.account_id,),
                )
                cursor.execute(
                    "delete from decision_runs where platform_account_id = %s",
                    (self.account_id,),
                )

    def test_explanation_and_artifact_are_written_together(self) -> None:
        from app.ai_generation import PostgresAiArtifactStore
        from app.ai_provider import FakeAiProvider
        from tests.test_ai_generation import (
            explanation_envelope,
            handler,
            valid_output,
        )

        store = PostgresAiArtifactStore(self.database_url)
        provider = FakeAiProvider([valid_output(self.trade_call)])
        envelope = explanation_envelope(account=self.account_id, run_id=self.run_id)

        result = handler(store, provider)(envelope)
        repeat = handler(store, FakeAiProvider([]))(envelope)

        self.assertEqual(result["status"], "accepted")
        self.assertEqual(repeat["status"], "accepted")
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select decision_run_id, kind, provider, model, prompt_hash,
                           prompt_source_sha, input_hash, output, output_hash,
                           validation_result, rejection_reason, attempts,
                           duration_ms, completed_at >= started_at
                    from ai_artifacts where platform_account_id = %s
                    """,
                    (self.account_id,),
                )
                rows = cursor.fetchall()
                cursor.execute(
                    "select decision_payload from decision_runs where id = %s",
                    (self.run_id,),
                )
                (decision,) = cursor.fetchone()
        self.assertEqual(len(rows), 1)
        (
            run_id,
            kind,
            provider_name,
            model,
            prompt_hash,
            source_sha,
            input_hash,
            output,
            output_hash,
            validation_result,
            rejection_reason,
            attempts,
            duration_ms,
            ordered,
        ) = rows[0]
        self.assertEqual(
            (run_id, kind, provider_name, model, validation_result),
            (
                self.run_id,
                "trade_call_explanation",
                "fake",
                "fixture-model",
                "accepted",
            ),
        )
        self.assertEqual(len(prompt_hash), 64)
        self.assertEqual(len(source_sha), 40)
        self.assertEqual(len(input_hash), 64)
        self.assertEqual(len(output_hash), 64)
        self.assertEqual(output, json.loads(valid_output(self.trade_call)))
        self.assertIsNone(rejection_reason)
        self.assertEqual((attempts, duration_ms, ordered), (1, 250, True))
        explained = decision["trade_call"]
        self.assertNotEqual(explained["trade_thesis"], self.trade_call["trade_thesis"])
        for name in ("final_call", "entry_zone", "stop_loss", "targets", "size_hint"):
            self.assertEqual(explained[name], self.trade_call[name])

    def test_trade_call_replace_applies_only_to_the_expected_payload(self) -> None:
        from app.trade_calls import PostgresTradeCallResultStore
        from stakes_market_signals.explanation import (
            ENQUEUE_FAILED,
            mark_explanation_failed,
            mark_explanation_pending,
        )
        from tests.test_ai_generation import explanation_envelope

        store = PostgresTradeCallResultStore(self.database_url)
        envelope = explanation_envelope(account=self.account_id, run_id=self.run_id)
        pending = mark_explanation_pending(self.trade_call)
        failed = mark_explanation_failed(pending, ENQUEUE_FAILED)
        other_account = explanation_envelope(
            account=f"integration-{uuid.uuid4().hex[:24]}", run_id=self.run_id
        )

        self.assertTrue(store.replace_trade_call(envelope, self.trade_call, pending))
        self.assertFalse(store.replace_trade_call(other_account, pending, failed))
        self.assertFalse(store.replace_trade_call(envelope, self.trade_call, failed))
        self.assertTrue(store.replace_trade_call(envelope, pending, failed))
        with psycopg.connect(self.database_url) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "select decision_payload from decision_runs where id = %s",
                    (self.run_id,),
                )
                (decision,) = cursor.fetchone()
        self.assertEqual(decision["trade_call"], failed)
        self.assertEqual(decision["kind"], "verified_trade_call")
