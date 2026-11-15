import unittest
from datetime import date, datetime, time

from app.market_calendar import MARKET_TIMEZONE
from app.plan_outcomes import (
    PlanOutcomeHandler,
    StoredPlanEvent,
    event_session,
    plan_levels,
)
from stakes_market_signals.setups import (
    PRE_OPEN_BELOW_INVALIDATION,
    PRE_OPEN_ENTERED_ENTRY_ZONE,
    PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE,
    PRE_OPEN_PLAN_EXPIRED,
    PRE_OPEN_REASON_CODES,
)
from tests.test_plan_outcomes import (
    CREATED,
    HISTORY,
    NOW,
    QUIET,
    envelope,
    plan,
    repository,
    stored,
    weekdays,
)

SESSION = weekdays(HISTORY + 1)[-1]
NEXT_SESSION = weekdays(HISTORY + 2)[-1]
STOP_BAR = (100.0, 102.0, 96.0, 97.0)


def pre_open_at(session: str) -> str:
    local = datetime.combine(date.fromisoformat(session), time(9, 0), MARKET_TIMEZONE)
    return local.isoformat()


class PreOpenEventSessionTests(unittest.TestCase):
    def test_pre_open_events_belong_to_their_own_trading_day(self) -> None:
        for code in sorted(PRE_OPEN_REASON_CODES):
            with self.subTest(code=code):
                self.assertEqual(
                    event_session("2026-11-10T14:00:00Z", code), "2026-11-10"
                )

    def test_other_pre_open_hour_events_keep_the_previous_session(self) -> None:
        for code in (None, "PLAN_CREATED", "PRICE_ENTERED_ENTRY_ZONE"):
            with self.subTest(code=code):
                self.assertEqual(
                    event_session("2026-11-10T13:00:00Z", code), "2026-11-09"
                )
                self.assertEqual(
                    event_session("2026-11-10T14:00:00Z", code), "2026-11-09"
                )

    def test_pre_open_code_on_a_closed_day_falls_back(self) -> None:
        self.assertEqual(
            event_session("2026-11-14T14:00:00Z", PRE_OPEN_ENTERED_ENTRY_ZONE),
            "2026-11-13",
        )
        self.assertEqual(
            event_session("2026-11-26T14:00:00Z", PRE_OPEN_PLAN_EXPIRED),
            "2026-11-25",
        )

    def test_regular_hours_are_unchanged_for_pre_open_codes(self) -> None:
        self.assertEqual(
            event_session("2026-11-10T15:00:00Z", PRE_OPEN_ENTERED_ENTRY_ZONE),
            "2026-11-10",
        )
        self.assertEqual(
            event_session("2026-11-11T03:00:00Z", PRE_OPEN_ENTERED_ENTRY_ZONE),
            "2026-11-10",
        )

    def test_plan_levels_place_pre_open_transitions_on_their_session(self) -> None:
        _, transitions = plan_levels(
            plan(
                initial_state="WAITING",
                events=(
                    StoredPlanEvent(
                        "WAITING",
                        "ARMED",
                        PRE_OPEN_ENTERED_ENTRY_ZONE,
                        pre_open_at(SESSION),
                    ),
                ),
            )
        )
        self.assertEqual([item.session_date for item in transitions], [SESSION])


class PreOpenOutcomeTests(unittest.TestCase):
    def run_outcome(
        self,
        to_state: str,
        code: str,
        *bars,
        observed_at: str | None = None,
        **overrides,
    ):
        repo = repository(
            plan(
                initial_state="WAITING",
                events=(
                    StoredPlanEvent(
                        "WAITING", to_state, code, observed_at or pre_open_at(SESSION)
                    ),
                ),
                **overrides,
            ),
            AAA=stored(*bars),
        )
        PlanOutcomeHandler(repository=repo, now=lambda: NOW)(envelope())
        record = repo.outcomes.get("tp-1")
        return record.outcome if record is not None else None

    def test_pre_open_armed_is_stopped_by_its_own_session_bar(self) -> None:
        outcome = self.run_outcome("ARMED", PRE_OPEN_ENTERED_ENTRY_ZONE, STOP_BAR)

        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.outcome, "stopped")
        self.assertEqual(outcome.exit_reason, "STOP_TOUCHED")
        self.assertEqual(outcome.entry_session, SESSION)
        self.assertEqual(outcome.closed_session, SESSION)
        self.assertEqual(outcome.sessions_held, 1)
        self.assertEqual(outcome.entry_price, 101.0)
        self.assertEqual(outcome.exit_price, 97.0)

    def test_pre_open_armed_counts_its_session_toward_holding(self) -> None:
        outcome = self.run_outcome(
            "ARMED", PRE_OPEN_ENTERED_ENTRY_ZONE, QUIET, STOP_BAR
        )

        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.outcome, "stopped")
        self.assertEqual(outcome.entry_session, SESSION)
        self.assertNotEqual(outcome.entry_session, CREATED)
        self.assertEqual(outcome.closed_session, NEXT_SESSION)
        self.assertEqual(outcome.sessions_held, 2)

    def test_pre_open_armed_hits_its_target_on_its_own_session(self) -> None:
        outcome = self.run_outcome(
            "ARMED",
            PRE_OPEN_ENTERED_ENTRY_ZONE,
            (101.0, 106.0, 100.5, 105.5),
            targets=(105.0,),
        )

        self.assertIsNotNone(outcome)
        self.assertEqual(outcome.outcome, "t1_hit")
        self.assertEqual(outcome.exit_reason, "T1_TOUCHED")
        self.assertEqual(outcome.closed_session, SESSION)
        self.assertEqual(outcome.sessions_held, 1)
        self.assertEqual(outcome.exit_price, 105.0)
        self.assertAlmostEqual(outcome.mfe_pct, round((105 - 101) / 101 * 100, 4))
        self.assertAlmostEqual(outcome.mae_pct, round((101 - 100.5) / 101 * 100, 4))

    def test_close_based_entry_still_ignores_its_entry_bar(self) -> None:
        close_entry = f"{SESSION}T21:15:00Z"
        open_on_entry_bar = self.run_outcome(
            "ARMED", "PRICE_ENTERED_ENTRY_ZONE", STOP_BAR, observed_at=close_entry
        )
        self.assertIsNone(open_on_entry_bar)

        stopped_next = self.run_outcome(
            "ARMED",
            "PRICE_ENTERED_ENTRY_ZONE",
            STOP_BAR,
            STOP_BAR,
            observed_at=close_entry,
        )
        self.assertIsNotNone(stopped_next)
        self.assertEqual(stopped_next.entry_session, SESSION)
        self.assertEqual(stopped_next.closed_session, NEXT_SESSION)
        self.assertEqual(stopped_next.sessions_held, 1)

    def test_pre_open_closures_close_on_their_own_session(self) -> None:
        for to_state, code in (
            ("GAPPED_ABANDON", PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE),
            ("INVALIDATED", PRE_OPEN_BELOW_INVALIDATION),
        ):
            with self.subTest(to_state=to_state):
                outcome = self.run_outcome(to_state, code, QUIET, QUIET)
                self.assertIsNotNone(outcome)
                self.assertEqual(outcome.closed_session, SESSION)
                self.assertIsNone(outcome.entry_session)
                self.assertEqual(outcome.exit_reason, code)


if __name__ == "__main__":
    unittest.main()
