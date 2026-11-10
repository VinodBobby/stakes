"""Daily market-data ingestion: bars to reproducible indicator rows."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol

import psycopg
from stakes_market_signals import (
    DailyBar,
    DailyFeatures,
    compute_daily_features,
)
from stakes_runtime.database import PostgresConnectionPool

from app.alpaca import AlpacaBarRecord, DailyBarsBatch, normalize_alpaca_symbol
from app.jobs import WorkerJobEnvelope, stream_queue_name
from app.market_calendar import MARKET_TIMEZONE, MarketCalendar
from app.universes import BENCHMARK_SYMBOL, resolve_universe

INGESTION_LOOKBACK_DAYS = 400
DATA_INGESTION_QUEUE = "stakes:data_ingestion"
SCHEDULER_MARKER_TTL_SECONDS = 3 * 24 * 60 * 60
STATIC_FEED = "static"

DataStatus = Literal["fresh", "stale", "incomplete", "missing"]

logger = logging.getLogger(__name__)


class DataIngestionError(ValueError):
    """Non-retryable data ingestion request failure."""

    error_code = "DATA_INGESTION_INVALID"
    failure_category = "malformed"
    retryable = False


@dataclass(frozen=True)
class MarketFeatureRow:
    provider: str
    feed: str
    adjustment: str
    features: DailyFeatures
    provider_request_id: str
    data_status: DataStatus
    computed_at: datetime

    @property
    def key(self) -> tuple[str, str, str, str, str]:
        return (
            self.provider,
            self.feed,
            self.adjustment,
            self.features.symbol,
            self.features.session_date,
        )


class MarketFeatureRepository(Protocol):
    def upsert_rows(self, rows: Sequence[MarketFeatureRow]) -> int: ...


class DailyBarsGateway(Protocol):
    def fetch_daily_bars_batch(
        self,
        *,
        symbols: list[str],
        start_date: str,
        end_date: str,
        adjustment: str = "all",
    ) -> DailyBarsBatch: ...


class MemoryMarketFeatureRepository:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str, str, str], MarketFeatureRow] = {}

    def upsert_rows(self, rows: Sequence[MarketFeatureRow]) -> int:
        for row in rows:
            self.rows[row.key] = row
        return len(rows)


_FEATURE_COLUMNS = (
    "close",
    "sma_20",
    "sma_50",
    "sma_200",
    "atr_14",
    "atr_pct",
    "rsi_14",
    "avg_volume_20",
    "avg_dollar_volume_20",
    "high_52w",
    "low_52w",
    "swing_high",
    "swing_low",
    "return_20",
    "return_60",
    "rs_spy_20",
    "rs_spy_60",
    "bars_used",
    "input_hash",
    "feature_version",
)


class PostgresMarketFeatureRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def upsert_rows(self, rows: Sequence[MarketFeatureRow]) -> int:
        if not rows:
            return 0
        columns = (
            "id",
            "provider",
            "feed",
            "adjustment",
            "symbol",
            "session_date",
            *_FEATURE_COLUMNS,
            "provider_request_id",
            "data_status",
            "computed_at",
        )
        updates = ", ".join(
            f"{column} = excluded.{column}"
            for column in (
                *_FEATURE_COLUMNS,
                "provider_request_id",
                "data_status",
                "computed_at",
            )
        )
        statement = f"""
            insert into market_daily_features ({", ".join(columns)})
            values ({", ".join(["%s"] * len(columns))})
            on conflict (provider, feed, adjustment, symbol, session_date)
              where platform_account_id is null
            do update set {updates}, updated_at = now()
        """
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    statement,
                    [
                        (
                            uuid.uuid4().hex,
                            row.provider,
                            row.feed,
                            row.adjustment,
                            row.features.symbol,
                            date.fromisoformat(row.features.session_date),
                            *(
                                getattr(row.features, column)
                                for column in _FEATURE_COLUMNS
                            ),
                            row.provider_request_id,
                            row.data_status,
                            row.computed_at,
                        )
                        for row in rows
                    ],
                )
        return len(rows)

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class DataIngestionHandler:
    """Compute and store one session's indicator rows for a symbol set."""

    def __init__(
        self,
        *,
        repository: MarketFeatureRepository,
        gateway: DailyBarsGateway,
        calendar: MarketCalendar,
        feed: str,
        adjustment: str = "all",
        provider: str = "ALPACA",
        now: Any = None,
        post_close_delay: timedelta = timedelta(minutes=30),
    ) -> None:
        self.repository = repository
        self.gateway = gateway
        self.calendar = calendar
        self.feed = feed
        self.adjustment = adjustment
        self.provider = provider
        self.now = now or (lambda: datetime.now(UTC))
        self.post_close_delay = post_close_delay

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, object]:
        payload = envelope.payload
        symbols, universe_id = _requested_symbols(payload)
        now = self.now()
        session_date = self._session_date(payload.get("session_date"), now)
        if session_date is None:
            return _summary(
                status="skipped",
                reason_code="NO_COMPLETED_SESSION",
                universe_id=universe_id,
                symbols=symbols,
                feed=self.feed,
            )

        sessions = self.calendar.sessions_between(
            session_date - timedelta(days=INGESTION_LOOKBACK_DAYS),
            session_date,
        )
        session_dates = [session.session_date.isoformat() for session in sessions]
        if not session_dates or session_dates[-1] != session_date.isoformat():
            return _summary(
                status="skipped",
                reason_code="MARKET_CLOSED",
                universe_id=universe_id,
                symbols=symbols,
                feed=self.feed,
                session_date=session_date.isoformat(),
            )

        fetch_symbols = sorted({*symbols, BENCHMARK_SYMBOL})
        batch = self.gateway.fetch_daily_bars_batch(
            symbols=fetch_symbols,
            start_date=session_dates[0],
            end_date=session_dates[-1],
            adjustment=self.adjustment,
        )
        benchmark_bars = _daily_bars(batch.bars_by_symbol.get(BENCHMARK_SYMBOL, []))
        feed = (
            batch.request_metadata.feed
            if batch.request_metadata.source == "provider"
            and batch.request_metadata.feed
            else STATIC_FEED
        )

        rows: list[MarketFeatureRow] = []
        skipped: dict[str, str] = {}
        incomplete: dict[str, str] = {}
        for symbol in symbols:
            bars = _daily_bars(batch.bars_by_symbol.get(symbol, []))
            status, reason = _coverage_status(bars, session_dates)
            if status is None:
                skipped[symbol] = reason or "NO_BARS"
                continue
            if reason is not None:
                incomplete[symbol] = reason
            features = compute_daily_features(
                symbol,
                bars,
                benchmark_bars if symbol != BENCHMARK_SYMBOL else (),
            )
            rows.append(
                MarketFeatureRow(
                    provider=self.provider,
                    feed=feed,
                    adjustment=self.adjustment,
                    features=features,
                    provider_request_id=batch.request_metadata.request_id,
                    data_status=status,
                    computed_at=now,
                )
            )

        written = self.repository.upsert_rows(rows)
        return _summary(
            status="completed",
            reason_code=None,
            universe_id=universe_id,
            symbols=symbols,
            feed=feed,
            session_date=session_date.isoformat(),
            rows_written=written,
            incomplete=incomplete,
            skipped=skipped,
            provider_request_id=batch.request_metadata.request_id,
            source=batch.request_metadata.source,
        )

    def _session_date(self, requested: object, now: datetime) -> date | None:
        if requested is not None:
            try:
                return date.fromisoformat(str(requested))
            except ValueError as error:
                raise DataIngestionError("DATA_INGESTION_SESSION_DATE_INVALID") from (
                    error
                )
        session = self.calendar.latest_completed_session(
            now, delay=self.post_close_delay
        )
        return session.session_date if session is not None else None


class MarketDataQueueClient(Protocol):
    def set(self, name: str, value: str, *, nx: bool, ex: int) -> Any: ...

    def xlen(self, name: str) -> int: ...

    def xadd(
        self,
        name: str,
        fields: Mapping[str, str],
        *,
        maxlen: int,
        approximate: bool,
    ) -> Any: ...


class MarketDataIngestionScheduler:
    """Enqueue one data_ingestion job per completed session."""

    def __init__(
        self,
        *,
        queue_client: MarketDataQueueClient,
        calendar: MarketCalendar,
        platform_account_id: str,
        universe_id: str,
        post_close_delay: timedelta = timedelta(minutes=30),
        stream_maxlen: int = 10_000,
        queue_backpressure_limit: int | None = 8_000,
    ) -> None:
        if not platform_account_id:
            raise ValueError("MARKET_DATA_PLATFORM_ACCOUNT_REQUIRED")
        resolve_universe(universe_id)
        self.queue_client = queue_client
        self.calendar = calendar
        self.platform_account_id = platform_account_id
        self.universe_id = universe_id
        self.post_close_delay = post_close_delay
        self.stream_maxlen = stream_maxlen
        self.queue_backpressure_limit = queue_backpressure_limit

    def enqueue_if_due(self, now: datetime | None = None) -> bool:
        now = now or datetime.now(UTC)
        session = self.calendar.latest_completed_session(
            now, delay=self.post_close_delay
        )
        if session is None:
            return False
        envelope = build_data_ingestion_job(
            platform_account_id=self.platform_account_id,
            universe_id=self.universe_id,
            session_date=session.session_date,
        )
        queue_name = stream_queue_name(DATA_INGESTION_QUEUE)
        if (
            self.queue_backpressure_limit is not None
            and self.queue_client.xlen(queue_name) >= self.queue_backpressure_limit
        ):
            logger.warning(
                "market data scheduler backpressure queue=%s limit=%s",
                queue_name,
                self.queue_backpressure_limit,
            )
            return False
        marker = f"stakes:market-data:enqueued:{envelope['request_key']}"
        if not self.queue_client.set(
            marker, envelope["job_id"], nx=True, ex=SCHEDULER_MARKER_TTL_SECONDS
        ):
            return False
        self.queue_client.xadd(
            queue_name,
            {
                "event_id": envelope["job_id"],
                "payload": json.dumps(envelope, sort_keys=True),
            },
            maxlen=self.stream_maxlen,
            approximate=True,
        )
        logger.info(
            "enqueued market data ingestion session=%s universe=%s",
            session.session_date.isoformat(),
            self.universe_id,
        )
        return True


def build_data_ingestion_job(
    *,
    platform_account_id: str,
    universe_id: str,
    session_date: date,
) -> dict[str, object]:
    request_key = f"market-data:{universe_id}:{session_date.isoformat()}"
    job_id = f"job-{hashlib.sha256(request_key.encode()).hexdigest()[:16]}"
    trace_id = f"market-data-{universe_id}-{session_date.isoformat()}"
    context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": "system",
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "environment": "worker",
    }
    return {
        "schema_version": 1,
        "attempts": 0,
        "job_id": job_id,
        "job_name": "data_ingestion",
        "queue_name": DATA_INGESTION_QUEUE,
        **context,
        "context": context,
        "request_key": request_key,
        "payload": {
            "universe_id": universe_id,
            "session_date": session_date.isoformat(),
            "timeframe": "1Day",
        },
    }


def _requested_symbols(payload: Mapping[str, object]) -> tuple[list[str], str | None]:
    timeframe = payload.get("timeframe", "1Day")
    if timeframe != "1Day":
        raise DataIngestionError("DATA_INGESTION_TIMEFRAME_UNSUPPORTED")
    universe_id = payload.get("universe_id")
    if isinstance(universe_id, str):
        try:
            return list(resolve_universe(universe_id)), universe_id
        except ValueError as error:
            raise DataIngestionError(str(error)) from error
    raw_symbols: list[object]
    if isinstance(payload.get("symbols"), list):
        raw_symbols = list(payload["symbols"])  # type: ignore[arg-type]
    else:
        raw_symbols = [payload.get("symbol")]
    try:
        symbols = sorted({normalize_alpaca_symbol(str(item)) for item in raw_symbols})
    except ValueError as error:
        raise DataIngestionError("DATA_INGESTION_SYMBOL_INVALID") from error
    if not symbols:
        raise DataIngestionError("DATA_INGESTION_SYMBOLS_REQUIRED")
    return symbols, None


def _daily_bars(records: Sequence[AlpacaBarRecord]) -> list[DailyBar]:
    bars: dict[str, DailyBar] = {}
    for record in records:
        timestamp = datetime.fromisoformat(record.timestamp.replace("Z", "+00:00"))
        session_date = timestamp.astimezone(MARKET_TIMEZONE).date().isoformat()
        bars[session_date] = DailyBar(
            session_date=session_date,
            open=record.open_price,
            high=record.high_price,
            low=record.low_price,
            close=record.close,
            volume=record.volume,
        )
    return [bars[key] for key in sorted(bars)]


def _coverage_status(
    bars: Sequence[DailyBar],
    session_dates: Sequence[str],
) -> tuple[DataStatus | None, str | None]:
    """Status for a symbol's bars against the expected session list.

    Returns ``(None, reason)`` when no row should be written.
    """

    if not bars:
        return None, "NO_BARS"
    if bars[-1].session_date != session_dates[-1]:
        return None, "LATEST_SESSION_BAR_MISSING"
    first = bars[0].session_date
    expected = [session for session in session_dates if session >= first]
    present = {bar.session_date for bar in bars}
    if any(session not in present for session in expected):
        return "incomplete", "COVERAGE_GAP"
    if present - set(expected):
        return "incomplete", "UNEXPECTED_SESSION_BAR"
    return "fresh", None


def _summary(
    *,
    status: str,
    reason_code: str | None,
    universe_id: str | None,
    symbols: Sequence[str],
    feed: str,
    session_date: str | None = None,
    rows_written: int = 0,
    incomplete: Mapping[str, str] | None = None,
    skipped: Mapping[str, str] | None = None,
    provider_request_id: str | None = None,
    source: str | None = None,
) -> dict[str, object]:
    return {
        "kind": "market_daily_features",
        "status": status,
        "reason_code": reason_code,
        "universe_id": universe_id,
        "session_date": session_date,
        "feed": feed,
        "symbols_requested": len(symbols),
        "rows_written": rows_written,
        "incomplete_symbols": dict(incomplete or {}),
        "skipped_symbols": dict(skipped or {}),
        "provider_request_id": provider_request_id,
        "source": source,
    }
