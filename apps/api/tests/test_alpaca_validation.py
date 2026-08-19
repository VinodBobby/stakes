from __future__ import annotations

import unittest
from dataclasses import dataclass
from typing import Literal

from app.alpaca import (
    AlpacaAccountRecord,
    AlpacaBarRecord,
    AlpacaOrderRecord,
    AlpacaPositionRecord,
    AlpacaQuoteRecord,
)
from app.alpaca_validation import (
    build_alpaca_capability_report,
    run_alpaca_paper_smoke_test,
)
from app.broker_integrations import list_broker_integration_setups
from app.schemas import (
    AlpacaRequestMetadataResponse,
    AssetValidationResponse,
)


def _metadata(endpoint: str) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment="paper",
        request_id=f"test-{endpoint.strip('/').replace('/', '-')}",
        endpoint=endpoint,
        requested_at="2026-08-19T00:00:00Z",
        raw_payload_stored=False,
    )


@dataclass
class _SmokeGateway:
    submit_calls: int = 0
    filled_order: bool = True

    def fetch_account(self, _account_id: str, mode: Literal["paper", "real"] = "paper"):
        assert mode == "paper"
        return (
            AlpacaAccountRecord(
                account_id="paper-account",
                currency="USD",
                equity=1000,
                cash=800,
                buying_power=900,
                status="ACTIVE",
            ),
            _metadata("/v2/account"),
        )

    def fetch_positions(
        self, _account_id: str, mode: Literal["paper", "real"] = "paper"
    ):
        assert mode == "paper"
        return (
            [AlpacaPositionRecord("AAPL", 1, 100, 100)],
            _metadata("/v2/positions"),
        )

    def validate_symbol(self, symbol: str, mode: Literal["paper", "real"] = "paper"):
        assert mode == "paper"
        return AssetValidationResponse(
            provider="ALPACA",
            provider_asset_id="asset-aapl",
            symbol=symbol.upper(),
            name="Apple Inc.",
            asset_class="us_equity",
            exchange="NASDAQ",
            status="validated",
            active=True,
            tradable=True,
            fractional_tradable=True,
            marginable=True,
            shortable=True,
            easy_to_borrow=True,
            validated_at="2026-08-19T00:00:00Z",
            request_metadata=_metadata("/v2/assets/AAPL"),
            warnings=[],
        )

    def fetch_bars(
        self,
        *,
        symbol: str,
        start_date: str,
        end_date: str,
        mode: Literal["paper", "real"] = "paper",
    ):
        assert mode == "paper"
        return (
            [AlpacaBarRecord(symbol.upper(), f"{start_date}T00:00:00Z", 100)],
            _metadata("/v2/stocks/bars"),
        )

    def fetch_latest_quote(
        self, symbol: str, mode: Literal["paper", "real"] = "paper"
    ):
        assert mode == "paper"
        return (
            AlpacaQuoteRecord(
                symbol=symbol.upper(),
                bid_price=100,
                ask_price=100.01,
                timestamp="2026-08-19T00:00:00Z",
            ),
            _metadata("/v2/stocks/quotes/latest"),
        )

    def submit_order(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: Literal["buy", "sell"],
        notional: float,
        mode: Literal["paper", "real"] = "paper",
    ):
        assert mode == "paper"
        self.submit_calls += 1
        return (
            AlpacaOrderRecord(
                provider_order_id="provider-order-1",
                client_order_id=client_order_id,
                symbol=symbol.upper(),
                side=side,
                notional=notional,
                quantity=None,
                filled_quantity=0.01 if self.filled_order else 0,
                filled_average_price=100 if self.filled_order else None,
                status="filled" if self.filled_order else "accepted",
                submitted_at="2026-08-19T00:00:00Z",
                filled_at=None,
            ),
            _metadata("/v2/orders"),
        )

    def fetch_order(
        self, client_order_id: str, mode: Literal["paper", "real"] = "paper"
    ):
        assert mode == "paper"
        return (
            AlpacaOrderRecord(
                provider_order_id="provider-order-1",
                client_order_id=client_order_id,
                symbol="AAPL",
                side="buy",
                notional=1,
                quantity=None,
                filled_quantity=0.01 if self.filled_order else 0,
                filled_average_price=100 if self.filled_order else None,
                status="filled" if self.filled_order else "accepted",
                submitted_at="2026-08-19T00:00:00Z",
                filled_at="2026-08-19T00:00:01Z" if self.filled_order else None,
            ),
            _metadata(f"/v2/orders/by_client_order_id/{client_order_id}"),
        )


class AlpacaValidationTests(unittest.TestCase):
    def test_alpaca_capability_report_is_deterministic_and_no_go_for_live(self) -> None:
        report = build_alpaca_capability_report()
        findings = {finding.operation: finding for finding in report.findings}

        self.assertEqual(report.pilot_decision, "no_go")
        self.assertEqual(
            findings["account connection and balances"].status, "supported"
        )
        self.assertEqual(findings["quotes and market data"].status, "supported")
        self.assertEqual(findings["cancel and replace"].status, "unsupported")
        self.assertEqual(findings["paper and live separation"].status, "supported")
        self.assertTrue(
            any(
                "Retry-After" in risk
                for risk in findings["rate-limit handling"].risks
            )
        )

    def test_alpaca_registry_disables_live_execution(self) -> None:
        setups = {setup.provider: setup for setup in list_broker_integration_setups()}
        alpaca = setups["alpaca"]

        self.assertIn("live execution remains disabled", alpaca.trading_scope)
        self.assertTrue(
            any(
                "Paper validation is not approval" in limitation
                for limitation in alpaca.limitations
            )
        )

    def test_alpaca_paper_smoke_checks_reads_without_submitting_an_order(self) -> None:
        gateway = _SmokeGateway()

        result = run_alpaca_paper_smoke_test(
            connected_financial_account_id="paper-account",
            symbol="AAPL",
            start_date="2026-01-01",
            end_date="2026-01-31",
            gateway=gateway,
        )

        self.assertEqual(result.status, "passed")
        self.assertTrue(result.account_connected)
        self.assertTrue(result.balances_verified)
        self.assertTrue(result.positions_verified)
        self.assertTrue(result.symbol_verified)
        self.assertTrue(result.latest_quote_verified)
        self.assertEqual(result.price_history_bar_count, 1)
        self.assertFalse(result.paper_order_submitted)
        self.assertEqual(result.warnings, ("PAPER_ORDER_CHECK_SKIPPED",))
        self.assertEqual(gateway.submit_calls, 0)

    def test_alpaca_paper_smoke_checks_idempotent_paper_order_path(self) -> None:
        gateway = _SmokeGateway()

        result = run_alpaca_paper_smoke_test(
            connected_financial_account_id="paper-account",
            symbol="AAPL",
            start_date="2026-01-01",
            end_date="2026-01-31",
            include_paper_order=True,
            client_order_id="smoke-order-1",
            gateway=gateway,
        )

        self.assertEqual(result.status, "passed")
        self.assertTrue(result.paper_order_submitted)
        self.assertTrue(result.paper_order_status_verified)
        self.assertTrue(result.paper_fill_data_verified)
        self.assertTrue(result.idempotency_verified)
        self.assertTrue(result.latest_quote_verified)
        self.assertEqual(gateway.submit_calls, 2)

    def test_alpaca_paper_smoke_rejects_unfilled_order_check(self) -> None:
        result = run_alpaca_paper_smoke_test(
            connected_financial_account_id="paper-account",
            symbol="AAPL",
            start_date="2026-01-01",
            end_date="2026-01-31",
            include_paper_order=True,
            gateway=_SmokeGateway(filled_order=False),
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, "ALPACA_SMOKE_FILL_NOT_VERIFIED")
        self.assertTrue(result.latest_quote_verified)
        self.assertFalse(result.paper_fill_data_verified)
