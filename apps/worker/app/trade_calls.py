from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_market_signals.explanation import (
    ENQUEUE_FAILED,
    explanation_skip_reason,
    mark_explanation_failed,
    mark_explanation_pending,
)
from stakes_market_signals.regime import (
    REGIME_SNAPSHOT_SQL,
    RegimeSnapshot,
    regime_snapshot_from_mapping,
)
from stakes_market_signals.sessions import static_session_rows
from stakes_market_signals.setups import (
    plan_creation_event,
    static_upcoming_sessions,
    trade_plan_record,
)
from stakes_market_signals.trade_call import (
    COHORT_FEATURE_ROWS_SQL,
    INPUT_SNAPSHOTS_SQL,
    LATEST_FEATURE_ROW_SQL,
    AccountInputs,
    LatestQuote,
    SessionClock,
    StoredFeatureRow,
    StoredSnapshot,
    TradeCallComputation,
    TradeCallInputs,
    TradeCallParameters,
    compute_trade_call,
    feature_row_from_mapping,
    latest_quote_url,
    parse_latest_quote,
    reject_trade_call,
    session_clock,
    snapshot_from_mapping,
    trade_call_audit_outcome,
    trade_call_audit_reason_codes,
)
from stakes_market_signals.trade_call import (
    RETRYABLE_VERIFIER_FIELDS as ENGINE_RETRYABLE_VERIFIER_FIELDS,
)
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope
from app.market_calendar import MARKET_TIMEZONE, MarketCalendar
from app.universes import PLATFORM_DEFAULT_UNIVERSE_ID, resolve_universe

TRADE_CALL_JOB_KIND = "verified_trade_call"
SUPPORTED_US_SYMBOL_PATTERN = re.compile(r"^[A-Z]{1,5}$")
RETRYABLE_VERIFIER_FIELDS = ENGINE_RETRYABLE_VERIFIER_FIELDS
VERIFIED_TRADE_CALL_PAYLOAD_FIELDS = frozenset(
    {
        "kind",
        "run_id",
        "ticker",
        "timeframe",
        "strategy_type",
        "minimum_rr",
        "risk_per_trade_pct",
        "max_spread_pct",
        "minimum_liquidity",
        "minimum_dollar_volume",
        "require_human_approval",
        "avoid_earnings_window",
        "retryable_verifier_fields",
        "account_inputs",
        "demo",
        "scan_run_id",
    }
)
SCAN_RUN_ID_PATTERN = re.compile(r"^scan-[a-f0-9]{8,59}$")
TRADE_CALL_READY_LIST_KEY = "system.strategy_alerts"

logger = logging.getLogger(__name__)


class VerifiedTradeCallPayloadError(ValueError):
    """Non-retryable verified trade-call payload validation failure."""


class RetryableTradeCallVerificationError(RuntimeError):
    """Retryable verifier failure caused by transient source fields."""

    def __init__(self, fields: list[str]) -> None:
        self.fields = fields
        super().__init__(
            "Retryable verified trade call verifier fields failed: "
            f"{', '.join(fields)}"
        )


def validate_verified_trade_call_payload(payload: dict[str, Any]) -> None:
    """Validate a typed trade-call payload before worker state changes."""

    unknown_fields = sorted(set(payload) - VERIFIED_TRADE_CALL_PAYLOAD_FIELDS)
    if unknown_fields:
        raise VerifiedTradeCallPayloadError(
            "Verified trade call payload contains unknown fields: "
            + ", ".join(unknown_fields)
        )
    if payload.get("kind") != TRADE_CALL_JOB_KIND:
        raise VerifiedTradeCallPayloadError(
            "Worker job payload is not a verified trade call"
        )
    _required_symbol(payload.get("ticker"))
    _required_str(payload, "run_id")
    _literal(payload, "timeframe", {"swing"})
    _literal(payload, "strategy_type", {"long_only"})
    _positive_float(payload, "minimum_rr", maximum=10)
    _non_negative_float(payload, "risk_per_trade_pct", maximum=10)
    _positive_float(payload, "max_spread_pct", maximum=10)
    _optional_non_negative_int(payload, "minimum_liquidity")
    _optional_non_negative_float(payload, "minimum_dollar_volume")
    require_human_approval = payload.get("require_human_approval", True)
    if not isinstance(require_human_approval, bool):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call require_human_approval must be a boolean"
        )
    if not isinstance(payload.get("avoid_earnings_window", True), bool):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call avoid_earnings_window must be a boolean"
        )
    _retryable_verifier_fields(payload)
    if payload.get("account_inputs") is not None:
        _account_inputs(payload)
    if not isinstance(payload.get("demo", False), bool):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call demo marker must be a boolean"
        )
    _optional_scan_run_id(payload)


def is_verified_trade_call_job(envelope: WorkerJobEnvelope) -> bool:
    return (
        envelope.job_name == "strategy_validation"
        and envelope.payload.get("kind") == TRADE_CALL_JOB_KIND
    )


def build_verified_trade_call_job_result(
    envelope: WorkerJobEnvelope,
) -> dict[str, Any]:
    """Validate-only result used when no compute handler is configured."""

    _require_trade_call_envelope(envelope)
    validate_verified_trade_call_payload(envelope.payload)
    parameters = trade_call_parameters_from_payload(envelope.payload)
    retryable_verifier_fields = _retryable_verifier_fields(envelope.payload)
    if retryable_verifier_fields:
        raise RetryableTradeCallVerificationError(retryable_verifier_fields)

    return {
        "kind": TRADE_CALL_JOB_KIND,
        "run_id": _required_str(envelope.payload, "run_id"),
        "ticker": parameters.ticker,
        "timeframe": parameters.timeframe,
        "strategy_type": parameters.strategy_type,
        "status": "validated",
        "request": _request_summary(parameters),
        "result_summary": {
            "trade_call_status": "worker_validated",
            "paper_execution": "disabled",
            "human_approval_required": (
                "yes" if parameters.require_human_approval else "no"
            ),
        },
    }


def trade_call_parameters_from_payload(payload: dict[str, Any]) -> TradeCallParameters:
    minimum_dollar_volume = _optional_non_negative_float(
        payload, "minimum_dollar_volume"
    )
    return TradeCallParameters(
        ticker=_required_symbol(payload.get("ticker")),
        timeframe=_literal(payload, "timeframe", {"swing"}),
        strategy_type=_literal(payload, "strategy_type", {"long_only"}),
        minimum_rr=_positive_float(payload, "minimum_rr"),
        risk_per_trade_pct=_non_negative_float(payload, "risk_per_trade_pct"),
        max_spread_pct=_positive_float(payload, "max_spread_pct"),
        minimum_dollar_volume=minimum_dollar_volume,
        minimum_liquidity=_optional_non_negative_int(payload, "minimum_liquidity"),
        require_human_approval=bool(payload.get("require_human_approval", True)),
        avoid_earnings_window=bool(payload.get("avoid_earnings_window", True)),
    )


class TradeCallMarketInputs(Protocol):
    def latest_feature_row(self, symbol: str) -> StoredFeatureRow | None: ...

    def snapshots(
        self, snapshot_hashes: Sequence[str]
    ) -> dict[str, StoredSnapshot]: ...

    def cohort_feature_rows(
        self,
        session_date: str,
        feed: str,
        symbols: Sequence[str],
        *,
        provider: str,
        adjustment: str,
    ) -> list[StoredFeatureRow]: ...


class RegimeReader(Protocol):
    def regime(self, session_date: str) -> RegimeSnapshot | None: ...


class PostgresRegimeReader:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def regime(self, session_date: str) -> RegimeSnapshot | None:
        connection_scope = (
            self.pool.connection()
            if self.pool is not None
            else psycopg.connect(self.database_url, connect_timeout=2)
        )
        with connection_scope as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    REGIME_SNAPSHOT_SQL, (date.fromisoformat(session_date),)
                )
                row = cursor.fetchone()
        return regime_snapshot_from_mapping(row) if row is not None else None


class LatestQuoteGateway(Protocol):
    def fetch_latest_quote(self, symbol: str) -> LatestQuote: ...


class TradeCallResultStore(Protocol):
    def persist(
        self,
        envelope: WorkerJobEnvelope,
        computation: TradeCallComputation,
    ) -> None: ...

    def notify_ready(
        self,
        envelope: WorkerJobEnvelope,
        payload: dict[str, Any],
    ) -> bool: ...

    def replace_trade_call(
        self,
        envelope: WorkerJobEnvelope,
        expected: dict[str, Any],
        replacement: dict[str, Any],
    ) -> bool: ...


@dataclass
class MemoryTradeCallMarketInputs:
    rows: dict[str, StoredFeatureRow] = field(default_factory=dict)
    stored_snapshots: dict[str, StoredSnapshot] = field(default_factory=dict)

    def latest_feature_row(self, symbol: str) -> StoredFeatureRow | None:
        return self.rows.get(symbol)

    def snapshots(self, snapshot_hashes: Sequence[str]) -> dict[str, StoredSnapshot]:
        return {
            key: self.stored_snapshots[key]
            for key in snapshot_hashes
            if key in self.stored_snapshots
        }

    def cohort_feature_rows(
        self,
        session_date: str,
        feed: str,
        symbols: Sequence[str],
        *,
        provider: str,
        adjustment: str,
    ) -> list[StoredFeatureRow]:
        wanted = set(symbols)
        return [
            row
            for symbol, row in sorted(self.rows.items())
            if symbol in wanted
            and row.session_date == session_date
            and row.feed == feed
            and row.provider == provider
            and row.adjustment == adjustment
            and row.data_status == "fresh"
        ]


class PostgresTradeCallMarketInputs:
    """Shared feature rows and snapshots, read with the API's queries."""

    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def latest_feature_row(self, symbol: str) -> StoredFeatureRow | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(LATEST_FEATURE_ROW_SQL, (symbol,))
                row = cursor.fetchone()
        return feature_row_from_mapping(row) if row is not None else None

    def snapshots(self, snapshot_hashes: Sequence[str]) -> dict[str, StoredSnapshot]:
        if not snapshot_hashes:
            return {}
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(INPUT_SNAPSHOTS_SQL, (list(snapshot_hashes),))
                rows = cursor.fetchall()
        return {
            snapshot.snapshot_hash: snapshot
            for snapshot in (snapshot_from_mapping(row) for row in rows)
        }

    def cohort_feature_rows(
        self,
        session_date: str,
        feed: str,
        symbols: Sequence[str],
        *,
        provider: str,
        adjustment: str,
    ) -> list[StoredFeatureRow]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    COHORT_FEATURE_ROWS_SQL,
                    (session_date, feed, provider, adjustment, list(symbols)),
                )
                rows = cursor.fetchall()
        return [feature_row_from_mapping(row) for row in rows]

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class UnavailableLatestQuoteGateway:
    def __init__(self, reason: str = "QUOTE_GATEWAY_NOT_CONFIGURED") -> None:
        self.reason = reason

    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        raise ValueError(self.reason)


class AlpacaLatestQuoteGateway:
    """Latest quote from Alpaca market data; records Alpaca's request ID."""

    def fetch_latest_quote(self, symbol: str) -> LatestQuote:
        from app.alpaca import _provider_error_code, _validated_market_data_settings

        settings = _validated_market_data_settings()
        credentials = settings.market_data
        request = Request(
            latest_quote_url(credentials.api_url, symbol, settings.market_data_feed),
            headers=credentials.auth_headers(),
            method="GET",
        )
        try:
            with urlopen(request, timeout=credentials.request_timeout_seconds) as reply:
                request_id = reply.headers.get("X-Request-ID")
                payload = json.load(reply)
        except json.JSONDecodeError as error:
            raise _provider_error_code("ALPACA_QUOTE_RESPONSE_INVALID") from error
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            raise _provider_error_code("ALPACA_QUOTE_PROVIDER_ERROR") from error
        return parse_latest_quote(
            payload,
            symbol=symbol,
            feed=settings.market_data_feed,
            request_id=str(request_id) if request_id else None,
        )


def default_latest_quote_gateway() -> LatestQuoteGateway:
    from app.alpaca import _static_data_enabled

    if _static_data_enabled():
        return UnavailableLatestQuoteGateway("STATIC_QUOTE_NOT_AVAILABLE")
    return AlpacaLatestQuoteGateway()


class MemoryTradeCallResultStore:
    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.audit_events: dict[str, dict[str, Any]] = {}
        self.notifications: list[dict[str, Any]] = []
        self.events: list[str] = []
        self.plans: dict[str, dict[str, Any]] = {}
        self.plan_events: dict[str, dict[str, Any]] = {}

    def persist(
        self,
        envelope: WorkerJobEnvelope,
        computation: TradeCallComputation,
    ) -> None:
        payload = computation.payload
        self.runs[payload["run_id"]] = _decision_run_row(envelope, computation)
        event = trade_call_audit_event(payload)
        self.audit_events.setdefault(event["audit_event_id"], event)
        plan = trade_plan_rows(payload, scan_run_id=_scan_run_id(envelope))
        if plan is not None and plan[0]["id"] not in self.plans:
            record, creation, audit = plan
            self.plans[record["id"]] = record
            self.plan_events.setdefault(creation["id"], creation)
            self.audit_events.setdefault(audit["audit_event_id"], audit)
        self.events.append(f"persist:{payload['run_id']}")

    def notify_ready(
        self,
        envelope: WorkerJobEnvelope,
        payload: dict[str, Any],
    ) -> bool:
        self.notifications.append(trade_call_ready_notification(envelope, payload))
        self.events.append(f"notify:{payload['run_id']}")
        return True

    def replace_trade_call(
        self,
        envelope: WorkerJobEnvelope,
        expected: dict[str, Any],
        replacement: dict[str, Any],
    ) -> bool:
        row = self.runs.get(expected["run_id"])
        if row is None or row["platform_account_id"] != envelope.platform_account_id:
            return False
        if row["decision_payload"]["trade_call"] != expected:
            return False
        row["decision_payload"] = {
            **row["decision_payload"],
            "trade_call": replacement,
        }
        return True


class PostgresTradeCallResultStore:
    """Write ``decision_runs`` and the audit event together, as the API does."""

    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def persist(
        self,
        envelope: WorkerJobEnvelope,
        computation: TradeCallComputation,
    ) -> None:
        row = _decision_run_row(envelope, computation)
        event = trade_call_audit_event(computation.payload)
        # The connection scope commits both writes together or rolls back both.
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into decision_runs (
                      id, platform_account_id, supabase_user_id,
                      supabase_profile_id, connected_broker_account_id,
                      broker_credential_id, credential_source,
                      automation_deployment_id, strategy_version_id, status,
                      signal_time, input_snapshot, decision_payload, created_at
                    )
                    values (
                      %(id)s, %(platform_account_id)s, null, null, null, null,
                      'none', null, null, %(status)s, %(signal_time)s,
                      %(input_snapshot)s, %(decision_payload)s, %(created_at)s
                    )
                    on conflict (id) do update
                    set status = excluded.status,
                        signal_time = excluded.signal_time,
                        input_snapshot = excluded.input_snapshot,
                        decision_payload = excluded.decision_payload
                    """,
                    {
                        **row,
                        "input_snapshot": Jsonb(row["input_snapshot"]),
                        "decision_payload": Jsonb(row["decision_payload"]),
                    },
                )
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
                      'decision.evaluated', null, 'decision.evaluated',
                      'decision', %s, %s, %s
                    )
                    on conflict (id) do nothing
                    """,
                    (
                        event["audit_event_id"],
                        event["platform_account_id"],
                        event["object_id"],
                        Jsonb(event),
                        _parse(event["occurred_at"]),
                    ),
                )
                plan = trade_plan_rows(
                    computation.payload, scan_run_id=_scan_run_id(envelope)
                )
                if plan is not None:
                    _insert_trade_plan(cursor, *plan)

    def notify_ready(
        self,
        envelope: WorkerJobEnvelope,
        payload: dict[str, Any],
    ) -> bool:
        """Best effort; skipped when the requester has no active contact."""

        notification = trade_call_ready_notification(envelope, payload)
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id from subscription_lists
                    where platform_account_id = %s and key = %s
                      and kind = 'system' and status = 'active'
                    """,
                    (notification["platform_account_id"], TRADE_CALL_READY_LIST_KEY),
                )
                list_row = cursor.fetchone()
                cursor.execute(
                    """
                    select id, email_hash, first_name from contacts
                    where platform_account_id = %s and user_id = %s
                      and status = 'active'
                    order by created_at
                    limit 1
                    """,
                    (
                        notification["platform_account_id"],
                        envelope.requested_by_user_id,
                    ),
                )
                contact = cursor.fetchone()
                if list_row is None or contact is None:
                    return False
                notification_id = _new_id()
                cursor.execute(
                    """
                    insert into notifications (
                      id, platform_account_id, contact_id, list_id, category,
                      notification_type, template_key, data, dedupe_key,
                      correlation_id
                    )
                    values (%s, %s, %s, %s, 'strategy_alerts', 'trade_call.ready',
                            'system_notice', %s, %s, %s)
                    on conflict (platform_account_id, dedupe_key) do nothing
                    returning id
                    """,
                    (
                        notification_id,
                        notification["platform_account_id"],
                        contact["id"],
                        list_row["id"],
                        Jsonb(
                            {
                                "title": notification["title"],
                                "body": notification["body"],
                                "recipient_user_id": envelope.requested_by_user_id,
                                "display_name": contact["first_name"],
                            }
                        ),
                        notification["dedupe_key"],
                        envelope.effective_correlation_id,
                    ),
                )
                if cursor.fetchone() is None:
                    return False
                cursor.execute(
                    """
                    insert into notification_deliveries (
                      id, notification_id, platform_account_id, channel, address_hash
                    )
                    values (%s, %s, %s, 'email', %s)
                    """,
                    (
                        _new_id(),
                        notification_id,
                        notification["platform_account_id"],
                        contact["email_hash"],
                    ),
                )
        return True

    def replace_trade_call(
        self,
        envelope: WorkerJobEnvelope,
        expected: dict[str, Any],
        replacement: dict[str, Any],
    ) -> bool:
        """Swap the stored payload only while it still equals ``expected``."""

        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update decision_runs
                    set decision_payload = jsonb_set(
                      decision_payload, '{trade_call}', %s
                    )
                    where platform_account_id = %s and id = %s
                      and decision_payload->'trade_call' = %s
                    """,
                    (
                        Jsonb(replacement),
                        envelope.platform_account_id,
                        expected["run_id"],
                        Jsonb(expected),
                    ),
                )
                return cursor.rowcount == 1

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class VerifiedTradeCallHandler:
    """Compute, verify, and persist a queued verified trade call."""

    def __init__(
        self,
        *,
        inputs: TradeCallMarketInputs,
        quotes: LatestQuoteGateway,
        calendar: MarketCalendar,
        store: TradeCallResultStore,
        max_attempts: int,
        now: Callable[[], datetime] | None = None,
        post_close_delay: timedelta = timedelta(minutes=30),
        regimes: RegimeReader | None = None,
        explanations: (
            Callable[[WorkerJobEnvelope, dict[str, Any]], bool] | None
        ) = None,
    ) -> None:
        self.inputs = inputs
        self.quotes = quotes
        self.calendar = calendar
        self.store = store
        self.max_attempts = max_attempts
        self.now = now or (lambda: datetime.now(UTC))
        self.post_close_delay = post_close_delay
        self.regimes = regimes
        self.explanations = explanations

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        _require_trade_call_envelope(envelope)
        payload = envelope.payload
        validate_verified_trade_call_payload(payload)
        if payload.get("account_inputs") is None:
            raise VerifiedTradeCallPayloadError(
                "Verified trade call payload is missing account_inputs"
            )
        parameters = trade_call_parameters_from_payload(payload)
        account = _account_inputs(payload)
        if payload.get("demo") is True:
            computation = self.reject_demo(envelope, parameters, account)
            self._persist_and_notify(envelope, computation)
            return _job_result(
                computation, parameters, attempts=envelope.attempts + 1
            )
        forced = _retryable_verifier_fields(payload)
        final_attempt = envelope.attempts + 1 >= self.max_attempts
        if forced and not final_attempt:
            raise RetryableTradeCallVerificationError(forced)

        computation = self.compute(
            envelope,
            parameters,
            account,
            forced_failures=tuple(forced),
        )
        retryable = computation.retryable_fields
        if retryable and not final_attempt:
            raise RetryableTradeCallVerificationError(retryable)

        self._persist_and_notify(envelope, computation)
        return _job_result(computation, parameters, attempts=envelope.attempts + 1)

    def reject_demo(
        self,
        envelope: WorkerJobEnvelope,
        parameters: TradeCallParameters,
        account: AccountInputs,
    ) -> TradeCallComputation:
        """Demo calls are fixture-only; the worker never computes them."""

        now = self.now()
        return reject_trade_call(
            TradeCallInputs(
                platform_account_id=envelope.platform_account_id,
                run_id=_required_str(envelope.payload, "run_id"),
                now=now,
                parameters=parameters,
                account=account,
                session=SessionClock(None, None, False),
                feature_row=None,
            ),
            reason="DEMO_QUEUED_UNSUPPORTED",
            issue="Demo trade calls use fixtures in the API and are not computed "
            "by the worker.",
        )

    def _persist_and_notify(
        self,
        envelope: WorkerJobEnvelope,
        computation: TradeCallComputation,
    ) -> None:
        pending = (
            self.explanations is not None
            and explanation_skip_reason(computation.payload) is None
        )
        if pending:
            computation = replace(
                computation, payload=mark_explanation_pending(computation.payload)
            )
        self.store.persist(envelope, computation)
        try:
            self.store.notify_ready(envelope, computation.payload)
        except Exception:
            logger.exception(
                "trade call ready notification failed run_id=%s",
                computation.payload["run_id"],
            )
        if self.explanations is not None:
            try:
                self.explanations(envelope, computation.payload)
            except Exception:
                logger.exception(
                    "trade call explanation enqueue failed run_id=%s",
                    computation.payload["run_id"],
                )
                if pending:
                    self._mark_explanation_failed(envelope, computation.payload)

    def _mark_explanation_failed(
        self,
        envelope: WorkerJobEnvelope,
        payload: dict[str, Any],
    ) -> None:
        """Report the failed enqueue unless a job already replaced the pending state."""

        try:
            self.store.replace_trade_call(
                envelope, payload, mark_explanation_failed(payload, ENQUEUE_FAILED)
            )
        except Exception:
            logger.exception(
                "trade call explanation failure not recorded run_id=%s",
                payload["run_id"],
            )

    def compute(
        self,
        envelope: WorkerJobEnvelope,
        parameters: TradeCallParameters,
        account: AccountInputs,
        *,
        forced_failures: tuple[str, ...] = (),
    ) -> TradeCallComputation:
        now = self.now()
        row = self.inputs.latest_feature_row(parameters.ticker)
        snapshots: dict[str, StoredSnapshot] = {}
        quote: LatestQuote | None = None
        quote_error: str | None = None
        cohort: tuple[StoredFeatureRow, ...] | None = None
        if row is not None:
            hashes = [row.bars_snapshot_hash]
            if row.benchmark_snapshot_hash:
                hashes.append(row.benchmark_snapshot_hash)
            snapshots = self.inputs.snapshots(hashes)
            try:
                cohort = tuple(
                    self.inputs.cohort_feature_rows(
                        row.session_date,
                        row.feed,
                        resolve_universe(PLATFORM_DEFAULT_UNIVERSE_ID),
                        provider=row.provider,
                        adjustment=row.adjustment,
                    )
                )
            except Exception:
                # Cohort read failure degrades to null risk label
                logger.exception(
                    "Cohort read failed for %s session %s; "
                    "continuing with null risk label",
                    parameters.ticker,
                    row.session_date,
                )
                cohort = None
            try:
                quote = self.quotes.fetch_latest_quote(parameters.ticker)
            except Exception as error:
                quote_error = _error_code(error)
        local_today = now.astimezone(MARKET_TIMEZONE).date()
        start = local_today - timedelta(days=14)
        sessions = self.calendar.sessions_between(start, local_today)
        rows = [
            (session.session_date, session.open_at, session.close_at)
            for session in sessions
        ]
        if rows != static_session_rows(start, local_today):
            logger.warning(
                "market calendar provider and static rules disagree "
                "start=%s end=%s; using provider sessions",
                start.isoformat(),
                local_today.isoformat(),
            )
        regime = (
            self.regimes.regime(row.session_date)
            if row is not None and self.regimes is not None
            else None
        )
        return compute_trade_call(
            TradeCallInputs(
                platform_account_id=envelope.platform_account_id,
                run_id=_required_str(envelope.payload, "run_id"),
                now=now,
                parameters=parameters,
                account=account,
                session=session_clock(now, rows, delay=self.post_close_delay),
                feature_row=row,
                snapshots=snapshots,
                quote=quote,
                quote_error=quote_error,
                forced_failures=forced_failures,
                upcoming_sessions=static_upcoming_sessions(now),
                cohort=cohort,
                regime=regime,
            )
        )


def trade_call_audit_event(payload: dict[str, Any]) -> dict[str, Any]:
    """``decision.evaluated`` metadata in the API's audit event shape."""

    outcome = trade_call_audit_outcome(payload)
    occurred_at = payload["created_at"]
    key_parts = [
        payload["platform_account_id"],
        "decision.evaluated",
        "decision",
        payload["run_id"],
        outcome,
        occurred_at,
    ]
    suffix = hashlib.sha256("|".join(key_parts).encode()).hexdigest()[:16]
    return {
        "audit_event_id": f"aud-{suffix}",
        "platform_account_id": payload["platform_account_id"],
        "actor_type": "service",
        "actor_id": "stakes-worker",
        "action": "decision.evaluated",
        "object_type": "decision",
        "object_id": payload["run_id"],
        "outcome": outcome,
        "reason_codes": trade_call_audit_reason_codes(payload),
        "reason": None,
        "evidence_fingerprint": None,
        "policy_version": None,
        "policy_evaluated_inputs": None,
        "policy_audit_evidence": None,
        "test_run_id": None,
        "request_metadata": None,
        "idempotency_key": f"audit:{suffix}",
        "occurred_at": occurred_at,
        "error": None,
    }


def trade_plan_rows(
    payload: dict[str, Any],
    *,
    scan_run_id: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    """Plan, creation event, and ``trade_plan.created`` audit for a BUY_CALL."""

    record = trade_plan_record(payload)
    if record is None:
        return None
    record["scan_run_id"] = scan_run_id
    creation = plan_creation_event(record, payload["current_price"])
    outcome = "succeeded"
    key_parts = [
        record["platform_account_id"],
        "trade_plan.created",
        "trade_plan",
        record["id"],
        outcome,
        record["created_at"],
    ]
    suffix = hashlib.sha256("|".join(key_parts).encode()).hexdigest()[:16]
    audit = {
        "audit_event_id": f"aud-{suffix}",
        "platform_account_id": record["platform_account_id"],
        "actor_type": "service",
        "actor_id": "stakes-worker",
        "action": "trade_plan.created",
        "object_type": "trade_plan",
        "object_id": record["id"],
        "outcome": outcome,
        "reason_codes": [
            creation["reason_code"],
            f"TRADE_PLAN_{record['state']}",
            f"SETUP_{record['setup_type'].upper()}",
            f"EVENT_CHECK_{record['event_check']}",
        ],
        "reason": None,
        "evidence_fingerprint": None,
        "policy_version": None,
        "policy_evaluated_inputs": None,
        "policy_audit_evidence": None,
        "test_run_id": None,
        "request_metadata": None,
        "idempotency_key": f"audit:{suffix}",
        "occurred_at": record["created_at"],
        "error": None,
    }
    return record, creation, audit


def _insert_trade_plan(
    cursor: Any,
    record: dict[str, Any],
    creation: dict[str, Any],
    audit: dict[str, Any],
) -> None:
    cursor.execute(
        """
        insert into trade_plans (
          id, platform_account_id, decision_run_id, scan_run_id, symbol,
          setup_type, trigger, entry_low, entry_high, invalidation_price,
          invalidation_basis, targets, size_hint, event_check, state,
          valid_until, parameters_version, created_at, updated_at
        )
        values (
          %(id)s, %(platform_account_id)s, %(decision_run_id)s, %(scan_run_id)s,
          %(symbol)s, %(setup_type)s, %(trigger)s, %(entry_low)s, %(entry_high)s,
          %(invalidation_price)s, %(invalidation_basis)s, %(targets)s,
          %(size_hint)s, %(event_check)s, %(state)s, %(valid_until)s,
          %(parameters_version)s, %(created_at)s, %(updated_at)s
        )
        on conflict (id) do nothing
        returning id
        """,
        {
            **record,
            "trigger": Jsonb(record["trigger"]),
            "targets": Jsonb(record["targets"]),
            "size_hint": Jsonb(record["size_hint"]),
            "created_at": _parse(record["created_at"]),
            "updated_at": _parse(record["updated_at"]),
        },
    )
    if cursor.fetchone() is None:
        return
    cursor.execute(
        """
        insert into trade_plan_events (
          id, plan_id, platform_account_id, from_state, to_state, reason_code,
          observed_price, observed_at
        )
        values (
          %(id)s, %(plan_id)s, %(platform_account_id)s, %(from_state)s,
          %(to_state)s, %(reason_code)s, %(observed_price)s, %(observed_at)s
        )
        on conflict (id) do nothing
        """,
        {**creation, "observed_at": _parse(creation["observed_at"])},
    )
    cursor.execute(
        """
        insert into audit_events (
          id, platform_account_id, supabase_user_id, supabase_profile_id,
          connected_broker_account_id, broker_credential_id, credential_source,
          event_type, actor_user_id, action, resource_type, resource_id,
          metadata, created_at
        )
        values (
          %s, %s, null, null, null, null, 'none', 'trade_plan.created', null,
          'trade_plan.created', 'trade_plan', %s, %s, %s
        )
        on conflict (id) do nothing
        """,
        (
            audit["audit_event_id"],
            audit["platform_account_id"],
            audit["object_id"],
            Jsonb(audit),
            _parse(audit["occurred_at"]),
        ),
    )


def trade_call_ready_notification(
    envelope: WorkerJobEnvelope,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "platform_account_id": payload["platform_account_id"],
        "recipient_user_id": envelope.requested_by_user_id,
        "dedupe_key": f"trade-call:{payload['run_id']}:ready",
        "title": f"Trade call ready: {payload['ticker']}",
        "body": f"Your {payload['ticker']} trade call is {payload['final_call']}.",
    }


def _decision_run_row(
    envelope: WorkerJobEnvelope,
    computation: TradeCallComputation,
) -> dict[str, Any]:
    payload = computation.payload
    parameters = trade_call_parameters_from_payload(envelope.payload)
    return {
        "id": payload["run_id"],
        "platform_account_id": payload["platform_account_id"],
        "status": _decision_run_status(payload),
        "signal_time": _parse(payload["as_of"]),
        "input_snapshot": {
            "kind": TRADE_CALL_JOB_KIND,
            "request": _request_summary(parameters),
            "market_inputs": computation.input_references,
            "request_key": envelope.request_key,
            "job_id": envelope.job_id,
            "scan_run_id": _scan_run_id(envelope),
        },
        "decision_payload": {"kind": TRADE_CALL_JOB_KIND, "trade_call": payload},
        "created_at": _parse(payload["created_at"]),
    }


def _decision_run_status(payload: dict[str, Any]) -> str:
    if payload["status"] in {"queued", "running", "failed"}:
        return payload["status"]
    if payload["final_call"] in {"BUY_CALL", "SELL_CALL"}:
        return "approved"
    return "rejected"


def _job_result(
    computation: TradeCallComputation,
    parameters: TradeCallParameters,
    *,
    attempts: int,
) -> dict[str, Any]:
    payload = computation.payload
    return {
        "kind": TRADE_CALL_JOB_KIND,
        "run_id": payload["run_id"],
        "ticker": payload["ticker"],
        "timeframe": payload["timeframe"],
        "strategy_type": parameters.strategy_type,
        "status": "completed",
        "final_call": payload["final_call"],
        "verification_status": payload["verification"]["status"],
        "request": _request_summary(parameters),
        "result_summary": {
            "trade_call_status": "persisted",
            "attempts": attempts,
            "failed_fields": sorted(set(computation.failed_fields)),
            "paper_execution": "disabled",
            "human_approval_required": (
                "yes" if parameters.require_human_approval else "no"
            ),
        },
    }


def _request_summary(parameters: TradeCallParameters) -> dict[str, Any]:
    return {
        "ticker": parameters.ticker,
        "timeframe": parameters.timeframe,
        "strategy_type": parameters.strategy_type,
        "minimum_rr": parameters.minimum_rr,
        "risk_per_trade_pct": parameters.risk_per_trade_pct,
        "max_spread_pct": parameters.max_spread_pct,
        "minimum_liquidity": parameters.minimum_liquidity,
        "minimum_dollar_volume": parameters.minimum_dollar_volume,
        "require_human_approval": parameters.require_human_approval,
        "avoid_earnings_window": parameters.avoid_earnings_window,
    }


def _require_trade_call_envelope(envelope: WorkerJobEnvelope) -> None:
    if envelope.job_name != "strategy_validation":
        raise VerifiedTradeCallPayloadError(
            "Verified trade call jobs must use strategy_validation"
        )
    if envelope.payload.get("kind") != TRADE_CALL_JOB_KIND:
        raise VerifiedTradeCallPayloadError(
            "Worker job payload is not a verified trade call"
        )


def _account_inputs(payload: dict[str, Any]) -> AccountInputs:
    raw = payload.get("account_inputs")
    if not isinstance(raw, dict):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call account_inputs must be an object"
        )
    try:
        return AccountInputs.from_payload(raw)
    except ValueError as error:
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call account_inputs are invalid: {error}"
        ) from error


def _error_code(error: Exception) -> str:
    message = str(error)
    if re.fullmatch(r"[A-Z][A-Z0-9_]+", message):
        return message
    return error.__class__.__name__


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _new_id() -> str:
    from stakes_notifications.contacts import new_id

    return new_id()


def _required_str(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload is missing {key}"
        )
    return value.strip()


def _required_symbol(value: object) -> str:
    if not isinstance(value, str):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call payload is missing ticker"
        )
    ticker = value.strip().upper()
    if not SUPPORTED_US_SYMBOL_PATTERN.fullmatch(ticker):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call ticker must be a US equity or ETF"
        )
    return ticker


def _literal(payload: dict[str, Any], key: str, allowed: set[str]) -> str:
    value = _required_str(payload, key)
    if value not in allowed:
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has unsupported {key}"
        )
    return value


def _positive_float(
    payload: dict[str, Any],
    key: str,
    *,
    maximum: float | None = None,
) -> float:
    value = payload.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
        or (maximum is not None and value > maximum)
    ):
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has invalid {key}"
        )
    return float(value)


def _non_negative_float(
    payload: dict[str, Any],
    key: str,
    *,
    maximum: float | None = None,
) -> float:
    value = payload.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value < 0
        or (maximum is not None and value > maximum)
    ):
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has invalid {key}"
        )
    return float(value)


def _optional_non_negative_float(payload: dict[str, Any], key: str) -> float | None:
    if payload.get(key) is None:
        return None
    return _non_negative_float(payload, key)


def _optional_non_negative_int(payload: dict[str, Any], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise VerifiedTradeCallPayloadError(
            f"Verified trade call payload has invalid {key}"
        )
    return value


def _optional_scan_run_id(payload: dict[str, Any]) -> str | None:
    value = payload.get("scan_run_id")
    if value is None:
        return None
    if not isinstance(value, str) or not SCAN_RUN_ID_PATTERN.fullmatch(value):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call scan_run_id is invalid"
        )
    return value


def _scan_run_id(envelope: WorkerJobEnvelope) -> str | None:
    return _optional_scan_run_id(envelope.payload)


def _retryable_verifier_fields(payload: dict[str, Any]) -> list[str]:
    value = payload.get("retryable_verifier_fields", [])
    if value is None:
        return []
    if not isinstance(value, list):
        raise VerifiedTradeCallPayloadError(
            "Verified trade call retryable verifier fields must be a list"
        )

    fields: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise VerifiedTradeCallPayloadError(
                "Verified trade call retryable verifier field must be a string"
            )
        field_name = item.strip()
        if field_name not in RETRYABLE_VERIFIER_FIELDS:
            raise VerifiedTradeCallPayloadError(
                "Verified trade call retryable verifier field is unsupported"
            )
        fields.append(field_name)
    return fields
