from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Protocol

import psycopg
from fastapi import HTTPException, status
from psycopg.types.json import Jsonb

from app.audit_events import AuditEventRepository, record_audit_event
from app.config import settings
from app.execution_controls import get_execution_controls
from app.identity import get_platform_account, list_connected_accounts
from app.release_gates import _readiness_fingerprint, get_release_gate_readiness
from app.schemas import (
    PilotEnrollmentActivateRequest,
    PilotEnrollmentDeactivateRequest,
    PilotEnrollmentRenewRequest,
    PilotEnrollmentResponse,
    ReleaseGateReadinessResponse,
)


class PilotEnrollmentRepository(Protocol):
    def get_by_id(
        self,
        platform_account_id: str,
        enrollment_id: str,
    ) -> PilotEnrollmentResponse | None: ...

    def get_by_idempotency_key(
        self,
        platform_account_id: str,
        idempotency_key: str,
    ) -> PilotEnrollmentResponse | None: ...

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PilotEnrollmentResponse]: ...

    def create(self, enrollment: PilotEnrollmentResponse) -> None: ...

    def update(self, enrollment: PilotEnrollmentResponse) -> None: ...


class MemoryPilotEnrollmentStore:
    """In-process pilot enrollment store for tests and local auth mode."""

    def __init__(self) -> None:
        self._enrollments: dict[str, PilotEnrollmentResponse] = {}

    def get_by_id(
        self,
        platform_account_id: str,
        enrollment_id: str,
    ) -> PilotEnrollmentResponse | None:
        enrollment = self._enrollments.get(enrollment_id)
        if enrollment is None or enrollment.platform_account_id != platform_account_id:
            return None
        return enrollment

    def get_by_idempotency_key(
        self,
        platform_account_id: str,
        idempotency_key: str,
    ) -> PilotEnrollmentResponse | None:
        return next(
            (
                enrollment
                for enrollment in self._enrollments.values()
                if enrollment.platform_account_id == platform_account_id
                and enrollment.idempotency_key == idempotency_key
            ),
            None,
        )

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PilotEnrollmentResponse]:
        return sorted(
            (
                enrollment
                for enrollment in self._enrollments.values()
                if enrollment.platform_account_id == platform_account_id
            ),
            key=lambda enrollment: (enrollment.created_at, enrollment.id),
            reverse=True,
        )

    def create(self, enrollment: PilotEnrollmentResponse) -> None:
        self._enrollments.setdefault(enrollment.id, enrollment)

    def update(self, enrollment: PilotEnrollmentResponse) -> None:
        current = self._enrollments.get(enrollment.id)
        if current is None or (
            current.platform_account_id != enrollment.platform_account_id
        ):
            return
        self._enrollments[enrollment.id] = enrollment

    def clear(self) -> None:
        self._enrollments.clear()


class PostgresPilotEnrollmentStore:
    """Postgres-backed account-scoped pilot enrollment store."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def get_by_id(
        self,
        platform_account_id: str,
        enrollment_id: str,
    ) -> PilotEnrollmentResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select payload
                    from pilot_enrollments
                    where platform_account_id = %s and id = %s
                    limit 1
                    """,
                    (platform_account_id, enrollment_id),
                )
                row = cursor.fetchone()
        return _from_row(row)

    def get_by_idempotency_key(
        self,
        platform_account_id: str,
        idempotency_key: str,
    ) -> PilotEnrollmentResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select payload
                    from pilot_enrollments
                    where platform_account_id = %s and idempotency_key = %s
                    limit 1
                    """,
                    (platform_account_id, idempotency_key),
                )
                row = cursor.fetchone()
        return _from_row(row)

    def list_for_account(
        self,
        platform_account_id: str,
    ) -> list[PilotEnrollmentResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select payload
                    from pilot_enrollments
                    where platform_account_id = %s
                    order by created_at desc, id desc
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [enrollment for row in rows if (enrollment := _from_row(row))]

    def create(self, enrollment: PilotEnrollmentResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into pilot_enrollments (
                      id,
                      platform_account_id,
                      connected_financial_account_ids,
                      strategy_version_ids,
                      started_at,
                      expires_at,
                      capital_limit_usd,
                      max_strategy_allocation_pct,
                      max_drawdown_pct,
                      approval_fingerprint,
                      activated_by,
                      status,
                      blocker_reason_codes,
                      idempotency_key,
                      last_transition,
                      last_transition_idempotency_key,
                      payload,
                      created_at,
                      updated_at
                    )
                    values (
                      %(id)s,
                      %(platform_account_id)s,
                      %(connected_financial_account_ids)s,
                      %(strategy_version_ids)s,
                      %(started_at)s,
                      %(expires_at)s,
                      %(capital_limit_usd)s,
                      %(max_strategy_allocation_pct)s,
                      %(max_drawdown_pct)s,
                      %(approval_fingerprint)s,
                      %(activated_by)s,
                      %(status)s,
                      %(blocker_reason_codes)s,
                      %(idempotency_key)s,
                      %(last_transition)s,
                      %(last_transition_idempotency_key)s,
                      %(payload)s,
                      %(created_at)s,
                      %(updated_at)s
                    )
                    on conflict (platform_account_id, idempotency_key) do nothing
                    """,
                    _row(enrollment),
                )

    def update(self, enrollment: PilotEnrollmentResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update pilot_enrollments
                    set connected_financial_account_ids =
                            %(connected_financial_account_ids)s,
                        strategy_version_ids = %(strategy_version_ids)s,
                        started_at = %(started_at)s,
                        expires_at = %(expires_at)s,
                        capital_limit_usd = %(capital_limit_usd)s,
                        max_strategy_allocation_pct = %(max_strategy_allocation_pct)s,
                        max_drawdown_pct = %(max_drawdown_pct)s,
                        approval_fingerprint = %(approval_fingerprint)s,
                        activated_by = %(activated_by)s,
                        status = %(status)s,
                        blocker_reason_codes = %(blocker_reason_codes)s,
                        last_transition = %(last_transition)s,
                        last_transition_idempotency_key =
                            %(last_transition_idempotency_key)s,
                        payload = %(payload)s,
                        updated_at = %(updated_at)s
                    where platform_account_id = %(platform_account_id)s and id = %(id)s
                    """,
                    _row(enrollment),
                )

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_store = MemoryPilotEnrollmentStore()
_postgres_store: PostgresPilotEnrollmentStore | None = None


def default_pilot_enrollment_store() -> PilotEnrollmentRepository:
    if settings.pilot_enrollment_store == "memory":
        return _memory_store
    if settings.pilot_enrollment_store != "postgres":
        raise RuntimeError(
            "STAKES_PILOT_ENROLLMENT_STORE must be memory or postgres"
        )

    global _postgres_store
    if _postgres_store is None:
        _postgres_store = PostgresPilotEnrollmentStore(settings.database_url)
    return _postgres_store


def reset_pilot_enrollment_store() -> None:
    _memory_store.clear()


def _now() -> datetime:
    return datetime.now(UTC)


def _enrollment_id(platform_account_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(
        f"{platform_account_id}|{idempotency_key}".encode()
    ).hexdigest()[:24]
    return f"pilot-{digest}"


def _row(enrollment: PilotEnrollmentResponse) -> dict[str, object]:
    payload = enrollment.model_dump(mode="json")
    return {
        "id": enrollment.id,
        "platform_account_id": enrollment.platform_account_id,
        "connected_financial_account_ids": Jsonb(
            enrollment.connected_financial_account_ids
        ),
        "strategy_version_ids": Jsonb(enrollment.strategy_version_ids),
        "started_at": enrollment.started_at,
        "expires_at": enrollment.expires_at,
        "capital_limit_usd": enrollment.capital_limit_usd,
        "max_strategy_allocation_pct": enrollment.max_strategy_allocation_pct,
        "max_drawdown_pct": enrollment.max_drawdown_pct,
        "approval_fingerprint": enrollment.approval_fingerprint,
        "activated_by": enrollment.activated_by,
        "status": enrollment.status,
        "blocker_reason_codes": Jsonb(enrollment.blocker_reason_codes),
        "idempotency_key": enrollment.idempotency_key,
        "last_transition": enrollment.last_transition,
        "last_transition_idempotency_key": enrollment.last_transition_idempotency_key,
        "payload": Jsonb(payload),
        "created_at": enrollment.created_at,
        "updated_at": enrollment.updated_at,
    }


def _from_row(row: tuple[object, ...] | None) -> PilotEnrollmentResponse | None:
    if row is None or not isinstance(row[0], dict):
        return None
    return PilotEnrollmentResponse.model_validate(row[0])


def _blocked_detail(code: str, reason_codes: list[str]) -> dict[str, object]:
    return {
        "code": code,
        "message": "Pilot enrollment activation is blocked.",
        "reason_codes": sorted(set(reason_codes)),
    }


def _validate_activation(
    request: PilotEnrollmentActivateRequest,
    readiness: ReleaseGateReadinessResponse,
) -> str:
    if readiness.status != "ready" or any(
        check.decision != "pass" for check in readiness.checks
    ):
        reasons = [
            reason_code
            for check in readiness.checks
            if check.decision == "fail"
            for reason_code in check.reason_codes
        ]
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_RELEASE_GATES_BLOCKED", reasons),
        )
    approval = readiness.approval
    if (
        approval.status != "approved"
        or not approval.evidence_fingerprint
        or not approval.audit_event_id
        or len(approval.evidence_fingerprint) != 64
        or approval.evidence_fingerprint
        != _readiness_fingerprint(readiness.scope, readiness.checks)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_APPROVAL_REQUIRED", [
                "PILOT_APPROVAL_REQUIRED"
            ]),
        )

    scope = readiness.scope
    requested_accounts = set(request.connected_financial_account_ids)
    requested_strategies = set(request.strategy_version_ids)
    if not requested_accounts.issubset(scope.account_ids):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_SCOPE_OUT_OF_RANGE", [
                "PILOT_ACCOUNT_SCOPE_OUT_OF_RANGE"
            ]),
        )
    if not requested_strategies.issubset(scope.strategy_ids):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_SCOPE_OUT_OF_RANGE", [
                "PILOT_STRATEGY_SCOPE_OUT_OF_RANGE"
            ]),
        )
    if request.capital_limit_usd > scope.max_capital_usd:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_CAPITAL_LIMIT_EXCEEDED", [
                "PILOT_CAPITAL_LIMIT_EXCEEDED"
            ]),
        )
    if request.max_strategy_allocation_pct > scope.max_strategy_allocation_pct:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_RISK_LIMIT_EXCEEDED", [
                "PILOT_ALLOCATION_LIMIT_EXCEEDED"
            ]),
        )
    if request.max_drawdown_pct > scope.max_strategy_drawdown_pct:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_RISK_LIMIT_EXCEEDED", [
                "PILOT_DRAWDOWN_LIMIT_EXCEEDED"
            ]),
        )

    now = _now()
    if request.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=_blocked_detail("PILOT_EXPIRY_INVALID", ["PILOT_EXPIRY_IN_PAST"]),
        )
    if request.expires_at > now + timedelta(days=scope.duration_days):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_EXPIRY_OUT_OF_RANGE", [
                "PILOT_EXPIRY_EXCEEDS_APPROVED_DURATION"
            ]),
        )
    return approval.evidence_fingerprint


def ensure_pilot_action_allowed(
    platform_account_id: str,
    *,
    connected_financial_account_id: str,
    strategy_version_id: str,
    capital_limit_usd: float | None = None,
    strategy_allocation_pct: float | None = None,
    drawdown_pct: float | None = None,
    store: PilotEnrollmentRepository | None = None,
) -> PilotEnrollmentResponse:
    """Validate every durable gate before a live pilot action is attempted."""
    active_store = store or default_pilot_enrollment_store()
    now = _now()
    enrollments = active_store.list_for_account(platform_account_id)
    expired_enrollment_found = False
    for enrollment in enrollments:
        if enrollment.status == "active" and enrollment.expires_at <= now:
            expired_enrollment_found = True
            expire_pilot_enrollment(
                platform_account_id,
                enrollment.id,
                now=now,
                store=active_store,
            )

    active_enrollments = [
        enrollment
        for enrollment in active_store.list_for_account(platform_account_id)
        if enrollment.status == "active"
    ]
    if not active_enrollments:
        reason = (
            "PILOT_ENROLLMENT_EXPIRED"
            if expired_enrollment_found
            or any(enrollment.status == "expired" for enrollment in enrollments)
            else "PILOT_ENROLLMENT_REQUIRED"
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_ACTION_BLOCKED", [reason]),
        )

    account_matches = [
        enrollment
        for enrollment in active_enrollments
        if connected_financial_account_id
        in enrollment.connected_financial_account_ids
    ]
    if not account_matches:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail(
                "PILOT_ACTION_BLOCKED",
                ["PILOT_ACCOUNT_SCOPE_OUT_OF_RANGE"],
            ),
        )
    enrollment = next(
        (
            item
            for item in account_matches
            if strategy_version_id in item.strategy_version_ids
        ),
        None,
    )
    if enrollment is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail(
                "PILOT_ACTION_BLOCKED",
                ["PILOT_STRATEGY_SCOPE_OUT_OF_RANGE"],
            ),
        )

    account = get_platform_account(platform_account_id)
    if account.kill_switch != "inactive":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_ACTION_BLOCKED", ["KILL_SWITCH_ARMED"]),
        )

    connected_account = next(
        (
            item
            for item in list_connected_accounts(platform_account_id)
            if item.id == connected_financial_account_id
        ),
        None,
    )
    if connected_account is None:
        reason_codes = ["PILOT_CONNECTED_ACCOUNT_NOT_FOUND"]
    else:
        reason_codes = []
        if connected_account.kind != "live_executable":
            reason_codes.append("PILOT_LIVE_ACCOUNT_REQUIRED")
        if connected_account.status != "active":
            reason_codes.append("PILOT_ACCOUNT_INACTIVE")
        if connected_account.freshness != "fresh":
            reason_codes.append("PILOT_ACCOUNT_DATA_NOT_FRESH")
        if connected_account.reconciliation_status != "reconciled":
            reason_codes.append("PILOT_RECONCILIATION_BLOCKED")
        if connected_account.sync_status != "synced":
            reason_codes.append("PILOT_ACCOUNT_SYNC_NOT_CURRENT")

    controls = get_execution_controls(platform_account_id)
    if controls.kill_switch != "inactive":
        reason_codes.append("KILL_SWITCH_ARMED")
    if controls.reconciliation.status != "reconciled":
        reason_codes.append("PILOT_RECONCILIATION_BLOCKED")

    readiness = get_release_gate_readiness(platform_account_id)
    current_fingerprint = _readiness_fingerprint(readiness.scope, readiness.checks)
    if readiness.status != "ready":
        reason_codes.extend(
            reason_code
            for check in readiness.checks
            if check.decision == "fail"
            for reason_code in check.reason_codes
        )
    approval = readiness.approval
    if (
        approval.status != "approved"
        or approval.evidence_fingerprint != current_fingerprint
        or enrollment.approval_fingerprint != current_fingerprint
    ):
        reason_codes.append("PILOT_RELEASE_EVIDENCE_STALE")
    if connected_financial_account_id not in readiness.scope.account_ids:
        reason_codes.append("PILOT_ACCOUNT_SCOPE_OUT_OF_RANGE")
    if strategy_version_id not in readiness.scope.strategy_ids:
        reason_codes.append("PILOT_STRATEGY_SCOPE_OUT_OF_RANGE")

    if (
        capital_limit_usd is not None
        and capital_limit_usd > enrollment.capital_limit_usd
    ):
        reason_codes.append("PILOT_CAPITAL_LIMIT_EXCEEDED")
    if (
        strategy_allocation_pct is not None
        and strategy_allocation_pct > enrollment.max_strategy_allocation_pct
    ):
        reason_codes.append("PILOT_ALLOCATION_LIMIT_EXCEEDED")
    if drawdown_pct is not None and drawdown_pct > enrollment.max_drawdown_pct:
        reason_codes.append("PILOT_DRAWDOWN_LIMIT_EXCEEDED")

    if reason_codes:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_ACTION_BLOCKED", reason_codes),
        )
    return enrollment


def activate_pilot_enrollment(
    platform_account_id: str,
    request: PilotEnrollmentActivateRequest,
    *,
    actor_user_id: str,
    store: PilotEnrollmentRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PilotEnrollmentResponse:
    active_store = store or default_pilot_enrollment_store()
    existing = active_store.get_by_idempotency_key(
        platform_account_id,
        request.idempotency_key,
    )
    if existing is not None:
        return existing

    readiness = get_release_gate_readiness(platform_account_id)
    approval_fingerprint = _validate_activation(request, readiness)
    now = _now()
    enrollment = PilotEnrollmentResponse(
        id=_enrollment_id(platform_account_id, request.idempotency_key),
        platform_account_id=platform_account_id,
        connected_financial_account_ids=list(
            request.connected_financial_account_ids
        ),
        strategy_version_ids=list(request.strategy_version_ids),
        started_at=now,
        expires_at=request.expires_at,
        capital_limit_usd=request.capital_limit_usd,
        max_strategy_allocation_pct=request.max_strategy_allocation_pct,
        max_drawdown_pct=request.max_drawdown_pct,
        approval_fingerprint=approval_fingerprint,
        activated_by=actor_user_id,
        status="active",
        idempotency_key=request.idempotency_key,
        last_transition="activated",
        last_transition_idempotency_key=request.idempotency_key,
        created_at=now,
        updated_at=now,
    )
    active_store.create(enrollment)
    persisted = active_store.get_by_idempotency_key(
        platform_account_id,
        request.idempotency_key,
    )
    if persisted is None:
        raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
    if persisted.id != enrollment.id:
        return persisted
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="pilot.enrollment_activated",
        object_type="pilot_enrollment",
        object_id=enrollment.id,
        reason_codes=["PILOT_ENROLLMENT_ACTIVATED"],
        reason="Pilot enrollment activated from current approved release evidence.",
        evidence_fingerprint=approval_fingerprint,
        occurred_at=now.isoformat().replace("+00:00", "Z"),
        store=audit_store,
    )
    return persisted


def _not_found(enrollment_id: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="PILOT_ENROLLMENT_NOT_FOUND",
    )


def expire_pilot_enrollment(
    platform_account_id: str,
    enrollment_id: str,
    *,
    now: datetime | None = None,
    store: PilotEnrollmentRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PilotEnrollmentResponse:
    active_store = store or default_pilot_enrollment_store()
    enrollment = active_store.get_by_id(platform_account_id, enrollment_id)
    if enrollment is None:
        raise _not_found(enrollment_id)
    current_time = now or _now()
    if enrollment.status != "active" or enrollment.expires_at > current_time:
        return enrollment

    expired = enrollment.model_copy(
        update={
            "status": "expired",
            "blocker_reason_codes": sorted(
                set(enrollment.blocker_reason_codes)
                | {"PILOT_ENROLLMENT_EXPIRED"}
            ),
            "last_transition": "expired",
            "last_transition_idempotency_key": (
                f"expiry:{enrollment.expires_at.isoformat()}"
            ),
            "updated_at": current_time,
        }
    )
    active_store.update(expired)
    persisted = active_store.get_by_id(platform_account_id, enrollment_id)
    if persisted is None:
        raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="system",
        actor_id="stakes-api",
        action="pilot.enrollment_expired",
        object_type="pilot_enrollment",
        object_id=enrollment.id,
        reason_codes=["PILOT_ENROLLMENT_EXPIRED"],
        reason="Pilot enrollment expired at its configured expiry time.",
        evidence_fingerprint=enrollment.approval_fingerprint,
        occurred_at=current_time.isoformat().replace("+00:00", "Z"),
        store=audit_store,
    )
    return persisted


def deactivate_pilot_enrollment(
    platform_account_id: str,
    enrollment_id: str,
    request: PilotEnrollmentDeactivateRequest,
    *,
    actor_user_id: str,
    store: PilotEnrollmentRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PilotEnrollmentResponse:
    active_store = store or default_pilot_enrollment_store()
    enrollment = active_store.get_by_id(platform_account_id, enrollment_id)
    if enrollment is None:
        raise _not_found(enrollment_id)
    if enrollment.status in {"withdrawn", "expired", "blocked"}:
        return enrollment
    if enrollment.status != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail(
                "PILOT_ENROLLMENT_NOT_ACTIVE",
                ["PILOT_ENROLLMENT_NOT_ACTIVE"],
            ),
        )
    if enrollment.expires_at <= _now():
        return expire_pilot_enrollment(
            platform_account_id,
            enrollment_id,
            store=active_store,
            audit_store=audit_store,
        )

    now = _now()
    withdrawn = enrollment.model_copy(
        update={
            "status": "withdrawn",
            "blocker_reason_codes": sorted(
                set(enrollment.blocker_reason_codes)
                | {"PILOT_ENROLLMENT_WITHDRAWN"}
            ),
            "last_transition": "deactivated",
            "last_transition_idempotency_key": request.idempotency_key,
            "updated_at": now,
        }
    )
    active_store.update(withdrawn)
    persisted = active_store.get_by_id(platform_account_id, enrollment_id)
    if persisted is None:
        raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="pilot.enrollment_deactivated",
        object_type="pilot_enrollment",
        object_id=enrollment.id,
        reason_codes=["PILOT_ENROLLMENT_WITHDRAWN"],
        reason="Pilot enrollment was explicitly deactivated by an administrator.",
        evidence_fingerprint=enrollment.approval_fingerprint,
        occurred_at=now.isoformat().replace("+00:00", "Z"),
        store=audit_store,
    )
    return persisted


def renew_pilot_enrollment(
    platform_account_id: str,
    enrollment_id: str,
    request: PilotEnrollmentRenewRequest,
    *,
    actor_user_id: str,
    store: PilotEnrollmentRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PilotEnrollmentResponse:
    active_store = store or default_pilot_enrollment_store()
    enrollment = active_store.get_by_id(platform_account_id, enrollment_id)
    if enrollment is None:
        raise _not_found(enrollment_id)
    if (
        enrollment.status == "active"
        and enrollment.last_transition == "renewed"
        and enrollment.last_transition_idempotency_key == request.idempotency_key
    ):
        return enrollment
    if enrollment.status == "active" and enrollment.expires_at <= _now():
        enrollment = expire_pilot_enrollment(
            platform_account_id,
            enrollment_id,
            store=active_store,
            audit_store=audit_store,
        )
    if enrollment.status not in {"active", "expired"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail(
                "PILOT_ENROLLMENT_NOT_RENEWABLE",
                ["PILOT_ENROLLMENT_NOT_RENEWABLE"],
            ),
        )

    readiness = get_release_gate_readiness(platform_account_id)
    approval_fingerprint = _validate_activation(
        PilotEnrollmentActivateRequest(
            confirmed=True,
            connected_financial_account_ids=(
                enrollment.connected_financial_account_ids
            ),
            strategy_version_ids=enrollment.strategy_version_ids,
            expires_at=request.expires_at,
            capital_limit_usd=request.capital_limit_usd,
            max_strategy_allocation_pct=request.max_strategy_allocation_pct,
            max_drawdown_pct=request.max_drawdown_pct,
            idempotency_key=request.idempotency_key,
        ),
        readiness,
    )
    now = _now()
    renewed = enrollment.model_copy(
        update={
            "started_at": now,
            "expires_at": request.expires_at,
            "capital_limit_usd": request.capital_limit_usd,
            "max_strategy_allocation_pct": request.max_strategy_allocation_pct,
            "max_drawdown_pct": request.max_drawdown_pct,
            "approval_fingerprint": approval_fingerprint,
            "status": "active",
            "blocker_reason_codes": [],
            "last_transition": "renewed",
            "last_transition_idempotency_key": request.idempotency_key,
            "updated_at": now,
        }
    )
    active_store.update(renewed)
    persisted = active_store.get_by_id(platform_account_id, enrollment_id)
    if persisted is None:
        raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="pilot.enrollment_renewed",
        object_type="pilot_enrollment",
        object_id=enrollment.id,
        reason_codes=["PILOT_ENROLLMENT_RENEWED"],
        reason="Pilot enrollment renewed from fresh approved release evidence.",
        evidence_fingerprint=approval_fingerprint,
        occurred_at=now.isoformat().replace("+00:00", "Z"),
        store=audit_store,
    )
    return persisted


def list_pilot_enrollments(
    platform_account_id: str,
) -> list[PilotEnrollmentResponse]:
    store = default_pilot_enrollment_store()
    enrollments = store.list_for_account(platform_account_id)
    return [
        expire_pilot_enrollment(
            platform_account_id,
            enrollment.id,
            store=store,
        )
        if enrollment.status == "active" and enrollment.expires_at <= _now()
        else enrollment
        for enrollment in enrollments
    ]


def get_pilot_enrollment(
    platform_account_id: str,
    enrollment_id: str,
) -> PilotEnrollmentResponse:
    store = default_pilot_enrollment_store()
    enrollment = store.get_by_id(
        platform_account_id,
        enrollment_id,
    )
    if enrollment is None:
        raise _not_found(enrollment_id)
    if enrollment.status == "active" and enrollment.expires_at <= _now():
        return expire_pilot_enrollment(
            platform_account_id,
            enrollment_id,
            store=store,
        )
    return enrollment
