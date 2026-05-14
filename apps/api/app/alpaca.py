import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import HTTPException

from app.schemas import (
    AlpacaRequestMetadataResponse,
    AssetValidationResponse,
)

AlpacaMode = Literal["paper", "real"]

ALPACA_PAPER_API_URL_DEFAULT = "https://paper-api.alpaca.markets"
ALPACA_REAL_API_URL_DEFAULT = "https://api.alpaca.markets"
ALPACA_MARKET_DATA_API_URL_DEFAULT = "https://data.alpaca.markets"
SUPPORTED_US_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")


@dataclass(frozen=True)
class AlpacaCredentials:
    api_key: str
    api_secret: str
    api_url: str

    def auth_headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.api_secret,
        }


@dataclass(frozen=True)
class AlpacaSettings:
    paper: AlpacaCredentials
    real: AlpacaCredentials
    market_data_api_url: str

    def credentials_for(self, mode: AlpacaMode) -> AlpacaCredentials:
        if mode == "paper":
            return self.paper
        return self.real


def load_alpaca_settings() -> AlpacaSettings:
    return AlpacaSettings(
        paper=AlpacaCredentials(
            api_key=os.getenv("ALPACA_PAPER_API_KEY", ""),
            api_secret=os.getenv("ALPACA_PAPER_API_SECRET", ""),
            api_url=os.getenv("ALPACA_PAPER_API_URL", ALPACA_PAPER_API_URL_DEFAULT),
        ),
        real=AlpacaCredentials(
            api_key=os.getenv("ALPACA_REAL_API_KEY", ""),
            api_secret=os.getenv("ALPACA_REAL_API_SECRET", ""),
            api_url=os.getenv("ALPACA_REAL_API_URL", ALPACA_REAL_API_URL_DEFAULT),
        ),
        market_data_api_url=os.getenv(
            "ALPACA_MARKET_DATA_API_URL", ALPACA_MARKET_DATA_API_URL_DEFAULT
        ),
    )


@dataclass(frozen=True)
class AlpacaAssetRecord:
    provider_asset_id: str
    symbol: str
    name: str
    asset_class: str
    exchange: str
    active: bool
    tradable: bool
    fractional_tradable: bool
    marginable: bool
    shortable: bool
    easy_to_borrow: bool


@dataclass(frozen=True)
class AlpacaAccountRecord:
    account_id: str
    currency: str
    equity: float
    cash: float
    buying_power: float
    status: str
    trading_blocked: bool = False
    transfers_blocked: bool = False
    account_blocked: bool = False


@dataclass(frozen=True)
class AlpacaPositionRecord:
    symbol: str
    quantity: float
    market_value: float
    average_entry_price: float | None = None
    data_status: str = "fresh"


@dataclass(frozen=True)
class AlpacaBarRecord:
    symbol: str
    timestamp: str
    close: float


@dataclass(frozen=True)
class AlpacaOrderRecord:
    provider_order_id: str
    client_order_id: str
    symbol: str
    side: Literal["buy", "sell"]
    notional: float
    quantity: float | None
    filled_quantity: float
    filled_average_price: float | None
    status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    submitted_at: str
    filled_at: str | None


class StaticAlpacaAssetGateway:
    """Local Alpaca asset adapter shape used until authenticated calls are wired."""

    def __init__(self, assets: dict[str, AlpacaAssetRecord] | None = None) -> None:
        self.assets = assets or SAMPLE_ALPACA_ASSETS

    def validate_symbol(
        self,
        symbol: str,
        mode: AlpacaMode = "paper",
    ) -> AssetValidationResponse:
        normalized_symbol = normalize_alpaca_symbol(symbol)
        record = self.assets.get(normalized_symbol)
        request_metadata = _request_metadata(normalized_symbol, mode)
        validated_at = request_metadata.requested_at

        if record is None:
            return AssetValidationResponse(
                provider="ALPACA",
                provider_asset_id=None,
                symbol=normalized_symbol,
                name=None,
                asset_class="us_equity",
                exchange=None,
                status="unsupported",
                active=False,
                tradable=False,
                fractional_tradable=False,
                marginable=False,
                shortable=False,
                easy_to_borrow=False,
                validated_at=validated_at,
                request_metadata=request_metadata,
                warnings=["ALPACA_ASSET_NOT_FOUND"],
            )

        warnings = _asset_warnings(record)
        return AssetValidationResponse(
            provider="ALPACA",
            provider_asset_id=record.provider_asset_id,
            symbol=record.symbol,
            name=record.name,
            asset_class="us_equity",
            exchange=record.exchange,
            status="validated" if not warnings else "unsupported",
            active=record.active,
            tradable=record.tradable,
            fractional_tradable=record.fractional_tradable,
            marginable=record.marginable,
            shortable=record.shortable,
            easy_to_borrow=record.easy_to_borrow,
            validated_at=validated_at,
            request_metadata=request_metadata,
            warnings=warnings,
        )


class StaticAlpacaHistoricalBarsGateway:
    """Local historical bars adapter shape that returns metadata plus safe samples."""

    def __init__(
        self,
        bars: dict[str, list[AlpacaBarRecord]] | None = None,
    ) -> None:
        self.bars = bars or SAMPLE_ALPACA_BARS

    def fetch_bars(
        self,
        *,
        symbol: str,
        start_date: str,
        end_date: str,
        timeframe: str = "1Day",
        adjustment: str = "all",
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaBarRecord], AlpacaRequestMetadataResponse]:
        normalized_symbol = normalize_alpaca_symbol(symbol)
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        bars = [
            bar
            for bar in self.bars.get(normalized_symbol, [])
            if start <= date.fromisoformat(bar.timestamp[:10]) <= end
        ]
        return (
            bars,
            _historical_bars_request_metadata(
                normalized_symbol,
                start_date,
                end_date,
                timeframe,
                adjustment,
                mode,
            ),
        )


class StaticAlpacaPortfolioGateway:
    """Local paper account adapter shape used until authenticated calls are wired."""

    def __init__(
        self,
        accounts: dict[str, AlpacaAccountRecord] | None = None,
        positions: dict[str, list[AlpacaPositionRecord]] | None = None,
    ) -> None:
        self.accounts = accounts or SAMPLE_ALPACA_ACCOUNTS
        self.positions = positions or SAMPLE_ALPACA_POSITIONS

    def fetch_account(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        account = self.accounts.get(connected_financial_account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="ALPACA_ACCOUNT_NOT_FOUND")

        return account, _account_request_metadata(connected_financial_account_id, mode)

    def fetch_positions(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaPositionRecord], AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        return (
            self.positions.get(connected_financial_account_id, []),
            _positions_request_metadata(connected_financial_account_id, mode),
        )


class StaticAlpacaPaperOrdersGateway:
    """Local paper-orders adapter shape used until authenticated calls are wired."""

    def __init__(
        self,
        submitted_orders: dict[str, AlpacaOrderRecord] | None = None,
        reconciliation_steps: dict[str, list[AlpacaOrderRecord]] | None = None,
    ) -> None:
        self.submitted_orders: dict[str, AlpacaOrderRecord] = (
            dict(submitted_orders) if submitted_orders else {}
        )
        self.reconciliation_steps: dict[str, list[AlpacaOrderRecord]] = {
            client_order_id: list(steps)
            for client_order_id, steps in (reconciliation_steps or {}).items()
        }

    def submit_order(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: Literal["buy", "sell"],
        notional: float,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        existing = self.submitted_orders.get(client_order_id)
        if existing is not None:
            return existing, _orders_submit_request_metadata(client_order_id, mode)

        record = AlpacaOrderRecord(
            provider_order_id=f"alpaca-{client_order_id}",
            client_order_id=client_order_id,
            symbol=symbol,
            side=side,
            notional=notional,
            quantity=None,
            filled_quantity=0,
            filled_average_price=None,
            status="accepted",
            submitted_at=_timestamp(),
            filled_at=None,
        )
        self.submitted_orders[client_order_id] = record
        return record, _orders_submit_request_metadata(client_order_id, mode)

    def fetch_order(
        self,
        client_order_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]:
        if mode != "paper":
            raise HTTPException(status_code=422, detail="ALPACA_PAPER_REQUIRED")

        if client_order_id not in self.submitted_orders:
            raise HTTPException(status_code=404, detail="PROVIDER_ORDER_NOT_FOUND")

        steps = self.reconciliation_steps.get(client_order_id)
        if steps:
            self.submitted_orders[client_order_id] = steps.pop(0)
        return (
            self.submitted_orders[client_order_id],
            _orders_fetch_request_metadata(client_order_id, mode),
        )


SAMPLE_ALPACA_ASSETS = {
    symbol: AlpacaAssetRecord(
        provider_asset_id=f"alpaca-{symbol.lower()}",
        symbol=symbol,
        name=name,
        asset_class="us_equity",
        exchange=exchange,
        active=True,
        tradable=True,
        fractional_tradable=True,
        marginable=True,
        shortable=True,
        easy_to_borrow=True,
    )
    for symbol, name, exchange in [
        ("AAPL", "Apple Inc.", "NASDAQ"),
        ("MSFT", "Microsoft Corporation", "NASDAQ"),
        ("SPY", "SPDR S&P 500 ETF Trust", "ARCA"),
        ("QQQ", "Invesco QQQ Trust", "NASDAQ"),
        ("NVDA", "NVIDIA Corporation", "NASDAQ"),
        ("AVGO", "Broadcom Inc.", "NASDAQ"),
        ("TLT", "iShares 20+ Year Treasury Bond ETF", "NASDAQ"),
        ("GLD", "SPDR Gold Shares", "ARCA"),
        ("IWM", "iShares Russell 2000 ETF", "ARCA"),
        ("SHY", "iShares 1-3 Year Treasury Bond ETF", "NASDAQ"),
    ]
}

SAMPLE_ALPACA_ACCOUNTS = {
    "cfa-paper-lab": AlpacaAccountRecord(
        account_id="cfa-paper-lab",
        currency="USD",
        equity=248620,
        cash=53400,
        buying_power=106800,
        status="ACTIVE",
    ),
    "cfa-etf-paper": AlpacaAccountRecord(
        account_id="cfa-etf-paper",
        currency="USD",
        equity=180250,
        cash=44750,
        buying_power=89500,
        status="ACTIVE",
    ),
}

SAMPLE_ALPACA_POSITIONS = {
    "cfa-paper-lab": [
        AlpacaPositionRecord("SPY", 210, 105420, 501.52),
        AlpacaPositionRecord("TLT", 540, 49260, 91.22),
        AlpacaPositionRecord("GLD", 150, 40540, 270.27),
    ],
    "cfa-etf-paper": [
        AlpacaPositionRecord("QQQ", 120, 56520, 471),
        AlpacaPositionRecord("IWM", 230, 47720, 207.48),
        AlpacaPositionRecord("SHY", 380, 31260, 82.26),
    ],
}

SAMPLE_ALPACA_BARS = {
    "AAPL": [
        AlpacaBarRecord("AAPL", "2021-01-04T21:00:00Z", 129.41),
        AlpacaBarRecord("AAPL", "2022-01-03T21:00:00Z", 182.01),
        AlpacaBarRecord("AAPL", "2023-01-03T21:00:00Z", 125.07),
        AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 185.64),
        AlpacaBarRecord("AAPL", "2025-01-02T21:00:00Z", 243.85),
        AlpacaBarRecord("AAPL", "2025-12-31T21:00:00Z", 256.42),
    ],
    "SPY": [
        AlpacaBarRecord("SPY", "2021-01-04T21:00:00Z", 368.79),
        AlpacaBarRecord("SPY", "2022-01-03T21:00:00Z", 477.71),
        AlpacaBarRecord("SPY", "2023-01-03T21:00:00Z", 380.82),
        AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 472.65),
        AlpacaBarRecord("SPY", "2025-01-02T21:00:00Z", 584.64),
        AlpacaBarRecord("SPY", "2025-12-31T21:00:00Z", 612.15),
    ],
    "QQQ": [
        AlpacaBarRecord("QQQ", "2021-01-04T21:00:00Z", 309.31),
        AlpacaBarRecord("QQQ", "2022-01-03T21:00:00Z", 401.68),
        AlpacaBarRecord("QQQ", "2023-01-03T21:00:00Z", 264.48),
        AlpacaBarRecord("QQQ", "2024-01-02T21:00:00Z", 396.28),
        AlpacaBarRecord("QQQ", "2025-01-02T21:00:00Z", 510.23),
        AlpacaBarRecord("QQQ", "2025-12-31T21:00:00Z", 544.1),
    ],
}


def normalize_alpaca_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not SUPPORTED_US_SYMBOL_PATTERN.fullmatch(normalized) or normalized == "CASH":
        raise HTTPException(
            status_code=422,
            detail="SUPPORTED_US_EQUITY_OR_ETF_SYMBOL_REQUIRED",
        )
    return normalized


def validate_alpaca_assets(
    symbols: list[str],
    *,
    mode: AlpacaMode = "paper",
    gateway: StaticAlpacaAssetGateway | None = None,
) -> list[AssetValidationResponse]:
    adapter = gateway or StaticAlpacaAssetGateway()
    return [adapter.validate_symbol(symbol, mode) for symbol in symbols]


def validate_tradable_alpaca_asset(
    symbol: str,
    *,
    mode: AlpacaMode = "paper",
    gateway: StaticAlpacaAssetGateway | None = None,
) -> AssetValidationResponse:
    validation = validate_alpaca_assets([symbol], mode=mode, gateway=gateway)[0]
    if validation.status != "validated":
        raise HTTPException(
            status_code=422,
            detail=validation.warnings[0]
            if validation.warnings
            else "ALPACA_ASSET_UNSUPPORTED",
        )
    return validation


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 15, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _request_metadata(
    symbol: str,
    mode: AlpacaMode,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-assets-{mode}-{symbol.lower()}",
        endpoint=f"/v2/assets/{symbol}",
        requested_at=_timestamp(),
        raw_payload_stored=False,
    )


def _account_request_metadata(
    connected_financial_account_id: str,
    mode: AlpacaMode,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-account-{mode}-{connected_financial_account_id}",
        endpoint="/v2/account",
        requested_at=_timestamp(),
        raw_payload_stored=False,
    )


def _positions_request_metadata(
    connected_financial_account_id: str,
    mode: AlpacaMode,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-positions-{mode}-{connected_financial_account_id}",
        endpoint="/v2/positions",
        requested_at=_timestamp(),
        raw_payload_stored=False,
    )


def _orders_submit_request_metadata(
    client_order_id: str,
    mode: AlpacaMode,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-orders-submit-{mode}-{client_order_id}",
        endpoint="/v2/orders",
        requested_at=_timestamp(),
        raw_payload_stored=False,
    )


def _orders_fetch_request_metadata(
    client_order_id: str,
    mode: AlpacaMode,
) -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=f"alpaca-orders-fetch-{mode}-{client_order_id}",
        endpoint=f"/v2/orders/by_client_order_id/{client_order_id}",
        requested_at=_timestamp(),
        raw_payload_stored=False,
    )


def _historical_bars_request_metadata(
    symbol: str,
    start_date: str,
    end_date: str,
    timeframe: str,
    adjustment: str,
    mode: AlpacaMode,
) -> AlpacaRequestMetadataResponse:
    normalized_start = start_date.replace("-", "")
    normalized_end = end_date.replace("-", "")
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment=mode,
        request_id=(
            f"alpaca-bars-{mode}-{symbol.lower()}-"
            f"{timeframe.lower()}-{adjustment}-{normalized_start}-{normalized_end}"
        ),
        endpoint="/v2/stocks/bars",
        requested_at=_timestamp(),
        raw_payload_stored=False,
    )


def _asset_warnings(record: AlpacaAssetRecord) -> list[str]:
    warnings: list[str] = []
    if record.asset_class != "us_equity":
        warnings.append("ALPACA_US_EQUITY_REQUIRED")
    if not record.active:
        warnings.append("ALPACA_ASSET_NOT_ACTIVE")
    if not record.tradable:
        warnings.append("ALPACA_ASSET_NOT_TRADABLE")
    return warnings
