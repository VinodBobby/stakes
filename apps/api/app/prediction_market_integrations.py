from __future__ import annotations

from app.schemas import PredictionMarketIntegrationSetupResponse


def list_prediction_market_integration_setups() -> (
    list[PredictionMarketIntegrationSetupResponse]
):
    return [
        PredictionMarketIntegrationSetupResponse(
            provider="polymarket",
            label="Polymarket",
            venue_type="prediction_market",
            trading_scope=(
                "Read-only prediction market intelligence for events, outcome "
                "tokens, order books, and future controlled execution workflows."
            ),
            supported_environments=["public", "live"],
            supported_collateral_currencies=["pUSD", "USDC"],
            supported_asset_classes=["prediction_market"],
            capabilities=[
                "market_discovery",
                "market_data",
                "orderbook_read",
                "strategy_ideas",
                "operations_readiness",
                "geoblock_check",
            ],
            execution_status="read_only",
            official_docs_url="https://docs.polymarket.com/",
            required_fields=[],
            setup_steps=[
                "Browse public market data without credentials.",
                (
                    "Keep any future CLOB API credentials and signer material "
                    "server-side only."
                ),
                (
                    "Complete compliance, geoblock, custody, audit, and "
                    "kill-switch gates before enabling order placement."
                ),
            ],
            limitations=[
                "Real order placement is disabled in Stakes.",
                "Credential storage is not enabled for Polymarket yet.",
                (
                    "Prediction market positions are separate from the current "
                    "stock/cash portfolio model."
                ),
                (
                    "Polymarket geographic restrictions must be checked before "
                    "any future trading workflow."
                ),
            ],
        )
    ]
