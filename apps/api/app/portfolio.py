from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from app.schemas import PortfolioHoldingResponse, PortfolioSnapshotResponse


@dataclass(frozen=True)
class PortfolioPosition:
    symbol: str
    quantity: float
    market_value: float
    average_entry_price: float | None = None
    data_status: str = "fresh"


def _allocation_pct(market_value: float, total_equity: float) -> float:
    if total_equity <= 0:
        return 0
    return round((market_value / total_equity) * 100, 2)


def build_portfolio_snapshot(
    *,
    platform_account_id: str,
    connected_financial_account_id: str,
    provider_environment: str,
    total_equity: float,
    cash_balance: float,
    positions: list[PortfolioPosition],
    as_of: datetime,
    provider: str = "Alpaca",
    currency: str = "USD",
    source: str = "alpaca_account_sync",
) -> PortfolioSnapshotResponse:
    stock_market_value = round(sum(position.market_value for position in positions), 2)
    reconciled_total = round(stock_market_value + cash_balance, 2)
    tolerance = max(1, round(total_equity * 0.001, 2))
    is_reconciled = abs(reconciled_total - total_equity) <= tolerance
    warnings = [] if is_reconciled else ["PORTFOLIO_TOTAL_UNRECONCILED"]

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
        freshness_status="fresh",
        reconciliation_status="reconciled" if is_reconciled else "unreconciled",
        as_of=as_of.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        source=source,  # type: ignore[arg-type]
        warnings=warnings,
    )


def sample_current_portfolio(platform_account_id: str) -> PortfolioSnapshotResponse:
    return build_portfolio_snapshot(
        platform_account_id=platform_account_id,
        connected_financial_account_id="cfa-paper-lab",
        provider_environment="paper",
        total_equity=248620,
        cash_balance=53400,
        positions=[
            PortfolioPosition("SPY", 210, 105420, 501.52),
            PortfolioPosition("TLT", 540, 49260, 91.22),
            PortfolioPosition("GLD", 150, 40540, 270.27),
        ],
        as_of=datetime(2026, 5, 13, 14, 0, tzinfo=UTC),
    )
