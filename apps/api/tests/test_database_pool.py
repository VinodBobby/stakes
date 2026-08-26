import unittest

from stakes_runtime.config import EnvReader
from stakes_runtime.database import (
    DatabasePoolSettings,
    PostgresConnectionPool,
    read_database_pool_settings,
)
from stakes_runtime.errors import StakesError


class _Connection:
    def __init__(self, options: dict[str, object]) -> None:
        self.options = options
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closes += 1


class DatabasePoolTests(unittest.TestCase):
    def test_pool_reuses_connections_and_applies_timeouts(self) -> None:
        connections: list[_Connection] = []

        def connect(_database_url: str, **options: object) -> _Connection:
            connection = _Connection(options)
            connections.append(connection)
            return connection

        pool = PostgresConnectionPool(
            "postgresql://db/stakes",
            DatabasePoolSettings(min_size=1, max_size=1),
            connect_factory=connect,
        )
        pool.open()

        with pool.connection() as connection:
            self.assertIs(connection, connections[0])
        with pool.connection() as connection:
            self.assertIs(connection, connections[0])

        self.assertEqual(connections[0].commits, 2)
        self.assertEqual(connections[0].rollbacks, 0)
        self.assertIn("statement_timeout=5000", str(connections[0].options["options"]))
        self.assertIn(
            "idle_in_transaction_session_timeout=10000",
            str(connections[0].options["options"]),
        )
        pool.close()
        self.assertEqual(connections[0].closes, 1)
        self.assertEqual(pool.size, 0)

    def test_exception_rolls_back_and_connection_can_be_reused(self) -> None:
        connection = _Connection({})
        pool = PostgresConnectionPool(
            "postgresql://db/stakes",
            DatabasePoolSettings(min_size=1, max_size=1),
            connect_factory=lambda _database_url, **_: connection,
        )
        pool.open()

        with self.assertRaisesRegex(ValueError, "failed write"):
            with pool.transaction():
                raise ValueError("failed write")
        with pool.connection():
            pass

        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(connection.commits, 1)

    def test_acquire_timeout_prevents_connection_exhaustion(self) -> None:
        connection = _Connection({})
        pool = PostgresConnectionPool(
            "postgresql://db/stakes",
            DatabasePoolSettings(
                min_size=1,
                max_size=1,
                acquire_timeout_seconds=0.01,
            ),
            connect_factory=lambda _database_url, **_: connection,
        )
        pool.open()

        with pool.connection():
            with self.assertRaises(TimeoutError):
                with pool.connection():
                    pass

    def test_invalid_pool_size_is_reported_as_configuration_error(self) -> None:
        with self.assertRaises(StakesError) as context:
            read_database_pool_settings(
                EnvReader(
                    {
                        "DATABASE_POOL_MIN_SIZE": "3",
                        "DATABASE_POOL_MAX_SIZE": "2",
                    }
                )
            )

        self.assertEqual(context.exception.error_code, "CONFIGURATION_VALUE_INVALID")
        self.assertEqual(context.exception.details["field"], "DATABASE_POOL")


if __name__ == "__main__":
    unittest.main()
