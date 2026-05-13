import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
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


def _asset_warnings(record: AlpacaAssetRecord) -> list[str]:
    warnings: list[str] = []
    if record.asset_class != "us_equity":
        warnings.append("ALPACA_US_EQUITY_REQUIRED")
    if not record.active:
        warnings.append("ALPACA_ASSET_NOT_ACTIVE")
    if not record.tradable:
        warnings.append("ALPACA_ASSET_NOT_TRADABLE")
    return warnings
