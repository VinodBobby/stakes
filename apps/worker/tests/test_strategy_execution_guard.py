import hashlib
import json
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.jobs import WorkerJobEnvelope
from app.strategy_execution_guard import (
    PostgresStrategyExecutionGuard,
    StrategyExecutionBlockedError,
    _ensure_current_release_evidence,
    _expiry_idempotency_key,
    _persist_worker_expiry,
)

_LIVE_SCOPE = {
    "account_ids": ["cfa-live-1"],
    "strategy_ids": ["strat-aapl-cash-v1"],
}
_LIVE_CHECKS: list[dict[str, object]] = [
    {
        "id": check_id,
        "label": check_id,
        "owner": "fixture",
        "required_for": ["pilot", "production"],
        "decision": "pass",
        "message": "Fixture check passed.",
        "evidence": (
            ["Reconciliation: reconciled ()."]
            if check_id == "execution_controls"
            else []
        ),
        "reason_codes": [],
    }
    for check_id in (
        "provider_capability",
        "account_portfolio_truth",
        "strategy_evidence",
        "risk_limits",
        "execution_controls",
        "monitoring_incident_response",
        "rollback_kill_switch",
        "operator_ownership",
    )
]
_LIVE_RELEASE_FINGERPRINT = hashlib.sha256(
    json.dumps(
        {"scope": _LIVE_SCOPE, "checks": _LIVE_CHECKS},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
).hexdigest()


def _live_enrollment_row() -> tuple[object, ...]:
    return (
        "enrollment-live-1",
        "active",
        ["cfa-live-1"],
        ["strat-aapl-cash-v1"],
        datetime.now(UTC) + timedelta(hours=1),
        5_000,
        8,
        20,
        [
            {
                "connected_financial_account_id": "cfa-live-1",
                "max_capital_usd": 5_000,
                "max_strategy_allocation_pct": 8,
                "max_drawdown_pct": 20,
            }
        ],
        {
            "platform_account_id": "platform-account-id",
            "generated_at": datetime.now(UTC).isoformat(),
            "status": "ready",
            "scope": _LIVE_SCOPE,
            "checks": _LIVE_CHECKS,
            "approval": {
                "status": "approved",
                "approved_at": datetime.now(UTC).isoformat(),
                "audit_event_id": "audit-release-1",
                "evidence_fingerprint": _LIVE_RELEASE_FINGERPRINT,
            },
            "warnings": [],
        },
        _LIVE_RELEASE_FINGERPRINT,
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
                        "provider_environment": "paper",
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
            _guard("postgres://test").ensure_allowed(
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
                        "provider_environment": "paper",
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
                _guard("postgres://test").ensure_allowed(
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
                "EXECUTION_POLICY_INPUT_MISSING",
            ):
                _guard("postgres://test").ensure_allowed(
                    _envelope()
                )

        self.assertEqual(len(connection.cursor_instance.queries), 4)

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
                "EXECUTION_POLICY_INPUT_MISSING",
            ):
                _guard("postgres://test").ensure_allowed(
                    _envelope()
                )

        self.assertEqual(len(connection.cursor_instance.queries), 4)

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
                        "provider_environment": "paper",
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
                _guard("postgres://test").ensure_allowed(
                    _envelope()
                )

    def test_blocks_paper_deployment_with_non_paper_snapshot(self) -> None:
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
                        "provider_environment": "live_read_only",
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
                "EXECUTION_POLICY_INPUT_MISSING",
            ):
                _guard("postgres://test").ensure_allowed(
                    _envelope()
                )

    def test_blocks_when_aggregate_portfolio_allocation_exceeds_hard_cap(self) -> None:
        selected_snapshot = {
            "connected_financial_account_id": "cfa-paper-lab",
            "freshness_status": "fresh",
            "reconciliation_status": "reconciled",
            "sync_status": "succeeded",
            "provider_environment": "paper",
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
            "provider_environment": "paper",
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
                _guard("postgres://test").ensure_allowed(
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
                        "provider_environment": "paper",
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
                _guard("postgres://test").ensure_allowed(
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
                "EXECUTION_POLICY_INPUT_MISSING",
            ):
                _guard("postgres://test").ensure_allowed(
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
                _guard("postgres://test").ensure_allowed(
                    _envelope()
                )

        self.assertEqual(len(connection.cursor_instance.queries), 1)

    def test_context_blocks_include_shared_policy_evidence(self) -> None:
        envelope = _envelope()
        envelope.payload["kill_switch"] = "armed"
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
            with self.assertRaises(StrategyExecutionBlockedError) as context:
                _guard("postgres://test").ensure_allowed(envelope)

        error = context.exception
        self.assertIsNotNone(error.policy_decision)
        assert error.policy_decision is not None
        self.assertEqual(
            error.policy_decision.reason_code,
            "AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE",
        )
        self.assertEqual(
            error.policy_decision.evaluated_inputs["audit_context"][
                "context_failure"
            ],
            "AUTOMATION_DEPLOYMENT_NOT_EXECUTABLE",
        )
        self.assertEqual(
            error.policy_decision.audit_evidence[0]["check"],
            "preconditions",
        )
        self.assertEqual(
            error.policy_decision.evaluated_inputs["kill_switch"],
            "armed",
        )

    def test_live_pilot_is_validated_then_fails_closed(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "live",
                    "active",
                    "cfa-live-1",
                    {"allocation": "$4,000"},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                _live_enrollment_row(),
                (
                    {
                        "kind": "live_executable",
                        "status": "active",
                        "provider": "Alpaca",
                        "capabilities": ["order_submit"],
                    },
                    "fresh",
                    "reconciled",
                    "synced",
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
                (
                    {
                        "outcome": "succeeded",
                        "evidence_fingerprint": _LIVE_RELEASE_FINGERPRINT,
                        "occurred_at": (
                            datetime.now(UTC) - timedelta(hours=1)
                        ).isoformat(),
                    },
                ),
                (datetime.now(UTC) - timedelta(hours=2),),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "LIVE_EXECUTION_DISABLED",
            ):
                _guard("postgres://test").ensure_allowed(
                    _live_envelope()
                )

    def test_live_pilot_requires_active_enrollment(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "live",
                    "active",
                    "cfa-live-1",
                    {"allocation": "$4,000"},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                None,
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "PILOT_ENROLLMENT_REQUIRED",
            ):
                _guard("postgres://test").ensure_allowed(
                    _live_envelope()
                )

    def test_live_pilot_blocks_durable_reconciliation_state(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "live",
                    "active",
                    "cfa-live-1",
                    {"allocation": "$4,000"},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                _live_enrollment_row(),
                (
                    {
                        "kind": "live_executable",
                        "status": "active",
                        "provider": "Alpaca",
                        "capabilities": ["order_submit"],
                    },
                    "fresh",
                    "reconciled",
                    "synced",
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
                (True, False),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            with self.assertRaisesRegex(
                StrategyExecutionBlockedError,
                "PILOT_RECONCILIATION_BLOCKED",
            ):
                _guard("postgres://test").ensure_allowed(
                    _live_envelope()
                )

    def test_live_pilot_requires_current_release_evidence(self) -> None:
        connection = FakeConnection(
            [
                (
                    "strat-aapl-cash-v1",
                    "live",
                    "active",
                    "cfa-live-1",
                    {"allocation": "$4,000"},
                ),
                (
                    1,
                    "approved",
                    "strat-aapl-cash-v1",
                    {"position_size_by_symbol": {"AAPL": 8}},
                ),
                _live_enrollment_row(),
                (
                    {
                        "kind": "live_executable",
                        "status": "active",
                        "provider": "Alpaca",
                        "capabilities": ["order_submit"],
                    },
                    "fresh",
                    "reconciled",
                    "synced",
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
                (
                    {
                        "outcome": "succeeded",
                        "evidence_fingerprint": "stale-fingerprint",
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
                "PILOT_RELEASE_EVIDENCE_STALE",
            ):
                _guard("postgres://test").ensure_allowed(
                    _live_envelope()
                )

    def test_worker_rejects_release_evidence_when_source_version_is_newer(self) -> None:
        approval_time = datetime.now(UTC) - timedelta(hours=1)
        cursor = FakeCursor([(datetime.now(UTC),)])

        with self.assertRaisesRegex(
            StrategyExecutionBlockedError,
            "PILOT_RELEASE_EVIDENCE_STALE",
        ):
            _ensure_current_release_evidence(
                cursor,
                "platform-account-id",
                {"occurred_at": approval_time.isoformat()},
                None,
            )

    def test_worker_uses_api_canonical_expiry_idempotency_key(self) -> None:
        expires_at = datetime(2026, 8, 22, 12, 34, 56, 123456, tzinfo=UTC)

        self.assertEqual(
            _expiry_idempotency_key(expires_at),
            "expiry:2026-08-22T12:34:56.123456Z",
        )

    def test_worker_expiry_persists_transition_before_audit(self) -> None:
        connection = FakeConnection(
            [
                None,
                ("active",),
                ({"audit_event_id": "aud-expiry-1"}, False),
                ("enrollment-live-1",),
            ]
        )

        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=connection,
        ):
            _persist_worker_expiry(
                "postgres://test",
                "platform-account-id",
                "enrollment-live-1",
                datetime.now(UTC) - timedelta(seconds=1),
                "release-fingerprint",
            )

        queries = [query for query, _params in connection.cursor_instance.queries]
        self.assertTrue(
            any(
                "insert into pilot_enrollment_transitions" in query
                for query in queries
            )
        )
        self.assertTrue(any("insert into audit_events" in query for query in queries))

    def test_worker_expiry_replays_pending_audit(self) -> None:
        transition = {"audit_event_id": "aud-expiry-replay-1"}
        expires_at = datetime.now(UTC) - timedelta(seconds=1)
        first_connection = FakeConnection(
            [None, ("active",), (transition, False), ("enrollment-live-1",)]
        )
        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            side_effect=[first_connection, RuntimeError("audit unavailable")],
        ):
            with self.assertRaisesRegex(RuntimeError, "audit unavailable"):
                _persist_worker_expiry(
                    "postgres://test",
                    "platform-account-id",
                    "enrollment-live-1",
                    expires_at,
                    "release-fingerprint",
                )

        retry_connection = FakeConnection([(transition, False)])
        with patch(
            "app.strategy_execution_guard.psycopg.connect",
            return_value=retry_connection,
        ):
            _persist_worker_expiry(
                "postgres://test",
                "platform-account-id",
                "enrollment-live-1",
                expires_at,
                "release-fingerprint",
            )

        queries = [query for query, _params in retry_connection.cursor_instance.queries]
        self.assertTrue(any("insert into audit_events" in query for query in queries))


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
            "mode": "automatic",
        },
    )


def _live_envelope() -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id="job-live-1",
        job_name="paper_execution",
        queue_name="stakes:paper_execution",
        platform_account_id="platform-account-id",
        requested_by_user_id="user-id",
        trace_id="trace-id",
        request_key="request-key-live",
        payload={
            "automation_deployment_id": "dep-live-1",
            "strategy_version_id": "strat-aapl-cash-v1",
            "strategy_policy_version": 1,
            "environment": "live",
            "caps": {
                "max_notional_per_order": 4_000,
                "max_daily_notional": 4_000,
            },
        },
    )


class StaticKillSwitchReader:
    def read_state(self, _platform_account_id: str) -> str:
        return "inactive"


def _guard(database_url: str) -> PostgresStrategyExecutionGuard:
    return PostgresStrategyExecutionGuard(
        database_url,
        kill_switch_reader=StaticKillSwitchReader(),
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

    def commit(self) -> None:
        return None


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
        if (
            "select snapshot_payload" in query
            and self.latest_snapshot is not None
            and not self.rows
        ):
            return (self.latest_snapshot,)
        row = self.rows.pop(0) if self.rows else None
        if row and isinstance(row[0], dict) and "holdings" in row[0]:
            self.latest_snapshot = row[0]
            row[0].setdefault(
                "broker_capabilities",
                ["order_submit", "paper_trading"],
            )
        return row
