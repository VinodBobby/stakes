from __future__ import annotations

import json
import os
import unittest
import uuid

import psycopg
import redis
from app.trade_calls import RedisTradeCallQueueProducer
from psycopg.types.json import Jsonb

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
        redis.Redis.from_url(self.redis_url).delete(self.redis_queue)

    def test_api_producer_publishes_worker_contract_to_redis(self) -> None:
        envelope = {
            "schema_version": 1,
            "job_id": f"integration-job-{uuid.uuid4().hex}",
            "job_name": "ai_generation",
            "queue_name": self.redis_queue,
            "platform_account_id": self.account_ids[0],
            "requested_by_user_id": "integration-user",
            "trace_id": "integration-trace",
            "request_key": "integration-request",
            "payload": {"prompt": "static cross-service fixture"},
        }

        RedisTradeCallQueueProducer(self.redis_url).enqueue(
            self.redis_queue,
            envelope,
        )

        entries = redis.Redis.from_url(self.redis_url).xrange(self.redis_queue)
        self.assertEqual(len(entries), 1)
        self.assertEqual(
            json.loads(entries[0][1][b"payload"]),
            envelope,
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
