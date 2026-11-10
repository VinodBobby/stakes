import json
import os
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from app.account_context import clear_current_account_context
from app.ai_explanations import enqueue_trade_call_explanation
from app.audit_events import MemoryAuditEventStore, reset_audit_event_store
from app.auth import AuthContext
from app.config import settings
from app.identity import resolve_account_context
from app.schemas import CreateTradeCallRequest
from app.trade_calls import (
    MemoryTradeCallQueueProducer,
    MemoryTradeCallStore,
    create_trade_call,
)

PLATFORM_ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
RUN_ID = "tc-6c3d1f7b-nvda-20261110-ab12cd34"


class RecordingNotifications:
    def __init__(self) -> None:
        self.items: list[object] = []

    def enqueue(self, notification: object) -> bool:
        self.items.append(notification)
        return True


class FailingProducer:
    def enqueue(self, queue_name: str, envelope: dict[str, object]) -> None:
        raise ConnectionError("redis down")


class TradeCallExplanationEnqueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        settings.auth_mode = "local"
        reset_audit_event_store()
        with patch(
            "app.identity.get_current_auth_context",
            return_value=AuthContext(
                user_id="usr-admin",
                email="admin@stakes.example.com",
                role="authenticated",
                claims={"sub": "usr-admin"},
            ),
        ):
            self.account_context = resolve_account_context(PLATFORM_ACCOUNT_ID)
        self.enabled = replace(settings.ai, explanations_enabled=True)

    def tearDown(self) -> None:
        clear_current_account_context()
        settings.auth_mode = self.original_auth_mode

    def enqueue(self, producer: object, **overrides: object) -> bool:
        values: dict[str, object] = {
            "platform_account_id": PLATFORM_ACCOUNT_ID,
            "run_id": RUN_ID,
            "account_context": self.account_context,
            "producer": producer,
        }
        values.update(overrides)
        return enqueue_trade_call_explanation(**values)  # type: ignore[arg-type]

    def test_ai_is_off_by_default(self) -> None:
        producer = MemoryTradeCallQueueProducer()

        self.assertFalse(settings.ai.explanations_enabled)
        self.assertFalse(self.enqueue(producer))
        self.assertEqual(producer.items, [])

    def test_enabled_publishes_one_worker_job_with_the_explain_key(self) -> None:
        producer = MemoryTradeCallQueueProducer()

        with (
            patch.object(settings, "ai", self.enabled),
            patch("app.ai_explanations.is_demo_mode_enabled", return_value=False),
        ):
            self.assertTrue(self.enqueue(producer))

        self.assertEqual(len(producer.items), 1)
        queue_name, envelope = producer.items[0]
        self.assertEqual(queue_name, "stakes:ai_generation")
        self.assertEqual(envelope["job_name"], "ai_generation")
        self.assertEqual(
            envelope["request_key"], f"{PLATFORM_ACCOUNT_ID}:explain:{RUN_ID}"
        )
        self.assertEqual(envelope["requested_by_user_id"], "usr-admin")
        self.assertEqual(
            envelope["correlation_id"], self.account_context.correlation_id
        )
        self.assertEqual(
            envelope["payload"],
            {"prompt": "trade_call_explanation", "input": {"run_id": RUN_ID}},
        )
        self.assert_worker_parses(envelope)

    def test_demo_mode_and_missing_context_publish_nothing(self) -> None:
        producer = MemoryTradeCallQueueProducer()

        with patch.object(settings, "ai", self.enabled):
            with patch("app.ai_explanations.is_demo_mode_enabled", return_value=True):
                self.assertFalse(self.enqueue(producer))
            with patch("app.ai_explanations.is_demo_mode_enabled", return_value=False):
                self.assertFalse(self.enqueue(producer, account_context=None))

        self.assertEqual(producer.items, [])

    def test_publish_failure_is_logged_and_ignored(self) -> None:
        with (
            patch.object(settings, "ai", self.enabled),
            patch("app.ai_explanations.is_demo_mode_enabled", return_value=False),
            self.assertLogs("app.ai_explanations", level="ERROR") as logs,
        ):
            self.assertFalse(self.enqueue(FailingProducer()))

        self.assertIn(RUN_ID, logs.output[0])

    def test_sync_trade_call_enqueues_after_persisting(self) -> None:
        store = MemoryTradeCallStore()
        producer = MemoryTradeCallQueueProducer()

        with (
            patch.object(settings, "ai", self.enabled),
            patch("app.ai_explanations.is_demo_mode_enabled", return_value=False),
        ):
            response = create_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                store=store,
                audit_store=MemoryAuditEventStore(),
                account_context=self.account_context,
                notification_producer=RecordingNotifications(),
                explanation_producer=producer,
            )

        self.assertIn(response.run_id, store.runs)
        self.assertEqual(len(producer.items), 1)
        self.assertEqual(
            producer.items[0][1]["payload"]["input"], {"run_id": response.run_id}
        )

    def test_sync_trade_call_result_survives_a_publish_failure(self) -> None:
        store = MemoryTradeCallStore()

        with (
            patch.object(settings, "ai", self.enabled),
            patch("app.ai_explanations.is_demo_mode_enabled", return_value=False),
            self.assertLogs("app.ai_explanations", level="ERROR"),
        ):
            response = create_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                store=store,
                audit_store=MemoryAuditEventStore(),
                account_context=self.account_context,
                notification_producer=RecordingNotifications(),
                explanation_producer=FailingProducer(),
            )

        self.assertEqual(response.final_call, "BUY_CALL")
        self.assertIn(response.run_id, store.runs)

    def assert_worker_parses(self, envelope: dict[str, object]) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = ":".join(
            str(path)
            for path in (
                repo_root / "apps" / "worker",
                repo_root / "packages" / "execution-policy",
                repo_root / "packages" / "market-signals",
                repo_root / "packages" / "runtime-config",
            )
        )
        check = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys; from app.jobs import parse_worker_job; "
                    "parse_worker_job(sys.stdin.read())"
                ),
            ],
            input=json.dumps(envelope),
            text=True,
            capture_output=True,
            env=environment,
            cwd=repo_root,
            check=False,
        )
        self.assertEqual(check.returncode, 0, check.stderr)


if __name__ == "__main__":
    unittest.main()
