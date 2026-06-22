from app.prediction_market_integrations import (
    list_prediction_market_integration_setups,
)


def test_prediction_market_integrations_include_polymarket_read_only() -> None:
    setups = {
        setup.provider: setup
        for setup in list_prediction_market_integration_setups()
    }

    assert set(setups) == {"polymarket"}
    polymarket = setups["polymarket"]
    assert polymarket.venue_type == "prediction_market"
    assert polymarket.execution_status == "read_only"
    assert polymarket.supported_environments == ["public", "live"]
    assert polymarket.supported_collateral_currencies == ["pUSD", "USDC"]
    assert {
        "market_discovery",
        "market_data",
        "orderbook_read",
        "geoblock_check",
    }.issubset(set(polymarket.capabilities))
    assert "order_submit" not in polymarket.capabilities
    assert "credential_storage" not in polymarket.capabilities
    assert any(
        "Real order placement is disabled" in limitation
        for limitation in polymarket.limitations
    )
    assert any(
        "server-side only" in step
        for step in polymarket.setup_steps
    )
