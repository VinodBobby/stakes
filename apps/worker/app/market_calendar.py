"""US equity market sessions for scheduling daily market-data work."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from time import monotonic
from typing import Literal, Protocol

from stakes_market_signals.sessions import EARLY_CLOSE as EARLY_CLOSE
from stakes_market_signals.sessions import MARKET_TIMEZONE as MARKET_TIMEZONE
from stakes_market_signals.sessions import REGULAR_CLOSE as REGULAR_CLOSE
from stakes_market_signals.sessions import REGULAR_OPEN as REGULAR_OPEN
from stakes_market_signals.sessions import (
    us_equity_early_close_dates as us_equity_early_close_dates,
)
from stakes_market_signals.sessions import us_equity_holidays as us_equity_holidays
from stakes_market_signals.sessions import (
    us_equity_trading_dates as us_equity_trading_dates,
)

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
