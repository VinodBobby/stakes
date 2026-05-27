import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal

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


@dataclass(frozen=True)
class AlpacaRequestMetadata:
    provider: Literal["ALPACA"]
    provider_environment: AlpacaMode
    request_id: str
    endpoint: str
    requested_at: str
    raw_payload_stored: bool


@dataclass(frozen=True)
class AlpacaBarRecord:
    symbol: str
    timestamp: str
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: int = 0

    @property
    def open_price(self) -> float:
        return self.close if self.open is None else self.open

    @property
    def high_price(self) -> float:
        return self.close if self.high is None else self.high

    @property
    def low_price(self) -> float:
        return self.close if self.low is None else self.low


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
    ) -> tuple[list[AlpacaBarRecord], AlpacaRequestMetadata]:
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
            historical_bars_request_metadata(
                normalized_symbol,
                start_date,
                end_date,
                timeframe,
                adjustment,
                mode,
            ),
        )


def normalize_alpaca_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper()
    if not SUPPORTED_US_SYMBOL_PATTERN.fullmatch(normalized):
        raise ValueError("Unsupported Alpaca symbol")
    return normalized


def historical_bars_request_metadata(
    symbol: str,
    start_date: str,
    end_date: str,
    timeframe: str,
    adjustment: str,
    mode: AlpacaMode,
) -> AlpacaRequestMetadata:
    normalized_start = start_date.replace("-", "")
    normalized_end = end_date.replace("-", "")
    return AlpacaRequestMetadata(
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


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 30, tzinfo=UTC).isoformat().replace(
        "+00:00",
        "Z",
    )


SAMPLE_ALPACA_BARS = {
    "AAPL": [
        AlpacaBarRecord("AAPL", "2021-01-04T21:00:00Z", 129.41),
        AlpacaBarRecord("AAPL", "2022-01-03T21:00:00Z", 182.01),
        AlpacaBarRecord("AAPL", "2023-01-03T21:00:00Z", 125.07),
        AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 185.64),
        AlpacaBarRecord("AAPL", "2025-01-02T21:00:00Z", 243.85),
        AlpacaBarRecord("AAPL", "2025-12-31T21:00:00Z", 256.42),
    ],
    "MSFT": [
        AlpacaBarRecord("MSFT", "2021-01-04T21:00:00Z", 217.69),
        AlpacaBarRecord("MSFT", "2022-01-03T21:00:00Z", 334.75),
        AlpacaBarRecord("MSFT", "2023-01-03T21:00:00Z", 239.58),
        AlpacaBarRecord("MSFT", "2024-01-02T21:00:00Z", 370.87),
        AlpacaBarRecord("MSFT", "2025-01-02T21:00:00Z", 418.58),
        AlpacaBarRecord("MSFT", "2025-12-31T21:00:00Z", 461.12),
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
