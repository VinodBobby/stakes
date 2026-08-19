from app.broker_integrations import list_broker_integration_setups


def test_broker_integration_setups_include_production_providers() -> None:
    setups = {setup.provider: setup for setup in list_broker_integration_setups()}

    assert set(setups) == {"alpaca", "schwab", "robinhood"}
    assert setups["schwab"].supported_environments == ["live"]
    schwab_field_keys = {field.key for field in setups["schwab"].required_fields}
    assert "accountHash" in schwab_field_keys
    assert "authorizationCode" in schwab_field_keys
    assert "refreshToken" not in schwab_field_keys
    account_hash_field = next(
        field
        for field in setups["schwab"].required_fields
        if field.key == "accountHash"
    )
    assert account_hash_field.required is False
    assert {
        "credential_storage",
        "account_discovery",
        "portfolio_sync",
        "market_data",
    }.issubset(set(setups["schwab"].capabilities))
    assert "live_trading" not in setups["schwab"].capabilities
    assert setups["robinhood"].supported_asset_classes == ["crypto"]
    assert {
        "credential_storage",
        "credential_validation",
        "account_discovery",
    }.issubset(set(setups["robinhood"].capabilities))
    assert "portfolio_sync" not in setups["robinhood"].capabilities
    assert "order_submit" not in setups["robinhood"].capabilities
    assert "paper_trading" in setups["alpaca"].capabilities
    assert "live execution remains disabled" in setups["alpaca"].trading_scope
    assert any(
        "Paper validation is not approval" in limitation
        for limitation in setups["alpaca"].limitations
    )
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
