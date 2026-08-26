import json
import math
import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from stakes_runtime.config import (
    BrokerRuntimeSettings,
    EnvReader,
    read_broker_settings,
)

AlpacaMode = Literal["paper", "real"]

ALPACA_PAPER_API_URL_DEFAULT = "https://paper-api.alpaca.markets"
ALPACA_REAL_API_URL_DEFAULT = "https://api.alpaca.markets"
ALPACA_MARKET_DATA_API_URL_DEFAULT = "https://data.alpaca.markets"
ALPACA_ALLOWED_MARKET_DATA_HOSTS = frozenset({"data.alpaca.markets"})
SUPPORTED_US_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")


@dataclass(frozen=True)
class AlpacaCredentials:
    api_key: str
    api_secret: str
    api_url: str
    request_timeout_seconds: float = 10.0

    def is_configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def auth_headers(self) -> dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.api_secret,
        }


@dataclass(frozen=True)
class AlpacaSettings:
    paper: AlpacaCredentials
    real: AlpacaCredentials
    market_data: AlpacaCredentials

    @property
    def market_data_api_url(self) -> str:
        return self.market_data.api_url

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
    source: Literal["provider", "static_fixture"] = "provider"
    feed: str | None = None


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


def load_alpaca_settings(
    broker_settings: BrokerRuntimeSettings | None = None,
) -> AlpacaSettings:
    broker = broker_settings or read_broker_settings(EnvReader())
    return AlpacaSettings(
        paper=AlpacaCredentials(
            api_key=broker.alpaca_paper_api_key,
            api_secret=broker.alpaca_paper_api_secret,
            api_url=broker.alpaca_paper_api_url,
            request_timeout_seconds=broker.alpaca_request_timeout_seconds,
        ),
        real=AlpacaCredentials(
            api_key=broker.alpaca_real_api_key,
            api_secret=broker.alpaca_real_api_secret,
            api_url=broker.alpaca_real_api_url,
            request_timeout_seconds=broker.alpaca_request_timeout_seconds,
        ),
        market_data=AlpacaCredentials(
            api_key=broker.alpaca_market_data_api_key,
            api_secret=broker.alpaca_market_data_api_secret,
            api_url=broker.alpaca_market_data_api_url,
            request_timeout_seconds=broker.alpaca_request_timeout_seconds,
        ),
    )


def _static_data_enabled() -> bool:
    return (
        os.getenv("STAKES_DEMO_MODE", "").lower() in {"1", "true", "yes", "on"}
        and os.getenv("STAKES_ENVIRONMENT", "").lower() in {"local", "test"}
        and os.getenv("STAKES_AUTH_MODE", "").lower() in {"local", "test"}
    )


def _provider_error_code(message: str) -> ValueError:
    return ValueError(message)


def _market_data_json(
    credentials: AlpacaCredentials,
    *,
    query: dict[str, str],
) -> dict[str, object]:
    request = Request(
        f"{credentials.api_url.rstrip('/')}/v2/stocks/bars?{urlencode(query)}",
        headers=credentials.auth_headers(),
        method="GET",
    )
    try:
        timeout = credentials.request_timeout_seconds
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except json.JSONDecodeError as error:
        raise _provider_error_code("ALPACA_MARKET_DATA_RESPONSE_INVALID") from error
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        raise _provider_error_code("ALPACA_MARKET_DATA_PROVIDER_ERROR") from error
    if not isinstance(payload, dict):
        raise _provider_error_code("ALPACA_MARKET_DATA_RESPONSE_INVALID")
    return payload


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
                source="static_fixture",
            ),
        )


class AlpacaMarketDataHistoricalBarsGateway:
    """Provider-backed historical bars adapter for production worker jobs."""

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
        if end < start:
            raise _provider_error_code("MARKET_DATA_DATE_RANGE_INVALID")
        settings = load_alpaca_settings()
        parsed_url = urlparse(settings.market_data_api_url)
        if not (
            parsed_url.scheme == "https"
            and parsed_url.hostname in ALPACA_ALLOWED_MARKET_DATA_HOSTS
            and parsed_url.username is None
            and parsed_url.password is None
            and parsed_url.port is None
            and parsed_url.path in {"", "/"}
            and not parsed_url.query
            and not parsed_url.fragment
        ):
            raise _provider_error_code("ALPACA_MARKET_DATA_ENDPOINT_INVALID")
        if not settings.market_data.is_configured():
            raise _provider_error_code("ALPACA_MARKET_DATA_CREDENTIALS_REQUIRED")

        bars: list[AlpacaBarRecord] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()
        for _ in range(100):
            query = {
                "symbols": normalized_symbol,
                "start": f"{start_date}T00:00:00Z",
                "end": f"{end_date}T23:59:59Z",
                "timeframe": timeframe,
                "adjustment": adjustment,
                "feed": "iex",
                "limit": "1000",
                "sort": "asc",
            }
            if page_token is not None:
                query["page_token"] = page_token
            payload = _market_data_json(settings.market_data, query=query)
            raw_bars = payload.get("bars")
            if not isinstance(raw_bars, dict) or not isinstance(
                raw_bars.get(normalized_symbol), list
            ):
                raise _provider_error_code("ALPACA_MARKET_DATA_RESPONSE_INVALID")
            for raw_bar in raw_bars[normalized_symbol]:
                if not isinstance(raw_bar, dict):
                    raise _provider_error_code("ALPACA_MARKET_DATA_BAR_INVALID")
                bars.append(_provider_bar(raw_bar, normalized_symbol))
            next_token = payload.get("next_page_token")
            if not next_token:
                break
            if not isinstance(next_token, str) or next_token in seen_tokens:
                raise _provider_error_code("ALPACA_MARKET_DATA_PAGINATION_INVALID")
            seen_tokens.add(next_token)
            page_token = next_token
        else:
            raise _provider_error_code("ALPACA_MARKET_DATA_PAGINATION_LIMIT")

        bars.sort(key=lambda bar: bar.timestamp)
        if any(
            not (start <= date.fromisoformat(bar.timestamp[:10]) <= end)
            for bar in bars
        ):
            raise _provider_error_code("ALPACA_MARKET_DATA_BAR_OUT_OF_RANGE")
        if len({bar.timestamp for bar in bars}) != len(bars):
            raise _provider_error_code("ALPACA_MARKET_DATA_DUPLICATE_BAR")
        _validate_provider_coverage(
            bars,
            timeframe=timeframe,
            start=start,
            end=end,
        )
        return (
            bars,
            historical_bars_request_metadata(
                normalized_symbol,
                start_date,
                end_date,
                timeframe,
                adjustment,
                mode,
                source="provider",
            ),
        )


def _provider_bar(payload: dict[str, object], symbol: str) -> AlpacaBarRecord:
    raw_timestamp = payload.get("t")
    if not isinstance(raw_timestamp, str) or not raw_timestamp.strip():
        raise _provider_error_code("ALPACA_MARKET_DATA_TIMESTAMP_INVALID")
    try:
        timestamp = datetime.fromisoformat(
            raw_timestamp.replace("Z", "+00:00")
        )
        if timestamp.tzinfo is None:
            raise ValueError
        ohlc = [float(payload.get(key)) for key in ("o", "h", "l", "c")]
        volume = float(payload.get("v"))
    except (TypeError, ValueError) as error:
        raise _provider_error_code("ALPACA_MARKET_DATA_BAR_INVALID") from error
    if (
        any(not math.isfinite(value) or value <= 0 for value in ohlc)
        or not math.isfinite(volume)
        or volume < 0
        or not volume.is_integer()
        or ohlc[1] < max(ohlc[0], ohlc[3])
        or ohlc[2] > min(ohlc[0], ohlc[3])
    ):
        raise _provider_error_code("ALPACA_MARKET_DATA_BAR_INVALID")
    return AlpacaBarRecord(
        symbol=symbol,
        timestamp=timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        open=ohlc[0],
        high=ohlc[1],
        low=ohlc[2],
        close=ohlc[3],
        volume=int(volume),
    )


def _validate_provider_coverage(
    bars: list[AlpacaBarRecord],
    *,
    timeframe: str,
    start: date,
    end: date,
) -> None:
    if len(bars) < 2:
        raise _provider_error_code("ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE")
    timestamps = [
        datetime.fromisoformat(bar.timestamp.replace("Z", "+00:00"))
        for bar in bars
    ]
    if timeframe == "1Day":
        bar_dates = [timestamp.date() for timestamp in timestamps]
        expected_business_dates = _us_equity_trading_dates(start, end)
        if set(bar_dates) != expected_business_dates:
            raise _provider_error_code("ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE")
        if any(
            current.date() == previous.date()
            or current - previous < timedelta(hours=20)
            for previous, current in zip(timestamps, timestamps[1:], strict=False)
        ):
            raise _provider_error_code("ALPACA_MARKET_DATA_TIMEFRAME_MISMATCH")
        return
    if timeframe != "1Hour":
        raise _provider_error_code("ALPACA_MARKET_DATA_TIMEFRAME_INVALID")
    bars_by_date: dict[date, list[datetime]] = {}
    for timestamp in timestamps:
        bars_by_date.setdefault(timestamp.date(), []).append(timestamp)
    expected_business_dates = _us_equity_trading_dates(start, end)
    if set(bars_by_date) != expected_business_dates or any(
        len(day_bars) < 6 for day_bars in bars_by_date.values()
    ) or any(
        day_bars[-1] - day_bars[0] < timedelta(hours=5)
        for day_bars in bars_by_date.values()
    ):
        raise _provider_error_code("ALPACA_MARKET_DATA_COVERAGE_INCOMPLETE")
    if any(
        current - previous < timedelta(minutes=45)
        or current - previous > timedelta(hours=2)
        for day_bars in bars_by_date.values()
        for previous, current in zip(day_bars, day_bars[1:], strict=False)
    ):
        raise _provider_error_code("ALPACA_MARKET_DATA_TIMEFRAME_MISMATCH")


def _us_equity_trading_dates(start: date, end: date) -> set[date]:
    holidays: set[date] = set()
    for year in range(start.year - 1, end.year + 2):
        for month, day in ((1, 1), (7, 4), (12, 25)):
            observed = date(year, month, day)
            if observed.weekday() == 5:
                observed -= timedelta(days=1)
            elif observed.weekday() == 6:
                observed += timedelta(days=1)
            holidays.add(observed)
        if year >= 2022:
            observed = date(year, 6, 19)
            if observed.weekday() == 5:
                observed -= timedelta(days=1)
            elif observed.weekday() == 6:
                observed += timedelta(days=1)
            holidays.add(observed)
        holidays.update(
            {
                _nth_weekday(year, 1, 0, 3),
                _nth_weekday(year, 2, 0, 3),
                _last_weekday(year, 5, 0),
                _nth_weekday(year, 9, 0, 1),
                _nth_weekday(year, 11, 3, 4),
                _easter_sunday(year) - timedelta(days=2),
            }
        )
    return {
        start + timedelta(days=offset)
        for offset in range((end - start).days + 1)
        if (start + timedelta(days=offset)).weekday() < 5
        and (start + timedelta(days=offset)) not in holidays
    }


def _nth_weekday(year: int, month: int, weekday: int, ordinal: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (ordinal - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    first_of_next_month = date(year + (month == 12), month % 12 + 1, 1)
    last = first_of_next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    easter_weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * easter_weekday_offset) // 451
    month = (h + easter_weekday_offset - 7 * m + 114) // 31
    day = (h + easter_weekday_offset - 7 * m + 114) % 31 + 1
    return date(year, month, day)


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
    *,
    source: Literal["provider", "static_fixture"] = "provider",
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
        source=source,
        feed="iex" if source == "provider" else None,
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


def default_alpaca_historical_bars_gateway() -> (
    StaticAlpacaHistoricalBarsGateway | AlpacaMarketDataHistoricalBarsGateway
):
    if _static_data_enabled():
        return StaticAlpacaHistoricalBarsGateway()
    return AlpacaMarketDataHistoricalBarsGateway()
