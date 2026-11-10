"""Reposition proposals from the holdings review job.

Reading proposals and queueing a review never touch orders. A paper order
preview is built from a proposal only when the user explicitly asks for one,
through the same preview gates as every other paper preview.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from typing import Any, Protocol

import psycopg
import redis
from fastapi import HTTPException
from stakes_portfolio_rules import MARKET_TIMEZONE, feature_is_stale
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import AccountContext, require_current_account_context
from app.audit_events import AuditEventRepository, record_audit_event
from app.config import settings
from app.decisions import build_reposition_decision
from app.order_previews import build_paper_order_preview
from app.portfolio import get_current_portfolio
from app.schemas import (
    CreateHoldingsReviewRequest,
    HoldingsReviewQueuedResponse,
    RepositionPaperPreviewResponse,
    RepositionProposalResponse,
)
from app.strategy_lifecycle import (
    ensure_current_strategy_can_execute,
    strategy_for_execution,
)

HOLDINGS_REVIEW_QUEUE = "stakes:holdings_review"
_PROPOSAL_COLUMNS = (
    "id",
    "platform_account_id",
    "connected_financial_account_id",
    "review_id",
    "session_date",
    "symbol",
    "state",
    "current_weight",
    "target_weight",
    "band_low",
    "band_high",
    "proposed_action",
    "trailing_stop",
    "tax_gate",
    "reason_codes",
    "missing_inputs",
    "status",
    "last_preview_id",
    "created_at",
    "updated_at",
)


class RepositionProposalRepository(Protocol):
    def list(
        self,
        platform_account_id: str,
        *,
        connected_financial_account_id: str | None = None,
        status: str | None = None,
    ) -> list[RepositionProposalResponse]: ...

    def get(
        self,
        platform_account_id: str,
        proposal_id: str,
    ) -> RepositionProposalResponse | None: ...

    def record_preview(
        self,
        platform_account_id: str,
        proposal_id: str,
        preview_id: str,
    ) -> RepositionProposalResponse | None: ...


class HoldingsReviewQueueProducer(Protocol):
    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None: ...


class MemoryRepositionProposalStore:
    def __init__(self) -> None:
        self.proposals: dict[str, RepositionProposalResponse] = {}

    def upsert(self, proposal: RepositionProposalResponse) -> None:
        self.proposals[proposal.proposal_id] = proposal

    def list(
        self,
        platform_account_id: str,
        *,
        connected_financial_account_id: str | None = None,
        status: str | None = None,
    ) -> list[RepositionProposalResponse]:
        return sorted(
            (
                proposal
                for proposal in self.proposals.values()
                if proposal.platform_account_id == platform_account_id
                and (
                    connected_financial_account_id is None
                    or proposal.connected_financial_account_id
                    == connected_financial_account_id
                )
                and (status is None or proposal.status == status)
            ),
            key=lambda proposal: (proposal.session_date, proposal.symbol),
            reverse=True,
        )

    def get(
        self,
        platform_account_id: str,
        proposal_id: str,
    ) -> RepositionProposalResponse | None:
        proposal = self.proposals.get(proposal_id)
        if proposal is None or proposal.platform_account_id != platform_account_id:
            return None
        return proposal

    def record_preview(
        self,
        platform_account_id: str,
        proposal_id: str,
        preview_id: str,
    ) -> RepositionProposalResponse | None:
        proposal = self.get(platform_account_id, proposal_id)
        if proposal is None or proposal.status != "open":
            return None
        previewed = proposal.model_copy(update={"last_preview_id": preview_id})
        self.proposals[proposal_id] = previewed
        return previewed

    def clear(self) -> None:
        self.proposals.clear()


class PostgresRepositionProposalStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def list(
        self,
        platform_account_id: str,
        *,
        connected_financial_account_id: str | None = None,
        status: str | None = None,
    ) -> list[RepositionProposalResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    select {", ".join(_PROPOSAL_COLUMNS)}
                    from reposition_proposals
                    where platform_account_id = %s
                      and (%s::text is null or connected_financial_account_id = %s)
                      and (%s::text is null or status = %s)
                    order by session_date desc, symbol desc
                    limit 500
                    """,
                    (
                        platform_account_id,
                        connected_financial_account_id,
                        connected_financial_account_id,
                        status,
                        status,
                    ),
                )
                rows = cursor.fetchall()
        return [_proposal_from_row(row) for row in rows]

    def get(
        self,
        platform_account_id: str,
        proposal_id: str,
    ) -> RepositionProposalResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    select {", ".join(_PROPOSAL_COLUMNS)}
                    from reposition_proposals
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, proposal_id),
                )
                row = cursor.fetchone()
        return _proposal_from_row(row) if row is not None else None

    def record_preview(
        self,
        platform_account_id: str,
        proposal_id: str,
        preview_id: str,
    ) -> RepositionProposalResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    update reposition_proposals
                    set last_preview_id = %s,
                        updated_at = now()
                    where platform_account_id = %s
                      and id = %s
                      and status = 'open'
                    returning {", ".join(_PROPOSAL_COLUMNS)}
                    """,
                    (preview_id, platform_account_id, proposal_id),
                )
                row = cursor.fetchone()
        return _proposal_from_row(row) if row is not None else None

    def latest_ingested_session(self) -> date | None:
        try:
            with self._connect() as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        select max(session_date)
                        from market_daily_features
                        where platform_account_id is null
                        """
                    )
                    row = cursor.fetchone()
        except (psycopg.Error, RuntimeError, TimeoutError) as error:
            raise HTTPException(
                status_code=503, detail="REPOSITION_STALENESS_CHECK_UNAVAILABLE"
            ) from error
        return row[0] if row else None

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class MemoryHoldingsReviewQueueProducer:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None:
        self.items.append((queue_name, envelope))


class RedisHoldingsReviewQueueProducer:
    def __init__(self, redis_url: str, *, stream_maxlen: int = 10_000) -> None:
        self.redis_url = redis_url
        self.stream_maxlen = stream_maxlen

    def enqueue(self, queue_name: str, envelope: dict[str, Any]) -> None:
        client = redis.Redis.from_url(self.redis_url, decode_responses=True)
        client.xadd(
            queue_name.replace("stakes:", "stakes:stream:", 1),
            {"payload": json.dumps(envelope, sort_keys=True)},
            maxlen=self.stream_maxlen,
            approximate=True,
        )


_memory_reposition_proposal_store = MemoryRepositionProposalStore()
_postgres_reposition_proposal_store: PostgresRepositionProposalStore | None = None
_redis_holdings_review_queue_producer: RedisHoldingsReviewQueueProducer | None = None


def default_reposition_proposal_store() -> RepositionProposalRepository:
    if settings.portfolio_store == "memory":
        return _memory_reposition_proposal_store
    global _postgres_reposition_proposal_store
    if _postgres_reposition_proposal_store is None:
        from app.database import database_pool

        _postgres_reposition_proposal_store = PostgresRepositionProposalStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_reposition_proposal_store


def latest_ingested_session(store: RepositionProposalRepository) -> date | None:
    """Latest completed session with shared feature rows, when the store knows.

    Postgres stores read it from ``market_daily_features`` and fail closed
    with 503 when the read fails; memory stores have no source and return
    ``None``, leaving only the age rule.
    """

    reader = getattr(store, "latest_ingested_session", None)
    return reader() if callable(reader) else None


def market_today() -> date:
    return datetime.now(UTC).astimezone(MARKET_TIMEZONE).date()


def default_holdings_review_queue_producer() -> HoldingsReviewQueueProducer:
    global _redis_holdings_review_queue_producer
    if _redis_holdings_review_queue_producer is None:
        _redis_holdings_review_queue_producer = RedisHoldingsReviewQueueProducer(
            settings.redis_url,
            stream_maxlen=settings.queue_stream_maxlen,
        )
    return _redis_holdings_review_queue_producer


def list_reposition_proposals(
    platform_account_id: str,
    *,
    connected_financial_account_id: str | None = None,
    status: str | None = None,
    store: RepositionProposalRepository | None = None,
) -> list[RepositionProposalResponse]:
    return (store or default_reposition_proposal_store()).list(
        platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        status=status,
    )


def get_reposition_proposal(
    platform_account_id: str,
    proposal_id: str,
    *,
    store: RepositionProposalRepository | None = None,
) -> RepositionProposalResponse:
    proposal = (store or default_reposition_proposal_store()).get(
        platform_account_id, proposal_id
    )
    if proposal is None:
        raise HTTPException(status_code=404, detail="REPOSITION_PROPOSAL_NOT_FOUND")
    return proposal


def enqueue_holdings_review(
    platform_account_id: str,
    request: CreateHoldingsReviewRequest,
    *,
    queue_producer: HoldingsReviewQueueProducer | None = None,
    account_context: AccountContext | None = None,
    today: date | None = None,
) -> HoldingsReviewQueuedResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    if request.session_date is not None:
        try:
            date.fromisoformat(request.session_date)
        except ValueError as error:
            raise HTTPException(
                status_code=422, detail="HOLDINGS_REVIEW_SESSION_DATE_INVALID"
            ) from error
    get_current_portfolio(platform_account_id, request.connected_financial_account_id)

    session_key = (
        request.session_date or (today or datetime.now(UTC).date()).isoformat()
    )
    request_key = (
        f"{platform_account_id}:{request.connected_financial_account_id}:"
        f"{session_key}:holdings_review"
    )
    job_id = f"job-{hashlib.sha256(request_key.encode()).hexdigest()[:16]}"
    trace_id = f"trace-{uuid.uuid4().hex}"
    context_fields = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": context.actor.user_id,
        "trace_id": trace_id,
        "correlation_id": context.correlation_id,
        "environment": context.environment,
        "connected_financial_account_id": request.connected_financial_account_id,
    }
    payload: dict[str, Any] = {
        "connected_financial_account_id": request.connected_financial_account_id
    }
    if request.session_date is not None:
        payload["session_date"] = request.session_date
    envelope = {
        "schema_version": 1,
        "attempts": 0,
        "id": job_id,
        "job_id": job_id,
        "job_name": "holdings_review",
        "queue_name": HOLDINGS_REVIEW_QUEUE,
        **context_fields,
        "context": context_fields,
        "request_key": request_key,
        "payload": payload,
    }
    (queue_producer or default_holdings_review_queue_producer()).enqueue(
        HOLDINGS_REVIEW_QUEUE, envelope
    )
    return HoldingsReviewQueuedResponse(
        platform_account_id=platform_account_id,
        connected_financial_account_id=request.connected_financial_account_id,
        session_date=request.session_date,
        status="queued",
        job_id=job_id,
        queue_name=HOLDINGS_REVIEW_QUEUE,
        request_key=request_key,
        trace_id=trace_id,
        created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )


def create_reposition_paper_preview(
    platform_account_id: str,
    proposal_id: str,
    *,
    store: RepositionProposalRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> RepositionPaperPreviewResponse:
    """Build a paper preview to the proposal's band edge; never submits."""

    active_store = store or default_reposition_proposal_store()
    proposal = get_reposition_proposal(
        platform_account_id, proposal_id, store=active_store
    )
    if proposal.status != "open":
        raise HTTPException(status_code=409, detail="REPOSITION_PROPOSAL_NOT_OPEN")
    if feature_is_stale(
        date.fromisoformat(proposal.session_date),
        reference_session=latest_ingested_session(active_store),
        review_date=market_today(),
    ):
        raise HTTPException(status_code=409, detail="REPOSITION_PROPOSAL_STALE")
    action = proposal.proposed_action
    if action.side is None or action.target_weight_pct is None:
        raise HTTPException(
            status_code=422, detail="REPOSITION_PROPOSAL_NOT_ACTIONABLE"
        )
    try:
        policy = ensure_current_strategy_can_execute(
            platform_account_id,
            f"strat-{proposal.symbol.lower()}-cash",
        )
    except HTTPException as error:
        if error.status_code == 404:
            raise HTTPException(
                status_code=422, detail="REPOSITION_STRATEGY_POLICY_REQUIRED"
            ) from error
        raise
    strategy = strategy_for_execution(policy)
    if strategy.strategy_type != "single_stock_vs_cash":
        raise HTTPException(status_code=422, detail="SINGLE_STOCK_STRATEGY_REQUIRED")
    portfolio = get_current_portfolio(
        platform_account_id, proposal.connected_financial_account_id
    )
    target = round(action.target_weight_pct, 2)
    strategy = strategy.model_copy(
        update={
            "target_stock_allocation_pct": target,
            "target_cash_allocation_pct": round(100 - target, 2),
        }
    )
    decision = build_reposition_decision(
        platform_account_id=platform_account_id,
        proposal_id=proposal.proposal_id,
        strategy=strategy,
        portfolio=portfolio,
        proposed_action=action.side,
        full_exit=proposal.state == "EXIT",
        confidence=strategy.latest_confidence,
    )
    preview = build_paper_order_preview(
        platform_account_id=platform_account_id,
        connected_financial_account_id=proposal.connected_financial_account_id,
        strategy=strategy,
        decision=decision,
        portfolio=portfolio,
        policy=policy,
    )
    if preview.side is not None and preview.side != action.side:
        raise HTTPException(status_code=409, detail="REPOSITION_PROPOSAL_STALE")

    tax_gate_status = proposal.tax_gate.status if proposal.tax_gate else None
    warnings: list[str] = []
    if proposal.tax_gate is not None:
        if proposal.tax_gate.status == "conditional":
            warnings.append("TAX_GATE_CONDITIONAL")
        warnings.extend(
            code
            for code in proposal.tax_gate.reason_codes
            if code in {"WASH_SALE_RISK", "LONG_TERM_WITHIN_30_DAYS"}
        )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="order_preview.created",
        object_type="order_preview",
        object_id=preview.preview_id,
        outcome="succeeded" if preview.status == "approved" else "blocked",
        reason_codes=[
            "REPOSITION_PROPOSAL_PREVIEW",
            *preview.rejection_reasons,
            *warnings,
        ],
        evidence_fingerprint=preview.policy_evidence_fingerprint,
        policy_version=preview.policy_version,
        policy_evaluated_inputs={
            **(preview.policy_evaluated_inputs or {}),
            "reposition_proposal_id": proposal.proposal_id,
            "reposition_state": proposal.state,
            "tax_gate_status": tax_gate_status,
        },
        policy_audit_evidence=(
            tuple(preview.policy_audit_evidence)
            if preview.policy_audit_evidence is not None
            else None
        ),
        occurred_at=preview.created_at,
        store=audit_store,
    )
    if preview.status == "approved":
        proposal = (
            active_store.record_preview(
                platform_account_id, proposal.proposal_id, preview.preview_id
            )
            or proposal
        )
    return RepositionPaperPreviewResponse(
        proposal=proposal,
        preview=preview,
        tax_gate_status=tax_gate_status or "not_applicable",
        warnings=warnings,
    )


def _proposal_from_row(row: tuple[Any, ...]) -> RepositionProposalResponse:
    values = dict(zip(_PROPOSAL_COLUMNS, row, strict=True))
    return RepositionProposalResponse(
        proposal_id=values["id"],
        platform_account_id=values["platform_account_id"],
        connected_financial_account_id=values["connected_financial_account_id"],
        review_id=values["review_id"],
        session_date=values["session_date"].isoformat(),
        symbol=values["symbol"],
        state=values["state"],
        current_weight=float(values["current_weight"]),
        target_weight=_optional_float(values["target_weight"]),
        band_low=_optional_float(values["band_low"]),
        band_high=_optional_float(values["band_high"]),
        proposed_action=values["proposed_action"],
        trailing_stop=_optional_float(values["trailing_stop"]),
        tax_gate=values["tax_gate"],
        reason_codes=list(values["reason_codes"] or []),
        missing_inputs=list(values["missing_inputs"] or []),
        status=values["status"],
        last_preview_id=values["last_preview_id"],
        created_at=_timestamp(values["created_at"]),
        updated_at=_timestamp(values["updated_at"]),
    )


def _optional_float(value: object) -> float | None:
    return float(value) if value is not None else None  # type: ignore[arg-type]


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
