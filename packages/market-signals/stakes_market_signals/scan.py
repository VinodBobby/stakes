"""Market scan identity and filter bounds shared by the API and worker.

The API validates manual scan requests against the same bounds the worker
enforces and derives the same scan run ID, so a queued scan can be read back
by ID before the worker runs it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

MARKET_SCAN_JOB_NAME = "market_scan"
MARKET_SCAN_QUEUE = "stakes:market_scan"
DEFAULT_SCAN_UNIVERSE_ID = "platform_default"
DEFAULT_MAX_FINALISTS = 10
MAX_FINALISTS_LIMIT = 25
MIN_CLOSE = 10.0
MIN_ATR_PCT = 1.0
MAX_ATR_PCT = 8.0
# Overrides may only tighten the defaults; filters are never relaxed.
FILTER_OVERRIDE_BOUNDS: Mapping[str, tuple[float, float]] = {
    "min_close": (MIN_CLOSE, 100_000.0),
    "min_avg_dollar_volume_20": (0.0, 1e13),
    "min_atr_pct": (MIN_ATR_PCT, MAX_ATR_PCT),
    "max_atr_pct": (MIN_ATR_PCT, MAX_ATR_PCT),
}
EXCLUSION_CODES = (
    "STALE_DATA",
    "PRICE_BELOW_MIN",
    "LIQUIDITY_BELOW_MIN",
    "INSUFFICIENT_HISTORY",
    "VOLATILITY_OUT_OF_RANGE",
    "NO_SETUP",
    "EXTENDED",
    "REGIME_RISK_OFF",
)


def market_scan_run_id(
    platform_account_id: str,
    *,
    session_date: str,
    universe_id: str,
    max_finalists: int,
    filter_overrides: Mapping[str, float],
) -> str:
    """Same account and request always map to the same scan run."""

    key = json.dumps(
        {
            "platform_account_id": platform_account_id,
            "session_date": session_date,
            "universe_id": universe_id,
            "max_finalists": max_finalists,
            "filter_overrides": {
                name: float(value) for name, value in sorted(filter_overrides.items())
            },
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"scan-{hashlib.sha256(key.encode()).hexdigest()[:32]}"


def market_scan_request_key(
    platform_account_id: str,
    session_date: str,
    scan_run_id: str | None = None,
) -> str:
    """The scheduled key; a non-default manual request appends its scan ID."""

    base = f"{platform_account_id}:market-scan:{session_date}"
    return f"{base}:{scan_run_id}" if scan_run_id else base


def market_scan_job_id(request_key: str) -> str:
    return f"job-{hashlib.sha256(request_key.encode()).hexdigest()[:16]}"


def is_default_scan_request(
    *,
    universe_id: str,
    max_finalists: int,
    filter_overrides: Mapping[str, Any],
) -> bool:
    return (
        universe_id == DEFAULT_SCAN_UNIVERSE_ID
        and max_finalists == DEFAULT_MAX_FINALISTS
        and not filter_overrides
    )
