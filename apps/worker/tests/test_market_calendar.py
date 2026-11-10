import unittest
from datetime import UTC, date, datetime, timedelta

from app.alpaca import parse_alpaca_calendar
from app.market_calendar import (
    MarketCalendar,
    static_sessions_between,
    us_equity_trading_dates,
)


class FakeCalendarGateway:
    def __init__(self, sessions=None, error: Exception | None = None) -> None:
        self.sessions = sessions or []
        self.error = error
        self.calls = 0

    def fetch_sessions(self, start: date, end: date):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return [s for s in self.sessions if start <= s.session_date <= end]


class StaticRulesTests(unittest.TestCase):
    def test_thanksgiving_2026_is_closed_and_next_day_closes_early(self) -> None:
        sessions = {
            session.session_date: session
            for session in static_sessions_between(
                date(2026, 11, 23), date(2026, 11, 30)
            )
        }

        self.assertNotIn(date(2026, 11, 26), sessions)
        self.assertTrue(sessions[date(2026, 11, 27)].early_close)
        self.assertEqual(
            sessions[date(2026, 11, 27)].close_at,
            datetime(2026, 11, 27, 18, 0, tzinfo=UTC),
        )
        self.assertFalse(sessions[date(2026, 11, 25)].early_close)
        self.assertEqual(
            sessions[date(2026, 11, 25)].close_at,
            datetime(2026, 11, 25, 21, 0, tzinfo=UTC),
        )
        self.assertTrue(
            all(session.source == "static_rules" for session in sessions.values())
        )

    def test_christmas_eve_2026_closes_early_and_july_third_2026_is_closed(
        self,
    ) -> None:
        december = {
            s.session_date: s
            for s in static_sessions_between(date(2026, 12, 21), date(2026, 12, 31))
        }
        self.assertTrue(december[date(2026, 12, 24)].early_close)
        self.assertNotIn(date(2026, 12, 25), december)
        self.assertNotIn(
            date(2026, 7, 3),
            us_equity_trading_dates(date(2026, 7, 1), date(2026, 7, 6)),
        )

    def test_saturday_new_years_day_is_not_observed_on_friday(self) -> None:
        trading_dates = us_equity_trading_dates(date(2027, 12, 29), date(2028, 1, 4))

        self.assertIn(date(2027, 12, 31), trading_dates)
        self.assertIn(date(2028, 1, 3), trading_dates)
        self.assertIn(
            date(2021, 12, 31),
            us_equity_trading_dates(date(2021, 12, 30), date(2022, 1, 3)),
        )

    def test_sunday_new_years_day_is_observed_on_monday(self) -> None:
        self.assertNotIn(
            date(2023, 1, 2),
            us_equity_trading_dates(date(2022, 12, 30), date(2023, 1, 3)),
        )

    def test_summer_close_uses_daylight_time(self) -> None:
        session = static_sessions_between(date(2026, 8, 3), date(2026, 8, 3))[0]
        self.assertEqual(session.close_at, datetime(2026, 8, 3, 20, 0, tzinfo=UTC))


class MarketCalendarTests(unittest.TestCase):
    def test_latest_completed_session_waits_for_close_plus_delay(self) -> None:
        calendar = MarketCalendar()
        before = datetime(2026, 11, 10, 21, 20, tzinfo=UTC)
        after = datetime(2026, 11, 10, 21, 30, tzinfo=UTC)

        self.assertEqual(
            calendar.latest_completed_session(before).session_date,
            date(2026, 11, 9),
        )
        self.assertEqual(
            calendar.latest_completed_session(after).session_date,
            date(2026, 11, 10),
        )

    def test_weekend_resolves_to_friday(self) -> None:
        calendar = MarketCalendar()
        saturday = datetime(2026, 11, 14, 15, 0, tzinfo=UTC)
        self.assertEqual(
            calendar.latest_completed_session(saturday).session_date,
            date(2026, 11, 13),
        )

    def test_provider_sessions_are_cached(self) -> None:
        sessions = static_sessions_between(date(2026, 11, 1), date(2026, 11, 20))
        gateway = FakeCalendarGateway(sessions)
        now = [0.0]
        calendar = MarketCalendar(gateway, clock=lambda: now[0])

        calendar.sessions_between(date(2026, 11, 1), date(2026, 11, 20))
        now[0] = 10.0
        calendar.sessions_between(date(2026, 11, 1), date(2026, 11, 20))
        self.assertEqual(gateway.calls, 1)
        now[0] = 4000.0
        calendar.sessions_between(date(2026, 11, 1), date(2026, 11, 20))
        self.assertEqual(gateway.calls, 2)

    def test_provider_failure_falls_back_to_static_rules(self) -> None:
        calendar = MarketCalendar(FakeCalendarGateway(error=ValueError("down")))
        sessions = calendar.sessions_between(date(2026, 11, 2), date(2026, 11, 6))
        self.assertEqual(len(sessions), 5)
        self.assertTrue(all(s.source == "static_rules" for s in sessions))

    def test_naive_datetime_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MarketCalendar().latest_completed_session(datetime(2026, 11, 10, 12))

    def test_inverted_range_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            MarketCalendar().sessions_between(
                date(2026, 11, 10), date(2026, 11, 10) - timedelta(days=1)
            )


class AlpacaCalendarParsingTests(unittest.TestCase):
    def test_parses_early_close_from_provider_payload(self) -> None:
        sessions = parse_alpaca_calendar(
            [
                {"date": "2026-11-25", "open": "09:30", "close": "16:00"},
                {"date": "2026-11-27", "open": "09:30", "close": "13:00"},
            ]
        )

        self.assertFalse(sessions[0].early_close)
        self.assertTrue(sessions[1].early_close)
        self.assertEqual(sessions[1].source, "provider")
        self.assertEqual(
            sessions[1].close_at, datetime(2026, 11, 27, 18, 0, tzinfo=UTC)
        )

    def test_rejects_malformed_provider_payload(self) -> None:
        for payload in (
            {"date": "x"},
            [{"date": "2026-11-25"}],
            ["bad"],
            [{"date": "2026-11-25", "open": "16:00", "close": "09:30"}],
        ):
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(
                    ValueError, "ALPACA_CALENDAR_RESPONSE_INVALID"
                ):
                    parse_alpaca_calendar(payload)


if __name__ == "__main__":
    unittest.main()
