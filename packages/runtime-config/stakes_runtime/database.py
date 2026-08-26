"""Small synchronous Postgres pool and transaction boundary primitives."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Lock
from time import monotonic, sleep
from typing import Any

import psycopg

from .config import EnvReader
from .errors import ErrorCategory, ErrorDescriptor, StakesError


@dataclass(frozen=True)
class DatabasePoolSettings:
    min_size: int = 1
    max_size: int = 10
    acquire_timeout_seconds: float = 5
    connection_timeout_seconds: float = 2
    connection_retry_attempts: int = 3
    connection_retry_backoff_seconds: float = 0.05
    statement_timeout_ms: int = 5_000
    idle_in_transaction_timeout_ms: int = 10_000
    transaction_timeout_seconds: float = 30

    def __post_init__(self) -> None:
        if self.min_size <= 0 or self.max_size < self.min_size:
            raise ValueError("database pool size is invalid")
        if self.acquire_timeout_seconds <= 0 or self.connection_timeout_seconds <= 0:
            raise ValueError("database pool timeouts must be positive")
        if (
            self.connection_retry_attempts <= 0
            or self.connection_retry_backoff_seconds < 0
        ):
            raise ValueError("database connection retry settings are invalid")
        if (
            self.statement_timeout_ms <= 0
            or self.idle_in_transaction_timeout_ms <= 0
            or self.transaction_timeout_seconds <= 0
        ):
            raise ValueError("database query timeouts must be positive")


def read_database_pool_settings(env: EnvReader) -> DatabasePoolSettings:
    try:
        return DatabasePoolSettings(
            min_size=env.positive_integer("DATABASE_POOL_MIN_SIZE", 1),
            max_size=env.positive_integer("DATABASE_POOL_MAX_SIZE", 10),
            acquire_timeout_seconds=env.positive_number(
                "DATABASE_POOL_ACQUIRE_TIMEOUT_SECONDS", 5
            ),
            connection_timeout_seconds=env.positive_number(
                "DATABASE_CONNECTION_TIMEOUT_SECONDS", 2
            ),
            connection_retry_attempts=env.positive_integer(
                "DATABASE_CONNECTION_RETRY_ATTEMPTS", 3
            ),
            connection_retry_backoff_seconds=env.nonnegative_number(
                "DATABASE_CONNECTION_RETRY_BACKOFF_SECONDS", 0.05
            ),
            statement_timeout_ms=env.positive_integer(
                "DATABASE_STATEMENT_TIMEOUT_MS", 5_000
            ),
            idle_in_transaction_timeout_ms=env.positive_integer(
                "DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS", 10_000
            ),
            transaction_timeout_seconds=env.positive_number(
                "DATABASE_TRANSACTION_TIMEOUT_SECONDS", 30
            ),
        )
    except ValueError as error:
        raise StakesError(
            ErrorDescriptor(
                code="CONFIGURATION_VALUE_INVALID",
                category=ErrorCategory.CONFIGURATION,
                message="Database pool settings are invalid.",
                http_status=503,
            ),
            details={"field": "DATABASE_POOL"},
        ) from error


class DatabasePoolClosedError(RuntimeError):
    """Raised when a connection is requested after pool shutdown."""


class PostgresConnectionPool:
    """A bounded pool with one transaction boundary per checked-out connection."""

    def __init__(
        self,
        database_url: str,
        settings: DatabasePoolSettings | None = None,
        *,
        connect_factory: Callable[..., Any] = psycopg.connect,
    ) -> None:
        self.database_url = database_url
        self.settings = settings or DatabasePoolSettings()
        self._connect_factory = connect_factory
        self._available: Queue[Any] = Queue(maxsize=self.settings.max_size)
        self._lock = Lock()
        self._size = 0
        self._opened = False
        self._closed = False

    @property
    def size(self) -> int:
        with self._lock:
            return self._size

    @property
    def opened(self) -> bool:
        with self._lock:
            return self._opened and not self._closed

    def open(self) -> None:
        with self._lock:
            if self._closed:
                raise DatabasePoolClosedError("database pool is closed")
            if self._opened:
                return
            self._opened = True
            try:
                for _ in range(self.settings.min_size):
                    self._available.put_nowait(self._new_connection())
                    self._size += 1
            except BaseException:
                self._closed = True
                self._opened = False
                self._close_available_locked()
                raise

    @contextmanager
    def connection(self) -> Iterator[Any]:
        connection = self._acquire()
        discard = False
        started_at = monotonic()
        try:
            yield connection
        except BaseException:
            discard = not self._rollback(connection)
            raise
        else:
            try:
                if monotonic() - started_at > self.settings.transaction_timeout_seconds:
                    discard = True
                    self._rollback(connection)
                    raise TimeoutError("database transaction exceeded its timeout")
                connection.commit()
            except BaseException:
                self._rollback(connection)
                discard = True
                raise
        finally:
            if discard or not self._return(connection):
                self._discard(connection)

    transaction = connection

    def unit_of_work(self) -> DatabaseUnitOfWork:
        return DatabaseUnitOfWork(self)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._opened = False
            self._close_available_locked()

    def _new_connection(self) -> Any:
        options = (
            f"-c statement_timeout={self.settings.statement_timeout_ms} "
            "-c "
            f"idle_in_transaction_session_timeout={self.settings.idle_in_transaction_timeout_ms}"
        )
        for attempt in range(self.settings.connection_retry_attempts):
            try:
                return self._connect_factory(
                    self.database_url,
                    connect_timeout=self.settings.connection_timeout_seconds,
                    options=options,
                )
            except Exception:
                if attempt + 1 == self.settings.connection_retry_attempts:
                    raise
                sleep(self.settings.connection_retry_backoff_seconds * (attempt + 1))
        raise RuntimeError("database connection retry loop exhausted")

    def _acquire(self) -> Any:
        with self._lock:
            if not self._opened or self._closed:
                raise DatabasePoolClosedError("database pool is not open")
            try:
                return self._available.get_nowait()
            except Empty:
                if self._size < self.settings.max_size:
                    self._size += 1
                    try:
                        return self._new_connection()
                    except BaseException:
                        self._size -= 1
                        raise
        try:
            return self._available.get(timeout=self.settings.acquire_timeout_seconds)
        except Empty as error:
            raise TimeoutError("timed out waiting for a database connection") from error

    def _return(self, connection: Any) -> bool:
        with self._lock:
            if self._closed:
                return False
            self._available.put_nowait(connection)
            return True

    def _discard(self, connection: Any) -> None:
        try:
            connection.close()
        finally:
            with self._lock:
                self._size = max(0, self._size - 1)

    @staticmethod
    def _rollback(connection: Any) -> bool:
        try:
            connection.rollback()
            return True
        except Exception:
            connection.close()
            return False

    def _close_available_locked(self) -> None:
        while True:
            try:
                self._available.get_nowait().close()
                self._size = max(0, self._size - 1)
            except Empty:
                return


class DatabaseUnitOfWork:
    """Explicit transaction wrapper for multi-write service operations."""

    def __init__(self, pool: PostgresConnectionPool) -> None:
        self._pool = pool
        self._connection_context: Any = None
        self.connection: Any = None

    def __enter__(self) -> DatabaseUnitOfWork:
        self._connection_context = self._pool.connection()
        self.connection = self._connection_context.__enter__()
        return self

    def __exit__(self, exception_type: Any, exception: Any, traceback: Any) -> None:
        self._connection_context.__exit__(exception_type, exception, traceback)
        self.connection = None
        self._connection_context = None

    def cursor(self) -> Any:
        if self.connection is None:
            raise RuntimeError("unit of work is not active")
        return self.connection.cursor()
