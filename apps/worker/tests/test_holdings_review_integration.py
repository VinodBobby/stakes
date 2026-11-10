from __future__ import annotations

import os
import unittest
import uuid
from datetime import UTC, date, datetime

import psycopg
from app.holdings_review import (
    HoldingsReviewHandler,
    PostgresHoldingsReviewRepository,
)
from app.jobs import WorkerJobEnvelope
from app.market_calendar import MarketCalendar
from psycopg.types.json import Jsonb

RUN_INTEGRATION = os.getenv("STAKES_RUN_INTEGRATION") == "1"
ENTRY = "2026-10-01"


@unittest.skipUnless(
    RUN_INTEGRATION,
    "set STAKES_RUN_INTEGRATION=1 to run Postgres integration tests",
)
class HoldingsReviewPostgresTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        suffix = uuid.uuid4().hex[:8]
        self.account_id = f"acct-hr-{suffix}"
        self.symbol = f"HR{suffix[:6].upper()}"
        self.peers = [f"P{index}{suffix[:6].upper()}" for index in range(5)]
        self.snapshot_hash = f"hr-{suffix}"
        self.strategy_id = f"strat-hr-{suffix}"
        self.repository = PostgresHoldingsReviewRepository(self.database_url)
        with self._cursor() as cursor:
            cursor.execute(
                """
                insert into market_input_snapshots (
                  snapshot_hash, provider, feed, adjustment, symbol,
                  first_session, last_session, bar_count, format_version, bars
                )
                values (%s, 'ALPACA', 'iex', 'all', %s, %s, %s, 1, 1, %s)
                """,
                (
                    self.snapshot_hash,
                    self.symbol,
                    date(2026, 11, 10),
                    date(2026, 11, 10),
                    Jsonb([["2026-11-10", "1", "1", "1", "1", 1]]),
                ),
            )
            for session in MarketCalendar().sessions_between(
                date.fromisoformat(ENTRY), date(2026, 11, 12)
            ):
                close = 120.0 if session.session_date == date(2026, 10, 8) else 100.0
                self._feature(cursor, self.symbol, session.session_date, close, 5.0)
            for index, peer in enumerate(self.peers):
                for session in (date(2026, 11, 10), date(2026, 11, 12)):
                    self._feature(cursor, peer, session, 100.0, index * 2.0)
            cursor.execute(
                """
                insert into strategy_specs (id, platform_account_id, name, objective)
                values (%s, %s, 'Holdings review fixture', 'fixture')
                """,
                (self.strategy_id, self.account_id),
            )
            cursor.execute(
                """
                insert into strategy_versions (
                  id, platform_account_id, strategy_spec_id, version_number,
                  spec_snapshot
                )
                values (%s, %s, %s, 1, '{}'::jsonb)
                """,
                (f"{self.strategy_id}-v1", self.account_id, self.strategy_id),
            )
            cursor.execute(
                """
                insert into automation_deployments (
                  id, platform_account_id, connected_broker_account_id,
                  strategy_version_id, environment, status
                )
                values (%s, %s, 'cfa-a', %s, 'paper', 'active')
                """,
                (f"dep-{suffix}", self.account_id, f"{self.strategy_id}-v1"),
            )
            cursor.execute(
                """
                insert into strategy_policy_versions (
                  id, platform_account_id, strategy_id, strategy_version_id,
                  policy_version, lifecycle_status, policy, owner_user_id
                )
                values (%s, %s, %s, %s, 1, 'active', %s, 'user-1')
                """,
                (
                    f"spv-{suffix}",
                    self.account_id,
                    self.strategy_id,
                    f"{self.strategy_id}-v1",
                    Jsonb(
                        {
                            "position_size_by_symbol": {self.symbol: 20},
                            "execution_rules": {
                                "rebalance": {"drift_threshold_pct": 5}
                            },
                        }
                    ),
                ),
            )

    def tearDown(self) -> None:
        with self._cursor() as cursor:
            for table in (
                "reposition_proposals",
                "holding_trailing_stops",
                "audit_events",
                "portfolio_snapshots",
                "strategy_policy_versions",
                "automation_deployments",
                "strategy_versions",
                "strategy_specs",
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

    def test_review_round_trip_keeps_the_stop_after_a_partial_sale(self) -> None:
        lots = [
            self._fill("f1", "buy", 100, 60, "2026-10-01"),
            self._fill("f2", "buy", 100, 80, "2026-10-15"),
        ]
        self._snapshot("cfa-a", market_value=20_000, quantity=200, evidence=lots)

        first = self._run("2026-11-10")

        self.assertEqual(first["status"], "completed")
        row = self._proposal("2026-11-10")
        self.assertEqual(row["state"], "HOLD")
        self.assertEqual((row["band_low"], row["band_high"]), (15, 25))
        self.assertEqual(row["trailing_stop"], 114)
        self.assertEqual(row["proposed_action"]["id"], f"holdings_review-{self.symbol}")
        self.assertEqual(self._stop(), (date(2026, 10, 1), 120, 114))

        self._snapshot(
            "cfa-a",
            market_value=10_000,
            quantity=100,
            evidence=[*lots, self._fill("f3", "sell", 100, 100, "2026-11-11")],
        )
        self._run("2026-11-12")

        self.assertEqual(self._stop(), (date(2026, 10, 1), 120, 114))
        self.assertEqual(self._proposal("2026-11-12")["trailing_stop"], 114)
        self.assertEqual(self._proposal("2026-11-10")["status"], "superseded")
        with self._cursor() as cursor:
            cursor.execute(
                """
                select action, resource_type, metadata->>'object_type'
                from audit_events
                where platform_account_id = %s
                """,
                (self.account_id,),
            )
            audits = cursor.fetchall()
        self.assertEqual(len(audits), 2)
        self.assertEqual(audits[0], ("decision.evaluated", "decision", "decision"))

    def test_trim_carries_a_complete_tax_gate_from_stored_fills(self) -> None:
        self._snapshot(
            "cfa-a",
            market_value=30_000,
            quantity=300,
            evidence=[self._fill("f1", "buy", 300, 60, "2026-10-01")],
        )

        self._run("2026-11-10")

        row = self._proposal("2026-11-10")
        self.assertEqual(row["state"], "TRIM")
        self.assertEqual(row["tax_gate"]["status"], "complete")
        self.assertEqual(row["tax_gate"]["action_id"], row["proposed_action"]["id"])
        self.assertEqual(row["proposed_action"]["notional"], 5_000)

    def test_account_without_a_deployment_has_no_target(self) -> None:
        self._snapshot(
            "cfa-b",
            market_value=30_000,
            quantity=300,
            evidence=[self._fill("f1", "buy", 300, 60, "2026-10-01")],
        )

        self._run("2026-11-10", connected_account_id="cfa-b")

        row = self._proposal("2026-11-10", connected_account_id="cfa-b")
        self.assertIsNone(row["band_low"])
        self.assertIn("target_weight", row["missing_inputs"])
        self.assertEqual(row["state"], "HOLD")

    def test_older_session_review_leaves_newer_proposals_open(self) -> None:
        lots = [self._fill("f1", "buy", 200, 60, "2026-10-01")]
        self._snapshot("cfa-a", market_value=20_000, quantity=200, evidence=lots)

        self._run("2026-11-12")
        self._run("2026-11-10")

        self.assertEqual(self._proposal("2026-11-12")["status"], "open")
        self.assertEqual(self._proposal("2026-11-10")["status"], "superseded")

    def test_rerunning_an_older_session_keeps_it_superseded(self) -> None:
        lots = [self._fill("f1", "buy", 200, 60, "2026-10-01")]
        self._snapshot("cfa-a", market_value=20_000, quantity=200, evidence=lots)

        self._run("2026-11-10")
        self._run("2026-11-12")
        self._run("2026-11-10")

        self.assertEqual(self._proposal("2026-11-12")["status"], "open")
        self.assertEqual(self._proposal("2026-11-10")["status"], "superseded")

    def test_trigger_rejects_a_lower_stop_unless_the_position_reopened(self) -> None:
        with self._cursor() as cursor:
            cursor.execute(
                """
                insert into holding_trailing_stops (
                  platform_account_id, connected_financial_account_id, symbol,
                  entry_date, highest_close, trailing_stop, last_session_date
                )
                values (%s, 'cfa-a', %s, '2026-10-01', 120, 114, '2026-11-10')
                """,
                (self.account_id, self.symbol),
            )
        for entry_date in ("2026-10-01", "2026-09-01", None):
            with self.subTest(entry_date=entry_date):
                with self.assertRaisesRegex(psycopg.Error, "cannot decrease"):
                    with self._cursor() as cursor:
                        cursor.execute(
                            """
                            update holding_trailing_stops
                            set trailing_stop = 90, entry_date = %s
                            where platform_account_id = %s
                            """,
                            (entry_date, self.account_id),
                        )
        with self._cursor() as cursor:
            cursor.execute(
                """
                update holding_trailing_stops
                set trailing_stop = 90, entry_date = '2026-11-02'
                where platform_account_id = %s
                """,
                (self.account_id,),
            )
        self.assertEqual(self._stop(), (date(2026, 11, 2), 120, 90))

    def _run(
        self,
        session_date: str,
        *,
        connected_account_id: str = "cfa-a",
    ) -> dict:
        handler = HoldingsReviewHandler(
            repository=self.repository,
            now=lambda: datetime(2026, 11, 13, 22, tzinfo=UTC),
        )
        return handler(
            WorkerJobEnvelope(
                job_id="job-hr",
                job_name="holdings_review",
                queue_name="stakes:holdings_review",
                platform_account_id=self.account_id,
                requested_by_user_id="user-1",
                trace_id="trace-hr",
                request_key="hr",
                payload={
                    "connected_financial_account_id": connected_account_id,
                    "session_date": session_date,
                },
                connected_financial_account_id=connected_account_id,
            )
        )

    def _proposal(
        self,
        session_date: str,
        *,
        connected_account_id: str = "cfa-a",
    ) -> dict:
        with self._cursor() as cursor:
            cursor.execute(
                """
                select state, band_low, band_high, trailing_stop, status,
                       proposed_action, tax_gate, missing_inputs
                from reposition_proposals
                where platform_account_id = %s
                  and connected_financial_account_id = %s
                  and session_date = %s
                """,
                (
                    self.account_id,
                    connected_account_id,
                    date.fromisoformat(session_date),
                ),
            )
            row = cursor.fetchone()
        assert row is not None
        keys = (
            "state",
            "band_low",
            "band_high",
            "trailing_stop",
            "status",
            "proposed_action",
            "tax_gate",
            "missing_inputs",
        )
        return dict(zip(keys, row, strict=True))

    def _stop(self) -> tuple:
        with self._cursor() as cursor:
            cursor.execute(
                """
                select entry_date, highest_close, trailing_stop
                from holding_trailing_stops
                where platform_account_id = %s
                """,
                (self.account_id,),
            )
            row = cursor.fetchone()
        assert row is not None
        return row[0], float(row[1]), float(row[2])

    def _snapshot(
        self,
        connected_account_id: str,
        *,
        market_value: float,
        quantity: float,
        evidence: list[dict],
    ) -> None:
        payload = {
            "freshness_status": "fresh",
            "reconciliation_status": "reconciled",
            "sync_status": "succeeded",
            "total_equity": 100_000,
            "cash_balance": 100_000 - market_value,
            "holdings": [
                {
                    "holding_type": "stock",
                    "symbol": self.symbol,
                    "quantity": quantity,
                    "market_value": market_value,
                    "allocation_pct": market_value / 1_000,
                    "data_status": "fresh",
                }
            ],
            "transaction_evidence_status": "complete",
            "transaction_evidence": evidence,
        }
        with self._cursor() as cursor:
            cursor.execute(
                """
                insert into portfolio_snapshots (
                  id, platform_account_id, connected_financial_account_id,
                  provider, provider_environment, source, currency, total_equity,
                  stock_market_value, cash_balance, buying_power,
                  cash_allocation_pct, freshness_status, reconciliation_status,
                  sync_status, as_of, warnings, sync_errors, request_metadata,
                  snapshot_payload, request_hash, snapshot_hash
                )
                values (
                  %s, %s, %s, 'Alpaca', 'paper', 'alpaca_account_sync', 'USD',
                  100000, %s, %s, %s, 50, 'fresh', 'reconciled', 'succeeded',
                  now(), '[]', '[]', '[]', %s, 'request', 'snapshot'
                )
                on conflict (platform_account_id, connected_financial_account_id)
                do update set snapshot_payload = excluded.snapshot_payload
                """,
                (
                    f"ps-{self.account_id}-{connected_account_id}",
                    self.account_id,
                    connected_account_id,
                    market_value,
                    100_000 - market_value,
                    100_000 - market_value,
                    Jsonb(payload),
                ),
            )

    def _fill(
        self,
        source_id: str,
        side: str,
        quantity: float,
        price: float,
        day: str,
    ) -> dict:
        return {
            "source_id": source_id,
            "evidence_type": "fill",
            "provider_activity_type": "FILL",
            "source_timestamp": f"{day}T15:00:00Z",
            "symbol": self.symbol,
            "side": side,
            "quantity": quantity,
            "unit_price": price,
            "data_status": "fresh",
        }

    def _feature(
        self,
        cursor: psycopg.Cursor,
        symbol: str,
        session_date: date,
        close: float,
        rs_spy_60: float,
    ) -> None:
        cursor.execute(
            """
            insert into market_daily_features (
              id, provider, feed, adjustment, symbol, session_date, close,
              sma_20, sma_50, atr_14, rs_spy_60, bars_used, input_hash,
              feature_version, bars_snapshot_hash, request_fingerprint,
              data_status, computed_at
            )
            values (
              %s, 'ALPACA', 'iex', 'all', %s, %s, %s, %s, 95, 2, %s, 252, 'hash',
              1, %s, 'fixture', 'fresh', now()
            )
            """,
            (
                uuid.uuid4().hex,
                symbol,
                session_date,
                close,
                close,
                rs_spy_60,
                self.snapshot_hash,
            ),
        )

    def _cursor(self):
        return _AutocommitCursor(self.database_url)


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
