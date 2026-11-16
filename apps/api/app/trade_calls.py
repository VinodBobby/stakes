from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import psycopg
import redis
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_market_signals import DailyBar
from stakes_market_signals.explanation import (
    ENQUEUE_FAILED,
    explanation_skip_reason,
    mark_explanation_failed,
    mark_explanation_pending,
)
from stakes_market_signals.regime import RegimeSnapshot
from stakes_market_signals.setup_fixtures import (
    breakout_base_bars,
    regime_snapshot_fixture,
)
from stakes_market_signals.setups import static_upcoming_sessions
from stakes_market_signals.trade_call import (
    AccountInputs,
    LatestQuote,
    SessionClock,
    StoredFeatureRow,
    TradeCallComputation,
    TradeCallInputs,
    TradeCallParameters,
    build_stored_inputs,
    compute_trade_call,
    iso_timestamp,
    trade_call_audit_outcome,
    trade_call_audit_reason_codes,
    trade_call_run_id,
    trade_call_session_date,
)
from stakes_market_signals.trade_call_enqueue import (
    PortfolioPosition,
    PortfolioState,
    trade_call_account_inputs,
    trade_call_job_envelope,
)
from stakes_market_signals.trade_call_enqueue import (
    trade_call_job_id as trade_call_job_id,
)
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import (
    AccountContext,
    require_current_account_context,
)
from app.ai_explanations import (
    ExplanationQueueProducer,
    enqueue_trade_call_explanation,
    explanation_enqueue_enabled,
)
from app.audit_events import (
    AuditEventRepository,
    PostgresAuditEventStore,
    default_audit_event_store,
    record_audit_event,
)
from app.config import settings
from app.decisions import SingleStockDecisionSignal, build_single_stock_decision
from app.demo import DEMO_DATA_LABEL, is_demo_mode_enabled
from app.market_features import (
    AlpacaTradeCallQuoteGateway,
    MarketFeatureReader,
    MemoryMarketFeatureReader,
    default_market_feature_reader,
    load_feature_inputs,
    load_risk_cohort,
    trade_call_session_clock,
)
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
from app.portfolio import get_current_portfolio, paper_trading_connected_account_id
from app.schemas import (
    CreateTradeCallRequest,
    PaperOrderPreviewResponse,
    RiskPolicyResponse,
    TradeCallQueuedResponse,
    TradeCallResponse,
)
from app.strategies import normalize_strategy_symbol, validate_asset
from app.strategy_lifecycle import (
    ensure_current_strategy_can_execute,
    strategy_for_execution,
)
from app.trade_plans import (
    PostgresTradePlanStore,
    TradePlanRepository,
    convert_trade_plan_for_call,
    default_trade_plan_store,
    record_trade_plan,
)

logger = logging.getLogger(__name__)

TradeCallFinal = Literal["BUY_CALL", "SELL_CALL", "NO_TRADE", "DATA_REJECTED"]
DecisionRunStatus = Literal["queued", "running", "approved", "rejected", "failed"]


class TradeCallRepository(Protocol):
    def upsert(
        self,
        response: TradeCallResponse,
        request: CreateTradeCallRequest,
        *,
        connection: Any | None = None,
        input_references: dict[str, Any] | None = None,
    ) -> None: ...

    def list(self, platform_account_id: str) -> list[TradeCallResponse]: ...

    def get(
        self,
        platform_account_id: str,
        run_id: str,
    ) -> TradeCallResponse | None: ...

    def replace(
        self,
        expected: TradeCallResponse,
        replacement: TradeCallResponse,
    ) -> bool: ...


class TradeCallQueueProducer(Protocol):
    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None: ...


class TradeCallQuoteGateway(Protocol):
    def fetch_latest_quote(self, symbol: str) -> LatestQuote: ...


@dataclass(frozen=True)
class TradeCallMarketSources:
    """Clock, stored features, latest quote, and session facts for a call."""

    now: Callable[[], datetime]
    features: MarketFeatureReader
    quotes: TradeCallQuoteGateway
    session_clock: Callable[[datetime], SessionClock]
    demo_label: str | None = None
    run_nonce: Callable[[], str] = lambda: uuid.uuid4().hex[:8]
    upcoming_sessions: Callable[[datetime], tuple[str, ...]] = (
        lambda now: trade_call_upcoming_sessions(now)
    )
    regime: Callable[[str], RegimeSnapshot | None] = lambda _session_date: None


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


def _demo_breakout_snapshot(symbol: str) -> MarketSnapshot:
    """A tight base and a volume breakout ending on the demo session."""

    last = datetime(2026, 6, 21, tzinfo=UTC)
    dates = [
        (last - timedelta(days=offset)).date().isoformat()
        for offset in range(59, -1, -1)
    ]
    bars = breakout_base_bars(dates, base_level=148.0, volume=2_500_000)
    close = bars[-1].close
    return MarketSnapshot(
        symbol=symbol,
        bid=round(close - 0.07, 2),
        ask=round(close + 0.07, 2),
        candles=[
            MarketCandle(
                f"{bar.session_date}T20:00:00Z",
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
            )
            for bar in bars
        ],
    )


TRADE_CALL_MARKET_FIXTURES: dict[str, MarketSnapshot] = {
    "NVDA": _demo_breakout_snapshot("NVDA"),
    "AAPL": MarketSnapshot(
        symbol="AAPL",
        bid=191.8,
        ask=192.08,
        candles=[
            MarketCandle("2026-05-26T20:00:00Z", 189.0, 190.2, 188.1, 189.5, 1_750_000),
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
            MarketCandle("2026-05-26T20:00:00Z", 624.2, 626.0, 622.4, 624.5, 2_700_000),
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
        input_references: dict[str, Any] | None = None,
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

    def replace(
        self,
        expected: TradeCallResponse,
        replacement: TradeCallResponse,
    ) -> bool:
        if self.get(expected.platform_account_id, expected.run_id) != expected:
            return False
        self.runs[replacement.run_id] = replacement
        return True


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
        input_references: dict[str, Any] | None = None,
    ) -> None:
        row = _decision_run_row(response, request, input_references)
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

    def replace(
        self,
        expected: TradeCallResponse,
        replacement: TradeCallResponse,
    ) -> bool:
        """Swap the stored call only while it still equals ``expected``."""

        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update decision_runs
                    set decision_payload = %s
                    where platform_account_id = %s
                      and id = %s
                      and decision_payload = %s
                    """,
                    (
                        Jsonb(_decision_payload(replacement)),
                        expected.platform_account_id,
                        expected.run_id,
                        Jsonb(_decision_payload(expected)),
                    ),
                )
                return cursor.rowcount == 1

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
    market: TradeCallMarketSources | None = None,
) -> TradeCallResponse | TradeCallQueuedResponse:
    resolved_context = account_context or require_current_account_context()
    resolved_context.require_platform_account(platform_account_id)
    platform_account_id = resolved_context.platform_account_id
    # The worker has no demo fixtures, so demo calls always run synchronously.
    if settings.trade_call_create_mode == "sync" or is_demo_mode_enabled():
        return create_trade_call(
            platform_account_id,
            request,
            store=store,
            audit_store=audit_store,
            account_context=resolved_context,
            notification_producer=notification_producer,
            market=market,
        )
    if settings.trade_call_create_mode == "queued":
        return enqueue_trade_call(
            platform_account_id,
            request,
            queue_producer=queue_producer,
            account_context=resolved_context,
            market=market,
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
    market: TradeCallMarketSources | None = None,
    plan_store: TradePlanRepository | None = None,
    explanation_producer: ExplanationQueueProducer | None = None,
) -> TradeCallResponse:
    active_store = _active_store(store)
    active_audit_store = audit_store or default_audit_event_store()
    active_plan_store = plan_store or default_trade_plan_store()
    computation = compute_trade_call_for_request(
        platform_account_id,
        request,
        market=market,
        connected_financial_account_id=getattr(
            account_context, "connected_financial_account_id", None
        ),
    )
    explanation_pending = (
        explanation_enqueue_enabled(account_context)
        and explanation_skip_reason(computation.payload) is None
    )
    response = TradeCallResponse.model_validate(
        mark_explanation_pending(computation.payload)
        if explanation_pending
        else computation.payload
    )
    references = computation.input_references
    transaction_pool = _shared_trade_call_transaction_pool(
        active_store,
        active_audit_store,
    )
    if transaction_pool is None:
        active_store.upsert(response, request, input_references=references)
        _record_trade_call_audit_event(response, audit_store=active_audit_store)
        record_trade_plan(
            response, store=active_plan_store, audit_store=active_audit_store
        )
    else:
        shares_pool = (
            isinstance(active_plan_store, PostgresTradePlanStore)
            and active_plan_store.pool is transaction_pool
        )
        with transaction_pool.unit_of_work() as unit_of_work:
            active_store.upsert(
                response,
                request,
                connection=unit_of_work.connection,
                input_references=references,
            )
            _record_trade_call_audit_event(
                response,
                audit_store=active_audit_store,
                connection=unit_of_work.connection,
            )
            if shares_pool:
                record_trade_plan(
                    response,
                    store=active_plan_store,
                    audit_store=active_audit_store,
                    connection=unit_of_work.connection,
                )
        if not shares_pool:
            # The plan references the decision run, so it is written after commit.
            record_trade_plan(
                response, store=active_plan_store, audit_store=active_audit_store
            )
    _emit_trade_call_ready_notification(
        response,
        account_context=account_context,
        producer=notification_producer,
    )
    published = enqueue_trade_call_explanation(
        platform_account_id=response.platform_account_id,
        run_id=response.run_id,
        account_context=account_context,
        producer=explanation_producer,
    )
    if explanation_pending and not published:
        response = _record_explanation_enqueue_failure(active_store, response)
    return response


def _record_explanation_enqueue_failure(
    store: TradeCallRepository,
    response: TradeCallResponse,
) -> TradeCallResponse:
    """Report the failed enqueue unless a job already replaced the pending state."""

    failed = TradeCallResponse.model_validate(
        mark_explanation_failed(response.model_dump(mode="json"), ENQUEUE_FAILED)
    )
    try:
        if store.replace(response, failed):
            return failed
    except Exception:
        logger.exception(
            "trade call explanation failure not recorded run_id=%s", response.run_id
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
    market: TradeCallMarketSources | None = None,
) -> TradeCallQueuedResponse:
    symbol = normalize_strategy_symbol(request.ticker)
    account_inputs = resolve_trade_call_account_inputs(
        platform_account_id,
        symbol,
        connected_financial_account_id=getattr(
            account_context, "connected_financial_account_id", None
        ),
    )

    sources = market or default_trade_call_market_sources()
    clock = sources.now()
    now = iso_timestamp(clock)
    run_id = trade_call_run_id(
        platform_account_id,
        symbol,
        session_date=trade_call_session_date(sources.session_clock(clock), clock),
        nonce=sources.run_nonce(),
    )
    queue_name = settings.trade_call_queue_name
    request_key = f"{platform_account_id}:{run_id}:verified_trade_call"
    trace_id = f"trace-{uuid.uuid4().hex}"
    account_context = account_context or require_current_account_context()
    account_context.require_platform_account(platform_account_id)
    envelope = trade_call_job_envelope(
        platform_account_id=platform_account_id,
        run_id=run_id,
        ticker=symbol,
        account_inputs=account_inputs,
        request_key=request_key,
        queue_name=queue_name,
        requested_by_user_id=account_context.actor.user_id,
        trace_id=trace_id,
        correlation_id=account_context.correlation_id,
        environment=account_context.environment,
        timeframe=request.timeframe,
        strategy_type=request.strategy_type,
        minimum_rr=request.minimum_rr,
        risk_per_trade_pct=request.risk_per_trade_pct,
        max_spread_pct=request.max_spread_pct,
        minimum_liquidity=request.minimum_liquidity,
        minimum_dollar_volume=request.minimum_dollar_volume,
        require_human_approval=request.require_human_approval,
        avoid_earnings_window=request.avoid_earnings_window,
        extra_payload={"demo": True} if is_demo_mode_enabled() else None,
    )
    job_id = envelope["job_id"]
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


def trade_call_decision_id(run_id: str) -> str:
    """``paper_orders.decision_id`` is 64 characters; a full run ID can be 63."""

    return f"dec-{_identifier_digest(run_id)}"


def _identifier_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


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
    plan_store: TradePlanRepository | None = None,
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
            paper_trading_connected_account_id(
                platform_account_id,
                connected_financial_account_id,
            ),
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
        ).model_copy(update={"decision_id": trade_call_decision_id(trade_call.run_id)})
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
    if preview.status == "approved" and preview.side == "buy":
        convert_trade_plan_for_call(
            trade_call,
            observed_at=preview.created_at,
            store=plan_store,
            audit_store=audit_store,
        )
    return preview


def _decision_run_row(
    response: TradeCallResponse,
    request: CreateTradeCallRequest,
    input_references: dict[str, Any] | None = None,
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
                "market_inputs": input_references,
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
    return trade_call_audit_outcome(response.model_dump(mode="json"))  # type: ignore[return-value]


def _trade_call_audit_reason_codes(response: TradeCallResponse) -> list[str]:
    return trade_call_audit_reason_codes(response.model_dump(mode="json"))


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
    *,
    market: TradeCallMarketSources | None = None,
    connected_financial_account_id: str | None = None,
) -> TradeCallResponse:
    computation = compute_trade_call_for_request(
        platform_account_id,
        request,
        market=market,
        connected_financial_account_id=connected_financial_account_id,
    )
    return TradeCallResponse.model_validate(computation.payload)


def compute_trade_call_for_request(
    platform_account_id: str,
    request: CreateTradeCallRequest,
    *,
    market: TradeCallMarketSources | None = None,
    connected_financial_account_id: str | None = None,
) -> TradeCallComputation:
    sources = market or default_trade_call_market_sources()
    symbol = normalize_strategy_symbol(request.ticker)
    now = sources.now()
    account = resolve_trade_call_account_inputs(
        platform_account_id,
        symbol,
        connected_financial_account_id=connected_financial_account_id,
    )
    feature_row, snapshots = load_feature_inputs(sources.features, symbol)
    quote: LatestQuote | None = None
    quote_error: str | None = None
    cohort: tuple[StoredFeatureRow, ...] | None = None
    if feature_row is not None:
        quote, quote_error = _latest_quote(sources.quotes, symbol)
        try:
            cohort = load_risk_cohort(sources.features, feature_row)
        except Exception:
            # Cohort read failure degrades to null risk label
            logger.exception(
                "Cohort read failed for %s session %s; "
                "continuing with null risk label",
                symbol,
                feature_row.session_date,
            )
            cohort = None
    session = sources.session_clock(now)
    regime = (
        sources.regime(feature_row.session_date) if feature_row is not None else None
    )
    return compute_trade_call(
        TradeCallInputs(
            platform_account_id=platform_account_id,
            run_id=trade_call_run_id(
                platform_account_id,
                symbol,
                session_date=trade_call_session_date(session, now),
                nonce=sources.run_nonce(),
            ),
            now=now,
            parameters=trade_call_parameters(symbol, request),
            account=account,
            session=session,
            feature_row=feature_row,
            snapshots=snapshots,
            quote=quote,
            quote_error=quote_error,
            demo_label=sources.demo_label,
            cohort=cohort,
            upcoming_sessions=sources.upcoming_sessions(now),
            regime=regime,
        )
    )


def trade_call_upcoming_sessions(now: datetime) -> tuple[str, ...]:
    """Static NYSE sessions covering every plan review horizon."""

    return static_upcoming_sessions(now)


def trade_call_parameters(
    symbol: str,
    request: CreateTradeCallRequest,
) -> TradeCallParameters:
    return TradeCallParameters(
        ticker=symbol,
        timeframe=request.timeframe,
        strategy_type=request.strategy_type,
        minimum_rr=request.minimum_rr,
        risk_per_trade_pct=request.risk_per_trade_pct,
        max_spread_pct=request.max_spread_pct,
        minimum_dollar_volume=request.minimum_dollar_volume,
        minimum_liquidity=request.minimum_liquidity,
        require_human_approval=request.require_human_approval,
        avoid_earnings_window=request.avoid_earnings_window,
    )


def resolve_trade_call_account_inputs(
    platform_account_id: str,
    symbol: str,
    *,
    connected_financial_account_id: str | None = None,
) -> AccountInputs:
    asset_validation = validate_asset(symbol, platform_account_id=platform_account_id)
    risk_policy = get_risk_policy(platform_account_id)
    return trade_call_account_inputs(
        symbol,
        risk_policy.model_dump(),
        asset_validated_at=str(asset_validation.validated_at),
        asset_request_id=str(asset_validation.request_metadata.request_id),
        portfolio=_portfolio_state(platform_account_id, connected_financial_account_id),
    )


def _portfolio_state(
    platform_account_id: str,
    connected_financial_account_id: str | None,
) -> PortfolioState | None:
    """The current portfolio, or ``None`` when it cannot be read."""

    try:
        portfolio = get_current_portfolio(
            platform_account_id,
            paper_trading_connected_account_id(
                platform_account_id,
                connected_financial_account_id,
            ),
        )
    except HTTPException:
        return None
    return PortfolioState(
        as_of=portfolio.as_of,
        total_equity=getattr(portfolio, "total_equity", None),
        cash_balance=getattr(portfolio, "cash_balance", None),
        holdings=tuple(
            PortfolioPosition(
                symbol=holding.symbol,
                holding_type=holding.holding_type,
                quantity=holding.quantity,
                market_value=getattr(holding, "market_value", None),
            )
            for holding in portfolio.holdings
        ),
    )


def _latest_quote(
    gateway: TradeCallQuoteGateway,
    symbol: str,
) -> tuple[LatestQuote | None, str | None]:
    try:
        return gateway.fetch_latest_quote(symbol), None
    except HTTPException as error:
        return None, _trade_call_preview_reason_code(error)
    except ValueError as error:
        return None, str(error) or error.__class__.__name__


def live_trade_call_market_sources() -> TradeCallMarketSources:
    from app.market_regime import default_regime_reader

    return TradeCallMarketSources(
        now=lambda: datetime.now(UTC),
        features=default_market_feature_reader(),
        quotes=AlpacaTradeCallQuoteGateway(),
        session_clock=trade_call_session_clock,
        regime=default_regime_reader(),
    )


def default_trade_call_market_sources() -> TradeCallMarketSources:
    if is_demo_mode_enabled():
        return DemoTradeCallAdapter().sources()
    return live_trade_call_market_sources()


DEMO_TRADE_CALL_CLOCK = datetime(2026, 6, 21, 15, 30, tzinfo=UTC)


class DemoTradeCallAdapter:
    """Local demo only: fixture bars and quotes behind a frozen clock.

    Rows, snapshots, and a risk_on regime are built in memory exactly as
    ingestion would store them, so the verifier recomputes and traces them
    like live data. Every source is labeled ``DEMO_FIXTURE``.
    """

    provider = "ALPACA_STATIC_SAMPLE"
    feed = "static"

    def sources(self) -> TradeCallMarketSources:
        computed_at = DEMO_TRADE_CALL_CLOCK
        benchmark = _fixture_bars(TRADE_CALL_MARKET_FIXTURES["SPY"])
        reader = MemoryMarketFeatureReader()
        for symbol, snapshot in TRADE_CALL_MARKET_FIXTURES.items():
            row, snapshots = build_stored_inputs(
                symbol=symbol,
                bars=_fixture_bars(snapshot),
                benchmark_bars=benchmark,
                provider=self.provider,
                feed=self.feed,
                provider_request_ids=[f"demo-alpaca-bars-{symbol.lower()}-1day"],
                request_fingerprint=f"demo-fixture-{symbol.lower()}",
                computed_at=computed_at,
            )
            reader.rows[symbol] = row
            reader.stored_snapshots.update(snapshots)
        session_date = TRADE_CALL_MARKET_FIXTURES["SPY"].candles[-1].timestamp[:10]
        return TradeCallMarketSources(
            now=lambda: DEMO_TRADE_CALL_CLOCK,
            features=reader,
            quotes=_DemoQuoteGateway(),
            session_clock=lambda _now: SessionClock(
                expected_session_date=session_date,
                latest_close_at=None,
                in_session=True,
            ),
            demo_label=DEMO_DATA_LABEL,
            regime=lambda day: regime_snapshot_fixture(
                day, feed=self.feed, computed_at=iso_timestamp(computed_at)
            ),
        )


class _DemoQuoteGateway:
    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        snapshot = TRADE_CALL_MARKET_FIXTURES.get(symbol)
        if snapshot is None:
            raise ValueError("DEMO_QUOTE_NOT_CONFIGURED")
        return LatestQuote(
            bid=snapshot.bid,
            ask=snapshot.ask,
            timestamp=iso_timestamp(DEMO_TRADE_CALL_CLOCK),
            request_id=f"demo-alpaca-quote-{symbol.lower()}",
            provider="ALPACA",
            feed="static",
            source="ALPACA_STATIC_SAMPLE",
        )


def _fixture_bars(snapshot: MarketSnapshot) -> list[DailyBar]:
    return [
        DailyBar(
            session_date=candle.timestamp[:10],
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
        )
        for candle in snapshot.candles
    ]
