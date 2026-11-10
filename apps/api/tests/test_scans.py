import unittest
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.account_context import clear_current_account_context
from app.audit_events import MemoryAuditEventStore, reset_audit_event_store
from app.auth import AuthContext
from app.config import settings
from app.identity import resolve_account_context
from app.main import app
from app.scans import (
    MemoryScanRunStore,
    create_scan_submission,
    get_scan_run,
    reset_scan_run_store,
    scan_run_from_row,
)
from app.schemas import CreateScanRequest, ScanRunResponse
from app.trade_calls import MemoryTradeCallQueueProducer, build_trade_call
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from stakes_market_signals import DailyBar
from stakes_market_signals.regime import compute_regime_snapshot
from stakes_market_signals.scan import market_scan_run_id
from stakes_market_signals.setup_fixtures import regime_snapshot_fixture
from stakes_market_signals.trade_call import SessionClock
from test_trade_calls import (
    PLATFORM_ACCOUNT_ID,
    _live_account_patches,
    _live_market,
    _run_worker_script,
    breakout_bars,
    sessions,
)

SESSION = "2026-11-09"
NOW = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)
CLIENT_HEADERS = {"Authorization": "Bearer local-test-token"}


def completed_run(run: ScanRunResponse) -> ScanRunResponse:
    return ScanRunResponse.model_validate(
        {
            **run.model_dump(),
            "status": "completed",
            "universe_size": 72,
            "universe_sources": {"universe_id": "platform_default", "watchlist": []},
            "feed": "iex",
            "regime": "neutral",
            "regime_inputs_hash": "a" * 64,
            "filters": {"min_close": 10.0},
            "match_count": 1,
            "exclusions": [
                {
                    "symbol": "KO",
                    "reason_code": "NO_SETUP",
                    "detail": "BASE_NOT_FOUND",
                    "value": None,
                }
            ],
            "candidates": [
                {
                    "rank": 1,
                    "symbol": "MSFT",
                    "setup_present": True,
                    "setup_type": "pullback_trend",
                    "rs_spy_60": 8.1,
                    "rs_spy_60_percentile": 90.0,
                    "reward_risk_to_t1": 2.68,
                    "atr_pct": 1.05,
                    "avg_dollar_volume_20": 122_575_000.0,
                    "event_flag": "NOT_CONFIGURED",
                    "close": 123.0,
                    "entry_low": 122.7,
                    "entry_high": 123.15,
                    "invalidation_price": 119.4,
                    "feed": "iex",
                    "liquidity_basis": "IEX-derived; provisional until calibrated",
                }
            ],
            "finalists": ["MSFT"],
            "fan_out": [
                {
                    "symbol": "MSFT",
                    "status": "enqueued",
                    "reason_code": None,
                    "run_id": "tc-x",
                    "job_id": "job-tc-x",
                    "request_key": f"{PLATFORM_ACCOUNT_ID}:{run.scan_run_id}:MSFT",
                }
            ],
            "started_at": "2026-11-10T14:00:05Z",
            "completed_at": "2026-11-10T14:00:09Z",
        }
    )


class ScanSubmissionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        settings.auth_mode = "local"
        reset_audit_event_store()
        reset_scan_run_store()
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
        self.session_patch = patch(
            "app.scans.trade_call_session_clock",
            return_value=SessionClock(SESSION, None, False),
        )
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        self.regime_patch = patch(
            "app.market_regime.default_regime_reader",
            return_value=regime_snapshot_fixture,
        )
        self.regime_patch.start()
        self.addCleanup(self.regime_patch.stop)

    def tearDown(self) -> None:
        clear_current_account_context()
        settings.auth_mode = self.original_auth_mode

    def submit(self, request: CreateScanRequest, **kwargs):
        values = {
            "store": MemoryScanRunStore(),
            "queue_producer": MemoryTradeCallQueueProducer(),
            "audit_store": MemoryAuditEventStore(),
            "account_context": self.account_context,
            "now": lambda: NOW,
        }
        values.update(kwargs)
        return create_scan_submission(PLATFORM_ACCOUNT_ID, request, **values), values

    def test_default_request_uses_the_scheduled_request_key(self) -> None:
        response, used = self.submit(CreateScanRequest())

        self.assertEqual(response.session_date, SESSION)
        self.assertEqual(response.status, "queued")
        self.assertEqual(
            response.request_key, f"{PLATFORM_ACCOUNT_ID}:market-scan:{SESSION}"
        )
        self.assertEqual(
            response.scan_run_id,
            market_scan_run_id(
                PLATFORM_ACCOUNT_ID,
                session_date=SESSION,
                universe_id="platform_default",
                max_finalists=10,
                filter_overrides={},
            ),
        )
        queue_name, envelope = used["queue_producer"].items[0]
        self.assertEqual(queue_name, "stakes:market_scan")
        self.assertEqual(envelope["job_name"], "market_scan")
        self.assertEqual(envelope["requested_by_user_id"], "usr-admin")
        self.assertEqual(
            envelope["payload"],
            {
                "session_date": SESSION,
                "universe_id": "platform_default",
                "max_finalists": 10,
            },
        )
        stored = used["store"].get(PLATFORM_ACCOUNT_ID, response.scan_run_id)
        self.assertEqual(stored.status, "queued")
        audit = used["audit_store"].list_for_account(PLATFORM_ACCOUNT_ID)
        self.assertEqual([event.action for event in audit], ["market_scan.requested"])
        self.assertEqual(audit[0].object_type, "scan_run")

    def test_resubmission_is_idempotent_and_reports_the_stored_status(self) -> None:
        store = MemoryScanRunStore()
        first, _ = self.submit(CreateScanRequest(), store=store)
        store.save(completed_run(store.get(PLATFORM_ACCOUNT_ID, first.scan_run_id)))

        second, _ = self.submit(CreateScanRequest(), store=store)

        self.assertEqual(second.scan_run_id, first.scan_run_id)
        self.assertEqual(second.status, "completed")
        self.assertEqual(len(store.runs), 1)

    def test_overrides_get_their_own_run_and_request_key(self) -> None:
        response, used = self.submit(
            CreateScanRequest(
                session_date="2026-11-06",
                max_finalists=5,
                filter_overrides={"min_close": 25, "max_atr_pct": 6},
            )
        )

        self.assertEqual(
            response.request_key,
            f"{PLATFORM_ACCOUNT_ID}:market-scan:2026-11-06:{response.scan_run_id}",
        )
        self.assertEqual(
            response.filter_overrides, {"min_close": 25.0, "max_atr_pct": 6.0}
        )
        payload = used["queue_producer"].items[0][1]["payload"]
        self.assertEqual(
            payload["filter_overrides"], {"min_close": 25, "max_atr_pct": 6}
        )
        self.assertEqual(payload["max_finalists"], 5)

    def test_rejects_relaxed_filters_and_incomplete_sessions(self) -> None:
        for overrides in (
            {"min_close": 5},
            {"min_atr_pct": 0.5},
            {"max_atr_pct": 9},
            {"min_atr_pct": 6, "max_atr_pct": 3},
            {"sma_200": None},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValidationError):
                    CreateScanRequest(filter_overrides=overrides)
        with self.assertRaises(ValidationError):
            CreateScanRequest(max_finalists=26)
        with self.assertRaises(ValidationError):
            CreateScanRequest(universe_id="everything")
        with self.assertRaises(HTTPException) as error:
            self.submit(CreateScanRequest(session_date="2026-11-10"))
        self.assertEqual(error.exception.detail, "MARKET_SESSION_NOT_COMPLETED")

    def test_manual_scan_before_ingestion_is_refused_and_leaves_the_slot(
        self,
    ) -> None:
        store = MemoryScanRunStore()
        producer = MemoryTradeCallQueueProducer()
        audit_store = MemoryAuditEventStore()
        ingested: dict[str, object] = {}

        with self.assertRaises(HTTPException) as error:
            self.submit(
                CreateScanRequest(),
                store=store,
                queue_producer=producer,
                audit_store=audit_store,
                regime_reader=ingested.get,
            )

        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(error.exception.detail, "MARKET_DATA_NOT_READY")
        self.assertEqual(producer.items, [])
        self.assertEqual(store.runs, {})
        self.assertEqual(audit_store.list_for_account(PLATFORM_ACCOUNT_ID), [])

        ingested[SESSION] = regime_snapshot_fixture(SESSION)
        response, _ = self.submit(
            CreateScanRequest(),
            store=store,
            queue_producer=producer,
            audit_store=audit_store,
            regime_reader=ingested.get,
        )

        self.assertEqual(response.status, "queued")
        self.assertEqual(
            response.request_key, f"{PLATFORM_ACCOUNT_ID}:market-scan:{SESSION}"
        )
        self.assertEqual(len(producer.items), 1)

    def test_unknown_or_foreign_scan_is_not_found(self) -> None:
        store = MemoryScanRunStore()
        response, _ = self.submit(CreateScanRequest(), store=store)

        with self.assertRaises(HTTPException) as error:
            get_scan_run(PLATFORM_ACCOUNT_ID, "scan-missing", store=store)
        self.assertEqual(error.exception.status_code, 404)
        with self.assertRaises(HTTPException):
            get_scan_run("other-account", response.scan_run_id, store=store)

    def test_scan_routes_queue_list_and_detail(self) -> None:
        producer = MemoryTradeCallQueueProducer()
        client = TestClient(app, headers=CLIENT_HEADERS)

        with patch(
            "app.scans.default_trade_call_queue_producer", return_value=producer
        ):
            created = client.post(f"/accounts/{PLATFORM_ACCOUNT_ID}/scans", json={})
        self.assertEqual(created.status_code, 202, created.text)
        body = created.json()
        self.assertEqual(body["status"], "queued")
        self.assertEqual(len(producer.items), 1)

        detail = client.get(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/scans/{body['scan_run_id']}"
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["status"], "queued")

        from app.scans import _memory_scan_run_store

        _memory_scan_run_store.save(
            completed_run(
                _memory_scan_run_store.get(PLATFORM_ACCOUNT_ID, body["scan_run_id"])
            )
        )
        listed = client.get(f"/accounts/{PLATFORM_ACCOUNT_ID}/scans")
        self.assertEqual(listed.status_code, 200)
        run = listed.json()[0]
        self.assertEqual(run["scan_run_id"], body["scan_run_id"])
        self.assertEqual(run["regime"], "neutral")
        self.assertEqual(run["finalists"], ["MSFT"])
        self.assertEqual(run["candidates"][0]["rs_spy_60_percentile"], 90.0)
        self.assertEqual(run["exclusions"][0]["reason_code"], "NO_SETUP")

        missing = client.get(f"/accounts/{PLATFORM_ACCOUNT_ID}/scans/scan-missing")
        self.assertEqual(missing.status_code, 404)
        invalid = client.post(
            f"/accounts/{PLATFORM_ACCOUNT_ID}/scans",
            json={"filter_overrides": {"min_close": 1}},
        )
        self.assertEqual(invalid.status_code, 422)


class ScanRowMappingTests(unittest.TestCase):
    def test_database_row_maps_to_response(self) -> None:
        run = scan_run_from_row(
            {
                "id": "scan-abc",
                "platform_account_id": PLATFORM_ACCOUNT_ID,
                "session_date": date(2026, 11, 9),
                "universe_id": "platform_default",
                "universe_size": None,
                "universe_sources": {},
                "feed": None,
                "regime": None,
                "regime_inputs_hash": None,
                "max_finalists": 10,
                "filter_overrides": {},
                "filters": {},
                "match_count": None,
                "exclusions": [],
                "candidates": [],
                "finalists": None,
                "fan_out": [],
                "status": "queued",
                "error_code": None,
                "started_at": None,
                "completed_at": None,
                "created_at": datetime(2026, 11, 10, 14, 0, tzinfo=UTC),
            }
        )

        self.assertEqual(run.scan_run_id, "scan-abc")
        self.assertEqual(run.session_date, "2026-11-09")
        self.assertEqual(run.created_at, "2026-11-10T14:00:00Z")
        self.assertEqual(run.finalists, [])


class SyncTradeCallRegimeTests(unittest.TestCase):
    def test_sync_trade_call_applies_the_session_regime(self) -> None:
        bars = [
            DailyBar(day, close, close + 0.5, close - 0.5, close, 1_000_000)
            for day, close in zip(
                sessions(300),
                [400.0 - 0.3 * index for index in range(300)],
                strict=True,
            )
        ]
        snapshot = compute_regime_snapshot(
            session_date=SESSION,
            feed="iex",
            spy_bars=bars,
            breadth_rows=[("AAA", 8.0, 10.0)],
            computed_at="2026-11-09T21:45:00Z",
        )
        market = replace(
            _live_market({"NVDA": breakout_bars()}),
            regime=lambda session: snapshot if session == SESSION else None,
        )

        with (
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False),
            _live_account_patches(),
        ):
            from app.schemas import CreateTradeCallRequest

            result = build_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                market=market,
            )
            risk_on = build_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                market=_live_market({"NVDA": breakout_bars()}),
            )
            unconfigured = build_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                market=replace(
                    _live_market({"NVDA": breakout_bars()}),
                    regime=lambda _session: None,
                ),
            )

        self.assertEqual(snapshot.regime, "risk_off")
        self.assertEqual(result.regime, "risk_off")
        self.assertEqual(result.final_call, "NO_TRADE")
        self.assertIn("REGIME_RISK_OFF", result.verification.blocked_reason_codes)
        self.assertEqual(risk_on.regime, "risk_on")
        self.assertEqual(risk_on.final_call, "BUY_CALL")
        self.assertEqual(unconfigured.regime, "not_configured")
        self.assertEqual(unconfigured.final_call, "NO_TRADE")
        self.assertIn("market_regime", unconfigured.missing_inputs)
        self.assertNotIn("market_regime", risk_on.missing_inputs)


WORKER_FAN_OUT_SCRIPT = """
import json, sys
from datetime import datetime
from app.jobs import parse_worker_job
from app.market_scan import (
    AssetValidation, PortfolioHolding, PortfolioView, ScanAccountContext,
    build_finalist_trade_call_job, build_market_scan_job, finalist_account_inputs,
)

data = json.load(sys.stdin)

class Assets:
    def validate(self, symbol):
        return AssetValidation(data["asset_validated_at"], data["asset_request_id"])

portfolio = data["portfolio"]
context = ScanAccountContext(
    settings={},
    portfolio=PortfolioView(
        as_of=portfolio["as_of"],
        total_equity=portfolio["total_equity"],
        cash_balance=portfolio["cash_balance"],
        holdings=tuple(
            PortfolioHolding(item["symbol"], item["quantity"], item["market_value"])
            for item in portfolio["holdings"]
        ),
    ),
    risk_policy=None,
)
resolved = finalist_account_inputs(
    data["symbol"], context, Assets(), now=datetime.fromisoformat(data["now"])
)
scan = parse_worker_job(json.dumps(build_market_scan_job(
    platform_account_id=data["platform_account_id"],
    session_date=data["session_date"],
    universe_id="platform_default",
)))
job = build_finalist_trade_call_job(
    scan, scan_run_id="scan-parity", session_date=data["session_date"],
    symbol=data["symbol"], account_inputs=resolved.inputs,
)
print(json.dumps({
    "risk_policy_source": resolved.risk_policy_source,
    "account_inputs": resolved.inputs.as_payload(),
    "job": job,
}))
"""


class ScanFanOutParityTests(unittest.TestCase):
    """Scan finalists resolve inputs and jobs exactly as API trade calls do."""

    def test_default_policy_account_matches_the_api_enqueue_path(self) -> None:
        from app.operations import MemoryOperationsStore, get_risk_policy
        from app.schemas import CreateTradeCallRequest
        from app.trade_calls import (
            MemoryTradeCallQueueProducer,
            enqueue_trade_call,
            trade_call_job_id,
        )

        with patch(
            "app.identity.get_current_auth_context",
            return_value=AuthContext(
                user_id="usr-admin",
                email="admin@stakes.example.com",
                role="authenticated",
                claims={"sub": "usr-admin"},
            ),
        ):
            default_policy = get_risk_policy(
                PLATFORM_ACCOUNT_ID, store=MemoryOperationsStore()
            )
        holdings = [
            {"symbol": "NVDA", "quantity": 10.0, "market_value": 2_000.0},
        ]
        portfolio = SimpleNamespace(
            as_of="2026-11-10T13:55:00Z",
            total_equity=100_000.0,
            cash_balance=40_000.0,
            holdings=[
                SimpleNamespace(holding_type="stock", **holding) for holding in holdings
            ],
        )
        asset = SimpleNamespace(
            validated_at="2026-11-10T13:59:00Z",
            request_metadata=SimpleNamespace(request_id="alpaca-assets-paper-req"),
        )
        producer = MemoryTradeCallQueueProducer()
        account_context = SimpleNamespace(
            actor=SimpleNamespace(user_id="system"),
            correlation_id="correlation-parity",
            environment="worker",
            connected_financial_account_id=None,
            require_platform_account=lambda _requested: None,
        )
        with (
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False),
            patch("app.trade_calls.validate_asset", return_value=asset),
            patch("app.trade_calls.get_risk_policy", return_value=default_policy),
            patch("app.trade_calls.get_current_portfolio", return_value=portfolio),
        ):
            enqueue_trade_call(
                PLATFORM_ACCOUNT_ID,
                CreateTradeCallRequest(ticker="NVDA"),
                queue_producer=producer,
                account_context=account_context,  # type: ignore[arg-type]
                market=_live_market({"NVDA": breakout_bars()}),
            )
        api_envelope = producer.items[0][1]

        worker = _run_worker_script(
            WORKER_FAN_OUT_SCRIPT,
            {
                "platform_account_id": PLATFORM_ACCOUNT_ID,
                "session_date": SESSION,
                "symbol": "NVDA",
                "now": NOW.isoformat(),
                "asset_validated_at": asset.validated_at,
                "asset_request_id": asset.request_metadata.request_id,
                "portfolio": {
                    "as_of": portfolio.as_of,
                    "total_equity": portfolio.total_equity,
                    "cash_balance": portfolio.cash_balance,
                    "holdings": holdings,
                },
            },
        )

        self.assertEqual(default_policy.max_strategy_allocation_pct, 10.0)
        self.assertEqual(worker["risk_policy_source"], "RISK_POLICY_DEFAULT")
        self.assertEqual(
            worker["account_inputs"], api_envelope["payload"]["account_inputs"]
        )
        sizing = worker["account_inputs"]["sizing"]
        self.assertEqual(sizing["strategy_allocation_limit_pct"], 10.0)
        self.assertEqual(sizing["strategy_remaining_budget_value"], 8_000.0)
        job = worker["job"]
        worker_payload = dict(job["payload"])
        self.assertEqual(worker_payload.pop("scan_run_id"), "scan-parity")
        self.assertNotEqual(worker_payload.pop("run_id"), None)
        api_payload = dict(api_envelope["payload"])
        api_payload.pop("run_id")
        self.assertEqual(worker_payload, api_payload)
        self.assertEqual(job["job_id"], trade_call_job_id(job["payload"]["run_id"]))
        self.assertLessEqual(len(job["job_id"]), 64)
        self.assertEqual(set(job), set(api_envelope))

    def test_request_defaults_and_strategy_limits_are_the_shared_ones(self) -> None:
        from app import risk
        from app.schemas import CreateTradeCallRequest
        from stakes_market_signals import strategy_limits, trade_call_enqueue

        request = CreateTradeCallRequest(ticker="NVDA")

        self.assertEqual(request.minimum_rr, trade_call_enqueue.DEFAULT_MINIMUM_RR)
        self.assertEqual(
            request.risk_per_trade_pct, trade_call_enqueue.DEFAULT_RISK_PER_TRADE_PCT
        )
        self.assertEqual(
            request.max_spread_pct, trade_call_enqueue.DEFAULT_MAX_SPREAD_PCT
        )
        self.assertIs(
            risk.evaluate_strategy_limits, strategy_limits.evaluate_strategy_limits
        )


if __name__ == "__main__":
    unittest.main()
