import json
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

from app.alpaca import (
    AlpacaBarRecord,
    AlpacaCredentials,
    AlpacaMarketDataHistoricalBarsGateway,
    StaticAlpacaHistoricalBarsGateway,
    _market_data_json,
)
from app.jobs import WorkerJobPayloadError, parse_worker_job
from app.market_calendar import MarketCalendar, static_sessions_between
from app.market_data_ingestion import (
    DataIngestionError,
    DataIngestionHandler,
    MarketDataIngestionScheduler,
    MemoryMarketFeatureRepository,
    build_data_ingestion_job,
)
from stakes_market_signals import (
    bars_from_canonical,
    canonical_series,
    compute_daily_features,
)

SESSION = date(2026, 11, 10)
AFTER_CLOSE = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)


def session_dates(count: int, end: date = SESSION) -> list[date]:
    sessions = static_sessions_between(end - timedelta(days=400), end)
    return [session.session_date for session in sessions][-count:]


def records(
    symbol: str, dates: list[date], *, start: float = 100.0, step: float = 0.5
) -> list[AlpacaBarRecord]:
    return [
        AlpacaBarRecord(
            symbol=symbol,
            timestamp=f"{day.isoformat()}T05:00:00Z",
            open=start + step * index,
            high=start + step * index + 1,
            low=start + step * index - 1,
            close=start + step * index + 0.25,
            volume=1_000_000,
        )
        for index, day in enumerate(dates)
    ]


def envelope(payload: dict[str, object]):
    return parse_worker_job(
        json.dumps(
            {
                "schema_version": 1,
                "job_id": "job-1",
                "job_name": "data_ingestion",
                "queue_name": "stakes:data_ingestion",
                "platform_account_id": "acct-market",
                "requested_by_user_id": "system",
                "trace_id": "trace-1",
                "request_key": "market-data:test",
                "payload": payload,
            }
        )
    )


def handler(
    bars, repository=None
) -> tuple[DataIngestionHandler, MemoryMarketFeatureRepository]:
    repository = repository or MemoryMarketFeatureRepository()
    return (
        DataIngestionHandler(
            repository=repository,
            gateway=StaticAlpacaHistoricalBarsGateway(bars),
            calendar=MarketCalendar(),
            feed="iex",
            now=lambda: AFTER_CLOSE,
        ),
        repository,
    )


class DataIngestionPayloadTests(unittest.TestCase):
    def test_accepts_exactly_one_selector(self) -> None:
        for payload in (
            {"symbol": "AAPL"},
            {"symbols": ["AAPL", "MSFT"]},
            {"universe_id": "platform_default", "session_date": "2026-11-10"},
        ):
            with self.subTest(payload=payload):
                self.assertEqual(envelope(payload).payload, payload)

    def test_rejects_zero_or_multiple_selectors(self) -> None:
        for payload in ({}, {"symbol": "AAPL", "universe_id": "platform_default"}):
            with self.subTest(payload=payload):
                with self.assertRaises(WorkerJobPayloadError):
                    envelope(payload)


class DataIngestionHandlerTests(unittest.TestCase):
    def test_writes_reproducible_rows_for_latest_completed_session(self) -> None:
        dates = session_dates(260)
        ingest, repository = handler(
            {"AAPL": records("AAPL", dates), "SPY": records("SPY", dates, step=0.2)}
        )

        result = ingest(envelope({"symbols": ["AAPL", "SPY"]}))
        rerun = ingest(envelope({"symbols": ["AAPL", "SPY"]}))

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["session_date"], "2026-11-10")
        self.assertEqual(result["rows_written"], 2)
        self.assertEqual(result["feed"], "static")
        self.assertEqual(rerun["rows_written"], 2)
        self.assertEqual(len(repository.rows), 2)
        aapl = repository.rows[("ALPACA", "static", "all", "AAPL", "2026-11-10")]
        self.assertEqual(aapl.data_status, "fresh")
        self.assertIsNotNone(aapl.features.sma_200)
        self.assertIsNotNone(aapl.features.rs_spy_20)
        self.assertEqual(len(aapl.features.input_hash), 64)

    def test_short_history_keeps_long_windows_null(self) -> None:
        dates = session_dates(120)
        ingest, repository = handler(
            {
                "NEWCO": records("NEWCO", dates),
                "SPY": records("SPY", session_dates(260)),
            }
        )

        ingest(envelope({"symbol": "NEWCO"}))

        row = repository.rows[("ALPACA", "static", "all", "NEWCO", "2026-11-10")]
        self.assertEqual(row.data_status, "fresh")
        self.assertIsNone(row.features.sma_200)
        self.assertIsNone(row.features.high_52w)
        self.assertIsNotNone(row.features.sma_50)

    def test_missing_latest_bar_and_gaps_are_reported_not_fabricated(self) -> None:
        dates = session_dates(260)
        gapped = [*dates[:100], *dates[101:]]
        ingest, repository = handler(
            {
                "STALE": records("STALE", dates[:-1]),
                "GAPPY": records("GAPPY", gapped),
                "SPY": records("SPY", dates),
            }
        )

        result = ingest(envelope({"symbols": ["STALE", "GAPPY", "NOBAR"]}))

        self.assertEqual(
            result["skipped_symbols"],
            {"STALE": "LATEST_SESSION_BAR_MISSING", "NOBAR": "NO_BARS"},
        )
        self.assertEqual(result["incomplete_symbols"], {"GAPPY": "COVERAGE_GAP"})
        gappy = repository.rows[("ALPACA", "static", "all", "GAPPY", "2026-11-10")]
        self.assertEqual(gappy.data_status, "incomplete")
        self.assertEqual(
            {key[3] for key in repository.rows},
            {"GAPPY"},
        )

    def test_holiday_session_is_skipped(self) -> None:
        ingest, repository = handler({})

        result = ingest(envelope({"symbol": "AAPL", "session_date": "2026-11-26"}))

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason_code"], "MARKET_CLOSED")
        self.assertEqual(repository.rows, {})

    def test_before_close_plus_delay_targets_previous_session(self) -> None:
        dates = session_dates(30, end=date(2026, 11, 9))
        ingest = DataIngestionHandler(
            repository=MemoryMarketFeatureRepository(),
            gateway=StaticAlpacaHistoricalBarsGateway(
                {"AAPL": records("AAPL", dates), "SPY": records("SPY", dates)}
            ),
            calendar=MarketCalendar(),
            feed="iex",
            now=lambda: datetime(2026, 11, 10, 21, 10, tzinfo=UTC),
        )
        result = ingest(envelope({"symbol": "AAPL"}))
        self.assertEqual(result["session_date"], "2026-11-09")
        self.assertEqual(result["rows_written"], 1)

    def test_invalid_requests_fail_without_retry(self) -> None:
        ingest, _ = handler({})
        for payload in (
            {"universe_id": "unknown"},
            {"symbol": "AAPL", "timeframe": "1Hour"},
            {"symbol": "AAPL", "session_date": "11/10/2026"},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(DataIngestionError):
                    ingest(envelope(payload))

    def test_universe_includes_benchmark(self) -> None:
        dates = session_dates(30)
        ingest, repository = handler({"SPY": records("SPY", dates)})

        result = ingest(envelope({"universe_id": "platform_default"}))

        self.assertGreater(result["symbols_requested"], 50)
        self.assertIn(("ALPACA", "static", "all", "SPY", "2026-11-10"), repository.rows)

    def test_explicit_date_must_be_a_completed_session(self) -> None:
        dates = session_dates(30)
        bars = {"AAPL": records("AAPL", dates), "SPY": records("SPY", dates)}
        repository = MemoryMarketFeatureRepository()
        before_close = DataIngestionHandler(
            repository=repository,
            gateway=StaticAlpacaHistoricalBarsGateway(bars),
            calendar=MarketCalendar(),
            feed="iex",
            now=lambda: datetime(2026, 11, 10, 21, 10, tzinfo=UTC),
        )

        result = before_close(
            envelope({"symbol": "AAPL", "session_date": "2026-11-10"})
        )
        historical = before_close(
            envelope({"symbol": "AAPL", "session_date": "2026-11-09"})
        )

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason_code"], "SESSION_NOT_COMPLETED")
        self.assertEqual(historical["status"], "completed")
        self.assertEqual(
            {key[4] for key in repository.rows},
            {"2026-11-09"},
        )

    def test_relative_strength_uses_same_benchmark_dates(self) -> None:
        dates = session_dates(260)
        missing_start_20 = dates[-21]
        spy_dates = [day for day in dates if day != missing_start_20]
        ingest, repository = handler(
            {"AAPL": records("AAPL", dates), "SPY": records("SPY", spy_dates)}
        )

        result = ingest(envelope({"symbol": "AAPL"}))

        aapl = repository.rows[("ALPACA", "static", "all", "AAPL", "2026-11-10")]
        self.assertEqual(aapl.data_status, "fresh")
        self.assertIsNone(aapl.features.rs_spy_20)
        self.assertIsNotNone(aapl.features.rs_spy_60)
        self.assertEqual(result["benchmark_status"], "incomplete")
        self.assertEqual(result["benchmark_reason"], "COVERAGE_GAP")

    def test_rows_recompute_exactly_from_stored_snapshots(self) -> None:
        dates = session_dates(260)
        ingest, repository = handler(
            {"AAPL": records("AAPL", dates), "SPY": records("SPY", dates, step=0.2)}
        )

        ingest(envelope({"symbols": ["AAPL", "SPY"]}))

        aapl = repository.rows[("ALPACA", "static", "all", "AAPL", "2026-11-10")]
        spy = repository.rows[("ALPACA", "static", "all", "SPY", "2026-11-10")]
        bars = repository.snapshots[aapl.bars_snapshot_hash].bars
        benchmark = repository.snapshots[aapl.benchmark_snapshot_hash].bars
        rebuilt = compute_daily_features(
            "AAPL",
            bars_from_canonical(canonical_series(bars)),
            bars_from_canonical(canonical_series(benchmark)),
        )
        self.assertEqual(rebuilt, aapl.features)
        self.assertEqual(aapl.benchmark_snapshot_hash, spy.bars_snapshot_hash)
        self.assertIsNone(spy.benchmark_snapshot_hash)
        self.assertEqual(len(repository.snapshots), 2)


class ProviderBatchTests(unittest.TestCase):
    def test_records_alpaca_request_ids_per_symbol(self) -> None:
        pages = iter(
            [
                (
                    "req-1",
                    {
                        "bars": {
                            "AAPL": [
                                {
                                    "t": "2026-11-10T05:00:00Z",
                                    "o": 1,
                                    "h": 2,
                                    "l": 1,
                                    "c": 2,
                                    "v": 10,
                                }
                            ]
                        },
                        "next_page_token": "page-2",
                    },
                ),
                (
                    "req-2",
                    {
                        "bars": {
                            "SPY": [
                                {
                                    "t": "2026-11-10T05:00:00Z",
                                    "o": 3,
                                    "h": 4,
                                    "l": 3,
                                    "c": 4,
                                    "v": 20,
                                }
                            ]
                        },
                        "next_page_token": None,
                    },
                ),
            ]
        )

        def respond(_credentials, *, query, provider_request_ids=None):
            request_id, payload = next(pages)
            provider_request_ids.append(request_id)
            return payload

        with (
            patch.dict(
                os.environ,
                {
                    "ALPACA_MARKET_DATA_API_KEY": "market-key",
                    "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                },
                clear=True,
            ),
            patch("app.alpaca._market_data_json", side_effect=respond),
        ):
            batch = AlpacaMarketDataHistoricalBarsGateway().fetch_daily_bars_batch(
                symbols=["AAPL", "SPY"],
                start_date="2026-11-10",
                end_date="2026-11-10",
            )

        self.assertEqual(
            batch.provider_request_ids_by_symbol,
            {"AAPL": ("req-1",), "SPY": ("req-2",)},
        )
        self.assertEqual(
            batch.request_metadata.provider_request_ids, ("req-1", "req-2")
        )

    def test_market_data_json_captures_response_request_id(self) -> None:
        class Response:
            headers = {"X-Request-ID": "alpaca-req-9"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, *args):
                return b'{"bars": {}}'

        collected: list[str] = []
        with patch("app.alpaca.urlopen", return_value=Response()):
            payload = _market_data_json(
                AlpacaCredentials("key", "secret", "https://data.alpaca.markets"),
                query={"symbols": "AAPL"},
                provider_request_ids=collected,
            )

        self.assertEqual(payload, {"bars": {}})
        self.assertEqual(collected, ["alpaca-req-9"])

    def test_batches_symbols_and_uses_configured_feed(self) -> None:
        pages = [
            {
                "bars": {
                    "AAPL": [
                        {
                            "t": "2026-11-10T05:00:00Z",
                            "o": 1,
                            "h": 2,
                            "l": 1,
                            "c": 2,
                            "v": 10,
                        }
                    ]
                },
                "next_page_token": "page-2",
            },
            {
                "bars": {
                    "MSFT": [
                        {
                            "t": "2026-11-10T05:00:00Z",
                            "o": 3,
                            "h": 4,
                            "l": 3,
                            "c": 4,
                            "v": 20,
                        }
                    ]
                },
                "next_page_token": None,
            },
        ]
        with (
            patch.dict(
                os.environ,
                {
                    "ALPACA_MARKET_DATA_API_KEY": "market-key",
                    "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                    "ALPACA_MARKET_DATA_FEED": "sip",
                },
                clear=True,
            ),
            patch("app.alpaca._market_data_json", side_effect=pages) as request,
        ):
            batch = AlpacaMarketDataHistoricalBarsGateway().fetch_daily_bars_batch(
                symbols=["msft", "aapl"],
                start_date="2026-11-10",
                end_date="2026-11-10",
            )

        query = request.call_args_list[0].kwargs["query"]
        self.assertEqual(query["symbols"], "AAPL,MSFT")
        self.assertEqual(query["feed"], "sip")
        self.assertEqual(
            request.call_args_list[1].kwargs["query"]["page_token"], "page-2"
        )
        self.assertEqual(sorted(batch.bars_by_symbol), ["AAPL", "MSFT"])
        self.assertEqual(batch.request_metadata.feed, "sip")
        self.assertEqual(batch.request_metadata.source, "provider")
        self.assertNotEqual(batch.request_metadata.requested_at, "2026-05-13T15:30:00Z")

    def test_rejects_bars_for_unrequested_symbols(self) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "ALPACA_MARKET_DATA_API_KEY": "market-key",
                    "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                },
                clear=True,
            ),
            patch(
                "app.alpaca._market_data_json",
                return_value={"bars": {"TSLA": []}, "next_page_token": None},
            ),
        ):
            with self.assertRaisesRegex(
                ValueError, "ALPACA_MARKET_DATA_RESPONSE_INVALID"
            ):
                AlpacaMarketDataHistoricalBarsGateway().fetch_daily_bars_batch(
                    symbols=["AAPL", "MSFT"],
                    start_date="2026-11-10",
                    end_date="2026-11-10",
                )


class FakeRedis:
    """Executes PUBLISH_ONCE_SCRIPT semantics: all or nothing."""

    def __init__(self, length: int = 0, fail_xadd: bool = False) -> None:
        self.keys: dict[str, str] = {}
        self.items: list[tuple[str, dict[str, str]]] = []
        self.length = length
        self.fail_xadd = fail_xadd

    def xlen(self, name):
        return self.length

    def eval(self, script, numkeys, *keys_and_args):
        self.last_script = script
        stream, marker = keys_and_args[:numkeys]
        _maxlen, event_id, payload, _ttl = keys_and_args[numkeys:]
        if marker in self.keys:
            return 0
        if self.fail_xadd:
            raise ConnectionError("redis unavailable")
        self.items.append((stream, {"event_id": event_id, "payload": payload}))
        self.keys[marker] = event_id
        return 1


class MarketDataSchedulerTests(unittest.TestCase):
    def scheduler(
        self,
        redis: FakeRedis,
        repository: MemoryMarketFeatureRepository | None = None,
    ) -> MarketDataIngestionScheduler:
        return MarketDataIngestionScheduler(
            queue_client=redis,
            calendar=MarketCalendar(),
            repository=repository or MemoryMarketFeatureRepository(),
            platform_account_id="acct-market",
            universe_id="platform_default",
            catch_up_sessions=3,
        )

    def published_sessions(self, redis: FakeRedis) -> list[str]:
        return [
            parse_worker_job(fields["payload"]).payload["session_date"]
            for _queue, fields in redis.items
        ]

    def test_enqueues_each_unprocessed_session_once_oldest_first(self) -> None:
        redis = FakeRedis()
        scheduler = self.scheduler(redis)

        self.assertEqual(scheduler.enqueue_due_sessions(AFTER_CLOSE), 3)
        self.assertEqual(
            scheduler.enqueue_due_sessions(AFTER_CLOSE + timedelta(minutes=5)), 0
        )

        self.assertEqual(
            self.published_sessions(redis),
            ["2026-11-06", "2026-11-09", "2026-11-10"],
        )
        queue_name, fields = redis.items[-1]
        self.assertEqual(queue_name, "stakes:stream:data_ingestion")
        job = parse_worker_job(fields["payload"])
        self.assertEqual(job.request_key, "market-data:platform_default:2026-11-10")
        self.assertEqual(
            job.payload,
            {
                "universe_id": "platform_default",
                "session_date": "2026-11-10",
                "timeframe": "1Day",
            },
        )

    def test_catch_up_skips_sessions_that_already_have_rows(self) -> None:
        repository = MemoryMarketFeatureRepository()
        dates = session_dates(30, end=date(2026, 11, 6))
        DataIngestionHandler(
            repository=repository,
            gateway=StaticAlpacaHistoricalBarsGateway({"SPY": records("SPY", dates)}),
            calendar=MarketCalendar(),
            feed="iex",
            now=lambda: AFTER_CLOSE,
        )(envelope({"symbol": "SPY", "session_date": "2026-11-06"}))
        redis = FakeRedis()

        self.scheduler(redis, repository).enqueue_due_sessions(AFTER_CLOSE)

        self.assertEqual(self.published_sessions(redis), ["2026-11-09", "2026-11-10"])

    def test_failed_publish_does_not_suppress_retry(self) -> None:
        redis = FakeRedis(fail_xadd=True)
        scheduler = self.scheduler(redis)

        with self.assertRaises(ConnectionError):
            scheduler.enqueue_due_sessions(AFTER_CLOSE)
        self.assertEqual(redis.keys, {})

        redis.fail_xadd = False
        self.assertEqual(scheduler.enqueue_due_sessions(AFTER_CLOSE), 3)

    def test_publish_script_writes_stream_before_marker(self) -> None:
        redis = FakeRedis()
        self.scheduler(redis).enqueue_due_sessions(AFTER_CLOSE)

        script = redis.last_script
        self.assertLess(script.index("'XADD'"), script.index("'SET'"))
        self.assertIn("'EXISTS', KEYS[2]", script)

    def test_backpressure_defers_enqueue(self) -> None:
        redis = FakeRedis(length=10_000)
        self.assertEqual(self.scheduler(redis).enqueue_due_sessions(AFTER_CLOSE), 0)
        self.assertEqual(redis.items, [])
        self.assertEqual(redis.keys, {})

    def test_requires_platform_account_and_known_universe(self) -> None:
        for platform_account_id, universe_id in (
            ("", "platform_default"),
            ("acct", "unknown"),
        ):
            with self.subTest(universe_id=universe_id):
                with self.assertRaises(ValueError):
                    MarketDataIngestionScheduler(
                        queue_client=FakeRedis(),
                        calendar=MarketCalendar(),
                        repository=MemoryMarketFeatureRepository(),
                        platform_account_id=platform_account_id,
                        universe_id=universe_id,
                    )

    def test_job_identity_is_deterministic(self) -> None:
        first = build_data_ingestion_job(
            platform_account_id="acct",
            universe_id="platform_default",
            session_date=SESSION,
        )
        second = build_data_ingestion_job(
            platform_account_id="acct",
            universe_id="platform_default",
            session_date=SESSION,
        )
        self.assertEqual(first["job_id"], second["job_id"])


if __name__ == "__main__":
    unittest.main()
