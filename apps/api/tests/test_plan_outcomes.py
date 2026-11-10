import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.config import settings
from app.main import app
from app.plan_outcomes import (
    PLAN_OUTCOMES_QUEUE_NAME,
    MemoryPlanOutcomeRunSummaryStore,
    MemorySetupCalibrationStore,
    enqueue_plan_outcome_run,
    list_setup_calibration,
)
from app.schemas import PlanOutcomeRunRequest
from app.trade_calls import MemoryTradeCallQueueProducer
from fastapi import HTTPException
from fastapi.testclient import TestClient
from tests.test_trade_calls import PLATFORM_ACCOUNT_ID, _run_worker_script

OTHER_ACCOUNT_ID = "other-account-id"
NOW = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)

WORKER_PARSE_SCRIPT = """
import json
import sys

from app.jobs import JOB_QUEUE_CLASSES, parse_worker_job

envelope = parse_worker_job(json.dumps(json.load(sys.stdin)["envelope"]))
print(json.dumps({
    "job_name": envelope.job_name,
    "queue_name": envelope.queue_name,
    "platform_account_id": envelope.platform_account_id,
    "requested_by_user_id": envelope.requested_by_user_id,
    "payload": envelope.payload,
    "queue_class": JOB_QUEUE_CLASSES[envelope.job_name].value,
}))
"""


def account_context(account: str = PLATFORM_ACCOUNT_ID) -> SimpleNamespace:
    def require_platform_account(requested: str) -> None:
        if requested != account:
            raise HTTPException(status_code=403, detail="ACCOUNT_SCOPE_MISMATCH")

    return SimpleNamespace(
        actor=SimpleNamespace(user_id="usr-admin"),
        correlation_id="correlation-1",
        environment="test",
        require_platform_account=require_platform_account,
    )


def calibration_row(source: str, n: int, **overrides: object) -> dict[str, object]:
    entered_n = overrides.get("entered_n", n)
    row: dict[str, object] = {
        "platform_account_id": PLATFORM_ACCOUNT_ID if source == "live" else None,
        "source": source,
        "setup_type": "pullback_trend",
        "regime_at_entry": "not_configured",
        "parameters_version": 1,
        "n": n,
        "entered_n": entered_n,
        "fill_rate": entered_n / n if n > 0 else 0.0,
        "t1_before_stop_rate": 0.54,
        "stop_rate": 0.3,
        "expired_unfilled_rate": 0.05,
        "horizon_expiry_rate": 0.05,
        "abandoned_rate": 0.06,
        "median_mfe_pct": 3.2,
        "median_mae_pct": 1.1,
        "median_mfe_r": 1.4,
        "median_mae_r": 0.5,
        "outcome_counts": {"t1_hit": 1},
        "window_days": 365 if source == "live" else None,
        "window_start": "2025-11-11",
        "window_end": "2026-11-10",
        "backtest_reference": (
            {"optimization_run_id": "opt-1"} if source == "backtest" else None
        ),
        "computed_at": NOW,
    }
    row.update(overrides)
    return row


class PlanOutcomeRunTests(unittest.TestCase):
    def test_enqueue_publishes_a_worker_contract_envelope(self) -> None:
        producer = MemoryTradeCallQueueProducer()

        queued = enqueue_plan_outcome_run(
            PLATFORM_ACCOUNT_ID,
            PlanOutcomeRunRequest(session_date="2026-11-10"),
            queue_producer=producer,
            account_context=account_context(),  # type: ignore[arg-type]
            now=lambda: NOW,
        )

        queue_name, envelope = producer.items[0]
        self.assertEqual(queue_name, PLAN_OUTCOMES_QUEUE_NAME)
        self.assertEqual(queued.status, "queued")
        self.assertEqual(queued.job_id, envelope["job_id"])
        self.assertEqual(queued.created_at, "2026-11-10T22:00:00Z")
        self.assertTrue(queued.request_key.startswith(f"{PLATFORM_ACCOUNT_ID}:po-"))
        parsed = _run_worker_script(WORKER_PARSE_SCRIPT, {"envelope": envelope})
        self.assertEqual(
            parsed,
            {
                "job_name": "plan_outcomes",
                "queue_name": "stakes:plan_outcomes",
                "platform_account_id": PLATFORM_ACCOUNT_ID,
                "requested_by_user_id": "usr-admin",
                "payload": {"session_date": "2026-11-10"},
                "queue_class": "compute",
            },
        )

    def test_reruns_get_distinct_jobs(self) -> None:
        producer = MemoryTradeCallQueueProducer()
        for _ in range(2):
            enqueue_plan_outcome_run(
                PLATFORM_ACCOUNT_ID,
                queue_producer=producer,
                account_context=account_context(),  # type: ignore[arg-type]
            )

        first, second = (envelope for _, envelope in producer.items)
        self.assertNotEqual(first["job_id"], second["job_id"])
        self.assertEqual(first["payload"], {})

    def test_enqueue_is_account_scoped(self) -> None:
        producer = MemoryTradeCallQueueProducer()

        with self.assertRaises(HTTPException) as raised:
            enqueue_plan_outcome_run(
                OTHER_ACCOUNT_ID,
                queue_producer=producer,
                account_context=account_context(),  # type: ignore[arg-type]
            )

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(producer.items, [])

    def test_impossible_session_date_is_rejected(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            enqueue_plan_outcome_run(
                PLATFORM_ACCOUNT_ID,
                PlanOutcomeRunRequest(session_date="2026-13-45"),
                queue_producer=MemoryTradeCallQueueProducer(),
                account_context=account_context(),  # type: ignore[arg-type]
            )

        self.assertEqual(raised.exception.status_code, 422)


class SetupCalibrationReadTests(unittest.TestCase):
    def store(self) -> MemorySetupCalibrationStore:
        store = MemorySetupCalibrationStore()
        store.rows.extend(
            [
                calibration_row("live", 60, entered_n=49),
                calibration_row("backtest", 250, entered_n=212),
                calibration_row(
                    "live", 100, entered_n=80, platform_account_id=OTHER_ACCOUNT_ID
                ),
            ]
        )
        return store

    def test_live_and_backtest_rows_stay_separate_with_the_sample_gate(self) -> None:
        result = list_setup_calibration(PLATFORM_ACCOUNT_ID, store=self.store())

        self.assertEqual(result.minimum_sample, 50)
        self.assertEqual(result.backtest_prior, "AVAILABLE")
        self.assertIsNone(result.backtest_prior_reason)
        self.assertEqual([row.source for row in result.rows], ["live", "backtest"])
        live, backtest = result.rows
        self.assertEqual(live.n, 60)
        self.assertEqual(live.entered_n, 49)
        self.assertFalse(live.meets_minimum_sample)
        self.assertIsNone(live.display)
        self.assertTrue(backtest.meets_minimum_sample)
        self.assertEqual(
            backtest.display,
            "T1 before stop: 54%, n = 212, pullback_trend in not_configured, "
            "backtest outcomes",
        )
        self.assertEqual(backtest.backtest_reference, {"optimization_run_id": "opt-1"})
        self.assertEqual(live.computed_at, "2026-11-10T22:00:00Z")

    def test_backtest_prior_below_minimum_reports_reason(self) -> None:
        store = MemorySetupCalibrationStore()
        store.rows.append(calibration_row("backtest", 80, entered_n=30))
        result = list_setup_calibration(PLATFORM_ACCOUNT_ID, store=store)

        self.assertEqual(result.backtest_prior, "NOT_CONFIGURED")
        self.assertEqual(
            result.backtest_prior_reason, "BACKTEST_SAMPLE_BELOW_MINIMUM"
        )

    def test_backtest_prior_without_rows_reports_executor_not_configured(self) -> None:
        store = MemorySetupCalibrationStore()
        store.rows.append(calibration_row("live", 60))
        result = list_setup_calibration(PLATFORM_ACCOUNT_ID, store=store)

        self.assertEqual(result.backtest_prior, "NOT_CONFIGURED")
        self.assertEqual(
            result.backtest_prior_reason, "BACKTEST_EXECUTOR_NOT_CONFIGURED"
        )

    def test_calibration_exposes_latest_skip_counts_by_reason(self) -> None:
        summary = MemoryPlanOutcomeRunSummaryStore()
        summary.by_account[PLATFORM_ACCOUNT_ID] = {
            "PRICE_ADJUSTMENT_CHANGED": 2,
            "PRICE_BASIS_MISSING": 1,
        }
        result = list_setup_calibration(
            PLATFORM_ACCOUNT_ID,
            store=MemorySetupCalibrationStore(),
            run_summary_store=summary,
        )

        self.assertEqual(
            result.plans_skipped_by_reason,
            {"PRICE_ADJUSTMENT_CHANGED": 2, "PRICE_BASIS_MISSING": 1},
        )


class PlanOutcomeRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        settings.auth_mode = "local"
        self.client = TestClient(
            app, headers={"Authorization": "Bearer local-test-token"}
        )

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode

    def test_run_route_queues_the_tracker(self) -> None:
        producer = MemoryTradeCallQueueProducer()
        with patch(
            "app.plan_outcomes.default_trade_call_queue_producer",
            return_value=producer,
        ):
            response = self.client.post(
                f"/accounts/{PLATFORM_ACCOUNT_ID}/plan-outcomes/runs", json={}
            )
            bodyless = self.client.post(
                f"/accounts/{PLATFORM_ACCOUNT_ID}/plan-outcomes/runs"
            )
            invalid = self.client.post(
                f"/accounts/{PLATFORM_ACCOUNT_ID}/plan-outcomes/runs",
                json={"session_date": "11/10/2026"},
            )

        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["queue_name"], "stakes:plan_outcomes")
        self.assertEqual(bodyless.status_code, 202, bodyless.text)
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(len(producer.items), 2)
        self.assertEqual(
            producer.items[0][1]["platform_account_id"], PLATFORM_ACCOUNT_ID
        )

    def test_calibration_route_reads_account_rows(self) -> None:
        store = MemorySetupCalibrationStore()
        store.rows.append(calibration_row("live", 60))
        with patch(
            "app.plan_outcomes.default_setup_calibration_store", return_value=store
        ):
            response = self.client.get(
                f"/accounts/{PLATFORM_ACCOUNT_ID}/setup-calibration"
            )

        self.assertEqual(response.status_code, 200, response.text)
        (row,) = response.json()["rows"]
        self.assertEqual(row["source"], "live")
        self.assertEqual(
            row["display"],
            "T1 before stop: 54%, n = 60, pullback_trend in not_configured, "
            "live outcomes",
        )


if __name__ == "__main__":
    unittest.main()
