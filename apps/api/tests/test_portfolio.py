import unittest
from datetime import UTC, datetime

from app.main import app
from app.portfolio import PortfolioPosition, build_portfolio_snapshot
from fastapi.testclient import TestClient


class PortfolioTests(unittest.TestCase):
    def test_current_portfolio_includes_cash_as_holding(self) -> None:
        client = TestClient(app)

        response = client.get("/accounts/platform-account-id/portfolio/current")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["platform_account_id"], "platform-account-id")
        self.assertEqual(body["stock_market_value"], 195220)
        self.assertEqual(body["cash_balance"], 53400)
        self.assertEqual(body["reconciliation_status"], "reconciled")
        self.assertIn(
            {
                "holding_type": "cash",
                "symbol": "CASH",
                "quantity": None,
                "market_value": 53400,
                "allocation_pct": 21.48,
                "average_entry_price": None,
                "data_status": "fresh",
            },
            body["holdings"],
        )
        allocation_total = sum(
            holding["allocation_pct"] for holding in body["holdings"]
        )
        self.assertAlmostEqual(allocation_total, 100, places=2)

    def test_portfolio_snapshot_flags_unreconciled_totals(self) -> None:
        snapshot = build_portfolio_snapshot(
            platform_account_id="platform-account-id",
            connected_financial_account_id="connected-account-id",
            provider_environment="paper",
            total_equity=100000,
            cash_balance=25000,
            positions=[PortfolioPosition("SPY", 100, 60000)],
            as_of=datetime(2026, 5, 13, 14, 0, tzinfo=UTC),
        )

        self.assertEqual(snapshot.reconciliation_status, "unreconciled")
        self.assertEqual(snapshot.warnings, ["PORTFOLIO_TOTAL_UNRECONCILED"])
