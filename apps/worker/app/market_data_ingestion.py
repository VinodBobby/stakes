"""Daily market-data ingestion: bars to reproducible indicator rows."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_market_signals import (
    SNAPSHOT_FORMAT_VERSION,
    DailyBar,
    DailyFeatures,
    canonical_series,
    compute_daily_features,
    select_feature_inputs,
    snapshot_key,
)
from stakes_market_signals.regime import RegimeSnapshot, compute_regime_snapshot
from stakes_runtime.database import PostgresConnectionPool

from app.alpaca import AlpacaBarRecord, DailyBarsBatch, normalize_alpaca_symbol
from app.jobs import WorkerJobEnvelope, stream_queue_name
from app.market_calendar import MARKET_TIMEZONE, MarketCalendar, MarketSession
from app.universes import BENCHMARK_SYMBOL, resolve_universe

# 430 days holds ~290 sessions for SPY (volatility percentile needs 272 plus buffer).
INGESTION_LOOKBACK_DAYS = 430
DATA_INGESTION_QUEUE = "stakes:data_ingestion"
DEFAULT_CATCH_UP_SESSIONS = 10
SCHEDULER_MARKER_TTL_SECONDS = 21 * 24 * 60 * 60
STATIC_FEED = "static"

DataStatus = Literal["fresh", "stale", "incomplete", "missing"]

logger = logging.getLogger(__name__)

# Publish the job and record its marker in one step so a failed XADD never
# leaves a marker that suppresses later attempts.
PUBLISH_ONCE_SCRIPT = """
if redis.call('EXISTS', KEYS[2]) == 1 then
  return 0
end
redis.call('XADD', KEYS[1], 'MAXLEN', '~', ARGV[1], '*',
  'event_id', ARGV[2], 'payload', ARGV[3])
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[4])
return 1
"""


class DataIngestionError(ValueError):
    """Non-retryable data ingestion request failure."""

    error_code = "DATA_INGESTION_INVALID"
    failure_category = "malformed"
    retryable = False


@dataclass(frozen=True)
class MarketInputSnapshot:
    snapshot_hash: str
    provider: str
    feed: str
    adjustment: str
    symbol: str
    bars: tuple[DailyBar, ...]

    @property
    def first_session(self) -> str:
        return self.bars[0].session_date

    @property
    def last_session(self) -> str:
        return self.bars[-1].session_date


@dataclass(frozen=True)
class MarketFeatureRow:
    provider: str
    feed: str
    adjustment: str
    features: DailyFeatures
    bars_snapshot_hash: str
    benchmark_snapshot_hash: str | None
    request_fingerprint: str
    provider_request_ids: tuple[str, ...]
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
    def write(
        self,
        rows: Sequence[MarketFeatureRow],
        snapshots: Sequence[MarketInputSnapshot],
    ) -> int: ...

    def sessions_with_rows(self, session_dates: Sequence[date]) -> set[date]: ...


class MarketRegimeRepository(Protocol):
    def write(self, snapshot: RegimeSnapshot) -> None: ...


PostIngestionHook = Callable[[str, RegimeSnapshot], int]


class MemoryMarketRegimeRepository:
    def __init__(self) -> None:
        self.snapshots: dict[tuple[str, str], RegimeSnapshot] = {}

    def write(self, snapshot: RegimeSnapshot) -> None:
        self.snapshots[(snapshot.feed, snapshot.session_date)] = snapshot


class PostgresMarketRegimeRepository:
    """Shared regime rows; a rerun for the same session and feed replaces it."""

    _COLUMNS = (
        "spy_close",
        "spy_sma_50",
        "spy_sma_200",
        "breadth_above_sma50_pct",
        "breadth_symbols",
        "breadth_excluded_null_sma50",
        "spy_realized_vol_20",
        "spy_vol_percentile_252",
        "regime",
        "inputs_hash",
        "missing_inputs",
        "regime_version",
        "computed_at",
    )

    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def write(self, snapshot: RegimeSnapshot) -> None:
        values = snapshot.as_dict()
        values["missing_inputs"] = Jsonb(values["missing_inputs"])
        values["computed_at"] = datetime.fromisoformat(
            snapshot.computed_at.replace("Z", "+00:00")
        )
        columns = ("id", "feed", "session_date", *self._COLUMNS)
        updates = ", ".join(f"{name} = excluded.{name}" for name in self._COLUMNS)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    insert into market_regime_snapshots ({", ".join(columns)})
                    values ({", ".join(f"%({name})s" for name in columns)})
                    on conflict (feed, session_date)
                      where platform_account_id is null
                    do update set {updates}, updated_at = now()
                    """,
                    {
                        **values,
                        "id": uuid.uuid4().hex,
                        "session_date": date.fromisoformat(snapshot.session_date),
                    },
                )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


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
        self.snapshots: dict[str, MarketInputSnapshot] = {}

    def write(
        self,
        rows: Sequence[MarketFeatureRow],
        snapshots: Sequence[MarketInputSnapshot],
    ) -> int:
        for snapshot in snapshots:
            self.snapshots.setdefault(snapshot.snapshot_hash, snapshot)
        for row in rows:
            self.rows[row.key] = row
        return len(rows)

    def sessions_with_rows(self, session_dates: Sequence[date]) -> set[date]:
        wanted = {session.isoformat() for session in session_dates}
        return {date.fromisoformat(key[4]) for key in self.rows if key[4] in wanted}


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
_ROW_COLUMNS = (
    *_FEATURE_COLUMNS,
    "bars_snapshot_hash",
    "benchmark_snapshot_hash",
    "request_fingerprint",
    "provider_request_ids",
    "data_status",
    "computed_at",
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

    def write(
        self,
        rows: Sequence[MarketFeatureRow],
        snapshots: Sequence[MarketInputSnapshot],
    ) -> int:
        if not rows and not snapshots:
            return 0
        columns = (
            "id",
            "provider",
            "feed",
            "adjustment",
            "symbol",
            "session_date",
            *_ROW_COLUMNS,
        )
        updates = ", ".join(f"{column} = excluded.{column}" for column in _ROW_COLUMNS)
        statement = f"""
            insert into market_daily_features ({", ".join(columns)})
            values ({", ".join(["%s"] * len(columns))})
            on conflict (provider, feed, adjustment, symbol, session_date)
              where platform_account_id is null
            do update set {updates}, updated_at = now()
        """
        with self._connect() as connection:
            with connection.transaction():
                with connection.cursor() as cursor:
                    cursor.executemany(
                        """
                        insert into market_input_snapshots (
                          snapshot_hash, provider, feed, adjustment, symbol,
                          first_session, last_session, bar_count, format_version,
                          bars
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict (snapshot_hash) do nothing
                        """,
                        [
                            (
                                snapshot.snapshot_hash,
                                snapshot.provider,
                                snapshot.feed,
                                snapshot.adjustment,
                                snapshot.symbol,
                                date.fromisoformat(snapshot.first_session),
                                date.fromisoformat(snapshot.last_session),
                                len(snapshot.bars),
                                SNAPSHOT_FORMAT_VERSION,
                                Jsonb(canonical_series(snapshot.bars)),
                            )
                            for snapshot in snapshots
                        ],
                    )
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
                                row.bars_snapshot_hash,
                                row.benchmark_snapshot_hash,
                                row.request_fingerprint,
                                Jsonb(list(row.provider_request_ids)),
                                row.data_status,
                                row.computed_at,
                            )
                            for row in rows
                        ],
                    )
        return len(rows)

    def sessions_with_rows(self, session_dates: Sequence[date]) -> set[date]:
        if not session_dates:
            return set()
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct session_date
                    from market_daily_features
                    where platform_account_id is null
                      and session_date = any(%s)
                    """,
                    (list(session_dates),),
                )
                return {row[0] for row in cursor.fetchall()}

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
        now: Callable[[], datetime] | None = None,
        post_close_delay: timedelta = timedelta(minutes=30),
        regime_repository: MarketRegimeRepository | None = None,
        post_ingestion: PostIngestionHook | None = None,
    ) -> None:
        self.repository = repository
        self.gateway = gateway
        self.calendar = calendar
        self.feed = feed
        self.adjustment = adjustment
        self.provider = provider
        self.now = now or (lambda: datetime.now(UTC))
        self.post_close_delay = post_close_delay
        self.regime_repository = regime_repository
        self.post_ingestion = post_ingestion

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, object]:
        payload = envelope.payload
        symbols, universe_id = _requested_symbols(payload)
        now = self.now()
        session_date, reason = self._completed_session(payload.get("session_date"), now)
        if session_date is None:
            return _summary(
                status="skipped",
                reason_code=reason,
                universe_id=universe_id,
                symbols=symbols,
                feed=self.feed,
                session_date=_optional_str(payload.get("session_date")),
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
        feed = (
            batch.request_metadata.feed
            if batch.request_metadata.source == "provider"
            and batch.request_metadata.feed
            else STATIC_FEED
        )
        benchmark_bars = _daily_bars(batch.bars_by_symbol.get(BENCHMARK_SYMBOL, []))
        benchmark_status, benchmark_reason = _coverage_status(
            benchmark_bars, session_dates
        )
        benchmark_request_ids = batch.provider_request_ids_by_symbol.get(
            BENCHMARK_SYMBOL, ()
        )

        rows: list[MarketFeatureRow] = []
        snapshots: dict[str, MarketInputSnapshot] = {}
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
            benchmark = benchmark_bars if symbol != BENCHMARK_SYMBOL else []
            inputs = select_feature_inputs(bars, benchmark)
            features = compute_daily_features(symbol, bars, benchmark)
            bars_snapshot = self._snapshot(feed, symbol, inputs.window)
            snapshots[bars_snapshot.snapshot_hash] = bars_snapshot
            benchmark_snapshot = (
                self._snapshot(feed, BENCHMARK_SYMBOL, inputs.benchmark)
                if inputs.benchmark
                else None
            )
            if benchmark_snapshot is not None:
                snapshots[benchmark_snapshot.snapshot_hash] = benchmark_snapshot
            request_ids = tuple(
                dict.fromkeys(
                    [
                        *batch.provider_request_ids_by_symbol.get(symbol, ()),
                        *(benchmark_request_ids if benchmark_snapshot else ()),
                    ]
                )
            )
            rows.append(
                MarketFeatureRow(
                    provider=self.provider,
                    feed=feed,
                    adjustment=self.adjustment,
                    features=features,
                    bars_snapshot_hash=bars_snapshot.snapshot_hash,
                    benchmark_snapshot_hash=(
                        benchmark_snapshot.snapshot_hash
                        if benchmark_snapshot is not None
                        else None
                    ),
                    request_fingerprint=batch.request_metadata.request_id,
                    provider_request_ids=request_ids,
                    data_status=status,
                    computed_at=now,
                )
            )

        written = self.repository.write(rows, list(snapshots.values()))
        regime, regime_reason, scans = self._after_ingestion(
            universe_id=universe_id,
            session_date=session_date,
            feed=feed,
            benchmark_bars=benchmark_bars,
            rows=rows,
            now=now,
        )
        return _summary(
            status="completed",
            reason_code=None,
            universe_id=universe_id,
            symbols=symbols,
            feed=feed,
            session_date=session_date.isoformat(),
            rows_written=written,
            snapshots=len(snapshots),
            incomplete=incomplete,
            skipped=skipped,
            benchmark_status=benchmark_status or "missing",
            benchmark_reason=benchmark_reason,
            request_fingerprint=batch.request_metadata.request_id,
            provider_request_ids=batch.request_metadata.provider_request_ids,
            source=batch.request_metadata.source,
            regime=regime.as_dict() if regime is not None else None,
            regime_reason=regime_reason,
            market_scans_enqueued=scans,
        )

    def _after_ingestion(
        self,
        *,
        universe_id: str | None,
        session_date: date,
        feed: str,
        benchmark_bars: Sequence[DailyBar],
        rows: Sequence[MarketFeatureRow],
        now: datetime,
    ) -> tuple[RegimeSnapshot | None, str | None, int]:
        """Classify the regime for a universe run, then enqueue account scans.

        Scans are enqueued only for the latest completed session, so catch-up
        runs for older sessions record their regime without scanning.
        """

        if self.regime_repository is None:
            return None, "REGIME_NOT_CONFIGURED", 0
        if universe_id is None:
            return None, "REGIME_REQUIRES_UNIVERSE_RUN", 0
        session = session_date.isoformat()
        if not benchmark_bars or benchmark_bars[-1].session_date != session:
            return None, "REGIME_BENCHMARK_SESSION_BAR_MISSING", 0
        snapshot = compute_regime_snapshot(
            session_date=session,
            feed=feed,
            spy_bars=benchmark_bars,
            breadth_rows=[
                (row.features.symbol, row.features.close, row.features.sma_50)
                for row in rows
                if row.features.session_date == session
            ],
            computed_at=now.astimezone(UTC)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
        )
        self.regime_repository.write(snapshot)
        if self.post_ingestion is None:
            return snapshot, None, 0
        latest = self.calendar.latest_completed_session(
            now, delay=self.post_close_delay
        )
        if latest is None or latest.session_date != session_date:
            return snapshot, "MARKET_SCAN_SESSION_NOT_LATEST", 0
        return snapshot, None, self.post_ingestion(session, snapshot)

    def _snapshot(
        self, feed: str, symbol: str, bars: Sequence[DailyBar]
    ) -> MarketInputSnapshot:
        return MarketInputSnapshot(
            snapshot_hash=snapshot_key(
                provider=self.provider,
                feed=feed,
                adjustment=self.adjustment,
                symbol=symbol,
                bars=bars,
            ),
            provider=self.provider,
            feed=feed,
            adjustment=self.adjustment,
            symbol=symbol,
            bars=tuple(bars),
        )

    def _completed_session(
        self, requested: object, now: datetime
    ) -> tuple[date | None, str | None]:
        """Resolve the target session; explicit dates pass the same gate."""

        if requested is None:
            session = self.calendar.latest_completed_session(
                now, delay=self.post_close_delay
            )
            if session is None:
                return None, "NO_COMPLETED_SESSION"
            return session.session_date, None
        try:
            requested_date = date.fromisoformat(str(requested))
        except ValueError as error:
            raise DataIngestionError("DATA_INGESTION_SESSION_DATE_INVALID") from error
        sessions = self.calendar.sessions_between(requested_date, requested_date)
        if not sessions:
            return None, "MARKET_CLOSED"
        if not _completed(sessions[-1], now, self.post_close_delay):
            return None, "SESSION_NOT_COMPLETED"
        return requested_date, None


class MarketDataQueueClient(Protocol):
    def xlen(self, name: str) -> int: ...

    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> Any: ...


class MarketDataIngestionScheduler:
    """Enqueue one data_ingestion job for every recent session lacking rows."""

    def __init__(
        self,
        *,
        queue_client: MarketDataQueueClient,
        calendar: MarketCalendar,
        repository: MarketFeatureRepository,
        platform_account_id: str,
        universe_id: str,
        post_close_delay: timedelta = timedelta(minutes=30),
        catch_up_sessions: int = DEFAULT_CATCH_UP_SESSIONS,
        stream_maxlen: int = 10_000,
        queue_backpressure_limit: int | None = 8_000,
    ) -> None:
        if not platform_account_id:
            raise ValueError("MARKET_DATA_PLATFORM_ACCOUNT_REQUIRED")
        if catch_up_sessions <= 0:
            raise ValueError("MARKET_DATA_CATCH_UP_SESSIONS_INVALID")
        resolve_universe(universe_id)
        self.queue_client = queue_client
        self.calendar = calendar
        self.repository = repository
        self.platform_account_id = platform_account_id
        self.universe_id = universe_id
        self.post_close_delay = post_close_delay
        self.catch_up_sessions = catch_up_sessions
        self.stream_maxlen = stream_maxlen
        self.queue_backpressure_limit = queue_backpressure_limit

    def enqueue_due_sessions(self, now: datetime | None = None) -> int:
        """Publish jobs for unprocessed completed sessions, oldest first."""

        now = now or datetime.now(UTC)
        local_today = now.astimezone(MARKET_TIMEZONE).date()
        completed = [
            session.session_date
            for session in self.calendar.sessions_between(
                local_today - timedelta(days=self.catch_up_sessions * 2 + 14),
                local_today,
            )
            if _completed(session, now, self.post_close_delay)
        ][-self.catch_up_sessions :]
        if not completed:
            return 0
        processed = self.repository.sessions_with_rows(completed)
        queue_name = stream_queue_name(DATA_INGESTION_QUEUE)
        enqueued = 0
        for session_date in completed:
            if session_date in processed:
                continue
            if (
                self.queue_backpressure_limit is not None
                and self.queue_client.xlen(queue_name) >= self.queue_backpressure_limit
            ):
                logger.warning(
                    "market data scheduler backpressure queue=%s limit=%s",
                    queue_name,
                    self.queue_backpressure_limit,
                )
                break
            job = build_data_ingestion_job(
                platform_account_id=self.platform_account_id,
                universe_id=self.universe_id,
                session_date=session_date,
            )
            published = self.queue_client.eval(
                PUBLISH_ONCE_SCRIPT,
                2,
                queue_name,
                f"stakes:market-data:enqueued:{job['request_key']}",
                str(self.stream_maxlen),
                str(job["job_id"]),
                json.dumps(job, sort_keys=True),
                str(SCHEDULER_MARKER_TTL_SECONDS),
            )
            if int(published or 0) == 1:
                enqueued += 1
                logger.info(
                    "enqueued market data ingestion session=%s universe=%s",
                    session_date.isoformat(),
                    self.universe_id,
                )
        return enqueued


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


def _completed(session: MarketSession, now: datetime, delay: timedelta) -> bool:
    return session.close_at + delay <= now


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


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _summary(
    *,
    status: str,
    reason_code: str | None,
    universe_id: str | None,
    symbols: Sequence[str],
    feed: str,
    session_date: str | None = None,
    rows_written: int = 0,
    snapshots: int = 0,
    incomplete: Mapping[str, str] | None = None,
    skipped: Mapping[str, str] | None = None,
    benchmark_status: str | None = None,
    benchmark_reason: str | None = None,
    request_fingerprint: str | None = None,
    provider_request_ids: Sequence[str] = (),
    source: str | None = None,
    regime: Mapping[str, object] | None = None,
    regime_reason: str | None = None,
    market_scans_enqueued: int = 0,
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
        "snapshots_referenced": snapshots,
        "incomplete_symbols": dict(incomplete or {}),
        "skipped_symbols": dict(skipped or {}),
        "benchmark_status": benchmark_status,
        "benchmark_reason": benchmark_reason,
        "request_fingerprint": request_fingerprint,
        "provider_request_ids": list(provider_request_ids),
        "source": source,
        "regime": dict(regime) if regime is not None else None,
        "regime_reason": regime_reason,
        "market_scans_enqueued": market_scans_enqueued,
    }
