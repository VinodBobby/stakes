import unittest
from datetime import UTC, datetime

from app.alpaca import (
    AlpacaAccountRecord,
    AlpacaPositionRecord,
    StaticAlpacaPortfolioGateway,
)
from app.main import app
from app.portfolio import (
    PortfolioPosition,
    build_portfolio_snapshot,
    refresh_alpaca_portfolio,
    refresh_schwab_portfolio,
)
from app.schemas import ProviderRequestMetadataResponse
from app.schwab import SchwabAccountRecord, SchwabPositionRecord
from fastapi.testclient import TestClient


class PortfolioTests(unittest.TestCase):
    def test_current_portfolio_includes_cash_as_holding(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/portfolio/current"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            body["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body["stock_market_value"], 195220)
        self.assertEqual(body["cash_balance"], 53400)
        self.assertEqual(body["reconciliation_status"], "reconciled")
        self.assertEqual(
            [metadata["endpoint"] for metadata in body["request_metadata"]],
            ["/v2/account", "/v2/positions"],
        )
        self.assertFalse(body["request_metadata"][0]["raw_payload_stored"])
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
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            connected_financial_account_id="connected-account-id",
            provider_environment="paper",
            total_equity=100000,
            cash_balance=25000,
            positions=[PortfolioPosition("SPY", 100, 60000)],
            as_of=datetime(2026, 5, 13, 14, 0, tzinfo=UTC),
        )

        self.assertEqual(snapshot.reconciliation_status, "unreconciled")
        self.assertEqual(snapshot.warnings, ["PORTFOLIO_TOTAL_UNRECONCILED"])

    def test_refresh_alpaca_portfolio_normalizes_paper_account(self) -> None:
        snapshot = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-paper-lab",
        )

        self.assertEqual(snapshot.provider, "Alpaca")
        self.assertEqual(snapshot.provider_environment, "paper")
        self.assertEqual(snapshot.source, "alpaca_account_sync")
        self.assertEqual(snapshot.total_equity, 248620)
        self.assertEqual(snapshot.stock_market_value, 195220)
        self.assertEqual(snapshot.cash_balance, 53400)
        self.assertEqual(snapshot.freshness_status, "fresh")
        self.assertEqual(snapshot.reconciliation_status, "reconciled")
        self.assertEqual(
            [metadata.request_id for metadata in snapshot.request_metadata],
            [
                "alpaca-account-paper-cfa-paper-lab",
                "alpaca-positions-paper-cfa-paper-lab",
            ],
        )
        self.assertNotIn("secret", snapshot.model_dump_json().lower())

    def test_refresh_endpoint_returns_normalized_snapshot(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/connected-accounts/cfa-paper-lab/sync",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["connected_financial_account_id"], "cfa-paper-lab")
        self.assertEqual(body["freshness_status"], "fresh")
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

    def test_refresh_marks_stale_and_unreconciled_state(self) -> None:
        gateway = StaticAlpacaPortfolioGateway(
            accounts={
                "cfa-stale": AlpacaAccountRecord(
                    account_id="cfa-stale",
                    currency="USD",
                    equity=100000,
                    cash=25000,
                    buying_power=50000,
                    status="ACTIVE",
                )
            },
            positions={
                "cfa-stale": [
                    AlpacaPositionRecord(
                        symbol="SPY",
                        quantity=100,
                        market_value=60000,
                        average_entry_price=600,
                        data_status="stale",
                    )
                ]
            },
        )

        snapshot = refresh_alpaca_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cfa-stale",
            gateway=gateway,
        )

        self.assertEqual(snapshot.freshness_status, "stale")
        self.assertEqual(snapshot.reconciliation_status, "unreconciled")
        self.assertEqual(
            snapshot.warnings,
            ["PORTFOLIO_TOTAL_UNRECONCILED", "PORTFOLIO_DATA_NOT_FRESH"],
        )

    def test_refresh_schwab_portfolio_normalizes_live_read_only_account(self) -> None:
        class SchwabGatewayStub:
            def fetch_account_positions(
                self,
                *,
                access_token: str,
                account_hash: str,
            ):
                self.access_token = access_token
                self.account_hash = account_hash
                return (
                    SchwabAccountRecord(
                        account_id="123456789",
                        currency="USD",
                        equity=250000,
                        cash=50000,
                        buying_power=100000,
                        status="MARGIN",
                    ),
                    [
                        SchwabPositionRecord(
                            symbol="AAPL",
                            quantity=10,
                            market_value=1852.5,
                            average_entry_price=150,
                        ),
                        SchwabPositionRecord(
                            symbol="TSLA",
                            quantity=-2,
                            market_value=-800,
                            average_entry_price=400,
                        ),
                    ],
                    ProviderRequestMetadataResponse(
                        provider="SCHWAB",
                        provider_environment="live",
                        request_id="schwab-account-live-hash-ira",
                        endpoint="/accounts/hash-ira",
                        requested_at="2026-06-07T14:00:00Z",
                        raw_payload_stored=False,
                    ),
                    ["SCHWAB_POSITION_ASSET_UNSUPPORTED:OPTION"],
                )

        gateway = SchwabGatewayStub()
        snapshot = refresh_schwab_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            "cba-schwab-ira",
            access_token="access-token",
            account_hash="hash-ira",
            gateway=gateway,
        )

        self.assertEqual(gateway.access_token, "access-token")
        self.assertEqual(gateway.account_hash, "hash-ira")
        self.assertEqual(snapshot.provider, "Charles Schwab")
        self.assertEqual(snapshot.provider_environment, "live_read_only")
        self.assertEqual(snapshot.source, "schwab_account_sync")
        self.assertEqual(snapshot.total_equity, 250000)
        self.assertEqual(snapshot.stock_market_value, 1052.5)
        self.assertEqual(snapshot.cash_balance, 50000)
        self.assertEqual(snapshot.freshness_status, "fresh")
        self.assertEqual(snapshot.reconciliation_status, "unreconciled")
        self.assertEqual(snapshot.request_metadata[0].provider, "SCHWAB")
        self.assertIn(
            "SCHWAB_POSITION_ASSET_UNSUPPORTED:OPTION",
            snapshot.warnings,
        )
        self.assertNotIn("access-token", snapshot.model_dump_json())
