from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, EmailStr


class HealthResponse(BaseModel):
    service: str
    status: Literal["ok"]
    version: str


class MeResponse(BaseModel):
    user_id: str
    email: EmailStr
    profile_type: Literal["admin", "regular_user"]
    active_platform_account_id: Optional[str]  # noqa: UP007
    accessible_platform_account_ids: list[str]


class PortfolioHoldingResponse(BaseModel):
    holding_type: Literal["stock", "cash"]
    symbol: str
    quantity: float | None
    market_value: float
    allocation_pct: float
    average_entry_price: float | None = None
    data_status: Literal["fresh", "stale", "incomplete", "missing"]


class PortfolioSnapshotResponse(BaseModel):
    id: str
    platform_account_id: str
    connected_financial_account_id: str
    provider: Literal["Alpaca", "Manual CSV"]
    provider_environment: Literal["paper", "live_read_only", "manual"]
    currency: str
    total_equity: float
    stock_market_value: float
    cash_balance: float
    cash_allocation_pct: float
    holdings: list[PortfolioHoldingResponse]
    freshness_status: Literal["fresh", "stale", "incomplete", "missing"]
    reconciliation_status: Literal["reconciled", "unreconciled"]
    as_of: str
    source: Literal["alpaca_account_sync", "manual_import"]
    warnings: list[str]
