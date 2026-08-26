from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope, worker_job_failure_details


@dataclass
class WorkerJobRecord:
    request_key: str
    status: str
    attempts: int
    job_id: str
    result: dict[str, Any] | None = None
    platform_account_id: str = ""
    locked_by: str = ""


class WorkerJobStore(Protocol):
    def start(
        self,
        envelope: WorkerJobEnvelope,
        worker_id: str,
        *,
        connection: Any | None = None,
    ) -> int | None: ...

    def terminal(
        self,
        envelope: WorkerJobEnvelope,
    ) -> tuple[str, dict[str, Any] | None] | None: ...

    def succeed(
        self,
        envelope: WorkerJobEnvelope,
        *,
        worker_id: str,
        result: dict[str, Any] | None = None,
    ) -> None: ...

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
        worker_id: str,
        attempts: int,
        final: bool,
    ) -> None: ...


class _AccountScopedRecords(dict[tuple[str, str], WorkerJobRecord]):
    """Keep the test store's records isolated by account and request key."""

    def __getitem__(
        self,
        key: tuple[str, str] | str,
    ) -> WorkerJobRecord:
        if isinstance(key, tuple):
            return super().__getitem__(key)
        matches = [
            record
            for (_, request_key), record in self.items()
            if request_key == key
        ]
        if len(matches) != 1:
            raise KeyError(key)
        return matches[0]

    def __setitem__(
        self,
        key: tuple[str, str] | str,
        value: WorkerJobRecord,
    ) -> None:
        if isinstance(key, str):
            key = (value.platform_account_id, key)
        super().__setitem__(key, value)


class MemoryWorkerJobStore:
    def __init__(self) -> None:
        self.records = _AccountScopedRecords()

    def start(
        self,
        envelope: WorkerJobEnvelope,
        worker_id: str,
        *,
        connection: Any | None = None,
    ) -> int | None:
        record_key = _record_key(envelope)
        existing = self.records.get(record_key)
        if existing is None and self.records.get(("", envelope.idempotency_key)):
            return None
        if (
            existing is not None
            and not _same_platform_account(existing.platform_account_id, envelope)
        ):
            return None
        if existing is not None and existing.status in {
            "succeeded",
            "failed",
            "canceled",
        }:
            return None

        attempts = existing.attempts + 1 if existing is not None else 1
        self.records[record_key] = WorkerJobRecord(
            request_key=envelope.idempotency_key,
            status="running",
            attempts=attempts,
            job_id=envelope.job_id,
            platform_account_id=envelope.platform_account_id,
            locked_by=worker_id,
        )
        return attempts

    def terminal(
        self,
        envelope: WorkerJobEnvelope,
    ) -> tuple[str, dict[str, Any] | None] | None:
        record = self.records.get(_record_key(envelope))
        if record is None or not _same_platform_account(
            record.platform_account_id,
            envelope,
        ):
            return None
        if record.status not in {"succeeded", "failed", "canceled"}:
            return None
        return record.status, record.result

    def succeed(
        self,
        envelope: WorkerJobEnvelope,
        *,
        worker_id: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        record = self.records[_record_key(envelope)]
        if (
            not _same_platform_account(record.platform_account_id, envelope)
            or record.status in {"succeeded", "failed", "canceled"}
            or record.locked_by != worker_id
        ):
            return
        record.status = "succeeded"
        record.result = result
        record.locked_by = ""

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
        worker_id: str,
        attempts: int,
        final: bool,
    ) -> None:
        record = self.records[_record_key(envelope)]
        if (
            not _same_platform_account(record.platform_account_id, envelope)
            or record.status in {"succeeded", "failed", "canceled"}
            or record.locked_by != worker_id
        ):
            return
        record.status = "failed" if final else "queued"
        record.attempts = max(record.attempts, attempts)
        record.result = worker_job_failure_details(
            error,
            retry_scheduled=not final,
        )
        record.locked_by = ""


class PostgresWorkerJobStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def start(
        self,
        envelope: WorkerJobEnvelope,
        worker_id: str,
        *,
        connection: Any | None = None,
    ) -> int | None:
        connection_scope = (
            nullcontext(connection) if connection is not None else self._connect()
        )
        with connection_scope as active_connection:
            with active_connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into worker_jobs (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      queue_name,
                      job_type,
                      request_key,
                      status,
                      payload,
                      attempts,
                      locked_by,
                      locked_at
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, 'running', %s, 1, %s, now())
                    on conflict (platform_account_id, request_key) do update
                    set status = 'running',
                        payload = excluded.payload,
                        attempts = worker_jobs.attempts + 1,
                        locked_by = excluded.locked_by,
                        locked_at = now(),
                        updated_at = now()
                    where worker_jobs.status not in ('succeeded', 'failed', 'canceled')
                      and worker_jobs.platform_account_id = excluded.platform_account_id
                    returning attempts
                    """,
                    (
                        envelope.job_id,
                        envelope.platform_account_id,
                        envelope.requested_by_user_id,
                        None,
                        envelope.queue_name,
                        envelope.job_name,
                        envelope.idempotency_key,
                        Jsonb(envelope.payload),
                        worker_id,
                    ),
                )
                row = cursor.fetchone()
                return int(row[0]) if row is not None else None

    def terminal(
        self,
        envelope: WorkerJobEnvelope,
    ) -> tuple[str, dict[str, Any] | None] | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select status, result
                    from worker_jobs
                    where request_key = %s
                      and platform_account_id = %s
                      and status in ('succeeded', 'failed', 'canceled')
                    """,
                    (
                        envelope.idempotency_key,
                        envelope.platform_account_id,
                    ),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        result = row[1] if isinstance(row[1], dict) else None
        return str(row[0]), result

    def succeed(
        self,
        envelope: WorkerJobEnvelope,
        *,
        worker_id: str,
        result: dict[str, Any] | None = None,
    ) -> None:
        persisted_result = {
            "job_id": envelope.job_id,
            "completed_at": _timestamp(),
        }
        if result is not None:
            persisted_result.update(result)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update worker_jobs
                    set status = 'succeeded',
                        result = %s,
                        locked_by = null,
                        locked_at = null,
                        completed_at = now(),
                        updated_at = now()
                    where request_key = %s
                      and platform_account_id = %s
                      and status not in ('succeeded', 'failed', 'canceled')
                      and locked_by = %s
                    """,
                    (
                        Jsonb(persisted_result),
                        envelope.idempotency_key,
                        envelope.platform_account_id,
                        worker_id,
                    ),
                )

    def fail(
        self,
        envelope: WorkerJobEnvelope,
        error: Exception,
        *,
        worker_id: str,
        attempts: int,
        final: bool,
    ) -> None:
        result = {
            "job_id": envelope.job_id,
            "failed_at": _timestamp(),
        }
        result.update(
            worker_job_failure_details(
                error,
                retry_scheduled=not final,
            )
        )
        status = "failed" if final else "queued"
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update worker_jobs
                    set status = %s,
                        result = %s,
                        attempts = greatest(attempts, %s),
                        locked_by = null,
                        locked_at = null,
                        completed_at = case when %s then now() else null end,
                        updated_at = now()
                    where request_key = %s
                      and platform_account_id = %s
                      and status not in ('succeeded', 'failed', 'canceled')
                      and locked_by = %s
                    """,
                    (
                        status,
                        Jsonb(result),
                        attempts,
                        final,
                        envelope.idempotency_key,
                        envelope.platform_account_id,
                        worker_id,
                    ),
                )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _record_key(envelope: WorkerJobEnvelope) -> tuple[str, str]:
    return envelope.platform_account_id, envelope.idempotency_key


def _same_platform_account(
    stored_platform_account_id: str,
    envelope: WorkerJobEnvelope,
) -> bool:
    return bool(stored_platform_account_id) and bool(
        envelope.platform_account_id
    ) and stored_platform_account_id == envelope.platform_account_id
