import json
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from app.alpaca import AlpacaBarRecord, StaticAlpacaHistoricalBarsGateway
from app.jobs import WorkerJobPayloadError, parse_worker_job
from app.market_calendar import MarketCalendar, static_sessions_between
from app.market_data_ingestion import (
    INGESTION_LOOKBACK_DAYS,
    DataIngestionHandler,
    MemoryMarketFeatureRepository,
    MemoryMarketRegimeRepository,
)
from app.market_scan import (
    AssetValidation,
    MarketDataNotReadyError,
    MarketScanHandler,
    MarketScanPayloadError,
    MarketScanRequest,
    MarketScanScheduler,
    MemoryMarketScanStore,
    MemoryScanAccountSource,
    MemoryScanMarketInputs,
    PortfolioHolding,
    PortfolioView,
    ScanAccountContext,
    ScanFilters,
    TradeCallFanOut,
    UnavailableAssetValidator,
    account_universe,
    build_market_scan_job,
    evaluate_scan,
    market_scan_run_id,
    validate_market_scan_payload,
)
from app.trade_calls import (
    MemoryTradeCallMarketInputs,
    MemoryTradeCallResultStore,
    VerifiedTradeCallHandler,
    VerifiedTradeCallPayloadError,
    validate_verified_trade_call_payload,
)
from stakes_market_signals import DailyBar
from stakes_market_signals.regime import SPY_HISTORY_SESSIONS
from stakes_market_signals.scan import EXCLUSION_CODES
from stakes_market_signals.setup_fixtures import (
    breakout_base_bars,
    pullback_trend_bars,
    reclaim_bars,
    regime_snapshot_fixture,
)
from stakes_market_signals.trade_call import LatestQuote, build_stored_inputs
from stakes_market_signals.trade_call_enqueue import trade_call_job_id

SESSION = "2026-11-10"
AFTER_CLOSE = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)
ACCOUNT = "acct-scan"
DAYS = [
    session.session_date.isoformat()
    for session in static_sessions_between(date(2025, 6, 1), date(2026, 11, 10))
]
SPY_BARS = pullback_trend_bars(DAYS[-260:], start=300.0)
RISK_POLICY = {
    "platform_account_id": ACCOUNT,
    "no_margin": True,
    "no_shorting": True,
    "no_options": True,
    "paper_only": True,
    "cash_buffer_pct": 5.0,
    "max_single_position_pct": 10.0,
    "max_strategy_allocation_pct": 25.0,
    "max_strategy_drawdown_pct": 20.0,
    "data_freshness_tolerance_minutes": 15,
    "confidence_threshold": 40,
}


def stored(symbol: str, bars: list[DailyBar], feed: str = "iex"):
    return build_stored_inputs(
        symbol=symbol,
        bars=bars,
        benchmark_bars=SPY_BARS,
        provider="ALPACA",
        feed=feed,
        provider_request_ids=[f"bars-{symbol.lower()}"],
        request_fingerprint="fp",
        computed_at=AFTER_CLOSE,
    )


def universe_rows() -> tuple[dict, dict]:
    rows: dict = {}
    snapshots: dict = {}
    for symbol, bars in (
        ("AAPL", breakout_base_bars(DAYS[-260:], base_level=150.0)),
        ("MSFT", pullback_trend_bars(DAYS[-260:])),
        ("NVDA", reclaim_bars(DAYS[-260:])),
    ):
        row, row_snapshots = stored(symbol, bars)
        rows[symbol] = row
        snapshots.update(row_snapshots)
    return rows, snapshots


def scan(rows, snapshots, *, regime="risk_on", symbols=None, **overrides):
    values = {
        "symbols": symbols or sorted(rows),
        "rows": rows,
        "snapshots": snapshots,
        "session_date": SESSION,
        "latest_session": SESSION,
        "regime_snapshot": regime_snapshot_fixture(SESSION, regime=regime)
        if regime
        else None,
        "filters": ScanFilters(),
        "max_finalists": 10,
    }
    values.update(overrides)
    return evaluate_scan(**values)


def with_values(row, **values):
    return replace(row, values={**row.values, **values})


def envelope(payload, *, account=ACCOUNT, request_key=None):
    return parse_worker_job(
        json.dumps(
            {
                "schema_version": 1,
                "job_id": "job-scan-1",
                "job_name": "market_scan",
                "queue_name": "stakes:market_scan",
                "platform_account_id": account,
                "requested_by_user_id": "system",
                "trace_id": "trace-scan",
                "request_key": request_key or f"{account}:market-scan:{SESSION}",
                "payload": payload,
            }
        )
    )


class FakeRedis:
    """PUBLISH_ONCE_SCRIPT semantics: publish and mark together, once."""

    def __init__(self) -> None:
        self.keys: dict[str, str] = {}
        self.items: list[tuple[str, dict[str, str]]] = []

    def xlen(self, name):
        return len(self.items)

    def eval(self, script, numkeys, *keys_and_args):
        stream, marker = keys_and_args[:numkeys]
        _maxlen, event_id, payload, _ttl = keys_and_args[numkeys:]
        if marker in self.keys:
            return 0
        self.items.append((stream, {"event_id": event_id, "payload": payload}))
        self.keys[marker] = event_id
        return 1


class StaticAssets:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def validate(self, symbol: str) -> AssetValidation:
        self.calls.append(symbol)
        return AssetValidation("2026-11-10T21:50:00Z", f"alpaca-assets-{symbol}")


def account_context(**overrides) -> ScanAccountContext:
    values = {
        "settings": {"recommendations_enabled": True},
        "portfolio": PortfolioView(
            as_of="2026-11-10T21:00:00Z",
            total_equity=100_000.0,
            cash_balance=40_000.0,
            holdings=(PortfolioHolding("NVDA", 10.0, 1_000.0),),
        ),
        "risk_policy": RISK_POLICY,
    }
    values.update(overrides)
    return ScanAccountContext(**values)


def handler(market, *, context=None, redis=None, assets=None, store=None):
    redis = redis or FakeRedis()
    store = store or MemoryMarketScanStore()
    return (
        MarketScanHandler(
            market=market,
            accounts=MemoryScanAccountSource({ACCOUNT: context or account_context()}),
            store=store,
            fan_out=TradeCallFanOut(
                queue_client=redis,
                assets=assets or StaticAssets(),
                queue_name="stakes:stream:strategy_validation",
            ),
            calendar=MarketCalendar(),
            now=lambda: AFTER_CLOSE,
        ),
        store,
        redis,
    )


class MarketScanPayloadTests(unittest.TestCase):
    def test_defaults_and_accepted_overrides(self) -> None:
        request = validate_market_scan_payload(
            {
                "session_date": SESSION,
                "universe_id": "platform_default",
                "filter_overrides": {"min_close": 20, "max_atr_pct": 6},
            }
        )

        self.assertEqual(request.max_finalists, 10)
        self.assertEqual(
            request.filter_overrides, {"min_close": 20.0, "max_atr_pct": 6.0}
        )
        self.assertEqual(
            envelope(
                {"session_date": SESSION, "universe_id": "platform_default"}
            ).job_name,
            "market_scan",
        )

    def test_rejects_overrides_that_relax_filters_and_bad_fields(self) -> None:
        cases = (
            {"filter_overrides": {"min_close": 5}},
            {"filter_overrides": {"min_atr_pct": 0.5}},
            {"filter_overrides": {"max_atr_pct": 9}},
            {"filter_overrides": {"min_atr_pct": 6, "max_atr_pct": 4}},
            {"filter_overrides": {"sma_200": "optional"}},
            {"max_finalists": 0},
            {"max_finalists": 26},
            {"max_finalists": True},
            {"universe_id": "everything"},
            {"session_date": "11/10/2026"},
            {"extra": 1},
        )
        for overrides in cases:
            payload = {"session_date": SESSION, "universe_id": "platform_default"}
            payload.update(overrides)
            with self.subTest(overrides=overrides):
                with self.assertRaises(MarketScanPayloadError):
                    validate_market_scan_payload(payload)
        with self.assertRaises(WorkerJobPayloadError):
            envelope({"universe_id": "platform_default"})

    def test_scan_run_id_is_stable_per_account_and_request(self) -> None:
        request = MarketScanRequest(SESSION, "platform_default")

        self.assertEqual(
            market_scan_run_id(ACCOUNT, request), market_scan_run_id(ACCOUNT, request)
        )
        self.assertNotEqual(
            market_scan_run_id(ACCOUNT, request),
            market_scan_run_id("acct-other", request),
        )
        self.assertNotEqual(
            market_scan_run_id(ACCOUNT, request),
            market_scan_run_id(ACCOUNT, replace(request, max_finalists=3)),
        )


class ScanFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows, self.snapshots = universe_rows()

    def assert_excluded(self, result, symbol: str, code: str) -> None:
        reasons = {item["symbol"]: item["reason_code"] for item in result.exclusions}
        self.assertEqual(reasons.get(symbol), code)
        self.assertNotIn(symbol, [item["symbol"] for item in result.candidates])

    def test_each_filter_records_its_exclusion_code(self) -> None:
        msft = self.rows["MSFT"]
        cases = {
            "STALE_DATA": replace(msft, data_status="stale"),
            "PRICE_BELOW_MIN": with_values(msft, close=9.99),
            "LIQUIDITY_BELOW_MIN": with_values(msft, avg_dollar_volume_20=499_999.0),
            "INSUFFICIENT_HISTORY": with_values(msft, sma_200=None),
            "VOLATILITY_OUT_OF_RANGE": with_values(msft, atr_pct=0.99),
        }
        for code, row in cases.items():
            with self.subTest(code=code):
                result = scan({**self.rows, "MSFT": row}, self.snapshots)
                self.assert_excluded(result, "MSFT", code)
        high_vol = scan(
            {**self.rows, "MSFT": with_values(msft, atr_pct=8.01)}, self.snapshots
        )
        self.assert_excluded(high_vol, "MSFT", "VOLATILITY_OUT_OF_RANGE")

    def test_missing_row_and_old_session_are_stale(self) -> None:
        missing = scan(
            self.rows, self.snapshots, symbols=["AAPL", "MSFT", "NVDA", "ZZZ"]
        )
        not_latest = scan(self.rows, self.snapshots, latest_session="2026-11-11")

        self.assert_excluded(missing, "ZZZ", "STALE_DATA")
        self.assertEqual(
            {item["reason_code"] for item in not_latest.exclusions}, {"STALE_DATA"}
        )
        self.assertEqual(not_latest.candidates, [])

    def test_no_setup_and_extended_are_excluded(self) -> None:
        flat_row, flat_snapshots = stored(
            "KO",
            [
                DailyBar(
                    day,
                    60.0,
                    61.5,
                    58.5,
                    60.0 + (0.5 if index % 2 else -0.5),
                    2_000_000,
                )
                for index, day in enumerate(DAYS[-260:])
            ],
        )
        extended_row, extended_snapshots = stored(
            "AMD",
            breakout_base_bars(DAYS[-260:], base_level=150.0, breakout_close_atr=4),
        )
        rows = {**self.rows, "KO": flat_row, "AMD": extended_row}
        snapshots = {**self.snapshots, **flat_snapshots, **extended_snapshots}

        result = scan(rows, snapshots)

        self.assert_excluded(result, "KO", "NO_SETUP")
        self.assert_excluded(result, "AMD", "EXTENDED")
        missing_snapshot = scan(self.rows, {})
        self.assertEqual(
            {item["reason_code"] for item in missing_snapshot.exclusions}, {"NO_SETUP"}
        )

    def test_iex_liquidity_threshold_is_labeled_provisional_and_sip_is_higher(
        self,
    ) -> None:
        sip_row = replace(
            with_values(self.rows["MSFT"], avg_dollar_volume_20=19_999_999.0),
            feed="sip",
        )
        iex = scan(
            {"MSFT": with_values(self.rows["MSFT"], avg_dollar_volume_20=500_000.0)},
            self.snapshots,
        )
        sip = scan({"MSFT": sip_row}, self.snapshots)

        self.assertEqual([item["symbol"] for item in iex.candidates], ["MSFT"])
        self.assertEqual(iex.filters["liquidity"]["applied"], {"iex": 500_000.0})
        self.assertIn("provisional", iex.filters["liquidity"]["labels"]["iex"])
        self.assertIn("IEX-derived", iex.candidates[0]["liquidity_basis"])
        self.assert_excluded(sip, "MSFT", "LIQUIDITY_BELOW_MIN")
        self.assertEqual(sip.filters["liquidity"]["applied"], {"sip": 20_000_000.0})

    def test_overrides_only_tighten_and_are_recorded(self) -> None:
        result = scan(
            self.rows,
            self.snapshots,
            filters=ScanFilters.from_overrides(
                {"min_close": 100.0, "min_avg_dollar_volume_20": 100.0}
            ),
        )

        self.assert_excluded(result, "NVDA", "PRICE_BELOW_MIN")
        self.assertEqual(result.filters["min_close"], 100.0)
        self.assertEqual(result.filters["liquidity"]["applied"], {"iex": 500_000.0})

    def test_ranking_columns_and_order(self) -> None:
        result = scan(self.rows, self.snapshots)

        self.assertEqual(
            [item["symbol"] for item in result.candidates], ["AAPL", "MSFT", "NVDA"]
        )
        self.assertEqual([item["rank"] for item in result.candidates], [1, 2, 3])
        for column in (
            "setup_present",
            "rs_spy_60_percentile",
            "reward_risk_to_t1",
            "atr_pct",
            "avg_dollar_volume_20",
            "event_flag",
        ):
            with self.subTest(column=column):
                self.assertTrue(all(column in item for item in result.candidates))
        percentiles = [item["rs_spy_60_percentile"] for item in result.candidates]
        self.assertEqual(percentiles, sorted(percentiles, reverse=True))
        self.assertEqual(result.match_count, 3)
        self.assertEqual(result.candidates[0]["event_flag"], "NOT_CONFIGURED")

    def test_ties_fall_through_to_later_columns(self) -> None:
        base = with_values(self.rows["MSFT"], rs_spy_60=5.0)
        rows = {
            "MSFT": base,
            "ORCL": replace(with_values(base, atr_pct=1.5), symbol="ORCL"),
            "PEP": replace(
                with_values(base, avg_dollar_volume_20=500_000_000.0), symbol="PEP"
            ),
        }

        result = scan(rows, self.snapshots)

        self.assertEqual(
            [item["symbol"] for item in result.candidates], ["PEP", "MSFT", "ORCL"]
        )

    def test_empty_result_is_valid_and_filters_are_not_relaxed(self) -> None:
        rows = {
            symbol: with_values(row, close=5.0) for symbol, row in self.rows.items()
        }

        result = scan(rows, self.snapshots, max_finalists=10)

        self.assertEqual(result.candidates, [])
        self.assertEqual(result.finalists, [])
        self.assertEqual(result.match_count, 0)
        self.assertEqual(result.filters["min_close"], 10.0)
        self.assertEqual(len(result.exclusions), 3)

    def test_risk_off_records_regime_exclusion_and_no_finalists(self) -> None:
        result = scan(self.rows, self.snapshots, regime="risk_off")

        self.assertEqual(result.finalists, [])
        self.assertEqual(
            {item["reason_code"] for item in result.exclusions}, {"REGIME_RISK_OFF"}
        )
        self.assertTrue(result.filters["regime"]["blocks_new_entries"])

    def test_regime_basis_and_row_hashes_are_recorded(self) -> None:
        snapshot = regime_snapshot_fixture(SESSION)
        result = scan(
            {**self.rows, "MSFT": with_values(self.rows["MSFT"], close=9.99)},
            self.snapshots,
            symbols=["AAPL", "MSFT", "NVDA", "ZZZ"],
        )

        self.assertEqual(result.filters["regime"]["snapshot"], snapshot.as_dict())
        self.assertEqual(result.filters["regime"]["missing_inputs"], [])
        for candidate in result.candidates:
            row = self.rows[candidate["symbol"]]
            self.assertEqual(candidate["input_hash"], row.input_hash)
            self.assertEqual(candidate["bars_snapshot_hash"], row.bars_snapshot_hash)
        exclusions = {item["symbol"]: item for item in result.exclusions}
        self.assertEqual(exclusions["MSFT"]["input_hash"], self.rows["MSFT"].input_hash)
        self.assertEqual(
            exclusions["MSFT"]["bars_snapshot_hash"],
            self.rows["MSFT"].bars_snapshot_hash,
        )
        self.assertIsNone(exclusions["ZZZ"]["input_hash"])
        self.assertIsNone(exclusions["ZZZ"]["bars_snapshot_hash"])

    def test_missing_regime_takes_neutral_effects_and_is_reported(self) -> None:
        risk_on = scan(self.rows, self.snapshots)
        missing = scan(self.rows, self.snapshots, regime=None)

        self.assertEqual(missing.regime, "not_configured")
        self.assertEqual(missing.filters["regime"]["missing_inputs"], ["market_regime"])
        self.assertEqual(missing.filters["regime"]["min_rr_increase"], 0.5)
        self.assertEqual(missing.filters["regime"]["size_multiplier"], 0.75)
        self.assertEqual(missing.filters["minimum_rr"], 2.5)
        self.assertEqual(risk_on.filters["minimum_rr"], 2.0)
        self.assertIsNone(missing.filters["regime"]["snapshot"])

    def test_finalists_are_capped(self) -> None:
        result = scan(self.rows, self.snapshots, max_finalists=2)

        self.assertEqual(result.finalists, ["AAPL", "MSFT"])
        self.assertEqual(result.match_count, 3)

    def test_exclusion_codes_match_the_contract(self) -> None:
        self.assertEqual(
            EXCLUSION_CODES,
            (
                "STALE_DATA",
                "PRICE_BELOW_MIN",
                "LIQUIDITY_BELOW_MIN",
                "INSUFFICIENT_HISTORY",
                "VOLATILITY_OUT_OF_RANGE",
                "NO_SETUP",
                "EXTENDED",
                "REGIME_RISK_OFF",
            ),
        )


class AccountUniverseTests(unittest.TestCase):
    def test_platform_default_plus_watchlist_plus_holdings(self) -> None:
        symbols, sources = account_universe(
            "platform_default",
            account_context(
                settings={"recommendation_watchlist": ["shop", "BRK.B", "PLTR"]},
                portfolio=PortfolioView(
                    "2026-11-10T21:00:00Z",
                    100_000.0,
                    10_000.0,
                    (
                        PortfolioHolding("SNOW", 5.0, 500.0),
                        PortfolioHolding("IBM", 0.0, 0.0),
                    ),
                ),
            ),
        )

        self.assertIn("SPY", symbols)
        self.assertIn("SHOP", symbols)
        self.assertIn("PLTR", symbols)
        self.assertIn("SNOW", symbols)
        self.assertEqual(sources["watchlist"], ["PLTR", "SHOP"])
        self.assertEqual(sources["held"], ["SNOW"])
        self.assertEqual(sources["invalid_watchlist_entries"], ["BRK.B"])
        self.assertEqual(len(symbols), sources["platform_default_size"] + 3)

    def test_missing_settings_means_an_empty_watchlist(self) -> None:
        symbols, sources = account_universe(
            "platform_default", ScanAccountContext({}, None, None)
        )

        self.assertEqual(sources["watchlist"], [])
        self.assertEqual(sources["held"], [])
        self.assertEqual(len(symbols), sources["platform_default_size"])


class MarketScanHandlerTests(unittest.TestCase):
    def market(self, regime="risk_on"):
        rows, snapshots = universe_rows()
        return MemoryScanMarketInputs(
            rows,
            snapshots,
            {SESSION: regime_snapshot_fixture(SESSION, regime=regime)}
            if regime
            else {},
        )

    def payload(self, **overrides):
        return {"session_date": SESSION, "universe_id": "platform_default", **overrides}

    def test_run_records_every_part_and_fans_out_with_request_keys(self) -> None:
        scan_handler, store, redis = handler(self.market())

        result = scan_handler(envelope(self.payload()))

        run_id = result["scan_run_id"]
        record = store.runs[run_id]
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["regime"], "risk_on")
        self.assertEqual(
            record["universe_size"], record["universe_sources"]["platform_default_size"]
        )
        self.assertEqual(record["match_count"], 3)
        self.assertEqual(record["finalists"], ["AAPL", "MSFT", "NVDA"])
        self.assertTrue(record["filters"]["liquidity"])
        self.assertTrue(
            any(item["reason_code"] == "STALE_DATA" for item in record["exclusions"])
        )
        self.assertIsNotNone(record["regime_inputs_hash"])
        self.assertEqual(len(store.audit_events), 1)
        audit = next(iter(store.audit_events.values()))
        self.assertEqual(audit["action"], "market_scan.completed")
        self.assertEqual(audit["object_id"], run_id)

        jobs = [parse_worker_job(fields["payload"]) for _stream, fields in redis.items]
        self.assertEqual(
            {stream for stream, _ in redis.items}, {"stakes:stream:strategy_validation"}
        )
        self.assertEqual(
            [job.request_key for job in jobs],
            [f"{ACCOUNT}:{run_id}:{symbol}" for symbol in ("AAPL", "MSFT", "NVDA")],
        )
        for job in jobs:
            self.assertEqual(job.job_name, "strategy_validation")
            self.assertEqual(job.payload["kind"], "verified_trade_call")
            self.assertEqual(job.payload["scan_run_id"], run_id)
            self.assertEqual(
                job.payload["account_inputs"]["risk_policy"]["paper_only"], True
            )
        nvda = jobs[2].payload["account_inputs"]
        self.assertEqual(nvda["position"]["quantity"], 10.0)
        self.assertEqual(
            [item["status"] for item in record["fan_out"]], ["enqueued"] * 3
        )

    def test_rerun_is_idempotent(self) -> None:
        scan_handler, store, redis = handler(self.market())

        first = scan_handler(envelope(self.payload()))
        snapshot = dict(store.runs[first["scan_run_id"]])
        second = scan_handler(envelope(self.payload(), request_key="manual-rerun"))

        self.assertEqual(first["scan_run_id"], second["scan_run_id"])
        self.assertEqual(len(store.runs), 1)
        self.assertEqual(len(store.audit_events), 1)
        self.assertEqual(len(redis.items), 3)
        self.assertEqual(
            second["fan_out"], {"enqueued": 0, "duplicate": 3, "skipped": 0}
        )
        rerun = store.runs[first["scan_run_id"]]
        for key in ("candidates", "exclusions", "filters", "finalists", "completed_at"):
            self.assertEqual(rerun[key], snapshot[key])
        first_jobs = [
            json.loads(fields["payload"])["payload"]["run_id"]
            for _, fields in redis.items
        ]
        self.assertEqual(len(set(first_jobs)), 3)

    def test_risk_off_scan_has_no_finalists_or_fan_out(self) -> None:
        scan_handler, store, redis = handler(self.market("risk_off"))

        result = scan_handler(envelope(self.payload()))

        record = store.runs[result["scan_run_id"]]
        self.assertEqual(record["regime"], "risk_off")
        self.assertEqual(record["finalists"], [])
        self.assertEqual(record["match_count"], 0)
        self.assertEqual(
            sorted(
                item["symbol"]
                for item in record["exclusions"]
                if item["reason_code"] == "REGIME_RISK_OFF"
            ),
            ["AAPL", "MSFT", "NVDA"],
        )
        self.assertEqual(redis.items, [])

    def test_scan_before_ingestion_is_retried_not_stored_as_completed(self) -> None:
        market = self.market(None)
        scan_handler, store, redis = handler(market)

        with self.assertRaises(MarketDataNotReadyError):
            scan_handler(envelope(self.payload()))
        record = next(iter(store.runs.values()))
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_code"], "MARKET_DATA_NOT_READY")
        self.assertEqual(store.audit_events, {})
        self.assertEqual(redis.items, [])

        market.regimes[SESSION] = regime_snapshot_fixture(SESSION)
        result = scan_handler(envelope(self.payload()))

        completed = store.runs[result["scan_run_id"]]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["regime"], "risk_on")
        self.assertEqual(completed["match_count"], 3)
        self.assertEqual(result["finalists"], ["AAPL", "MSFT", "NVDA"])
        self.assertEqual(result["fan_out"]["enqueued"], 3)
        self.assertEqual(len(store.audit_events), 1)

    def test_missing_regime_for_an_older_session_takes_neutral_effects(self) -> None:
        scan_handler, store, redis = handler(self.market(None))

        result = scan_handler(envelope(self.payload(session_date="2026-11-09")))

        record = store.runs[result["scan_run_id"]]
        regime = record["filters"]["regime"]
        self.assertEqual(record["status"], "completed")
        self.assertEqual(record["regime"], "not_configured")
        self.assertIsNone(record["regime_inputs_hash"])
        self.assertEqual(regime["min_rr_increase"], 0.5)
        self.assertEqual(regime["size_multiplier"], 0.75)
        self.assertFalse(regime["blocks_new_entries"])
        self.assertEqual(regime["missing_inputs"], ["market_regime"])
        self.assertIsNone(regime["snapshot"])
        self.assertEqual(record["filters"]["minimum_rr"], 2.5)
        self.assertEqual(record["finalists"], [])
        self.assertEqual(redis.items, [])

    def test_fan_out_skips_finalists_without_asset_validation(self) -> None:
        scan_handler, store, redis = handler(
            self.market(), assets=UnavailableAssetValidator()
        )

        result = scan_handler(envelope(self.payload()))

        record = store.runs[result["scan_run_id"]]
        self.assertEqual(redis.items, [])
        self.assertEqual(
            {item["reason_code"] for item in record["fan_out"]},
            {"ASSET_VALIDATION_UNAVAILABLE"},
        )

    def test_account_without_a_stored_policy_fans_out_with_the_default(
        self,
    ) -> None:
        scan_handler, store, redis = handler(
            self.market(), context=account_context(risk_policy=None)
        )

        result = scan_handler(envelope(self.payload()))

        record = store.runs[result["scan_run_id"]]
        self.assertEqual(
            [item["status"] for item in record["fan_out"]], ["enqueued"] * 3
        )
        self.assertEqual(
            {item["risk_policy_source"] for item in record["fan_out"]},
            {"RISK_POLICY_DEFAULT"},
        )
        jobs = [parse_worker_job(fields["payload"]) for _stream, fields in redis.items]
        nvda = jobs[2].payload["account_inputs"]
        self.assertEqual(
            nvda["risk_policy"],
            {
                "paper_only": True,
                "no_shorting": True,
                "no_options": True,
                "max_single_position_pct": 10.0,
                "data_freshness_tolerance_minutes": 15,
            },
        )
        self.assertEqual(nvda["sizing"]["cash_buffer_pct"], 5.0)
        self.assertEqual(nvda["sizing"]["strategy_allocation_limit_pct"], 10.0)
        self.assertEqual(nvda["sizing"]["strategy_remaining_budget_value"], 9_000.0)

    def test_stored_policy_is_capped_and_sizes_with_the_strategy_limit(
        self,
    ) -> None:
        scan_handler, store, redis = handler(self.market())

        result = scan_handler(envelope(self.payload()))

        record = store.runs[result["scan_run_id"]]
        self.assertEqual(
            {item["risk_policy_source"] for item in record["fan_out"]},
            {"RISK_POLICY_PERSISTED"},
        )
        jobs = [parse_worker_job(fields["payload"]) for _stream, fields in redis.items]
        sizing = jobs[2].payload["account_inputs"]["sizing"]
        self.assertEqual(sizing["strategy_allocation_limit_pct"], 10.0)
        self.assertEqual(sizing["strategy_remaining_budget_value"], 9_000.0)
        self.assertEqual(sizing["equity"], 100_000.0)
        self.assertEqual(sizing["position_market_value"], 1_000.0)

    def test_fan_out_job_ids_fit_worker_jobs_for_uuid_accounts(self) -> None:
        account = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        rows, snapshots = universe_rows()
        googl = replace(rows["AAPL"], symbol="GOOGL")
        scan_handler = MarketScanHandler(
            market=MemoryScanMarketInputs(
                {"GOOGL": googl},
                snapshots,
                {SESSION: regime_snapshot_fixture(SESSION)},
            ),
            accounts=MemoryScanAccountSource({account: account_context()}),
            store=MemoryMarketScanStore(),
            fan_out=TradeCallFanOut(
                queue_client=(redis := FakeRedis()), assets=StaticAssets()
            ),
            calendar=MarketCalendar(),
            now=lambda: AFTER_CLOSE,
        )

        scan_handler(envelope(self.payload(), account=account))

        jobs = [json.loads(fields["payload"]) for _stream, fields in redis.items]
        self.assertTrue(jobs)
        for job in jobs:
            self.assertLessEqual(len(job["payload"]["run_id"]), 63)
            self.assertLessEqual(len(job["job_id"]), 64)
            self.assertEqual(job["job_id"], trade_call_job_id(job["payload"]["run_id"]))

    def test_racing_completion_keeps_the_stored_run_and_one_audit(self) -> None:
        class RacingStore(MemoryMarketScanStore):
            def completed(self, platform_account_id, scan_run_id):
                return None

        market = self.market()
        store = RacingStore()
        scan_handler, _store, redis = handler(market, store=store)
        first = scan_handler(envelope(self.payload()))
        stored = dict(store.runs[first["scan_run_id"]])

        del market.rows["NVDA"]
        second = scan_handler(envelope(self.payload(), request_key="manual-rerun"))

        self.assertEqual(second["scan_run_id"], first["scan_run_id"])
        self.assertEqual(second["finalists"], stored["finalists"])
        self.assertEqual(
            store.runs[first["scan_run_id"]]["completed_at"], stored["completed_at"]
        )
        self.assertEqual(len(store.audit_events), 1)
        self.assertEqual(
            second["fan_out"], {"enqueued": 0, "duplicate": 3, "skipped": 0}
        )
        self.assertEqual(len(redis.items), 3)

    def test_configured_supported_symbols_gate_assets(self) -> None:
        assets = StaticAssets()
        scan_handler, store, redis = handler(
            self.market(),
            context=account_context(settings={"supported_strategy_symbols": ["MSFT"]}),
            assets=assets,
        )

        result = scan_handler(envelope(self.payload()))

        fan_out = {
            item["symbol"]: item
            for item in store.runs[result["scan_run_id"]]["fan_out"]
        }
        self.assertEqual(fan_out["MSFT"]["status"], "enqueued")
        self.assertEqual(fan_out["AAPL"]["reason_code"], "ASSET_NOT_FOUND")
        self.assertEqual(assets.calls, [])
        job = parse_worker_job(redis.items[0][1]["payload"])
        self.assertEqual(
            job.payload["account_inputs"]["asset_validation"]["request_id"],
            "account-supported-symbol-msft",
        )

    def test_finalists_produce_linked_trade_calls_and_plans(self) -> None:
        market = self.market()
        scan_handler, store, redis = handler(market)
        result = scan_handler(envelope(self.payload()))
        run_id = result["scan_run_id"]
        results = MemoryTradeCallResultStore()

        class Quotes:
            def fetch_latest_quote(self, symbol: str) -> LatestQuote:
                close = market.rows[symbol].close
                return LatestQuote(
                    bid=round(close - 0.02, 2),
                    ask=round(close + 0.02, 2),
                    timestamp="2026-11-10T21:00:00Z",
                    request_id=f"quote-{symbol.lower()}",
                )

        trade_calls = VerifiedTradeCallHandler(
            inputs=MemoryTradeCallMarketInputs(
                rows=dict(market.rows), stored_snapshots=dict(market.stored_snapshots)
            ),
            quotes=Quotes(),
            calendar=MarketCalendar(),
            store=results,
            max_attempts=3,
            now=lambda: AFTER_CLOSE,
            regimes=market,
        )
        for _stream, fields in redis.items:
            trade_calls(parse_worker_job(fields["payload"]))

        self.assertEqual(len(results.runs), 3)
        for run in results.runs.values():
            self.assertEqual(run["input_snapshot"]["scan_run_id"], run_id)
            self.assertEqual(run["decision_payload"]["trade_call"]["regime"], "risk_on")
        self.assertTrue(results.plans)
        self.assertEqual(
            {plan["scan_run_id"] for plan in results.plans.values()}, {run_id}
        )
        for plan in results.plans.values():
            self.assertEqual(plan["size_hint"]["regime"], "risk_on")
        actions = {audit["action"] for audit in results.audit_events.values()}
        self.assertEqual(actions, {"decision.evaluated", "trade_plan.created"})

    def test_trade_call_payload_rejects_malformed_scan_run_id(self) -> None:
        with self.assertRaises(VerifiedTradeCallPayloadError):
            validate_verified_trade_call_payload(
                {
                    "kind": "verified_trade_call",
                    "run_id": "tc-1",
                    "ticker": "AAPL",
                    "timeframe": "swing",
                    "strategy_type": "long_only",
                    "minimum_rr": 2,
                    "risk_per_trade_pct": 0.5,
                    "max_spread_pct": 0.5,
                    "scan_run_id": "../scan",
                }
            )

    def test_failure_marks_the_run_failed(self) -> None:
        class BrokenMarket(MemoryScanMarketInputs):
            def feature_rows(self, symbols, session_date):
                raise RuntimeError("DATABASE_UNAVAILABLE")

        scan_handler, store, _redis = handler(BrokenMarket())

        with self.assertRaises(RuntimeError):
            scan_handler(envelope(self.payload()))
        record = next(iter(store.runs.values()))
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["error_code"], "DATABASE_UNAVAILABLE")


class MarketScanSchedulingTests(unittest.TestCase):
    def test_scheduler_enqueues_one_scan_per_enabled_account_once(self) -> None:
        redis = FakeRedis()
        scheduler = MarketScanScheduler(
            queue_client=redis,
            accounts=MemoryScanAccountSource(
                {
                    "acct-a": ScanAccountContext(
                        {"recommendations_enabled": True}, None, None
                    ),
                    "acct-b": ScanAccountContext(
                        {"recommendations_enabled": False}, None, None
                    ),
                    "acct-c": ScanAccountContext(
                        {"recommendations_enabled": True}, None, None
                    ),
                }
            ),
            universe_id="platform_default",
        )

        self.assertEqual(scheduler.enqueue_for_session(SESSION), 2)
        self.assertEqual(scheduler.enqueue_for_session(SESSION), 0)
        jobs = [parse_worker_job(fields["payload"]) for _, fields in redis.items]
        self.assertEqual(
            [job.request_key for job in jobs],
            [f"acct-a:market-scan:{SESSION}", f"acct-c:market-scan:{SESSION}"],
        )
        self.assertEqual(
            {stream for stream, _ in redis.items}, {"stakes:stream:market_scan"}
        )
        self.assertEqual(jobs[0].payload["max_finalists"], 10)

    def test_job_identity_is_deterministic(self) -> None:
        first = build_market_scan_job(
            platform_account_id=ACCOUNT,
            session_date=SESSION,
            universe_id="platform_default",
        )
        second = build_market_scan_job(
            platform_account_id=ACCOUNT,
            session_date=SESSION,
            universe_id="platform_default",
        )

        self.assertEqual(first, second)
        self.assertEqual(first["request_key"], f"{ACCOUNT}:market-scan:{SESSION}")

    def records(self, symbol: str, bars: list[DailyBar]) -> list[AlpacaBarRecord]:
        return [
            AlpacaBarRecord(
                symbol=symbol,
                timestamp=f"{bar.session_date}T05:00:00Z",
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
            )
            for bar in bars
        ]

    def ingest(self, now: datetime, session_date: str | None = None):
        calls: list[tuple[str, str]] = []
        regimes = MemoryMarketRegimeRepository()
        spy = pullback_trend_bars(DAYS[-280:], start=300.0)
        ingestion = DataIngestionHandler(
            repository=MemoryMarketFeatureRepository(),
            gateway=StaticAlpacaHistoricalBarsGateway(
                {
                    "SPY": self.records("SPY", spy),
                    "MSFT": self.records("MSFT", pullback_trend_bars(DAYS[-280:])),
                }
            ),
            calendar=MarketCalendar(),
            feed="iex",
            now=lambda: now,
            regime_repository=regimes,
            post_ingestion=lambda session, snapshot: calls.append(
                (session, snapshot.regime)
            )
            or 1,
        )
        payload: dict[str, object] = {"universe_id": "platform_default"}
        if session_date:
            payload["session_date"] = session_date
        result = ingestion(
            parse_worker_job(
                json.dumps(
                    {
                        "schema_version": 1,
                        "job_id": "job-ingest",
                        "job_name": "data_ingestion",
                        "platform_account_id": "acct-market",
                        "requested_by_user_id": "system",
                        "trace_id": "trace-ingest",
                        "payload": payload,
                    }
                )
            )
        )
        return result, regimes, calls

    def test_ingestion_records_regime_then_enqueues_scans(self) -> None:
        result, regimes, calls = self.ingest(AFTER_CLOSE)

        snapshot = regimes.snapshots[("static", SESSION)]
        self.assertEqual(result["regime"]["regime"], snapshot.regime)
        self.assertEqual(snapshot.breadth_symbols, 2)
        self.assertEqual(calls, [(SESSION, snapshot.regime)])
        self.assertEqual(result["market_scans_enqueued"], 1)

    def test_lookback_holds_the_spy_history_with_headroom(self) -> None:
        sessions = [
            item.session_date
            for item in static_sessions_between(date(2024, 1, 1), date(2027, 12, 31))
        ]
        for day in (item for item in sessions if item >= date(2025, 3, 1)):
            window = [
                item
                for item in sessions
                if day - timedelta(days=INGESTION_LOOKBACK_DAYS) <= item <= day
            ]
            self.assertGreaterEqual(
                len(window), SPY_HISTORY_SESSIONS + 20, day.isoformat()
            )

    def test_catch_up_session_records_regime_without_scanning(self) -> None:
        result, regimes, calls = self.ingest(
            AFTER_CLOSE + timedelta(days=1), session_date=SESSION
        )

        self.assertIn(("static", SESSION), regimes.snapshots)
        self.assertEqual(calls, [])
        self.assertEqual(result["regime_reason"], "MARKET_SCAN_SESSION_NOT_LATEST")


if __name__ == "__main__":
    unittest.main()
