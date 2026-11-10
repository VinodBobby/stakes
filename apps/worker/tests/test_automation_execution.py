import unittest
from dataclasses import replace
from unittest.mock import patch

from app.automation.cycles import MemoryAutomationCycleStore
from app.automation.execution import (
    PostgresPaperExecutionEngine,
    _context_blocked_policy_decision,
    _coordinated_result_status,
    _ensure_kill_switch_inactive,
    _order_digest,
    _upsert_paper_order,
    _upsert_paper_order_set,
    evaluate_paper_cycle,
)
from app.jobs import WorkerJobEnvelope, worker_job_failure_details
from app.kill_switch import KillSwitchActiveError
from app.strategy_execution_guard import StrategyExecutionBlockedError
from stakes_execution_policy import ExecutionPolicyContext, evaluate_execution_policy


def _envelope() -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id="job-cycle-1",
        job_name="paper_execution",
        queue_name="stakes:paper_execution",
        platform_account_id="account-1",
        requested_by_user_id="system",
        trace_id="trace-cycle-1",
        request_key="account-1:deployment-1:2026-08-20:automation_tick",
        payload={"environment": "paper"},
    )


def _fresh_snapshot(
    *,
    holdings: list[dict[str, object]],
    cash_balance: float | None = None,
) -> dict[str, object]:
    snapshot: dict[str, object] = {
        "as_of": "2026-08-20T01:00:00Z",
        "freshness_status": "fresh",
        "reconciliation_status": "reconciled",
        "sync_status": "succeeded",
        "total_equity": 100_000,
        "holdings": holdings,
    }
    if cash_balance is not None:
        snapshot["cash_balance"] = cash_balance
    return snapshot


class AutomationExecutionTests(unittest.TestCase):
    def test_worker_kill_switch_check_uses_account_lock_and_fails_closed(self) -> None:
        with self.assertRaisesRegex(KillSwitchActiveError, "KILL_SWITCH_ACTIVE"):
            _ensure_kill_switch_inactive("armed", "account-1")

    def test_worker_rechecks_kill_switch_before_paper_order_insert(self) -> None:
        class ArmingKillSwitchReader:
            def __init__(self) -> None:
                self.armed = False

            def read_state(self, _platform_account_id: str) -> str:
                return "armed" if self.armed else "inactive"

        reader = ArmingKillSwitchReader()

        class LockArmingCursor(_CoordinatedCursor):
            def execute(self, query: str, params: object = None) -> None:
                if "pg_advisory_xact_lock" in query:
                    reader.armed = True
                super().execute(query, params)

        envelope = _envelope()
        envelope.payload["automation_deployment_id"] = "deployment-1"
        policy_context = ExecutionPolicyContext(
            action="worker_execution",
            platform_account_id="account-1",
            kill_switch="inactive",
            lifecycle="active",
            available_capabilities=("order_submit", "paper_trading"),
            required_capabilities=("order_submit", "paper_trading"),
            freshness_status="fresh",
            reconciliation_status="reconciled",
            sync_status="succeeded",
            permission_granted=True,
            environment="paper",
            execution_mode="automatic",
            risk_allowed=True,
        )
        self.assertTrue(evaluate_execution_policy(policy_context).allowed)

        cursor = LockArmingCursor()
        with self.assertRaisesRegex(
            StrategyExecutionBlockedError,
            "KILL_SWITCH_ACTIVE",
        ):
            _upsert_paper_order(
                cursor,
                envelope,
                account_id="account-1",
                strategy_version_id="strategy-v1",
                evaluation={"action": {"notional": 100, "symbol": "AAPL"}},
                caps={
                    "max_notional_per_order": 1_000,
                    "max_daily_notional": 10_000,
                    "max_daily_orders": 5,
                },
                policy_context=policy_context,
                kill_switch_reader=reader,
            )

        self.assertTrue(
            any("pg_advisory_xact_lock" in query for query in cursor.queries)
        )
        self.assertFalse(
            any("insert into paper_orders" in query for query in cursor.queries)
        )

    def test_late_message_does_not_reopen_terminal_cycle(self) -> None:
        store = MemoryAutomationCycleStore()
        store.seed(
            "cycle-1",
            platform_account_id="account-1",
            status="failed",
            attempt=3,
        )
        envelope = _envelope()
        envelope.payload["automation_cycle_id"] = "cycle-1"

        self.assertEqual(store.start(envelope), "terminal")

        self.assertEqual(store.cycles["cycle-1"]["status"], "failed")

    def test_terminal_cycle_cannot_be_completed_or_failed(self) -> None:
        store = MemoryAutomationCycleStore()
        store.seed(
            "cycle-1",
            platform_account_id="account-1",
            status="skipped",
            result={"status": "skipped"},
        )
        envelope = _envelope()
        envelope.payload["automation_cycle_id"] = "cycle-1"

        store.complete(
            envelope,
            {"status": "completed"},
            claim_attempt=1,
        )
        store.fail(
            envelope,
            RuntimeError("late failure"),
            claim_attempt=1,
            attempts=4,
            final=True,
        )

        self.assertEqual(store.cycles["cycle-1"]["status"], "skipped")
        self.assertEqual(store.cycles["cycle-1"]["result"], {"status": "skipped"})

    def test_cycle_without_account_does_not_match_another_account(self) -> None:
        store = MemoryAutomationCycleStore()
        store.seed("cycle-1", status="queued")
        envelope = _envelope()
        envelope.payload["automation_cycle_id"] = "cycle-1"

        self.assertEqual(store.start(envelope), "missing")
        self.assertEqual(store.cycles["cycle-1"]["status"], "queued")

    def test_stale_cycle_claim_cannot_complete_current_attempt(self) -> None:
        store = MemoryAutomationCycleStore()
        store.seed("cycle-1", platform_account_id="account-1", status="queued")
        envelope = _envelope()
        envelope.payload["automation_cycle_id"] = "cycle-1"

        first_claim = store.start(envelope)
        second_claim = store.start(envelope)

        self.assertEqual(first_claim, 1)
        self.assertEqual(second_claim, 2)
        store.complete(
            envelope,
            {"status": "completed"},
            claim_attempt=first_claim,
        )
        self.assertEqual(store.cycles["cycle-1"]["status"], "running")

        store.fail(
            envelope,
            RuntimeError("current attempt failed"),
            claim_attempt=second_claim,
            attempts=1,
            final=True,
        )
        self.assertEqual(store.cycles["cycle-1"]["status"], "failed")

    def test_evaluates_fresh_account_data_into_paper_buy_action(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot=_fresh_snapshot(holdings=[], cash_balance=50_000),
        )

        self.assertEqual(result["decision"]["action"], "REBALANCE")
        self.assertIn(
            "ALLOCATION_OUTSIDE_TOLERANCE_BAND", result["decision"]["reason_codes"]
        )
        self.assertEqual(result["action"]["status"], "eligible")
        self.assertEqual(result["action"]["side"], "buy")
        self.assertEqual(result["action"]["notional"], 10_000)
        self.assertIn("OPEN_TO_TARGET", result["decision"]["reason_codes"])
        self.assertEqual(result["decision"]["band_position"], "unopened")

    def test_small_targets_open_from_zero_to_the_full_target(self) -> None:
        for target, expected in ((5, 5_000), (3, 3_000)):
            with self.subTest(target=target):
                result = evaluate_paper_cycle(
                    _envelope(),
                    policy={"position_size_by_symbol": {"AAPL": target}},
                    snapshot=_fresh_snapshot(holdings=[], cash_balance=50_000),
                )

                self.assertEqual(result["action"]["side"], "buy")
                self.assertEqual(result["action"]["notional"], expected)

    def test_existing_position_below_band_buys_to_the_lower_edge(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 1_000}],
                cash_balance=50_000,
            ),
        )

        self.assertEqual(result["action"]["notional"], 4_000)
        self.assertIn("TRADE_TO_BAND_EDGE", result["decision"]["reason_codes"])

    def test_existing_small_position_inside_band_holds(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 5}},
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 500}],
                cash_balance=50_000,
            ),
        )

        self.assertEqual(result["decision"]["action"], "HOLD")
        self.assertEqual(result["action"]["reason"], "WITHIN_TOLERANCE_BAND")

    def test_holds_when_target_allocation_is_reached(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 10_000}],
                cash_balance=90_000,
            ),
        )

        self.assertEqual(result["decision"]["action"], "HOLD")
        self.assertEqual(result["action"]["reason"], "WITHIN_TOLERANCE_BAND")
        self.assertEqual(result["result"]["simulated"], True)

    def test_gap_inside_band_no_longer_proposes_a_trade(self) -> None:
        for market_value in (5_000, 7_000, 13_500, 15_000):
            with self.subTest(market_value=market_value):
                result = evaluate_paper_cycle(
                    _envelope(),
                    policy={"position_size_by_symbol": {"AAPL": 10}},
                    snapshot=_fresh_snapshot(
                        holdings=[{"symbol": "AAPL", "market_value": market_value}],
                        cash_balance=50_000,
                    ),
                )

                self.assertEqual(result["decision"]["action"], "HOLD")
                self.assertEqual(result["action"]["status"], "skipped")
                self.assertEqual(result["decision"]["band_position"], "within")

    def test_above_band_sells_back_to_the_upper_edge(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 20_000}],
                cash_balance=80_000,
            ),
        )

        self.assertEqual(result["action"]["side"], "sell")
        self.assertEqual(result["action"]["notional"], 5_000)

    def test_buy_is_limited_to_available_cash(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot=_fresh_snapshot(holdings=[], cash_balance=2_000),
        )

        self.assertEqual(result["action"]["notional"], 2_000)
        self.assertIn(
            "BUY_LIMITED_BY_AVAILABLE_CASH", result["decision"]["reason_codes"]
        )

    def test_missing_cash_balance_blocks_buys(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot=_fresh_snapshot(holdings=[]),
        )

        self.assertEqual(result["decision"]["action"], "HOLD")
        self.assertEqual(result["action"]["reason"], "INSUFFICIENT_CASH_FOR_BAND_BUY")
        self.assertIn("CASH_BALANCE_UNAVAILABLE", result["decision"]["reason_codes"])

    def test_policy_drift_threshold_widens_the_band(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={
                "position_size_by_symbol": {"AAPL": 10},
                "execution_rules": {"rebalance": {"drift_threshold_pct": 8}},
            },
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 3_000}],
                cash_balance=50_000,
            ),
        )

        self.assertEqual(result["decision"]["action"], "HOLD")
        self.assertEqual(result["decision"]["band"]["low_pct"], 2.0)

    def test_rejects_stale_account_data(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "PORTFOLIO_RISK_DATA_NOT_ELIGIBLE"):
            evaluate_paper_cycle(
                _envelope(),
                policy={"position_size_by_symbol": {"AAPL": 10}},
                snapshot={
                    "freshness_status": "stale",
                    "reconciliation_status": "reconciled",
                    "sync_status": "succeeded",
                    "total_equity": 100_000,
                    "holdings": [],
                },
            )

    def test_builds_deterministic_multi_symbol_action_set(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"MSFT": 30, "AAPL": 30}},
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 1_000}],
                cash_balance=99_000,
            ),
        )

        self.assertEqual(result["decision"]["symbols"], ["AAPL", "MSFT"])
        self.assertEqual(result["action"]["status"], "eligible")
        self.assertEqual(result["action"]["type"], "paper_order_set")
        self.assertEqual(
            result["action"]["orders"],
            [
                {"symbol": "AAPL", "side": "buy", "notional": 21_500.0},
                {"symbol": "MSFT", "side": "buy", "notional": 30_000.0},
            ],
        )

    def test_multi_symbol_action_set_records_holds_and_rebalances(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 30, "MSFT": 30}},
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 33_000}],
                cash_balance=67_000,
            ),
        )

        self.assertEqual(result["action"]["status"], "eligible")
        self.assertEqual(result["action"]["orders"], [
            {"symbol": "MSFT", "side": "buy", "notional": 30_000.0},
        ])
        self.assertEqual(
            result["result"]["order_outcomes"],
            [
                {
                    "symbol": "MSFT",
                    "side": "buy",
                    "notional": 30_000.0,
                    "status": "pending",
                },
            ],
        )

    def test_multi_symbol_sale_proceeds_fund_buys_after_cash(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 30, "MSFT": 30}},
            snapshot=_fresh_snapshot(
                holdings=[{"symbol": "AAPL", "market_value": 50_000}],
                cash_balance=10_000,
            ),
        )

        self.assertEqual(
            result["action"]["orders"],
            [
                {"symbol": "AAPL", "side": "sell", "notional": 12_500.0},
                {"symbol": "MSFT", "side": "buy", "notional": 22_500.0},
            ],
        )
        self.assertEqual(result["decision"]["cash_applied"], 10_000.0)
        self.assertEqual(result["decision"]["sale_proceeds_applied"], 12_500.0)

    def test_multi_symbol_hold_without_cash_reports_the_cash_shortfall(
        self,
    ) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 30, "MSFT": 30}},
            snapshot=_fresh_snapshot(
                holdings=[
                    {"symbol": "AAPL", "market_value": 30_000},
                    {"symbol": "MSFT", "market_value": 10_000},
                ],
                cash_balance=0,
            ),
        )

        self.assertEqual(result["decision"]["action"], "HOLD")
        self.assertEqual(result["action"]["reason"], "INSUFFICIENT_CASH_FOR_BAND_BUY")
        self.assertEqual(
            result["decision"]["reason_codes"][0], "INSUFFICIENT_CASH_FOR_BAND_BUY"
        )
        self.assertEqual(
            {
                outcome["symbol"]: outcome["reason"]
                for outcome in result["result"]["order_outcomes"]
            },
            {
                "AAPL": "WITHIN_TOLERANCE_BAND",
                "MSFT": "INSUFFICIENT_CASH_FOR_BAND_BUY",
            },
        )

    def test_multi_symbol_inside_bands_holds(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 30, "MSFT": 30}},
            snapshot=_fresh_snapshot(
                holdings=[
                    {"symbol": "AAPL", "market_value": 25_000},
                    {"symbol": "MSFT", "market_value": 36_000},
                ],
                cash_balance=39_000,
            ),
        )

        self.assertEqual(result["decision"]["action"], "HOLD")
        self.assertEqual(result["action"]["orders"], [])
        self.assertEqual(
            {outcome["reason"] for outcome in result["result"]["order_outcomes"]},
            {"WITHIN_TOLERANCE_BAND"},
        )

    def test_rejects_invalid_multi_symbol_plan(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "STRATEGY_POLICY_CONTEXT_INVALID"):
            evaluate_paper_cycle(
                _envelope(),
                policy={"position_size_by_symbol": {"AAPL": 60, "MSFT": 60}},
                snapshot={
                    "freshness_status": "fresh",
                    "reconciliation_status": "reconciled",
                    "sync_status": "succeeded",
                    "total_equity": 100_000,
                    "holdings": [],
                },
            )

    def test_coordinated_caps_are_checked_before_any_order_submission(self) -> None:
        cursor = _CoordinatedCursor(daily_notional=9_000, daily_orders=0)
        evaluation = {
            "action": {
                "orders": [
                    {"symbol": "AAPL", "side": "buy", "notional": 2_000},
                    {"symbol": "MSFT", "side": "buy", "notional": 2_000},
                ]
            }
        }
        with patch(
            "app.automation.execution._upsert_paper_order"
        ) as submit_order:
            orders, reason = _upsert_paper_order_set(
                cursor,
                _envelope(),
                account_id="account-1",
                strategy_version_id="strategy-v1",
                evaluation=evaluation,
                caps={
                    "max_notional_per_order": 5_000,
                    "max_daily_notional": 10_000,
                    "max_daily_orders": 5,
                },
            )

        self.assertIsNone(orders)
        self.assertEqual(reason, "MAX_DAILY_NOTIONAL_EXCEEDED")
        submit_order.assert_not_called()

    def test_single_order_caps_are_attached_to_policy_evidence(self) -> None:
        cursor = _CoordinatedCursor(daily_notional=0, daily_orders=0)
        envelope = _envelope()
        envelope.payload.update(
            {
                "automation_deployment_id": "deployment-1",
                "strategy_version_id": "strategy-v1",
            }
        )
        evaluation = {
            "decision": {"reason_codes": ["TARGET_ALLOCATION_DRIFT"]},
            "action": {
                "symbol": "AAPL",
                "side": "buy",
                "notional": 2_000,
            },
            "result": {"status": "pending"},
        }
        policy_context = ExecutionPolicyContext(
            action="worker_execution",
            platform_account_id="account-1",
            kill_switch="inactive",
            lifecycle="active",
            available_capabilities=("order_submit", "paper_trading"),
            required_capabilities=("order_submit", "paper_trading"),
            freshness_status="fresh",
            reconciliation_status="reconciled",
            sync_status="succeeded",
            permission_granted=True,
            environment="paper",
            execution_mode="automatic",
            risk_allowed=True,
        )

        order, reason = _upsert_paper_order(
            cursor,
            envelope,
            account_id="account-1",
            strategy_version_id="strategy-v1",
            evaluation=evaluation,
            caps={
                "max_notional_per_order": 1_000,
                "max_daily_notional": 10_000,
                "max_daily_orders": 5,
            },
            policy_context=policy_context,
        )

        self.assertIsNone(order)
        self.assertEqual(reason, "MAX_NOTIONAL_PER_ORDER_EXCEEDED")
        policy_evidence = evaluation["decision"]["execution_policy"]
        self.assertEqual(
            policy_evidence["reason_code"],
            "MAX_NOTIONAL_PER_ORDER_EXCEEDED",
        )
        self.assertEqual(
            policy_evidence["evaluated_inputs"]["deployment_caps"][
                "order_notional"
            ],
            2_000.0,
        )

    def test_coordinated_caps_use_aggregate_notional_before_inserts(self) -> None:
        cursor = _CoordinatedCursor(daily_notional=9_000, daily_orders=0)
        envelope = _envelope()
        policy_context = ExecutionPolicyContext(
            action="worker_execution",
            platform_account_id="account-1",
            kill_switch="inactive",
            lifecycle="active",
            available_capabilities=("order_submit", "paper_trading"),
            required_capabilities=("order_submit", "paper_trading"),
            freshness_status="fresh",
            reconciliation_status="reconciled",
            sync_status="succeeded",
            permission_granted=True,
            environment="paper",
            execution_mode="automatic",
            risk_allowed=True,
        )
        evaluation = {
            "decision": {"reason_codes": ["TARGET_ALLOCATION_DRIFT"]},
            "action": {
                "orders": [
                    {"symbol": "AAPL", "side": "buy", "notional": 2_000},
                    {"symbol": "MSFT", "side": "buy", "notional": 2_000},
                ]
            },
        }

        with patch("app.automation.execution._upsert_paper_order") as submit:
            orders, reason = _upsert_paper_order_set(
                cursor,
                envelope,
                account_id="account-1",
                strategy_version_id="strategy-v1",
                evaluation=evaluation,
                caps={
                    "max_notional_per_order": 5_000,
                    "max_daily_notional": 10_000,
                    "max_daily_orders": 5,
                },
                policy_context=policy_context,
            )

        self.assertIsNone(orders)
        self.assertEqual(reason, "MAX_DAILY_NOTIONAL_EXCEEDED")
        submit.assert_not_called()
        policy_evidence = evaluation["decision"]["execution_policy"]
        self.assertEqual(
            policy_evidence["evaluated_inputs"]["deployment_caps"][
                "batch_notional"
            ],
            4_000.0,
        )
        self.assertEqual(
            policy_evidence["audit_evidence"][-1]["projected_daily_notional"],
            13_000.0,
        )

    def test_context_policy_preserves_known_kill_switch_state(self) -> None:
        for kill_switch in ("inactive", "armed", "unknown"):
            with self.subTest(kill_switch=kill_switch):
                decision = _context_blocked_policy_decision(
                    _envelope(),
                    "PORTFOLIO_RISK_CONTEXT_REQUIRED",
                    kill_switch=kill_switch,
                )

                self.assertFalse(decision.allowed)
                self.assertEqual(
                    decision.reason_code,
                    "PORTFOLIO_RISK_CONTEXT_REQUIRED",
                )
                self.assertEqual(
                    decision.evaluated_inputs["kill_switch"],
                    kill_switch,
                )

    def test_payload_failures_persist_policy_evidence(self) -> None:
        engine = PostgresPaperExecutionEngine("postgres://unused")
        for payload, reason_code in (
            ({"environment": "paper"}, "AUTOMATION_DEPLOYMENT_ID_REQUIRED"),
            (
                {"environment": "paper", "automation_deployment_id": "dep-1"},
                "STRATEGY_VERSION_ID_REQUIRED",
            ),
        ):
            with self.subTest(reason_code=reason_code):
                envelope = replace(_envelope(), payload=payload)
                with self.assertRaises(StrategyExecutionBlockedError) as context:
                    engine.execute(envelope)

                details = worker_job_failure_details(
                    context.exception,
                    retry_scheduled=False,
                )
                self.assertEqual(
                    details["execution_policy"]["reason_code"],
                    reason_code,
                )
                self.assertEqual(
                    details["execution_policy"]["evaluated_inputs"][
                        "environment"
                    ],
                    "paper",
                )

    def test_payload_failure_preserves_known_kill_switch_evidence(self) -> None:
        engine = PostgresPaperExecutionEngine("postgres://unused")
        envelope = replace(
            _envelope(),
            payload={"environment": "paper", "kill_switch": "armed"},
        )

        with self.assertRaises(StrategyExecutionBlockedError) as context:
            engine.execute(envelope)

        details = worker_job_failure_details(
            context.exception,
            retry_scheduled=False,
        )
        self.assertEqual(
            details["execution_policy"]["evaluated_inputs"]["kill_switch"],
            "armed",
        )

    def test_early_engine_blocks_preserve_known_kill_switch_evidence(self) -> None:
        engine = PostgresPaperExecutionEngine("postgres://unused")
        for payload, reason_code, kill_switch in (
            (
                {"environment": "live", "kill_switch": "armed"},
                "PAPER_EXECUTION_REQUIRED",
                "armed",
            ),
            (
                {
                    "environment": "paper",
                    "kill_switch": "unknown",
                    "automation_deployment_id": "deployment-1",
                    "strategy_version_id": "strategy-v1",
                },
                "STRATEGY_POLICY_CONTEXT_REQUIRED",
                "unknown",
            ),
        ):
            with self.subTest(reason_code=reason_code):
                envelope = replace(_envelope(), payload=payload)
                with self.assertRaises(StrategyExecutionBlockedError) as context:
                    engine.execute(envelope)

                details = worker_job_failure_details(
                    context.exception,
                    retry_scheduled=False,
                )
                self.assertEqual(
                    details["execution_policy"]["reason_code"],
                    reason_code,
                )
                self.assertEqual(
                    details["execution_policy"]["evaluated_inputs"][
                        "kill_switch"
                    ],
                    kill_switch,
                )

    def test_coordinated_orders_use_distinct_symbol_scoped_idempotency_keys(
        self,
    ) -> None:
        cursor = _CoordinatedCursor()
        evaluation = {
            "action": {
                "orders": [
                    {"symbol": "MSFT", "side": "buy", "notional": 2_000},
                    {"symbol": "AAPL", "side": "buy", "notional": 2_000},
                ]
            }
        }

        def submit_order(_cursor: object, envelope: WorkerJobEnvelope, **_: object):
            digest = envelope.idempotency_key.rsplit(":", maxsplit=1)[-1]
            return {
                "paper_order_id": f"po-{digest}",
                "client_order_id": f"co-{digest}",
                "automation_deployment_id": "deployment-1",
            }, None

        with patch(
            "app.automation.execution._upsert_paper_order",
            side_effect=submit_order,
        ) as submit:
            orders, reason = _upsert_paper_order_set(
                cursor,
                _envelope(),
                account_id="account-1",
                strategy_version_id="strategy-v1",
                evaluation=evaluation,
                caps={
                    "max_notional_per_order": 5_000,
                    "max_daily_notional": 10_000,
                    "max_daily_orders": 5,
                },
            )

        self.assertIsNone(reason)
        self.assertIsNotNone(orders)
        assert orders is not None
        self.assertEqual([order["symbol"] for order in orders], ["AAPL", "MSFT"])
        self.assertEqual(
            [call.args[1].idempotency_key for call in submit.call_args_list],
            [
                f"{_envelope().idempotency_key}:AAPL",
                f"{_envelope().idempotency_key}:MSFT",
            ],
        )
        self.assertEqual(len({order["client_order_id"] for order in orders}), 2)

    def test_coordinated_submission_preserves_existing_statuses(self) -> None:
        envelope = _envelope()
        existing_client_order_id = f"co-{_order_digest(envelope, 'AAPL')}"
        cursor = _CoordinatedCursor(
            existing_order_statuses={existing_client_order_id: "rejected"}
        )
        evaluation = {
            "action": {
                "orders": [
                    {"symbol": "AAPL", "side": "buy", "notional": 2_000},
                    {"symbol": "MSFT", "side": "buy", "notional": 2_000},
                ]
            }
        }

        with patch(
            "app.automation.execution._upsert_paper_order",
            return_value=(
                {
                    "paper_order_id": "paper-order",
                    "client_order_id": "client-order",
                    "automation_deployment_id": "deployment-1",
                },
                None,
            ),
        ):
            orders, reason = _upsert_paper_order_set(
                cursor,
                envelope,
                account_id="account-1",
                strategy_version_id="strategy-v1",
                evaluation=evaluation,
                caps={
                    "max_notional_per_order": 5_000,
                    "max_daily_notional": 10_000,
                    "max_daily_orders": 5,
                },
            )

        self.assertIsNone(reason)
        assert orders is not None
        self.assertEqual(
            [order["status"] for order in orders],
            ["rejected", "accepted"],
        )
        self.assertEqual(_coordinated_result_status(orders), "partial_failure")

    def test_coordinated_submission_records_partial_failure(self) -> None:
        cursor = _CoordinatedCursor()
        evaluation = {
            "action": {
                "orders": [
                    {"symbol": "AAPL", "side": "buy", "notional": 2_000},
                    {"symbol": "MSFT", "side": "buy", "notional": 2_000},
                ]
            }
        }

        def submit_order(_cursor: object, envelope: WorkerJobEnvelope, **_: object):
            if envelope.idempotency_key.endswith(":MSFT"):
                raise RuntimeError("paper simulator failure")
            return {
                "paper_order_id": "po-aapl",
                "client_order_id": "co-aapl",
                "automation_deployment_id": "deployment-1",
            }, None

        with patch(
            "app.automation.execution._upsert_paper_order",
            side_effect=submit_order,
        ):
            orders, reason = _upsert_paper_order_set(
                cursor,
                _envelope(),
                account_id="account-1",
                strategy_version_id="strategy-v1",
                evaluation=evaluation,
                caps={
                    "max_notional_per_order": 5_000,
                    "max_daily_notional": 10_000,
                    "max_daily_orders": 5,
                },
            )

        self.assertIsNone(reason)
        assert orders is not None
        self.assertEqual(
            [order["status"] for order in orders],
            ["accepted", "failed"],
        )
        self.assertEqual(orders[1]["reason"], "PAPER_ORDER_SUBMISSION_FAILED")
        self.assertEqual(_coordinated_result_status(orders), "partial_failure")

    def test_partially_filled_set_is_a_partial_failure(self) -> None:
        self.assertEqual(
            _coordinated_result_status([{"status": "partially_filled"}]),
            "partial_failure",
        )


class _CoordinatedCursor:
    def __init__(
        self,
        *,
        daily_notional: float = 0,
        daily_orders: int = 0,
        existing_client_order_ids: set[str] | None = None,
        existing_order_statuses: dict[str, str] | None = None,
    ) -> None:
        self.daily_notional = daily_notional
        self.daily_orders = daily_orders
        self.existing_client_order_ids = existing_client_order_ids or set()
        self.existing_order_statuses = existing_order_statuses or {}
        self.last_query = ""
        self.last_params: object = None
        self.queries: list[str] = []

    def execute(self, query: str, params: object = None) -> None:
        self.last_query = query
        self.last_params = params
        self.queries.append(query)

    def fetchone(self) -> tuple[float, int] | tuple[int] | None:
        if "coalesce(sum(notional)" in self.last_query:
            return self.daily_notional, self.daily_orders
        if "client_order_id" in self.last_query:
            client_order_id = self.last_params[1]  # type: ignore[index]
            if client_order_id in self.existing_order_statuses:
                return (self.existing_order_statuses[client_order_id],)
            if client_order_id in self.existing_client_order_ids:
                return ("accepted",)
        return None
