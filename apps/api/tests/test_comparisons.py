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

    def test_compares_strategy_summaries_without_confidence(self) -> None:
        results = compare_strategies("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1")

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].rank, 1)
        self.assertEqual(results[0].strategy_id, "strat-aapl-cash")
        self.assertGreater(results[0].total_return_pct, results[1].total_return_pct)
        self.assertIsNone(results[0].confidence_score)
        self.assertIsNone(results[0].confidence_label)
        self.assertNotIn("RAW_ALPACA_BARS_NOT_STORED", results[0].warnings)
        self.assertTrue(
            any(
                "confidence unavailable" in warning.lower()
                for warning in results[0].warnings
            )
        )

    def test_sorts_by_drawdown_without_confidence_filter(self) -> None:
        results = compare_strategies(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            sort_by="max_drawdown_pct",
        )

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].rank, 1)
        self.assertGreaterEqual(
            results[0].max_drawdown_pct, results[1].max_drawdown_pct
        )
        self.assertIsNone(results[0].confidence_score)

    def test_endpoint_supports_sorting_and_filtering(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategy-comparisons",
            params={
                "sort_by": "max_drawdown_pct",
                "sort_direction": "desc",
                "status": "completed",
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(len(body), 2)
        self.assertEqual(body[0]["rank"], 1)
        self.assertGreaterEqual(
            body[0]["max_drawdown_pct"], body[1]["max_drawdown_pct"]
        )
        self.assertEqual(body[0]["status"], "completed")
        self.assertIn("warnings", body[0])
