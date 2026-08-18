import json
import unittest
from unittest.mock import patch

from app.schemas import SchwabDiscoveredAccountResponse
from app.schwab import (
    SchwabAccountRecord,
    SchwabBarRecord,
    SchwabPositionRecord,
)
from app.schwab_validation import (
    build_schwab_capability_report,
    run_schwab_read_only_smoke_test,
)
from fastapi import HTTPException


class SchwabCapabilityReportTests(unittest.TestCase):
    def test_report_covers_the_required_workflow(self) -> None:
        report = build_schwab_capability_report()

        self.assertEqual(report.provider, "schwab")
        self.assertEqual(report.environment, "live")
        self.assertEqual(report.pilot_decision, "no_go")
        self.assertEqual(
            {finding.operation for finding in report.findings},
            {
                "oauth connection and account discovery",
                "balances and positions",
                "quotes and market data",
                "real-time quotes",
                "paper trading",
                "order submission",
                "order status and fills",
                "cancel and replace",
                "provider error mapping",
                "rate-limit handling",
            },
        )

    def test_report_distinguishes_adapter_support_from_pilot_readiness(self) -> None:
        findings = {
            finding.operation: finding
            for finding in build_schwab_capability_report().findings
        }

        self.assertEqual(
            findings["oauth connection and account discovery"].status,
            "supported",
        )
        self.assertEqual(findings["balances and positions"].status, "supported")
        self.assertEqual(findings["real-time quotes"].status, "unsupported")
        self.assertEqual(findings["paper trading"].status, "unsupported")
        self.assertEqual(findings["order submission"].status, "unsupported")
        self.assertEqual(findings["order status and fills"].status, "unsupported")
        self.assertEqual(findings["cancel and replace"].status, "unsupported")
        self.assertEqual(findings["provider error mapping"].status, "supported")
        self.assertEqual(findings["rate-limit handling"].status, "unsupported")
        self.assertIn(
            "Schwab provides no paper-trading",
            " ".join(build_schwab_capability_report().limitations),
        )

    def test_serialized_report_contains_no_secret_material(self) -> None:
        serialized = json.dumps(build_schwab_capability_report().as_dict())

        for secret in ("access-token", "refresh-token", "app-secret", "client-secret"):
            self.assertNotIn(secret, serialized)

    def test_read_only_smoke_test_covers_target_read_paths(self) -> None:
        class PortfolioStub:
            def fetch_account_positions(self, **kwargs: object):
                return (
                    SchwabAccountRecord(
                        account_id="123",
                        currency="USD",
                        equity=250000.0,
                        cash=50000.0,
                        buying_power=100000.0,
                        status="ACTIVE",
                    ),
                    [
                        SchwabPositionRecord(
                            symbol="AAPL",
                            quantity=10,
                            market_value=1852.5,
                        )
                    ],
                    None,
                    ["Non-equity positions are not included."],
                )

        class MarketDataStub:
            def fetch_price_history(self, **kwargs: object):
                return (
                    [SchwabBarRecord("AAPL", "2026-01-02T00:00:00Z", 185.25)],
                    None,
                )

        with (
            patch(
                "app.schwab_validation.fetch_schwab_account_numbers",
                return_value=[
                    SchwabDiscoveredAccountResponse(
                        account_hash="hash-ira",
                        account_number_last4="4321",
                        display_name="Schwab account ****4321",
                    )
                ],
            ),
            patch("app.schwab_validation.SchwabPortfolioGateway", PortfolioStub),
            patch("app.schwab_validation.SchwabMarketDataGateway", MarketDataStub),
        ):
            result = run_schwab_read_only_smoke_test(
                access_token="access-token",
                account_hash="hash-ira",
                symbol="AAPL",
                start_date="2026-01-01",
                end_date="2026-01-31",
            )

        self.assertEqual(result.status, "passed")
        self.assertEqual(result.discovered_account_count, 1)
        self.assertTrue(result.account_route_verified)
        self.assertEqual(result.equity, 250000.0)
        self.assertEqual(result.cash, 50000.0)
        self.assertEqual(result.position_count, 1)
        self.assertEqual(result.price_history_bar_count, 1)
        self.assertNotIn("access-token", json.dumps(result.as_dict()))

    def test_read_only_smoke_test_requires_discovered_account_route(self) -> None:
        with patch(
            "app.schwab_validation.fetch_schwab_account_numbers",
            return_value=[
                SchwabDiscoveredAccountResponse(
                    account_hash="other-account",
                    account_number_last4="4321",
                    display_name="Schwab account ****4321",
                )
            ],
        ):
            result = run_schwab_read_only_smoke_test(
                access_token="access-token",
                account_hash="hash-ira",
                symbol="AAPL",
                start_date="2026-01-01",
                end_date="2026-01-31",
            )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.discovered_account_count, 1)
        self.assertFalse(result.account_route_verified)
        self.assertEqual(result.error_code, "SCHWAB_ACCOUNT_ROUTE_NOT_DISCOVERED")

    def test_read_only_smoke_test_preserves_completed_reads_on_later_failure(
        self,
    ) -> None:
        class PortfolioStub:
            def fetch_account_positions(self, **kwargs: object):
                return (
                    SchwabAccountRecord(
                        account_id="123",
                        currency="USD",
                        equity=250000.0,
                        cash=50000.0,
                        buying_power=100000.0,
                        status="ACTIVE",
                    ),
                    [
                        SchwabPositionRecord(
                            symbol="AAPL",
                            quantity=10,
                            market_value=1852.5,
                        )
                    ],
                    None,
                    ["Non-equity positions are not included."],
                )

        class FailedMarketDataStub:
            def fetch_price_history(self, **kwargs: object):
                raise HTTPException(
                    status_code=502,
                    detail={
                        "code": "SCHWAB_PRICE_HISTORY_FAILED",
                        "provider_status_code": 429,
                    },
                )

        with (
            patch(
                "app.schwab_validation.fetch_schwab_account_numbers",
                return_value=[
                    SchwabDiscoveredAccountResponse(
                        account_hash="hash-ira",
                        account_number_last4="4321",
                        display_name="Schwab account ****4321",
                    )
                ],
            ),
            patch("app.schwab_validation.SchwabPortfolioGateway", PortfolioStub),
            patch(
                "app.schwab_validation.SchwabMarketDataGateway",
                FailedMarketDataStub,
            ),
        ):
            result = run_schwab_read_only_smoke_test(
                access_token="access-token",
                account_hash="hash-ira",
                symbol="AAPL",
                start_date="2026-01-01",
                end_date="2026-01-31",
            )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.discovered_account_count, 1)
        self.assertTrue(result.account_route_verified)
        self.assertEqual(result.equity, 250000.0)
        self.assertEqual(result.cash, 50000.0)
        self.assertEqual(result.position_count, 1)
        self.assertEqual(result.warnings, ("Non-equity positions are not included.",))
        self.assertEqual(result.error_code, "SCHWAB_PRICE_HISTORY_FAILED")
