"""Worker-owned Postgres pool lifecycle."""

from stakes_runtime.database import PostgresConnectionPool

from app.config import settings

database_pool = PostgresConnectionPool(settings.database_url, settings.database_pool)


def open_database_pool() -> None:
    if not settings.demo_mode:
        database_pool.open()


def close_database_pool() -> None:
    database_pool.close()
