import unittest

from app.prediction_markets import (
    get_prediction_market_detail,
    search_prediction_markets,
)


class PredictionMarketSearchTests(unittest.TestCase):
    def test_prediction_market_search_returns_static_read_only_results(
        self,
    ) -> None:
        response = search_prediction_markets(
            platform_account_id="platform-account-id",
            query="",
            status=None,
            limit=10,
        )

        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_sample")
        self.assertFalse(response.raw_payload_stored)
        self.assertGreaterEqual(len(response.markets), 3)
        self.assertTrue(
            all(market.provider == "polymarket" for market in response.markets)
        )

    def test_prediction_market_search_filters_by_query_and_status(self) -> None:
        response = search_prediction_markets(
            platform_account_id="platform-account-id",
            query="fed",
            status="open",
            limit=10,
        )

        self.assertEqual(
            [market.market_id for market in response.markets],
            ["mkt-fed-cut-september-2026"],
        )
        self.assertEqual(response.query, "fed")
        self.assertEqual(response.status, "open")

    def test_prediction_market_search_bounds_limit(self) -> None:
        response = search_prediction_markets(
            platform_account_id="platform-account-id",
            query="",
            status=None,
            limit=1,
        )

        self.assertEqual(len(response.markets), 1)
        self.assertEqual(response.markets[0].status, "open")

    def test_prediction_market_detail_returns_static_market(self) -> None:
        response = get_prediction_market_detail(
            platform_account_id="platform-account-id",
            market_id="mkt-fed-cut-september-2026",
        )

        self.assertIsNotNone(response)
        if response is None:
            return
        self.assertEqual(response.platform_account_id, "platform-account-id")
        self.assertEqual(response.provider, "polymarket")
        self.assertEqual(response.source, "static_sample")
        self.assertFalse(response.raw_payload_stored)
        self.assertEqual(response.market.market_id, "mkt-fed-cut-september-2026")
        self.assertGreaterEqual(len(response.market.outcomes), 2)

    def test_prediction_market_detail_returns_none_for_unknown_market(self) -> None:
        response = get_prediction_market_detail(
            platform_account_id="platform-account-id",
            market_id="missing-market-id",
        )

        self.assertIsNone(response)
