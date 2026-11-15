import json
import logging
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from unittest import mock

from app.consumer import default_job_handlers
from app.jobs import WorkerJobEnvelope, job_queue_class, parse_worker_job
from app.market_calendar import MarketCalendar
from app.plan_notifications import FanoutPublisher, MemoryPlanNotificationStore
from app.pre_open_check import (
    GAP_CHECK_INPUT,
    PRE_OPEN_WINDOW_CLOSED,
    QUOTE_INVALID,
    QUOTE_STALE,
    QUOTE_UNAVAILABLE,
    MemoryPreOpenRepository,
    OpenPlan,
    PreOpenCheckError,
    PreOpenCheckHandler,
    PreOpenCheckScheduler,
    build_pre_open_check_job,
)
from stakes_market_signals.trade_call import LatestQuote
from stakes_runtime.config import WorkerQueueClass

SESSION = "2026-11-10"
PREVIOUS = "2026-11-09"
PRE_OPEN = datetime(2026, 11, 10, 14, 0, tzinfo=UTC)
OPEN = datetime(2026, 11, 10, 14, 30, tzinfo=UTC)
QUOTED_AT = "2026-11-10T13:58:00Z"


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


class StaticQuotes:
    def __init__(self, quotes: dict[str, LatestQuote | Exception]) -> None:
        self.quotes = quotes
        self.calls: list[str] = []

    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        self.calls.append(symbol)
        quote = self.quotes[symbol]
        if isinstance(quote, Exception):
            raise quote
        return quote


def quote(price: float, *, timestamp: str = QUOTED_AT, spread: float = 0.02):
    return LatestQuote(
        bid=round(price - spread / 2, 4),
        ask=round(price + spread / 2, 4),
        timestamp=timestamp,
        request_id="req-1",
    )


def plan(
    plan_id: str,
    symbol: str,
    *,
    state: str = "WAITING",
    account: str = "acct-a",
    valid_until: str = "2026-11-20",
) -> OpenPlan:
    return OpenPlan(
        id=plan_id,
        platform_account_id=account,
        symbol=symbol,
        setup_type="pullback_trend",
        state=state,
        entry_low=100.0,
        entry_high=102.0,
        invalidation_price=96.0,
        valid_until=valid_until,
    )


def envelope(session_date: object = SESSION) -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id="job-pre-open",
        job_name="pre_open_check",
        queue_name="stakes:pre_open_check",
        platform_account_id="acct-market",
        requested_by_user_id="system",
        trace_id="pre-open-check-2026-11-10",
        request_key=f"pre-open:{SESSION}",
        payload={"session_date": session_date},
    )


def daily_plans() -> list[OpenPlan]:
    return [
        plan("tp-arm", "ARM"),
        plan("tp-gap", "GAP", state="ARMED"),
        plan("tp-inv", "INV", account="acct-b"),
        plan("tp-exp", "EXP", valid_until=PREVIOUS),
        plan("tp-hold", "HOLD", state="ARMED"),
    ]


def daily_quotes() -> dict[str, LatestQuote | Exception]:
    return {
        "ARM": quote(101.0),
        "GAP": quote(104.5),
        "INV": quote(95.0),
        "EXP": quote(101.0),
        "HOLD": quote(103.0),
    }


def daily_atr() -> dict[tuple[str, str], float]:
    return {(symbol, PREVIOUS): 2.0 for symbol in ("ARM", "GAP", "INV", "EXP", "HOLD")}


class PreOpenCheckHandlerTests(unittest.TestCase):
    def build(
        self,
        plans: list[OpenPlan],
        quotes: dict[str, LatestQuote | Exception],
        *,
        atr: dict[tuple[str, str], float] | None = None,
        now: datetime = PRE_OPEN + timedelta(minutes=5),
        redis: FakeRedis | None = None,
        max_quote_age: timedelta = timedelta(minutes=30),
    ):
        self.repository = MemoryPreOpenRepository(
            plans, atr=daily_atr() if atr is None else atr
        )
        self.store = MemoryPlanNotificationStore()
        self.redis = redis or FakeRedis()
        self.quotes = StaticQuotes(quotes)
        return PreOpenCheckHandler(
            repository=self.repository,
            quotes=self.quotes,
            calendar=MarketCalendar(),
            notifications=self.store,
            publisher=FanoutPublisher(self.redis),
            now=lambda: now,
            max_quote_age=max_quote_age,
        )

    def states(self) -> dict[str, str]:
        return {plan.id: plan.state for plan in self.repository.plans.values()}

    def test_applies_each_outcome_with_an_event_and_audit(self) -> None:
        result = self.build(daily_plans(), daily_quotes())(envelope())

        self.assertEqual(
            self.states(),
            {
                "tp-arm": "ARMED",
                "tp-gap": "GAPPED_ABANDON",
                "tp-inv": "INVALIDATED",
                "tp-exp": "EXPIRED",
                "tp-hold": "ARMED",
            },
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["plans_checked"], 5)
        self.assertEqual(result["transitions_applied"], 4)
        self.assertEqual(
            result["transitions_by_state"],
            {"ARMED": 1, "EXPIRED": 1, "GAPPED_ABANDON": 1, "INVALIDATED": 1},
        )
        self.assertEqual(result["orders_submitted"], 0)
        events = {event["plan_id"]: event for event in self.repository.events.values()}
        self.assertEqual(
            {plan_id: event["reason_code"] for plan_id, event in events.items()},
            {
                "tp-arm": "PRE_OPEN_ENTERED_ENTRY_ZONE",
                "tp-gap": "PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE",
                "tp-inv": "PRE_OPEN_BELOW_INVALIDATION",
                "tp-exp": "PRE_OPEN_PLAN_EXPIRED",
            },
        )
        self.assertEqual(events["tp-arm"]["from_state"], "WAITING")
        self.assertEqual(events["tp-arm"]["observed_price"], 101.0)
        self.assertEqual(events["tp-arm"]["observed_at"], QUOTED_AT)
        self.assertEqual(events["tp-inv"]["platform_account_id"], "acct-b")
        audits = list(self.repository.audit_events.values())
        self.assertEqual(len(audits), 4)
        self.assertEqual(
            {audit["action"] for audit in audits}, {"trade_plan.state_changed"}
        )
        self.assertIn(
            "TRADE_PLAN_ARMED_TO_GAPPED_ABANDON",
            next(a for a in audits if a["object_id"] == "tp-gap")["reason_codes"],
        )

    def test_notifies_only_armed_gapped_and_invalidated_plans(self) -> None:
        self.build(daily_plans(), daily_quotes())(envelope())

        types = {
            row["template_data"]["plan_id"]: row["notification_type"]
            for row in self.store.broadcasts.values()
        }
        self.assertEqual(
            types,
            {
                "tp-arm": "recommendations.plan_armed",
                "tp-gap": "recommendations.plan_gapped_abandon",
                "tp-inv": "recommendations.plan_invalidated",
            },
        )
        jobs = [parse_worker_job(fields["payload"]) for _, fields in self.redis.items]
        self.assertEqual(
            {stream for stream, _ in self.redis.items},
            {"stakes:stream:notification_fanout"},
        )
        self.assertEqual(len(jobs), 3)
        broadcasts = {row["id"]: row for row in self.store.broadcasts.values()}
        for job in jobs:
            row = broadcasts[job.payload["broadcast_id"]]
            self.assertEqual(job.job_name, "notification_fanout")
            self.assertEqual(job.platform_account_id, row["platform_account_id"])
            self.assertEqual(job.correlation_id, f"pre-open:{SESSION}")

    def test_rerun_writes_nothing_and_notifies_nobody_again(self) -> None:
        handler = self.build(daily_plans(), daily_quotes())
        handler(envelope())
        events = dict(self.repository.events)
        audits = dict(self.repository.audit_events)
        broadcasts = dict(self.store.broadcasts)

        result = handler(envelope())

        self.assertEqual(result["transitions_applied"], 0)
        self.assertEqual(result["notifications_published"], 0)
        self.assertEqual(self.repository.events, events)
        self.assertEqual(self.repository.audit_events, audits)
        self.assertEqual(self.store.broadcasts, broadcasts)
        self.assertEqual(len(self.redis.items), 3)

    def test_failed_fanout_publish_is_retried_without_duplicate_writes(self) -> None:
        redis = FakeRedis(fail_xadd=True)
        handler = self.build(daily_plans(), daily_quotes(), redis=redis)
        with self.assertRaises(ConnectionError):
            handler(envelope())
        self.assertEqual(len(self.repository.events), 4)
        self.assertEqual(redis.keys, {})

        redis.fail_xadd = False
        result = handler(envelope())

        self.assertEqual(result["transitions_applied"], 0)
        self.assertEqual(result["notifications_published"], 3)
        self.assertEqual(len(self.repository.events), 4)
        self.assertEqual(len(self.store.broadcasts), 3)
        self.assertEqual(handler(envelope())["notifications_published"], 0)

    def test_plan_changed_since_read_is_not_overwritten(self) -> None:
        handler = self.build([plan("tp-arm", "ARM")], {"ARM": quote(101.0)})
        stale_read = self.repository.open_plans()
        self.repository.plans["tp-arm"] = plan("tp-arm", "ARM", state="CONVERTED")
        self.repository.open_plans = lambda: stale_read  # type: ignore[method-assign]

        result = handler(envelope())

        self.assertEqual(result["transitions_applied"], 0)
        self.assertEqual(self.states(), {"tp-arm": "CONVERTED"})
        self.assertEqual(self.repository.events, {})
        self.assertEqual(self.store.broadcasts, {})

    def test_unusable_quotes_skip_price_rules_but_not_expiry(self) -> None:
        plans = [
            plan("tp-stale", "STALE"),
            plan("tp-missing", "MISSING"),
            plan("tp-bad", "BAD"),
            plan("tp-crossed", "CROSSED"),
            plan("tp-exp", "EXPQ", valid_until=PREVIOUS),
        ]
        quotes = {
            "STALE": quote(101.0, timestamp="2026-11-09T20:59:00Z"),
            "MISSING": RuntimeError("ALPACA_QUOTE_PROVIDER_ERROR"),
            "BAD": LatestQuote(0.0, 101.0, QUOTED_AT, "req"),
            "CROSSED": LatestQuote(101.5, 101.0, QUOTED_AT, "req"),
            "EXPQ": RuntimeError("ALPACA_QUOTE_PROVIDER_ERROR"),
        }

        result = self.build(plans, quotes)(envelope())

        self.assertEqual(
            self.states(),
            {
                "tp-stale": "WAITING",
                "tp-missing": "WAITING",
                "tp-bad": "WAITING",
                "tp-crossed": "WAITING",
                "tp-exp": "EXPIRED",
            },
        )
        self.assertEqual(
            result["skipped_by_reason"],
            {QUOTE_INVALID: 2, QUOTE_STALE: 1, QUOTE_UNAVAILABLE: 2},
        )
        self.assertEqual(self.store.broadcasts, {})

    def test_future_quote_is_stale(self) -> None:
        result = self.build(
            [plan("tp-arm", "ARM")],
            {"ARM": quote(101.0, timestamp="2026-11-10T14:20:00Z")},
        )(envelope())
        self.assertEqual(result["skipped_by_reason"], {QUOTE_STALE: 1})
        self.assertEqual(self.states(), {"tp-arm": "WAITING"})

    def test_quote_age_limit_is_inclusive_at_the_boundary(self) -> None:
        now = datetime(2026, 11, 10, 14, 25, tzinfo=UTC)
        cases = {
            "2026-11-10T13:55:00Z": ("ARMED", {}),
            "2026-11-10T13:54:59Z": ("WAITING", {QUOTE_STALE: 1}),
        }
        for quoted_at, (state, skipped) in cases.items():
            with self.subTest(quoted_at=quoted_at):
                result = self.build(
                    [plan("tp-arm", "ARM")],
                    {"ARM": quote(101.0, timestamp=quoted_at)},
                    now=now,
                )(envelope())
                self.assertEqual(self.states(), {"tp-arm": state})
                self.assertEqual(result["skipped_by_reason"], skipped)

    def test_quote_age_limit_is_configurable(self) -> None:
        result = self.build(
            [plan("tp-arm", "ARM")],
            {"ARM": quote(101.0)},
            max_quote_age=timedelta(minutes=5),
        )(envelope())
        self.assertEqual(result["skipped_by_reason"], {QUOTE_STALE: 1})
        with self.assertRaises(ValueError):
            self.build([], {}, max_quote_age=timedelta(0))

    def test_max_quote_age_setting_defaults_to_thirty_and_must_be_positive(
        self,
    ) -> None:
        from app.config import Settings
        from stakes_runtime.errors import StakesError

        name = "STAKES_PRE_OPEN_MAX_QUOTE_AGE_MINUTES"
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(name, None)
            self.assertEqual(Settings().pre_open_max_quote_age_minutes, 30)
        with mock.patch.dict(os.environ, {name: "45"}):
            self.assertEqual(Settings().pre_open_max_quote_age_minutes, 45)
        for value in ("0", "-5"):
            with self.subTest(value=value):
                with mock.patch.dict(os.environ, {name: value}):
                    with self.assertRaises(StakesError):
                        Settings()

    def test_quotes_are_fetched_once_per_symbol(self) -> None:
        self.build(
            [plan("tp-1", "ARM"), plan("tp-2", "ARM", account="acct-b")],
            {"ARM": quote(101.0)},
        )(envelope())
        self.assertEqual(self.quotes.calls, ["ARM"])
        self.assertEqual(self.states(), {"tp-1": "ARMED", "tp-2": "ARMED"})

    def test_missing_atr_skips_the_gap_rule_and_reports_it(self) -> None:
        result = self.build(
            [plan("tp-gap", "GAP", state="ARMED"), plan("tp-arm", "ARM")],
            {"GAP": quote(110.0), "ARM": quote(101.0)},
            atr={("ARM", PREVIOUS): 2.0},
        )(envelope())

        self.assertEqual(self.states(), {"tp-gap": "ARMED", "tp-arm": "ARMED"})
        self.assertEqual(result["gap_check_unavailable"], 1)
        self.assertEqual(result["missing_inputs"], [GAP_CHECK_INPUT])

    def test_atr_from_an_older_session_is_not_used(self) -> None:
        result = self.build(
            [plan("tp-gap", "GAP", state="ARMED")],
            {"GAP": quote(110.0)},
            atr={("GAP", "2026-11-06"): 2.0},
        )(envelope())
        self.assertEqual(self.states(), {"tp-gap": "ARMED"})
        self.assertEqual(result["missing_inputs"], [GAP_CHECK_INPUT])

    def test_after_the_open_only_expiry_is_applied(self) -> None:
        plans = [plan("tp-arm", "ARM"), plan("tp-exp", "EXP", valid_until=PREVIOUS)]
        result = self.build(plans, {}, now=OPEN)(envelope())

        self.assertEqual(self.quotes.calls, [])
        self.assertEqual(self.states(), {"tp-arm": "WAITING", "tp-exp": "EXPIRED"})
        self.assertEqual(result["skipped_by_reason"], {PRE_OPEN_WINDOW_CLOSED: 2})
        event = next(iter(self.repository.events.values()))
        self.assertEqual(event["observed_at"], "2026-11-10T14:00:00Z")
        self.assertIsNone(event["observed_price"])

    def test_before_nine_and_on_closed_days_nothing_is_read(self) -> None:
        cases = [
            (SESSION, PRE_OPEN - timedelta(seconds=1), "PRE_OPEN_NOT_STARTED"),
            ("2026-11-26", datetime(2026, 11, 26, 14, 5, tzinfo=UTC), "MARKET_CLOSED"),
            ("2026-11-14", datetime(2026, 11, 14, 14, 5, tzinfo=UTC), "MARKET_CLOSED"),
        ]
        for session_date, now, reason in cases:
            with self.subTest(session_date=session_date):
                handler = self.build([plan("tp-arm", "ARM")], {}, now=now)
                self.repository.open_plans = None  # type: ignore[assignment]
                result = handler(envelope(session_date))
                self.assertEqual(result["status"], "skipped")
                self.assertEqual(result["reason_code"], reason)

    def test_early_close_session_runs_normally(self) -> None:
        handler = self.build(
            [plan("tp-arm", "ARM", valid_until="2026-12-04")],
            {"ARM": quote(101.0, timestamp="2026-11-27T13:58:00Z")},
            atr={("ARM", "2026-11-25"): 2.0},
            now=datetime(2026, 11, 27, 14, 5, tzinfo=UTC),
        )
        result = handler(envelope("2026-11-27"))
        self.assertEqual(result["transitions_applied"], 1)
        self.assertEqual(self.states(), {"tp-arm": "ARMED"})

    def test_rejects_malformed_requests(self) -> None:
        handler = self.build([], {})
        for value in (None, "11/10/2026"):
            with self.subTest(value=value):
                with self.assertRaises(PreOpenCheckError):
                    handler(envelope(value))
        wrong = WorkerJobEnvelope(
            job_id="job-1",
            job_name="plan_outcomes",
            queue_name="stakes:plan_outcomes",
            platform_account_id="acct",
            requested_by_user_id="system",
            trace_id="trace",
            request_key=None,
            payload={"session_date": SESSION},
        )
        with self.assertRaises(PreOpenCheckError):
            handler(wrong)

    def test_handler_is_registered_only_when_injected(self) -> None:
        logger = logging.getLogger("test-pre-open")
        logger.disabled = True
        self.assertNotIn("pre_open_check", default_job_handlers(logger))
        handlers = default_job_handlers(
            logger, pre_open_check_handler=self.build([], {})
        )
        self.assertIn("pre_open_check", handlers)
        self.assertEqual(job_queue_class("pre_open_check"), WorkerQueueClass.COMPUTE)


class PreOpenCheckSchedulerTests(unittest.TestCase):
    def scheduler(self, redis: FakeRedis) -> PreOpenCheckScheduler:
        return PreOpenCheckScheduler(
            queue_client=redis,
            calendar=MarketCalendar(),
            platform_account_id="acct-market",
        )

    def published(self, redis: FakeRedis) -> list[str]:
        return [
            parse_worker_job(fields["payload"]).payload["session_date"]
            for _, fields in redis.items
        ]

    def test_publishes_once_from_nine_until_the_open(self) -> None:
        redis = FakeRedis()
        scheduler = self.scheduler(redis)

        self.assertEqual(scheduler.enqueue_due_session(PRE_OPEN), 1)
        self.assertEqual(
            scheduler.enqueue_due_session(PRE_OPEN + timedelta(minutes=10)), 0
        )
        self.assertEqual(self.published(redis), [SESSION])
        stream, fields = redis.items[0]
        self.assertEqual(stream, "stakes:stream:pre_open_check")
        job = parse_worker_job(fields["payload"])
        self.assertEqual(job.job_name, "pre_open_check")
        self.assertEqual(job.request_key, f"pre-open:{SESSION}")
        self.assertEqual(job.platform_account_id, "acct-market")
        self.assertEqual(job.requested_by_user_id, "system")
        self.assertEqual(job.payload, {"session_date": SESSION})

    def test_not_due_outside_the_pre_open_window(self) -> None:
        for now in (
            PRE_OPEN - timedelta(seconds=1),
            OPEN,
            OPEN + timedelta(hours=3),
            datetime(2026, 11, 10, 3, 0, tzinfo=UTC),
        ):
            with self.subTest(now=now):
                redis = FakeRedis()
                self.assertEqual(self.scheduler(redis).enqueue_due_session(now), 0)
                self.assertEqual(redis.items, [])

    def test_late_scan_inside_the_window_still_publishes(self) -> None:
        redis = FakeRedis()
        self.assertEqual(
            self.scheduler(redis).enqueue_due_session(OPEN - timedelta(seconds=1)), 1
        )

    def test_missed_window_is_not_caught_up_the_next_day(self) -> None:
        redis = FakeRedis()
        scheduler = self.scheduler(redis)
        scheduler.enqueue_due_session(OPEN + timedelta(minutes=1))
        scheduler.enqueue_due_session(datetime(2026, 11, 11, 14, 5, tzinfo=UTC))
        self.assertEqual(self.published(redis), ["2026-11-11"])

    def test_skips_weekends_and_holidays(self) -> None:
        for now in (
            datetime(2026, 11, 14, 14, 5, tzinfo=UTC),
            datetime(2026, 11, 15, 14, 5, tzinfo=UTC),
            datetime(2026, 11, 26, 14, 5, tzinfo=UTC),
            datetime(2026, 12, 25, 14, 5, tzinfo=UTC),
        ):
            with self.subTest(now=now):
                redis = FakeRedis()
                self.assertEqual(self.scheduler(redis).enqueue_due_session(now), 0)

    def test_early_close_sessions_keep_the_nine_o_clock_check(self) -> None:
        redis = FakeRedis()
        self.assertEqual(
            self.scheduler(redis).enqueue_due_session(
                datetime(2026, 11, 27, 14, 0, tzinfo=UTC)
            ),
            1,
        )
        self.assertEqual(self.published(redis), ["2026-11-27"])

    def test_uses_eastern_time_across_daylight_saving(self) -> None:
        redis = FakeRedis()
        scheduler = self.scheduler(redis)
        self.assertEqual(
            scheduler.enqueue_due_session(datetime(2026, 7, 1, 12, 59, tzinfo=UTC)), 0
        )
        self.assertEqual(
            scheduler.enqueue_due_session(datetime(2026, 7, 1, 13, 0, tzinfo=UTC)), 1
        )

    def test_first_sessions_after_dst_changes_fire_at_nine_eastern(self) -> None:
        cases = (
            ("2026-03-09", datetime(2026, 3, 9, 13, 0, tzinfo=UTC)),
            ("2026-11-02", datetime(2026, 11, 2, 14, 0, tzinfo=UTC)),
        )
        for session_date, nine_eastern in cases:
            with self.subTest(session_date=session_date):
                redis = FakeRedis()
                scheduler = self.scheduler(redis)
                self.assertEqual(
                    scheduler.enqueue_due_session(nine_eastern - timedelta(seconds=1)),
                    0,
                )
                self.assertEqual(scheduler.enqueue_due_session(nine_eastern), 1)
                self.assertEqual(self.published(redis), [session_date])
        redis = FakeRedis()
        self.assertEqual(
            self.scheduler(redis).enqueue_due_session(
                datetime(2026, 11, 2, 13, 0, tzinfo=UTC)
            ),
            0,
        )
        self.assertEqual(
            self.scheduler(redis).enqueue_due_session(
                datetime(2026, 3, 6, 14, 0, tzinfo=UTC)
            ),
            1,
        )

    def test_failed_publish_does_not_suppress_retry(self) -> None:
        redis = FakeRedis(fail_xadd=True)
        scheduler = self.scheduler(redis)
        with self.assertRaises(ConnectionError):
            scheduler.enqueue_due_session(PRE_OPEN)
        self.assertEqual(redis.keys, {})
        redis.fail_xadd = False
        self.assertEqual(scheduler.enqueue_due_session(PRE_OPEN), 1)

    def test_publish_script_writes_stream_before_marker(self) -> None:
        redis = FakeRedis()
        self.scheduler(redis).enqueue_due_session(PRE_OPEN)
        script = redis.last_script
        self.assertIn("'EXISTS', KEYS[2]", script)
        self.assertLess(script.index("'XADD'"), script.index("'SET'"))

    def test_backpressure_defers_publish(self) -> None:
        redis = FakeRedis(length=10_000)
        with self.assertLogs("app.pre_open_check", level="WARNING"):
            self.assertEqual(self.scheduler(redis).enqueue_due_session(PRE_OPEN), 0)
        self.assertEqual(redis.items, [])
        self.assertEqual(redis.keys, {})

    def test_requires_the_platform_account(self) -> None:
        with self.assertRaises(ValueError):
            PreOpenCheckScheduler(
                queue_client=FakeRedis(),
                calendar=MarketCalendar(),
                platform_account_id="",
            )

    def test_job_identity_is_deterministic(self) -> None:
        first = build_pre_open_check_job(
            platform_account_id="acct", session_date=date(2026, 11, 10)
        )
        second = build_pre_open_check_job(
            platform_account_id="other", session_date=date(2026, 11, 10)
        )
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertEqual(first["request_key"], "pre-open:2026-11-10")
        self.assertEqual(
            parse_worker_job(json.dumps(first)).queue_name, "stakes:pre_open_check"
        )


if __name__ == "__main__":
    unittest.main()
