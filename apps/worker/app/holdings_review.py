"""Holdings review: holding states, tolerance bands, trailing stops, tax gate.

The job writes reposition proposals and trailing stops only. It never places,
stages, or modifies an order; converting a proposal into a paper preview is an
explicit user action through the API.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_portfolio_rules import (
    HoldingMarketData,
    LotActivity,
    TrailingStop,
    classify_holding,
    evaluate_tax_gate,
    feature_is_stale,
    lot_activities_from_transaction_evidence,
    position_opened_on,
    reconstruct_fifo_lots,
    relative_strength_percentile,
    reposition_trade,
    tolerance_band,
    update_trailing_stop,
)
from stakes_runtime.database import PostgresConnectionPool

from app.automation.execution import _strategy_id_from_version_id
from app.jobs import WorkerJobEnvelope
from app.market_calendar import MARKET_TIMEZONE, MarketCalendar
from app.plan_notifications import (
    FanoutPublisher,
    PlanNotificationStore,
    notify_reposition_proposals,
)

HOLDINGS_REVIEW_QUEUE = "stakes:holdings_review"
HOLDINGS_REVIEW_ROLE = "holdings_review"
REVIEWABLE_LIFECYCLES = frozenset({"approved", "pilot", "active"})
DEPLOYMENT_STATUSES_WITH_TARGETS = ("active", "paused")
DEFAULT_POST_CLOSE_DELAY = timedelta(minutes=30)
SALE_STATES = frozenset({"EXIT", "TRIM"})


class HoldingsReviewError(ValueError):
    """Non-retryable holdings review request failure."""

    error_code = "HOLDINGS_REVIEW_INVALID"
    failure_category = "malformed"
    retryable = False


@dataclass(frozen=True)
class PolicyTarget:
    target_pct: float
    drift_threshold_pct: float | None
    strategy_ids: tuple[str, ...]


@dataclass(frozen=True)
class StoredTrailingStop:
    entry_date: date | None
    highest_close: float
    trailing_stop: float


@dataclass(frozen=True)
class HoldingsReviewInputs:
    snapshot: Mapping[str, Any] | None
    household_snapshots: Mapping[str, Mapping[str, Any]]
    targets: Mapping[str, PolicyTarget]
    features: Mapping[str, HoldingMarketData]
    trailing_stops: Mapping[str, StoredTrailingStop]


@dataclass(frozen=True)
class TrailingStopWrite:
    symbol: str
    entry_date: date | None
    highest_close: float
    trailing_stop: float
    session_date: date


@dataclass(frozen=True)
class HoldingsReviewRecord:
    review_id: str
    platform_account_id: str
    connected_financial_account_id: str
    session_date: date
    proposals: tuple[dict[str, Any], ...]
    trailing_stops: tuple[TrailingStopWrite, ...]
    summary: dict[str, Any] = field(default_factory=dict)


class HoldingsReviewRepository(Protocol):
    def load_inputs(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
        session_date: date | None,
    ) -> HoldingsReviewInputs: ...

    def close_history(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> dict[date, float]: ...

    def save_review(self, record: HoldingsReviewRecord) -> None: ...


class MemoryHoldingsReviewRepository:
    """In-process repository for tests; mirrors the never-lowered stop rule."""

    def __init__(
        self,
        inputs: HoldingsReviewInputs | None = None,
        *,
        closes: Mapping[str, Mapping[date, float]] | None = None,
    ) -> None:
        self.inputs = inputs
        self.closes: dict[str, dict[date, float]] = {
            symbol: dict(rows) for symbol, rows in (closes or {}).items()
        }
        self.proposals: dict[str, dict[str, Any]] = {}
        self.trailing_stops: dict[tuple[str, str, str], StoredTrailingStop] = {}
        self.records: list[HoldingsReviewRecord] = []

    def load_inputs(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
        session_date: date | None,
    ) -> HoldingsReviewInputs:
        if self.inputs is None:
            raise RuntimeError("HOLDINGS_REVIEW_INPUTS_NOT_SEEDED")
        stops = {
            symbol: stop
            for (account, connected, symbol), stop in self.trailing_stops.items()
            if account == platform_account_id
            and connected == connected_financial_account_id
        }
        return HoldingsReviewInputs(
            snapshot=self.inputs.snapshot,
            household_snapshots=self.inputs.household_snapshots,
            targets=self.inputs.targets,
            features=self.inputs.features,
            trailing_stops=stops or self.inputs.trailing_stops,
        )

    def close_history(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> dict[date, float]:
        return {
            session: close
            for session, close in self.closes.get(symbol, {}).items()
            if start <= session <= end
        }

    def save_review(self, record: HoldingsReviewRecord) -> None:
        self.records.append(record)
        current_ids = {proposal["id"] for proposal in record.proposals}
        for proposal in self.proposals.values():
            if (
                proposal["platform_account_id"] == record.platform_account_id
                and proposal["connected_financial_account_id"]
                == record.connected_financial_account_id
                and proposal["status"] == "open"
                and proposal["id"] not in current_ids
                and date.fromisoformat(proposal["session_date"]) <= record.session_date
            ):
                proposal["status"] = "superseded"
        for proposal in record.proposals:
            existing = self.proposals.get(proposal["id"])
            newer_open = any(
                other["platform_account_id"] == proposal["platform_account_id"]
                and other["connected_financial_account_id"]
                == proposal["connected_financial_account_id"]
                and other["symbol"] == proposal["symbol"]
                and other["status"] == "open"
                and other["session_date"] > proposal["session_date"]
                for other in self.proposals.values()
            )
            if existing is not None and existing["status"] == "converted":
                status = "converted"
            elif newer_open:
                status = "superseded"
            else:
                status = "open"
            self.proposals[proposal["id"]] = {**proposal, "status": status}
        for stop in record.trailing_stops:
            key = (
                record.platform_account_id,
                record.connected_financial_account_id,
                stop.symbol,
            )
            previous = self.trailing_stops.get(key)
            if previous is None or _reopened(previous.entry_date, stop.entry_date):
                self.trailing_stops[key] = StoredTrailingStop(
                    entry_date=stop.entry_date,
                    highest_close=stop.highest_close,
                    trailing_stop=stop.trailing_stop,
                )
                continue
            self.trailing_stops[key] = StoredTrailingStop(
                entry_date=previous.entry_date or stop.entry_date,
                highest_close=max(previous.highest_close, stop.highest_close),
                trailing_stop=max(previous.trailing_stop, stop.trailing_stop),
            )


class PostgresHoldingsReviewRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def load_inputs(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
        session_date: date | None,
    ) -> HoldingsReviewInputs:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct on (connected_financial_account_id)
                      connected_financial_account_id, snapshot_payload, as_of
                    from portfolio_snapshots
                    where platform_account_id = %s
                    order by connected_financial_account_id,
                             sync_started_at desc nulls last, as_of desc, id
                    """,
                    (platform_account_id,),
                )
                household: dict[str, Mapping[str, Any]] = {}
                for account_id, payload, as_of in cursor.fetchall():
                    if isinstance(payload, Mapping):
                        household[account_id] = {
                            **payload,
                            "as_of": as_of.isoformat() if as_of else None,
                        }
                cursor.execute(
                    """
                    select distinct strategy_version_id
                    from automation_deployments
                    where platform_account_id = %s
                      and connected_broker_account_id = %s
                      and status = any(%s)
                    """,
                    (
                        platform_account_id,
                        connected_financial_account_id,
                        list(DEPLOYMENT_STATUSES_WITH_TARGETS),
                    ),
                )
                strategy_ids = sorted(
                    {_strategy_id_from_version_id(row[0]) for row in cursor.fetchall()}
                )
                targets: dict[str, PolicyTarget] = {}
                if strategy_ids:
                    cursor.execute(
                        """
                        select distinct on (strategy_id)
                          strategy_id, lifecycle_status, policy
                        from strategy_policy_versions
                        where platform_account_id = %s
                          and strategy_id = any(%s)
                        order by strategy_id, policy_version desc
                        """,
                        (platform_account_id, strategy_ids),
                    )
                    targets = policy_targets(cursor.fetchall())
                snapshot = household.get(connected_financial_account_id)
                symbols = sorted(_stock_symbols(snapshot))
                features: dict[str, HoldingMarketData] = {}
                if symbols:
                    cursor.execute(
                        """
                        select distinct on (symbol)
                          symbol, session_date, close, sma_20, sma_50, atr_14,
                          rs_spy_60, data_status
                        from market_daily_features
                        where platform_account_id is null
                          and symbol = any(%s)
                          and (%s::date is null or session_date <= %s::date)
                        order by symbol, session_date desc, computed_at desc
                        """,
                        (symbols, session_date, session_date),
                    )
                    rows = cursor.fetchall()
                    peers_by_session: dict[date, list[float]] = {}
                    for session in sorted({row[1] for row in rows}):
                        cursor.execute(
                            """
                            select distinct on (symbol) rs_spy_60
                            from market_daily_features
                            where platform_account_id is null
                              and session_date = %s
                              and rs_spy_60 is not null
                            order by symbol, computed_at desc
                            """,
                            (session,),
                        )
                        peers_by_session[session] = [
                            float(peer[0]) for peer in cursor.fetchall()
                        ]
                    for row in rows:
                        rs_value = _float(row[6])
                        features[row[0]] = HoldingMarketData(
                            session_date=row[1].isoformat(),
                            close=_float(row[2]),
                            sma_20=_float(row[3]),
                            sma_50=_float(row[4]),
                            atr_14=_float(row[5]),
                            relative_strength_percentile=relative_strength_percentile(
                                rs_value, peers_by_session.get(row[1], [])
                            ),
                            data_status=row[7],
                        )
                cursor.execute(
                    """
                    select symbol, entry_date, highest_close, trailing_stop
                    from holding_trailing_stops
                    where platform_account_id = %s
                      and connected_financial_account_id = %s
                    """,
                    (platform_account_id, connected_financial_account_id),
                )
                stops = {
                    row[0]: StoredTrailingStop(
                        entry_date=row[1],
                        highest_close=float(row[2]),
                        trailing_stop=float(row[3]),
                    )
                    for row in cursor.fetchall()
                }
        return HoldingsReviewInputs(
            snapshot=snapshot,
            household_snapshots=household,
            targets=targets,
            features=features,
            trailing_stops=stops,
        )

    def close_history(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> dict[date, float]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct on (session_date) session_date, close
                    from market_daily_features
                    where platform_account_id is null
                      and symbol = %s
                      and session_date between %s and %s
                    order by session_date, computed_at desc
                    """,
                    (symbol, start, end),
                )
                return {row[0]: float(row[1]) for row in cursor.fetchall()}

    def save_review(self, record: HoldingsReviewRecord) -> None:
        with self._connect() as connection:
            with connection.transaction():
                with connection.cursor() as cursor:
                    cursor.execute(
                        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (
                            "stakes:holdings-review:"
                            f"{record.platform_account_id}:"
                            f"{record.connected_financial_account_id}",
                        ),
                    )
                    cursor.execute(
                        """
                        update reposition_proposals
                        set status = 'superseded', updated_at = now()
                        where platform_account_id = %s
                          and connected_financial_account_id = %s
                          and status = 'open'
                          and session_date <= %s
                          and not (id = any(%s))
                        """,
                        (
                            record.platform_account_id,
                            record.connected_financial_account_id,
                            record.session_date,
                            [proposal["id"] for proposal in record.proposals],
                        ),
                    )
                    cursor.executemany(
                        """
                        insert into reposition_proposals (
                          id, platform_account_id, connected_financial_account_id,
                          review_id, session_date, symbol, state, current_weight,
                          target_weight, band_low, band_high, proposed_action,
                          trailing_stop, tax_gate, reason_codes, missing_inputs,
                          input_snapshot, status
                        )
                        values (
                          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                          %s, %s, %s, %s,
                          case
                            when exists (
                              select 1
                              from reposition_proposals newer
                              where newer.platform_account_id = %s
                                and newer.connected_financial_account_id = %s
                                and newer.symbol = %s
                                and newer.session_date > %s
                                and newer.status = 'open'
                            ) then 'superseded'
                            else 'open'
                          end
                        )
                        on conflict (id) do update
                        set state = excluded.state,
                            current_weight = excluded.current_weight,
                            target_weight = excluded.target_weight,
                            band_low = excluded.band_low,
                            band_high = excluded.band_high,
                            proposed_action = excluded.proposed_action,
                            trailing_stop = excluded.trailing_stop,
                            tax_gate = excluded.tax_gate,
                            reason_codes = excluded.reason_codes,
                            missing_inputs = excluded.missing_inputs,
                            input_snapshot = excluded.input_snapshot,
                            status = case
                              when reposition_proposals.status = 'converted'
                                then 'converted'
                              else excluded.status
                            end,
                            updated_at = now()
                        """,
                        [
                            (
                                proposal["id"],
                                proposal["platform_account_id"],
                                proposal["connected_financial_account_id"],
                                proposal["review_id"],
                                date.fromisoformat(proposal["session_date"]),
                                proposal["symbol"],
                                proposal["state"],
                                proposal["current_weight"],
                                proposal["target_weight"],
                                proposal["band_low"],
                                proposal["band_high"],
                                Jsonb(proposal["proposed_action"]),
                                proposal["trailing_stop"],
                                Jsonb(proposal["tax_gate"])
                                if proposal["tax_gate"] is not None
                                else None,
                                Jsonb(proposal["reason_codes"]),
                                Jsonb(proposal["missing_inputs"]),
                                Jsonb(proposal["input_snapshot"]),
                                proposal["platform_account_id"],
                                proposal["connected_financial_account_id"],
                                proposal["symbol"],
                                date.fromisoformat(proposal["session_date"]),
                            )
                            for proposal in record.proposals
                        ],
                    )
                    cursor.executemany(
                        """
                        insert into holding_trailing_stops as stops (
                          platform_account_id, connected_financial_account_id,
                          symbol, entry_date, highest_close, trailing_stop,
                          last_session_date
                        )
                        values (%s, %s, %s, %s, %s, %s, %s)
                        on conflict (
                          platform_account_id, connected_financial_account_id,
                          symbol
                        )
                        do update set
                          trailing_stop = case
                            when excluded.entry_date > stops.entry_date
                              then excluded.trailing_stop
                            else greatest(stops.trailing_stop, excluded.trailing_stop)
                          end,
                          highest_close = case
                            when excluded.entry_date > stops.entry_date
                              then excluded.highest_close
                            else greatest(stops.highest_close, excluded.highest_close)
                          end,
                          entry_date = case
                            when excluded.entry_date > stops.entry_date
                              then excluded.entry_date
                            else coalesce(stops.entry_date, excluded.entry_date)
                          end,
                          last_session_date = greatest(
                            stops.last_session_date, excluded.last_session_date
                          ),
                          updated_at = now()
                        """,
                        [
                            (
                                record.platform_account_id,
                                record.connected_financial_account_id,
                                stop.symbol,
                                stop.entry_date,
                                stop.highest_close,
                                stop.trailing_stop,
                                stop.session_date,
                            )
                            for stop in record.trailing_stops
                        ],
                    )
                    audit_event_id = f"audit-{record.review_id}"
                    cursor.execute(
                        """
                        insert into audit_events (
                          id, platform_account_id, supabase_user_id,
                          supabase_profile_id, connected_broker_account_id,
                          broker_credential_id, credential_source, event_type,
                          actor_user_id, action, resource_type, resource_id,
                          metadata, created_at
                        )
                        values (
                          %s, %s, null, null, null, null, 'none',
                          'decision.evaluated', 'stakes-worker',
                          'decision.evaluated', 'decision', %s, %s, now()
                        )
                        on conflict (id) do nothing
                        """,
                        (
                            audit_event_id,
                            record.platform_account_id,
                            record.review_id,
                            Jsonb(_audit_payload(record, audit_event_id)),
                        ),
                    )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class HoldingsReviewHandler:
    """Evaluate every held symbol in one connected account."""

    def __init__(
        self,
        *,
        repository: HoldingsReviewRepository,
        calendar: MarketCalendar | None = None,
        now: Callable[[], datetime] | None = None,
        post_close_delay: timedelta = DEFAULT_POST_CLOSE_DELAY,
        notification_store: PlanNotificationStore | None = None,
        notification_publisher: FanoutPublisher | None = None,
    ) -> None:
        self.repository = repository
        self.calendar = calendar or MarketCalendar()
        self.now = now or (lambda: datetime.now(UTC))
        self.post_close_delay = post_close_delay
        self.notification_store = notification_store
        self.notification_publisher = notification_publisher

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        connected_account_id = _connected_account_id(envelope)
        requested_session = _session_date(envelope.payload.get("session_date"))
        now = self.now()
        latest = self.calendar.latest_completed_session(
            now, delay=self.post_close_delay
        )
        if latest is None:
            return _skipped("NO_COMPLETED_SESSION", connected_account_id)
        if requested_session is not None and requested_session > latest.session_date:
            return _skipped("SESSION_NOT_COMPLETED", connected_account_id)
        session_date = latest.session_date
        if requested_session is not None:
            sessions = self.calendar.sessions_between(
                requested_session - timedelta(days=14), requested_session
            )
            if not sessions:
                return _skipped("MARKET_CLOSED", connected_account_id)
            session_date = sessions[-1].session_date
        review_date = requested_session or now.astimezone(MARKET_TIMEZONE).date()
        inputs = self.repository.load_inputs(
            envelope.platform_account_id,
            connected_account_id,
            session_date,
        )
        snapshot = inputs.snapshot
        if snapshot is None:
            return _skipped("PORTFOLIO_SNAPSHOT_REQUIRED", connected_account_id)
        if (
            snapshot.get("freshness_status") != "fresh"
            or snapshot.get("reconciliation_status") != "reconciled"
            or snapshot.get("sync_status") not in {"succeeded", "synced"}
        ):
            return _skipped("PORTFOLIO_DATA_NOT_ELIGIBLE", connected_account_id)
        total_equity = _float(snapshot.get("total_equity"))
        if total_equity is None or total_equity <= 0:
            return _skipped("PORTFOLIO_EQUITY_UNAVAILABLE", connected_account_id)

        holdings = _stock_holdings(snapshot)
        review_id = _review_id(
            envelope.platform_account_id, connected_account_id, session_date
        )
        activities = _household_activities(inputs.household_snapshots)
        coverage = {
            account_id: str(payload.get("transaction_evidence_status") or "unavailable")
            for account_id, payload in inputs.household_snapshots.items()
        }
        coverage.setdefault(connected_account_id, "unavailable")
        available_cash = _float(snapshot.get("cash_balance"))
        entries = {
            str(holding["symbol"]).upper(): position_opened_on(
                activities,
                symbol=str(holding["symbol"]).upper(),
                connected_financial_account_id=connected_account_id,
            )
            for holding in holdings
        }
        history_start = min(
            (
                entry
                for entry in [
                    *entries.values(),
                    *(
                        inputs.trailing_stops[symbol].entry_date
                        for symbol in entries
                        if symbol in inputs.trailing_stops
                    ),
                ]
                if entry is not None and entry <= session_date
            ),
            default=None,
        )
        history_sessions = (
            frozenset(
                session.session_date
                for session in self.calendar.sessions_between(
                    history_start, session_date
                )
            )
            if history_start is not None
            else frozenset()
        )

        proposals: list[dict[str, Any]] = []
        stops: list[TrailingStopWrite] = []
        for holding in holdings:
            proposal, stop_write = self._review_holding(
                envelope=envelope,
                connected_account_id=connected_account_id,
                review_id=review_id,
                session_date=session_date,
                review_date=review_date,
                action_id=f"{HOLDINGS_REVIEW_ROLE}-{str(holding['symbol']).upper()}",
                holding=holding,
                total_equity=total_equity,
                available_cash=available_cash,
                inputs=inputs,
                activities=activities,
                coverage=coverage,
                entry_date=entries[str(holding["symbol"]).upper()],
                history_start=history_start,
                history_sessions=history_sessions,
            )
            proposals.append(proposal)
            if stop_write is not None:
                stops.append(stop_write)

        summary = _summary(
            review_id=review_id,
            connected_account_id=connected_account_id,
            session_date=session_date,
            proposals=proposals,
            as_of=snapshot.get("as_of"),
        )
        self.repository.save_review(
            HoldingsReviewRecord(
                review_id=review_id,
                platform_account_id=envelope.platform_account_id,
                connected_financial_account_id=connected_account_id,
                session_date=session_date,
                proposals=tuple(proposals),
                trailing_stops=tuple(stops),
                summary=summary,
            )
        )
        if (
            self.notification_store is not None
            and self.notification_publisher is not None
            and session_date == latest.session_date
        ):
            summary["notifications_created"] = notify_reposition_proposals(
                store=self.notification_store,
                publisher=self.notification_publisher,
                proposals=proposals,
                correlation_id=review_id,
            )
        return summary

    def _review_holding(
        self,
        *,
        envelope: WorkerJobEnvelope,
        connected_account_id: str,
        review_id: str,
        session_date: date,
        review_date: date,
        action_id: str,
        holding: Mapping[str, Any],
        total_equity: float,
        available_cash: float | None,
        inputs: HoldingsReviewInputs,
        activities: Sequence[LotActivity],
        coverage: Mapping[str, str],
        entry_date: date | None,
        history_start: date | None,
        history_sessions: frozenset[date],
    ) -> tuple[dict[str, Any], TrailingStopWrite | None]:
        symbol = str(holding["symbol"]).upper()
        market_value = float(holding["market_value"])
        quantity = _float(holding.get("quantity"))
        weight = round(market_value / total_equity * 100, 4)
        target = inputs.targets.get(symbol)
        band = (
            tolerance_band(
                target.target_pct, drift_threshold_pct=target.drift_threshold_pct
            )
            if target is not None
            else None
        )
        market = inputs.features.get(symbol)
        if (
            market is not None
            and market.session_date
            and feature_is_stale(
                date.fromisoformat(market.session_date),
                reference_session=session_date,
                review_date=review_date,
            )
        ):
            market = replace(market, data_status="stale")
        fresh_market = market if market and market.data_status == "fresh" else None

        stored = inputs.trailing_stops.get(symbol)
        entry_missing: list[str] = []
        if stored is not None and _reopened(stored.entry_date, entry_date):
            evidence_gap = _reopen_evidence_gap(
                activities,
                coverage,
                symbol=symbol,
                connected_account_id=connected_account_id,
                quantity=quantity,
            )
            if evidence_gap is None:
                stored = None
            else:
                entry_missing.append(evidence_gap)
                entry_date = stored.entry_date
        stop: TrailingStop | None = None
        stop_missing: tuple[str, ...] = ()
        if fresh_market is not None:
            history_high, history_complete = self._highest_close_since_entry(
                symbol,
                entry_date,
                session_date,
                history_start=history_start,
                history_sessions=history_sessions,
            )
            known_highs = [
                value
                for value in (
                    stored.highest_close if stored else None,
                    history_high,
                )
                if value is not None
            ]
            stop, stop_missing = update_trailing_stop(
                close=fresh_market.close,
                atr_14=fresh_market.atr_14,
                previous_highest_close=max(known_highs) if known_highs else None,
                previous_stop=stored.trailing_stop if stored else None,
                price_history_complete=history_complete,
            )
        elif stored is not None:
            stop = TrailingStop(
                highest_close=stored.highest_close,
                stop=stored.trailing_stop,
                previous_stop=stored.trailing_stop,
                raised=False,
                initialized=False,
            )

        result = classify_holding(
            market=market,
            weight_pct=weight,
            band=band,
            plan=None,
            trailing_stop=stop,
            regime=None,
        )
        trade = reposition_trade(
            state=result.state,
            current_value=market_value,
            total_equity=total_equity,
            band=band,
            available_cash=available_cash,
        )
        proposed_action = {
            "id": action_id,
            "role": HOLDINGS_REVIEW_ROLE,
            "security": symbol,
            **trade,
            "requires_user_preview": True,
        }

        tax_gate: dict[str, Any] | None = None
        if result.state in SALE_STATES:
            price = (
                fresh_market.close
                if fresh_market is not None and fresh_market.close
                else (market_value / quantity if quantity else None)
            )
            notional = trade.get("notional")
            sale_quantity: float | None
            if result.state == "EXIT":
                sale_quantity = quantity
            elif isinstance(notional, int | float) and price:
                sale_quantity = min(quantity or 0.0, notional / price) or None
            else:
                sale_quantity = None
            tax_gate = evaluate_tax_gate(
                action_id=action_id,
                symbol=symbol,
                connected_financial_account_id=connected_account_id,
                sale_date=session_date,
                sale_quantity=sale_quantity,
                sale_price=price,
                position_quantity=quantity,
                activities=activities,
                activity_coverage=coverage,
            )
            proposed_action["quantity_estimate"] = (
                round(sale_quantity, 6) if sale_quantity else None
            )

        missing = list(
            dict.fromkeys(
                [
                    *result.missing_inputs,
                    *entry_missing,
                    *stop_missing,
                    *(tax_gate["missing_inputs"] if tax_gate else []),
                ]
            )
        )
        reason_codes = list(
            dict.fromkeys(
                [
                    *result.reason_codes,
                    *trade["reason_codes"],
                    *(tax_gate["reason_codes"] if tax_gate else []),
                ]
            )
        )
        proposal = {
            "id": _proposal_id(
                envelope.platform_account_id,
                connected_account_id,
                session_date,
                symbol,
            ),
            "platform_account_id": envelope.platform_account_id,
            "connected_financial_account_id": connected_account_id,
            "review_id": review_id,
            "session_date": session_date.isoformat(),
            "symbol": symbol,
            "state": result.state,
            "current_weight": weight,
            "target_weight": target.target_pct if target else None,
            "band_low": band.low_pct if band else None,
            "band_high": band.high_pct if band else None,
            "proposed_action": proposed_action,
            "trailing_stop": stop.stop if stop else None,
            "tax_gate": tax_gate,
            "reason_codes": reason_codes,
            "missing_inputs": missing,
            "input_snapshot": {
                "market_value": round(market_value, 2),
                "quantity": quantity,
                "total_equity": round(total_equity, 2),
                "cash_balance": available_cash,
                "account_data_as_of": inputs.snapshot.get("as_of")
                if inputs.snapshot
                else None,
                "market": _market_snapshot(market),
                "band": band.as_dict() if band else None,
                "policy_strategy_ids": list(target.strategy_ids) if target else [],
                "triggered_states": list(result.triggered_states),
                "trailing_stop": stop.as_dict() if stop else None,
                "entry_date": entry_date.isoformat() if entry_date else None,
                "trade_plan": None,
                "market_regime": None,
            },
        }
        stop_write = (
            TrailingStopWrite(
                symbol=symbol,
                entry_date=entry_date,
                highest_close=stop.highest_close,
                trailing_stop=stop.stop,
                session_date=session_date,
            )
            if stop is not None and stop.stop is not None and fresh_market is not None
            else None
        )
        return proposal, stop_write

    def _highest_close_since_entry(
        self,
        symbol: str,
        entry_date: date | None,
        session_date: date,
        *,
        history_start: date | None,
        history_sessions: frozenset[date],
    ) -> tuple[float | None, bool]:
        """Highest stored close from entry through the review session.

        ``history_sessions`` is the review's session list from
        ``history_start``; the history is complete only when every trading
        session from entry onward has a stored row.
        """

        if entry_date is None or entry_date > session_date:
            return None, False
        closes = self.repository.close_history(symbol, entry_date, session_date)
        if history_start is None or entry_date < history_start:
            return (max(closes.values()) if closes else None), False
        expected = {session for session in history_sessions if session >= entry_date}
        complete = bool(expected) and expected <= set(closes)
        return (max(closes.values()) if closes else None), complete


def _reopen_evidence_gap(
    activities: Sequence[LotActivity],
    coverage: Mapping[str, str],
    *,
    symbol: str,
    connected_account_id: str,
    quantity: float | None,
) -> str | None:
    """Missing input that makes a later entry date untrustworthy, if any."""

    if coverage.get(connected_account_id) != "complete":
        return "activity_history"
    lots, issues = reconstruct_fifo_lots(
        activities,
        symbol=symbol,
        connected_financial_account_id=connected_account_id,
    )
    replayed = sum(lot.quantity for lot in lots)
    if issues or quantity is None or abs(replayed - quantity) > 1e-6:
        return "tax_lots"
    return None


def _reopened(stored_entry: date | None, current_entry: date | None) -> bool:
    """The position was closed and bought again after the stored entry."""

    return (
        stored_entry is not None
        and current_entry is not None
        and current_entry > stored_entry
    )


def policy_targets(rows: Iterable[Sequence[Any]]) -> dict[str, PolicyTarget]:
    """Sum executable policy targets per symbol; keep the widest threshold."""

    totals: dict[str, float] = {}
    thresholds: dict[str, float | None] = {}
    strategies: dict[str, list[str]] = {}
    for strategy_id, lifecycle, policy in rows:
        if lifecycle not in REVIEWABLE_LIFECYCLES or not isinstance(policy, Mapping):
            continue
        sizes = policy.get("position_size_by_symbol")
        if not isinstance(sizes, Mapping):
            continue
        rules = policy.get("execution_rules")
        rebalance = rules.get("rebalance") if isinstance(rules, Mapping) else None
        threshold = _float(
            rebalance.get("drift_threshold_pct")
            if isinstance(rebalance, Mapping)
            else None
        )
        for raw_symbol, raw_size in sizes.items():
            size = _float(raw_size)
            if not isinstance(raw_symbol, str) or size is None or size < 0:
                continue
            symbol = raw_symbol.upper()
            totals[symbol] = totals.get(symbol, 0.0) + size
            current = thresholds.get(symbol)
            thresholds[symbol] = (
                threshold
                if current is None
                else max(current, threshold)
                if threshold is not None
                else current
            )
            strategies.setdefault(symbol, []).append(str(strategy_id))
    return {
        symbol: PolicyTarget(
            target_pct=min(100.0, round(total, 4)),
            drift_threshold_pct=thresholds.get(symbol),
            strategy_ids=tuple(sorted(strategies[symbol])),
        )
        for symbol, total in totals.items()
    }


def build_holdings_review_job(
    *,
    platform_account_id: str,
    connected_financial_account_id: str,
    requested_by_user_id: str,
    trace_id: str,
    session_date: date | None = None,
    correlation_id: str | None = None,
    environment: str = "worker",
) -> dict[str, Any]:
    session = session_date.isoformat() if session_date else "latest"
    request_key = (
        f"{platform_account_id}:{connected_financial_account_id}:"
        f"{session}:holdings_review"
    )
    job_id = f"job-{hashlib.sha256(request_key.encode()).hexdigest()[:16]}"
    context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": correlation_id or trace_id,
        "environment": environment,
        "connected_financial_account_id": connected_financial_account_id,
    }
    payload: dict[str, Any] = {
        "connected_financial_account_id": connected_financial_account_id
    }
    if session_date is not None:
        payload["session_date"] = session_date.isoformat()
    return {
        "schema_version": 1,
        "attempts": 0,
        "job_id": job_id,
        "job_name": "holdings_review",
        "queue_name": HOLDINGS_REVIEW_QUEUE,
        **context,
        "context": context,
        "request_key": request_key,
        "payload": payload,
    }


def _connected_account_id(envelope: WorkerJobEnvelope) -> str:
    value = (
        envelope.payload.get("connected_financial_account_id")
        or envelope.connected_financial_account_id
    )
    if not isinstance(value, str) or not value:
        raise HoldingsReviewError("HOLDINGS_REVIEW_CONNECTED_ACCOUNT_REQUIRED")
    return value


def _session_date(value: object) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError as error:
        raise HoldingsReviewError("HOLDINGS_REVIEW_SESSION_DATE_INVALID") from error


def _stock_symbols(snapshot: Mapping[str, Any] | None) -> set[str]:
    return {str(holding["symbol"]).upper() for holding in _stock_holdings(snapshot)}


def _stock_holdings(snapshot: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    holdings = snapshot.get("holdings") if snapshot else None
    if not isinstance(holdings, list):
        return []
    stocks = [
        holding
        for holding in holdings
        if isinstance(holding, Mapping)
        and holding.get("holding_type", "stock") == "stock"
        and isinstance(holding.get("symbol"), str)
        and holding["symbol"]
        and (_float(holding.get("market_value")) or 0) > 0
    ]
    return sorted(stocks, key=lambda holding: str(holding["symbol"]).upper())


def _household_activities(
    snapshots: Mapping[str, Mapping[str, Any]],
) -> list[LotActivity]:
    evidence: list[Mapping[str, Any]] = []
    for account_id, payload in snapshots.items():
        items = payload.get("transaction_evidence")
        if not isinstance(items, list):
            continue
        evidence.extend(
            {**item, "connected_financial_account_id": account_id}
            for item in items
            if isinstance(item, Mapping)
        )
    return lot_activities_from_transaction_evidence(evidence)


def _market_snapshot(market: HoldingMarketData | None) -> dict[str, Any] | None:
    if market is None:
        return None
    return {
        "session_date": market.session_date,
        "close": market.close,
        "sma_20": market.sma_20,
        "sma_50": market.sma_50,
        "atr_14": market.atr_14,
        "relative_strength_percentile": market.relative_strength_percentile,
        "data_status": market.data_status,
    }


def _summary(
    *,
    review_id: str,
    connected_account_id: str,
    session_date: date,
    proposals: Sequence[Mapping[str, Any]],
    as_of: object,
) -> dict[str, Any]:
    states: dict[str, int] = {}
    gates: dict[str, int] = {}
    for proposal in proposals:
        states[proposal["state"]] = states.get(proposal["state"], 0) + 1
        gate = proposal.get("tax_gate")
        if isinstance(gate, Mapping):
            gates[gate["status"]] = gates.get(gate["status"], 0) + 1
    return {
        "kind": "holdings_review",
        "status": "completed",
        "reason_code": None,
        "review_id": review_id,
        "connected_financial_account_id": connected_account_id,
        "session_date": session_date.isoformat(),
        "account_data_as_of": as_of,
        "proposals": len(proposals),
        "states": states,
        "tax_gates": gates,
        "orders_submitted": 0,
    }


def _skipped(reason_code: str, connected_account_id: str) -> dict[str, Any]:
    return {
        "kind": "holdings_review",
        "status": "skipped",
        "reason_code": reason_code,
        "connected_financial_account_id": connected_account_id,
        "proposals": 0,
        "orders_submitted": 0,
    }


def _audit_payload(record: HoldingsReviewRecord, audit_event_id: str) -> dict:
    states = sorted({proposal["state"] for proposal in record.proposals})
    return {
        "audit_event_id": audit_event_id,
        "platform_account_id": record.platform_account_id,
        "actor_type": "service",
        "actor_id": "stakes-worker",
        "action": "decision.evaluated",
        "object_type": "decision",
        "object_id": record.review_id,
        "outcome": "succeeded",
        "reason_codes": [
            "HOLDINGS_REVIEW_COMPLETED",
            *(f"REPOSITION_STATE_{state}" for state in states),
        ],
        "reason": None,
        "evidence_fingerprint": hashlib.sha256(
            "|".join(
                f"{proposal['id']}:{proposal['state']}" for proposal in record.proposals
            ).encode()
        ).hexdigest(),
        "policy_version": None,
        "policy_evaluated_inputs": {
            "connected_financial_account_id": record.connected_financial_account_id,
            "session_date": record.session_date.isoformat(),
            "proposal_ids": [proposal["id"] for proposal in record.proposals],
        },
        "policy_audit_evidence": None,
        "test_run_id": None,
        "request_metadata": None,
        "idempotency_key": record.review_id,
        "occurred_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "error": None,
    }


def _review_id(
    platform_account_id: str,
    connected_account_id: str,
    session_date: date,
) -> str:
    digest = hashlib.sha256(
        f"{platform_account_id}|{connected_account_id}|{session_date}".encode()
    ).hexdigest()[:16]
    return f"hr-{digest}"


def _proposal_id(
    platform_account_id: str,
    connected_account_id: str,
    session_date: date,
    symbol: str,
) -> str:
    digest = hashlib.sha256(
        f"{platform_account_id}|{connected_account_id}|{session_date}|{symbol}".encode()
    ).hexdigest()[:24]
    return f"rp-{digest}"


def _float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None
