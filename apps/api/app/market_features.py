"""Read stored daily market features and their input snapshots for the API."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row
from stakes_market_signals.sessions import MARKET_TIMEZONE, static_session_rows
from stakes_market_signals.trade_call import (
    COHORT_FEATURE_ROWS_SQL,
    INPUT_SNAPSHOTS_SQL,
    LATEST_FEATURE_ROW_SQL,
    LatestQuote,
    SessionClock,
    StoredFeatureRow,
    StoredSnapshot,
    feature_row_from_mapping,
    latest_quote_url,
    parse_latest_quote,
    session_clock,
    snapshot_from_mapping,
)
from stakes_market_signals.universes import (
    PLATFORM_DEFAULT_UNIVERSE_ID,
    resolve_universe,
)
from stakes_runtime.config import EnvReader, read_broker_settings
from stakes_runtime.database import PostgresConnectionPool

from app.alpaca import (
    alpaca_base_url,
    is_allowed_alpaca_market_data_url,
    load_alpaca_settings,
)
from app.config import settings

INGESTION_DELAY_ENV = "STAKES_MARKET_DATA_INGESTION_DELAY_MINUTES"


class MarketFeatureReader(Protocol):
    def latest_feature_row(self, symbol: str) -> StoredFeatureRow | None: ...

    def snapshots(
        self, snapshot_hashes: Sequence[str]
    ) -> dict[str, StoredSnapshot]: ...

    def cohort_feature_rows(
        self,
        session_date: str,
        feed: str,
        symbols: Sequence[str],
        *,
        provider: str,
        adjustment: str,
    ) -> list[StoredFeatureRow]: ...


class MemoryMarketFeatureReader:
    def __init__(
        self,
        rows: Mapping[str, StoredFeatureRow] | None = None,
        snapshots: Mapping[str, StoredSnapshot] | None = None,
    ) -> None:
        self.rows = dict(rows or {})
        self.stored_snapshots = dict(snapshots or {})

    def latest_feature_row(self, symbol: str) -> StoredFeatureRow | None:
        return self.rows.get(symbol)

    def snapshots(self, snapshot_hashes: Sequence[str]) -> dict[str, StoredSnapshot]:
        return {
            key: self.stored_snapshots[key]
            for key in snapshot_hashes
            if key in self.stored_snapshots
        }

    def cohort_feature_rows(
        self,
        session_date: str,
        feed: str,
        symbols: Sequence[str],
        *,
        provider: str,
        adjustment: str,
    ) -> list[StoredFeatureRow]:
        wanted = set(symbols)
        return [
            row
            for symbol, row in sorted(self.rows.items())
            if symbol in wanted
            and row.session_date == session_date
            and row.feed == feed
            and row.provider == provider
            and row.adjustment == adjustment
            and row.data_status == "fresh"
        ]


class PostgresMarketFeatureReader:
    """Shared (null ``platform_account_id``) feature rows, newest session first."""

    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def latest_feature_row(self, symbol: str) -> StoredFeatureRow | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(LATEST_FEATURE_ROW_SQL, (symbol,))
                row = cursor.fetchone()
        return feature_row_from_mapping(row) if row is not None else None

    def snapshots(self, snapshot_hashes: Sequence[str]) -> dict[str, StoredSnapshot]:
        if not snapshot_hashes:
            return {}
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(INPUT_SNAPSHOTS_SQL, (list(snapshot_hashes),))
                rows = cursor.fetchall()
        return {
            snapshot.snapshot_hash: snapshot
            for snapshot in (snapshot_from_mapping(row) for row in rows)
        }

    def cohort_feature_rows(
        self,
        session_date: str,
        feed: str,
        symbols: Sequence[str],
        *,
        provider: str,
        adjustment: str,
    ) -> list[StoredFeatureRow]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    COHORT_FEATURE_ROWS_SQL,
                    (session_date, feed, provider, adjustment, list(symbols)),
                )
                rows = cursor.fetchall()
        return [feature_row_from_mapping(row) for row in rows]

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_postgres_reader: PostgresMarketFeatureReader | None = None


def default_market_feature_reader() -> MarketFeatureReader:
    global _postgres_reader
    if _postgres_reader is None:
        from app.database import database_pool

        _postgres_reader = PostgresMarketFeatureReader(
            settings.database_url, pool=database_pool
        )
    return _postgres_reader


def load_feature_inputs(
    reader: MarketFeatureReader,
    symbol: str,
) -> tuple[StoredFeatureRow | None, dict[str, StoredSnapshot]]:
    row = reader.latest_feature_row(symbol)
    if row is None:
        return None, {}
    hashes = [row.bars_snapshot_hash]
    if row.benchmark_snapshot_hash:
        hashes.append(row.benchmark_snapshot_hash)
    return row, reader.snapshots(hashes)


class AlpacaTradeCallQuoteGateway:
    """Latest quote on the configured feed, keeping Alpaca's request ID."""

    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        broker = read_broker_settings(EnvReader())
        settings_credentials = load_alpaca_settings(broker).market_data
        credentials = replace(
            settings_credentials,
            api_url=alpaca_base_url(settings_credentials.api_url),
        )
        if not is_allowed_alpaca_market_data_url(credentials.api_url):
            raise ValueError("ALPACA_MARKET_DATA_ENDPOINT_INVALID")
        if not credentials.is_configured():
            raise ValueError("ALPACA_MARKET_DATA_CREDENTIALS_REQUIRED")
        feed = broker.alpaca_market_data_feed.value
        request = Request(
            latest_quote_url(credentials.api_url, symbol, feed),
            headers=credentials.auth_headers(),
            method="GET",
        )
        try:
            with urlopen(request, timeout=credentials.request_timeout_seconds) as reply:
                request_id = reply.headers.get("X-Request-ID")
                payload = json.load(reply)
        except json.JSONDecodeError as error:
            raise ValueError("ALPACA_QUOTE_RESPONSE_INVALID") from error
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            raise ValueError("ALPACA_QUOTE_PROVIDER_ERROR") from error
        return parse_latest_quote(
            payload,
            symbol=symbol,
            feed=feed,
            request_id=str(request_id) if request_id else None,
        )


def load_risk_cohort(
    reader: MarketFeatureReader,
    row: StoredFeatureRow,
) -> tuple[StoredFeatureRow, ...]:
    """Platform default universe rows for the row's session and feed."""

    return tuple(
        reader.cohort_feature_rows(
            row.session_date,
            row.feed,
            resolve_universe(PLATFORM_DEFAULT_UNIVERSE_ID),
            provider=row.provider,
            adjustment=row.adjustment,
        )
    )


def trade_call_session_clock(now: datetime) -> SessionClock:
    """Static NYSE rules; the worker prefers the provider calendar."""

    local_today = now.astimezone(MARKET_TIMEZONE).date()
    return session_clock(
        now,
        us_equity_sessions(local_today - timedelta(days=14), local_today),
        delay=timedelta(minutes=_ingestion_delay_minutes()),
    )


def us_equity_sessions(start: date, end: date) -> list[tuple[date, datetime, datetime]]:
    return static_session_rows(start, end)


def _ingestion_delay_minutes() -> int:
    try:
        value = int(os.getenv(INGESTION_DELAY_ENV, "30"))
    except ValueError:
        return 30
    return value if value > 0 else 30
