from app.broker_integrations import list_broker_integration_setups


def test_broker_integration_setups_include_production_providers() -> None:
    setups = {setup.provider: setup for setup in list_broker_integration_setups()}

    assert set(setups) == {"alpaca", "schwab", "robinhood"}
    assert setups["schwab"].supported_environments == ["live"]
    assert "accountHash" in {field.key for field in setups["schwab"].required_fields}
    assert setups["robinhood"].supported_asset_classes == ["crypto"]
    assert any(
        "crypto trading only" in limitation
        for limitation in setups["robinhood"].limitations
    )
    assert any(
        "United States only" in limitation
        for limitation in setups["robinhood"].limitations
    )
    assert any(
        "order placement and cancellation must remain disabled" in limitation
        for limitation in setups["robinhood"].limitations
    )
