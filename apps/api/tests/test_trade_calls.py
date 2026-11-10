import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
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
from app.market_features import (
    AlpacaTradeCallQuoteGateway,
    MemoryMarketFeatureReader,
    PostgresMarketFeatureReader,
    trade_call_session_clock,
    us_equity_sessions,
)
from app.schemas import CreateTradeCallRequest, RiskPolicyResponse
from app.trade_calls import (
    MemoryTradeCallQueueProducer,
    MemoryTradeCallStore,
    PostgresTradeCallStore,
    TradeCallMarketSources,
    _trade_call_from_decision_payload,
    build_trade_call,
    create_trade_call,
    create_trade_call_paper_preview,
    create_trade_call_submission,
    default_trade_call_market_sources,
    enqueue_trade_call,
    get_trade_call,
    list_trade_calls,
    live_trade_call_market_sources,
    trade_call_decision_id,
    trade_call_job_id,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient
from stakes_market_signals import DailyBar
from stakes_market_signals.setup_fixtures import (
    breakout_base_bars,
    regime_snapshot_fixture,
)
from stakes_market_signals.setups import session_after, static_upcoming_sessions
from stakes_market_signals.trade_call import (
    AccountInputs,
    LatestQuote,
    StoredSnapshot,
    build_stored_inputs,
    feature_row_mapping,
)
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
        self.assertGreaterEqual(result.risk_reward.rr_to_t1, 2)
        self.assertEqual(result.setup_type, "breakout_base")
        self.assertEqual(result.targets[0].basis, "MEASURED_MOVE")
        self.assertEqual(result.event_check.status, "NOT_CONFIGURED")
        self.assertIsNotNone(result.size_hint.shares)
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
        self.assertEqual(result.verification.status, "PASS")
        self.assertEqual(result.targets, [])
        self.assertFalse(result.prompt_actions[0].enabled)
        self.assertIn(
            "TECHNICAL_SETUP_NOT_ACTIONABLE",
            result.verification.blocked_reason_codes,
        )

    def test_demo_results_are_labeled_and_verified_from_fixture_snapshots(
        self,
    ) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA"),
        )

        self.assertEqual(result.as_of, "2026-06-21T15:30:00Z")
        self.assertEqual(result.verification.calculation_reproducibility, "PASS")
        market_sources = [
            source
            for source in result.sources
            if source.field not in {"asset_validation"}
            and source.source != "STAKES_TRADE_CALL_ENGINE"
        ]
        self.assertTrue(market_sources)
        self.assertTrue(
            all(source.source == "DEMO_FIXTURE" for source in market_sources)
        )
        self.assertTrue(
            any("Local demo data" in note for note in result.contrary_thesis)
        )
        market_agent = next(
            output for output in result.agent_outputs if output.role == "market_data"
        )
        self.assertIn("DEMO_FIXTURE_DATA", market_agent.reason_codes)

    def test_rejects_missing_market_data(self) -> None:
        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="TLT"),
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.status, "FAIL")
        self.assertIsNone(result.confidence_score)
        self.assertIsNone(result.score_breakdown)
        self.assertEqual(result.confidence_label, "lower")
        self.assertIsNone(result.risk_label)
        self.assertFalse(result.prompt_actions[0].enabled)
        self.assertEqual(result.verification.failed_items[0].field, "market_data")

    def test_non_demo_mode_rejects_missing_features_without_fixtures(self) -> None:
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
            _live_account_patches(),
            patch(
                "app.trade_calls.default_market_feature_reader",
                return_value=MemoryMarketFeatureReader(),
            ),
        ):
            sources = default_trade_call_market_sources()
            result = build_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
            )

        self.assertIsNone(sources.demo_label)
        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(
            result.verification.blocked_reason_codes,
            ["MARKET_FEATURES_UNAVAILABLE"],
        )
        self.assertEqual(result.verification.failed_items[0].field, "market_data")
        self.assertEqual(result.sources[1].source, "unavailable")
        self.assertNotEqual(result.as_of, "2026-06-21T15:30:00Z")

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
        self.assertEqual(
            result.verification.failed_items[0].field, "avg_dollar_volume_20"
        )
        self.assertIn("STATIC-derived", result.verification.failed_items[0].issue)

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
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False),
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
        payload = dict(envelope["payload"])
        account_inputs = payload.pop("account_inputs")
        self.assertEqual(
            payload,
            {
                "kind": "verified_trade_call",
                "run_id": queued.run_id,
                "ticker": "NVDA",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2.5,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "require_human_approval": True,
                "avoid_earnings_window": True,
            },
        )
        self.assertEqual(
            AccountInputs.from_payload(account_inputs).position_quantity, 0.0
        )
        self.assertEqual(
            account_inputs["risk_policy"]["data_freshness_tolerance_minutes"], 15
        )
        self.assertTrue(account_inputs["risk_policy"]["paper_only"])

        repo_root = Path(__file__).resolve().parents[3]
        worker_environment = os.environ.copy()
        worker_environment["PYTHONPATH"] = ":".join(
            str(path)
            for path in (
                repo_root / "apps" / "worker",
                repo_root / "packages" / "execution-policy",
                repo_root / "packages" / "market-signals",
                repo_root / "packages" / "portfolio-rules",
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

    def test_queued_mode_in_demo_runs_the_labeled_fixture_path(self) -> None:
        producer = MemoryTradeCallQueueProducer()
        notifications = _RecordingNotifications()

        with patch.object(settings, "trade_call_create_mode", "queued"):
            result = create_trade_call_submission(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                account_context=self.account_context,
                queue_producer=producer,
                store=MemoryTradeCallStore(),
                audit_store=MemoryAuditEventStore(),
                notification_producer=notifications,
            )

        self.assertEqual(producer.items, [])
        self.assertEqual(len(notifications.items), 1)
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.final_call, "BUY_CALL")
        self.assertTrue(
            any("Local demo data" in note for note in result.contrary_thesis)
        )

    def test_enqueue_in_demo_marks_the_payload(self) -> None:
        producer = MemoryTradeCallQueueProducer()

        enqueue_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA"),
            queue_producer=producer,
            account_context=self.account_context,
        )

        self.assertIs(producer.items[0][1]["payload"]["demo"], True)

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
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False),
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


class LiveTradeCallTests(unittest.TestCase):
    """Demo mode off: calls are computed from stored feature rows."""

    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False)
        )
        self.stack.enter_context(_live_account_patches(held={"SPY": 10.0}))
        self.addCleanup(self.stack.close)

    def test_live_buy_call_uses_stored_features_and_clock(self) -> None:
        market = _live_market({"NVDA": breakout_bars()})

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "BUY_CALL")
        self.assertEqual(result.as_of, "2026-11-10T14:00:00Z")
        self.assertRegex(
            result.run_id, rf"^tc-{PLATFORM_ACCOUNT_ID}-nvda-20261109-[0-9a-f]{{8}}$"
        )
        self.assertLessEqual(len(result.run_id), 64)
        verification = result.verification
        self.assertEqual(verification.status, "PASS")
        self.assertEqual(verification.data_freshness, "PASS")
        self.assertEqual(verification.source_traceability, "PASS")
        self.assertEqual(verification.calculation_reproducibility, "PASS")
        self.assertEqual(result.missing_inputs, ["earnings_calendar"])
        self.assertIsNone(result.confidence_score)
        self.assertIsNone(result.score_breakdown)
        self.assertEqual(result.confidence_label, "lower")
        self.assertIsNone(result.risk_label)
        risk = next(output for output in result.agent_outputs if output.role == "risk")
        self.assertIn("risk_cohort_insufficient", risk.missing_inputs)
        self.assertTrue(
            any("IEX-derived" in note for note in result.contrary_thesis)
        )
        fields = {source.field: source for source in result.sources}
        for name in ("current_price", "entry_zone", "stop_loss", "targets", "sma_20"):
            self.assertIn(name, fields)
            self.assertEqual(fields[name].feed, "iex")
            self.assertEqual(
                fields[name].provider_request_ids, ["alpaca-x-request-bars-nvda"]
            )
        self.assertEqual(fields["bid_ask"].provider_request_ids, ["alpaca-quote-nvda"])
        self.assertTrue(result.prompt_actions[0].enabled)

    def test_live_default_sources_use_real_clock_and_stored_rows(self) -> None:
        with patch(
            "app.trade_calls.default_market_feature_reader",
            return_value=MemoryMarketFeatureReader(),
        ):
            sources = default_trade_call_market_sources()
            live = live_trade_call_market_sources()

        self.assertIsNone(sources.demo_label)
        self.assertIsInstance(sources.features, MemoryMarketFeatureReader)
        self.assertEqual(sources.features.rows, {})
        self.assertLess(
            abs((live.now() - datetime.now(UTC)).total_seconds()),
            5,
        )

    def test_live_api_create_returns_computed_call(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        market = _live_market({"NVDA": breakout_bars()})

        with patch(
            "app.trade_calls.live_trade_call_market_sources",
            return_value=market,
        ):
            response = client.post(
                f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls",
                json={"ticker": "NVDA", "minimum_dollar_volume": 1_000_000},
            )

        self.assertEqual(response.status_code, 201)
        created = response.json()
        self.assertEqual(created["final_call"], "BUY_CALL")
        self.assertEqual(created["as_of"], "2026-11-10T14:00:00Z")
        detail = client.get(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/trade-calls/{created['run_id']}"
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["sources"], created["sources"])

    def test_stale_features_fail_freshness(self) -> None:
        market = _live_market({"NVDA": breakout_bars(end=date(2026, 11, 6))})

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.data_freshness, "FAIL")
        self.assertEqual(result.verification.calculation_reproducibility, "PASS")
        self.assertIn("MARKET_FEATURES_STALE", result.verification.blocked_reason_codes)
        self.assertIsNone(result.entry_zone)

    def test_stale_quote_fails_freshness(self) -> None:
        market = _live_market(
            {"NVDA": breakout_bars()}, quote_time="2026-11-09T18:00:00Z"
        )

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertIn("QUOTE_STALE", result.verification.blocked_reason_codes)

    def test_hash_mismatch_fails_reproducibility(self) -> None:
        market = _live_market({"NVDA": breakout_bars()})
        row = market.features.rows["NVDA"]  # type: ignore[attr-defined]
        market.features.rows["NVDA"] = replace(  # type: ignore[attr-defined]
            row, input_hash="0" * 64
        )

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.calculation_reproducibility, "FAIL")
        self.assertIn(
            "FEATURE_RECOMPUTE_MISMATCH", result.verification.blocked_reason_codes
        )

    def test_missing_snapshot_fails_reproducibility(self) -> None:
        market = _live_market({"NVDA": breakout_bars()})
        market.features.stored_snapshots.clear()  # type: ignore[attr-defined]

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertIn(
            "INPUT_SNAPSHOT_MISSING", result.verification.blocked_reason_codes
        )

    def test_missing_quote_fails_verification(self) -> None:
        market = replace(_live_market({"NVDA": breakout_bars()}), quotes=_NoQuotes())

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.data_freshness, "FAIL")
        self.assertIn("QUOTE_UNAVAILABLE", result.verification.blocked_reason_codes)
        self.assertEqual(
            [item.field for item in result.verification.failed_items],
            ["provider_request"],
        )

    def test_missing_provider_request_ids_fail_traceability(self) -> None:
        market = _live_market({"NVDA": breakout_bars()}, provider_request_ids=[])

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "DATA_REJECTED")
        self.assertEqual(result.verification.source_traceability, "FAIL")

    def test_exit_signal_requires_a_held_position(self) -> None:
        market = _live_market({"SPY": breakdown_bars(), "QQQ": breakdown_bars()})

        held = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="SPY"), market=market
        )
        not_held = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="QQQ"), market=market
        )

        self.assertEqual(held.final_call, "SELL_CALL")
        self.assertEqual(held.direction, "CASH")
        self.assertEqual(held.targets, [])
        self.assertIsNone(held.risk_reward)
        self.assertEqual(not_held.final_call, "NO_TRADE")
        self.assertIn("NO_POSITION_TO_EXIT", not_held.verification.blocked_reason_codes)

    def test_unreadable_portfolio_never_produces_sell_call(self) -> None:
        market = _live_market({"SPY": breakdown_bars()})

        with patch(
            "app.trade_calls.get_current_portfolio",
            side_effect=HTTPException(status_code=404, detail="NOT_FOUND"),
        ):
            result = build_trade_call(
                PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="SPY"), market=market
            )

        self.assertEqual(result.final_call, "NO_TRADE")
        self.assertIn(
            "POSITION_DATA_UNAVAILABLE", result.verification.blocked_reason_codes
        )
        technical = next(
            output for output in result.agent_outputs if output.role == "technical"
        )
        self.assertEqual(technical.status, "blocked")
        self.assertEqual(technical.missing_inputs, ["account_position"])
        self.assertTrue(
            set(technical.reason_codes) <= set(result.verification.blocked_reason_codes)
        )
        self.assertEqual(result.confidence_label, "lower")

    def test_dollar_volume_threshold_defaults_by_feed_and_maps_share_volume(
        self,
    ) -> None:
        thin = _live_market({"NVDA": breakout_bars(volume_scale=0.001)})
        cases = [
            ({}, "LIQUIDITY_BELOW_MINIMUM"),
            ({"minimum_dollar_volume": 100_000}, None),
            ({"minimum_liquidity": 10_000}, "LIQUIDITY_BELOW_MINIMUM"),
            ({"minimum_liquidity": 10}, None),
        ]
        for overrides, expected in cases:
            with self.subTest(overrides=overrides):
                result = build_trade_call(
                    PLATFORM_ACCOUNT_ID,
                    CreateTradeCallRequest(ticker="NVDA", **overrides),
                    market=thin,
                )
                codes = result.verification.blocked_reason_codes
                if expected is None:
                    self.assertNotIn("LIQUIDITY_BELOW_MINIMUM", codes)
                else:
                    self.assertIn(expected, codes)
                    self.assertEqual(result.final_call, "DATA_REJECTED")

    def test_sync_and_queued_modes_return_identical_payloads(self) -> None:
        market = replace(
            _live_market({"NVDA": breakout_bars()}), run_nonce=lambda: "0parity0"
        )
        request = CreateTradeCallRequest(ticker="NVDA", minimum_rr=2.0)
        account_context = SimpleNamespace(
            actor=SimpleNamespace(user_id="usr-admin"),
            correlation_id="correlation-parity",
            environment="test",
            connected_financial_account_id=None,
            require_platform_account=lambda _requested: None,
        )
        producer = MemoryTradeCallQueueProducer()

        sync = create_trade_call(
            PLATFORM_ACCOUNT_ID,
            request,
            store=MemoryTradeCallStore(),
            audit_store=MemoryAuditEventStore(),
            market=market,
        )
        enqueue_trade_call(
            PLATFORM_ACCOUNT_ID,
            request,
            queue_producer=producer,
            account_context=account_context,  # type: ignore[arg-type]
            market=market,
        )
        envelope = producer.items[0][1]
        features = market.features
        worker_input = {
            "envelope": envelope,
            "rows": {
                symbol: feature_row_mapping(row)
                for symbol, row in features.rows.items()  # type: ignore[attr-defined]
            },
            "snapshots": [
                _snapshot_mapping(snapshot)
                for snapshot in features.stored_snapshots.values()  # type: ignore[attr-defined]
            ],
            "quote": {"bid": QUOTE_BID, "ask": QUOTE_ASK, "timestamp": QUOTE_TIME},
            "now": NOW.isoformat(),
        }

        worker_payload = _run_worker_handler(worker_input)

        self.assertEqual(worker_payload, sync.model_dump(mode="json"))
        self.assertEqual(sync.final_call, "BUY_CALL")
        self.assertIsNotNone(sync.plan_id)
        self.assertEqual(
            sync.valid_until,
            session_after(SESSION.isoformat(), 10, static_upcoming_sessions(NOW)),
        )

    def test_sync_and_queued_modes_share_role_records_and_cohort_labels(
        self,
    ) -> None:
        market = replace(
            _live_market({"NVDA": breakout_bars()}, cohort_symbols=COHORT_SYMBOLS),
            run_nonce=lambda: "0parity0",
        )
        request = CreateTradeCallRequest(ticker="NVDA")
        producer = MemoryTradeCallQueueProducer()

        sync = create_trade_call(
            PLATFORM_ACCOUNT_ID,
            request,
            store=MemoryTradeCallStore(),
            audit_store=MemoryAuditEventStore(),
            market=market,
        )
        enqueue_trade_call(
            PLATFORM_ACCOUNT_ID,
            request,
            queue_producer=producer,
            account_context=_parity_account_context(),  # type: ignore[arg-type]
            market=market,
        )

        worker_payload = _run_worker_handler(
            _worker_input(producer.items[0][1], market)
        )

        self.assertIsNotNone(sync.risk_label)
        self.assertEqual(sync.ranking_columns.cohort_size, len(COHORT_SYMBOLS))
        self.assertEqual(worker_payload, sync.model_dump(mode="json"))

    def test_sync_and_queued_modes_match_on_cohort_read_failure(self) -> None:
        base = _live_market({"NVDA": breakout_bars()})

        class FailingFeatureReader(MemoryMarketFeatureReader):
            def cohort_feature_rows(self, *args, **kwargs):
                raise RuntimeError("Simulated cohort read failure")

        reader = FailingFeatureReader()
        reader.rows = dict(base.features.rows)  # type: ignore[attr-defined]
        reader.stored_snapshots = dict(base.features.stored_snapshots)  # type: ignore[attr-defined]
        market = replace(base, features=reader, run_nonce=lambda: "0parity0")
        request = CreateTradeCallRequest(ticker="NVDA")
        producer = MemoryTradeCallQueueProducer()

        sync = create_trade_call(
            PLATFORM_ACCOUNT_ID,
            request,
            store=MemoryTradeCallStore(),
            audit_store=MemoryAuditEventStore(),
            market=market,
        )
        enqueue_trade_call(
            PLATFORM_ACCOUNT_ID,
            request,
            queue_producer=producer,
            account_context=_parity_account_context(),  # type: ignore[arg-type]
            market=market,
        )

        worker_payload = _run_worker_script(
            WORKER_COHORT_FAILURE_PARITY_SCRIPT,
            _worker_input(producer.items[0][1], market),
        )

        self.assertIsNone(sync.risk_label)
        self.assertIsNone(sync.ranking_columns.cohort_size)
        self.assertEqual(worker_payload, sync.model_dump(mode="json"))

    def test_live_buy_call_with_cohort_reports_labels_and_ranking_columns(
        self,
    ) -> None:
        market = _live_market({"NVDA": breakout_bars()}, cohort_symbols=COHORT_SYMBOLS)

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA"), market=market
        )

        self.assertEqual(result.final_call, "BUY_CALL")
        self.assertEqual(result.confidence_label, "lower")
        self.assertEqual(
            result.confidence_cap.reason_codes, ["EVENT_CHECK_NOT_CONFIGURED"]
        )
        self.assertIsNone(result.confidence_cap.max_score)
        self.assertIn(result.risk_label, {"lower", "moderate", "higher"})
        columns = result.ranking_columns
        self.assertEqual(columns.setup_type, result.setup_type)
        self.assertIsNotNone(columns.setup_type)
        self.assertEqual(columns.cohort_size, len(COHORT_SYMBOLS))
        self.assertEqual(columns.reward_risk_t1, result.risk_reward.rr_to_t1)
        self.assertIsNotNone(columns.atr_pct)
        self.assertIsNotNone(columns.dollar_volume)
        roles = {output.role: output for output in result.agent_outputs}
        self.assertEqual(roles["technical"].proposed_actions[0].action, "buy")
        self.assertEqual(roles["synthesis"].proposed_actions[0].action, "buy")
        self.assertEqual(
            roles["synthesis"].proposed_actions[0].depends_on,
            ["technical-1", "risk-1"],
        )
        self.assertEqual(
            roles["risk"].data_as_of["market_daily_features_cohort_iex"],
            "2026-11-09T21:35:00Z",
        )
        for code in (
            "CONFIDENCE_EVENT_CHECK_NOT_CONFIGURED",
            "CONFIDENCE_IEX_DERIVED_LIQUIDITY",
            "CONFIDENCE_IEX_DERIVED_SPREAD",
        ):
            self.assertIn(code, roles["synthesis"].reason_codes)
        self.assertNotIn("tax", roles)

    def test_policy_block_conflict_is_stated_by_risk_and_synthesis(self) -> None:
        market = _live_market({"NVDA": breakout_bars()})

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA", minimum_dollar_volume=10**12),
            market=market,
        )

        roles = {output.role: output for output in result.agent_outputs}
        self.assertEqual(roles["technical"].proposed_actions[0].action, "buy")
        self.assertEqual(roles["risk"].proposed_actions[0].action, "no-action")
        self.assertIn("LIQUIDITY_BELOW_MINIMUM", roles["risk"].open_questions[0])
        self.assertEqual(
            roles["synthesis"].open_questions,
            [f"risk: {roles['risk'].open_questions[0]}"],
        )
        self.assertEqual(result.confidence_label, "lower")

    def test_exit_call_reports_unrun_tax_review(self) -> None:
        market = _live_market({"SPY": breakdown_bars()})

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="SPY"), market=market
        )

        roles = {output.role: output for output in result.agent_outputs}
        self.assertEqual(result.final_call, "SELL_CALL")
        self.assertEqual(roles["synthesis"].proposed_actions[0].action, "exit")
        self.assertEqual(roles["tax"].status, "conditional")
        self.assertEqual(roles["tax"].missing_inputs, ["tax_lots", "account_activity"])
        self.assertIn("TAX_GATE_NOT_CONFIGURED", roles["tax"].reason_codes)
        self.assertEqual(result.event_check.status, "NOT_CONFIGURED")
        self.assertIsNone(result.confidence_cap)
        self.assertNotIn(
            "CONFIDENCE_EVENT_CHECK_NOT_CONFIGURED", roles["synthesis"].reason_codes
        )
        self.assertFalse(
            any("capped at lower" in note for note in result.contrary_thesis)
        )
        self.assertIn("EVENT_CHECK_NOT_CONFIGURED", roles["risk"].reason_codes)
        self.assertIn("earnings_calendar", roles["risk"].missing_inputs)


class TradeCallQuoteGatewayTests(unittest.TestCase):
    """The API's real quote adapter, against faked Alpaca HTTP responses."""

    def test_requests_configured_feed_and_keeps_alpaca_request_id(self) -> None:
        opener = _FakeUrlopen(QUOTE_RESPONSE, request_id="alpaca-req-123")

        with (
            patch.dict("os.environ", QUOTE_ENV),
            patch("app.market_features.urlopen", opener),
        ):
            quote = AlpacaTradeCallQuoteGateway().fetch_latest_quote("NVDA")

        self.assertIn("feed=sip", opener.urls[0])
        self.assertIn("/v2/stocks/quotes/latest", opener.urls[0])
        self.assertEqual(quote.feed, "sip")
        self.assertEqual(quote.request_id, "alpaca-req-123")
        self.assertEqual(quote.timestamp, QUOTE_RESPONSE["quotes"]["NVDA"]["t"])

    def test_missing_request_id_fails_traceability_honestly(self) -> None:
        opener = _FakeUrlopen(QUOTE_RESPONSE, request_id=None)
        market = _live_market({"NVDA": breakout_bars()})

        with (
            patch.dict("os.environ", QUOTE_ENV),
            patch("app.market_features.urlopen", opener),
            _live_account_patches(),
        ):
            result = build_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                market=replace(market, quotes=AlpacaTradeCallQuoteGateway()),
            )

        bid_ask = next(source for source in result.sources if source.field == "bid_ask")
        self.assertEqual(bid_ask.provider_request_ids, [])
        self.assertEqual(bid_ask.url_or_feed_id, "alpaca:/v2/stocks/quotes/latest")
        self.assertEqual(result.verification.source_traceability, "FAIL")
        self.assertEqual(result.final_call, "DATA_REJECTED")

    def test_missing_quote_timestamp_is_rejected(self) -> None:
        response = {"quotes": {"NVDA": {"bp": QUOTE_BID, "ap": QUOTE_ASK}}}

        with (
            patch.dict("os.environ", QUOTE_ENV),
            patch("app.market_features.urlopen", _FakeUrlopen(response, "req")),
            self.assertRaisesRegex(ValueError, "ALPACA_QUOTE_TIMESTAMP_MISSING"),
        ):
            AlpacaTradeCallQuoteGateway().fetch_latest_quote("NVDA")

    def test_api_and_worker_adapters_parse_the_same_response_identically(
        self,
    ) -> None:
        opener = _FakeUrlopen(QUOTE_RESPONSE, request_id="alpaca-req-123")
        with (
            patch.dict("os.environ", QUOTE_ENV),
            patch("app.market_features.urlopen", opener),
        ):
            api_quote = AlpacaTradeCallQuoteGateway().fetch_latest_quote("NVDA")

        worker = _run_worker_script(
            WORKER_QUOTE_SCRIPT,
            {"response": QUOTE_RESPONSE, "request_id": "alpaca-req-123"},
            extra_env=QUOTE_ENV,
        )

        self.assertEqual(worker["quote"], asdict(api_quote))
        self.assertEqual(worker["url"], opener.urls[0])


class TradeCallRunIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False)
        )
        self.stack.enter_context(_live_account_patches())
        self.addCleanup(self.stack.close)

    def test_same_day_requests_create_separate_runs_in_both_modes(self) -> None:
        market = _live_market({"NVDA": breakout_bars()})
        store = MemoryTradeCallStore()
        producer = MemoryTradeCallQueueProducer()
        account_context = SimpleNamespace(
            actor=SimpleNamespace(user_id="usr-admin"),
            correlation_id="correlation-repeat",
            environment="test",
            connected_financial_account_id=None,
            require_platform_account=lambda _requested: None,
        )

        first, second = (
            create_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                store=store,
                audit_store=MemoryAuditEventStore(),
                market=market,
            )
            for _ in range(2)
        )
        queued = [
            enqueue_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                queue_producer=producer,
                account_context=account_context,  # type: ignore[arg-type]
                market=market,
            )
            for _ in range(2)
        ]

        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual(
            {run.run_id for run in list_trade_calls(PLATFORM_ACCOUNT_ID, store=store)},
            {first.run_id, second.run_id},
        )
        self.assertNotEqual(queued[0].request_key, queued[1].request_key)
        self.assertNotEqual(queued[0].job_id, queued[1].job_id)
        for run_id in (first.run_id, queued[0].run_id):
            self.assertIn("-20261109-", run_id)


class TradeCallIdentifierLengthTests(unittest.TestCase):
    """Every identifier derived from a run ID fits its Postgres column."""

    # Column widths from apps/api/migrations (character varying lengths).
    COLUMN_LIMITS = {
        "decision_runs.id": 64,
        "worker_jobs.id": 64,
        "worker_jobs.request_key": 256,
        "audit_events.id": 64,
        "audit_events.resource_id": 128,
        "notifications.dedupe_key": 160,
        "paper_orders.decision_id": 64,
    }

    def test_worst_case_identifiers_fit_their_columns(self) -> None:
        self.assertEqual(len(PLATFORM_ACCOUNT_ID), 36)
        market = replace(
            _live_market({"GOOGL": breakout_bars()}), run_nonce=lambda: "f" * 8
        )
        account_context = SimpleNamespace(
            actor=SimpleNamespace(user_id="usr-admin"),
            correlation_id="correlation-lengths",
            environment="test",
            connected_financial_account_id=None,
            require_platform_account=lambda _requested: None,
        )
        producer = MemoryTradeCallQueueProducer()
        audit_store = MemoryAuditEventStore()
        notifications = _RecordingNotifications()

        with (
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False),
            _live_account_patches(),
        ):
            queued = enqueue_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="GOOGL"),
                queue_producer=producer,
                account_context=account_context,  # type: ignore[arg-type]
                market=market,
            )
            created = create_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="GOOGL"),
                store=MemoryTradeCallStore(),
                audit_store=audit_store,
                account_context=account_context,  # type: ignore[arg-type]
                notification_producer=notifications,
                market=market,
            )
        with self.assertRaises(HTTPException):
            create_trade_call_paper_preview(
                PLATFORM_ACCOUNT_ID,
                created.run_id,
                store=MemoryTradeCallStore(),
                audit_store=audit_store,
            )
        events = list_audit_events(PLATFORM_ACCOUNT_ID, store=audit_store)

        self.assertEqual(queued.run_id, created.run_id)
        self.assertTrue(created.run_id.endswith("-googl-20261109-ffffffff"))
        identifiers = {
            "decision_runs.id": [created.run_id],
            "worker_jobs.id": [queued.job_id, producer.items[0][1]["job_id"]],
            "worker_jobs.request_key": [queued.request_key],
            "audit_events.id": [event.audit_event_id for event in events],
            "audit_events.resource_id": [event.object_id for event in events],
            "notifications.dedupe_key": [
                notification.dedupe_key  # type: ignore[attr-defined]
                for notification in notifications.items
            ],
            "paper_orders.decision_id": [trade_call_decision_id(created.run_id)],
        }
        for column, values in identifiers.items():
            self.assertTrue(values, column)
            for value in values:
                with self.subTest(column=column, value=value):
                    self.assertLessEqual(len(value), self.COLUMN_LIMITS[column])
        self.assertEqual(queued.job_id, trade_call_job_id(created.run_id))


class PostgresTradeCallStoreTests(unittest.TestCase):
    def test_reads_trade_calls_stored_before_role_records(self) -> None:
        payload = build_trade_call(
            PLATFORM_ACCOUNT_ID, CreateTradeCallRequest(ticker="NVDA")
        ).model_dump(mode="json")
        for key in ("confidence_label", "risk_label", "ranking_columns"):
            payload.pop(key)
        payload["confidence_score"] = 69
        payload["score_breakdown"] = {
            "technical": 30,
            "risk_reward": 10,
            "source_quality": 15,
            "total": 55,
        }
        payload["agent_outputs"] = [
            {
                "role": "verifier",
                "status": "PASS",
                "summary": "Checked session freshness.",
                "reason_codes": [],
            },
            {
                "role": "explanation",
                "status": "NOT_CONFIGURED",
                "summary": "Explanation is constrained.",
                "reason_codes": [],
            },
        ]

        legacy = _trade_call_from_decision_payload(
            {"kind": "verified_trade_call", "trade_call": payload}
        )

        self.assertEqual(legacy.confidence_score, 69)
        self.assertIsNone(legacy.confidence_label)
        self.assertEqual(
            [(record.role, record.status) for record in legacy.agent_outputs],
            [("verifier", "complete"), ("explanation", "conditional")],
        )
        self.assertEqual(legacy.agent_outputs[0].missing_inputs, ["data_as_of"])
        self.assertIn("LEGACY_AGENT_OUTPUT", legacy.agent_outputs[0].reason_codes)

    def test_cohort_reader_queries_shared_fresh_rows_for_the_session(self) -> None:
        executed: list[tuple[str, object]] = []

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_args: object) -> None:
                return None

            def execute(self, query: str, params: object = None) -> None:
                executed.append((query, params))

            def fetchall(self) -> list[dict[str, object]]:
                return []

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *_args: object) -> None:
                return None

            def cursor(self, **_kwargs: object) -> Cursor:
                return Cursor()

        reader = PostgresMarketFeatureReader("postgresql://db/stakes")
        with patch("app.market_features.psycopg.connect", return_value=Connection()):
            rows = reader.cohort_feature_rows(
                "2026-11-09",
                "iex",
                ["AAPL", "SPY"],
                provider="ALPACA",
                adjustment="all",
            )

        self.assertEqual(rows, [])
        query, params = executed[0]
        normalized = " ".join(query.split())
        self.assertIn("platform_account_id is null", normalized)
        self.assertIn("data_status = 'fresh'", normalized)
        self.assertIn("and provider = %s and adjustment = %s", normalized)
        self.assertEqual(
            params, ("2026-11-09", "iex", "ALPACA", "all", ["AAPL", "SPY"])
        )

    def test_cohort_read_error_degrades_to_null_risk_label(self) -> None:
        """I-2 API path: cohort read error yields null risk label."""

        class FailingFeatureReader(MemoryMarketFeatureReader):
            def cohort_feature_rows(self, *args, **kwargs):
                raise RuntimeError("Simulated cohort read failure")

        reader = FailingFeatureReader()
        row, snapshots = build_stored_inputs(
            symbol="NVDA",
            bars=breakout_bars(),
            benchmark_bars=breakout_bars(),
            provider="ALPACA",
            feed="iex",
            provider_request_ids=["alpaca-req"],
            request_fingerprint="alpaca-nvda",
            computed_at=datetime(2026, 11, 9, 21, 35, tzinfo=UTC),
        )
        reader.rows["NVDA"] = row
        reader.stored_snapshots.update(snapshots)

        sources = TradeCallMarketSources(
            now=lambda: NOW,
            features=reader,
            quotes=_StaticQuotes(QUOTE_TIME),
            session_clock=trade_call_session_clock,
        )

        result = build_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA"),
            market=sources,
        )

        self.assertIsNone(result.risk_label)
        risk_role = next(
            r for r in result.agent_outputs if r.role == "risk"
        )
        self.assertIn("risk_cohort", risk_role.missing_inputs)
        self.assertIn(
            "RISK_COHORT_READ_FAILED", risk_role.reason_codes
        )
        self.assertIn("cohort read failed", risk_role.summary)
        self.assertIsNone(result.ranking_columns.cohort_size)
        self.assertIn(result.final_call, ["BUY_CALL", "NO_TRADE"])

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


SESSION = date(2026, 11, 9)
COHORT_SYMBOLS = (
    "AAPL",
    "ABBV",
    "ABT",
    "ACN",
    "ADBE",
    "AMAT",
    "AMD",
    "AMZN",
    "AVGO",
    "BAC",
    "CAT",
)
# 09:00 US/Eastern on the next session: the latest completed session is SESSION.
NOW = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)
QUOTE_TIME = "2026-11-09T20:59:59.123456789Z"
QUOTE_BID = 209.15
QUOTE_ASK = 209.25


def sessions(count: int, end: date = SESSION) -> list[str]:
    days = us_equity_sessions(end - timedelta(days=count * 2), end)
    return [day.isoformat() for day, _open, _close in days[-count:]]


def breakout_bars(
    end: date = SESSION,
    count: int = 260,
    *,
    volume_scale: float = 1.0,
) -> list[DailyBar]:
    return breakout_base_bars(
        sessions(count, end), volume=int(1_000_000 * volume_scale)
    )


def breakdown_bars(end: date = SESSION, count: int = 260) -> list[DailyBar]:
    days = sessions(count, end)
    bars = []
    for index, day in enumerate(days[:-1]):
        close = 300 - 0.4 * index
        bars.append(DailyBar(day, close, close + 0.5, close - 0.5, close, 1_000_000))
    previous = bars[-1].close
    close = previous - 6
    bars.append(
        DailyBar(days[-1], previous, previous + 0.5, close - 0.5, close, 3_000_000)
    )
    return bars


class _StaticQuotes:
    def __init__(self, timestamp: str = QUOTE_TIME) -> None:
        self.timestamp = timestamp

    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        return LatestQuote(
            bid=QUOTE_BID,
            ask=QUOTE_ASK,
            timestamp=self.timestamp,
            request_id=f"alpaca-quote-{symbol.lower()}",
            provider="ALPACA",
            feed="iex",
        )


class _RecordingNotifications:
    def __init__(self) -> None:
        self.items: list[object] = []

    def enqueue(self, notification: object) -> bool:
        self.items.append(notification)
        return True


class _NoQuotes:
    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        raise ValueError("ALPACA_MARKET_DATA_CREDENTIALS_REQUIRED")


def _live_market(
    bars_by_symbol: dict[str, list[DailyBar]],
    *,
    quote_time: str = QUOTE_TIME,
    provider_request_ids: list[str] | None = None,
    cohort_symbols: tuple[str, ...] = (),
) -> TradeCallMarketSources:
    reader = MemoryMarketFeatureReader()
    bars_by_symbol = {
        **{
            symbol: breakout_bars(volume_scale=1 + index)
            for index, symbol in enumerate(cohort_symbols)
        },
        **bars_by_symbol,
    }
    for symbol, bars in bars_by_symbol.items():
        row, snapshots = build_stored_inputs(
            symbol=symbol,
            bars=bars,
            benchmark_bars=breakout_bars(end=date.fromisoformat(bars[-1].session_date)),
            provider="ALPACA",
            feed="iex",
            provider_request_ids=(
                provider_request_ids
                if provider_request_ids is not None
                else [f"alpaca-x-request-bars-{symbol.lower()}"]
            ),
            request_fingerprint=f"alpaca-bars-{symbol.lower()}",
            computed_at=datetime(2026, 11, 9, 21, 35, tzinfo=UTC),
        )
        reader.rows[symbol] = row
        reader.stored_snapshots.update(snapshots)
    return TradeCallMarketSources(
        now=lambda: NOW,
        features=reader,
        quotes=_StaticQuotes(quote_time),
        session_clock=trade_call_session_clock,
        regime=regime_snapshot_fixture,
    )


@contextmanager
def _live_account_patches(held: dict[str, float] | None = None):
    policy = RiskPolicyResponse(
        platform_account_id=PLATFORM_ACCOUNT_ID,
        no_margin=True,
        no_shorting=True,
        no_options=True,
        paper_only=True,
        cash_buffer_pct=5,
        max_single_position_pct=10,
        max_strategy_allocation_pct=50,
        data_freshness_tolerance_minutes=15,
        confidence_threshold=40,
    )
    portfolio = SimpleNamespace(
        as_of="2026-11-10T13:55:00Z",
        holdings=[
            SimpleNamespace(holding_type="stock", symbol=symbol, quantity=quantity)
            for symbol, quantity in (held or {}).items()
        ],
    )
    asset = SimpleNamespace(
        validated_at="2026-11-10T13:59:00Z",
        request_metadata=SimpleNamespace(request_id="alpaca-assets-paper-req"),
    )
    with (
        patch("app.trade_calls.validate_asset", return_value=asset),
        patch("app.trade_calls.get_risk_policy", return_value=policy),
        patch("app.trade_calls.get_current_portfolio", return_value=portfolio),
    ):
        yield


def _snapshot_mapping(snapshot: StoredSnapshot) -> dict[str, object]:
    from stakes_market_signals import canonical_series

    return {
        "snapshot_hash": snapshot.snapshot_hash,
        "provider": snapshot.provider,
        "feed": snapshot.feed,
        "adjustment": snapshot.adjustment,
        "symbol": snapshot.symbol,
        "bars": canonical_series(snapshot.bars),
    }


def _parity_account_context() -> SimpleNamespace:
    return SimpleNamespace(
        actor=SimpleNamespace(user_id="usr-admin"),
        correlation_id="correlation-parity",
        environment="test",
        connected_financial_account_id=None,
        require_platform_account=lambda _requested: None,
    )


def _worker_input(
    envelope: dict[str, object], market: TradeCallMarketSources
) -> dict[str, object]:
    features = market.features
    return {
        "envelope": envelope,
        "rows": {
            symbol: feature_row_mapping(row)
            for symbol, row in features.rows.items()  # type: ignore[attr-defined]
        },
        "snapshots": [
            _snapshot_mapping(snapshot)
            for snapshot in features.stored_snapshots.values()  # type: ignore[attr-defined]
        ],
        "quote": {"bid": QUOTE_BID, "ask": QUOTE_ASK, "timestamp": QUOTE_TIME},
        "now": NOW.isoformat(),
    }


WORKER_PARITY_SCRIPT = """
import json, sys
from datetime import datetime
from app.jobs import parse_worker_job
from app.market_calendar import MarketCalendar
from app.trade_calls import (
    MemoryTradeCallMarketInputs, MemoryTradeCallResultStore, VerifiedTradeCallHandler,
)
from stakes_market_signals.setup_fixtures import regime_snapshot_fixture
from stakes_market_signals.trade_call import (
    LatestQuote, feature_row_from_mapping, snapshot_from_mapping,
)

data = json.load(sys.stdin)
envelope = parse_worker_job(json.dumps(data["envelope"]))
inputs = MemoryTradeCallMarketInputs(
    rows={k: feature_row_from_mapping(v) for k, v in data["rows"].items()},
    stored_snapshots={
        s["snapshot_hash"]: snapshot_from_mapping(s) for s in data["snapshots"]
    },
)
quote = data["quote"]

class Quotes:
    def fetch_latest_quote(self, symbol):
        return LatestQuote(
            bid=quote["bid"], ask=quote["ask"], timestamp=quote["timestamp"],
            request_id=f"alpaca-quote-{symbol.lower()}", provider="ALPACA",
            feed="iex", source="ALPACA_LATEST_QUOTE",
        )

store = MemoryTradeCallResultStore()
now = datetime.fromisoformat(data["now"])
class Regimes:
    def regime(self, session_date):
        return regime_snapshot_fixture(session_date)

VerifiedTradeCallHandler(
    inputs=inputs, quotes=Quotes(), calendar=MarketCalendar(), store=store,
    max_attempts=3, now=lambda: now, regimes=Regimes(),
)(envelope)
run = store.runs[envelope.payload["run_id"]]
print(json.dumps(run["decision_payload"]["trade_call"]))
"""

WORKER_COHORT_FAILURE_PARITY_SCRIPT = """
import json, sys
from datetime import datetime
from app.jobs import parse_worker_job
from app.market_calendar import MarketCalendar
from app.trade_calls import (
    MemoryTradeCallMarketInputs, MemoryTradeCallResultStore, VerifiedTradeCallHandler,
)
from stakes_market_signals.setup_fixtures import regime_snapshot_fixture
from stakes_market_signals.trade_call import (
    LatestQuote, feature_row_from_mapping, snapshot_from_mapping,
)

data = json.load(sys.stdin)
envelope = parse_worker_job(json.dumps(data["envelope"]))

class FailingMarketInputs(MemoryTradeCallMarketInputs):
    def cohort_feature_rows(self, *args, **kwargs):
        raise RuntimeError("Simulated cohort read failure")

inputs = FailingMarketInputs(
    rows={k: feature_row_from_mapping(v) for k, v in data["rows"].items()},
    stored_snapshots={
        s["snapshot_hash"]: snapshot_from_mapping(s) for s in data["snapshots"]
    },
)
quote = data["quote"]

class Quotes:
    def fetch_latest_quote(self, symbol):
        return LatestQuote(
            bid=quote["bid"], ask=quote["ask"], timestamp=quote["timestamp"],
            request_id=f"alpaca-quote-{symbol.lower()}", provider="ALPACA",
            feed="iex", source="ALPACA_LATEST_QUOTE",
        )

class Regimes:
    def regime(self, session_date):
        return regime_snapshot_fixture(session_date)

store = MemoryTradeCallResultStore()
now = datetime.fromisoformat(data["now"])
VerifiedTradeCallHandler(
    inputs=inputs, quotes=Quotes(), calendar=MarketCalendar(), store=store,
    max_attempts=3, now=lambda: now, regimes=Regimes(),
)(envelope)
run = store.runs[envelope.payload["run_id"]]
print(json.dumps(run["decision_payload"]["trade_call"]))
"""


def _run_worker_handler(worker_input: dict[str, object]) -> dict[str, object]:
    return _run_worker_script(WORKER_PARITY_SCRIPT, worker_input)


def _run_worker_script(
    script: str,
    worker_input: dict[str, object],
    *,
    extra_env: dict[str, str] | None = None,
) -> dict[str, object]:
    repo_root = Path(__file__).resolve().parents[3]
    environment = {**os.environ, **(extra_env or {})}
    environment["PYTHONPATH"] = ":".join(
        str(repo_root / path)
        for path in (
            "apps/worker",
            "packages/execution-policy",
            "packages/market-signals",
            "packages/notifications",
            "packages/portfolio-rules",
            "packages/runtime-config",
        )
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        input=json.dumps(worker_input),
        text=True,
        capture_output=True,
        env=environment,
        cwd=repo_root,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


QUOTE_ENV = {
    "ALPACA_MARKET_DATA_API_KEY": "test-key",
    "ALPACA_MARKET_DATA_API_SECRET": "test-secret",
    "ALPACA_MARKET_DATA_FEED": "sip",
}
QUOTE_RESPONSE = {
    "quotes": {
        "NVDA": {"bp": QUOTE_BID, "ap": QUOTE_ASK, "t": QUOTE_TIME},
    }
}


class _FakeReply(io.BytesIO):
    def __init__(self, body: bytes, headers: dict[str, str]) -> None:
        super().__init__(body)
        self.headers = headers


class _FakeUrlopen:
    def __init__(self, payload: object, request_id: str | None) -> None:
        self.payload = payload
        self.request_id = request_id
        self.urls: list[str] = []

    def __call__(self, request: object, timeout: float | None = None) -> _FakeReply:
        self.urls.append(request.full_url)  # type: ignore[attr-defined]
        headers = {"X-Request-ID": self.request_id} if self.request_id else {}
        return _FakeReply(json.dumps(self.payload).encode(), headers)


WORKER_QUOTE_SCRIPT = """
import io, json, sys
from dataclasses import asdict
from unittest.mock import patch
from app.trade_calls import AlpacaLatestQuoteGateway

data = json.load(sys.stdin)
urls = []

class Reply(io.BytesIO):
    headers = {"X-Request-ID": data["request_id"]}

def fake_urlopen(request, timeout=None):
    urls.append(request.full_url)
    return Reply(json.dumps(data["response"]).encode())

with patch("app.trade_calls.urlopen", fake_urlopen):
    quote = AlpacaLatestQuoteGateway().fetch_latest_quote("NVDA")
print(json.dumps({"quote": asdict(quote), "url": urls[0]}))
"""
