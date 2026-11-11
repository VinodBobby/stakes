"""Pre-open check: re-evaluate ``WAITING`` and ``ARMED`` plans before the open.

At 09:00 ET on each session day the scheduler publishes one shared
``pre_open_check`` job. The handler reads the latest quote for every open plan
and applies :func:`stakes_market_signals.setups.pre_open_transition`. Each
transition updates the plan, appends a ``trade_plan_events`` row, writes a
``trade_plan.state_changed`` audit event, and records the plan notification
broadcast for ``ARMED``, ``GAPPED_ABANDON``, and ``INVALIDATED``, all in one
transaction guarded by the plan's current state. A rerun therefore neither
duplicates events nor notifies twice.

No function here places, stages, or modifies orders.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_market_signals.setups import (
    OPEN_PLAN_STATES,
    pre_open_transition,
    trade_plan_event,
)
from stakes_market_signals.trade_call import LatestQuote
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope, stream_queue_name
from app.market_calendar import MARKET_TIMEZONE, MarketCalendar, MarketSession
from app.market_data_ingestion import PUBLISH_ONCE_SCRIPT
from app.plan_notifications import (
    FanoutPublisher,
    PlanNotification,
    PlanNotificationStore,
    plan_transition_notification,
    publish_queued,
)

logger = logging.getLogger(__name__)

PRE_OPEN_CHECK_JOB_NAME = "pre_open_check"
PRE_OPEN_CHECK_QUEUE = "stakes:pre_open_check"
PRE_OPEN_CHECK_TIME = time(9, 0)
SCHEDULER_MARKER_TTL_SECONDS = 21 * 24 * 60 * 60
DEFAULT_MAX_QUOTE_AGE = timedelta(minutes=30)
TRANSITION_ACTION = "trade_plan.state_changed"

QUOTE_UNAVAILABLE = "QUOTE_UNAVAILABLE"
QUOTE_INVALID = "QUOTE_INVALID"
QUOTE_STALE = "QUOTE_STALE"
PRE_OPEN_WINDOW_CLOSED = "PRE_OPEN_WINDOW_CLOSED"
GAP_CHECK_INPUT = "gap_check_atr"


class PreOpenCheckError(ValueError):
    """Non-retryable pre-open check request failure."""

    error_code = "PRE_OPEN_CHECK_INVALID"
    failure_category = "malformed"
    retryable = False


@dataclass(frozen=True)
class OpenPlan:
    id: str
    platform_account_id: str
    symbol: str
    setup_type: str
    state: str
    entry_low: float
    entry_high: float
    invalidation_price: float
    valid_until: str


@dataclass(frozen=True)
class PlanTransition:
    plan: OpenPlan
    to_state: str
    reason_code: str
    observed_price: float | None
    observed_at: str
    session_date: str

    def event(self) -> dict[str, Any]:
        return trade_plan_event(
            plan_id=self.plan.id,
            platform_account_id=self.plan.platform_account_id,
            from_state=self.plan.state,
            to_state=self.to_state,
            reason_code=self.reason_code,
            observed_price=self.observed_price,
            observed_at=self.observed_at,
        )

    def audit(self) -> dict[str, Any]:
        event = self.event()
        return transition_audit_event(self, event["id"])

    def notification(self, correlation_id: str) -> PlanNotification | None:
        return plan_transition_notification(
            platform_account_id=self.plan.platform_account_id,
            plan_id=self.plan.id,
            event_id=self.event()["id"],
            to_state=self.to_state,
            symbol=self.plan.symbol,
            setup_type=self.plan.setup_type,
            correlation_id=correlation_id,
        )


class PreOpenRepository(Protocol):
    def open_plans(self) -> list[OpenPlan]: ...

    def atr_by_symbol(
        self, symbols: Sequence[str], session_date: str
    ) -> dict[str, float]: ...

    def apply(
        self,
        transitions: Sequence[PlanTransition],
        *,
        notifications: PlanNotificationStore,
        correlation_id: str,
    ) -> list[PlanTransition]:
        """Apply each transition atomically; return the ones this call applied."""
        ...


class LatestQuoteGateway(Protocol):
    def fetch_latest_quote(self, symbol: str) -> LatestQuote: ...


class PreOpenQueueClient(Protocol):
    def xlen(self, name: str) -> int: ...

    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> Any: ...


class MemoryPreOpenRepository:
    def __init__(
        self,
        plans: Sequence[OpenPlan] = (),
        *,
        atr: Mapping[tuple[str, str], float] | None = None,
    ) -> None:
        self.plans: dict[str, OpenPlan] = {plan.id: plan for plan in plans}
        self.atr = dict(atr or {})
        self.events: dict[str, dict[str, Any]] = {}
        self.audit_events: dict[str, dict[str, Any]] = {}

    def open_plans(self) -> list[OpenPlan]:
        return sorted(
            (plan for plan in self.plans.values() if plan.state in OPEN_PLAN_STATES),
            key=lambda plan: (plan.platform_account_id, plan.id),
        )

    def atr_by_symbol(
        self, symbols: Sequence[str], session_date: str
    ) -> dict[str, float]:
        return {
            symbol: self.atr[(symbol, session_date)]
            for symbol in symbols
            if (symbol, session_date) in self.atr
        }

    def apply(
        self,
        transitions: Sequence[PlanTransition],
        *,
        notifications: PlanNotificationStore,
        correlation_id: str,
    ) -> list[PlanTransition]:
        applied: list[PlanTransition] = []
        for transition in transitions:
            current = self.plans.get(transition.plan.id)
            if current is None or current.state != transition.plan.state:
                continue
            self.plans[current.id] = _with_state(current, transition.to_state)
            event = transition.event()
            self.events.setdefault(event["id"], event)
            audit = transition.audit()
            self.audit_events.setdefault(audit["audit_event_id"], audit)
            notification = transition.notification(correlation_id)
            if notification is not None:
                notifications.record(notification)
            applied.append(transition)
        return applied


class PostgresPreOpenRepository:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def open_plans(self) -> list[OpenPlan]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select
                      id, platform_account_id, symbol, setup_type, state,
                      entry_low, entry_high, invalidation_price, valid_until
                    from trade_plans
                    where state = any(%s)
                    order by platform_account_id, id
                    """,
                    (sorted(OPEN_PLAN_STATES),),
                )
                rows = cursor.fetchall()
        return [_plan_from_row(row) for row in rows]

    def atr_by_symbol(
        self, symbols: Sequence[str], session_date: str
    ) -> dict[str, float]:
        if not symbols:
            return {}
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct on (symbol) symbol, atr_14
                    from market_daily_features
                    where platform_account_id is null
                      and symbol = any(%s)
                      and session_date = %s
                      and data_status = 'fresh'
                      and atr_14 is not null
                    order by
                      symbol,
                      case feed when 'sip' then 0 when 'iex' then 1 else 2 end,
                      computed_at desc
                    """,
                    (sorted(set(symbols)), date.fromisoformat(session_date)),
                )
                return {str(row[0]): float(row[1]) for row in cursor.fetchall()}

    def apply(
        self,
        transitions: Sequence[PlanTransition],
        *,
        notifications: PlanNotificationStore,
        correlation_id: str,
    ) -> list[PlanTransition]:
        applied: list[PlanTransition] = []
        for transition in transitions:
            with self._connect() as connection:
                if not self._apply_one(connection, transition):
                    continue
                notification = transition.notification(correlation_id)
                if notification is not None:
                    notifications.record(notification, connection=connection)
            applied.append(transition)
        return applied

    def _apply_one(self, connection: Any, transition: PlanTransition) -> bool:
        event = transition.event()
        audit = transition_audit_event(transition, event["id"])
        with connection.cursor() as cursor:
            cursor.execute(
                """
                update trade_plans
                set state = %s, updated_at = now()
                where id = %s and platform_account_id = %s and state = %s
                returning id
                """,
                (
                    transition.to_state,
                    transition.plan.id,
                    transition.plan.platform_account_id,
                    transition.plan.state,
                ),
            )
            if cursor.fetchone() is None:
                return False
            cursor.execute(
                """
                insert into trade_plan_events (
                  id, plan_id, platform_account_id, from_state, to_state,
                  reason_code, observed_price, observed_at
                )
                values (
                  %(id)s, %(plan_id)s, %(platform_account_id)s, %(from_state)s,
                  %(to_state)s, %(reason_code)s, %(observed_price)s, %(observed_at)s
                )
                on conflict (id) do nothing
                """,
                {**event, "observed_at": _parse(event["observed_at"])},
            )
            cursor.execute(
                """
                insert into audit_events (
                  id, platform_account_id, supabase_user_id, supabase_profile_id,
                  connected_broker_account_id, broker_credential_id,
                  credential_source, event_type, actor_user_id, action,
                  resource_type, resource_id, metadata, created_at
                )
                values (
                  %s, %s, null, null, null, null, 'none', %s, null, %s,
                  'trade_plan', %s, %s, %s
                )
                on conflict (id) do nothing
                """,
                (
                    audit["audit_event_id"],
                    audit["platform_account_id"],
                    TRANSITION_ACTION,
                    TRANSITION_ACTION,
                    audit["object_id"],
                    Jsonb(audit),
                    _parse(audit["occurred_at"]),
                ),
            )
        return True

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class PreOpenCheckHandler:
    """Apply pre-open transitions to every open plan for one session."""

    def __init__(
        self,
        *,
        repository: PreOpenRepository,
        quotes: LatestQuoteGateway,
        calendar: MarketCalendar,
        notifications: PlanNotificationStore,
        publisher: FanoutPublisher | None,
        now: Callable[[], datetime] | None = None,
        max_quote_age: timedelta = DEFAULT_MAX_QUOTE_AGE,
    ) -> None:
        if max_quote_age <= timedelta(0):
            raise ValueError("PRE_OPEN_MAX_QUOTE_AGE_INVALID")
        self.max_quote_age = max_quote_age
        self.repository = repository
        self.quotes = quotes
        self.calendar = calendar
        self.notifications = notifications
        self.publisher = publisher
        self.now = now or (lambda: datetime.now(UTC))

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        if envelope.job_name != PRE_OPEN_CHECK_JOB_NAME:
            raise PreOpenCheckError("PRE_OPEN_CHECK_JOB_NAME_INVALID")
        session_date = _session_date(envelope.payload.get("session_date"))
        sessions = self.calendar.sessions_between(
            session_date - timedelta(days=14), session_date
        )
        if not sessions or sessions[-1].session_date != session_date:
            return _summary(session_date, status="skipped", reason="MARKET_CLOSED")
        session = sessions[-1]
        now = self.now()
        if now < pre_open_at(session):
            return _summary(
                session_date, status="skipped", reason="PRE_OPEN_NOT_STARTED"
            )
        previous = sessions[-2].session_date.isoformat() if len(sessions) > 1 else None
        quotes_usable = now < session.open_at
        correlation_id = pre_open_request_key(session_date)

        plans = self.repository.open_plans()
        atr = (
            self.repository.atr_by_symbol(
                sorted({plan.symbol for plan in plans}), previous
            )
            if quotes_usable and previous is not None and plans
            else {}
        )
        quotes: dict[str, tuple[float | None, str | None, str | None]] = {}
        skipped: dict[str, str] = {}
        gap_unchecked: set[str] = set()
        transitions: list[PlanTransition] = []
        default_observed_at = _iso(pre_open_at(session))
        for plan in plans:
            price: float | None = None
            observed_at = default_observed_at
            if not quotes_usable:
                skipped[plan.id] = PRE_OPEN_WINDOW_CLOSED
            else:
                if plan.symbol not in quotes:
                    quotes[plan.symbol] = self._quote(plan.symbol, session_date, now)
                price, quoted_at, reason = quotes[plan.symbol]
                if reason is not None:
                    skipped[plan.id] = reason
                else:
                    observed_at = quoted_at or observed_at
                    if plan.symbol not in atr:
                        gap_unchecked.add(plan.id)
            change = pre_open_transition(
                state=plan.state,
                session_date=session_date.isoformat(),
                entry_low=plan.entry_low,
                entry_high=plan.entry_high,
                invalidation_price=plan.invalidation_price,
                valid_until=plan.valid_until,
                price=price,
                atr=atr.get(plan.symbol),
            )
            if change is None:
                continue
            transitions.append(
                PlanTransition(
                    plan=plan,
                    to_state=change[0],
                    reason_code=change[1],
                    observed_price=price,
                    observed_at=observed_at,
                    session_date=session_date.isoformat(),
                )
            )

        applied = (
            self.repository.apply(
                transitions,
                notifications=self.notifications,
                correlation_id=correlation_id,
            )
            if transitions
            else []
        )
        published = (
            publish_queued(self.notifications, self.publisher, correlation_id)
            if self.publisher is not None
            else 0
        )
        summary = _summary(session_date, status="completed", reason=None)
        summary.update(
            {
                "plans_checked": len(plans),
                "transitions_applied": len(applied),
                "transitions_by_state": dict(
                    sorted(Counter(item.to_state for item in applied).items())
                ),
                "notifications_published": published,
                "skipped_by_reason": dict(sorted(Counter(skipped.values()).items())),
                "gap_check_unavailable": len(gap_unchecked),
                "missing_inputs": [GAP_CHECK_INPUT] if gap_unchecked else [],
            }
        )
        logger.info(
            "pre_open_check complete session=%s plans=%s applied=%s published=%s",
            session_date.isoformat(),
            len(plans),
            len(applied),
            published,
        )
        return summary

    def _quote(
        self, symbol: str, session_date: date, now: datetime
    ) -> tuple[float | None, str | None, str | None]:
        """``(price, quoted_at, skip_reason)`` from the latest quote."""

        try:
            quote = self.quotes.fetch_latest_quote(symbol)
        except Exception as error:
            logger.info(
                "pre_open_check quote unavailable symbol=%s error=%s", symbol, error
            )
            return None, None, QUOTE_UNAVAILABLE
        if not (
            math.isfinite(quote.bid)
            and math.isfinite(quote.ask)
            and 0 < quote.bid <= quote.ask
        ):
            return None, None, QUOTE_INVALID
        try:
            quoted_at = _parse(quote.timestamp)
        except ValueError:
            return None, None, QUOTE_INVALID
        if (
            quoted_at.astimezone(MARKET_TIMEZONE).date() != session_date
            or quoted_at > now
            or now - quoted_at > self.max_quote_age
        ):
            return None, None, QUOTE_STALE
        return round((quote.bid + quote.ask) / 2, 6), _iso(quoted_at), None


class PreOpenCheckScheduler:
    """Publish one ``pre_open_check`` job per session between 09:00 ET and the open.

    Publishing and the deduplication marker are one atomic Redis operation, so
    a failed publish never suppresses a later attempt and replicas publish once.
    A missed window is not caught up: the check reads pre-market quotes, which
    no longer exist after the open.
    """

    def __init__(
        self,
        *,
        queue_client: PreOpenQueueClient,
        calendar: MarketCalendar,
        platform_account_id: str,
        stream_maxlen: int = 10_000,
        queue_backpressure_limit: int | None = 8_000,
    ) -> None:
        if not platform_account_id:
            raise ValueError("PRE_OPEN_CHECK_PLATFORM_ACCOUNT_REQUIRED")
        self.queue_client = queue_client
        self.calendar = calendar
        self.platform_account_id = platform_account_id
        self.stream_maxlen = stream_maxlen
        self.queue_backpressure_limit = queue_backpressure_limit

    def enqueue_due_session(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        local_today = now.astimezone(MARKET_TIMEZONE).date()
        sessions = self.calendar.sessions_between(local_today, local_today)
        if not sessions or sessions[-1].session_date != local_today:
            return 0
        session = sessions[-1]
        if not pre_open_at(session) <= now < session.open_at:
            return 0
        queue_name = stream_queue_name(PRE_OPEN_CHECK_QUEUE)
        if (
            self.queue_backpressure_limit is not None
            and self.queue_client.xlen(queue_name) >= self.queue_backpressure_limit
        ):
            logger.warning(
                "pre-open check scheduler backpressure queue=%s limit=%s",
                queue_name,
                self.queue_backpressure_limit,
            )
            return 0
        job = build_pre_open_check_job(
            platform_account_id=self.platform_account_id,
            session_date=session.session_date,
        )
        published = self.queue_client.eval(
            PUBLISH_ONCE_SCRIPT,
            2,
            queue_name,
            f"stakes:pre-open-check:enqueued:{job['request_key']}",
            str(self.stream_maxlen),
            str(job["job_id"]),
            json.dumps(job, sort_keys=True),
            str(SCHEDULER_MARKER_TTL_SECONDS),
        )
        if int(published or 0) != 1:
            return 0
        logger.info(
            "enqueued pre-open check session=%s", session.session_date.isoformat()
        )
        return 1


def pre_open_at(session: MarketSession) -> datetime:
    return datetime.combine(
        session.session_date, PRE_OPEN_CHECK_TIME, MARKET_TIMEZONE
    ).astimezone(UTC)


def pre_open_request_key(session_date: date) -> str:
    return f"pre-open:{session_date.isoformat()}"


def build_pre_open_check_job(
    *,
    platform_account_id: str,
    session_date: date,
) -> dict[str, Any]:
    request_key = pre_open_request_key(session_date)
    job_id = f"job-{hashlib.sha256(request_key.encode()).hexdigest()[:16]}"
    trace_id = f"pre-open-check-{session_date.isoformat()}"
    context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": "system",
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "environment": "worker",
    }
    return {
        "schema_version": 1,
        "attempts": 0,
        "job_id": job_id,
        "job_name": PRE_OPEN_CHECK_JOB_NAME,
        "queue_name": PRE_OPEN_CHECK_QUEUE,
        **context,
        "context": context,
        "request_key": request_key,
        "payload": {"session_date": session_date.isoformat()},
    }


def transition_audit_event(transition: PlanTransition, event_id: str) -> dict[str, Any]:
    plan = transition.plan
    outcome = "succeeded"
    suffix = hashlib.sha256(
        "|".join(
            [
                plan.platform_account_id,
                TRANSITION_ACTION,
                "trade_plan",
                plan.id,
                event_id,
            ]
        ).encode()
    ).hexdigest()[:16]
    return {
        "audit_event_id": f"aud-{suffix}",
        "platform_account_id": plan.platform_account_id,
        "actor_type": "service",
        "actor_id": "stakes-worker",
        "action": TRANSITION_ACTION,
        "object_type": "trade_plan",
        "object_id": plan.id,
        "outcome": outcome,
        "reason_codes": [
            transition.reason_code,
            f"TRADE_PLAN_{plan.state}_TO_{transition.to_state}",
        ],
        "reason": None,
        "evidence_fingerprint": None,
        "policy_version": None,
        "policy_evaluated_inputs": {
            "trade_plan_event_id": event_id,
            "session_date": transition.session_date,
            "observed_price": transition.observed_price,
            "observed_at": transition.observed_at,
            "check": PRE_OPEN_CHECK_JOB_NAME,
        },
        "policy_audit_evidence": None,
        "test_run_id": None,
        "request_metadata": None,
        "idempotency_key": f"audit:{suffix}",
        "occurred_at": transition.observed_at,
        "error": None,
    }


def _with_state(plan: OpenPlan, state: str) -> OpenPlan:
    return OpenPlan(
        id=plan.id,
        platform_account_id=plan.platform_account_id,
        symbol=plan.symbol,
        setup_type=plan.setup_type,
        state=state,
        entry_low=plan.entry_low,
        entry_high=plan.entry_high,
        invalidation_price=plan.invalidation_price,
        valid_until=plan.valid_until,
    )


def _plan_from_row(row: Mapping[str, Any]) -> OpenPlan:
    valid_until = row["valid_until"]
    return OpenPlan(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        symbol=str(row["symbol"]),
        setup_type=str(row["setup_type"]),
        state=str(row["state"]),
        entry_low=float(row["entry_low"]),
        entry_high=float(row["entry_high"]),
        invalidation_price=float(row["invalidation_price"]),
        valid_until=valid_until.isoformat()
        if isinstance(valid_until, date)
        else str(valid_until),
    )


def _session_date(value: object) -> date:
    if not isinstance(value, str):
        raise PreOpenCheckError("PRE_OPEN_CHECK_SESSION_DATE_REQUIRED")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise PreOpenCheckError("PRE_OPEN_CHECK_SESSION_DATE_INVALID") from error


def _summary(session_date: date, *, status: str, reason: str | None) -> dict[str, Any]:
    return {
        "kind": PRE_OPEN_CHECK_JOB_NAME,
        "status": status,
        "reason_code": reason,
        "session_date": session_date.isoformat(),
        "plans_checked": 0,
        "transitions_applied": 0,
        "orders_submitted": 0,
    }


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return parsed.astimezone(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
