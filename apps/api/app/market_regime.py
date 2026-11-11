"""Read the stored market regime for a session."""

from __future__ import annotations

from datetime import date

import psycopg
from psycopg.rows import dict_row
from stakes_market_signals.regime import (
    REGIME_SNAPSHOT_SQL,
    RegimeSnapshot,
    regime_snapshot_from_mapping,
)
from stakes_runtime.database import PostgresConnectionPool

from app.config import settings


class PostgresRegimeReader:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def __call__(self, session_date: str) -> RegimeSnapshot | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(REGIME_SNAPSHOT_SQL, (date.fromisoformat(session_date),))
                row = cursor.fetchone()
        return regime_snapshot_from_mapping(row) if row is not None else None

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_postgres_reader: PostgresRegimeReader | None = None


def default_regime_reader() -> PostgresRegimeReader:
    global _postgres_reader
    if _postgres_reader is None:
        from app.database import database_pool

        _postgres_reader = PostgresRegimeReader(
            settings.database_url, pool=database_pool
        )
    return _postgres_reader
