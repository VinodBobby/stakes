from __future__ import annotations

import math
import re
from typing import Any

from app.jobs import WorkerJobEnvelope

TRADE_CALL_JOB_KIND = "verified_trade_call"
SUPPORTED_US_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")
RETRYABLE_VERIFIER_FIELDS = frozenset(
    {
        "data_freshness",
        "market_data",
        "provider_request",
        "source_traceability",
    }
)
VERIFIED_TRADE_CALL_PAYLOAD_FIELDS = frozenset(
    {
        "kind",
        "run_id",
        "ticker",
        "timeframe",
        "strategy_type",
        "minimum_rr",
        "risk_per_trade_pct",
        "max_spread_pct",
        "minimum_liquidity",
        "require_human_approval",
        "retryable_verifier_fields",
    }
)


class VerifiedTradeCallPayloadError(ValueError):
    """Non-retryable verified trade-call payload validation failure."""


class RetryableTradeCallVerificationError(RuntimeError):
    """Retryable verifier failure caused by transient source fields."""

    def __init__(self, fields: list[str]) -> None:
        self.fields = fields
        super().__init__(
            "Retryable verified trade call verifier fields failed: "
            f"{', '.join(fields)}"
        )


def validate_verified_trade_call_payload(payload: dict[str, Any]) -> None:
    """Validate a typed trade-call payload before worker state changes."""

    unknown_fields = sorted(set(payload) - VERIFIED_TRADE_CALL_PAYLOAD_FIELDS)
    if unknown_fields:
        raise VerifiedTradeCallPayloadError(
            "Verified trade call payload contains unknown fields: "
            + ", ".join(unknown_fields)
        )
    if payload.get("kind") != TRADE_CALL_JOB_KIND:
        raise VerifiedTradeCallPayloadError(
            "Worker job payload is not a verified trade call"
        )
    _required_symbol(payload.get("ticker"))
    _required_str(payload, "run_id")
    _literal(payload, "timeframe", {"swing"})
    _literal(payload, "strategy_type", {"long_only"})
    _positive_float(payload, "minimum_rr", maximum=10)
    _non_negative_float(payload, "risk_per_trade_pct", maximum=10)
    _positive_float(payload, "max_spread_pct", maximum=10)
    _non_negative_int(payload, "minimum_liquidity")
    require_human_approval = payload.get("require_human_approval", True)
    if not isinstance(require_human_approval, bool):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call require_human_approval must be a boolean"
        )
    _retryable_verifier_fields(payload)


def is_verified_trade_call_job(envelope: WorkerJobEnvelope) -> bool:
    return (
        envelope.job_name == "strategy_validation"
        and envelope.payload.get("kind") == TRADE_CALL_JOB_KIND
    )


def build_verified_trade_call_job_result(
    envelope: WorkerJobEnvelope,
) -> dict[str, Any]:
    if envelope.job_name != "strategy_validation":
        raise VerifiedTradeCallPayloadError(
            "Verified trade call jobs must use strategy_validation"
        )
    if envelope.payload.get("kind") != TRADE_CALL_JOB_KIND:
        raise VerifiedTradeCallPayloadError(
            "Worker job payload is not a verified trade call"
        )

    validate_verified_trade_call_payload(envelope.payload)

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
    retryable_verifier_fields = _retryable_verifier_fields(envelope.payload)
    if retryable_verifier_fields:
        raise RetryableTradeCallVerificationError(retryable_verifier_fields)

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
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload is missing {key}"
        )
    return value.strip()


def _required_symbol(value: object) -> str:
    if not isinstance(value, str):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call payload is missing ticker"
        )
    ticker = value.strip().upper()
    if not SUPPORTED_US_SYMBOL_PATTERN.fullmatch(ticker):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call ticker must be a US equity or ETF"
        )
    return ticker


def _literal(payload: dict[str, Any], key: str, allowed: set[str]) -> str:
    value = _required_str(payload, key)
    if value not in allowed:
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has unsupported {key}"
        )
    return value


def _positive_float(
    payload: dict[str, Any],
    key: str,
    *,
    maximum: float | None = None,
) -> float:
    value = payload.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
        or (maximum is not None and value > maximum)
    ):
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has invalid {key}"
        )
    return float(value)


def _non_negative_float(
    payload: dict[str, Any],
    key: str,
    *,
    maximum: float | None = None,
) -> float:
    value = payload.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value < 0
        or (maximum is not None and value > maximum)
    ):
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has invalid {key}"
        )
    return float(value)


def _non_negative_int(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has invalid {key}"
        )
    return value


def _retryable_verifier_fields(payload: dict[str, Any]) -> list[str]:
    value = payload.get("retryable_verifier_fields", [])
    if value is None:
        return []
    if not isinstance(value, list):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call retryable verifier fields must be a list"
        )

    fields: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise VerifiedTradeCallPayloadError(
                "Verified trade call retryable verifier field must be a string"
            )
        field = item.strip()
        if field not in RETRYABLE_VERIFIER_FIELDS:
            raise VerifiedTradeCallPayloadError(
                "Verified trade call retryable verifier field is unsupported"
            )
        fields.append(field)
    return fields
