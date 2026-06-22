from __future__ import annotations

import re
from typing import Any

from app.jobs import WorkerJobEnvelope

TRADE_CALL_JOB_KIND = "verified_trade_call"
SUPPORTED_US_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")


def is_verified_trade_call_job(envelope: WorkerJobEnvelope) -> bool:
    return (
        envelope.job_name == "strategy_validation"
        and envelope.payload.get("kind") == TRADE_CALL_JOB_KIND
    )


def build_verified_trade_call_job_result(
    envelope: WorkerJobEnvelope,
) -> dict[str, Any]:
    if envelope.job_name != "strategy_validation":
        raise ValueError("Verified trade call jobs must use strategy_validation")
    if envelope.payload.get("kind") != TRADE_CALL_JOB_KIND:
        raise ValueError("Worker job payload is not a verified trade call")

    ticker = _required_symbol(envelope.payload.get("ticker"))
    run_id = _required_str(envelope.payload, "run_id")
    timeframe = _literal(envelope.payload, "timeframe", {"swing"})
    strategy_type = _literal(envelope.payload, "strategy_type", {"long_only"})
    minimum_rr = _positive_float(envelope.payload, "minimum_rr")
    risk_per_trade_pct = _non_negative_float(
        envelope.payload,
        "risk_per_trade_pct",
    )
    max_spread_pct = _positive_float(envelope.payload, "max_spread_pct")
    minimum_liquidity = _non_negative_int(envelope.payload, "minimum_liquidity")
    require_human_approval = bool(
        envelope.payload.get("require_human_approval", True)
    )

    return {
        "kind": TRADE_CALL_JOB_KIND,
        "run_id": run_id,
        "ticker": ticker,
        "timeframe": timeframe,
        "strategy_type": strategy_type,
        "status": "validated",
        "request": {
            "minimum_rr": minimum_rr,
            "risk_per_trade_pct": risk_per_trade_pct,
            "max_spread_pct": max_spread_pct,
            "minimum_liquidity": minimum_liquidity,
            "require_human_approval": require_human_approval,
        },
        "result_summary": {
            "trade_call_status": "worker_validated",
            "paper_execution": "disabled",
            "human_approval_required": "yes" if require_human_approval else "no",
        },
    }


def _required_str(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Verified trade call payload is missing {key}")
    return value.strip()


def _required_symbol(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Verified trade call payload is missing ticker")
    ticker = value.strip().upper()
    if not SUPPORTED_US_SYMBOL_PATTERN.fullmatch(ticker):
        raise ValueError("Verified trade call ticker must be a US equity or ETF")
    return ticker


def _literal(payload: dict[str, Any], key: str, allowed: set[str]) -> str:
    value = _required_str(payload, key)
    if value not in allowed:
        raise ValueError(f"Verified trade call payload has unsupported {key}")
    return value


def _positive_float(payload: dict[str, Any], key: str) -> float:
    value = payload.get(key)
    if not isinstance(value, int | float) or value <= 0:
        raise ValueError(f"Verified trade call payload has invalid {key}")
    return float(value)


def _non_negative_float(payload: dict[str, Any], key: str) -> float:
    value = payload.get(key)
    if not isinstance(value, int | float) or value < 0:
        raise ValueError(f"Verified trade call payload has invalid {key}")
    return float(value)


def _non_negative_int(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or value < 0:
        raise ValueError(f"Verified trade call payload has invalid {key}")
    return value
