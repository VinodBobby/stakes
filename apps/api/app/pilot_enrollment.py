from __future__ import annotations

import hashlib
import math
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Protocol

import psycopg
from fastapi import HTTPException, status
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.audit_events import AuditEventRepository, record_audit_event
from app.config import settings
from app.execution_controls import get_execution_controls
from app.identity import get_platform_account, list_connected_accounts
from app.portfolio import default_portfolio_snapshot_store
from app.release_gates import _readiness_fingerprint, get_release_gate_readiness
from app.schemas import (
    PilotEnrollmentAccountLimitResponse,
    PilotEnrollmentActivateRequest,
    PilotEnrollmentDeactivateRequest,
    PilotEnrollmentRenewRequest,
    PilotEnrollmentResponse,
    ReleaseGateReadinessResponse,
)

REQUIRED_RELEASE_GATE_CHECK_IDS = frozenset(
    {
        "provider_capability",
        "account_portfolio_truth",
        "strategy_evidence",
        "risk_limits",
        "execution_controls",
        "monitoring_incident_response",
        "rollback_kill_switch",
        "operator_ownership",
    }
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

    def apply_transition(
        self,
        enrollment: PilotEnrollmentResponse,
        *,
        transition: str,
        idempotency_key: str,
        audit_payload: dict[str, object],
        create: bool = False,
        expected_statuses: tuple[str, ...] | None = None,
    ) -> tuple[PilotEnrollmentResponse, bool, dict[str, object]]: ...

    def mark_transition_audited(
        self,
        platform_account_id: str,
        enrollment_id: str,
        transition: str,
        idempotency_key: str,
    ) -> None: ...


class MemoryPilotEnrollmentStore:
    """In-process pilot enrollment store for tests and local auth mode."""

    def __init__(self) -> None:
        self._enrollments: dict[str, PilotEnrollmentResponse] = {}
        self._transitions: dict[
            tuple[str, str, str, str], tuple[dict[str, object], bool]
        ] = {}
        self._lock = RLock()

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
            key=lambda enrollment: (enrollment.updated_at, enrollment.id),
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

    def apply_transition(
        self,
        enrollment: PilotEnrollmentResponse,
        *,
        transition: str,
        idempotency_key: str,
        audit_payload: dict[str, object],
        create: bool = False,
        expected_statuses: tuple[str, ...] | None = None,
    ) -> tuple[PilotEnrollmentResponse, bool, dict[str, object]]:
        with self._lock:
            key = (
                enrollment.platform_account_id,
                enrollment.id,
                transition,
                idempotency_key,
            )
            existing_transition = self._transitions.get(key)
            if existing_transition is not None:
                persisted = self.get_by_id(
                    enrollment.platform_account_id,
                    enrollment.id,
                )
                if persisted is None:
                    raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
                payload, audited = existing_transition
                return persisted, not audited, payload

            persisted = self.get_by_id(
                enrollment.platform_account_id,
                enrollment.id,
            )
            if not create and (
                persisted is None
                or (
                    expected_statuses is not None
                    and persisted.status not in expected_statuses
                )
            ):
                raise _transition_conflict()
            if create:
                self._enrollments.setdefault(enrollment.id, enrollment)
            else:
                self.update(enrollment)
            persisted = self.get_by_id(
                enrollment.platform_account_id,
                enrollment.id,
            )
            if persisted is None:
                raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
            self._transitions[key] = (audit_payload, False)
            return persisted, True, audit_payload

    def mark_transition_audited(
        self,
        platform_account_id: str,
        enrollment_id: str,
        transition: str,
        idempotency_key: str,
    ) -> None:
        key = (platform_account_id, enrollment_id, transition, idempotency_key)
        transition_record = self._transitions.get(key)
        if transition_record is not None:
            payload, _ = transition_record
            self._transitions[key] = (payload, True)

    def clear(self) -> None:
        self._enrollments.clear()
        self._transitions.clear()


class PostgresPilotEnrollmentStore:
    """Postgres-backed account-scoped pilot enrollment store."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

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
                    order by updated_at desc, id desc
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
                      account_limits,
                      approval_fingerprint,
                      release_gate_evidence,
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
                      %(account_limits)s,
                      %(approval_fingerprint)s,
                      %(release_gate_evidence)s,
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
                        account_limits = %(account_limits)s,
                        approval_fingerprint = %(approval_fingerprint)s,
                        release_gate_evidence = %(release_gate_evidence)s,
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

    def apply_transition(
        self,
        enrollment: PilotEnrollmentResponse,
        *,
        transition: str,
        idempotency_key: str,
        audit_payload: dict[str, object],
        create: bool = False,
        expected_statuses: tuple[str, ...] | None = None,
    ) -> tuple[PilotEnrollmentResponse, bool, dict[str, object]]:
        transition_row = {
            "id": _transition_id(
                enrollment.platform_account_id,
                enrollment.id,
                transition,
                idempotency_key,
            ),
            "platform_account_id": enrollment.platform_account_id,
            "enrollment_id": enrollment.id,
            "transition": transition,
            "idempotency_key": idempotency_key,
            "audit_event_id": str(audit_payload["audit_event_id"]),
            "audit_recorded": False,
            "audit_payload": Jsonb(audit_payload),
        }
        with self._connect() as connection:
            with connection.cursor() as cursor:
                locked_enrollment: PilotEnrollmentResponse | None = None
                if not create:
                    cursor.execute(
                        """
                        select payload
                        from pilot_enrollments
                        where platform_account_id = %s and id = %s
                        for update
                        """,
                        (enrollment.platform_account_id, enrollment.id),
                    )
                    locked_enrollment = _from_row(cursor.fetchone())
                    if locked_enrollment is None:
                        raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
                if create:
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
                          account_limits,
                          approval_fingerprint,
                          release_gate_evidence,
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
                          %(account_limits)s,
                          %(approval_fingerprint)s,
                          %(release_gate_evidence)s,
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
                cursor.execute(
                    """
                    insert into pilot_enrollment_transitions (
                      id,
                      platform_account_id,
                      enrollment_id,
                      transition,
                      idempotency_key,
                      audit_event_id,
                      audit_recorded,
                      audit_payload
                    )
                    values (
                      %(id)s,
                      %(platform_account_id)s,
                      %(enrollment_id)s,
                      %(transition)s,
                      %(idempotency_key)s,
                      %(audit_event_id)s,
                      %(audit_recorded)s,
                      %(audit_payload)s
                    )
                    on conflict (
                      platform_account_id, enrollment_id, transition, idempotency_key
                    ) do nothing
                    returning audit_payload, audit_recorded
                    """,
                    transition_row,
                )
                inserted = cursor.fetchone()
                if inserted is None:
                    cursor.execute(
                        """
                        select audit_payload, audit_recorded
                        from pilot_enrollment_transitions
                        where platform_account_id = %s
                          and enrollment_id = %s
                          and transition = %s
                          and idempotency_key = %s
                        limit 1
                        """,
                        (
                            enrollment.platform_account_id,
                            enrollment.id,
                            transition,
                            idempotency_key,
                        ),
                    )
                    transition_row_result = cursor.fetchone()
                else:
                    transition_row_result = inserted
                if transition_row_result is None:
                    raise RuntimeError("PILOT_ENROLLMENT_TRANSITION_PERSISTENCE_FAILED")
                if inserted is not None and not create:
                    if locked_enrollment is None:
                        raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
                    if (
                        expected_statuses is not None
                        and locked_enrollment.status not in expected_statuses
                    ):
                        raise _transition_conflict()
                    cursor.execute(
                        """
                        update pilot_enrollments
                        set connected_financial_account_ids =
                                %(connected_financial_account_ids)s,
                            strategy_version_ids = %(strategy_version_ids)s,
                            started_at = %(started_at)s,
                            expires_at = %(expires_at)s,
                            capital_limit_usd = %(capital_limit_usd)s,
                            max_strategy_allocation_pct =
                                %(max_strategy_allocation_pct)s,
                            max_drawdown_pct = %(max_drawdown_pct)s,
                            account_limits = %(account_limits)s,
                            approval_fingerprint = %(approval_fingerprint)s,
                            release_gate_evidence = %(release_gate_evidence)s,
                            activated_by = %(activated_by)s,
                            status = %(status)s,
                            blocker_reason_codes = %(blocker_reason_codes)s,
                            last_transition = %(last_transition)s,
                            last_transition_idempotency_key =
                                %(last_transition_idempotency_key)s,
                            payload = %(payload)s,
                            updated_at = %(updated_at)s
                        where platform_account_id = %(platform_account_id)s
                          and id = %(id)s
                          and status = %(expected_status)s
                          and expires_at is not distinct from %(expected_expires_at)s
                          and last_transition_idempotency_key is not distinct from
                              %(expected_last_transition_idempotency_key)s
                        returning id
                        """,
                        {
                            **_row(enrollment),
                            "expected_status": locked_enrollment.status,
                            "expected_expires_at": locked_enrollment.expires_at,
                            "expected_last_transition_idempotency_key": (
                                locked_enrollment.last_transition_idempotency_key
                            ),
                        },
                    )
                    if cursor.fetchone() is None:
                        raise _transition_conflict()
                cursor.execute(
                    """
                    select payload
                    from pilot_enrollments
                    where platform_account_id = %s and id = %s
                    limit 1
                    """,
                    (enrollment.platform_account_id, enrollment.id),
                )
                enrollment_row = cursor.fetchone()
        persisted = _from_row(enrollment_row)
        if persisted is None:
            raise RuntimeError("PILOT_ENROLLMENT_PERSISTENCE_FAILED")
        payload = transition_row_result[0]
        if not isinstance(payload, dict):
            payload = audit_payload
        return persisted, not bool(transition_row_result[1]), payload

    def mark_transition_audited(
        self,
        platform_account_id: str,
        enrollment_id: str,
        transition: str,
        idempotency_key: str,
    ) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update pilot_enrollment_transitions
                    set audit_recorded = true
                    where platform_account_id = %s
                      and enrollment_id = %s
                      and transition = %s
                      and idempotency_key = %s
                    """,
                    (
                        platform_account_id,
                        enrollment_id,
                        transition,
                        idempotency_key,
                    ),
                )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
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
        from app.database import database_pool

        _postgres_store = PostgresPilotEnrollmentStore(
            settings.database_url, pool=database_pool
        )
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


def _transition_id(
    platform_account_id: str,
    enrollment_id: str,
    transition: str,
    idempotency_key: str,
) -> str:
    digest = hashlib.sha256(
        f"{platform_account_id}|{enrollment_id}|{transition}|{idempotency_key}".encode()
    ).hexdigest()[:32]
    return f"pilot-transition-{digest}"


def _expiry_idempotency_key(expires_at: datetime) -> str:
    normalized = expires_at
    if normalized.tzinfo is None:
        normalized = normalized.replace(tzinfo=UTC)
    return f"expiry:{normalized.astimezone(UTC).isoformat().replace('+00:00', 'Z')}"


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
        "account_limits": Jsonb(
            [item.model_dump(mode="json") for item in enrollment.account_limits]
        ),
        "approval_fingerprint": enrollment.approval_fingerprint,
        "release_gate_evidence": Jsonb(
            enrollment.release_gate_evidence.model_dump(mode="json")
            if enrollment.release_gate_evidence is not None
            else None
        ),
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


def _transition_conflict() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=_blocked_detail(
            "PILOT_ENROLLMENT_TRANSITION_CONFLICT",
            ["PILOT_ENROLLMENT_STATE_CHANGED"],
        ),
    )


def _transition_audit_payload(
    *,
    platform_account_id: str,
    enrollment_id: str,
    action: str,
    actor_type: str,
    actor_id: str,
    reason_codes: list[str],
    reason: str,
    evidence_fingerprint: str,
    occurred_at: datetime,
) -> dict[str, object]:
    occurred_at_value = occurred_at.isoformat().replace("+00:00", "Z")
    audit_suffix = hashlib.sha256(
        "|".join(
            (
                platform_account_id,
                action,
                "pilot_enrollment",
                enrollment_id,
                "succeeded",
                occurred_at_value,
            )
        ).encode()
    ).hexdigest()[:16]
    return {
        "audit_event_id": f"aud-{audit_suffix}",
        "platform_account_id": platform_account_id,
        "action": action,
        "object_type": "pilot_enrollment",
        "object_id": enrollment_id,
        "actor_type": actor_type,
        "actor_id": actor_id,
        "reason_codes": reason_codes,
        "reason": reason,
        "evidence_fingerprint": evidence_fingerprint,
        "occurred_at": occurred_at_value,
    }


def _complete_transition(
    store: PilotEnrollmentRepository,
    enrollment: PilotEnrollmentResponse,
    *,
    transition: str,
    idempotency_key: str,
    audit_payload: dict[str, object],
    audit_store: AuditEventRepository | None,
    create: bool = False,
) -> PilotEnrollmentResponse:
    persisted, audit_pending, stored_payload = store.apply_transition(
        enrollment,
        transition=transition,
        idempotency_key=idempotency_key,
        audit_payload=audit_payload,
        create=create,
        expected_statuses=(
            None
            if create
            else {
                "expired": ("active",),
                "deactivated": ("active",),
                "renewed": ("active", "expired"),
            }.get(transition)
        ),
    )
    if audit_pending:
        record_audit_event(
            platform_account_id=str(stored_payload["platform_account_id"]),
            actor_type=str(stored_payload["actor_type"]),  # type: ignore[arg-type]
            actor_id=str(stored_payload["actor_id"]),
            action=str(stored_payload["action"]),  # type: ignore[arg-type]
            object_type=str(stored_payload["object_type"]),  # type: ignore[arg-type]
            object_id=str(stored_payload["object_id"]),
            reason_codes=list(stored_payload["reason_codes"]),  # type: ignore[arg-type]
            reason=str(stored_payload["reason"]),
            evidence_fingerprint=str(stored_payload["evidence_fingerprint"]),
            occurred_at=str(stored_payload["occurred_at"]),
            store=audit_store,
        )
        store.mark_transition_audited(
            persisted.platform_account_id,
            persisted.id,
            transition,
            idempotency_key,
        )
    return persisted


def _validate_activation(
    request: PilotEnrollmentActivateRequest,
    readiness: ReleaseGateReadinessResponse,
) -> tuple[str, list[PilotEnrollmentAccountLimitResponse]]:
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
    selected_capital_limits = [
        capital_limit
        for capital_limit in scope.capital_limits
        if capital_limit.connected_financial_account_id in requested_accounts
    ]
    if len(selected_capital_limits) != len(requested_accounts):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_SCOPE_OUT_OF_RANGE", [
                "PILOT_ACCOUNT_CAPITAL_LIMIT_MISSING"
            ]),
        )
    selected_max_capital = round(
        sum(item.max_capital_usd for item in selected_capital_limits),
        2,
    )
    if request.capital_limit_usd > selected_max_capital:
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
    account_limits = [
        PilotEnrollmentAccountLimitResponse(
            connected_financial_account_id=item.connected_financial_account_id,
            max_capital_usd=min(request.capital_limit_usd, item.max_capital_usd),
            max_strategy_allocation_pct=request.max_strategy_allocation_pct,
            max_drawdown_pct=request.max_drawdown_pct,
        )
        for item in selected_capital_limits
    ]
    return approval.evidence_fingerprint, account_limits


def ensure_pilot_action_allowed(
    platform_account_id: str,
    *,
    connected_financial_account_id: str,
    strategy_version_id: str,
    capital_limit_usd: float | None = None,
    notional_limit_usd: float | None = None,
    order_notional_limit_usd: float | None = None,
    daily_notional_limit_usd: float | None = None,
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

    account_limit = next(
        (
            item
            for item in enrollment.account_limits
            if item.connected_financial_account_id == connected_financial_account_id
        ),
        None,
    )
    account_capital_limit = (
        account_limit.max_capital_usd
        if account_limit is not None
        else enrollment.capital_limit_usd
    )
    account_allocation_limit = (
        account_limit.max_strategy_allocation_pct
        if account_limit is not None
        else enrollment.max_strategy_allocation_pct
    )
    account_drawdown_limit = (
        account_limit.max_drawdown_pct
        if account_limit is not None
        else enrollment.max_drawdown_pct
    )

    portfolio_snapshot = default_portfolio_snapshot_store().get_snapshot(
        platform_account_id,
        connected_financial_account_id,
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
    if portfolio_snapshot is None or (
        portfolio_snapshot.freshness_status != "fresh"
        or portfolio_snapshot.reconciliation_status != "reconciled"
        or portfolio_snapshot.sync_status not in {"succeeded", "synced"}
    ):
        reason_codes.append("PILOT_RECONCILIATION_BLOCKED")

    controls = get_execution_controls(platform_account_id)
    if controls.kill_switch != "inactive":
        reason_codes.append("KILL_SWITCH_ARMED")
    if controls.reconciliation.status != "reconciled":
        reason_codes.append("PILOT_RECONCILIATION_BLOCKED")
    if not controls.live_execution_enabled:
        reason_codes.append("LIVE_EXECUTION_DISABLED")
    if controls.selected_environment != "live":
        reason_codes.append("LIVE_ENVIRONMENT_NOT_SELECTED")
    if account_limit is None:
        reason_codes.append("PILOT_ACCOUNT_LIMIT_MISSING")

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
    reason_codes.extend(
        _persisted_release_gate_reason_codes(
            enrollment.release_gate_evidence,
            readiness,
            expected_fingerprint=current_fingerprint,
            connected_financial_account_id=connected_financial_account_id,
            strategy_version_id=strategy_version_id,
        )
    )
    if connected_financial_account_id not in readiness.scope.account_ids:
        reason_codes.append("PILOT_ACCOUNT_SCOPE_OUT_OF_RANGE")
    if strategy_version_id not in readiness.scope.strategy_ids:
        reason_codes.append("PILOT_STRATEGY_SCOPE_OUT_OF_RANGE")

    if _pilot_limit_exceeded(capital_limit_usd, account_capital_limit):
        reason_codes.append("PILOT_CAPITAL_LIMIT_EXCEEDED")
    order_limit = (
        order_notional_limit_usd
        if order_notional_limit_usd is not None
        else notional_limit_usd
    )
    if _pilot_limit_exceeded(order_limit, account_capital_limit):
        reason_codes.append("PILOT_NOTIONAL_LIMIT_EXCEEDED")
    if _pilot_limit_exceeded(
        daily_notional_limit_usd,
        account_capital_limit,
    ):
        reason_codes.append("PILOT_DAILY_NOTIONAL_LIMIT_EXCEEDED")
    if _pilot_limit_exceeded(
        strategy_allocation_pct,
        account_allocation_limit,
    ):
        reason_codes.append("PILOT_ALLOCATION_LIMIT_EXCEEDED")
    if _pilot_limit_exceeded(drawdown_pct, account_drawdown_limit):
        reason_codes.append("PILOT_DRAWDOWN_LIMIT_EXCEEDED")

    if reason_codes:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_blocked_detail("PILOT_ACTION_BLOCKED", reason_codes),
        )
    return enrollment


def _persisted_release_gate_reason_codes(
    evidence: ReleaseGateReadinessResponse | None,
    current_readiness: ReleaseGateReadinessResponse,
    *,
    expected_fingerprint: str,
    connected_financial_account_id: str,
    strategy_version_id: str,
) -> list[str]:
    """Validate the durable evidence envelope against the current gate report."""
    if evidence is None:
        return ["PILOT_RELEASE_EVIDENCE_STALE"]
    if evidence.platform_account_id != current_readiness.platform_account_id:
        return ["PILOT_RELEASE_EVIDENCE_STALE"]
    if (
        evidence.scope != current_readiness.scope
        or evidence.checks != current_readiness.checks
    ):
        return ["PILOT_RELEASE_EVIDENCE_STALE"]
    if evidence.status != "ready":
        return ["PILOT_RELEASE_GATES_BLOCKED"]

    check_ids = [check.id for check in evidence.checks]
    if (
        len(set(check_ids)) != len(check_ids)
        or set(check_ids) != REQUIRED_RELEASE_GATE_CHECK_IDS
    ):
        return ["PILOT_RELEASE_EVIDENCE_STALE"]
    if any(check.decision != "pass" for check in evidence.checks):
        return ["PILOT_RELEASE_GATES_BLOCKED"]
    execution_check = next(
        check for check in evidence.checks if check.id == "execution_controls"
    )
    if not any(
        item.startswith("Reconciliation: reconciled")
        for item in execution_check.evidence
    ):
        return ["PILOT_RECONCILIATION_BLOCKED"]
    if (
        _readiness_fingerprint(evidence.scope, evidence.checks)
        != expected_fingerprint
    ):
        return ["PILOT_RELEASE_EVIDENCE_STALE"]

    persisted_approval = evidence.approval
    if (
        persisted_approval.status != "approved"
        or not persisted_approval.approved_at
        or not persisted_approval.audit_event_id
        or persisted_approval.evidence_fingerprint != expected_fingerprint
        or connected_financial_account_id not in evidence.scope.account_ids
        or strategy_version_id not in evidence.scope.strategy_ids
    ):
        return ["PILOT_APPROVAL_REQUIRED"]
    return []


def _pilot_limit_exceeded(value: float | None, limit: float) -> bool:
    if value is None:
        return False
    if isinstance(value, bool) or not isinstance(value, int | float):
        return True
    try:
        value_number = float(value)
        limit_number = float(limit)
    except (TypeError, ValueError):
        return True
    return (
        not math.isfinite(value_number)
        or not math.isfinite(limit_number)
        or value_number < 0
        or value_number > limit_number
    )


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
        return _complete_transition(
            active_store,
            existing,
            transition="activated",
            idempotency_key=request.idempotency_key,
            audit_payload=_transition_audit_payload(
                platform_account_id=platform_account_id,
                enrollment_id=existing.id,
                action="pilot.enrollment_activated",
                actor_type="user",
                actor_id=existing.activated_by,
                reason_codes=["PILOT_ENROLLMENT_ACTIVATED"],
                reason=(
                    "Pilot enrollment activated from current approved release "
                    "evidence."
                ),
                evidence_fingerprint=existing.approval_fingerprint,
                occurred_at=existing.created_at,
            ),
            audit_store=audit_store,
        )

    readiness = get_release_gate_readiness(platform_account_id)
    approval_fingerprint, account_limits = _validate_activation(request, readiness)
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
        account_limits=account_limits,
        approval_fingerprint=approval_fingerprint,
        release_gate_evidence=readiness,
        activated_by=actor_user_id,
        status="active",
        idempotency_key=request.idempotency_key,
        last_transition="activated",
        last_transition_idempotency_key=request.idempotency_key,
        created_at=now,
        updated_at=now,
    )
    return _complete_transition(
        active_store,
        enrollment,
        transition="activated",
        idempotency_key=request.idempotency_key,
        audit_payload=_transition_audit_payload(
            platform_account_id=platform_account_id,
            enrollment_id=enrollment.id,
            action="pilot.enrollment_activated",
            actor_type="user",
            actor_id=actor_user_id,
            reason_codes=["PILOT_ENROLLMENT_ACTIVATED"],
            reason="Pilot enrollment activated from current approved release evidence.",
            evidence_fingerprint=approval_fingerprint,
            occurred_at=now,
        ),
        audit_store=audit_store,
        create=True,
    )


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
    expiry_key = _expiry_idempotency_key(enrollment.expires_at)
    if (
        enrollment.status == "expired"
        and enrollment.last_transition == "expired"
        and enrollment.last_transition_idempotency_key == expiry_key
    ):
        return _complete_transition(
            active_store,
            enrollment,
            transition="expired",
            idempotency_key=expiry_key,
            audit_payload=_transition_audit_payload(
                platform_account_id=platform_account_id,
                enrollment_id=enrollment.id,
                action="pilot.enrollment_expired",
                actor_type="system",
                actor_id="stakes-api",
                reason_codes=["PILOT_ENROLLMENT_EXPIRED"],
                reason="Pilot enrollment expired at its configured expiry time.",
                evidence_fingerprint=enrollment.approval_fingerprint,
                occurred_at=enrollment.updated_at,
            ),
            audit_store=audit_store,
        )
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
            "last_transition_idempotency_key": expiry_key,
            "updated_at": current_time,
        }
    )
    return _complete_transition(
        active_store,
        expired,
        transition="expired",
        idempotency_key=expiry_key,
        audit_payload=_transition_audit_payload(
            platform_account_id=platform_account_id,
            enrollment_id=enrollment.id,
            action="pilot.enrollment_expired",
            actor_type="system",
            actor_id="stakes-api",
            reason_codes=["PILOT_ENROLLMENT_EXPIRED"],
            reason="Pilot enrollment expired at its configured expiry time.",
            evidence_fingerprint=enrollment.approval_fingerprint,
            occurred_at=current_time,
        ),
        audit_store=audit_store,
    )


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
    if (
        enrollment.status == "withdrawn"
        and enrollment.last_transition == "deactivated"
        and enrollment.last_transition_idempotency_key == request.idempotency_key
    ):
        return _complete_transition(
            active_store,
            enrollment,
            transition="deactivated",
            idempotency_key=request.idempotency_key,
            audit_payload=_transition_audit_payload(
                platform_account_id=platform_account_id,
                enrollment_id=enrollment.id,
                action="pilot.enrollment_deactivated",
                actor_type="user",
                actor_id=actor_user_id,
                reason_codes=["PILOT_ENROLLMENT_WITHDRAWN"],
                reason=(
                    "Pilot enrollment was explicitly deactivated by an "
                    "administrator."
                ),
                evidence_fingerprint=enrollment.approval_fingerprint,
                occurred_at=enrollment.updated_at,
            ),
            audit_store=audit_store,
        )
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
    return _complete_transition(
        active_store,
        withdrawn,
        transition="deactivated",
        idempotency_key=request.idempotency_key,
        audit_payload=_transition_audit_payload(
            platform_account_id=platform_account_id,
            enrollment_id=enrollment.id,
            action="pilot.enrollment_deactivated",
            actor_type="user",
            actor_id=actor_user_id,
            reason_codes=["PILOT_ENROLLMENT_WITHDRAWN"],
            reason="Pilot enrollment was explicitly deactivated by an administrator.",
            evidence_fingerprint=enrollment.approval_fingerprint,
            occurred_at=now,
        ),
        audit_store=audit_store,
    )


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
        return _complete_transition(
            active_store,
            enrollment,
            transition="renewed",
            idempotency_key=request.idempotency_key,
            audit_payload=_transition_audit_payload(
                platform_account_id=platform_account_id,
                enrollment_id=enrollment.id,
                action="pilot.enrollment_renewed",
                actor_type="user",
                actor_id=actor_user_id,
                reason_codes=["PILOT_ENROLLMENT_RENEWED"],
                reason="Pilot enrollment renewed from fresh approved release evidence.",
                evidence_fingerprint=enrollment.approval_fingerprint,
                occurred_at=enrollment.updated_at,
            ),
            audit_store=audit_store,
        )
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
    approval_fingerprint, account_limits = _validate_activation(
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
            "account_limits": account_limits,
            "approval_fingerprint": approval_fingerprint,
            "release_gate_evidence": readiness,
            "status": "active",
            "blocker_reason_codes": [],
            "last_transition": "renewed",
            "last_transition_idempotency_key": request.idempotency_key,
            "updated_at": now,
        }
    )
    return _complete_transition(
        active_store,
        renewed,
        transition="renewed",
        idempotency_key=request.idempotency_key,
        audit_payload=_transition_audit_payload(
            platform_account_id=platform_account_id,
            enrollment_id=enrollment.id,
            action="pilot.enrollment_renewed",
            actor_type="user",
            actor_id=actor_user_id,
            reason_codes=["PILOT_ENROLLMENT_RENEWED"],
            reason="Pilot enrollment renewed from fresh approved release evidence.",
            evidence_fingerprint=approval_fingerprint,
            occurred_at=now,
        ),
        audit_store=audit_store,
    )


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
