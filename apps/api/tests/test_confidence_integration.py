import os
import unittest
import uuid
from unittest.mock import patch

import psycopg
from app.alpaca import StaticAlpacaHistoricalBarsGateway
from app.backtests import PostgresBacktestStore, run_single_stock_backtest
from app.schemas import CreateBacktestRequest


class ProviderFixture(StaticAlpacaHistoricalBarsGateway):
    def fetch_bars(self, **kwargs):
        bars, metadata = super().fetch_bars(**kwargs)
        return bars, metadata.model_copy(update={"source": "provider", "feed": "iex"})


@unittest.skipUnless(os.getenv("STAKES_RUN_INTEGRATION") == "1", "integration only")
class ConfidencePersistenceIntegrationTests(unittest.TestCase):
    def test_backtest_and_assessment_commit_together(self) -> None:
        database_url = os.environ["STAKES_TEST_DATABASE_URL"]
        account_id = f"integration-{uuid.uuid4().hex[:24]}"
        store = PostgresBacktestStore(database_url)
        result = run_single_stock_backtest(
            account_id,
            CreateBacktestRequest(
                strategy_version_id="strategy-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
            ),
            gateway=ProviderFixture(),
            strategy_id="strategy",
            strategy_name="Strategy",
        )
        with patch("app.backtests._backtest_retention_days", return_value=365):
            store.save(result)
            store.save(result)
            history = store.list_assessments(account_id, "strategy")
            self.assertEqual(len(history), 1)
            self.assertIsNone(history[0].score)
            self.assertEqual(history[0].evidence[0].reference_id, result.backtest_id)
            self.assertEqual(store.list_assessments("another-account", "strategy"), [])

            invalid = result.model_copy(
                update={
                    "backtest_id": "rollback-" + uuid.uuid4().hex,
                    "strategy_id": "x" * 129,
                }
            )
            with self.assertRaises(psycopg.errors.StringDataRightTruncation):
                store.save(invalid)
            self.assertIsNone(store.get(account_id, invalid.backtest_id))

        with psycopg.connect(database_url) as connection:
            with connection.cursor() as cursor:
                with self.assertRaises(psycopg.errors.RaiseException):
                    cursor.execute(
                        "update strategy_confidence_assessments set strategy_id = %s "
                        "where id = %s",
                        ("changed", history[0].confidence_id),
                    )
                connection.rollback()
                cursor.execute(
                    "delete from strategy_confidence_assessments "
                    "where platform_account_id = %s",
                    (account_id,),
                )
                cursor.execute(
                    "delete from backtest_runs where platform_account_id = %s",
                    (account_id,),
                )
