"""Read stored daily market features and their input snapshots for the API."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from stakes_market_signals.trade_call import (
    INPUT_SNAPSHOTS_SQL,
    LATEST_FEATURE_ROW_SQL,
    SessionClock,
    StoredFeatureRow,
    StoredSnapshot,
    feature_row_from_mapping,
    session_clock,
    snapshot_from_mapping,
)
from stakes_runtime.database import PostgresConnectionPool

from app.config import settings

MARKET_TIMEZONE = ZoneInfo("America/New_York")
REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
INGESTION_DELAY_ENV = "STAKES_MARKET_DATA_INGESTION_DELAY_MINUTES"


class MarketFeatureReader(Protocol):
    def latest_feature_row(self, symbol: str) -> StoredFeatureRow | None: ...

    def snapshots(
        self, snapshot_hashes: Sequence[str]
    ) -> dict[str, StoredSnapshot]: ...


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


def trade_call_session_clock(now: datetime) -> SessionClock:
    """Static NYSE rules; the worker prefers the provider calendar."""

    local_today = now.astimezone(MARKET_TIMEZONE).date()
    return session_clock(
        now,
        us_equity_sessions(local_today - timedelta(days=14), local_today),
        delay=timedelta(minutes=_ingestion_delay_minutes()),
    )


def us_equity_sessions(start: date, end: date) -> list[tuple[date, datetime, datetime]]:
    holidays = _holidays(start.year - 1, end.year + 1)
    early_closes = _early_closes(start.year, end.year, holidays)
    sessions: list[tuple[date, datetime, datetime]] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5 or day in holidays:
            continue
        close = EARLY_CLOSE if day in early_closes else REGULAR_CLOSE
        sessions.append(
            (
                day,
                datetime.combine(day, REGULAR_OPEN, MARKET_TIMEZONE).astimezone(UTC),
                datetime.combine(day, close, MARKET_TIMEZONE).astimezone(UTC),
            )
        )
    return sessions


def _ingestion_delay_minutes() -> int:
    try:
        value = int(os.getenv(INGESTION_DELAY_ENV, "30"))
    except ValueError:
        return 30
    return value if value > 0 else 30


def _holidays(first_year: int, last_year: int) -> set[date]:
    holidays: set[date] = set()
    for year in range(first_year, last_year + 1):
        new_years_day = date(year, 1, 1)
        # NYSE does not move a Saturday New Year's Day to the prior Friday.
        if new_years_day.weekday() != 5:
            holidays.add(_observed(new_years_day))
        holidays.add(_observed(date(year, 7, 4)))
        holidays.add(_observed(date(year, 12, 25)))
        if year >= 2022:
            holidays.add(_observed(date(year, 6, 19)))
        holidays.update(
            {
                _nth_weekday(year, 1, 0, 3),
                _nth_weekday(year, 2, 0, 3),
                _last_weekday(year, 5, 0),
                _nth_weekday(year, 9, 0, 1),
                _nth_weekday(year, 11, 3, 4),
                _easter_sunday(year) - timedelta(days=2),
            }
        )
    return holidays


def _early_closes(first_year: int, last_year: int, holidays: set[date]) -> set[date]:
    candidates: set[date] = set()
    for year in range(first_year, last_year + 1):
        candidates.add(_nth_weekday(year, 11, 3, 4) + timedelta(days=1))
        candidates.add(date(year, 7, 3))
        candidates.add(date(year, 12, 24))
    return {day for day in candidates if day.weekday() < 5 and day not in holidays}


def _observed(holiday: date) -> date:
    if holiday.weekday() == 5:
        return holiday - timedelta(days=1)
    if holiday.weekday() == 6:
        return holiday + timedelta(days=1)
    return holiday


def _nth_weekday(year: int, month: int, weekday: int, ordinal: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (ordinal - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    first_of_next_month = date(year + (month == 12), month % 12 + 1, 1)
    last = first_of_next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month = (h + weekday_offset - 7 * m + 114) // 31
    day = (h + weekday_offset - 7 * m + 114) % 31 + 1
    return date(year, month, day)
