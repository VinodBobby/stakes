import unittest

from app.backtests import reset_backtest_store
from app.comparisons import compare_strategies
from app.main import app
from fastapi.testclient import TestClient


class StrategyComparisonTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_backtest_store()

    def tearDown(self) -> None:
        reset_backtest_store()

    def test_compares_strategy_summaries_with_confidence(self) -> None:
        results = compare_strategies("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1")

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].rank, 1)
        self.assertEqual(results[0].strategy_id, "strat-aapl-cash")
        self.assertGreater(results[0].total_return_pct, results[1].total_return_pct)
        self.assertEqual(results[0].confidence_score, 55)
        self.assertNotIn("RAW_ALPACA_BARS_NOT_STORED", results[0].warnings)
        self.assertIn("Backtest evidence pending", results[0].warnings)

    def test_sorts_by_drawdown_and_filters_by_confidence(self) -> None:
        results = compare_strategies(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            sort_by="max_drawdown_pct",
            min_confidence_score=60,
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].rank, 1)
        self.assertEqual(results[0].strategy_id, "strat-spy-cash")
        self.assertEqual(results[0].confidence_score, 60)

    def test_endpoint_supports_sorting_and_filtering(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategy-comparisons",
            params={
                "sort_by": "max_drawdown_pct",
                "sort_direction": "desc",
                "status": "completed",
                "min_confidence_score": 40,
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 2)
        self.assertEqual(body[0]["rank"], 1)
        self.assertEqual(body[0]["strategy_id"], "strat-spy-cash")
        self.assertEqual(body[0]["status"], "completed")
        self.assertIn("warnings", body[0])
