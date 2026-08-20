import unittest

from app.automation.cycles import MemoryAutomationCycleStore
from app.automation.execution import evaluate_paper_cycle
from app.jobs import WorkerJobEnvelope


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


class AutomationExecutionTests(unittest.TestCase):
    def test_late_message_does_not_reopen_terminal_cycle(self) -> None:
        store = MemoryAutomationCycleStore()
        store.seed("cycle-1", status="failed", attempt=3)
        envelope = _envelope()
        envelope.payload["automation_cycle_id"] = "cycle-1"

        store.start(envelope)

        self.assertEqual(store.cycles["cycle-1"]["status"], "failed")

    def test_terminal_cycle_cannot_be_completed_or_failed(self) -> None:
        store = MemoryAutomationCycleStore()
        store.seed("cycle-1", status="skipped", result={"status": "skipped"})
        envelope = _envelope()
        envelope.payload["automation_cycle_id"] = "cycle-1"

        store.complete(envelope, {"status": "completed"})
        store.fail(envelope, RuntimeError("late failure"), attempts=4, final=True)

        self.assertEqual(store.cycles["cycle-1"]["status"], "skipped")
        self.assertEqual(store.cycles["cycle-1"]["result"], {"status": "skipped"})

    def test_evaluates_fresh_account_data_into_paper_buy_action(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot={
                "as_of": "2026-08-20T01:00:00Z",
                "freshness_status": "fresh",
                "reconciliation_status": "reconciled",
                "sync_status": "succeeded",
                "total_equity": 100_000,
                "holdings": [],
            },
        )

        self.assertEqual(result["decision"]["action"], "REBALANCE")
        self.assertEqual(result["action"]["status"], "eligible")
        self.assertEqual(result["action"]["side"], "buy")
        self.assertEqual(result["action"]["notional"], 10_000)

    def test_holds_when_target_allocation_is_reached(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 10}},
            snapshot={
                "as_of": "2026-08-20T01:00:00Z",
                "freshness_status": "fresh",
                "reconciliation_status": "reconciled",
                "sync_status": "succeeded",
                "total_equity": 100_000,
                "holdings": [{"symbol": "AAPL", "market_value": 10_000}],
            },
        )

        self.assertEqual(result["decision"]["action"], "HOLD")
        self.assertEqual(result["action"]["reason"], "NO_REBALANCE_REQUIRED")
        self.assertEqual(result["result"]["simulated"], True)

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

    def test_skips_multi_symbol_rebalance_until_coordinated_action_exists(self) -> None:
        result = evaluate_paper_cycle(
            _envelope(),
            policy={"position_size_by_symbol": {"AAPL": 5, "MSFT": 5}},
            snapshot={
                "freshness_status": "fresh",
                "reconciliation_status": "reconciled",
                "sync_status": "succeeded",
                "total_equity": 100_000,
                "holdings": [],
            },
        )

        self.assertEqual(result["action"]["status"], "skipped")
        self.assertEqual(
            result["action"]["reason"],
            "MULTI_SYMBOL_REBALANCE_REQUIRES_COORDINATED_ACTION",
        )
