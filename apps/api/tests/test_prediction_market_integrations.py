import unittest

from app.prediction_market_integrations import (
    list_prediction_market_integration_setups,
)


class PredictionMarketIntegrationTests(unittest.TestCase):
    def test_prediction_market_integrations_include_polymarket_read_only(
        self,
    ) -> None:
        setups = {
            setup.provider: setup
            for setup in list_prediction_market_integration_setups()
        }

        self.assertEqual(set(setups), {"polymarket"})
        polymarket = setups["polymarket"]
        self.assertEqual(polymarket.venue_type, "prediction_market")
        self.assertEqual(polymarket.execution_status, "read_only")
        self.assertEqual(polymarket.supported_environments, ["public", "live"])
        self.assertEqual(
            polymarket.supported_collateral_currencies,
            ["pUSD", "USDC"],
        )
        self.assertTrue(
            {
                "market_discovery",
                "market_data",
                "orderbook_read",
                "strategy_ideas",
                "operations_readiness",
                "geoblock_check",
            }.issubset(set(polymarket.capabilities))
        )
        self.assertNotIn("order_submit", polymarket.capabilities)
        self.assertNotIn("credential_storage", polymarket.capabilities)
        self.assertTrue(
            any(
                "Real order placement is disabled" in limitation
                for limitation in polymarket.limitations
            )
        )
        self.assertTrue(
            any("server-side only" in step for step in polymarket.setup_steps)
        )
