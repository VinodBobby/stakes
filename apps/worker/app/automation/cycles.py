from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope, worker_job_failure_details


class AutomationCycleCorrelationError(RuntimeError):
    error_code = "AUTOMATION_CYCLE_CORRELATION"
    failure_category = "correlation"
    retryable = False
    public_message = (
        "AUTOMATION_CYCLE_CORRELATION: automation cycle is unavailable"
    )


CycleStartResult = int | Literal["not_applicable", "terminal", "missing"]


class AutomationCycleStore(Protocol):
    def start(
        self,
        envelope: WorkerJobEnvelope,
        *,
        connection: Any | None = None,
    ) -> CycleStartResult: ...

    def reconcile_terminal(
        self,
        envelope: WorkerJobEnvelope,
        job_status: str,
        result: dict[str, Any] | None,
    ) -> None: ...

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
        *,
        claim_attempt: int,
    ) -> None: ...

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
        claim_attempt: int,
        attempts: int,
        final: bool,
    ) -> None: ...


class MemoryAutomationCycleStore:
    def __init__(self) -> None:
        self.cycles: dict[str, dict[str, object]] = {}

    def seed(self, cycle_id: str, **values: object) -> None:
        self.cycles[cycle_id] = {"id": cycle_id, **values}

    def start(
        self,
        envelope: WorkerJobEnvelope,
        *,
        connection: Any | None = None,
    ) -> CycleStartResult:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return "not_applicable"
        cycle = self.cycles.get(cycle_id)
        if cycle is None:
            return "missing"
        if not self._account_matches(cycle, envelope):
            return "missing"
        if cycle.get("status") not in {"queued", "running"}:
            return "terminal"
        current_attempt = cycle.get("attempt")
        if not isinstance(current_attempt, int) or current_attempt < 0:
            current_attempt = 0
        claim_attempt = max(current_attempt + 1, envelope.attempts + 1)
        cycle["status"] = "running"
        cycle["attempt"] = claim_attempt
        cycle["started_at"] = _timestamp()
        return claim_attempt

    def reconcile_terminal(
        self,
        envelope: WorkerJobEnvelope,
        job_status: str,
        result: dict[str, Any] | None,
    ) -> None:
        cycle = self._cycle(envelope)
        if cycle is None or cycle.get("status") not in {"queued", "running"}:
            return
        persisted_result = result or {"status": job_status}
        cycle["status"] = (
            "failed"
            if job_status == "failed"
            else (
                "skipped"
                if persisted_result.get("status") == "skipped"
                else "completed"
            )
        )
        cycle["result"] = persisted_result
        cycle["completed_at"] = _timestamp()

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
        *,
        claim_attempt: int,
    ) -> None:
        cycle = self._cycle(envelope)
        if (
            cycle is None
            or cycle.get("status") not in {"queued", "running"}
            or cycle.get("attempt") != claim_attempt
        ):
            return
        decision = result.get("decision") if result else None
        action = result.get("action") if result else None
        persisted_result = result.get("result", result) if result else None
        if isinstance(decision, dict):
            cycle["decision"] = decision
        if isinstance(action, dict):
            cycle["action"] = action
        persisted_result = persisted_result or {"status": "completed"}
        cycle["status"] = (
            "skipped"
            if isinstance(persisted_result, dict)
            and persisted_result.get("status") == "skipped"
            else "completed"
        )
        cycle["result"] = persisted_result
        cycle["completed_at"] = _timestamp()

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
        claim_attempt: int,
        attempts: int,
        final: bool,
    ) -> None:
        cycle = self._cycle(envelope)
        if (
            cycle is None
            or cycle.get("status") not in {"queued", "running"}
            or cycle.get("attempt") != claim_attempt
        ):
            return
        cycle["status"] = "failed" if final else "queued"
        cycle["attempt"] = claim_attempt
        cycle["result"] = {
            **worker_job_failure_details(
                error,
                retry_scheduled=not final,
            ),
            "failed_at": _timestamp(),
        }
        if final:
            cycle["completed_at"] = _timestamp()

    def _cycle(self, envelope: WorkerJobEnvelope) -> dict[str, object] | None:
        cycle_id = envelope.payload.get("automation_cycle_id")
        if not isinstance(cycle_id, str):
            return None
        cycle = self.cycles.get(cycle_id)
        if cycle is None:
            return None
        if not self._account_matches(cycle, envelope):
            return None
        return cycle

    @staticmethod
    def _account_matches(
        cycle: dict[str, object],
        envelope: WorkerJobEnvelope,
    ) -> bool:
        cycle_account_id = cycle.get("platform_account_id")
        return (
            isinstance(cycle_account_id, str)
            and bool(cycle_account_id)
            and bool(envelope.platform_account_id)
            and cycle_account_id == envelope.platform_account_id
        )


class PostgresAutomationCycleStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def start(
        self,
        envelope: WorkerJobEnvelope,
        *,
        connection: Any | None = None,
    ) -> CycleStartResult:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return "not_applicable"
        connection_scope = (
            nullcontext(connection) if connection is not None else self._connect()
        )
        with connection_scope as active_connection:
            with active_connection.cursor() as cursor:
                cursor.execute(
                    """
                    select status, platform_account_id, attempt
                    from automation_cycles
                    where id = %s
                    for update
                    """,
                    (cycle_id,),
                )
                current = cursor.fetchone()
                if current is None:
                    return "missing"
                status, platform_account_id, current_attempt = current
                if platform_account_id != envelope.platform_account_id:
                    return "missing"
                if status not in ("queued", "running"):
                    return "terminal"
                claim_attempt = max(
                    int(current_attempt) + 1,
                    envelope.attempts + 1,
                )
                cursor.execute(
                    """
                    update automation_cycles
                    set status = 'running',
                        attempt = %s,
                        started_at = coalesce(started_at, now()),
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'running')
                    returning attempt
                    """,
                    (
                        claim_attempt,
                        cycle_id,
                        envelope.platform_account_id,
                    ),
                )
                updated = cursor.fetchone()
                return int(updated[0]) if updated is not None else "missing"

    def reconcile_terminal(
        self,
        envelope: WorkerJobEnvelope,
        job_status: str,
        result: dict[str, Any] | None,
    ) -> None:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return
        persisted_result = result or {"status": job_status}
        cycle_status = (
            "failed"
            if job_status == "failed"
            else (
                "skipped"
                if persisted_result.get("status") == "skipped"
                else "completed"
            )
        )
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_cycles
                    set status = %s,
                        result = %s,
                        completed_at = now(),
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'running')
                    """,
                    (
                        cycle_status,
                        Jsonb(persisted_result),
                        cycle_id,
                        envelope.platform_account_id,
                    ),
                )

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
        *,
        claim_attempt: int,
    ) -> None:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return
        decision = result.get("decision") if result else None
        action = result.get("action") if result else None
        persisted_result = result.get("result", result) if result else None
        persisted_result = persisted_result or {"status": "completed"}
        cycle_status = (
            "skipped"
            if isinstance(persisted_result, dict)
            and persisted_result.get("status") == "skipped"
            else "completed"
        )
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_cycles
                    set status = %s,
                        decision = coalesce(%s, decision),
                        action = coalesce(%s, action),
                        result = %s,
                        completed_at = now(),
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and attempt = %s
                      and status in ('queued', 'running')
                    """,
                    (
                        cycle_status,
                        Jsonb(decision) if isinstance(decision, dict) else None,
                        Jsonb(action) if isinstance(action, dict) else None,
                        Jsonb(persisted_result),
                        cycle_id,
                        envelope.platform_account_id,
                        claim_attempt,
                    ),
                )

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
        claim_attempt: int,
        attempts: int,
        final: bool,
    ) -> None:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return
        result = {
            **worker_job_failure_details(
                error,
                retry_scheduled=not final,
            ),
            "failed_at": _timestamp(),
        }
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_cycles
                    set status = %s,
                        result = %s,
                        attempt = %s,
                        completed_at = case when %s then now() else null end,
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and attempt = %s
                      and status in ('queued', 'running')
                    """,
                    (
                        "failed" if final else "queued",
                        Jsonb(result),
                        claim_attempt,
                        final,
                        cycle_id,
                        envelope.platform_account_id,
                        claim_attempt,
                    ),
                )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


def _cycle_id(envelope: WorkerJobEnvelope) -> str | None:
    value = envelope.payload.get("automation_cycle_id")
    return value if isinstance(value, str) and value else None


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
