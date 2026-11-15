from __future__ import annotations

import os
import unittest
import uuid
from datetime import UTC, date, datetime

import psycopg
from app.jobs import parse_worker_job
from app.market_calendar import MarketCalendar
from app.notifications.audience import SystemAudienceMember
from app.notifications.fanout import NotificationFanoutHandler, PostgresFanoutRepository
from app.plan_notifications import (
    STRATEGY_ALERTS_LIST_KEY,
    FanoutPublisher,
    PostgresPlanNotificationStore,
    notify_reposition_proposal,
)
from app.post_ingestion_scheduler import PostgresDailyAccountSource
from app.pre_open_check import PostgresPreOpenRepository, PreOpenCheckHandler
from psycopg.types.json import Jsonb
from stakes_notifications.contacts import email_hash, normalize_email
from tests.test_notifications import notification_settings
from tests.test_pre_open_check import FakeRedis, StaticQuotes, envelope, quote

RUN_INTEGRATION = os.getenv("STAKES_RUN_INTEGRATION") == "1"
NOW = datetime(2026, 11, 10, 14, 5, tzinfo=UTC)


class _Audience:
    def __init__(self, members: list[SystemAudienceMember]) -> None:
        self.members = members

    def is_active_member(self, platform_account_id: str, user_id: str) -> bool:
        return True

    def list_members(self, platform_account_id, *, after, limit):
        return [] if after else list(self.members)


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Postgres integration tests",
)
class DailyWorkflowPostgresTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        suffix = uuid.uuid4().hex[:8]
        self.suffix = suffix
        self.account_id = f"acct-dw-{suffix}"
        self.symbols = {
            name: f"{name[0]}{suffix[:6].upper()}" for name in ("ARM", "GAP", "INV")
        }
        self.snapshot_hash = f"dw-{suffix}"
        self.store = PostgresPlanNotificationStore(self.database_url)
        with self._cursor() as cursor:
            cursor.execute(
                """
                insert into market_input_snapshots (
                  snapshot_hash, provider, feed, adjustment, symbol,
                  first_session, last_session, bar_count, format_version, bars
                )
                values (%s, 'ALPACA', 'iex', 'all', 'SPY', %s, %s, 1, 1, %s)
                """,
                (
                    self.snapshot_hash,
                    date(2026, 11, 9),
                    date(2026, 11, 9),
                    Jsonb([["2026-11-09", "1", "1", "1", "1", 1]]),
                ),
            )
            for symbol in self.symbols.values():
                cursor.execute(
                    """
                    insert into market_daily_features (
                      id, provider, feed, adjustment, symbol, session_date, close,
                      atr_14, bars_used, input_hash, feature_version,
                      bars_snapshot_hash, request_fingerprint, data_status,
                      computed_at
                    )
                    values (
                      %s, 'ALPACA', 'iex', 'all', %s, '2026-11-09', 101, 2, 252,
                      'hash', 1, %s, 'fixture', 'fresh', now()
                    )
                    """,
                    (uuid.uuid4().hex, symbol, self.snapshot_hash),
                )
            self._plan(cursor, "arm", self.symbols["ARM"], "WAITING")
            self._plan(cursor, "gap", self.symbols["GAP"], "ARMED")
            self._plan(cursor, "inv", self.symbols["INV"], "WAITING")
            self._plan(cursor, "exp", f"X{suffix[:6].upper()}", "ARMED", "2026-11-09")

    def tearDown(self) -> None:
        with self._cursor() as cursor:
            cursor.execute(
                "delete from notification_deliveries where platform_account_id = %s",
                (self.account_id,),
            )
            for table in (
                "notifications",
                "notification_broadcasts",
                "list_subscriptions",
                "contacts",
                "subscription_lists",
                "audit_events",
                "account_settings",
                "connected_financial_accounts",
            ):
                cursor.execute(
                    f"delete from {table} where platform_account_id = %s",
                    (self.account_id,),
                )
            cursor.execute(
                "delete from market_daily_features where bars_snapshot_hash = %s",
                (self.snapshot_hash,),
            )
            cursor.execute(
                "delete from market_input_snapshots where snapshot_hash = %s",
                (self.snapshot_hash,),
            )

    def handler(self, redis: FakeRedis) -> PreOpenCheckHandler:
        quotes = {
            self.symbols["ARM"]: quote(101.0),
            self.symbols["GAP"]: quote(104.5),
            self.symbols["INV"]: quote(95.0),
        }
        return PreOpenCheckHandler(
            repository=PostgresPreOpenRepository(self.database_url),
            quotes=StaticQuotes(_DefaultMissing(quotes)),
            calendar=MarketCalendar(),
            notifications=self.store,
            publisher=FanoutPublisher(redis),
            now=lambda: NOW,
        )

    def test_transitions_are_recorded_audited_and_notified_once(self) -> None:
        redis = FakeRedis()
        handler = self.handler(redis)
        handler(envelope())

        self.assertEqual(
            self._states(),
            {
                self._plan_id("arm"): "ARMED",
                self._plan_id("gap"): "GAPPED_ABANDON",
                self._plan_id("inv"): "INVALIDATED",
                self._plan_id("exp"): "EXPIRED",
            },
        )
        first = self._counts()
        self.assertEqual(first, {"events": 4, "audits": 4, "broadcasts": 3})
        with self._cursor() as cursor:
            cursor.execute(
                """
                select b.notification_type, b.status, b.template_key, l.key
                from notification_broadcasts b
                join subscription_lists l on l.id = b.list_id
                where b.platform_account_id = %s
                order by 1
                """,
                (self.account_id,),
            )
            rows = cursor.fetchall()
        self.assertEqual(
            rows,
            [
                (
                    "recommendations.plan_armed",
                    "queued",
                    "system_notice",
                    STRATEGY_ALERTS_LIST_KEY,
                ),
                (
                    "recommendations.plan_gapped_abandon",
                    "queued",
                    "system_notice",
                    STRATEGY_ALERTS_LIST_KEY,
                ),
                (
                    "recommendations.plan_invalidated",
                    "queued",
                    "system_notice",
                    STRATEGY_ALERTS_LIST_KEY,
                ),
            ],
        )
        mine = [
            parse_worker_job(fields["payload"])
            for _, fields in redis.items
            if parse_worker_job(fields["payload"]).platform_account_id
            == self.account_id
        ]
        self.assertEqual(len(mine), 3)

        handler(envelope())

        self.assertEqual(self._counts(), first)
        self.assertEqual(
            sum(
                1
                for _, fields in redis.items
                if parse_worker_job(fields["payload"]).platform_account_id
                == self.account_id
            ),
            3,
        )

    def test_fanout_honours_subscription_preferences_for_plan_alerts(self) -> None:
        redis = FakeRedis()
        self.handler(redis)(envelope())
        members = [
            SystemAudienceMember("user-on", f"on-{self.suffix}@example.com", "On"),
            SystemAudienceMember("user-off", f"off-{self.suffix}@example.com", "Off"),
            SystemAudienceMember("user-all", f"all-{self.suffix}@example.com", "All"),
        ]
        with self._cursor() as cursor:
            cursor.execute(
                """
                select id from subscription_lists
                where platform_account_id = %s and key = %s
                """,
                (self.account_id, STRATEGY_ALERTS_LIST_KEY),
            )
            list_id = cursor.fetchone()[0]
            for member, status in (
                (members[1], "active"),
                (members[2], "unsubscribed_all"),
            ):
                contact_id = uuid.uuid4().hex
                normalized = normalize_email(member.email)
                cursor.execute(
                    """
                    insert into contacts (
                      id, platform_account_id, email, email_normalized,
                      email_hash, user_id, status, source
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, 'user_sync')
                    """,
                    (
                        contact_id,
                        self.account_id,
                        normalized,
                        normalized,
                        email_hash(normalized),
                        member.user_id,
                        status,
                    ),
                )
                if member is members[1]:
                    cursor.execute(
                        """
                        insert into list_subscriptions (
                          list_id, contact_id, platform_account_id, status,
                          last_source, unsubscribed_at
                        )
                        values (%s, %s, %s, 'unsubscribed', 'user_settings', now())
                        """,
                        (list_id, contact_id, self.account_id),
                    )
        fanout = NotificationFanoutHandler(
            repository=PostgresFanoutRepository(self.database_url),
            settings=notification_settings(),
            audience_source=_Audience(members),
        )
        jobs = [
            parse_worker_job(fields["payload"])
            for _, fields in redis.items
            if parse_worker_job(fields["payload"]).platform_account_id
            == self.account_id
        ]
        for job in jobs:
            self.assertEqual(fanout(job)["status"], "dispatched")
            fanout(job)

        with self._cursor() as cursor:
            cursor.execute(
                """
                select c.user_id, d.status, count(*)
                from notifications n
                join notification_deliveries d on d.notification_id = n.id
                join contacts c on c.id = n.contact_id
                where n.platform_account_id = %s
                group by 1, 2
                order by 1
                """,
                (self.account_id,),
            )
            rows = cursor.fetchall()
        self.assertEqual(
            rows,
            [
                ("user-all", "skipped_unsubscribed", 3),
                ("user-off", "skipped_unsubscribed", 3),
                ("user-on", "pending", 3),
            ],
        )

    def test_reposition_broadcast_is_written_once(self) -> None:
        redis = FakeRedis()
        proposal = {
            "id": f"rp-{self.suffix}",
            "platform_account_id": self.account_id,
            "symbol": "AAPL",
            "state": "TRIM",
        }
        publisher = FanoutPublisher(redis)
        created = [
            notify_reposition_proposal(
                store=self.store,
                publisher=publisher,
                proposal=proposal,
                correlation_id=f"hr-{self.suffix}",
            )
            for _ in range(2)
        ]
        self.assertEqual(created, [True, False])
        self.assertEqual(len(redis.items), 1)
        self.assertEqual(self.store.queued(f"hr-{self.suffix}")[0][0], self.account_id)

    def test_daily_account_sources(self) -> None:
        with self._cursor() as cursor:
            cursor.execute(
                """
                insert into account_settings (id, platform_account_id, settings)
                values (%s, %s, %s)
                """,
                (
                    uuid.uuid4().hex,
                    self.account_id,
                    Jsonb({"recommendations_enabled": True}),
                ),
            )
            for connected_id, status in (("cfa-on", "active"), ("cfa-off", "disabled")):
                cursor.execute(
                    """
                    insert into connected_financial_accounts (
                      id, platform_account_id, connected_financial_account_id,
                      provider, provider_environment, nickname, capabilities,
                      status, freshness_status, reconciliation_status, equity,
                      cash, buying_power, account_payload
                    )
                    values (
                      %s, %s, %s, 'alpaca', 'paper', 'Paper', '[]'::jsonb, %s,
                      'fresh', 'reconciled', 0, 0, 0, '{}'::jsonb
                    )
                    """,
                    (uuid.uuid4().hex, self.account_id, connected_id, status),
                )
        source = PostgresDailyAccountSource(self.database_url)

        self.assertIn((self.account_id, "cfa-on"), source.holdings_review_accounts())
        self.assertNotIn(
            (self.account_id, "cfa-off"), source.holdings_review_accounts()
        )
        self.assertIn(self.account_id, source.plan_outcome_accounts())

    def _plan(
        self,
        cursor: psycopg.Cursor,
        name: str,
        symbol: str,
        state: str,
        valid_until: str = "2026-11-20",
    ) -> None:
        run_id = f"tc-dw-{name}-{self.suffix}"
        cursor.execute(
            "insert into decision_runs (id, platform_account_id) values (%s, %s)",
            (run_id, self.account_id),
        )
        cursor.execute(
            """
            insert into trade_plans (
              id, platform_account_id, decision_run_id, symbol, setup_type,
              trigger, entry_low, entry_high, invalidation_price,
              invalidation_basis, targets, size_hint, event_check, state,
              valid_until, parameters_version
            )
            values (
              %s, %s, %s, %s, 'pullback_trend', '{}'::jsonb, 100, 102, 96,
              'PULLBACK_SWING_LOW_MINUS_ATR', '[]'::jsonb, '{}'::jsonb,
              'NOT_CONFIGURED', %s, %s, 1
            )
            """,
            (self._plan_id(name), self.account_id, run_id, symbol, state, valid_until),
        )

    def _plan_id(self, name: str) -> str:
        return f"tp-dw-{name}-{self.suffix}"

    def _states(self) -> dict[str, str]:
        with self._cursor() as cursor:
            cursor.execute(
                "select id, state from trade_plans where platform_account_id = %s",
                (self.account_id,),
            )
            return dict(cursor.fetchall())

    def _counts(self) -> dict[str, int]:
        queries = {
            "events": "select count(*) from trade_plan_events"
            " where platform_account_id = %s",
            "audits": "select count(*) from audit_events"
            " where platform_account_id = %s"
            " and action = 'trade_plan.state_changed'",
            "broadcasts": "select count(*) from notification_broadcasts"
            " where platform_account_id = %s",
        }
        counts = {}
        with self._cursor() as cursor:
            for key, sql in queries.items():
                cursor.execute(sql, (self.account_id,))
                counts[key] = cursor.fetchone()[0]
        return counts

    def _cursor(self):
        return _AutocommitCursor(self.database_url)


class _DefaultMissing(dict):
    def __missing__(self, symbol: str):
        return RuntimeError("QUOTE_NOT_IN_FIXTURE")


class _AutocommitCursor:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def __enter__(self) -> psycopg.Cursor:
        self.connection = psycopg.connect(self.database_url, autocommit=True)
        self.cursor = self.connection.cursor()
        return self.cursor

    def __exit__(self, *exc: object) -> None:
        self.cursor.close()
        self.connection.close()


if __name__ == "__main__":
    unittest.main()
