import io
import json
import math
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch
from urllib.error import HTTPError

from app.consumer import RedisQueueConsumer, default_job_handlers
from app.job_store import MemoryWorkerJobStore
from app.jobs import WorkerJobEnvelope
from app.market_calendar import (
    MarketCalendar,
    static_sessions_between,
    us_equity_trading_dates,
)
from app.trade_calls import (
    AlpacaLatestQuoteGateway,
    MemoryTradeCallMarketInputs,
    MemoryTradeCallResultStore,
    PostgresTradeCallResultStore,
    RetryableTradeCallVerificationError,
    UnavailableLatestQuoteGateway,
    VerifiedTradeCallHandler,
    VerifiedTradeCallPayloadError,
    build_verified_trade_call_job_result,
    default_latest_quote_gateway,
    is_verified_trade_call_job,
    trade_call_audit_event,
    trade_call_parameters_from_payload,
)
from stakes_market_signals import DailyBar
from stakes_market_signals.setup_fixtures import (
    breakout_base_bars,
    regime_snapshot_fixture,
)
from stakes_market_signals.trade_call import (
    AccountInputs,
    LatestQuote,
    StoredSnapshot,
    build_stored_inputs,
)
from tests.test_consumer import FakeRedisClient
from tests.test_consumer import test_logger as consumer_logger

SESSION = date(2026, 11, 9)
# 09:00 US/Eastern on the next session: the latest completed session is SESSION.
NOW = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)
QUOTE_TIME = "2026-11-09T20:59:59.123456789Z"


class VerifiedTradeCallWorkerTests(unittest.TestCase):
    def test_builds_verified_trade_call_job_result(self) -> None:
        envelope = _envelope(
            {
                "kind": "verified_trade_call",
                "run_id": "tc-platform-account-id-nvda-20260621",
                "ticker": "nvda",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
            }
        )

        result = build_verified_trade_call_job_result(envelope)

        self.assertTrue(is_verified_trade_call_job(envelope))
        self.assertEqual(result["kind"], "verified_trade_call")
        self.assertEqual(result["run_id"], "tc-platform-account-id-nvda-20260621")
        self.assertEqual(result["ticker"], "NVDA")
        self.assertEqual(result["status"], "validated")
        self.assertEqual(result["request"]["minimum_rr"], 2.0)
        self.assertEqual(result["result_summary"]["paper_execution"], "disabled")

    def test_rejects_invalid_ticker(self) -> None:
        envelope = _envelope(
            {
                "kind": "verified_trade_call",
                "run_id": "tc-platform-account-id-bad-20260621",
                "ticker": "BAD!",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
            }
        )

        with self.assertRaises(VerifiedTradeCallPayloadError):
            build_verified_trade_call_job_result(envelope)

    def test_retryable_verifier_fields_raise_retryable_error(self) -> None:
        envelope = _envelope(
            {
                "kind": "verified_trade_call",
                "run_id": "tc-platform-account-id-nvda-20260621",
                "ticker": "NVDA",
                "timeframe": "swing",
                "strategy_type": "long_only",
                "minimum_rr": 2,
                "risk_per_trade_pct": 0.5,
                "max_spread_pct": 0.5,
                "minimum_liquidity": 1_000_000,
                "require_human_approval": True,
                "retryable_verifier_fields": ["market_data"],
            }
        )

        with self.assertRaises(RetryableTradeCallVerificationError) as ctx:
            build_verified_trade_call_job_result(envelope)

        self.assertEqual(ctx.exception.fields, ["market_data"])

    def test_rejects_non_finite_boolean_and_out_of_range_risk_values(self) -> None:
        for key, value in (
            ("minimum_rr", math.inf),
            ("max_spread_pct", math.nan),
            ("risk_per_trade_pct", True),
            ("risk_per_trade_pct", 10.1),
            ("minimum_liquidity", True),
            ("minimum_dollar_volume", -1),
        ):
            with self.subTest(key=key, value=value):
                payload = {
                    "kind": "verified_trade_call",
                    "run_id": "run-1",
                    "ticker": "NVDA",
                    "timeframe": "swing",
                    "strategy_type": "long_only",
                    "minimum_rr": 2,
                    "risk_per_trade_pct": 0.5,
                    "max_spread_pct": 0.5,
                    "minimum_liquidity": 1_000_000,
                    "require_human_approval": True,
                }
                payload[key] = value
                with self.assertRaises(VerifiedTradeCallPayloadError):
                    build_verified_trade_call_job_result(_envelope(payload))

    def test_ignores_other_strategy_validation_jobs(self) -> None:
        envelope = _envelope({"kind": "strategy_schema"})

        self.assertFalse(is_verified_trade_call_job(envelope))


class VerifiedTradeCallHandlerTests(unittest.TestCase):
    def test_live_path_computes_and_persists_buy_call_before_notifying(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()

        result = _handler(inputs, store)(_trade_call_envelope("NVDA"))

        self.assertEqual(result["final_call"], "BUY_CALL")
        self.assertEqual(result["verification_status"], "PASS")
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertEqual(trade_call["as_of"], "2026-11-10T14:00:00Z")
        self.assertEqual(trade_call["direction"], "LONG")
        verification = trade_call["verification"]
        for flag in (
            "data_freshness",
            "source_traceability",
            "calculation_reproducibility",
            "risk_rules",
        ):
            self.assertEqual(verification[flag], "PASS")
        self.assertEqual(trade_call["setup_type"], "breakout_base")
        self.assertIsNone(trade_call["confidence_score"])
        self.assertIsNone(trade_call["score_breakdown"])
        self.assertEqual(trade_call["confidence_label"], "lower")
        roles = {record["role"]: record for record in trade_call["agent_outputs"]}
        self.assertIn("risk_cohort_insufficient", roles["risk"]["missing_inputs"])
        self.assertTrue(
            all(source["provider_request_ids"] for source in trade_call["sources"])
        )
        self.assertEqual(
            store.events,
            [f"persist:{_run_id('nvda')}", f"notify:{_run_id('nvda')}"],
        )
        audit = next(iter(store.audit_events.values()))
        self.assertEqual(audit["action"], "decision.evaluated")
        self.assertEqual(audit["outcome"], "succeeded")
        self.assertIn("TRADE_CALL_BUY_CALL", audit["reason_codes"])
        input_snapshot = store.runs[_run_id("nvda")]["input_snapshot"]
        self.assertEqual(
            input_snapshot["market_inputs"]["feature_row"]["session_date"],
            SESSION.isoformat(),
        )

    def test_risk_cohort_uses_platform_universe_rows_for_session_and_feed(
        self,
    ) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        universe = ("AAPL", "ABBV", "ABT", "ACN", "ADBE", "AMAT", "AMD", "AMZN")
        extra = ("AVGO", "BAC", "ZZZZ")
        for symbol in (*universe, *extra):
            row = _market_inputs(symbol, breakout_bars()).rows[symbol]
            if symbol == "BAC":
                row = replace(row, feed="sip")
            if symbol == "AVGO":
                row = replace(row, adjustment="raw")
            inputs.rows[symbol] = row
        store = MemoryTradeCallResultStore()

        _handler(inputs, store)(_trade_call_envelope("NVDA"))

        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        roles = {record["role"]: record for record in trade_call["agent_outputs"]}
        self.assertEqual(trade_call["ranking_columns"]["cohort_size"], 8)
        cohort = store.runs[_run_id("nvda")]["input_snapshot"]["market_inputs"][
            "risk_cohort"
        ]
        self.assertEqual(
            (cohort["provider"], cohort["feed"], cohort["adjustment"]),
            ("ALPACA", "iex", "all"),
        )
        self.assertNotIn("AVGO", [symbol for symbol, _hash in cohort["members"]])
        self.assertIsNone(trade_call["risk_label"])
        self.assertIn("risk_cohort_insufficient", roles["risk"]["missing_inputs"])

        inputs.rows["BAC"] = replace(inputs.rows["BAC"], feed="iex")
        inputs.rows["AVGO"] = replace(inputs.rows["AVGO"], adjustment="all")
        store = MemoryTradeCallResultStore()
        _handler(inputs, store)(_trade_call_envelope("NVDA"))

        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertEqual(trade_call["ranking_columns"]["cohort_size"], 10)
        self.assertIn(trade_call["risk_label"], {"lower", "moderate", "higher"})

    def test_cohort_read_error_degrades_to_null_risk_label(self) -> None:
        """I-2 worker path: cohort read error yields null risk label."""

        class FailingMarketInputs(MemoryTradeCallMarketInputs):
            def cohort_feature_rows(self, *args, **kwargs):
                raise RuntimeError("Simulated cohort read failure")

        inputs = _market_inputs("NVDA", breakout_bars())
        failing_inputs = FailingMarketInputs(
            rows=inputs.rows,
            stored_snapshots=inputs.stored_snapshots,
        )

        store = MemoryTradeCallResultStore()
        _handler(failing_inputs, store)(_trade_call_envelope("NVDA"))

        trade_call = store.runs[_run_id("nvda")][
            "decision_payload"
        ]["trade_call"]
        self.assertIsNone(trade_call["risk_label"])
        risk_role = next(
            r for r in trade_call["agent_outputs"] if r["role"] == "risk"
        )
        self.assertIn("risk_cohort", risk_role["missing_inputs"])
        self.assertIn(
            "RISK_COHORT_READ_FAILED", risk_role["reason_codes"]
        )
        self.assertIn(trade_call["final_call"], ["BUY_CALL", "NO_TRADE"])

    def test_stale_features_retry_then_reject_on_final_attempt(self) -> None:
        stale_bars = breakout_bars(end=date(2026, 11, 6))
        inputs = _market_inputs("NVDA", stale_bars)
        store = MemoryTradeCallResultStore()
        handler = _handler(inputs, store)

        with self.assertRaises(RetryableTradeCallVerificationError) as ctx:
            handler(_trade_call_envelope("NVDA", attempts=0))
        self.assertEqual(ctx.exception.fields, ["data_freshness"])
        self.assertEqual(store.runs, {})

        result = handler(_trade_call_envelope("NVDA", attempts=2))

        self.assertEqual(result["final_call"], "DATA_REJECTED")
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertEqual(trade_call["verification"]["data_freshness"], "FAIL")
        self.assertIn(
            "MARKET_FEATURES_STALE",
            trade_call["verification"]["blocked_reason_codes"],
        )

    def test_hash_mismatch_rejects_without_retry(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        row = inputs.rows["NVDA"]
        inputs.rows["NVDA"] = replace(
            row,
            values={**row.values, "sma_20": (row.value("sma_20") or 0) + 1},
        )
        store = MemoryTradeCallResultStore()

        result = _handler(inputs, store)(_trade_call_envelope("NVDA", attempts=0))

        self.assertEqual(result["final_call"], "DATA_REJECTED")
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertEqual(
            trade_call["verification"]["calculation_reproducibility"], "FAIL"
        )
        self.assertIn(
            "Recomputed sma_20 does not match the stored row.",
            [item["issue"] for item in trade_call["verification"]["failed_items"]],
        )

    def test_tampered_snapshot_fails_content_hash(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        row = inputs.rows["NVDA"]
        snapshot = inputs.stored_snapshots[row.bars_snapshot_hash]
        last = snapshot.bars[-1]
        inputs.stored_snapshots[row.bars_snapshot_hash] = StoredSnapshot(
            snapshot_hash=snapshot.snapshot_hash,
            provider=snapshot.provider,
            feed=snapshot.feed,
            adjustment=snapshot.adjustment,
            symbol=snapshot.symbol,
            bars=(*snapshot.bars[:-1], replace(last, volume=last.volume + 1)),
        )
        store = MemoryTradeCallResultStore()

        result = _handler(inputs, store)(_trade_call_envelope("NVDA"))

        self.assertEqual(result["final_call"], "DATA_REJECTED")
        self.assertIn(
            "calculation_reproducibility",
            result["result_summary"]["failed_fields"],
        )

    def test_missing_quote_retries_then_rejects(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()
        handler = _handler(inputs, store, quotes=_FailingQuoteGateway())

        with self.assertRaises(RetryableTradeCallVerificationError) as ctx:
            handler(_trade_call_envelope("NVDA", attempts=1))
        self.assertEqual(ctx.exception.fields, ["provider_request"])

        result = handler(_trade_call_envelope("NVDA", attempts=2))

        self.assertEqual(result["final_call"], "DATA_REJECTED")
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertIn(
            "QUOTE_UNAVAILABLE", trade_call["verification"]["blocked_reason_codes"]
        )
        self.assertIn(
            "ALPACA_QUOTE_PROVIDER_ERROR",
            trade_call["verification"]["failed_items"][0]["issue"],
        )

    def test_exit_signal_without_position_is_no_trade(self) -> None:
        inputs = _market_inputs("SPY", breakdown_bars())
        store = MemoryTradeCallResultStore()

        result = _handler(inputs, store)(
            _trade_call_envelope("SPY", position_quantity=0)
        )

        self.assertEqual(result["final_call"], "NO_TRADE")
        trade_call = store.runs[_run_id("spy")]["decision_payload"]["trade_call"]
        self.assertIn(
            "NO_POSITION_TO_EXIT", trade_call["verification"]["blocked_reason_codes"]
        )
        self.assertIsNone(trade_call["direction"])

    def test_exit_signal_with_position_is_cash_exit_without_short_target(
        self,
    ) -> None:
        inputs = _market_inputs("SPY", breakdown_bars())
        store = MemoryTradeCallResultStore()

        result = _handler(inputs, store)(
            _trade_call_envelope("SPY", position_quantity=25)
        )

        self.assertEqual(result["final_call"], "SELL_CALL")
        trade_call = store.runs[_run_id("spy")]["decision_payload"]["trade_call"]
        self.assertEqual(trade_call["direction"], "CASH")
        self.assertEqual(trade_call["targets"], [])
        self.assertIsNone(trade_call["risk_reward"])
        self.assertIn("invalidation", trade_call["stop_loss"]["basis"])

    def test_missing_account_inputs_is_a_payload_error(self) -> None:
        envelope = _trade_call_envelope("NVDA")
        del envelope.payload["account_inputs"]

        with self.assertRaises(VerifiedTradeCallPayloadError):
            _handler(MemoryTradeCallMarketInputs(), MemoryTradeCallResultStore())(
                envelope
            )

    def test_consumer_retries_then_persists_data_rejected_after_max_attempts(
        self,
    ) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()
        handler = _handler(
            inputs, store, quotes=_FailingQuoteGateway(), max_attempts=2
        )
        envelope = _trade_call_envelope("NVDA")
        client = FakeRedisClient(
            [
                (
                    "stakes:strategy_validation",
                    json.dumps(
                        {
                            "id": envelope.job_id,
                            "job_name": "strategy_validation",
                            "request_key": envelope.request_key,
                            "platform_account_id": envelope.platform_account_id,
                            "requested_by_user_id": envelope.requested_by_user_id,
                            "trace_id": envelope.trace_id,
                            "payload": envelope.payload,
                        }
                    ),
                )
            ]
        )
        job_store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:strategy_validation"],
            handlers=default_job_handlers(
                consumer_logger(), verified_trade_call_handler=handler
            ),
            poll_timeout_seconds=1,
            max_attempts=2,
            job_store=job_store,
            logger=consumer_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(job_store.records[envelope.request_key].status, "queued")
        self.assertEqual(store.runs, {})

        self.assertTrue(consumer.poll_once())
        record = job_store.records[envelope.request_key]
        self.assertEqual(record.status, "succeeded")
        self.assertEqual(record.result["final_call"], "DATA_REJECTED")
        self.assertEqual(client.dead_letters, [])
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertEqual(trade_call["final_call"], "DATA_REJECTED")

    def test_audit_event_matches_api_shape(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()
        _handler(inputs, store)(_trade_call_envelope("NVDA"))
        payload = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]

        event = trade_call_audit_event(payload)

        self.assertTrue(event["audit_event_id"].startswith("aud-"))
        self.assertEqual(
            event["idempotency_key"], f"audit:{event['audit_event_id'][4:]}"
        )
        self.assertEqual(event["occurred_at"], payload["created_at"])
        self.assertIsNone(event["request_metadata"])


class TradeCallRetryAuthorityTests(unittest.TestCase):
    def test_reclaimed_job_on_final_persisted_attempt_persists_data_rejected(
        self,
    ) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()
        handler = _handler(inputs, store, quotes=_FailingQuoteGateway(), max_attempts=2)
        envelope = _trade_call_envelope("NVDA")
        job_store = MemoryWorkerJobStore()
        # A worker crashed after start: the job store counted attempt 1, but the
        # reclaimed message still carries attempts=0.
        self.assertEqual(job_store.start(envelope, "crashed-worker"), 1)
        client = FakeRedisClient([_stream_entry(envelope)])
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:strategy_validation"],
            handlers=default_job_handlers(
                consumer_logger(), verified_trade_call_handler=handler
            ),
            poll_timeout_seconds=1,
            max_attempts=2,
            job_store=job_store,
            logger=consumer_logger(),
        )

        self.assertTrue(consumer.poll_once())

        record = job_store.records[envelope.request_key]
        self.assertEqual(record.attempts, 2)
        self.assertEqual(record.status, "succeeded")
        self.assertEqual(record.result["final_call"], "DATA_REJECTED")
        self.assertEqual(client.dead_letters, [])
        self.assertEqual(
            store.runs[_run_id("nvda")]["decision_payload"]["trade_call"][
                "final_call"
            ],
            "DATA_REJECTED",
        )


class TradeCallIdentifierLengthTests(unittest.TestCase):
    def test_worker_identifiers_for_worst_case_run_id_fit_their_columns(
        self,
    ) -> None:
        account = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        run_id = f"tc-{account}-googl-20261109-ffffffff"
        inputs = _market_inputs("GOOGL", breakout_bars())
        store = MemoryTradeCallResultStore()
        envelope = _trade_call_envelope("GOOGL")
        envelope = replace(
            envelope,
            platform_account_id=account,
            payload={**envelope.payload, "run_id": run_id},
        )

        _handler(inputs, store)(envelope)
        payload = store.runs[run_id]["decision_payload"]["trade_call"]
        event = trade_call_audit_event(payload)
        notification = store.notifications[0]

        self.assertEqual(len(run_id), 63)
        self.assertLessEqual(len(store.runs[run_id]["id"]), 64)
        self.assertLessEqual(len(event["audit_event_id"]), 64)
        self.assertLessEqual(len(event["object_id"]), 128)
        self.assertLessEqual(len(notification["dedupe_key"]), 160)


class TradeCallDemoIsolationTests(unittest.TestCase):
    def test_demo_marked_payload_is_rejected_without_reading_market_data(
        self,
    ) -> None:
        inputs = _CountingInputs(_market_inputs("NVDA", breakout_bars()))
        store = MemoryTradeCallResultStore()
        envelope = _trade_call_envelope("NVDA")
        envelope.payload["demo"] = True

        result = _handler(
            inputs,  # type: ignore[arg-type]
            store,
            quotes=_StaticQuoteGateway(209.15, 209.25),
        )(envelope)

        self.assertEqual(result["final_call"], "DATA_REJECTED")
        self.assertEqual(inputs.reads, 0)
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertEqual(
            trade_call["verification"]["blocked_reason_codes"],
            ["DEMO_QUEUED_UNSUPPORTED"],
        )
        self.assertFalse(trade_call["prompt_actions"][0]["enabled"])
        self.assertFalse(
            any(source["source"] == "DEMO_FIXTURE" for source in trade_call["sources"])
        )
        self.assertEqual(len(store.audit_events), 1)

    def test_static_mode_never_returns_a_live_quote_gateway(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "STAKES_DEMO_MODE": "true",
                "STAKES_ENVIRONMENT": "local",
                "STAKES_AUTH_MODE": "local",
            },
        ):
            gateway = default_latest_quote_gateway()

        self.assertIsInstance(gateway, UnavailableLatestQuoteGateway)
        with self.assertRaisesRegex(ValueError, "STATIC_QUOTE_NOT_AVAILABLE"):
            gateway.fetch_latest_quote("NVDA")

    def test_demo_marker_must_be_boolean(self) -> None:
        envelope = _trade_call_envelope("NVDA")
        envelope.payload["demo"] = "yes"

        with self.assertRaises(VerifiedTradeCallPayloadError):
            _handler(MemoryTradeCallMarketInputs(), MemoryTradeCallResultStore())(
                envelope
            )


class AlpacaLatestQuoteGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch.dict("os.environ", QUOTE_ENV)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_success_records_feed_and_alpaca_request_id(self) -> None:
        opener = _FakeUrlopen(QUOTE_RESPONSE, request_id="alpaca-req-1")
        with patch("app.trade_calls.urlopen", opener):
            quote = AlpacaLatestQuoteGateway().fetch_latest_quote("NVDA")

        self.assertIn("feed=sip", opener.urls[0])
        self.assertEqual(quote.request_id, "alpaca-req-1")
        self.assertEqual(quote.feed, "sip")
        self.assertEqual(quote.bid, 209.15)

    def test_missing_request_id_header_keeps_ids_empty(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()
        with patch("app.trade_calls.urlopen", _FakeUrlopen(QUOTE_RESPONSE, None)):
            quote = AlpacaLatestQuoteGateway().fetch_latest_quote("NVDA")
            handler = _handler(inputs, store, quotes=AlpacaLatestQuoteGateway())
            handler(_trade_call_envelope("NVDA", attempts=2))

        self.assertEqual(quote.request_id, "")
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        bid_ask = next(
            source for source in trade_call["sources"] if source["field"] == "bid_ask"
        )
        self.assertEqual(bid_ask["url_or_feed_id"], "alpaca:/v2/stocks/quotes/latest")
        self.assertEqual(bid_ask["provider_request_ids"], [])
        self.assertEqual(trade_call["verification"]["source_traceability"], "FAIL")

    def test_missing_quote_timestamp_is_rejected(self) -> None:
        response = {"quotes": {"NVDA": {"bp": 209.15, "ap": 209.25}}}
        with (
            patch("app.trade_calls.urlopen", _FakeUrlopen(response, "req")),
            self.assertRaisesRegex(ValueError, "ALPACA_QUOTE_TIMESTAMP_MISSING"),
        ):
            AlpacaLatestQuoteGateway().fetch_latest_quote("NVDA")

    def test_http_error_is_a_provider_error(self) -> None:
        def failing(request: object, timeout: float | None = None) -> None:
            raise HTTPError("https://data.alpaca.markets", 503, "down", {}, None)

        with (
            patch("app.trade_calls.urlopen", failing),
            self.assertRaisesRegex(ValueError, "ALPACA_QUOTE_PROVIDER_ERROR"),
        ):
            AlpacaLatestQuoteGateway().fetch_latest_quote("NVDA")


class TradeCallSessionTests(unittest.TestCase):
    def test_provider_and_static_calendar_disagreement_is_logged(self) -> None:
        # The provider reports an unscheduled closure on the latest session.
        provider_sessions = [
            session
            for session in static_sessions_between(
                date(2026, 10, 20), date(2026, 11, 10)
            )
            if session.session_date != SESSION
        ]
        calendar = MarketCalendar(_FixedCalendarGateway(provider_sessions))
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()
        handler = VerifiedTradeCallHandler(
            inputs=inputs,
            quotes=_StaticQuoteGateway(209.15, 209.25),
            calendar=calendar,
            store=store,
            max_attempts=1,
            now=lambda: NOW,
            regimes=RISK_ON_REGIMES,
        )

        with self.assertLogs("app.trade_calls", level="WARNING") as logs:
            handler(_trade_call_envelope("NVDA"))

        self.assertIn("provider and static rules disagree", logs.output[0])
        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        self.assertIn(
            "MARKET_FEATURES_STALE", trade_call["verification"]["blocked_reason_codes"]
        )


class TradePlanPersistenceTests(unittest.TestCase):
    def test_buy_call_persists_plan_event_and_audit_once(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        store = MemoryTradeCallResultStore()
        handler = _handler(inputs, store)

        handler(_trade_call_envelope("NVDA"))
        handler(_trade_call_envelope("NVDA", attempts=1))

        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        plan = store.plans[trade_call["plan_id"]]
        self.assertEqual(plan["decision_run_id"], trade_call["run_id"])
        self.assertEqual(plan["setup_type"], "breakout_base")
        self.assertIn(plan["state"], {"WAITING", "ARMED"})
        self.assertEqual(plan["valid_until"], trade_call["valid_until"])
        self.assertEqual(len(store.plan_events), 1)
        event = next(iter(store.plan_events.values()))
        self.assertEqual(event["reason_code"], "PLAN_CREATED")
        self.assertIsNone(event["from_state"])
        actions = sorted(audit["action"] for audit in store.audit_events.values())
        self.assertEqual(actions, ["decision.evaluated", "trade_plan.created"])

    def test_valid_until_uses_static_sessions_even_when_the_provider_differs(
        self,
    ) -> None:
        # The provider reports an unscheduled closure inside the plan horizon.
        closed = date(2026, 11, 13)
        provider_sessions = [
            session
            for session in static_sessions_between(
                date(2026, 10, 20), date(2026, 12, 31)
            )
            if session.session_date != closed
        ]
        store = MemoryTradeCallResultStore()
        handler = VerifiedTradeCallHandler(
            inputs=_market_inputs("NVDA", breakout_bars()),
            quotes=_StaticQuoteGateway(209.15, 209.25),
            calendar=MarketCalendar(_FixedCalendarGateway(provider_sessions)),
            store=store,
            max_attempts=1,
            now=lambda: NOW,
            regimes=RISK_ON_REGIMES,
        )

        handler(_trade_call_envelope("NVDA"))

        trade_call = store.runs[_run_id("nvda")]["decision_payload"]["trade_call"]
        upcoming = sorted(
            day.isoformat()
            for day in us_equity_trading_dates(SESSION, SESSION + timedelta(days=30))
            if day > SESSION
        )
        self.assertIn(closed.isoformat(), upcoming[:10])
        self.assertEqual(trade_call["final_call"], "BUY_CALL")
        self.assertEqual(trade_call["valid_until"], upcoming[9])

    def test_postgres_store_writes_plan_rows_in_the_run_transaction(self) -> None:
        inputs = _market_inputs("NVDA", breakout_bars())
        envelope = _trade_call_envelope("NVDA")
        computation = _handler(inputs, MemoryTradeCallResultStore()).compute(
            envelope,
            trade_call_parameters_from_payload(envelope.payload),
            AccountInputs.from_payload(envelope.payload["account_inputs"]),
        )
        cursor = _RecordingCursor()
        store = PostgresTradeCallResultStore("postgresql://db/stakes")

        with patch(
            "app.trade_calls.psycopg.connect",
            return_value=_RecordingConnection(cursor),
        ):
            store.persist(envelope, computation)

        tables = [query.split()[2] for query, _ in cursor.executed]
        self.assertEqual(
            tables,
            [
                "decision_runs",
                "audit_events",
                "trade_plans",
                "trade_plan_events",
                "audit_events",
            ],
        )
        plan_params = cursor.executed[2][1]
        self.assertEqual(plan_params["id"], computation.payload["plan_id"])
        self.assertEqual(plan_params["trigger"].obj, computation.payload["trigger"])

    def test_avoid_earnings_window_must_be_boolean(self) -> None:
        envelope = _trade_call_envelope("NVDA")
        envelope.payload["avoid_earnings_window"] = "yes"

        with self.assertRaises(VerifiedTradeCallPayloadError):
            _handler(
                _market_inputs("NVDA", breakout_bars()), MemoryTradeCallResultStore()
            )(envelope)


class _RecordingCursor:
    def __init__(self) -> None:
        self.executed: list[tuple[str, object]] = []

    def __enter__(self) -> "_RecordingCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.executed.append((query, params))

    def fetchone(self) -> object:
        return ("row",)


class _RecordingConnection:
    def __init__(self, cursor: _RecordingCursor) -> None:
        self._cursor = cursor

    def __enter__(self) -> "_RecordingConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self, **_kwargs: object) -> _RecordingCursor:
        return self._cursor


class _StaticQuoteGateway:
    def __init__(self, bid: float, ask: float) -> None:
        self.bid = bid
        self.ask = ask

    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        return LatestQuote(
            bid=self.bid,
            ask=self.ask,
            timestamp=QUOTE_TIME,
            request_id=f"alpaca-x-request-{symbol.lower()}",
            provider="ALPACA",
            feed="iex",
        )


class _FailingQuoteGateway:
    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        raise ValueError("ALPACA_QUOTE_PROVIDER_ERROR")


def sessions(count: int, end: date = SESSION) -> list[str]:
    dates = sorted(us_equity_trading_dates(end - timedelta(days=count * 2), end))
    return [item.isoformat() for item in dates[-count:]]


def breakout_bars(end: date = SESSION, count: int = 260) -> list[DailyBar]:
    return breakout_base_bars(sessions(count, end))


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


def _market_inputs(symbol: str, bars: list[DailyBar]) -> MemoryTradeCallMarketInputs:
    benchmark = breakout_bars(end=date.fromisoformat(bars[-1].session_date))
    row, snapshots = build_stored_inputs(
        symbol=symbol,
        bars=bars,
        benchmark_bars=benchmark,
        provider="ALPACA",
        feed="iex",
        provider_request_ids=[f"alpaca-x-request-bars-{symbol.lower()}"],
        request_fingerprint=f"alpaca-bars-{symbol.lower()}",
        computed_at=datetime(2026, 11, 9, 21, 35, tzinfo=UTC),
    )
    return MemoryTradeCallMarketInputs(rows={symbol: row}, stored_snapshots=snapshots)


class _RiskOnRegimes:
    def regime(self, session_date: str):
        return regime_snapshot_fixture(session_date)


RISK_ON_REGIMES = _RiskOnRegimes()


def _handler(
    inputs: MemoryTradeCallMarketInputs,
    store: MemoryTradeCallResultStore,
    *,
    quotes: object | None = None,
    max_attempts: int = 3,
) -> VerifiedTradeCallHandler:
    if quotes is None:
        symbol = next(iter(inputs.rows), "NVDA")
        close = inputs.rows[symbol].close if symbol in inputs.rows else 100
        quotes = _StaticQuoteGateway(round(close - 0.05, 2), round(close + 0.05, 2))
    return VerifiedTradeCallHandler(
        inputs=inputs,
        quotes=quotes,  # type: ignore[arg-type]
        calendar=MarketCalendar(),
        store=store,
        max_attempts=max_attempts,
        now=lambda: NOW,
        regimes=RISK_ON_REGIMES,
    )


def _run_id(symbol: str) -> str:
    return f"tc-platform-account-id-{symbol}-20261110"


def _account_inputs(position_quantity: float | None) -> dict[str, object]:
    return AccountInputs(
        paper_only=True,
        no_shorting=True,
        no_options=True,
        max_single_position_pct=10,
        data_freshness_tolerance_minutes=15,
        position_quantity=position_quantity,
        position_as_of="2026-11-10T13:55:00Z",
        asset_validated_at="2026-11-10T13:59:00Z",
        asset_request_id="alpaca-assets-paper-req",
    ).as_payload()


def _trade_call_envelope(
    symbol: str,
    *,
    attempts: int = 0,
    position_quantity: float | None = 0,
) -> WorkerJobEnvelope:
    run_id = _run_id(symbol.lower())
    return WorkerJobEnvelope(
        job_id=f"job-{run_id}",
        job_name="strategy_validation",
        queue_name="stakes:strategy_validation",
        platform_account_id="platform-account-id",
        requested_by_user_id="user-id",
        trace_id="trace-id",
        request_key=f"platform-account-id:{run_id}:verified_trade_call",
        attempts=attempts,
        payload={
            "kind": "verified_trade_call",
            "run_id": run_id,
            "ticker": symbol,
            "timeframe": "swing",
            "strategy_type": "long_only",
            "minimum_rr": 2,
            "risk_per_trade_pct": 0.5,
            "max_spread_pct": 0.5,
            "require_human_approval": True,
            "account_inputs": _account_inputs(position_quantity),
        },
    )


def _envelope(payload: dict[str, object]) -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id="job-1",
        job_name="strategy_validation",
        queue_name="stakes:strategy_validation",
        platform_account_id="platform-account-id",
        requested_by_user_id="user-id",
        trace_id="trace-id",
        request_key="request-key",
        payload=payload,
    )


QUOTE_ENV = {
    "ALPACA_MARKET_DATA_API_KEY": "test-key",
    "ALPACA_MARKET_DATA_API_SECRET": "test-secret",
    "ALPACA_MARKET_DATA_FEED": "sip",
}
QUOTE_RESPONSE = {
    "quotes": {"NVDA": {"bp": 209.15, "ap": 209.25, "t": QUOTE_TIME}},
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


class _FixedCalendarGateway:
    def __init__(self, sessions: list[object]) -> None:
        self.sessions = sessions

    def fetch_sessions(self, start: date, end: date) -> list[object]:
        return [
            session
            for session in self.sessions
            if start <= session.session_date <= end  # type: ignore[attr-defined]
        ]


class _CountingInputs:
    def __init__(self, inner: MemoryTradeCallMarketInputs) -> None:
        self.inner = inner
        self.reads = 0

    def latest_feature_row(self, symbol: str) -> object:
        self.reads += 1
        return self.inner.latest_feature_row(symbol)

    def snapshots(self, snapshot_hashes: list[str]) -> dict[str, object]:
        self.reads += 1
        return self.inner.snapshots(snapshot_hashes)


def _stream_entry(envelope: WorkerJobEnvelope) -> tuple[str, str]:
    return (
        "stakes:strategy_validation",
        json.dumps(
            {
                "id": envelope.job_id,
                "job_name": "strategy_validation",
                "request_key": envelope.request_key,
                "platform_account_id": envelope.platform_account_id,
                "requested_by_user_id": envelope.requested_by_user_id,
                "trace_id": envelope.trace_id,
                "attempts": envelope.attempts,
                "payload": envelope.payload,
            }
        ),
    )
