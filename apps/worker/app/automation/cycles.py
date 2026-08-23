from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb

from app.jobs import WorkerJobEnvelope, worker_job_failure_details


class AutomationCycleStore(Protocol):
    def start(self, envelope: WorkerJobEnvelope) -> bool | None: ...

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
    ) -> None: ...

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
        attempts: int,
        final: bool,
    ) -> None: ...


class MemoryAutomationCycleStore:
    def __init__(self) -> None:
        self.cycles: dict[str, dict[str, object]] = {}

    def seed(self, cycle_id: str, **values: object) -> None:
        self.cycles[cycle_id] = {"id": cycle_id, **values}

    def start(self, envelope: WorkerJobEnvelope) -> bool | None:
        cycle = self._cycle(envelope)
        if cycle is None:
            return None
        if cycle.get("status") not in {"queued", "running"}:
            return False
        cycle["status"] = "running"
        cycle["attempt"] = envelope.attempts + 1
        cycle["started_at"] = _timestamp()
        return True

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
    ) -> None:
        cycle = self._cycle(envelope)
        if cycle is None or cycle.get("status") not in {"queued", "running"}:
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
        attempts: int,
        final: bool,
    ) -> None:
        cycle = self._cycle(envelope)
        if cycle is None or cycle.get("status") not in {"queued", "running"}:
            return
        cycle["status"] = "failed" if final else "queued"
        cycle["attempt"] = attempts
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
        cycle_account_id = cycle.get("platform_account_id")
        if not isinstance(cycle_account_id, str) or not cycle_account_id:
            return None
        if (
            not envelope.platform_account_id
            or cycle_account_id != envelope.platform_account_id
        ):
            return None
        return cycle


class PostgresAutomationCycleStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def start(self, envelope: WorkerJobEnvelope) -> bool | None:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return None
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_cycles
                    set status = 'running',
                        attempt = greatest(attempt, %s),
                        started_at = coalesce(started_at, now()),
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'running')
                    """,
                    (
                        envelope.attempts + 1,
                        cycle_id,
                        envelope.platform_account_id,
                    ),
                )
                return cursor.rowcount == 1

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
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
                      and status in ('queued', 'running')
                    """,
                    (
                        cycle_status,
                        Jsonb(decision) if isinstance(decision, dict) else None,
                        Jsonb(action) if isinstance(action, dict) else None,
                        Jsonb(persisted_result),
                        cycle_id,
                        envelope.platform_account_id,
                    ),
                )

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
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
                      and status in ('queued', 'running')
                    """,
                    (
                        "failed" if final else "queued",
                        Jsonb(result),
                        attempts,
                        final,
                        cycle_id,
                        envelope.platform_account_id,
                    ),
                )

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, connect_timeout=2)


def _cycle_id(envelope: WorkerJobEnvelope) -> str | None:
    value = envelope.payload.get("automation_cycle_id")
    return value if isinstance(value, str) and value else None


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
