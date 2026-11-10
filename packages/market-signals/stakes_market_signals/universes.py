"""Configured symbol universes shared by ingestion and trade-call risk cohorts."""

from __future__ import annotations

BENCHMARK_SYMBOL = "SPY"

PLATFORM_DEFAULT_UNIVERSE_ID = "platform_default"

_BROAD_MARKET_ETFS = ("SPY", "QQQ", "IWM", "DIA")
_SECTOR_ETFS = (
    "XLB",
    "XLC",
    "XLE",
    "XLF",
    "XLI",
    "XLK",
    "XLP",
    "XLRE",
    "XLU",
    "XLV",
    "XLY",
)
_LARGE_CAPS = (
    "AAPL",
    "ABBV",
    "ABT",
    "ACN",
    "ADBE",
    "AMAT",
    "AMD",
    "AMZN",
    "AVGO",
    "BAC",
    "CAT",
    "COST",
    "CRM",
    "CSCO",
    "CVX",
    "DIS",
    "GE",
    "GOOGL",
    "GS",
    "HD",
    "IBM",
    "INTU",
    "ISRG",
    "JNJ",
    "JPM",
    "KO",
    "LIN",
    "LLY",
    "MA",
    "MCD",
    "META",
    "MRK",
    "MSFT",
    "NFLX",
    "NOW",
    "NVDA",
    "ORCL",
    "PEP",
    "PG",
    "QCOM",
    "TMO",
    "TSLA",
    "TXN",
    "UNH",
    "V",
    "WFC",
    "WMT",
    "XOM",
)

UNIVERSES: dict[str, tuple[str, ...]] = {
    PLATFORM_DEFAULT_UNIVERSE_ID: tuple(
        sorted({*_BROAD_MARKET_ETFS, *_SECTOR_ETFS, *_LARGE_CAPS})
    ),
}


class UnknownUniverseError(ValueError):
    """The requested universe is not configured."""


def resolve_universe(universe_id: str) -> tuple[str, ...]:
    """Universe symbols, always including the benchmark."""

    try:
        symbols = UNIVERSES[universe_id]
    except KeyError as error:
        raise UnknownUniverseError(f"UNIVERSE_UNKNOWN:{universe_id}") from error
    return tuple(sorted({*symbols, BENCHMARK_SYMBOL}))
