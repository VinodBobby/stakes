from __future__ import annotations

import hashlib
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool
from stakes_runtime.errors import StakesError

from app.config import settings
from app.demo import is_demo_mode_enabled
from app.schemas import (
    AlpacaRequestMetadataResponse,
    AuditEventResponse,
    ProviderRequestMetadataResponse,
)

AuditAction = Literal[
    "account.context_switched",
    "strategy.created",
    "strategy.validation_completed",
    "strategy.lifecycle_changed",
    "strategy.policy_revised",
    "decision.evaluated",
    "backtest.completed",
    "confidence.changed",
    "paper_order.approved",
    "order_preview.created",
    "paper_order.submitted",
    "paper_order.reconciled",
    "paper_order.recovery_retried",
    "paper_order.recovery_confirmed",
    "paper_order.recovery_cancelled",
    "paper_order.recovery_resolved",
    "paper_order.cancelled",
    "paper_order.replaced",
    "execution.emergency_stop_armed",
    "execution.emergency_stop_released",
    "alpaca.request_recorded",
    "broker_fallback.used",
    "prediction_market.position_sync_blocked",
    "prediction_market.real_cancel_blocked",
    "prediction_market.real_preview_blocked",
    "prediction_market.real_reconciliation_blocked",
    "prediction_market.real_submit_blocked",
    "prediction_market.resolution_sync_blocked",
    "prediction_market.risk_evaluated",
    "prediction_market.simulated_preview_created",
    "prediction_market.watchlist_item_added",
    "prediction_market.watchlist_item_removed",
    "prediction_market.watchlist_research_updated",
    "risk.override_created",
    "release.gate_signed_off",
    "pilot.enrollment_activated",
    "pilot.enrollment_deactivated",
    "pilot.enrollment_expired",
    "pilot.enrollment_renewed",
    "notification.broadcast_queued",
    "notification.broadcast_cancelled",
    "subscription.confirmed",
    "subscription.unsubscribed",
    "subscription.resubscribed",
    "subscription_list.created",
    "subscription_list.updated",
    "subscription.batch_upserted",
    "subscription.batch_unsubscribed",
    "contact.erased",
    "contact_import.queued",
    "service_principal.created",
    "service_principal.rotated",
    "service_principal.paused",
    "service_principal.revoked",
    "trade_plan.created",
    "trade_plan.state_changed",
    "market_scan.requested",
    "market_scan.completed",
]
AuditObjectType = Literal[
    "platform_account",
    "strategy",
    "validation",
    "decision",
    "backtest",
    "confidence",
    "order_preview",
    "paper_order",
    "execution_control",
    "alpaca_request",
    "broker_fallback_policy",
    "prediction_market_position_sync",
    "prediction_market_order_cancel",
    "prediction_market_order_preview",
    "prediction_market_order_reconciliation",
    "prediction_market_order_submit",
    "prediction_market_simulated_order_preview",
    "prediction_market_resolution_sync",
    "prediction_market_risk_evaluation",
    "prediction_market_watchlist_item",
    "risk_override",
    "release_gate",
    "pilot_enrollment",
    "notification_broadcast",
    "subscription",
    "subscription_list",
    "contact",
    "contact_import",
    "service_principal",
    "trade_plan",
    "scan_run",
]
AuditOutcome = Literal["succeeded", "blocked", "failed"]


class AuditEventRepository(Protocol):
    def upsert(
        self,
        event: AuditEventResponse,
        *,
        connection: Any | None = None,
    ) -> None: ...

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[AuditEventResponse]: ...


class MemoryAuditEventStore:
    """In-process audit event store for unit tests and local auth mode."""

    def __init__(self) -> None:
        self._events: dict[str, AuditEventResponse] = {}

    def upsert(
        self,
        event: AuditEventResponse,
        *,
        connection: Any | None = None,
    ) -> None:
        self._events.setdefault(event.audit_event_id, event)

    def list_for_account(self, platform_account_id: str) -> list[AuditEventResponse]:
        return sorted(
            (
                event
                for event in self._events.values()
                if event.platform_account_id == platform_account_id
            ),
            key=lambda event: (event.occurred_at, event.audit_event_id),
        )

    def clear(self) -> None:
        self._events.clear()


class PostgresAuditEventStore:
    """Postgres-backed trading audit event store."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def upsert(
        self,
        event: AuditEventResponse,
        *,
        connection: Any | None = None,
    ) -> None:
        row = _audit_event_row(event)
        connection_scope = (
            nullcontext(connection) if connection is not None else self._connect()
        )
        with connection_scope as active_connection:
            with active_connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into audit_events (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      connected_broker_account_id,
                      broker_credential_id,
                      credential_source,
                      event_type,
                      actor_user_id,
                      action,
                      resource_type,
                      resource_id,
                      metadata,
                      created_at
                    )
                    values (
                      %(id)s,
                      %(platform_account_id)s,
                      %(supabase_user_id)s,
                      %(supabase_profile_id)s,
                      %(connected_broker_account_id)s,
                      %(broker_credential_id)s,
                      %(credential_source)s,
                      %(event_type)s,
                      %(actor_user_id)s,
                      %(action)s,
                      %(resource_type)s,
                      %(resource_id)s,
                      %(metadata)s,
                      %(created_at)s
                    )
                    on conflict (id) do nothing
                    """,
                    row,
                )

    def list_for_account(self, platform_account_id: str) -> list[AuditEventResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select metadata
                    from audit_events
                    where platform_account_id = %s
                    order by created_at, id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [AuditEventResponse.model_validate(row[0]) for row in rows]

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_audit_event_store = MemoryAuditEventStore()
_postgres_audit_event_store: PostgresAuditEventStore | None = None


def _timestamp(minutes: int = 0) -> str:
    return (
        datetime(2026, 5, 13, 15, 40, tzinfo=UTC) + timedelta(minutes=minutes)
    ).isoformat().replace("+00:00", "Z")


def _stable_key(parts: list[str]) -> str:
    encoded = "|".join(parts).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


def default_audit_event_store() -> AuditEventRepository:
    if settings.audit_event_store == "memory":
        return _memory_audit_event_store
    if settings.audit_event_store != "postgres":
        raise RuntimeError("STAKES_AUDIT_EVENT_STORE must be memory or postgres")

    global _postgres_audit_event_store
    if _postgres_audit_event_store is None:
        from app.database import database_pool

        _postgres_audit_event_store = PostgresAuditEventStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_audit_event_store


def reset_audit_event_store() -> None:
    _memory_audit_event_store.clear()


def _active_store(store: AuditEventRepository | None) -> AuditEventRepository:
    return store or default_audit_event_store()


def _build_audit_event(
    *,
    platform_account_id: str,
    action: AuditAction,
    object_type: AuditObjectType,
    object_id: str,
    actor_type: Literal["user", "service", "system", "provider"] = "system",
    actor_id: str = "stakes-api",
    outcome: AuditOutcome = "succeeded",
    reason_codes: list[str] | None = None,
    reason: str | None = None,
    evidence_fingerprint: str | None = None,
    policy_version: int | None = None,
    policy_evaluated_inputs: Mapping[str, Any] | None = None,
    policy_audit_evidence: tuple[Mapping[str, Any], ...] | None = None,
    test_run_id: str | None = None,
    request_metadata: ProviderRequestMetadataResponse | None = None,
    occurred_at: str | None = None,
    error: StakesError | None = None,
) -> AuditEventResponse:
    canonical_error = error.audit_fields() if error is not None else None
    event_reason_codes = (
        reason_codes
        if reason_codes is not None
        else ([error.error_code] if error is not None else [])
    )
    event_reason = reason if reason is not None else (
        error.public_message if error is not None else None
    )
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
        reason=event_reason,
        evidence_fingerprint=evidence_fingerprint,
        policy_version=policy_version,
        policy_evaluated_inputs=(
            dict(policy_evaluated_inputs)
            if policy_evaluated_inputs is not None
            else None
        ),
        policy_audit_evidence=(
            [dict(item) for item in policy_audit_evidence]
            if policy_audit_evidence is not None
            else None
        ),
        test_run_id=test_run_id,
        request_metadata=request_metadata,
        idempotency_key=f"audit:{stable_suffix}",
        occurred_at=event_time,
        error=canonical_error,
    )


def record_audit_event(
    *,
    platform_account_id: str,
    action: AuditAction,
    object_type: AuditObjectType,
    object_id: str,
    actor_type: Literal["user", "service", "system", "provider"] = "system",
    actor_id: str = "stakes-api",
    outcome: AuditOutcome = "succeeded",
    reason_codes: list[str] | None = None,
    reason: str | None = None,
    evidence_fingerprint: str | None = None,
    policy_version: int | None = None,
    policy_evaluated_inputs: Mapping[str, Any] | None = None,
    policy_audit_evidence: tuple[Mapping[str, Any], ...] | None = None,
    test_run_id: str | None = None,
    request_metadata: ProviderRequestMetadataResponse | None = None,
    occurred_at: str | None = None,
    error: StakesError | None = None,
    store: AuditEventRepository | None = None,
    connection: Any | None = None,
) -> AuditEventResponse:
    event = _build_audit_event(
        platform_account_id=platform_account_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        actor_type=actor_type,
        actor_id=actor_id,
        outcome=outcome,
        reason_codes=reason_codes,
        reason=reason,
        evidence_fingerprint=evidence_fingerprint,
        policy_version=policy_version,
        policy_evaluated_inputs=policy_evaluated_inputs,
        policy_audit_evidence=policy_audit_evidence,
        test_run_id=test_run_id,
        request_metadata=request_metadata,
        occurred_at=occurred_at,
        error=error,
    )
    active_store = _active_store(store)
    if connection is None:
        active_store.upsert(event)
    else:
        active_store.upsert(event, connection=connection)
    return event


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
        _build_audit_event(
            platform_account_id=platform_account_id,
            actor_type="user",
            actor_id="admin-operator",
            action="strategy.created",
            object_type="strategy",
            object_id="strat-aapl-cash",
            reason_codes=["STRATEGY_VERSION_CREATED"],
            occurred_at=_timestamp(0),
        ),
        _build_audit_event(
            platform_account_id=platform_account_id,
            action="strategy.validation_completed",
            object_type="validation",
            object_id="val-strat-aapl-cash-v1",
            reason_codes=["RULE_SCHEMA_VALIDATED", "ASSET_VALIDATION_PASSED"],
            occurred_at=_timestamp(1),
        ),
        _build_audit_event(
            platform_account_id=platform_account_id,
            action="decision.evaluated",
            object_type="decision",
            object_id="dec-strat-aapl-cash-current",
            outcome="blocked",
            reason_codes=["PORTFOLIO_STALE_OR_UNRECONCILED"],
            occurred_at=_timestamp(2),
        ),
        _build_audit_event(
            platform_account_id=platform_account_id,
            action="backtest.completed",
            object_type="backtest",
            object_id="bt-strat-aapl-cash-v1-aapl",
            reason_codes=["MARKET_DATA_SNAPSHOT_STORED"],
            occurred_at=_timestamp(3),
        ),
        _build_audit_event(
            platform_account_id=platform_account_id,
            action="confidence.changed",
            object_type="confidence",
            object_id="conf-strat-aapl-cash-v1-system-validation",
            reason_codes=["CONFIDENCE_HISTORY_APPENDED"],
            occurred_at=_timestamp(4),
        ),
        _build_audit_event(
            platform_account_id=platform_account_id,
            action="order_preview.created",
            object_type="order_preview",
            object_id="prev-strat-aapl-cash-current",
            outcome="blocked",
            reason_codes=["INSUFFICIENT_CASH_AFTER_BUFFER"],
            occurred_at=_timestamp(5),
        ),
        _build_audit_event(
            platform_account_id=platform_account_id,
            action="paper_order.submitted",
            object_type="paper_order",
            object_id="paper-order-example",
            reason_codes=["CLIENT_ORDER_ID_RECORDED"],
            occurred_at=_timestamp(6),
        ),
        _build_audit_event(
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
        _build_audit_event(
            platform_account_id=platform_account_id,
            action="prediction_market.real_preview_blocked",
            object_type="prediction_market_order_preview",
            object_id="real-preview-blocked-mkt-fed-cut-september-2026",
            outcome="blocked",
            reason_codes=[
                "CREDENTIALS_NOT_READY",
                "GEOBLOCK_NOT_CHECKED",
                "COMPLIANCE_NOT_APPROVED",
                "ACCOUNT_EXECUTION_DISABLED",
                "REAL_PREVIEW_NOT_IMPLEMENTED",
                "RAW_PROVIDER_PAYLOAD_NOT_STORED",
            ],
            occurred_at=_timestamp(8),
        ),
    ]


def list_audit_events(
    platform_account_id: str,
    *,
    action: AuditAction | None = None,
    object_type: AuditObjectType | None = None,
    outcome: AuditOutcome | None = None,
    store: AuditEventRepository | None = None,
) -> list[AuditEventResponse]:
    events = _active_store(store).list_for_account(platform_account_id)
    if (
        not events
        and store is None
        and settings.audit_event_store == "memory"
        and is_demo_mode_enabled()
    ):
        events = sample_audit_events(platform_account_id)
    if action is not None:
        events = [event for event in events if event.action == action]
    if object_type is not None:
        events = [event for event in events if event.object_type == object_type]
    if outcome is not None:
        events = [event for event in events if event.outcome == outcome]
    return events


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _credential_source(event: AuditEventResponse) -> str:
    if event.action == "broker_fallback.used":
        return "env_paper_fallback"
    return "none"


def _audit_event_row(event: AuditEventResponse) -> dict[str, object]:
    payload = event.model_dump(mode="json")
    return {
        "id": event.audit_event_id,
        "platform_account_id": event.platform_account_id,
        "supabase_user_id": event.actor_id if event.actor_type == "user" else None,
        "supabase_profile_id": None,
        "connected_broker_account_id": None,
        "broker_credential_id": None,
        "credential_source": _credential_source(event),
        "event_type": event.action,
        "actor_user_id": event.actor_id if event.actor_type == "user" else None,
        "action": event.action,
        "resource_type": event.object_type,
        "resource_id": event.object_id,
        "metadata": Jsonb(payload),
        "created_at": _parse_timestamp(event.occurred_at),
    }
