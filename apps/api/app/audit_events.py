from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.schemas import AlpacaRequestMetadataResponse, AuditEventResponse

AuditAction = Literal[
    "strategy.created",
    "strategy.validation_completed",
    "decision.evaluated",
    "backtest.completed",
    "confidence.changed",
    "order_preview.created",
    "paper_order.submitted",
    "alpaca.request_recorded",
    "broker_fallback.used",
]
AuditObjectType = Literal[
    "strategy",
    "validation",
    "decision",
    "backtest",
    "confidence",
    "order_preview",
    "paper_order",
    "alpaca_request",
    "broker_fallback_policy",
]
AuditOutcome = Literal["succeeded", "blocked", "failed"]


def _timestamp(minutes: int = 0) -> str:
    return (
        datetime(2026, 5, 13, 15, 40, tzinfo=UTC) + timedelta(minutes=minutes)
    ).isoformat().replace("+00:00", "Z")


def _stable_key(parts: list[str]) -> str:
    encoded = "|".join(parts).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


def record_audit_event(
    *,
    platform_account_id: str,
    action: AuditAction,
    object_type: AuditObjectType,
    object_id: str,
    actor_type: Literal["user", "system", "provider"] = "system",
    actor_id: str = "stakes-api",
    outcome: AuditOutcome = "succeeded",
    reason_codes: list[str] | None = None,
    request_metadata: AlpacaRequestMetadataResponse | None = None,
    occurred_at: str | None = None,
) -> AuditEventResponse:
    event_reason_codes = reason_codes or []
    event_time = occurred_at or _timestamp()
    key_parts = [
        platform_account_id,
        action,
        object_type,
        object_id,
        outcome,
        event_time,
    ]
    stable_suffix = _stable_key(key_parts)

    return AuditEventResponse(
        audit_event_id=f"aud-{stable_suffix}",
        platform_account_id=platform_account_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        outcome=outcome,
        reason_codes=event_reason_codes,
        request_metadata=request_metadata,
        idempotency_key=f"audit:{stable_suffix}",
        occurred_at=event_time,
    )


def _alpaca_request_metadata() -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment="paper",
        request_id="alpaca-assets-paper-aapl",
        endpoint="/v2/assets/AAPL",
        requested_at=_timestamp(7),
        raw_payload_stored=False,
    )


def sample_audit_events(platform_account_id: str) -> list[AuditEventResponse]:
    return [
        record_audit_event(
            platform_account_id=platform_account_id,
            actor_type="user",
            actor_id="admin-operator",
            action="strategy.created",
            object_type="strategy",
            object_id="strat-aapl-cash",
            reason_codes=["STRATEGY_VERSION_CREATED"],
            occurred_at=_timestamp(0),
        ),
        record_audit_event(
            platform_account_id=platform_account_id,
            action="strategy.validation_completed",
            object_type="validation",
            object_id="val-strat-aapl-cash-v1",
            reason_codes=["RULE_SCHEMA_VALIDATED", "ASSET_VALIDATION_PASSED"],
            occurred_at=_timestamp(1),
        ),
        record_audit_event(
            platform_account_id=platform_account_id,
            action="decision.evaluated",
            object_type="decision",
            object_id="dec-strat-aapl-cash-current",
            outcome="blocked",
            reason_codes=["PORTFOLIO_STALE_OR_UNRECONCILED"],
            occurred_at=_timestamp(2),
        ),
        record_audit_event(
            platform_account_id=platform_account_id,
            action="backtest.completed",
            object_type="backtest",
            object_id="bt-strat-aapl-cash-v1-aapl",
            reason_codes=["RAW_ALPACA_BARS_NOT_STORED"],
            occurred_at=_timestamp(3),
        ),
        record_audit_event(
            platform_account_id=platform_account_id,
            action="confidence.changed",
            object_type="confidence",
            object_id="conf-strat-aapl-cash-v1-system-validation",
            reason_codes=["CONFIDENCE_HISTORY_APPENDED"],
            occurred_at=_timestamp(4),
        ),
        record_audit_event(
            platform_account_id=platform_account_id,
            action="order_preview.created",
            object_type="order_preview",
            object_id="prev-strat-aapl-cash-current",
            outcome="blocked",
            reason_codes=["INSUFFICIENT_CASH_AFTER_BUFFER"],
            occurred_at=_timestamp(5),
        ),
        record_audit_event(
            platform_account_id=platform_account_id,
            action="paper_order.submitted",
            object_type="paper_order",
            object_id="paper-order-example",
            reason_codes=["CLIENT_ORDER_ID_RECORDED"],
            occurred_at=_timestamp(6),
        ),
        record_audit_event(
            platform_account_id=platform_account_id,
            actor_type="provider",
            actor_id="alpaca-paper",
            action="alpaca.request_recorded",
            object_type="alpaca_request",
            object_id="alpaca-assets-paper-aapl",
            reason_codes=["RAW_PROVIDER_PAYLOAD_NOT_STORED"],
            request_metadata=_alpaca_request_metadata(),
            occurred_at=_timestamp(7),
        ),
    ]


def list_audit_events(
    platform_account_id: str,
    *,
    action: AuditAction | None = None,
    object_type: AuditObjectType | None = None,
    outcome: AuditOutcome | None = None,
) -> list[AuditEventResponse]:
    events = sample_audit_events(platform_account_id)
    if action is not None:
        events = [event for event in events if event.action == action]
    if object_type is not None:
        events = [event for event in events if event.object_type == object_type]
    if outcome is not None:
        events = [event for event in events if event.outcome == outcome]
    return events
