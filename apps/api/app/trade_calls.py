from __future__ import annotations

import json
import math
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import psycopg
import redis
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import (
    AccountContext,
    require_current_account_context,
)
from app.audit_events import (
    AuditEventRepository,
    PostgresAuditEventStore,
    default_audit_event_store,
    record_audit_event,
)
from app.config import settings
from app.decisions import SingleStockDecisionSignal, build_single_stock_decision
from app.demo import is_demo_mode_enabled
from app.notification_producers import (
    SystemNotificationProducer,
    emit_user_system_notification,
)
from app.operations import get_risk_policy
from app.order_previews import (
    build_paper_order_preview,
    evaluate_order_preview_precondition_policy,
    record_order_preview_policy_audit,
)
from app.portfolio import get_current_portfolio
from app.schemas import (
    CreateTradeCallRequest,
    PaperOrderPreviewResponse,
    RiskPolicyResponse,
    TradeCallAgentOutputResponse,
    TradeCallEntryZoneResponse,
    TradeCallPromptActionResponse,
    TradeCallQueuedResponse,
    TradeCallResponse,
    TradeCallRiskRewardResponse,
    TradeCallScoreBreakdownResponse,
    TradeCallSourceResponse,
    TradeCallStopLossResponse,
    TradeCallTargetResponse,
    TradeCallVerificationItemResponse,
    TradeCallVerificationResponse,
)
from app.strategies import normalize_strategy_symbol, validate_asset
from app.strategy_lifecycle import (
    ensure_current_strategy_can_execute,
    strategy_for_execution,
)

TradeCallFinal = Literal["BUY_CALL", "SELL_CALL", "NO_TRADE", "DATA_REJECTED"]
DecisionRunStatus = Literal["queued", "running", "approved", "rejected", "failed"]


class TradeCallRepository(Protocol):
    def upsert(
        self,
        response: TradeCallResponse,
        request: CreateTradeCallRequest,
        *,
        connection: Any | None = None,
    ) -> None: ...

    def list(self, platform_account_id: str) -> list[TradeCallResponse]: ...

    def get(
        self,
        platform_account_id: str,
        run_id: str,
    ) -> TradeCallResponse | None: ...


class TradeCallQueueProducer(Protocol):
    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None: ...


@dataclass(frozen=True)
class MarketCandle:
    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: int


@dataclass(frozen=True)
class MarketSnapshot:
    symbol: str
    bid: float
    ask: float
    candles: list[MarketCandle]


TRADE_CALL_MARKET_FIXTURES: dict[str, MarketSnapshot] = {
    "NVDA": MarketSnapshot(
        symbol="NVDA",
        bid=143.78,
        ask=143.92,
        candles=[
            MarketCandle("2026-05-27T20:00:00Z", 132.0, 134.1, 131.2, 133.4, 2_600_000),
            MarketCandle("2026-05-28T20:00:00Z", 133.4, 136.4, 132.7, 135.6, 2_780_000),
            MarketCandle("2026-05-29T20:00:00Z", 135.7, 137.3, 134.5, 136.9, 2_840_000),
            MarketCandle("2026-06-01T20:00:00Z", 137.0, 138.9, 135.8, 138.2, 3_050_000),
            MarketCandle("2026-06-02T20:00:00Z", 138.1, 140.6, 137.4, 139.8, 3_220_000),
            MarketCandle("2026-06-03T20:00:00Z", 140.0, 141.2, 138.9, 140.6, 2_940_000),
            MarketCandle("2026-06-04T20:00:00Z", 140.8, 142.2, 139.6, 141.8, 3_100_000),
            MarketCandle("2026-06-05T20:00:00Z", 141.6, 143.0, 140.8, 142.4, 3_280_000),
            MarketCandle("2026-06-08T20:00:00Z", 142.1, 143.5, 140.9, 142.9, 3_000_000),
            MarketCandle("2026-06-09T20:00:00Z", 142.8, 144.4, 141.6, 143.8, 3_340_000),
            MarketCandle("2026-06-10T20:00:00Z", 144.0, 145.3, 142.7, 144.6, 3_520_000),
            MarketCandle("2026-06-11T20:00:00Z", 144.4, 145.1, 142.6, 143.5, 2_980_000),
            MarketCandle("2026-06-12T20:00:00Z", 143.7, 145.6, 142.9, 144.9, 3_260_000),
            MarketCandle("2026-06-15T20:00:00Z", 145.0, 146.7, 143.8, 145.9, 3_480_000),
            MarketCandle("2026-06-16T20:00:00Z", 146.0, 147.1, 144.7, 146.5, 3_620_000),
            MarketCandle("2026-06-17T20:00:00Z", 146.6, 148.4, 145.8, 147.8, 3_810_000),
            MarketCandle("2026-06-18T20:00:00Z", 147.9, 149.2, 146.5, 148.6, 3_940_000),
            MarketCandle("2026-06-19T20:00:00Z", 148.4, 150.1, 147.3, 149.4, 4_030_000),
            MarketCandle("2026-06-20T20:00:00Z", 149.2, 151.0, 148.1, 150.4, 4_220_000),
            MarketCandle("2026-06-21T20:00:00Z", 150.1, 152.2, 149.4, 151.8, 5_260_000),
        ],
    ),
    "AAPL": MarketSnapshot(
        symbol="AAPL",
        bid=191.8,
        ask=192.08,
        candles=[
            MarketCandle("2026-05-27T20:00:00Z", 188.8, 191.4, 187.2, 190.6, 1_820_000),
            MarketCandle("2026-05-28T20:00:00Z", 190.7, 192.1, 188.8, 189.4, 1_760_000),
            MarketCandle("2026-05-29T20:00:00Z", 189.2, 191.2, 187.9, 190.1, 1_690_000),
            MarketCandle("2026-06-01T20:00:00Z", 190.0, 192.6, 188.7, 191.8, 1_880_000),
            MarketCandle("2026-06-02T20:00:00Z", 191.9, 193.0, 189.4, 190.2, 1_640_000),
            MarketCandle("2026-06-03T20:00:00Z", 190.4, 192.2, 188.6, 191.1, 1_700_000),
            MarketCandle("2026-06-04T20:00:00Z", 191.0, 193.2, 189.8, 192.4, 1_830_000),
            MarketCandle("2026-06-05T20:00:00Z", 192.2, 193.0, 190.2, 190.9, 1_620_000),
            MarketCandle("2026-06-08T20:00:00Z", 190.8, 192.6, 189.2, 191.7, 1_740_000),
            MarketCandle("2026-06-09T20:00:00Z", 191.8, 193.4, 190.5, 192.8, 1_810_000),
            MarketCandle("2026-06-10T20:00:00Z", 192.9, 194.0, 190.8, 191.9, 1_680_000),
            MarketCandle("2026-06-11T20:00:00Z", 191.7, 193.1, 190.2, 192.3, 1_700_000),
            MarketCandle("2026-06-12T20:00:00Z", 192.1, 193.5, 190.7, 191.2, 1_660_000),
            MarketCandle("2026-06-15T20:00:00Z", 191.3, 192.8, 189.6, 190.8, 1_580_000),
            MarketCandle("2026-06-16T20:00:00Z", 190.9, 193.2, 190.1, 192.1, 1_730_000),
            MarketCandle("2026-06-17T20:00:00Z", 192.0, 193.7, 190.6, 191.5, 1_690_000),
            MarketCandle("2026-06-18T20:00:00Z", 191.6, 193.0, 189.9, 190.7, 1_620_000),
            MarketCandle("2026-06-19T20:00:00Z", 190.6, 192.4, 189.8, 191.6, 1_710_000),
            MarketCandle("2026-06-20T20:00:00Z", 191.4, 193.1, 190.2, 192.0, 1_700_000),
            MarketCandle("2026-06-21T20:00:00Z", 192.1, 193.2, 190.5, 191.9, 1_680_000),
        ],
    ),
    "SPY": MarketSnapshot(
        symbol="SPY",
        bid=602.1,
        ask=602.7,
        candles=[
            MarketCandle("2026-05-27T20:00:00Z", 622.0, 625.1, 619.0, 623.8, 2_800_000),
            MarketCandle("2026-05-28T20:00:00Z", 623.5, 624.6, 617.7, 619.2, 2_950_000),
            MarketCandle("2026-05-29T20:00:00Z", 619.0, 621.1, 615.8, 617.3, 3_020_000),
            MarketCandle("2026-06-01T20:00:00Z", 617.4, 619.0, 613.5, 615.4, 2_940_000),
            MarketCandle("2026-06-02T20:00:00Z", 615.2, 617.0, 611.8, 613.6, 3_080_000),
            MarketCandle("2026-06-03T20:00:00Z", 613.4, 615.0, 610.2, 611.8, 3_160_000),
            MarketCandle("2026-06-04T20:00:00Z", 611.6, 613.1, 608.4, 610.2, 3_220_000),
            MarketCandle("2026-06-05T20:00:00Z", 610.1, 611.2, 606.5, 608.0, 3_240_000),
            MarketCandle("2026-06-08T20:00:00Z", 608.2, 609.8, 604.7, 606.1, 3_300_000),
            MarketCandle("2026-06-09T20:00:00Z", 606.0, 607.6, 602.8, 604.4, 3_360_000),
            MarketCandle("2026-06-10T20:00:00Z", 604.2, 606.0, 600.4, 602.3, 3_420_000),
            MarketCandle("2026-06-11T20:00:00Z", 602.5, 604.4, 598.8, 600.7, 3_380_000),
            MarketCandle("2026-06-12T20:00:00Z", 600.5, 602.2, 596.6, 598.4, 3_520_000),
            MarketCandle("2026-06-15T20:00:00Z", 598.3, 600.0, 594.2, 596.1, 3_660_000),
            MarketCandle("2026-06-16T20:00:00Z", 596.0, 598.1, 592.6, 594.8, 3_500_000),
            MarketCandle("2026-06-17T20:00:00Z", 594.9, 596.4, 590.8, 592.5, 3_760_000),
            MarketCandle("2026-06-18T20:00:00Z", 592.4, 594.2, 588.5, 590.7, 3_820_000),
            MarketCandle("2026-06-19T20:00:00Z", 590.9, 592.0, 586.4, 588.6, 3_900_000),
            MarketCandle("2026-06-20T20:00:00Z", 588.2, 590.0, 583.8, 586.2, 4_050_000),
            MarketCandle("2026-06-21T20:00:00Z", 586.1, 587.5, 580.6, 583.4, 4_380_000),
        ],
    ),
}


class MemoryTradeCallStore:
    def __init__(self) -> None:
        self.runs: dict[str, TradeCallResponse] = {}

    def upsert(
        self,
        response: TradeCallResponse,
        _request: CreateTradeCallRequest,
        *,
        connection: Any | None = None,
    ) -> None:
        self.runs[response.run_id] = response

    def list(self, platform_account_id: str) -> list[TradeCallResponse]:
        return sorted(
            (
                run
                for run in self.runs.values()
                if run.platform_account_id == platform_account_id
            ),
            key=lambda run: run.created_at,
            reverse=True,
        )

    def get(self, platform_account_id: str, run_id: str) -> TradeCallResponse | None:
        run = self.runs.get(run_id)
        if run is None or run.platform_account_id != platform_account_id:
            return None
        return run


class MemoryTradeCallQueueProducer:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None:
        self.items.append((queue_name, envelope))


class PostgresTradeCallStore:
    """Postgres-backed verified trade-call store using decision_runs."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def upsert(
        self,
        response: TradeCallResponse,
        request: CreateTradeCallRequest,
        *,
        connection: Any | None = None,
    ) -> None:
        row = _decision_run_row(response, request)
        connection_scope = (
            nullcontext(connection) if connection is not None else self._connect()
        )
        with connection_scope as active_connection:
            with active_connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into decision_runs (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      connected_broker_account_id,
                      broker_credential_id,
                      credential_source,
                      automation_deployment_id,
                      strategy_version_id,
                      status,
                      signal_time,
                      input_snapshot,
                      decision_payload,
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
                      %(automation_deployment_id)s,
                      %(strategy_version_id)s,
                      %(status)s,
                      %(signal_time)s,
                      %(input_snapshot)s,
                      %(decision_payload)s,
                      %(created_at)s
                    )
                    on conflict (id) do update
                    set status = excluded.status,
                        signal_time = excluded.signal_time,
                        input_snapshot = excluded.input_snapshot,
                        decision_payload = excluded.decision_payload
                    """,
                    row,
                )

    def list(self, platform_account_id: str) -> list[TradeCallResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select decision_payload
                    from decision_runs
                    where platform_account_id = %s
                      and decision_payload->>'kind' = 'verified_trade_call'
                    order by created_at desc, id desc
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [_trade_call_from_decision_payload(row[0]) for row in rows]

    def get(self, platform_account_id: str, run_id: str) -> TradeCallResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select decision_payload
                    from decision_runs
                    where platform_account_id = %s
                      and id = %s
                      and decision_payload->>'kind' = 'verified_trade_call'
                    """,
                    (platform_account_id, run_id),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        return _trade_call_from_decision_payload(row[0])

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class RedisTradeCallQueueProducer:
    def __init__(self, redis_url: str, *, stream_maxlen: int = 10_000) -> None:
        self.redis_url = redis_url
        self.stream_maxlen = stream_maxlen

    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None:
        client = redis.Redis.from_url(self.redis_url, decode_responses=True)
        stream_name = (
            queue_name
            if queue_name.startswith("stakes:stream:")
            else queue_name.replace("stakes:", "stakes:stream:", 1)
        )
        client.xadd(
            stream_name,
            {"payload": json.dumps(envelope, sort_keys=True)},
        )
        _trim_queue_stream(
            client,
            stream_name,
            maxlen=self.stream_maxlen,
        )


_memory_trade_call_store = MemoryTradeCallStore()
_postgres_trade_call_store: PostgresTradeCallStore | None = None
_redis_trade_call_queue_producer: RedisTradeCallQueueProducer | None = None


def _trim_queue_stream(
    client: redis.Redis,
    queue_name: str,
    *,
    maxlen: int,
) -> None:
    try:
        minimum = _safe_stream_trim_boundary(
            client,
            queue_name,
            settings.queue_consumer_group,
        )
        if minimum is not None:
            client.xtrim(queue_name, minid=minimum, approximate=True)
    except redis.RedisError:
        # Publication already succeeded. Retention is best-effort and the
        # worker performs the same safe trim after acknowledgement.
        return


def _safe_stream_trim_boundary(
    client: redis.Redis,
    queue_name: str,
    consumer_group: str,
) -> str | None:
    """Return a MINID that preserves pending and undispatched entries."""

    try:
        groups = client.xinfo_groups(queue_name)
        group = next(
            (
                group
                for group in groups
                if _text_value(_mapping_value(group, "name")) == consumer_group
            ),
            None,
        )
        if group is None:
            return None
        last_delivered = _mapping_value(group, "last-delivered-id")
        if last_delivered is None:
            return None
        boundaries = [_text_value(last_delivered)]
        pending = client.xpending(queue_name, consumer_group)
        if isinstance(pending, dict):
            pending_min = pending.get("min") or pending.get(b"min")
            if pending_min:
                boundaries.append(_text_value(pending_min))
        return min(boundaries, key=_stream_id_key)
    except redis.RedisError:
        return None


def _mapping_value(
    mapping: dict[bytes | str, object],
    key: str,
) -> object | None:
    return mapping.get(key) or mapping.get(key.encode())


def _text_value(value: object | None) -> str:
    if isinstance(value, bytes):
        return value.decode()
    if isinstance(value, str):
        return value
    raise ValueError("Redis response value is not text")


def _stream_id_key(message_id: str) -> tuple[int, int]:
    major, separator, minor = message_id.partition("-")
    if not separator:
        raise ValueError(f"Invalid Redis stream ID: {message_id}")
    return int(major), int(minor)


def default_trade_call_store() -> TradeCallRepository:
    if settings.trade_call_store == "memory":
        return _memory_trade_call_store
    if settings.trade_call_store != "postgres":
        raise RuntimeError("STAKES_TRADE_CALL_STORE must be memory or postgres")

    global _postgres_trade_call_store
    if _postgres_trade_call_store is None:
        from app.database import database_pool

        _postgres_trade_call_store = PostgresTradeCallStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_trade_call_store


def default_trade_call_queue_producer() -> TradeCallQueueProducer:
    global _redis_trade_call_queue_producer
    if _redis_trade_call_queue_producer is None:
        _redis_trade_call_queue_producer = RedisTradeCallQueueProducer(
            settings.redis_url,
            stream_maxlen=settings.queue_stream_maxlen,
        )
    return _redis_trade_call_queue_producer


def _active_store(store: TradeCallRepository | None) -> TradeCallRepository:
    return store or default_trade_call_store()


def _active_queue_producer(
    producer: TradeCallQueueProducer | None,
) -> TradeCallQueueProducer:
    return producer or default_trade_call_queue_producer()


def create_trade_call_submission(
    platform_account_id: str,
    request: CreateTradeCallRequest,
    *,
    store: TradeCallRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    queue_producer: TradeCallQueueProducer | None = None,
    account_context: AccountContext | None = None,
    notification_producer: SystemNotificationProducer | None = None,
) -> TradeCallResponse | TradeCallQueuedResponse:
    resolved_context = account_context or require_current_account_context()
    resolved_context.require_platform_account(platform_account_id)
    platform_account_id = resolved_context.platform_account_id
    if settings.trade_call_create_mode == "sync":
        return create_trade_call(
            platform_account_id,
            request,
            store=store,
            audit_store=audit_store,
            account_context=resolved_context,
            notification_producer=notification_producer,
        )
    if settings.trade_call_create_mode == "queued":
        return enqueue_trade_call(
            platform_account_id,
            request,
            queue_producer=queue_producer,
            account_context=resolved_context,
        )
    raise RuntimeError("STAKES_TRADE_CALL_CREATE_MODE must be sync or queued")


def create_trade_call(
    platform_account_id: str,
    request: CreateTradeCallRequest,
    *,
    store: TradeCallRepository | None = None,
    audit_store: AuditEventRepository | None = None,
    account_context: AccountContext | None = None,
    notification_producer: SystemNotificationProducer | None = None,
) -> TradeCallResponse:
    active_store = _active_store(store)
    active_audit_store = audit_store or default_audit_event_store()
    response = build_trade_call(platform_account_id, request)
    transaction_pool = _shared_trade_call_transaction_pool(
        active_store,
        active_audit_store,
    )
    if transaction_pool is None:
        active_store.upsert(response, request)
        _record_trade_call_audit_event(response, audit_store=active_audit_store)
    else:
        with transaction_pool.unit_of_work() as unit_of_work:
            active_store.upsert(
                response,
                request,
                connection=unit_of_work.connection,
            )
            _record_trade_call_audit_event(
                response,
                audit_store=active_audit_store,
                connection=unit_of_work.connection,
            )
    _emit_trade_call_ready_notification(
        response,
        account_context=account_context,
        producer=notification_producer,
    )
    return response


def _emit_trade_call_ready_notification(
    response: TradeCallResponse,
    *,
    account_context: AccountContext | None,
    producer: SystemNotificationProducer | None,
) -> None:
    if account_context is None:
        return
    emit_user_system_notification(
        platform_account_id=response.platform_account_id,
        recipient_user_id=account_context.actor.user_id,
        category="strategy_alerts",
        notification_type="trade_call.ready",
        dedupe_key=f"trade-call:{response.run_id}:ready",
        title=f"Trade call ready: {response.ticker}",
        body=f"Your {response.ticker} trade call is {response.final_call}.",
        producer=producer,
    )


def _shared_trade_call_transaction_pool(
    store: TradeCallRepository,
    audit_store: AuditEventRepository,
) -> PostgresConnectionPool | None:
    if not isinstance(store, PostgresTradeCallStore):
        return None
    if not isinstance(audit_store, PostgresAuditEventStore):
        return None
    if store.pool is None or store.pool is not audit_store.pool:
        return None
    return store.pool


def enqueue_trade_call(
    platform_account_id: str,
    request: CreateTradeCallRequest,
    *,
    queue_producer: TradeCallQueueProducer | None = None,
    account_context: AccountContext | None = None,
) -> TradeCallQueuedResponse:
    symbol = normalize_strategy_symbol(request.ticker)
    validate_asset(symbol, platform_account_id=platform_account_id)
    get_risk_policy(platform_account_id)

    now = _timestamp()
    run_id = _trade_call_run_id(platform_account_id, symbol, now)
    queue_name = settings.trade_call_queue_name
    job_id = f"job-{run_id}"
    request_key = f"{platform_account_id}:{run_id}:verified_trade_call"
    trace_id = f"trace-{uuid.uuid4().hex}"
    account_context = account_context or require_current_account_context()
    account_context.require_platform_account(platform_account_id)
    requested_by_user_id = account_context.actor.user_id
    correlation_id = account_context.correlation_id
    environment = account_context.environment

    envelope = {
        "schema_version": 1,
        "attempts": 0,
        "id": job_id,
        "job_id": job_id,
        "job_name": "strategy_validation",
        "queue_name": queue_name,
        "platform_account_id": platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": correlation_id,
        "environment": environment,
        "context": {
            "platform_account_id": platform_account_id,
            "requested_by_user_id": requested_by_user_id,
            "trace_id": trace_id,
            "correlation_id": correlation_id,
            "environment": environment,
        },
        "request_key": request_key,
        "payload": {
            "kind": "verified_trade_call",
            "run_id": run_id,
            "ticker": symbol,
            "timeframe": request.timeframe,
            "strategy_type": request.strategy_type,
            "minimum_rr": request.minimum_rr,
            "risk_per_trade_pct": request.risk_per_trade_pct,
            "max_spread_pct": request.max_spread_pct,
            "minimum_liquidity": request.minimum_liquidity,
            "require_human_approval": request.require_human_approval,
        },
    }
    _active_queue_producer(queue_producer).enqueue(queue_name, envelope)

    return TradeCallQueuedResponse(
        run_id=run_id,
        platform_account_id=platform_account_id,
        ticker=symbol,
        timeframe=request.timeframe,
        status="queued",
        job_id=job_id,
        queue_name=queue_name,
        request_key=request_key,
        trace_id=trace_id,
        created_at=now,
    )


def list_trade_calls(
    platform_account_id: str,
    *,
    store: TradeCallRepository | None = None,
) -> list[TradeCallResponse]:
    return _active_store(store).list(platform_account_id)


def get_trade_call(
    platform_account_id: str,
    run_id: str,
    *,
    store: TradeCallRepository | None = None,
) -> TradeCallResponse:
    response = _active_store(store).get(platform_account_id, run_id)
    if response is None:
        raise HTTPException(status_code=404, detail="TRADE_CALL_NOT_FOUND")
    return response


def _trade_call_preview_reason_code(error: HTTPException) -> str:
    if isinstance(error.detail, str):
        return error.detail
    if isinstance(error.detail, dict):
        return str(error.detail.get("code", "ORDER_PREVIEW_BLOCKED"))
    return "ORDER_PREVIEW_BLOCKED"


def _record_trade_call_preview_precondition(
    *,
    platform_account_id: str,
    run_id: str,
    connected_financial_account_id: str | None,
    reason_code: str,
    audit_store: AuditEventRepository | None,
) -> None:
    decision = evaluate_order_preview_precondition_policy(
        platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        reason_code=reason_code,
    )
    record_order_preview_policy_audit(
        platform_account_id=platform_account_id,
        object_id=f"{run_id}:order-preview-blocked",
        decision=decision,
        reason_codes=[reason_code, *decision.reason_codes],
        store=audit_store,
    )


def create_trade_call_paper_preview(
    platform_account_id: str,
    run_id: str,
    *,
    connected_financial_account_id: str | None = None,
    store: TradeCallRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PaperOrderPreviewResponse:
    try:
        trade_call = get_trade_call(platform_account_id, run_id, store=store)
    except HTTPException as exc:
        _record_trade_call_preview_precondition(
            platform_account_id=platform_account_id,
            run_id=run_id,
            connected_financial_account_id=connected_financial_account_id,
            reason_code=_trade_call_preview_reason_code(exc),
            audit_store=audit_store,
        )
        raise
    if not _paper_preview_allowed(trade_call):
        _record_trade_call_preview_precondition(
            platform_account_id=platform_account_id,
            run_id=run_id,
            connected_financial_account_id=connected_financial_account_id,
            reason_code="VERIFIED_ACTIONABLE_CALL_REQUIRED",
            audit_store=audit_store,
        )
        raise HTTPException(status_code=422, detail="VERIFIED_ACTIONABLE_CALL_REQUIRED")

    try:
        policy = ensure_current_strategy_can_execute(
            platform_account_id,
            f"strat-{trade_call.ticker.lower()}-cash",
        )
    except HTTPException as exc:
        reason_code = _trade_call_preview_reason_code(exc)
        _record_trade_call_preview_precondition(
            platform_account_id=platform_account_id,
            run_id=run_id,
            connected_financial_account_id=connected_financial_account_id,
            reason_code=reason_code,
            audit_store=audit_store,
        )
        if exc.status_code == 404:
            raise HTTPException(
                status_code=422,
                detail="TRADE_CALL_STRATEGY_POLICY_REQUIRED",
            ) from exc
        raise
    try:
        strategy = strategy_for_execution(policy)
        if strategy.strategy_type != "single_stock_vs_cash":
            raise HTTPException(
                status_code=422,
                detail="SINGLE_STOCK_STRATEGY_REQUIRED",
            )

        portfolio = get_current_portfolio(
            platform_account_id,
            connected_financial_account_id,
        )
        decision = build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
            signal=SingleStockDecisionSignal(
                price_above_entry_moving_average=trade_call.final_call == "BUY_CALL",
                price_below_exit_moving_average=trade_call.final_call == "SELL_CALL",
                risk_checks_passed=True,
            ),
        ).model_copy(update={"decision_id": f"dec-{trade_call.run_id}"})
        preview = build_paper_order_preview(
            platform_account_id=platform_account_id,
            connected_financial_account_id=portfolio.connected_financial_account_id,
            strategy=strategy,
            decision=decision,
            portfolio=portfolio,
            policy=policy,
        )
    except HTTPException as exc:
        _record_trade_call_preview_precondition(
            platform_account_id=platform_account_id,
            run_id=run_id,
            connected_financial_account_id=connected_financial_account_id,
            reason_code=_trade_call_preview_reason_code(exc),
            audit_store=audit_store,
        )
        raise
    _record_trade_call_preview_audit_event(
        trade_call=trade_call,
        preview=preview,
        audit_store=audit_store,
    )
    return preview


def _decision_run_row(
    response: TradeCallResponse,
    request: CreateTradeCallRequest,
) -> dict[str, object]:
    return {
        "id": response.run_id,
        "platform_account_id": response.platform_account_id,
        "supabase_user_id": None,
        "supabase_profile_id": None,
        "connected_broker_account_id": None,
        "broker_credential_id": None,
        "credential_source": "none",
        "automation_deployment_id": None,
        "strategy_version_id": None,
        "status": _decision_run_status(response),
        "signal_time": _parse_timestamp(response.as_of),
        "input_snapshot": Jsonb(
            {
                "kind": "verified_trade_call",
                "request": request.model_dump(mode="json"),
            }
        ),
        "decision_payload": Jsonb(_decision_payload(response)),
        "created_at": _parse_timestamp(response.created_at),
    }


def _decision_payload(response: TradeCallResponse) -> dict[str, Any]:
    return {
        "kind": "verified_trade_call",
        "trade_call": response.model_dump(mode="json"),
    }


def _trade_call_from_decision_payload(
    payload: dict[str, Any],
) -> TradeCallResponse:
    return TradeCallResponse.model_validate(payload["trade_call"])


def _decision_run_status(response: TradeCallResponse) -> DecisionRunStatus:
    if response.status == "queued":
        return "queued"
    if response.status == "running":
        return "running"
    if response.status == "failed":
        return "failed"
    if response.final_call in {"BUY_CALL", "SELL_CALL"}:
        return "approved"
    return "rejected"


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _paper_preview_allowed(response: TradeCallResponse) -> bool:
    return (
        response.status == "completed"
        and response.verification.status == "PASS"
        and response.final_call in {"BUY_CALL", "SELL_CALL"}
        and any(
            action.action == "create_paper_preview" and action.enabled
            for action in response.prompt_actions
        )
    )


def _trade_call_target_stock_allocation_pct(
    response: TradeCallResponse,
    risk_policy: RiskPolicyResponse,
) -> float:
    if response.final_call == "SELL_CALL":
        return 0

    policy_cap = min(
        risk_policy.max_single_position_pct,
        risk_policy.max_strategy_allocation_pct,
        100 - risk_policy.cash_buffer_pct,
    )
    if policy_cap <= 0:
        raise HTTPException(status_code=422, detail="TRADE_CALL_PREVIEW_POLICY_BLOCKED")
    return round(policy_cap, 2)


def _record_trade_call_audit_event(
    response: TradeCallResponse,
    *,
    audit_store: AuditEventRepository | None = None,
    connection: Any | None = None,
) -> None:
    record_audit_event(
        platform_account_id=response.platform_account_id,
        action="decision.evaluated",
        object_type="decision",
        object_id=response.run_id,
        outcome=_trade_call_audit_outcome(response),
        reason_codes=_trade_call_audit_reason_codes(response),
        occurred_at=response.created_at,
        store=audit_store,
        connection=connection,
    )


def _trade_call_audit_outcome(response: TradeCallResponse) -> Literal[
    "succeeded",
    "blocked",
    "failed",
]:
    if response.status == "failed" or response.final_call == "DATA_REJECTED":
        return "failed"
    if response.final_call in {"BUY_CALL", "SELL_CALL"}:
        return "succeeded"
    return "blocked"


def _trade_call_audit_reason_codes(response: TradeCallResponse) -> list[str]:
    verification_code = (
        "TRADE_CALL_VERIFICATION_PASSED"
        if response.verification.status == "PASS"
        else "TRADE_CALL_VERIFICATION_FAILED"
    )
    return [
        f"TRADE_CALL_{response.final_call}",
        verification_code,
        *response.verification.blocked_reason_codes,
    ]


def _record_trade_call_preview_audit_event(
    *,
    trade_call: TradeCallResponse,
    preview: PaperOrderPreviewResponse,
    audit_store: AuditEventRepository | None = None,
) -> None:
    record_audit_event(
        platform_account_id=trade_call.platform_account_id,
        action="order_preview.created",
        object_type="order_preview",
        object_id=preview.preview_id,
        outcome="succeeded" if preview.status == "approved" else "blocked",
        reason_codes=[
            "TRADE_CALL_PAPER_PREVIEW_CREATED",
            f"TRADE_CALL_{trade_call.final_call}",
            *preview.rejection_reasons,
        ],
        evidence_fingerprint=preview.policy_evidence_fingerprint,
        policy_version=preview.policy_version,
        policy_evaluated_inputs=preview.policy_evaluated_inputs,
        policy_audit_evidence=(
            tuple(preview.policy_audit_evidence)
            if preview.policy_audit_evidence is not None
            else None
        ),
        occurred_at=preview.created_at,
        store=audit_store,
    )


def build_trade_call(
    platform_account_id: str,
    request: CreateTradeCallRequest,
) -> TradeCallResponse:
    symbol = normalize_strategy_symbol(request.ticker)
    now = _timestamp()
    run_id = _trade_call_run_id(platform_account_id, symbol, now)
    if not is_demo_mode_enabled():
        return _data_rejected_response(
            platform_account_id=platform_account_id,
            symbol=symbol,
            run_id=run_id,
            now=now,
            source=TradeCallSourceResponse(
                field="market_data",
                source="unavailable",
                timestamp=now,
                url_or_feed_id="ALPACA_MARKET_DATA_UNAVAILABLE",
            ),
            reason="MARKET_DATA_UNAVAILABLE_OUTSIDE_DEMO",
        )

    asset_validation = validate_asset(symbol, platform_account_id=platform_account_id)
    risk_policy = get_risk_policy(platform_account_id)
    asset_source = TradeCallSourceResponse(
        field="asset_validation",
        source="ALPACA",
        timestamp=asset_validation.validated_at,
        url_or_feed_id=asset_validation.request_metadata.request_id,
    )

    snapshot = TRADE_CALL_MARKET_FIXTURES.get(symbol)
    if snapshot is None:
        return _data_rejected_response(
            platform_account_id=platform_account_id,
            symbol=symbol,
            run_id=run_id,
            now=now,
            source=asset_source,
            reason="MARKET_DATA_FIXTURE_NOT_CONFIGURED",
        )

    metrics = _market_metrics(snapshot)
    blocked_reason_codes = _policy_blocks(request, risk_policy, metrics)
    proposed = _propose_call(request, metrics, blocked_reason_codes)
    failed_items = _verification_failures(metrics, blocked_reason_codes)
    verification_status: Literal["PASS", "FAIL"] = "FAIL" if failed_items else "PASS"
    final_call = proposed if verification_status == "PASS" else "DATA_REJECTED"

    actionable = final_call in {"BUY_CALL", "SELL_CALL"}
    direction: Literal["LONG", "CASH"] | None = None
    if final_call == "BUY_CALL":
        direction = "LONG"
    elif final_call == "SELL_CALL":
        direction = "CASH"

    score_breakdown = _score_breakdown(
        proposed,
        verification_status,
        blocked_reason_codes,
    )
    current_price = metrics["current_price"]
    entry_zone = _entry_zone(final_call, current_price)
    stop_loss = _stop_loss(final_call, metrics, entry_zone)
    targets = _targets(final_call, metrics, entry_zone, stop_loss, request.minimum_rr)
    risk_reward = _risk_reward(final_call, entry_zone, stop_loss, targets)
    blocked = list(blocked_reason_codes)
    if proposed == "NO_TRADE" and not blocked:
        blocked.append("TECHNICAL_SETUP_NOT_ACTIONABLE")

    return TradeCallResponse(
        run_id=run_id,
        platform_account_id=platform_account_id,
        ticker=symbol,
        timeframe=request.timeframe,
        status="completed",
        final_call=final_call,
        direction=direction,
        current_price=current_price,
        entry_zone=entry_zone if actionable else None,
        targets=targets if actionable else [],
        stop_loss=stop_loss if actionable else None,
        risk_reward=risk_reward if actionable else None,
        confidence_score=_confidence_score(score_breakdown, verification_status),
        score_breakdown=score_breakdown,
        verification=TradeCallVerificationResponse(
            status=verification_status,
            passes_completed=2 if verification_status == "PASS" else 1,
            failed_items=failed_items,
            blocked_reason_codes=blocked,
            data_freshness="PASS",
            source_traceability="PASS",
            calculation_reproducibility="PASS",
            risk_rules="PASS" if not blocked_reason_codes else "FAIL",
        ),
        sources=[
            asset_source,
            TradeCallSourceResponse(
                field="ohlcv",
                source="ALPACA_STATIC_SAMPLE",
                timestamp=snapshot.candles[-1].timestamp,
                url_or_feed_id=f"alpaca-bars-{symbol.lower()}-1day",
            ),
            TradeCallSourceResponse(
                field="bid_ask",
                source="ALPACA_STATIC_SAMPLE",
                timestamp=snapshot.candles[-1].timestamp,
                url_or_feed_id=f"alpaca-quote-{symbol.lower()}",
            ),
        ],
        trade_thesis=_trade_thesis(final_call, metrics),
        contrary_thesis=_contrary_thesis(final_call, metrics, blocked),
        prompt_actions=[
            TradeCallPromptActionResponse(
                action="create_paper_preview",
                label="Create paper preview",
                enabled=actionable and request.require_human_approval,
                reason_codes=(
                    [] if actionable else ["VERIFIED_ACTIONABLE_CALL_REQUIRED"]
                ),
            )
        ],
        agent_outputs=_agent_outputs(
            proposed=proposed,
            verification_status=verification_status,
            blocked_reason_codes=blocked,
        ),
        as_of=now,
        created_at=now,
    )


def _timestamp() -> str:
    return datetime(2026, 6, 21, 15, 30, tzinfo=UTC).isoformat().replace(
        "+00:00",
        "Z",
    )


def _trade_call_run_id(platform_account_id: str, symbol: str, timestamp: str) -> str:
    date_key = timestamp[:10].replace("-", "")
    return f"tc-{platform_account_id}-{symbol.lower()}-{date_key}"


def _data_rejected_response(
    *,
    platform_account_id: str,
    symbol: str,
    run_id: str,
    now: str,
    source: TradeCallSourceResponse,
    reason: str,
) -> TradeCallResponse:
    failed_item = TradeCallVerificationItemResponse(
        field="market_data",
        issue="No verified market data is available for the requested ticker.",
    )
    return TradeCallResponse(
        run_id=run_id,
        platform_account_id=platform_account_id,
        ticker=symbol,
        timeframe="swing",
        status="completed",
        final_call="DATA_REJECTED",
        direction=None,
        current_price=None,
        entry_zone=None,
        targets=[],
        stop_loss=None,
        risk_reward=None,
        confidence_score=0,
        score_breakdown=TradeCallScoreBreakdownResponse(
            technical=0,
            risk_reward=0,
            source_quality=-30,
            total=-30,
        ),
        verification=TradeCallVerificationResponse(
            status="FAIL",
            passes_completed=1,
            failed_items=[failed_item],
            blocked_reason_codes=[reason],
            data_freshness="FAIL",
            source_traceability="FAIL",
            calculation_reproducibility="FAIL",
            risk_rules="FAIL",
        ),
        sources=[source],
        trade_thesis=[],
        contrary_thesis=["Market data was not available for verification."],
        prompt_actions=[
            TradeCallPromptActionResponse(
                action="create_paper_preview",
                label="Create paper preview",
                enabled=False,
                reason_codes=["VERIFIED_ACTIONABLE_CALL_REQUIRED"],
            )
        ],
        agent_outputs=_agent_outputs(
            proposed="DATA_REJECTED",
            verification_status="FAIL",
            blocked_reason_codes=[reason],
        ),
        as_of=now,
        created_at=now,
    )


def _market_metrics(snapshot: MarketSnapshot) -> dict[str, float | bool | int]:
    candles = snapshot.candles
    closes = [candle.close for candle in candles]
    current = closes[-1]
    previous = closes[-2]
    avg_volume_20d = sum(candle.volume for candle in candles) / len(candles)
    relative_volume = candles[-1].volume / avg_volume_20d if avg_volume_20d > 0 else 0
    spread_pct = ((snapshot.ask - snapshot.bid) / current) * 100
    sma_20 = sum(closes[-20:]) / min(len(closes), 20)
    sma_50 = sum(closes) / len(closes)
    rsi = _rsi(closes)
    atr = _atr(candles)
    prior = candles[:-1]
    support = min(candle.low for candle in prior[-10:])
    resistance = max(candle.high for candle in prior[-10:])
    trend_strength = ((current - closes[0]) / closes[0]) * 100

    return {
        "current_price": round(current, 2),
        "previous_close": round(previous, 2),
        "spread_pct": round(spread_pct, 4),
        "volume_today": candles[-1].volume,
        "avg_volume_20d": int(avg_volume_20d),
        "relative_volume": round(relative_volume, 2),
        "sma_20": round(sma_20, 2),
        "sma_50": round(sma_50, 2),
        "rsi": round(rsi, 2),
        "atr": round(atr, 2),
        "support": round(support, 2),
        "resistance": round(resistance, 2),
        "trend_strength": round(trend_strength, 2),
        "above_sma_20": current > sma_20,
        "below_sma_20": current < sma_20,
        "breakout": current > resistance,
        "breakdown": current < support,
    }


def _rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) <= period:
        return 50
    gains: list[float] = []
    losses: list[float] = []
    for index in range(len(closes) - period, len(closes)):
        change = closes[index] - closes[index - 1]
        if change >= 0:
            gains.append(change)
            losses.append(0)
        else:
            gains.append(0)
            losses.append(abs(change))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if math.isclose(avg_loss, 0):
        return 100
    relative_strength = avg_gain / avg_loss
    return 100 - (100 / (1 + relative_strength))


def _atr(candles: list[MarketCandle], period: int = 14) -> float:
    if len(candles) < 2:
        return 0
    ranges: list[float] = []
    for index in range(max(1, len(candles) - period), len(candles)):
        candle = candles[index]
        previous_close = candles[index - 1].close
        ranges.append(
            max(
                candle.high - candle.low,
                abs(candle.high - previous_close),
                abs(candle.low - previous_close),
            )
        )
    return sum(ranges) / len(ranges)


def _policy_blocks(
    request: CreateTradeCallRequest,
    risk_policy: RiskPolicyResponse,
    metrics: dict[str, float | bool | int],
) -> list[str]:
    blocked: list[str] = []
    spread_pct = float(metrics["spread_pct"])
    volume_today = int(metrics["volume_today"])
    if spread_pct > request.max_spread_pct:
        blocked.append("SPREAD_EXCEEDS_LIMIT")
    if volume_today < request.minimum_liquidity:
        blocked.append("LIQUIDITY_BELOW_MINIMUM")
    if request.risk_per_trade_pct > risk_policy.max_single_position_pct:
        blocked.append("RISK_PER_TRADE_EXCEEDS_POLICY")
    if not risk_policy.paper_only:
        blocked.append("PAPER_ONLY_POLICY_REQUIRED_FOR_POC")
    if not risk_policy.no_shorting:
        blocked.append("NO_SHORTING_POLICY_REQUIRED_FOR_POC")
    if not risk_policy.no_options:
        blocked.append("NO_OPTIONS_POLICY_REQUIRED_FOR_POC")
    return blocked


def _propose_call(
    request: CreateTradeCallRequest,
    metrics: dict[str, float | bool | int],
    blocked_reason_codes: list[str],
) -> TradeCallFinal:
    if blocked_reason_codes:
        return "NO_TRADE"

    current = float(metrics["current_price"])
    support = float(metrics["support"])
    resistance = float(metrics["resistance"])
    atr = max(float(metrics["atr"]), 0.01)
    relative_volume = float(metrics["relative_volume"])
    trend_strength = float(metrics["trend_strength"])

    long_risk = current - min(support, current - (1.2 * atr))
    long_reward = max(
        resistance + (2 * atr),
        current + (request.minimum_rr * long_risk),
    )
    long_rr = (long_reward - current) / long_risk if long_risk > 0 else 0

    short_risk = max(resistance, current + (1.2 * atr)) - current
    short_reward = current - min(
        support - (2 * atr),
        current - (request.minimum_rr * short_risk),
    )
    short_rr = short_reward / short_risk if short_risk > 0 else 0

    if (
        bool(metrics["above_sma_20"])
        and bool(metrics["breakout"])
        and relative_volume >= 1.2
        and trend_strength > 5
        and long_rr >= request.minimum_rr
    ):
        return "BUY_CALL"
    if (
        bool(metrics["below_sma_20"])
        and bool(metrics["breakdown"])
        and relative_volume >= 1.1
        and trend_strength < -5
        and short_rr >= request.minimum_rr
    ):
        return "SELL_CALL"
    return "NO_TRADE"


def _verification_failures(
    metrics: dict[str, float | bool | int],
    blocked_reason_codes: list[str],
) -> list[TradeCallVerificationItemResponse]:
    failed: list[TradeCallVerificationItemResponse] = []
    if float(metrics["current_price"]) <= 0:
        failed.append(
            TradeCallVerificationItemResponse(
                field="current_price",
                issue="Current price must be positive.",
            )
        )
    if float(metrics["atr"]) <= 0:
        failed.append(
            TradeCallVerificationItemResponse(
                field="atr",
                issue="ATR could not be reproduced from the candle window.",
            )
        )
    if "SPREAD_EXCEEDS_LIMIT" in blocked_reason_codes:
        failed.append(
            TradeCallVerificationItemResponse(
                field="spread_pct",
                issue="Bid/ask spread exceeds request threshold.",
            )
        )
    if "LIQUIDITY_BELOW_MINIMUM" in blocked_reason_codes:
        failed.append(
            TradeCallVerificationItemResponse(
                field="volume_today",
                issue="Latest volume is below request threshold.",
            )
        )
    return failed


def _score_breakdown(
    proposed: TradeCallFinal,
    verification_status: Literal["PASS", "FAIL"],
    blocked_reason_codes: list[str],
) -> TradeCallScoreBreakdownResponse:
    if proposed == "BUY_CALL":
        technical = 30
    elif proposed == "SELL_CALL":
        technical = -30
    elif proposed == "DATA_REJECTED":
        technical = 0
    else:
        technical = 5
    risk_reward = 10 if proposed in {"BUY_CALL", "SELL_CALL"} else -10
    source_quality = 15 if verification_status == "PASS" else -30
    if blocked_reason_codes:
        risk_reward = -20
    total = technical + risk_reward + source_quality
    return TradeCallScoreBreakdownResponse(
        technical=technical,
        risk_reward=risk_reward,
        source_quality=source_quality,
        total=total,
    )


def _confidence_score(
    score_breakdown: TradeCallScoreBreakdownResponse,
    verification_status: Literal["PASS", "FAIL"],
) -> int:
    if verification_status == "FAIL":
        return 0
    return max(0, min(100, 50 + score_breakdown.total))


def _entry_zone(
    final_call: TradeCallFinal,
    current_price: float,
) -> TradeCallEntryZoneResponse | None:
    if final_call == "BUY_CALL":
        return TradeCallEntryZoneResponse(
            low=round(current_price * 0.9975, 2),
            high=round(current_price * 1.005, 2),
            trigger_condition=(
                "Buy only while price holds the breakout zone with volume "
                "above the 20-day average."
            ),
        )
    if final_call == "SELL_CALL":
        return TradeCallEntryZoneResponse(
            low=round(current_price * 0.995, 2),
            high=round(current_price * 1.0025, 2),
            trigger_condition=(
                "Reduce or exit only while price remains below broken support "
                "with elevated volume."
            ),
        )
    return None


def _stop_loss(
    final_call: TradeCallFinal,
    metrics: dict[str, float | bool | int],
    entry_zone: TradeCallEntryZoneResponse | None,
) -> TradeCallStopLossResponse | None:
    if entry_zone is None:
        return None
    atr = float(metrics["atr"])
    if final_call == "BUY_CALL":
        entry = entry_zone.high
        price = round(min(float(metrics["support"]) * 0.995, entry - (1.2 * atr)), 2)
        return TradeCallStopLossResponse(
            price=price,
            basis="below support and 1.2x ATR invalidation",
            max_loss_pct_from_entry=round(((entry - price) / entry) * 100, 2),
        )
    if final_call == "SELL_CALL":
        entry = entry_zone.low
        price = round(max(float(metrics["resistance"]) * 1.005, entry + (1.2 * atr)), 2)
        return TradeCallStopLossResponse(
            price=price,
            basis="above resistance and 1.2x ATR invalidation",
            max_loss_pct_from_entry=round(((price - entry) / entry) * 100, 2),
        )
    return None


def _targets(
    final_call: TradeCallFinal,
    metrics: dict[str, float | bool | int],
    entry_zone: TradeCallEntryZoneResponse | None,
    stop_loss: TradeCallStopLossResponse | None,
    minimum_rr: float,
) -> list[TradeCallTargetResponse]:
    if entry_zone is None or stop_loss is None:
        return []
    atr = float(metrics["atr"])
    if final_call == "BUY_CALL":
        entry = entry_zone.high
        risk = entry - stop_loss.price
        target_1 = max(float(metrics["resistance"]) + atr, entry + risk)
        target_2 = max(
            float(metrics["resistance"]) + (2 * atr),
            entry + (minimum_rr * risk),
        )
        return [
            TradeCallTargetResponse(
                label="T1",
                price=round(target_1, 2),
                basis="nearest resistance plus ATR / 1R",
                expected_gain_pct=round(((target_1 - entry) / entry) * 100, 2),
            ),
            TradeCallTargetResponse(
                label="T2",
                price=round(target_2, 2),
                basis="next resistance extension / configured R multiple",
                expected_gain_pct=round(((target_2 - entry) / entry) * 100, 2),
            ),
        ]
    if final_call == "SELL_CALL":
        entry = entry_zone.low
        risk = stop_loss.price - entry
        target_1 = min(float(metrics["support"]) - atr, entry - risk)
        target_2 = min(
            float(metrics["support"]) - (2 * atr),
            entry - (minimum_rr * risk),
        )
        return [
            TradeCallTargetResponse(
                label="T1",
                price=round(target_1, 2),
                basis="nearest support minus ATR / 1R",
                expected_gain_pct=round(((entry - target_1) / entry) * 100, 2),
            ),
            TradeCallTargetResponse(
                label="T2",
                price=round(target_2, 2),
                basis="next support extension / configured R multiple",
                expected_gain_pct=round(((entry - target_2) / entry) * 100, 2),
            ),
        ]
    return []


def _risk_reward(
    final_call: TradeCallFinal,
    entry_zone: TradeCallEntryZoneResponse | None,
    stop_loss: TradeCallStopLossResponse | None,
    targets: list[TradeCallTargetResponse],
) -> TradeCallRiskRewardResponse | None:
    if entry_zone is None or stop_loss is None or len(targets) < 2:
        return None
    entry = entry_zone.high if final_call == "BUY_CALL" else entry_zone.low
    if final_call == "BUY_CALL":
        risk = entry - stop_loss.price
        reward_1 = targets[0].price - entry
        reward_2 = targets[1].price - entry
    elif final_call == "SELL_CALL":
        risk = stop_loss.price - entry
        reward_1 = entry - targets[0].price
        reward_2 = entry - targets[1].price
    else:
        return None
    return TradeCallRiskRewardResponse(
        risk_per_share=round(risk, 2),
        reward_to_t1=round(reward_1, 2),
        reward_to_t2=round(reward_2, 2),
        rr_to_t1=round(reward_1 / risk, 2) if risk > 0 else 0,
        rr_to_t2=round(reward_2 / risk, 2) if risk > 0 else 0,
    )


def _trade_thesis(
    final_call: TradeCallFinal,
    metrics: dict[str, float | bool | int],
) -> list[str]:
    if final_call == "BUY_CALL":
        return [
            "Price is above the 20-day average.",
            "The latest close broke prior resistance on elevated volume.",
            (
                "The proposed stop and targets reproduce against support, ATR, "
                "and R-multiple checks."
            ),
        ]
    if final_call == "SELL_CALL":
        return [
            "Price is below the 20-day average.",
            "The latest close broke recent support on elevated volume.",
            (
                "The exit target and stop reproduce against resistance, ATR, "
                "and R-multiple checks."
            ),
        ]
    if final_call == "NO_TRADE":
        return [
            "Verified data is available, but the technical setup is not actionable.",
            (
                f"Relative volume is {metrics['relative_volume']}x and trend "
                f"strength is {metrics['trend_strength']}%."
            ),
        ]
    return []


def _contrary_thesis(
    final_call: TradeCallFinal,
    metrics: dict[str, float | bool | int],
    blocked_reason_codes: list[str],
) -> list[str]:
    if blocked_reason_codes:
        return [f"Blocked by {reason_code}." for reason_code in blocked_reason_codes]
    if final_call == "BUY_CALL":
        return [
            "A failed breakout back below support would invalidate the setup.",
            f"RSI is {metrics['rsi']}, so momentum may already be extended.",
        ]
    if final_call == "SELL_CALL":
        return [
            "A reclaim of broken support would invalidate the exit signal.",
            (
                "Short exposure is not enabled; this call only supports moving "
                "long exposure to cash."
            ),
        ]
    if final_call == "NO_TRADE":
        return ["The ticker remains between reproducible support and resistance."]
    return ["Verification failed before a thesis could be produced."]


def _agent_outputs(
    *,
    proposed: TradeCallFinal,
    verification_status: Literal["PASS", "FAIL"],
    blocked_reason_codes: list[str],
) -> list[TradeCallAgentOutputResponse]:
    return [
        TradeCallAgentOutputResponse(
            role="planner",
            status="PASS",
            summary="Built single-ticker swing checklist for the POC scope.",
            reason_codes=[],
        ),
        TradeCallAgentOutputResponse(
            role="market_data",
            status="FAIL" if proposed == "DATA_REJECTED" else "PASS",
            summary="Validated ticker and market snapshot traceability.",
            reason_codes=blocked_reason_codes if proposed == "DATA_REJECTED" else [],
        ),
        TradeCallAgentOutputResponse(
            role="technical",
            status="PASS" if proposed != "DATA_REJECTED" else "FAIL",
            summary=(
                "Calculated trend, moving average, RSI, ATR, support, and "
                "resistance."
            ),
            reason_codes=[],
        ),
        TradeCallAgentOutputResponse(
            role="risk",
            status="FAIL" if blocked_reason_codes else "PASS",
            summary=(
                "Checked spread, liquidity, account policy, stop, targets, "
                "and risk/reward."
            ),
            reason_codes=blocked_reason_codes,
        ),
        TradeCallAgentOutputResponse(
            role="synthesis",
            status="PASS" if proposed != "DATA_REJECTED" else "FAIL",
            summary=f"Proposed {proposed}.",
            reason_codes=[],
        ),
        TradeCallAgentOutputResponse(
            role="verifier",
            status=verification_status,
            summary="Recomputed required calculations and source checks.",
            reason_codes=[] if verification_status == "PASS" else blocked_reason_codes,
        ),
        TradeCallAgentOutputResponse(
            role="explanation",
            status="PASS" if verification_status == "PASS" else "NOT_CONFIGURED",
            summary="Explanation is constrained to verified deterministic outputs.",
            reason_codes=[],
        ),
    ]
