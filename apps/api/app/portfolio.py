from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from fastapi import HTTPException

from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaPortfolioGateway,
    default_alpaca_portfolio_gateway,
)
from app.schemas import (
    PortfolioHoldingResponse,
    PortfolioSnapshotResponse,
    ProviderRequestMetadataResponse,
    UserProfileResponse,
)
from app.schwab import (
    SchwabPortfolioGateway,
    refresh_schwab_access_token,
)
from app.supabase_broker_credentials import (
    BrokerCredentialSecretMaterial,
    get_broker_credential_secret_material,
)


@dataclass(frozen=True)
class PortfolioPosition:
    symbol: str
    quantity: float
    market_value: float
    average_entry_price: float | None = None
    data_status: str = "fresh"


class BrokerPortfolioSyncAdapter(Protocol):
    def refresh(
        self,
        *,
        material: BrokerCredentialSecretMaterial,
        platform_account_id: str,
    ) -> PortfolioSnapshotResponse: ...


class SchwabBrokerPortfolioSyncAdapter:
    def __init__(self, *, gateway: SchwabPortfolioGateway | None = None) -> None:
        self.gateway = gateway

    def refresh(
        self,
        *,
        material: BrokerCredentialSecretMaterial,
        platform_account_id: str,
    ) -> PortfolioSnapshotResponse:
        app_secret, refresh_token = _schwab_oauth_secret_values(material)
        if not material.provider_account_id:
            raise HTTPException(
                status_code=503,
                detail="SCHWAB_CREDENTIAL_ACCOUNT_HASH_MISSING",
            )
        tokens = refresh_schwab_access_token(
            app_key=material.primary_key,
            app_secret=app_secret,
            refresh_token=refresh_token,
        )
        return refresh_schwab_portfolio(
            platform_account_id,
            material.connected_broker_account_id,
            access_token=tokens.access_token,
            account_hash=material.provider_account_id,
            gateway=self.gateway,
        )


BrokerPortfolioSyncRegistry = Mapping[tuple[str, str], BrokerPortfolioSyncAdapter]


def _allocation_pct(market_value: float, total_equity: float) -> float:
    if total_equity <= 0:
        return 0
    return round((market_value / total_equity) * 100, 2)


def _freshness_status(
    holdings: list[PortfolioHoldingResponse],
) -> str:
    statuses = {holding.data_status for holding in holdings}
    if "missing" in statuses:
        return "missing"
    if "incomplete" in statuses:
        return "incomplete"
    if "stale" in statuses:
        return "stale"
    return "fresh"


def build_portfolio_snapshot(
    *,
    platform_account_id: str,
    connected_financial_account_id: str,
    provider_environment: str,
    total_equity: float,
    cash_balance: float,
    positions: list[PortfolioPosition],
    as_of: datetime,
    request_metadata: list[ProviderRequestMetadataResponse] | None = None,
    extra_warnings: list[str] | None = None,
    provider: str = "Alpaca",
    currency: str = "USD",
    source: str = "alpaca_account_sync",
) -> PortfolioSnapshotResponse:
    stock_market_value = round(sum(position.market_value for position in positions), 2)
    reconciled_total = round(stock_market_value + cash_balance, 2)
    tolerance = max(1, round(total_equity * 0.001, 2))
    is_reconciled = abs(reconciled_total - total_equity) <= tolerance
    warnings = [] if is_reconciled else ["PORTFOLIO_TOTAL_UNRECONCILED"]
    warnings.extend(extra_warnings or [])

    holdings = [
        PortfolioHoldingResponse(
            holding_type="stock",
            symbol=position.symbol,
            quantity=position.quantity,
            market_value=position.market_value,
            allocation_pct=_allocation_pct(position.market_value, total_equity),
            average_entry_price=position.average_entry_price,
            data_status=position.data_status,  # type: ignore[arg-type]
        )
        for position in positions
    ]
    holdings.append(
        PortfolioHoldingResponse(
            holding_type="cash",
            symbol="CASH",
            quantity=None,
            market_value=cash_balance,
            allocation_pct=_allocation_pct(cash_balance, total_equity),
            data_status="fresh",
        )
    )
    freshness_status = _freshness_status(holdings)
    if freshness_status != "fresh":
        warnings.append("PORTFOLIO_DATA_NOT_FRESH")

    return PortfolioSnapshotResponse(
        id=f"ps-{platform_account_id[:8]}-{connected_financial_account_id}",
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        provider=provider,  # type: ignore[arg-type]
        provider_environment=provider_environment,  # type: ignore[arg-type]
        currency=currency,
        total_equity=total_equity,
        stock_market_value=stock_market_value,
        cash_balance=cash_balance,
        cash_allocation_pct=_allocation_pct(cash_balance, total_equity),
        holdings=holdings,
        freshness_status=freshness_status,  # type: ignore[arg-type]
        reconciliation_status="reconciled" if is_reconciled else "unreconciled",
        as_of=as_of.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        source=source,  # type: ignore[arg-type]
        request_metadata=request_metadata or [],
        warnings=warnings,
    )


def refresh_alpaca_portfolio(
    platform_account_id: str,
    connected_financial_account_id: str,
    *,
    gateway: StaticAlpacaPortfolioGateway | AlpacaPaperTradingGateway | None = None,
) -> PortfolioSnapshotResponse:
    adapter = gateway or default_alpaca_portfolio_gateway()
    account, account_metadata = adapter.fetch_account(connected_financial_account_id)
    positions, positions_metadata = adapter.fetch_positions(
        connected_financial_account_id
    )
    warnings: list[str] = []

    if account.status != "ACTIVE":
        warnings.append("ALPACA_ACCOUNT_NOT_ACTIVE")
    if account.trading_blocked:
        warnings.append("ALPACA_TRADING_BLOCKED")
    if account.transfers_blocked:
        warnings.append("ALPACA_TRANSFERS_BLOCKED")
    if account.account_blocked:
        warnings.append("ALPACA_ACCOUNT_BLOCKED")

    return build_portfolio_snapshot(
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        provider_environment="paper",
        total_equity=account.equity,
        cash_balance=account.cash,
        currency=account.currency,
        positions=[
            PortfolioPosition(
                symbol=position.symbol,
                quantity=position.quantity,
                market_value=position.market_value,
                average_entry_price=position.average_entry_price,
                data_status=position.data_status,
            )
            for position in positions
        ],
        as_of=datetime.now(UTC)
        if isinstance(adapter, AlpacaPaperTradingGateway)
        else datetime(2026, 5, 13, 15, 20, tzinfo=UTC),
        request_metadata=[account_metadata, positions_metadata],
        extra_warnings=warnings,
    )


def refresh_schwab_portfolio(
    platform_account_id: str,
    connected_financial_account_id: str,
    *,
    access_token: str,
    account_hash: str,
    gateway: SchwabPortfolioGateway | None = None,
) -> PortfolioSnapshotResponse:
    adapter = gateway or SchwabPortfolioGateway()
    account, positions, metadata, warnings = adapter.fetch_account_positions(
        access_token=access_token,
        account_hash=account_hash,
    )

    return build_portfolio_snapshot(
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        provider="Charles Schwab",
        provider_environment="live_read_only",
        total_equity=account.equity,
        cash_balance=account.cash,
        currency=account.currency,
        positions=[
            PortfolioPosition(
                symbol=position.symbol,
                quantity=position.quantity,
                market_value=position.market_value,
                average_entry_price=position.average_entry_price,
                data_status=position.data_status,
            )
            for position in positions
        ],
        as_of=datetime.now(UTC),
        request_metadata=[metadata],
        extra_warnings=warnings,
        source="schwab_account_sync",
    )


def refresh_broker_credential_portfolio(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
    *,
    schwab_gateway: SchwabPortfolioGateway | None = None,
    sync_adapters: BrokerPortfolioSyncRegistry | None = None,
) -> PortfolioSnapshotResponse:
    material = get_broker_credential_secret_material(
        profile,
        platform_account_id,
        broker_credential_id=broker_credential_id,
    )
    adapter = _broker_portfolio_sync_adapter(
        material,
        sync_adapters=sync_adapters,
        schwab_gateway=schwab_gateway,
    )
    if adapter is None:
        raise HTTPException(
            status_code=422,
            detail="BROKER_CREDENTIAL_SYNC_NOT_SUPPORTED",
        )

    return adapter.refresh(
        material=material,
        platform_account_id=platform_account_id,
    )


def _broker_portfolio_sync_adapter(
    material: BrokerCredentialSecretMaterial,
    *,
    sync_adapters: BrokerPortfolioSyncRegistry | None = None,
    schwab_gateway: SchwabPortfolioGateway | None = None,
) -> BrokerPortfolioSyncAdapter | None:
    adapters = sync_adapters or {
        ("schwab", "live"): SchwabBrokerPortfolioSyncAdapter(
            gateway=schwab_gateway,
        )
    }
    return adapters.get((material.provider, material.environment))


def _schwab_oauth_secret_values(
    material: BrokerCredentialSecretMaterial,
) -> tuple[str, str]:
    try:
        payload = json.loads(material.secondary_secret)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=503,
            detail="SCHWAB_CREDENTIAL_MATERIAL_INVALID",
        ) from error
    app_secret = payload.get("app_secret")
    refresh_token = payload.get("refresh_token")
    if not isinstance(app_secret, str) or not isinstance(refresh_token, str):
        raise HTTPException(
            status_code=503,
            detail="SCHWAB_CREDENTIAL_MATERIAL_INVALID",
        )
    return app_secret, refresh_token


def sample_current_portfolio(platform_account_id: str) -> PortfolioSnapshotResponse:
    return refresh_alpaca_portfolio(
        platform_account_id,
        "cfa-paper-lab",
        gateway=StaticAlpacaPortfolioGateway(),
    )
