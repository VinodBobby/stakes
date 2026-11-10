"""Configured symbol universes for daily market-data ingestion."""

from __future__ import annotations

from stakes_market_signals.universes import (
    BENCHMARK_SYMBOL,
    PLATFORM_DEFAULT_UNIVERSE_ID,
    UNIVERSES,
    UnknownUniverseError,
    resolve_universe,
)

__all__ = [
    "BENCHMARK_SYMBOL",
    "PLATFORM_DEFAULT_UNIVERSE_ID",
    "UNIVERSES",
    "UnknownUniverseError",
    "resolve_universe",
]
