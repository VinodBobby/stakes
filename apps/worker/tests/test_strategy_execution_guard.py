import unittest
from unittest.mock import patch

from app.jobs import WorkerJobEnvelope
from app.strategy_execution_guard import (
    PostgresStrategyExecutionGuard,
    StrategyExecutionBlockedError,
)


class StrategyExecutionGuardTests(unittest.TestCase):
    def test_allows_current_active_paper_deployment_and_policy(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 10,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
                (
                    {
                        "freshness_status": "fresh",
                        "reconciliation_status": "reconciled",
                        "sync_status": "succeeded",
                        "total_equity": 100_000,
                        "holdings": [
                            {
                                "symbol": "AAPL",
                                "quantity": 100,
                                "average_entry_price": 100,
                                "market_value": 8_000,
                            }
                        ],
                    },
                ),
                (False, False),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                _envelope()
            )

        self.assertEqual(len(connection.cursor_instance.queries), 6)

    def test_blocks_when_paper_order_recovery_is_unresolved(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 10,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
                (
                    {
                        "freshness_status": "fresh",
                        "reconciliation_status": "reconciled",
                        "sync_status": "succeeded",
                        "total_equity": 100_000,
                        "holdings": [
                            {
                                "symbol": "AAPL",
                                "quantity": 100,
                                "average_entry_price": 100,
                                "market_value": 8_000,
                            }
                        ],
                    },
                ),
                (False, False, False, False, True),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "PAPER_ORDER_RECOVERY_UNRESOLVED",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

    def test_blocks_when_current_risk_policy_tightens(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 5,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "RISK_POLICY_LIMIT_EXCEEDED",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

        self.assertEqual(len(connection.cursor_instance.queries), 3)

    def test_hard_caps_strategy_allocation_at_ten_percent(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 11}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 25,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "RISK_POLICY_LIMIT_EXCEEDED",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

        self.assertEqual(len(connection.cursor_instance.queries), 3)

    def test_blocks_when_live_portfolio_allocation_exceeds_hard_cap(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 10,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
                (
                    {
                        "freshness_status": "fresh",
                        "reconciliation_status": "reconciled",
                        "sync_status": "succeeded",
                        "total_equity": 100_000,
                        "holdings": [
                            {
                                "symbol": "AAPL",
                                "quantity": 100,
                                "average_entry_price": 100,
                                "market_value": 11_000,
                            }
                        ],
                    },
                ),
                (False, False),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "RISK_POLICY_LIMIT_EXCEEDED",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

    def test_blocks_when_aggregate_portfolio_allocation_exceeds_hard_cap(self) -> None:
        selected_snapshot = {
            "connected_financial_account_id": "cfa-paper-lab",
            "freshness_status": "fresh",
            "reconciliation_status": "reconciled",
            "sync_status": "succeeded",
            "total_equity": 100_000,
            "holdings": [
                {
                    "symbol": "AAPL",
                    "quantity": 100,
                    "average_entry_price": 100,
                    "market_value": 8_000,
                }
            ],
        }
        other_snapshot = {
            "connected_financial_account_id": "cfa-etf-paper",
            "freshness_status": "fresh",
            "reconciliation_status": "reconciled",
            "sync_status": "succeeded",
            "total_equity": 100_000,
            "holdings": [
                {
                    "symbol": "AAPL",
                    "quantity": 150,
                    "average_entry_price": 100,
                    "market_value": 15_000,
                }
            ],
        }
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 10,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
                (selected_snapshot,),
                ([selected_snapshot, other_snapshot],),
                (False, False, False, False),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "RISK_POLICY_LIMIT_EXCEEDED",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

    def test_blocks_when_strategy_drawdown_exceeds_limit(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 31},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 10,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
                (
                    {
                        "freshness_status": "fresh",
                        "reconciliation_status": "reconciled",
                        "sync_status": "succeeded",
                        "total_equity": 100_000,
                        "holdings": [
                            {
                                "symbol": "AAPL",
                                "quantity": 100,
                                "average_entry_price": 100,
                                "market_value": 6_500,
                            }
                        ],
                    },
                ),
                (False, False),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "RISK_POLICY_LIMIT_EXCEEDED",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

    def test_blocks_when_live_portfolio_context_is_missing(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "active",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                (
                    {
                        "cash_buffer_pct": 5,
                        "max_single_position_pct": 10,
                        "max_strategy_allocation_pct": 25,
                    },
                ),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "PORTFOLIO_RISK_CONTEXT_REQUIRED",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

    def test_blocks_paused_deployment_before_policy_lookup(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "paper",
                    "paused",
                    "cfa-paper-lab",
                    {"strategy_drawdown_pct": 0},
                )
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE",
            ):
                PostgresStrategyExecutionGuard("postgres://test").ensure_allowed(
                    _envelope()
                )

        self.assertEqual(len(connection.cursor_instance.queries), 1)


def _envelope() -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id="job-1",
        job_name="paper_execution",
        queue_name="stakes:paper_execution",
        platform_account_id="platform-account-id",
        requested_by_user_id="user-id",
        trace_id="trace-id",
        request_key="request-key",
        payload={
            "automation_deployment_id": "dep-1",
            "strategy_version_id": "strat-aapl-cash-v1",
            "strategy_policy_version": 1,
        },
    )


class FakeConnection:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.cursor_instance = FakeCursor(rows)

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self) -> "FakeCursor":
        return self.cursor_instance


class FakeCursor:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows
        self.queries: list[tuple[str, object]] = []
        self.latest_snapshot: object | None = None

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object) -> None:
        self.queries.append((query, params))

    def fetchone(self) -> tuple[object, ...] | None:
        query = self.queries[-1][0] if self.queries else ""
        if "jsonb_agg" in query:
            if self.rows and isinstance(self.rows[0][0], list):
                return self.rows.pop(0)
            if self.latest_snapshot is not None:
                return ([self.latest_snapshot],)
            return ([],)
        row = self.rows.pop(0) if self.rows else None
        if row and isinstance(row[0], dict) and "holdings" in row[0]:
            self.latest_snapshot = row[0]
        return row
