"""US equity market sessions for scheduling daily market-data work."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

MARKET_TIMEZONE = ZoneInfo("America/New_York")
REGULAR_OPEN = time(9, 30)
REGULAR_CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)
DEFAULT_POST_CLOSE_DELAY = timedelta(minutes=30)

SessionSource = Literal["provider", "static_rules"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MarketSession:
    session_date: date
    open_at: datetime
    close_at: datetime
    early_close: bool
    source: SessionSource


class MarketCalendarGateway(Protocol):
    def fetch_sessions(self, start: date, end: date) -> list[MarketSession]: ...


class MarketCalendar:
    """Resolve trading sessions, preferring the provider calendar.

    The static fallback knows NYSE full-day holidays and the standard 13:00
    early closes. Sessions it produces are labeled ``static_rules``.
    """

    def __init__(
        self,
        gateway: MarketCalendarGateway | None = None,
        *,
        cache_ttl_seconds: float = 3600,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.gateway = gateway
        self.cache_ttl_seconds = cache_ttl_seconds
        self.clock = clock
        self._cache: dict[tuple[date, date], tuple[float, list[MarketSession]]] = {}

    def sessions_between(self, start: date, end: date) -> list[MarketSession]:
        if end < start:
            raise ValueError("MARKET_CALENDAR_RANGE_INVALID")
        if self.gateway is None:
            return static_sessions_between(start, end)
        cached = self._cache.get((start, end))
        if cached is not None and self.clock() - cached[0] < self.cache_ttl_seconds:
            return list(cached[1])
        try:
            sessions = sorted(
                self.gateway.fetch_sessions(start, end),
                key=lambda session: session.session_date,
            )
        except Exception:
            logger.warning(
                "market calendar provider failed; using static rules",
                exc_info=True,
            )
            return static_sessions_between(start, end)
        if len(self._cache) >= 8:
            self._cache.clear()
        self._cache[(start, end)] = (self.clock(), sessions)
        return list(sessions)

    def latest_completed_session(
        self,
        now: datetime,
        *,
        delay: timedelta = DEFAULT_POST_CLOSE_DELAY,
    ) -> MarketSession | None:
        """Latest session whose close plus ``delay`` is at or before ``now``."""

        current = _aware(now)
        local_today = current.astimezone(MARKET_TIMEZONE).date()
        sessions = self.sessions_between(local_today - timedelta(days=14), local_today)
        completed = [
            session for session in sessions if session.close_at + delay <= current
        ]
        return completed[-1] if completed else None


def static_sessions_between(start: date, end: date) -> list[MarketSession]:
    early_closes = us_equity_early_close_dates(start, end)
    return [
        _session(
            session_date,
            close=EARLY_CLOSE if session_date in early_closes else REGULAR_CLOSE,
            source="static_rules",
        )
        for session_date in sorted(us_equity_trading_dates(start, end))
    ]


def session_from_local_times(
    session_date: date,
    *,
    open_time: time,
    close_time: time,
    source: SessionSource,
) -> MarketSession:
    return MarketSession(
        session_date=session_date,
        open_at=datetime.combine(session_date, open_time, MARKET_TIMEZONE).astimezone(
            UTC
        ),
        close_at=datetime.combine(session_date, close_time, MARKET_TIMEZONE).astimezone(
            UTC
        ),
        early_close=close_time < REGULAR_CLOSE,
        source=source,
    )


def us_equity_trading_dates(start: date, end: date) -> set[date]:
    holidays = us_equity_holidays(start.year - 1, end.year + 1)
    return {
        start + timedelta(days=offset)
        for offset in range((end - start).days + 1)
        if (start + timedelta(days=offset)).weekday() < 5
        and (start + timedelta(days=offset)) not in holidays
    }


def us_equity_holidays(first_year: int, last_year: int) -> set[date]:
    holidays: set[date] = set()
    for year in range(first_year, last_year + 1):
        new_years_day = date(year, 1, 1)
        # NYSE does not move a Saturday New Year's Day to the prior Friday.
        if new_years_day.weekday() != 5:
            holidays.add(_observed(new_years_day))
        for month, day in ((7, 4), (12, 25)):
            holidays.add(_observed(date(year, month, day)))
        if year >= 2022:
            holidays.add(_observed(date(year, 6, 19)))
        holidays.update(
            {
                _nth_weekday(year, 1, 0, 3),
                _nth_weekday(year, 2, 0, 3),
                _last_weekday(year, 5, 0),
                _nth_weekday(year, 9, 0, 1),
                _nth_weekday(year, 11, 3, 4),
                _easter_sunday(year) - timedelta(days=2),
            }
        )
    return holidays


def us_equity_early_close_dates(start: date, end: date) -> set[date]:
    trading_dates = us_equity_trading_dates(
        date(start.year, 1, 1),
        date(end.year, 12, 31),
    )
    candidates: set[date] = set()
    for year in range(start.year, end.year + 1):
        candidates.add(_nth_weekday(year, 11, 3, 4) + timedelta(days=1))
        candidates.add(date(year, 7, 3))
        candidates.add(date(year, 12, 24))
    return {
        candidate
        for candidate in candidates
        if candidate in trading_dates and start <= candidate <= end
    }


def _session(
    session_date: date,
    *,
    close: time,
    source: SessionSource,
) -> MarketSession:
    return session_from_local_times(
        session_date,
        open_time=REGULAR_OPEN,
        close_time=close,
        source=source,
    )


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("MARKET_CALENDAR_NAIVE_DATETIME")
    return value.astimezone(UTC)


def _observed(holiday: date) -> date:
    if holiday.weekday() == 5:
        return holiday - timedelta(days=1)
    if holiday.weekday() == 6:
        return holiday + timedelta(days=1)
    return holiday


def _nth_weekday(year: int, month: int, weekday: int, ordinal: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (ordinal - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    first_of_next_month = date(year + (month == 12), month % 12 + 1, 1)
    last = first_of_next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter_sunday(year: int) -> date:
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    easter_weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * easter_weekday_offset) // 451
    month = (h + easter_weekday_offset - 7 * m + 114) // 31
    day = (h + easter_weekday_offset - 7 * m + 114) % 31 + 1
    return date(year, month, day)
