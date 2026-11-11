from __future__ import annotations

import json
import logging
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from app.consumer import default_job_handlers
from app.jobs import (
    JOB_QUEUE_CLASSES,
    WorkerJobEnvelope,
    WorkerJobPayloadError,
    WorkerQueueClass,
    parse_worker_job,
)
from app.plan_outcomes import (
    MARKET_DATA_INCOMPLETE,
    MARKET_DATA_UNAVAILABLE,
    MemoryPlanOutcomeRepository,
    PlanOutcomeHandler,
    PlanOutcomePayloadError,
    StoredPlanEvent,
    SymbolBars,
    TrackedPlan,
    calibration_id,
    event_session,
    plan_levels,
    session_close_at,
)
from stakes_market_signals import DailyBar

ACCOUNT = "platform-account-id"
OTHER_ACCOUNT = "other-account-id"
NOW = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)
START = date(2026, 9, 14)
HISTORY = 30


def weekdays(count: int, start: date = START) -> list[str]:
    days: list[str] = []
    current = start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current.isoformat())
        current += timedelta(days=1)
    return days


CREATED = weekdays(HISTORY)[-1]
QUIET = (100.0, 101.0, 99.5, 100.5)


def bars(*ohlc: tuple[float, float, float, float]) -> tuple[DailyBar, ...]:
    days = weekdays(HISTORY + len(ohlc))
    values = [(100.0, 101.0, 99.0, 100.0)] * HISTORY + list(ohlc)
    return tuple(
        DailyBar(day, *row, 1_000_000) for day, row in zip(days, values, strict=True)
    )


def plan(
    plan_id: str = "tp-1",
    *,
    account: str = ACCOUNT,
    symbol: str = "AAA",
    initial_state: str = "ARMED",
    events: tuple[StoredPlanEvent, ...] = (),
    **overrides: object,
) -> TrackedPlan:
    created_at = f"{CREATED}T21:30:00Z"
    values: dict[str, object] = {
        "id": plan_id,
        "platform_account_id": account,
        "symbol": symbol,
        "setup_type": "pullback_trend",
        "trigger_session": CREATED,
        "trigger_close": 100.0,
        "entry_low": 100.0,
        "entry_high": 101.0,
        "invalidation_price": 97.0,
        "targets": (105.0, 110.0),
        "valid_until": weekdays(HISTORY + 10)[-1],
        "parameters_version": 1,
        "created_at": created_at,
        "events": (
            StoredPlanEvent(None, initial_state, "PLAN_CREATED", created_at),
            *events,
        ),
    }
    values.update(overrides)
    return TrackedPlan(**values)  # type: ignore[arg-type]


def envelope(account: str = ACCOUNT, **payload: object) -> WorkerJobEnvelope:
    return WorkerJobEnvelope(
        job_id="job-po-1",
        job_name="plan_outcomes",
        queue_name="stakes:plan_outcomes",
        platform_account_id=account,
        requested_by_user_id="user-id",
        trace_id="trace-id",
        request_key=f"{account}:po-1:plan_outcomes",
        payload=dict(payload),
    )


def repository(*plans: TrackedPlan, **symbol_bars: SymbolBars):
    return MemoryPlanOutcomeRepository(plans=list(plans), bars=dict(symbol_bars))


def stored(*ohlc: tuple[float, float, float, float], status: str = "fresh"):
    return SymbolBars(snapshot_hash="snap-1", data_status=status, bars=bars(*ohlc))


class PlanOutcomeHandlerTests(unittest.TestCase):
    def handler(self, repo: MemoryPlanOutcomeRepository) -> PlanOutcomeHandler:
        return PlanOutcomeHandler(repository=repo, now=lambda: NOW)

    def test_closed_plans_produce_outcome_rows_and_live_calibration(self) -> None:
        repo = repository(
            plan("tp-stop"),
            plan(
                "tp-expired",
                initial_state="WAITING",
                entry_low=98.0,
                entry_high=98.5,
                invalidation_price=96.0,
                valid_until=weekdays(HISTORY + 2)[-1],
            ),
            AAA=stored(QUIET, (100.0, 106.0, 96.0, 97.5), QUIET, QUIET),
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(result["outcomes_written"], 2)
        self.assertEqual(result["outcome_counts"], {"expired": 1, "stopped": 1})
        self.assertEqual(result["ambiguous_bars"], 1)
        stopped = repo.outcomes["tp-stop"]
        self.assertEqual(stopped.outcome.outcome, "stopped")
        self.assertTrue(stopped.outcome.ambiguous_bar)
        self.assertEqual(stopped.bars_snapshot_hash, "snap-1")
        self.assertEqual(stopped.outcome.regime_at_entry, "not_configured")
        self.assertEqual(stopped.closed_at, session_close_at(weekdays(HISTORY + 2)[-1]))
        expired = repo.outcomes["tp-expired"].outcome
        self.assertEqual(expired.outcome, "expired")
        self.assertIsNone(expired.entry_session)
        (row,) = repo.calibration.values()
        self.assertEqual(row["source"], "live")
        self.assertEqual(row["platform_account_id"], ACCOUNT)
        self.assertEqual(row["n"], 2)
        self.assertEqual(row["entered_n"], 1)
        self.assertEqual(row["stop_rate"], 1.0)  # 1 of 1 entered
        self.assertEqual(row["expired_unfilled_rate"], 0.5)  # 1 of 2 total
        self.assertEqual(row["regime_at_entry"], "not_configured")
        self.assertEqual(row["window_days"], 365)
        self.assertEqual(row["window_end"], "2026-11-10")

    def test_reruns_are_idempotent(self) -> None:
        repo = repository(plan(), AAA=stored((100.0, 102.0, 96.0, 97.0)))
        handler = self.handler(repo)

        first = handler(envelope())
        outcome = repo.outcomes["tp-1"]
        calibration = dict(repo.calibration)
        second = handler(envelope())

        self.assertEqual(first["outcomes_written"], 1)
        self.assertEqual(second["plans_evaluated"], 0)
        self.assertEqual(second["outcomes_written"], 0)
        self.assertEqual(repo.outcomes["tp-1"], outcome)
        self.assertEqual(
            {key: row["n"] for key, row in repo.calibration.items()},
            {key: row["n"] for key, row in calibration.items()},
        )
        self.assertEqual(repo.write_outcomes(ACCOUNT, [outcome]), 0)

    def test_open_plans_stay_open(self) -> None:
        repo = repository(plan(), AAA=stored(QUIET, QUIET))

        result = self.handler(repo)(envelope())

        self.assertEqual(result["plans_open"], 1)
        self.assertEqual(repo.outcomes, {})
        self.assertEqual(repo.calibration, {})

    def test_missing_bars_skip_unless_a_recorded_event_closes_the_plan(self) -> None:
        later = weekdays(HISTORY + 12)[-1]
        repo = repository(
            plan("tp-armed"),
            plan(
                "tp-recorded",
                initial_state="WAITING",
                events=(
                    StoredPlanEvent(
                        "WAITING", "EXPIRED", "PLAN_EXPIRED", f"{later}T21:15:00Z"
                    ),
                ),
            ),
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(result["plans_skipped"], {"tp-armed": MARKET_DATA_UNAVAILABLE})
        recorded = repo.outcomes["tp-recorded"]
        self.assertEqual(recorded.outcome.outcome, "expired")
        self.assertEqual(recorded.closed_at, f"{later}T21:15:00Z")
        self.assertIsNone(recorded.bars_snapshot_hash)

    def test_incomplete_snapshots_are_not_scored(self) -> None:
        repo = repository(
            plan(), AAA=stored((100.0, 102.0, 96.0, 97.0), status="incomplete")
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(result["plans_skipped"], {"tp-1": MARKET_DATA_INCOMPLETE})
        self.assertEqual(repo.outcomes, {})

    def test_regime_is_read_for_the_entry_session_when_available(self) -> None:
        repo = repository(plan(), AAA=stored((101.0, 111.0, 100.0, 110.0)))
        repo.regimes[CREATED] = "risk_on"

        self.handler(repo)(envelope())

        outcome = repo.outcomes["tp-1"].outcome
        self.assertEqual(outcome.outcome, "t2_hit")
        self.assertEqual(outcome.regime_at_entry, "risk_on")
        (row,) = repo.calibration.values()
        self.assertEqual(row["regime_at_entry"], "risk_on")

    def test_session_date_caps_the_bars_read(self) -> None:
        repo = repository(plan(), AAA=stored(QUIET, (100.0, 102.0, 96.0, 97.0)))

        result = self.handler(repo)(envelope(session_date=weekdays(HISTORY + 1)[-1]))

        self.assertEqual(result["plans_open"], 1)
        self.assertEqual(result["as_of_session"], weekdays(HISTORY + 1)[-1])

    def test_only_the_envelope_account_is_scored(self) -> None:
        repo = repository(
            plan("tp-other", account=OTHER_ACCOUNT),
            AAA=stored((100.0, 102.0, 96.0, 97.0)),
        )
        repo.calibration["keep"] = {
            "source": "live",
            "platform_account_id": OTHER_ACCOUNT,
            "n": 60,
        }

        result = self.handler(repo)(envelope())

        self.assertEqual(result["plans_evaluated"], 0)
        self.assertEqual(repo.outcomes, {})
        self.assertIn("keep", repo.calibration)

    def test_stale_live_groups_are_replaced(self) -> None:
        repo = repository(plan(), AAA=stored((100.0, 102.0, 96.0, 97.0)))
        repo.calibration["stale"] = {
            "source": "live",
            "platform_account_id": ACCOUNT,
            "n": 99,
        }

        self.handler(repo)(envelope())

        self.assertNotIn("stale", repo.calibration)
        self.assertIn(
            calibration_id("live", ACCOUNT, "pullback_trend", "not_configured", 1),
            repo.calibration,
        )

    def test_unknown_parameters_version_is_reported_not_guessed(self) -> None:
        repo = repository(
            plan(parameters_version=7), AAA=stored((100.0, 102.0, 96.0, 97.0))
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(
            result["plans_skipped"], {"tp-1": "PARAMETERS_VERSION_UNKNOWN"}
        )

    def test_split_adjustment_skips_plan(self) -> None:
        # 2:1 split: trigger_close 100, but current snapshot shows 50 on trigger day
        # Need to override the trigger bar's close, but stored() wraps bars() which
        # sets bar[29] to 100. We need the actual trigger bar to be 50.
        days = weekdays(HISTORY + 3)
        history = [(100.0, 101.0, 99.0, 100.0)] * (HISTORY - 1)
        trigger_bar = (50.0, 51.0, 48.0, 50.0)  # Split-adjusted trigger bar
        post_trigger = [QUIET, QUIET, QUIET]
        all_ohlc = history + [trigger_bar] + post_trigger
        all_bars = tuple(
            DailyBar(day, *row, 1_000_000)
            for day, row in zip(days, all_ohlc, strict=True)
        )
        repo = repository(
            plan(trigger_close=100.0),
            AAA=SymbolBars(snapshot_hash="snap-1", data_status="fresh", bars=all_bars),
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(
            result["plans_skipped"], {"tp-1": "PRICE_ADJUSTMENT_CHANGED"}
        )

    def test_dividend_adjustment_skips_plan(self) -> None:
        # 0.3% dividend: trigger_close 100, but current snapshot shows 99.7
        days = weekdays(HISTORY + 3)
        history = [(100.0, 101.0, 99.0, 100.0)] * (HISTORY - 1)
        trigger_bar = (99.7, 100.5, 99.0, 99.7)  # Dividend-adjusted trigger bar
        post_trigger = [QUIET, QUIET, QUIET]
        all_ohlc = history + [trigger_bar] + post_trigger
        all_bars = tuple(
            DailyBar(day, *row, 1_000_000)
            for day, row in zip(days, all_ohlc, strict=True)
        )
        repo = repository(
            plan(trigger_close=100.0),
            AAA=SymbolBars(snapshot_hash="snap-1", data_status="fresh", bars=all_bars),
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(
            result["plans_skipped"], {"tp-1": "PRICE_ADJUSTMENT_CHANGED"}
        )

    def test_run_summary_counts_skipped_plans_by_reason(self) -> None:
        days = weekdays(HISTORY + 3)
        history = [(100.0, 101.0, 99.0, 100.0)] * (HISTORY - 1)
        trigger_bar = (50.0, 51.0, 48.0, 50.0)
        post_trigger = [QUIET, QUIET, QUIET]
        all_ohlc = history + [trigger_bar] + post_trigger
        all_bars = tuple(
            DailyBar(day, *row, 1_000_000)
            for day, row in zip(days, all_ohlc, strict=True)
        )
        repo = repository(
            plan(plan_id="tp-split", trigger_close=100.0),
            plan(plan_id="tp-basis", trigger_close=0.0),
            AAA=SymbolBars(snapshot_hash="snap-1", data_status="fresh", bars=all_bars),
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(
            result["plans_skipped_by_reason"],
            {"PRICE_ADJUSTMENT_CHANGED": 1, "PRICE_BASIS_MISSING": 1},
        )

    def test_missing_price_basis_skips_plan(self) -> None:
        repo = repository(
            plan(trigger_close=0.0), AAA=stored((100.0, 102.0, 96.0, 97.0))
        )

        result = self.handler(repo)(envelope())

        self.assertEqual(result["plans_skipped"], {"tp-1": "PRICE_BASIS_MISSING"})

    def test_invalid_session_date_is_rejected(self) -> None:
        with self.assertRaises(PlanOutcomePayloadError):
            self.handler(repository())(envelope(session_date="11/10/2026"))

    def test_handler_rejects_other_jobs(self) -> None:
        with self.assertRaises(PlanOutcomePayloadError):
            self.handler(repository())(
                replace(envelope(), job_name="data_ingestion")  # type: ignore[arg-type]
            )


class PlanLevelTests(unittest.TestCase):
    def test_levels_come_from_the_plan_and_its_creation_event(self) -> None:
        converted_at = f"{weekdays(HISTORY + 2)[-1]}T15:00:00Z"
        levels, transitions = plan_levels(
            plan(
                initial_state="WAITING",
                events=(
                    StoredPlanEvent("WAITING", "ARMED", "X", converted_at),
                    StoredPlanEvent("ARMED", "WAITING", "Y", converted_at),
                ),
            )
        )

        self.assertEqual(levels.initial_state, "WAITING")
        self.assertEqual(levels.created_session, CREATED)
        self.assertEqual(levels.targets, (105.0, 110.0))
        self.assertEqual([item.to_state for item in transitions], ["ARMED"])
        self.assertEqual(transitions[0].session_date, weekdays(HISTORY + 2)[-1])

    def test_intraday_creation_after_the_trigger_session_moves_the_entry(
        self,
    ) -> None:
        next_session = weekdays(HISTORY + 1)[-1]
        levels, _ = plan_levels(
            replace(plan(), created_at=f"{next_session}T15:00:00Z", events=())
        )

        self.assertEqual(levels.created_session, next_session)
        self.assertEqual(levels.initial_state, "WAITING")

    def test_event_sessions_follow_regular_hours(self) -> None:
        self.assertEqual(event_session("2026-11-10T21:30:00Z"), "2026-11-10")
        self.assertEqual(event_session("2026-11-10T15:00:00Z"), "2026-11-10")
        self.assertEqual(event_session("2026-11-10T12:00:00Z"), "2026-11-09")
        self.assertEqual(event_session("2026-11-08T15:00:00Z"), "2026-11-06")
        self.assertEqual(event_session("2026-11-26T15:00:00Z"), "2026-11-25")

    def test_session_close_honors_early_closes(self) -> None:
        self.assertEqual(session_close_at("2026-11-10"), "2026-11-10T21:00:00Z")
        self.assertEqual(session_close_at("2026-11-27"), "2026-11-27T18:00:00Z")


class PlanOutcomeJobContractTests(unittest.TestCase):
    def wire(self, payload: dict[str, object]) -> str:
        return json.dumps(
            {
                "schema_version": 1,
                "attempts": 0,
                "job_id": "job-po-1",
                "job_name": "plan_outcomes",
                "platform_account_id": ACCOUNT,
                "requested_by_user_id": "user-id",
                "trace_id": "trace-id",
                "request_key": f"{ACCOUNT}:po-1:plan_outcomes",
                "payload": payload,
            }
        )

    def test_plan_outcomes_envelope_parses_on_the_compute_queue(self) -> None:
        parsed = parse_worker_job(self.wire({"session_date": "2026-11-10"}))

        self.assertEqual(parsed.job_name, "plan_outcomes")
        self.assertEqual(parsed.queue_name, "stakes:plan_outcomes")
        self.assertEqual(parsed.payload, {"session_date": "2026-11-10"})
        self.assertEqual(JOB_QUEUE_CLASSES["plan_outcomes"], WorkerQueueClass.COMPUTE)
        self.assertEqual(parse_worker_job(self.wire({})).payload, {})

    def test_unknown_payload_fields_are_rejected(self) -> None:
        with self.assertRaises(WorkerJobPayloadError):
            parse_worker_job(self.wire({"symbol": "AAA"}))

    def test_injected_handler_is_registered(self) -> None:
        handler = PlanOutcomeHandler(repository=repository(), now=lambda: NOW)
        handlers = default_job_handlers(
            logging.getLogger("test"), plan_outcomes_handler=handler
        )

        self.assertIs(handlers["plan_outcomes"].handler, handler)
        self.assertNotIn("plan_outcomes", default_job_handlers(logging.getLogger("t")))


if __name__ == "__main__":
    unittest.main()
