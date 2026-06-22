import unittest

from app.prediction_markets import (
    add_prediction_market_watchlist_item,
    get_prediction_market_detail,
    list_prediction_market_watchlist,
    remove_prediction_market_watchlist_item,
    search_prediction_markets,
)
from app.schemas import CreatePredictionMarketWatchlistItemRequest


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

    def test_prediction_market_watchlist_adds_and_removes_known_market(self) -> None:
        account_id = "watchlist-account-a"

        created = add_prediction_market_watchlist_item(
            platform_account_id=account_id,
            request=CreatePredictionMarketWatchlistItemRequest(
                market_id="mkt-fed-cut-september-2026",
                note="rate view",
            ),
        )

        self.assertIsNotNone(created)
        if created is None:
            return
        self.assertEqual(created.platform_account_id, account_id)
        self.assertEqual(created.source, "memory")
        self.assertEqual(len(created.items), 1)
        self.assertEqual(created.items[0].market_id, "mkt-fed-cut-september-2026")
        self.assertEqual(created.items[0].note, "rate view")

        listed = list_prediction_market_watchlist(account_id)
        self.assertEqual(
            [item.market_id for item in listed.items],
            ["mkt-fed-cut-september-2026"],
        )

        removed = remove_prediction_market_watchlist_item(
            platform_account_id=account_id,
            market_id="mkt-fed-cut-september-2026",
        )

        self.assertEqual(removed.items, [])

    def test_prediction_market_watchlist_returns_none_for_unknown_market(self) -> None:
        created = add_prediction_market_watchlist_item(
            platform_account_id="watchlist-account-unknown-market",
            request=CreatePredictionMarketWatchlistItemRequest(
                market_id="missing-market-id",
            ),
        )

        self.assertIsNone(created)

    def test_prediction_market_watchlist_is_account_scoped(self) -> None:
        add_prediction_market_watchlist_item(
            platform_account_id="watchlist-account-b",
            request=CreatePredictionMarketWatchlistItemRequest(
                market_id="mkt-eth-etf-10b-inflows-2026",
            ),
        )

        other_account_watchlist = list_prediction_market_watchlist(
            "watchlist-account-c",
        )

        self.assertEqual(other_account_watchlist.items, [])
