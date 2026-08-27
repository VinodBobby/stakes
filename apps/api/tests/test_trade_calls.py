import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from app.account_context import clear_current_account_context
from app.audit_events import (
    MemoryAuditEventStore,
    PostgresAuditEventStore,
    list_audit_events,
    reset_audit_event_store,
)
from app.auth import AuthContext
from app.config import settings
from app.identity import resolve_account_context
from app.main import app
from app.schemas import CreateTradeCallRequest
from app.trade_calls import (
    MemoryTradeCallQueueProducer,
    MemoryTradeCallStore,
    PostgresTradeCallStore,
    build_trade_call,
    create_trade_call,
    create_trade_call_paper_preview,
    create_trade_call_submission,
    get_trade_call,
    list_trade_calls,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient
from stakes_runtime.database import DatabasePoolSettings, PostgresConnectionPool

PLATFORM_ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class TradeCallTests(unittest.TestCase):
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

    def tearDown(self) -> None:
        clear_current_account_context()
        settings.auth_mode = self.original_auth_mode

    def test_builds_verified_buy_call(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA"),
        )

        self.assertEqual(result.final_call, "BUY_CALL")
        self.assertEqual(result.direction, "LONG")
        self.assertEqual(result.verification.status, "PASS")
        self.assertEqual(result.verification.failed_items, [])
        self.assertIsNotNone(result.entry_zone)
        self.assertIsNotNone(result.stop_loss)
        self.assertIsNotNone(result.risk_reward)
        self.assertGreaterEqual(result.risk_reward.rr_to_t2, 2)
        self.assertTrue(result.prompt_actions[0].enabled)
        self.assertIn("verifier", {output.role for output in result.agent_outputs})

    def test_sell_call_is_cash_exit_not_shorting(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="SPY"),
        )

        self.assertEqual(result.final_call, "SELL_CALL")
        self.assertEqual(result.direction, "CASH")
        self.assertEqual(result.verification.status, "PASS")
        self.assertTrue(
            any(
                "Short exposure is not enabled" in note
                for note in result.contrary_thesis
            )
        )

    def test_no_trade_when_setup_is_not_actionable(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="AAPL"),
        )

        self.assertEqual(result.final_call, "NO_TRADE")
        self.assertIsNone(result.direction)
        self.assertIsNone(result.entry_zone)
        self.assertEqual(result.targets, [])
        self.assertFalse(result.prompt_actions[0].enabled)
        self.assertIn(
            "TECHNICAL_SETUP_NOT_ACTIONABLE",
            result.verification.blocked_reason_codes,
        )

    def test_rejects_missing_market_data(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="TLT"),
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.status, "FAIL")
        self.assertEqual(result.confidence_score, 0)
        self.assertFalse(result.prompt_actions[0].enabled)
        self.assertEqual(result.verification.failed_items[0].field, "market_data")

    def test_non_demo_mode_rejects_static_market_data(self) -> None:
        with (
            patch.dict(
                "os.environ",
                {
                    "STAKES_AUTH_MODE": "supabase",
                    "STAKES_ENVIRONMENT": "production",
                    "STAKES_DEMO_MODE": "true",
                },
                clear=True,
            ),
            patch("app.trade_calls.validate_asset") as validate_asset,
        ):
            result = build_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
            )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertIn(
            "MARKET_DATA_UNAVAILABLE_OUTSIDE_DEMO",
            result.verification.blocked_reason_codes,
        )
        self.assertEqual(result.sources[0].source, "unavailable")
        validate_asset.assert_not_called()

    def test_rejects_when_liquidity_threshold_fails(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA", minimum_liquidity=10_000_000),
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.status, "FAIL")
        self.assertIn(
            "LIQUIDITY_BELOW_MINIMUM",
            result.verification.blocked_reason_codes,
        )
        self.assertEqual(result.verification.failed_items[0].field, "volume_today")

    def test_trade_call_api_create_list_and_detail(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        create_response = client.post(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls",
            json={"ticker": "NVDA"},
        )

        self.assertEqual(create_response.status_code, 201)
        created = create_response.json()
        self.assertEqual(created["final_call"], "BUY_CALL")
        self.assertEqual(created["verification"]["status"], "PASS")

        detail_response = client.get(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls/{created['run_id']}"
        )

        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.json()["run_id"], created["run_id"])

        list_response = client.get(f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls")

        self.assertEqual(list_response.status_code, 200)
        self.assertIn(
            created["run_id"],
            {trade_call["run_id"] for trade_call in list_response.json()},
        )

        audit_response = client.get(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/audit-events",
            params={"action": "decision.evaluated", "object_type": "decision"},
        )

        self.assertEqual(audit_response.status_code, 200)
        audit_events = [
            event
            for event in audit_response.json()
            if event["object_id"] == created["run_id"]
        ]
        self.assertEqual(len(audit_events), 1)
        self.assertEqual(audit_events[0]["outcome"], "succeeded")
        self.assertIn("TRADE_CALL_BUY_CALL", audit_events[0]["reason_codes"])

    def test_queued_trade_call_submission_enqueues_worker_job(self) -> None:
        producer = MemoryTradeCallQueueProducer()

        with (
            patch.object(settings, "trade_call_create_mode", "queued"),
            patch.object(
                settings,
                "trade_call_queue_name",
                "stakes:strategy_validation",
            ),
        ):
            queued = create_trade_call_submission(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="nvda", minimum_rr=2.5),
                account_context=self.account_context,
                queue_producer=producer,
            )

        self.assertEqual(queued.status, "queued")
        self.assertEqual(queued.ticker, "NVDA")
        self.assertEqual(queued.queue_name, "stakes:strategy_validation")
        self.assertEqual(len(producer.items), 1)

        queue_name, envelope = producer.items[0]
        self.assertEqual(queue_name, "stakes:strategy_validation")
        self.assertEqual(envelope["id"], queued.job_id)
        self.assertEqual(envelope["job_name"], "strategy_validation")
        self.assertEqual(envelope["schema_version"], 1)
        self.assertEqual(envelope["platform_account_id"], PLATFORM_ACCOUNT_ID)
        self.assertEqual(envelope["requested_by_user_id"], "usr-admin")
        self.assertEqual(envelope["request_key"], queued.request_key)
        self.assertEqual(envelope["trace_id"], queued.trace_id)
        self.assertEqual(
            envelope["correlation_id"],
            self.account_context.correlation_id,
        )
        self.assertEqual(
            envelope["request_key"],
            f"{PLATFORM_ACCOUNT_ID}:{queued.run_id}:verified_trade_call",
        )
        self.assertEqual(
            envelope["payload"],
            {
                "kind": "verified_trade_call",
                "run_id": queued.run_id,
                "ticker": "NVDA",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2.5,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
            },
        )

        repo_root = Path(__file__).resolve().parents[3]
        worker_environment = os.environ.copy()
        worker_environment["PYTHONPATH"] = ":".join(
            str(path)
            for path in (
                repo_root / "apps" / "worker",
                repo_root / "packages" / "execution-policy",
                repo_root / "packages" / "runtime-config",
            )
        )
        worker_check = subprocess.run(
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
            env=worker_environment,
            cwd=repo_root,
            check=False,
        )
        self.assertEqual(worker_check.returncode, 0, worker_check.stderr)

    def test_trade_call_submission_requires_account_context(self) -> None:
        clear_current_account_context()
        with (
            patch.object(settings, "trade_call_create_mode", "queued"),
            self.assertRaisesRegex(HTTPException, "ACCOUNT_CONTEXT_REQUIRED"),
        ):
            create_trade_call_submission(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="nvda"),
            )

    def test_trade_call_api_create_can_return_queued_state(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        producer = MemoryTradeCallQueueProducer()

        with (
            patch.object(settings, "trade_call_create_mode", "queued"),
            patch.object(
                settings,
                "trade_call_queue_name",
                "stakes:strategy_validation",
            ),
            patch(
                "app.trade_calls.default_trade_call_queue_producer",
                return_value=producer,
            ),
        ):
            create_response = client.post(
                f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls",
                json={"ticker": "NVDA"},
            )

        self.assertEqual(create_response.status_code, 201)
        queued = create_response.json()
        self.assertEqual(queued["status"], "queued")
        self.assertEqual(queued["ticker"], "NVDA")
        self.assertEqual(queued["queue_name"], "stakes:strategy_validation")
        self.assertIn("job_id", queued)
        self.assertNotIn("final_call", queued)
        self.assertEqual(len(producer.items), 1)

    def test_trade_call_paper_preview_endpoint_requires_strategy_policy(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        create_response = client.post(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls",
            json={"ticker": "NVDA"},
        )
        created = create_response.json()

        preview_response = client.post(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls/"
            f"{created['run_id']}/paper-preview"
        )

        self.assertEqual(preview_response.status_code, 422)
        self.assertEqual(
            preview_response.json()["detail"],
            "TRADE_CALL_STRATEGY_POLICY_REQUIRED",
        )
        preview_audits = list_audit_events(
            PLATFORM_ACCOUNT_ID,
            action="order_preview.created",
        )
        self.assertTrue(preview_audits[-1].policy_audit_evidence)

    def test_trade_call_paper_preview_endpoint_rejects_non_actionable_call(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        create_response = client.post(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls",
            json={"ticker": "AAPL"},
        )
        created = create_response.json()

        preview_response = client.post(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls/"
            f"{created['run_id']}/paper-preview"
        )

        self.assertEqual(preview_response.status_code, 422)
        self.assertEqual(
            preview_response.json()["detail"],
            "VERIFIED_ACTIONABLE_CALL_REQUIRED",
        )
        preview_audits = list_audit_events(
            PLATFORM_ACCOUNT_ID,
            action="order_preview.created",
        )
        self.assertTrue(preview_audits[-1].policy_audit_evidence)

    def test_trade_call_paper_preview_audits_unknown_run(self) -> None:
        audit_store = MemoryAuditEventStore()

        with self.assertRaises(HTTPException) as context:
            create_trade_call_paper_preview(
                PLATFORM_ACCOUNT_ID,
                "missing-run",
                store=MemoryTradeCallStore(),
                audit_store=audit_store,
            )

        self.assertEqual(context.exception.status_code, 404)
        preview_audits = list_audit_events(
            PLATFORM_ACCOUNT_ID,
            action="order_preview.created",
            store=audit_store,
        )
        self.assertEqual(len(preview_audits), 1)
        self.assertIn("TRADE_CALL_NOT_FOUND", preview_audits[0].reason_codes)
        self.assertTrue(preview_audits[0].policy_audit_evidence)

    def test_memory_store_round_trips_trade_call(self) -> None:
        store = MemoryTradeCallStore()
        audit_store = MemoryAuditEventStore()
        request = CreateTradeCallRequest(ticker="NVDA")

        created = create_trade_call(
            PLATFORM_ACCOUNT_ID,
            request,
            store=store,
            audit_store=audit_store,
        )
        listed = list_trade_calls(PLATFORM_ACCOUNT_ID, store=store)
        fetched = get_trade_call(PLATFORM_ACCOUNT_ID, created.run_id, store=store)

        self.assertEqual(fetched.run_id, created.run_id)
        self.assertEqual([trade_call.run_id for trade_call in listed], [created.run_id])

    def test_trade_call_audit_events_capture_rejected_outcomes(self) -> None:
        cases = [
            ("AAPL", "blocked", "TRADE_CALL_NO_TRADE"),
            ("TLT", "failed", "TRADE_CALL_DATA_REJECTED"),
        ]

        for ticker, expected_outcome, expected_reason_code in cases:
            with self.subTest(ticker=ticker):
                audit_store = MemoryAuditEventStore()
                created = create_trade_call(
                    PLATFORM_ACCOUNT_ID,
                    CreateTradeCallRequest(ticker=ticker),
                    store=MemoryTradeCallStore(),
                    audit_store=audit_store,
                )
                audit_events = list_audit_events(
                    PLATFORM_ACCOUNT_ID,
                    store=audit_store,
                )

                self.assertEqual(len(audit_events), 1)
                self.assertEqual(audit_events[0].object_id, created.run_id)
                self.assertEqual(audit_events[0].outcome, expected_outcome)
                self.assertIn(expected_reason_code, audit_events[0].reason_codes)


class PostgresTradeCallStoreTests(unittest.TestCase):
    def test_create_uses_decision_runs_for_verified_trade_calls(self) -> None:
        state: dict[str, object] = {"runs": {}, "executed": []}
        store = PostgresTradeCallStore("postgresql://db/stakes")

        with patch("app.trade_calls.psycopg.connect", _connect_stub(state)):
            created = create_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                store=store,
                audit_store=MemoryAuditEventStore(),
            )
            fetched = get_trade_call(PLATFORM_ACCOUNT_ID, created.run_id, store=store)
            listed = list_trade_calls(PLATFORM_ACCOUNT_ID, store=store)

        self.assertEqual(fetched.run_id, created.run_id)
        self.assertEqual([trade_call.run_id for trade_call in listed], [created.run_id])

        insert_params = [
            params
            for query, params in state["executed"]
            if "insert into decision_runs" in query.lower()
        ][0]
        self.assertEqual(insert_params["id"], created.run_id)
        self.assertEqual(insert_params["platform_account_id"], PLATFORM_ACCOUNT_ID)
        self.assertEqual(insert_params["status"], "approved")
        self.assertEqual(insert_params["credential_source"], "none")
        self.assertEqual(
            insert_params["input_snapshot"].obj["request"]["ticker"],
            "NVDA",
        )
        self.assertEqual(
            insert_params["decision_payload"].obj["trade_call"]["run_id"],
            created.run_id,
        )

    def test_trade_call_and_audit_writes_roll_back_together(self) -> None:
        connection = _AtomicConnection(fail_audit=True)
        pool = PostgresConnectionPool(
            "postgresql://db/stakes",
            DatabasePoolSettings(
                min_size=1,
                max_size=1,
                connection_retry_backoff_seconds=0,
            ),
            connect_factory=lambda _database_url, **_: connection,
        )
        pool.open()

        with self.assertRaisesRegex(RuntimeError, "audit write failed"):
            create_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                store=PostgresTradeCallStore("postgresql://db/stakes", pool=pool),
                audit_store=PostgresAuditEventStore(
                    "postgresql://db/stakes",
                    pool=pool,
                ),
            )

        self.assertEqual(connection.commits, 0)
        self.assertEqual(connection.rollbacks, 1)


class _AtomicConnection:
    def __init__(self, *, fail_audit: bool = False) -> None:
        self.fail_audit = fail_audit
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closes += 1

    def cursor(self) -> "_AtomicCursor":
        return _AtomicCursor(self)


class _AtomicCursor:
    def __init__(self, connection: _AtomicConnection) -> None:
        self.connection = connection

    def __enter__(self) -> "_AtomicCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, _params: object = None) -> None:
        if self.connection.fail_audit and "insert into audit_events" in query.lower():
            raise RuntimeError("audit write failed")


class _CursorStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state
        self._rows: list[tuple[dict[str, object]]] = []

    def __enter__(self) -> "_CursorStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.state["executed"].append((query, params))
        normalized = " ".join(query.lower().split())
        runs = self.state["runs"]

        if "insert into decision_runs" in normalized:
            assert isinstance(params, dict)
            runs[params["id"]] = params["decision_payload"].obj
            self._rows = []
            return

        if (
            normalized.startswith("select decision_payload")
            and "where platform_account_id = %s and id = %s" in normalized
        ):
            platform_account_id, run_id = params
            payload = runs.get(run_id)
            if payload is not None:
                trade_call = payload["trade_call"]
                if trade_call["platform_account_id"] == platform_account_id:
                    self._rows = [(payload,)]
                    return
            self._rows = []
            return

        if (
            normalized.startswith("select decision_payload")
            and "where platform_account_id = %s" in normalized
        ):
            platform_account_id = params[0]
            self._rows = [
                (payload,)
                for payload in runs.values()
                if payload["trade_call"]["platform_account_id"] == platform_account_id
            ]
            return

    def fetchone(self) -> tuple[dict[str, object]] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[dict[str, object]]]:
        return self._rows


class _ConnectionStub:
    def __init__(self, state: dict[str, object]) -> None:
        self.state = state

    def __enter__(self) -> "_ConnectionStub":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self) -> _CursorStub:
        return _CursorStub(self.state)


def _connect_stub(state: dict[str, object]):
    def connect(*_args: object, **_kwargs: object) -> _ConnectionStub:
        return _ConnectionStub(state)

    return connect
