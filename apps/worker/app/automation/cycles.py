from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb

from app.jobs import WorkerJobEnvelope


class AutomationCycleStore(Protocol):
    def start(self, envelope: WorkerJobEnvelope) -> None: ...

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

    def start(self, envelope: WorkerJobEnvelope) -> None:
        cycle = self._cycle(envelope)
        if cycle is None:
            return
        cycle["status"] = "running"
        cycle["attempt"] = envelope.attempts + 1
        cycle["started_at"] = _timestamp()

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
    ) -> None:
        cycle = self._cycle(envelope)
        if cycle is None:
            return
        cycle["status"] = "completed"
        cycle["result"] = result or {"status": "completed"}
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
        if cycle is None:
            return
        cycle["status"] = "failed" if final else "queued"
        cycle["attempt"] = attempts
        cycle["result"] = {
            "error_type": error.__class__.__name__,
            "error": str(error),
            "retry_scheduled": not final,
            "failed_at": _timestamp(),
        }
        if final:
            cycle["completed_at"] = _timestamp()

    def _cycle(self, envelope: WorkerJobEnvelope) -> dict[str, object] | None:
        cycle_id = envelope.payload.get("automation_cycle_id")
        if not isinstance(cycle_id, str):
            return None
        return self.cycles.get(cycle_id)


class PostgresAutomationCycleStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def start(self, envelope: WorkerJobEnvelope) -> None:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return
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
                    """,
                    (envelope.attempts + 1, cycle_id),
                )

    def complete(
        self,
        envelope: WorkerJobEnvelope,
        result: dict[str, Any] | None,
    ) -> None:
        cycle_id = _cycle_id(envelope)
        if cycle_id is None:
            return
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_cycles
                    set status = 'completed',
                        result = %s,
                        completed_at = now(),
                        updated_at = now()
                    where id = %s
                    """,
                    (Jsonb(result or {"status": "completed"}), cycle_id),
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
            "error_type": error.__class__.__name__,
            "error": str(error),
            "retry_scheduled": not final,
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
                    """,
                    (
                        "failed" if final else "queued",
                        Jsonb(result),
                        attempts,
                        final,
                        cycle_id,
                    ),
                )

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, connect_timeout=2)


def _cycle_id(envelope: WorkerJobEnvelope) -> str | None:
    value = envelope.payload.get("automation_cycle_id")
    return value if isinstance(value, str) and value else None


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
