from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool
from stakes_runtime.errors import legacy_error_payload

from app.jobs import WorkerJobEnvelope, parse_worker_job, stream_queue_name

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutomationDeploymentRecord:
    id: str
    platform_account_id: str
    supabase_user_id: str | None
    supabase_profile_id: str | None
    strategy_version_id: str
    environment: str
    mode: str
    schedule: str
    caps: dict[str, object]
    deployment_config: dict[str, object]


@dataclass(frozen=True)
class AutomationTick:
    cycle_id: str
    event_id: str
    queue_name: str
    job_payload: dict[str, object]
    event_payload: dict[str, object]
    platform_account_id: str
    supabase_user_id: str | None
    supabase_profile_id: str | None
    automation_deployment_id: str


@dataclass
class SchedulerScanMetrics:
    due_deployments: int = 0
    replayed_ticks: int = 0
    enqueued_ticks: int = 0
    blocked_ticks: int = 0
    skipped_ticks: int = 0
    backpressure_rejections: int = 0
    scheduler_lag_seconds: float = 0.0
    lease_contention: int = 0


class AutomationDeploymentRepository(Protocol):
    def list_due_deployments(
        self,
        now: datetime,
    ) -> list[AutomationDeploymentRecord]: ...

    def tick_was_enqueued(self, event_id: str) -> bool: ...

    def list_unpublished_ticks(self) -> list[AutomationTick]: ...

    def claim_tick_publication(self, tick: AutomationTick, claim_id: str) -> bool: ...

    def release_tick_publication(self, tick: AutomationTick, claim_id: str) -> None: ...

    def record_tick_enqueued(self, tick: AutomationTick) -> None: ...

    def record_tick_published(self, tick: AutomationTick, claim_id: str) -> bool: ...

    def record_tick_enqueue_failed(
        self,
        tick: AutomationTick,
        error: Exception,
    ) -> None: ...

    def record_tick_blocked(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None: ...

    def record_tick_skipped(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None: ...

    def strategy_execution_allowed(
        self,
        deployment: AutomationDeploymentRecord,
    ) -> tuple[bool, str]: ...

class RedisPushClient(Protocol):
    def xadd(
        self,
        name: str,
        fields: dict[str, str],
        id: str = "*",
        maxlen: int | None = None,
        approximate: bool = True,
    ) -> str: ...

    def xlen(self, name: str) -> int: ...

    def xpending(self, name: str, groupname: str) -> object: ...

    def xinfo_groups(self, name: str) -> list[Mapping[bytes | str, object]]: ...

    def xtrim(
        self,
        name: str,
        maxlen: int | None = None,
        approximate: bool = True,
        minid: str | None = None,
    ) -> int: ...

    def set(
        self,
        name: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
    ) -> object: ...

    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> object: ...


class SchedulerLease(Protocol):
    ttl_seconds: int

    def acquire(self) -> bool: ...

    def renew(self) -> bool: ...

    def release(self) -> None: ...


class RedisSchedulerLease:
    _RENEW_SCRIPT = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end"
    )
    _RELEASE_SCRIPT = (
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('del', KEYS[1]) else return 0 end"
    )

    def __init__(
        self,
        client: RedisPushClient,
        *,
        key: str = "stakes:automation:scheduler:lease",
        ttl_seconds: int = 60,
        owner_id: str | None = None,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("Scheduler lease TTL must be positive")
        self.client = client
        self.key = key
        self.ttl_seconds = ttl_seconds
        self.owner_id = owner_id or f"scheduler-{uuid.uuid4().hex}"

    def acquire(self) -> bool:
        return bool(
            self.client.set(
                self.key,
                self.owner_id,
                ex=self.ttl_seconds,
                nx=True,
            )
        )

    def renew(self) -> bool:
        return bool(
            self.client.eval(
                self._RENEW_SCRIPT,
                1,
                self.key,
                self.owner_id,
                str(self.ttl_seconds * 1000),
            )
        )

    def release(self) -> None:
        self.client.eval(
            self._RELEASE_SCRIPT,
            1,
            self.key,
            self.owner_id,
        )


class SchedulerLeaseLostError(RuntimeError):
    """The scheduler lost its Redis lease during a scan."""


class _SchedulerLeaseRenewal:
    def __init__(self, lease: SchedulerLease) -> None:
        self.lease = lease
        self.lost = threading.Event()
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=self._renew_until_stopped,
            name="stakes-scheduler-lease-renewer",
            daemon=True,
        )
        self.thread.start()

    def ensure_held(self) -> None:
        if self.lost.is_set():
            raise SchedulerLeaseLostError("Scheduler lease was lost")

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=1)

    def _renew_until_stopped(self) -> None:
        interval = max(0.05, self.lease.ttl_seconds / 3)
        while not self.stop.wait(interval):
            try:
                renewed = self.lease.renew()
            except Exception:
                self.lost.set()
                return
            if not renewed:
                self.lost.set()
                return


class SchedulerBackpressureError(RuntimeError):
    """The scheduler queue is full enough to defer another tick."""

    retryable = True


class MemoryAutomationDeploymentRepository:
    def __init__(
        self,
        deployments: list[AutomationDeploymentRecord] | None = None,
    ) -> None:
        self.deployments = deployments or []
        self.events: dict[str, AutomationTick] = {}
        self.blocked_events: list[dict[str, object]] = []
        self.skipped_events: list[dict[str, object]] = []
        self.cycles: dict[str, dict[str, object]] = {}
        self.published_event_ids: set[str] = set()
        self.publication_claims: dict[str, str] = {}

    def list_due_deployments(
        self,
        now: datetime,
    ) -> list[AutomationDeploymentRecord]:
        return [
            deployment
            for deployment in self.deployments
            if _is_due_deployment(deployment, now)
        ]

    def tick_was_enqueued(self, event_id: str) -> bool:
        return event_id in self.published_event_ids

    def list_unpublished_ticks(self) -> list[AutomationTick]:
        return [
            tick
            for event_id, tick in self.events.items()
            if event_id not in self.published_event_ids
        ]

    def claim_tick_publication(self, tick: AutomationTick, claim_id: str) -> bool:
        if tick.event_id in self.published_event_ids:
            return False
        if tick.event_id in self.publication_claims:
            return False
        self.publication_claims[tick.event_id] = claim_id
        return True

    def release_tick_publication(self, tick: AutomationTick, claim_id: str) -> None:
        if self.publication_claims.get(tick.event_id) == claim_id:
            del self.publication_claims[tick.event_id]

    def record_tick_enqueued(self, tick: AutomationTick) -> None:
        self.events[tick.event_id] = tick
        cycle = _cycle_record(
            tick.cycle_id,
            tick.platform_account_id,
            tick.automation_deployment_id,
            tick.job_payload["payload"],
            status="queued",
            decision={"status": "eligible", "reason_codes": []},
            action={"status": "queued", "type": "paper_execution"},
        )
        existing = self.cycles.get(tick.cycle_id)
        if existing is None or existing["status"] in {"queued", "skipped"}:
            self.cycles[tick.cycle_id] = cycle

    def record_tick_published(self, tick: AutomationTick, claim_id: str) -> bool:
        if self.publication_claims.get(tick.event_id) != claim_id:
            return False
        self.published_event_ids.add(tick.event_id)
        del self.publication_claims[tick.event_id]
        return True

    def record_tick_enqueue_failed(
        self,
        tick: AutomationTick,
        error: Exception,
    ) -> None:
        cycle = self.cycles.get(tick.cycle_id)
        if cycle is None or cycle.get("status") not in {"queued", "running"}:
            return
        cycle["status"] = "queued"
        failure = legacy_error_payload(error, retry_scheduled=True)
        cycle["result"] = {
            "status": "enqueue_retry_pending",
            "error": failure["message"],
            "error_code": failure["code"],
            "error_category": failure["category"],
            "error_details": failure["details"],
        }

    def strategy_execution_allowed(
        self,
        deployment: AutomationDeploymentRecord,
    ) -> tuple[bool, str]:
        lifecycle = deployment.deployment_config.get("strategy_lifecycle")
        execution_version = deployment.deployment_config.get(
            "strategy_execution_version_id"
        )
        if lifecycle is None or execution_version is None:
            return False, "STRATEGY_POLICY_CONTEXT_REQUIRED"
        if lifecycle not in {"approved", "pilot", "active"}:
            return False, "STRATEGY_LIFECYCLE_NOT_EXECUTABLE"
        if execution_version != deployment.strategy_version_id:
            return False, "STRATEGY_EXECUTION_VERSION_STALE"
        return True, ""

    def record_tick_blocked(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None:
        self.blocked_events.append(
            {
                "deployment_id": deployment.id,
                "reason": reason,
                "blocked_at": now.astimezone(UTC).isoformat(),
            }
        )
        cycle_id, _, _ = _cycle_identity(deployment, now)
        self.cycles.setdefault(
            cycle_id,
            _cycle_record(
                cycle_id,
                deployment.platform_account_id,
                deployment.id,
                _deployment_input_snapshot(deployment, now),
                status="skipped",
                decision={"status": "blocked", "reason_codes": [reason]},
                action={"status": "skipped", "type": "paper_execution"},
                result={"status": "skipped", "reason": reason},
            ),
        )

    def record_tick_skipped(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None:
        self.skipped_events.append(
            {
                "deployment_id": deployment.id,
                "reason": reason,
                "skipped_at": now.astimezone(UTC).isoformat(),
            }
        )
        cycle_id, _, _ = _cycle_identity(deployment, now)
        self.cycles.setdefault(
            cycle_id,
            _cycle_record(
                cycle_id,
                deployment.platform_account_id,
                deployment.id,
                _deployment_input_snapshot(deployment, now),
                status="skipped",
                decision={"status": "eligible", "reason_codes": []},
                action={
                    "status": "skipped",
                    "type": "paper_execution",
                    "reason": reason,
                },
                result={"status": "skipped", "reason": reason},
            ),
        )


class PostgresAutomationDeploymentRepository:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def list_due_deployments(
        self,
        now: datetime,
    ) -> list[AutomationDeploymentRecord]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    with runtime as (
                      select %s::timestamptz as now
                    ), normalized_deployments as (
                      select
                        d.*,
                        lower(btrim(d.schedule)) as normalized_schedule,
                        btrim(
                          regexp_replace(
                            lower(btrim(d.schedule)),
                            '[^a-z0-9]+',
                            '-',
                            'g'
                          ),
                          '-'
                        ) as schedule_slug
                      from automation_deployments d
                      where d.status = 'active'
                        and d.environment = 'paper'
                    ), due_deployments as (
                      select
                        d.*,
                        case
                          when d.normalized_schedule like 'daily%%' then
                            d.schedule_slug || ':' || to_char(
                              runtime.now at time zone 'UTC',
                              'YYYY-MM-DD'
                            )
                          when d.normalized_schedule like 'hourly%%' then
                            d.schedule_slug || ':' || to_char(
                              runtime.now at time zone 'UTC',
                              'YYYY-MM-DD"T"HH24'
                            )
                          when d.normalized_schedule like 'weekly%%' then
                            d.schedule_slug || ':' || to_char(
                              runtime.now at time zone 'UTC',
                              'IYYY-"W"IW'
                            )
                        end as tick_window
                      from normalized_deployments d
                      cross join runtime
                      where d.normalized_schedule like 'daily%%'
                         or d.normalized_schedule like 'hourly%%'
                         or d.normalized_schedule like 'weekly%%'
                    )
                    select
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      strategy_version_id,
                      environment,
                      mode,
                      schedule,
                      caps,
                      deployment_config
                    from due_deployments d
                    where not exists (
                      select 1
                      from automation_cycles c
                      where c.automation_deployment_id = d.id
                        and c.tick_window = d.tick_window
                        and c.status in (
                          'queued',
                          'running',
                          'completed',
                          'failed'
                        )
                    )
                    order by platform_account_id, id
                    """,
                    (now,),
                )
                rows = cursor.fetchall()

        return [_deployment_from_row(row) for row in rows]

    def tick_was_enqueued(self, event_id: str) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select 1
                    from automation_events
                    where id = %s
                      and event_type = 'automation_tick_enqueued'
                      and (
                        coalesce(payload->>'published', 'false') = 'true'
                        or coalesce(payload->>'quarantined', 'false') = 'true'
                      )
                    limit 1
                    """,
                    (event_id,),
                )
                return cursor.fetchone() is not None

    def list_unpublished_ticks(self) -> list[AutomationTick]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      automation_deployment_id,
                      payload
                    from automation_events
                    where event_type = 'automation_tick_enqueued'
                      and coalesce(payload->>'published', 'false') <> 'true'
                      and coalesce(payload->>'quarantined', 'false') <> 'true'
                    order by created_at, id
                    """
                )
                rows = cursor.fetchall()
                ticks: list[AutomationTick] = []
                for row in rows:
                    try:
                        ticks.append(_tick_from_event_row(row))
                    except (KeyError, TypeError, ValueError) as error:
                        _quarantine_event_row(cursor, row, error)
        return ticks

    def claim_tick_publication(self, tick: AutomationTick, claim_id: str) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_events
                    set payload = payload || jsonb_build_object(
                      'publication_claim', %s,
                      'publication_claimed_at', now()
                    )
                    where id = %s
                      and event_type = 'automation_tick_enqueued'
                      and coalesce(payload->>'published', 'false') <> 'true'
                      and (
                        payload->>'publication_claim' is null
                        or (
                          payload->>'publication_claimed_at' is not null
                          and (payload->>'publication_claimed_at')::timestamptz
                            < now() - interval '5 minutes'
                        )
                      )
                    """,
                    (claim_id, tick.event_id),
                )
                return cursor.rowcount == 1

    def release_tick_publication(self, tick: AutomationTick, claim_id: str) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_events
                    set payload = payload - 'publication_claim'
                      - 'publication_claimed_at'
                    where id = %s
                      and payload->>'publication_claim' = %s
                    """,
                    (tick.event_id, claim_id),
                )

    def record_tick_enqueued(self, tick: AutomationTick) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                _insert_cycle(
                    cursor,
                    tick,
                    status="queued",
                    decision={"status": "eligible", "reason_codes": []},
                    action={
                        "status": "queued",
                        "type": "paper_execution",
                    },
                )
                cursor.execute(
                    """
                    insert into automation_events (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      automation_deployment_id,
                      event_type,
                      severity,
                      payload
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do nothing
                    """,
                    (
                        tick.event_id,
                        tick.platform_account_id,
                        tick.supabase_user_id,
                        tick.supabase_profile_id,
                        tick.automation_deployment_id,
                        "automation_tick_enqueued",
                        "info",
                        Jsonb({**tick.event_payload, "published": False}),
                    ),
                )

    def record_tick_published(self, tick: AutomationTick, claim_id: str) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_events
                    set payload = (payload - 'publication_claim'
                      - 'publication_claimed_at') || jsonb_build_object(
                      'published', true,
                      'published_at', now()
                    )
                    where id = %s
                      and payload->>'publication_claim' = %s
                      and coalesce(payload->>'published', 'false') <> 'true'
                    """,
                    (tick.event_id, claim_id),
                )
                return cursor.rowcount == 1

    def record_tick_enqueue_failed(
        self,
        tick: AutomationTick,
        error: Exception,
    ) -> None:
        failure = legacy_error_payload(error, retry_scheduled=True)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update automation_cycles
                    set status = 'queued',
                        result = %s,
                        updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'running')
                    """,
                    (
                        Jsonb(
                            {
                                "status": "enqueue_retry_pending",
                                "error": failure["message"],
                                "error_code": failure["code"],
                                "error_category": failure["category"],
                                "error_details": failure["details"],
                            }
                        ),
                        tick.cycle_id,
                        tick.platform_account_id,
                    ),
                )

    def record_tick_blocked(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None:
        cycle_id, _, tick_window = _cycle_identity(deployment, now)
        event_id = f"evt-{_digest(f'{cycle_id}:{reason}')}"
        with self._connect() as connection:
            with connection.cursor() as cursor:
                _insert_cycle(
                    cursor,
                    build_automation_tick(
                        deployment,
                        now,
                        cycle_id=cycle_id,
                        event_id=event_id,
                        tick_window=tick_window,
                    ),
                    status="skipped",
                    decision={"status": "blocked", "reason_codes": [reason]},
                    action={"status": "skipped", "type": "paper_execution"},
                    result={"status": "skipped", "reason": reason},
                )
                cursor.execute(
                    """
                    insert into automation_events (
                      id, platform_account_id, supabase_user_id,
                      supabase_profile_id, automation_deployment_id,
                      event_type, severity, payload
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do nothing
                    """,
                    (
                        event_id,
                        deployment.platform_account_id,
                        deployment.supabase_user_id,
                        deployment.supabase_profile_id,
                        deployment.id,
                        "automation_tick_blocked",
                        "warning",
                        Jsonb(
                            {
                                "strategy_version_id": deployment.strategy_version_id,
                                "reason": reason,
                                "blocked_at": now.astimezone(UTC).isoformat(),
                                "automation_cycle_id": cycle_id,
                            }
                        ),
                    ),
                )

    def record_tick_skipped(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None:
        cycle_id, _, tick_window = _cycle_identity(deployment, now)
        event_id = f"evt-{_digest(f'{cycle_id}:{reason}')}"
        with self._connect() as connection:
            with connection.cursor() as cursor:
                _insert_cycle(
                    cursor,
                    build_automation_tick(
                        deployment,
                        now,
                        cycle_id=cycle_id,
                        event_id=event_id,
                        tick_window=tick_window,
                    ),
                    status="skipped",
                    decision={"status": "eligible", "reason_codes": []},
                    action={
                        "status": "skipped",
                        "type": "paper_execution",
                        "reason": reason,
                    },
                    result={"status": "skipped", "reason": reason},
                )
                cursor.execute(
                    """
                    insert into automation_events (
                      id, platform_account_id, supabase_user_id,
                      supabase_profile_id, automation_deployment_id,
                      event_type, severity, payload
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do nothing
                    """,
                    (
                        event_id,
                        deployment.platform_account_id,
                        deployment.supabase_user_id,
                        deployment.supabase_profile_id,
                        deployment.id,
                        "automation_tick_skipped",
                        "info",
                        Jsonb(
                            {
                                "strategy_version_id": deployment.strategy_version_id,
                                "reason": reason,
                                "skipped_at": now.astimezone(UTC).isoformat(),
                                "automation_cycle_id": cycle_id,
                            }
                        ),
                    ),
                )

    def strategy_execution_allowed(
        self,
        deployment: AutomationDeploymentRecord,
    ) -> tuple[bool, str]:
        policy_version = deployment.deployment_config.get("strategy_policy_version")
        if not isinstance(policy_version, int) or isinstance(policy_version, bool):
            return False, "STRATEGY_POLICY_VERSION_REQUIRED"
        strategy_id = _strategy_id_from_version_id(deployment.strategy_version_id)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select policy_version, lifecycle_status,
                           policy->>'execution_version_id'
                    from strategy_policy_versions
                    where platform_account_id = %s
                      and strategy_id = %s
                    order by policy_version desc
                    limit 1
                    """,
                    (deployment.platform_account_id, strategy_id),
                )
                row = cursor.fetchone()
        if row is None:
            return False, "STRATEGY_POLICY_VERSION_NOT_FOUND"
        latest_policy_version, lifecycle_status, execution_version_id = row
        if latest_policy_version != policy_version:
            return False, "STRATEGY_POLICY_VERSION_STALE"
        if lifecycle_status not in {"approved", "pilot", "active"}:
            return False, "STRATEGY_LIFECYCLE_NOT_EXECUTABLE"
        if execution_version_id != deployment.strategy_version_id:
            return False, "STRATEGY_EXECUTION_VERSION_STALE"
        return True, ""

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class AutomationScheduler:
    def __init__(
        self,
        *,
        repository: AutomationDeploymentRepository,
        queue_client: RedisPushClient,
        queue_name: str = "stakes:stream:paper_execution",
        stream_maxlen: int = 10_000,
        consumer_group: str = "stakes-workers",
        scheduler_lease: SchedulerLease | None = None,
        scheduler_lease_key: str = "stakes:automation:scheduler:lease",
        scheduler_lease_ttl_seconds: int = 60,
        queue_backpressure_limit: int | None = 8_000,
    ) -> None:
        self.repository = repository
        self.queue_client = queue_client
        self.queue_name = queue_name
        self.stream_maxlen = stream_maxlen
        self.consumer_group = consumer_group
        self.scheduler_lease = scheduler_lease or RedisSchedulerLease(
            queue_client,
            key=scheduler_lease_key,
            ttl_seconds=scheduler_lease_ttl_seconds,
        )
        self.queue_backpressure_limit = queue_backpressure_limit
        self.last_metrics = SchedulerScanMetrics()

    def enqueue_due_ticks(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        metrics = SchedulerScanMetrics()
        if not self.scheduler_lease.acquire():
            metrics.lease_contention = 1
            self._record_metrics(metrics)
            return 0

        renewal = _SchedulerLeaseRenewal(self.scheduler_lease)
        try:
            renewal.ensure_held()
            metrics.replayed_ticks = self.replay_unpublished_ticks(
                lease_guard=renewal
            )
            deployments = self.repository.list_due_deployments(now)
            metrics.due_deployments = len(deployments)
            enqueued = metrics.replayed_ticks
            for deployment in deployments:
                renewal.ensure_held()
                lag_seconds = _scheduler_lag_seconds(deployment.schedule, now)
                if lag_seconds is not None:
                    metrics.scheduler_lag_seconds = max(
                        metrics.scheduler_lag_seconds,
                        lag_seconds,
                    )
                allowed, reason = self.repository.strategy_execution_allowed(
                    deployment
                )
                if not allowed:
                    self.repository.record_tick_blocked(deployment, now, reason)
                    metrics.blocked_ticks += 1
                    continue
                if deployment.mode != "automatic":
                    self.repository.record_tick_skipped(
                        deployment,
                        now,
                        "SUPERVISED_APPROVAL_REQUIRED",
                    )
                    metrics.skipped_ticks += 1
                    continue
                tick = build_automation_tick(deployment, now, self.queue_name)
                if self.repository.tick_was_enqueued(tick.event_id):
                    continue

                self.repository.record_tick_enqueued(tick)
                try:
                    published = self._publish_tick(tick)
                    if not published:
                        continue
                except SchedulerBackpressureError as error:
                    metrics.backpressure_rejections += 1
                    self.repository.record_tick_enqueue_failed(tick, error)
                    logger.warning(
                        "worker scheduler backpressure queue=%s limit=%s",
                        self.queue_name,
                        self.queue_backpressure_limit,
                    )
                    continue
                except Exception as error:
                    self.repository.record_tick_enqueue_failed(tick, error)
                    continue
                metrics.enqueued_ticks += 1
                enqueued += 1
            renewal.ensure_held()
            return enqueued
        finally:
            renewal.close()
            try:
                self.scheduler_lease.release()
            except Exception:
                logger.exception("worker scheduler lease release failed")
            self._record_metrics(metrics)

    def replay_unpublished_ticks(
        self,
        *,
        lease_guard: _SchedulerLeaseRenewal | None = None,
    ) -> int:
        replayed = 0
        for tick in self.repository.list_unpublished_ticks():
            if lease_guard is not None:
                lease_guard.ensure_held()
            try:
                published = self._publish_tick(tick)
                if not published:
                    continue
            except SchedulerLeaseLostError:
                raise
            except Exception as error:
                self.repository.record_tick_enqueue_failed(tick, error)
                continue
            replayed += 1
        return replayed

    def _publish_tick(self, tick: AutomationTick) -> bool:
        claim_id = uuid.uuid4().hex
        if not self.repository.claim_tick_publication(tick, claim_id):
            return False
        queue_name = stream_queue_name(tick.queue_name)
        try:
            if (
                self.queue_backpressure_limit is not None
                and self.queue_client.xlen(queue_name)
                >= self.queue_backpressure_limit
            ):
                raise SchedulerBackpressureError(
                    f"Queue {queue_name} reached its backpressure limit"
                )
            self.queue_client.xadd(
                queue_name,
                {
                    "event_id": tick.event_id,
                    "payload": json.dumps(tick.job_payload, sort_keys=True),
                },
                maxlen=self.stream_maxlen,
                approximate=True,
            )
            published = self.repository.record_tick_published(tick, claim_id)
            try:
                self._trim_stream(queue_name)
            except Exception:
                # Retention is best effort. A trim failure must not replay a
                # message that Redis already accepted.
                logger.exception(
                    "worker scheduler stream trim failed queue=%s",
                    queue_name,
                )
            return published
        except Exception:
            self.repository.release_tick_publication(tick, claim_id)
            raise

    def _record_metrics(self, metrics: SchedulerScanMetrics) -> None:
        self.last_metrics = metrics
        logger.info(
            "worker_scheduler_metrics due_deployments=%s replayed_ticks=%s "
            "enqueued_ticks=%s blocked_ticks=%s skipped_ticks=%s "
            "backpressure_rejections=%s scheduler_lag_seconds=%s "
            "lease_contention=%s",
            metrics.due_deployments,
            metrics.replayed_ticks,
            metrics.enqueued_ticks,
            metrics.blocked_ticks,
            metrics.skipped_ticks,
            metrics.backpressure_rejections,
            metrics.scheduler_lag_seconds,
            metrics.lease_contention,
        )

    def _trim_stream(self, queue_name: str) -> None:
        minimum = _safe_stream_trim_boundary(
            self.queue_client,
            queue_name,
            self.consumer_group,
        )
        if minimum is not None:
            self.queue_client.xtrim(
                queue_name,
                minid=minimum,
                approximate=True,
            )


def build_automation_tick(
    deployment: AutomationDeploymentRecord,
    now: datetime,
    queue_name: str = "stakes:paper_execution",
    *,
    cycle_id: str | None = None,
    event_id: str | None = None,
    tick_window: str | None = None,
) -> AutomationTick:
    tick_window = tick_window or _tick_window(deployment.schedule, now)
    request_key = (
        f"{deployment.platform_account_id}:"
        f"{deployment.id}:"
        f"{tick_window}:automation_tick"
    )
    job_id = f"job-{_digest(request_key)}"
    event_id = event_id or f"evt-{_digest(request_key)}"
    cycle_id = cycle_id or f"cycle-{_digest(request_key)}"
    trace_id = f"auto-{deployment.id}-{tick_window}"
    requested_by_user_id = deployment.supabase_user_id or "system"
    payload = {
        "automation_deployment_id": deployment.id,
        "strategy_version_id": deployment.strategy_version_id,
        "environment": deployment.environment,
        "mode": deployment.mode,
        "schedule": deployment.schedule,
        "tick_window": tick_window,
        "trigger": "automation_scheduler",
        "automation_cycle_id": cycle_id,
        "caps": deployment.caps,
    }
    if deployment.environment == "live":
        allocation = deployment.deployment_config.get("allocation")
        if isinstance(allocation, int | float) and not isinstance(allocation, bool):
            payload["pilot_capital_limit_usd"] = allocation
        elif isinstance(allocation, str):
            normalized_allocation = allocation.strip().replace("$", "").replace(
                ",", ""
            )
            try:
                parsed_allocation = float(normalized_allocation.rstrip("%"))
            except ValueError:
                parsed_allocation = None
            if parsed_allocation is not None:
                field = (
                    "pilot_strategy_allocation_pct"
                    if normalized_allocation.endswith("%")
                    else "pilot_capital_limit_usd"
                )
                payload[field] = parsed_allocation
        drawdown = deployment.deployment_config.get("strategy_drawdown_pct")
        if isinstance(drawdown, int | float) and not isinstance(drawdown, bool):
            payload["pilot_drawdown_pct"] = drawdown
    policy_version = deployment.deployment_config.get("strategy_policy_version")
    if policy_version is not None:
        payload["strategy_policy_version"] = policy_version
    job_payload = {
        "schema_version": 1,
        "attempts": 0,
        "job_id": job_id,
        "job_name": "paper_execution",
        "queue_name": queue_name,
        "platform_account_id": deployment.platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "environment": deployment.environment,
        "context": {
            "platform_account_id": deployment.platform_account_id,
            "requested_by_user_id": requested_by_user_id,
            "trace_id": trace_id,
            "correlation_id": trace_id,
            "environment": deployment.environment,
        },
        "request_key": request_key,
        "payload": payload,
    }
    event_payload = {
        **payload,
        "trace_id": trace_id,
        "correlation_id": trace_id,
        "job_id": job_id,
        "queue_name": queue_name,
        "request_key": request_key,
        "enqueued_at": now.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "job_payload": job_payload,
    }
    return AutomationTick(
        cycle_id=cycle_id,
        event_id=event_id,
        queue_name=queue_name,
        job_payload=job_payload,
        event_payload=event_payload,
        platform_account_id=deployment.platform_account_id,
        supabase_user_id=deployment.supabase_user_id,
        supabase_profile_id=deployment.supabase_profile_id,
        automation_deployment_id=deployment.id,
    )


def _is_due_deployment(
    deployment: AutomationDeploymentRecord,
    now: datetime,
) -> bool:
    if deployment.environment != "paper":
        return False
    normalized_schedule = deployment.schedule.strip().lower()
    if normalized_schedule == "manual":
        return False
    if not normalized_schedule.startswith(("hourly", "daily", "weekly")):
        return False
    return bool(_tick_window(deployment.schedule, now))


def _tick_window(schedule: str, now: datetime) -> str:
    utc_now = now.astimezone(UTC)
    normalized_schedule = schedule.strip().lower()
    if normalized_schedule.startswith("daily"):
        window = utc_now.strftime("%Y-%m-%d")
    elif normalized_schedule.startswith("hourly"):
        window = utc_now.strftime("%Y-%m-%dT%H")
    elif normalized_schedule.startswith("weekly"):
        window = utc_now.strftime("%G-W%V")
    else:
        window = utc_now.strftime("%Y-%m-%dT%H:%M")
    return f"{_schedule_slug(normalized_schedule)}:{window}"


def _scheduler_lag_seconds(schedule: str, now: datetime) -> float | None:
    window_start = _tick_window_start(schedule, now)
    if window_start is None:
        return None
    return max(0.0, (now.astimezone(UTC) - window_start).total_seconds())


def _tick_window_start(schedule: str, now: datetime) -> datetime | None:
    utc_now = now.astimezone(UTC)
    normalized_schedule = schedule.strip().lower()
    if normalized_schedule.startswith("hourly"):
        return utc_now.replace(minute=0, second=0, microsecond=0)
    if normalized_schedule.startswith("daily"):
        return utc_now.replace(hour=0, minute=0, second=0, microsecond=0)
    if normalized_schedule.startswith("weekly"):
        start_of_day = utc_now.replace(hour=0, minute=0, second=0, microsecond=0)
        return start_of_day - timedelta(days=utc_now.weekday())
    return None


def _schedule_slug(schedule: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", schedule).strip("-")
    return slug or "scheduled"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def _strategy_id_from_version_id(strategy_version_id: str) -> str:
    base_version = re.sub(r"-policy-v\d+$", "", strategy_version_id)
    if "-v" not in base_version:
        return base_version
    return base_version.rsplit("-v", maxsplit=1)[0]


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _quarantine_event_row(
    cursor: object,
    row: dict[str, object],
    error: Exception,
) -> None:
    event_id = row.get("id")
    if event_id is None:
        return
    failure = legacy_error_payload(error, retry_scheduled=False)
    cursor.execute(  # type: ignore[attr-defined]
        """
        update automation_events
        set payload = jsonb_build_object(
          'quarantined', true,
          'quarantine_reason', jsonb_build_object(
            'error_type', %s,
            'error_code', %s,
            'error_category', %s,
            'error', %s,
            'error_details', %s
          ),
          'original_payload', payload
        )
        where id = %s
          and event_type = 'automation_tick_enqueued'
          and coalesce(payload->>'published', 'false') <> 'true'
        """,
        (
            error.__class__.__name__,
            failure["code"],
            failure["category"],
            failure["message"],
            Jsonb(failure["details"]),
            event_id,
        ),
    )


def _deployment_from_row(row: dict[str, object]) -> AutomationDeploymentRecord:
    return AutomationDeploymentRecord(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        supabase_user_id=_optional_str(row["supabase_user_id"]),
        supabase_profile_id=_optional_str(row["supabase_profile_id"]),
        strategy_version_id=str(row["strategy_version_id"]),
        environment=str(row["environment"]),
        mode=str(row["mode"]),
        schedule=str(row["schedule"]),
        caps=dict(row["caps"] or {}),
        deployment_config=dict(row["deployment_config"] or {}),
    )


def _tick_from_event_row(row: dict[str, object]) -> AutomationTick:
    stored_event_payload = row["payload"]
    if not isinstance(stored_event_payload, dict):
        raise ValueError("Stored automation outbox payload must be an object")
    event_payload = dict(stored_event_payload)
    cycle_id = event_payload.get("automation_cycle_id")
    if not isinstance(cycle_id, str) or not cycle_id.strip():
        raise ValueError(
            "Stored automation outbox automation_cycle_id must be a non-empty string"
        )
    if event_payload.get("environment") != "paper":
        raise ValueError(
            "Stored automation outbox environment must be paper"
        )
    queue_name = _automation_queue_name(event_payload.get("queue_name"))
    if "job_payload" in event_payload:
        stored_job_payload = event_payload["job_payload"]
        if not isinstance(stored_job_payload, dict):
            raise ValueError(
                "Stored automation outbox job_payload must be an object"
            )
        job_payload = stored_job_payload
    else:
        trace_id = str(event_payload.get("trace_id") or row["id"])
        correlation_id = str(event_payload.get("correlation_id") or trace_id)
        event_payload = {
            **event_payload,
            "trace_id": trace_id,
            "correlation_id": correlation_id,
        }
        job_payload = {
            "schema_version": 1,
            "attempts": 0,
            "job_id": event_payload["job_id"],
            "job_name": "paper_execution",
            "queue_name": queue_name,
            "platform_account_id": row["platform_account_id"],
            "requested_by_user_id": row["supabase_user_id"] or "system",
            "trace_id": trace_id,
            "correlation_id": correlation_id,
            "environment": "paper",
            "context": {
                "platform_account_id": row["platform_account_id"],
                "requested_by_user_id": row["supabase_user_id"] or "system",
                "trace_id": trace_id,
                "correlation_id": correlation_id,
                "environment": "paper",
            },
            "request_key": event_payload["request_key"],
            "payload": {
                key: value
                for key, value in event_payload.items()
                if key
                not in {
                    "job_id",
                    "queue_name",
                    "request_key",
                    "enqueued_at",
                    "published",
                    "published_at",
                    "trace_id",
                    "correlation_id",
                    "job_payload",
                }
            },
        }
    parsed_job = parse_worker_job(json.dumps(job_payload, sort_keys=True))
    if parsed_job.platform_account_id != str(row["platform_account_id"]):
        raise ValueError(
            "Stored automation job account does not match its outbox row"
        )
    if parsed_job.job_name != "paper_execution":
        raise ValueError("Stored automation outbox job must be paper_execution")
    _validate_stored_job_identity(event_payload, row, parsed_job)
    return AutomationTick(
        cycle_id=cycle_id,
        event_id=str(row["id"]),
        queue_name=queue_name,
        job_payload=job_payload,
        event_payload=event_payload,
        platform_account_id=str(row["platform_account_id"]),
        supabase_user_id=(
            str(row["supabase_user_id"])
            if row["supabase_user_id"]
            else None
        ),
        supabase_profile_id=(
            str(row["supabase_profile_id"])
            if row["supabase_profile_id"]
            else None
        ),
        automation_deployment_id=str(row["automation_deployment_id"]),
    )


def _automation_queue_name(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Stored automation outbox queue is missing")
    queue_name = stream_queue_name(value)
    if queue_name != stream_queue_name("stakes:paper_execution"):
        raise ValueError(
            "Stored automation outbox queue must be paper_execution"
        )
    return queue_name


def _validate_stored_job_identity(
    event_payload: dict[str, object],
    row: dict[str, object],
    parsed_job: WorkerJobEnvelope,
) -> None:
    """Ensure a nested outbox job still describes its enclosing event."""

    if stream_queue_name(parsed_job.queue_name) != stream_queue_name(
        str(event_payload["queue_name"])
    ):
        raise ValueError(
            "Stored automation job queue does not match its outbox row"
        )
    if parsed_job.job_id != str(event_payload["job_id"]):
        raise ValueError(
            "Stored automation job ID does not match its outbox row"
        )
    if parsed_job.request_key != event_payload["request_key"]:
        raise ValueError(
            "Stored automation request key does not match its outbox row"
        )
    if parsed_job.trace_id != str(event_payload["trace_id"]):
        raise ValueError(
            "Stored automation trace does not match its outbox row"
        )
    if parsed_job.effective_correlation_id != str(
        event_payload["correlation_id"]
    ):
        raise ValueError(
            "Stored automation correlation does not match its outbox row"
        )
    if parsed_job.payload.get("automation_deployment_id") != str(
        row["automation_deployment_id"]
    ):
        raise ValueError(
            "Stored automation deployment does not match its outbox row"
        )

    event_metadata = {
        "job_payload",
        "job_id",
        "queue_name",
        "request_key",
        "enqueued_at",
        "published",
        "published_at",
        "publication_claim",
        "publication_claimed_at",
        "quarantined",
        "quarantine_reason",
        "trace_id",
        "correlation_id",
    }
    expected_payload = {
        key: value
        for key, value in event_payload.items()
        if key not in event_metadata
    }
    if parsed_job.payload != expected_payload:
        raise ValueError(
            "Stored automation job payload does not match its outbox row"
        )


def _safe_stream_trim_boundary(
    client: RedisPushClient,
    queue_name: str,
    consumer_group: str,
) -> str | None:
    """Return a MINID that preserves pending and undispatched entries."""

    try:
        groups = client.xinfo_groups(queue_name)
        group = next(
            (
                group
                for group in groups
                if _text_value(_mapping_value(group, "name")) == consumer_group
            ),
            None,
        )
        if group is None:
            return None
        last_delivered = _mapping_value(group, "last-delivered-id")
        if last_delivered is None:
            return None
        boundaries = [_text_value(last_delivered)]
        pending = client.xpending(queue_name, consumer_group)
        if isinstance(pending, Mapping):
            pending_min = pending.get("min") or pending.get(b"min")
            if pending_min:
                boundaries.append(_text_value(pending_min))
        return min(boundaries, key=_stream_id_key)
    except Exception:
        # Retention is best effort. Inspection errors must not affect publish.
        return None


def _mapping_value(
    mapping: Mapping[bytes | str, object],
    key: str,
) -> object | None:
    return mapping.get(key) or mapping.get(key.encode())


def _text_value(value: object | None) -> str:
    if isinstance(value, bytes):
        return value.decode()
    if isinstance(value, str):
        return value
    raise ValueError("Redis response value is not text")


def _stream_id_key(message_id: str) -> tuple[int, int]:
    major, separator, minor = message_id.partition("-")
    if not separator:
        raise ValueError(f"Invalid Redis stream ID: {message_id}")
    return int(major), int(minor)


def _cycle_identity(
    deployment: AutomationDeploymentRecord,
    now: datetime,
) -> tuple[str, str, str]:
    tick_window = _tick_window(deployment.schedule, now)
    request_key = (
        f"{deployment.platform_account_id}:"
        f"{deployment.id}:"
        f"{tick_window}:automation_tick"
    )
    digest = _digest(request_key)
    return f"cycle-{digest}", f"evt-{digest}", tick_window


def _deployment_input_snapshot(
    deployment: AutomationDeploymentRecord,
    now: datetime,
) -> dict[str, object]:
    return {
        "automation_deployment_id": deployment.id,
        "strategy_version_id": deployment.strategy_version_id,
        "environment": deployment.environment,
        "mode": deployment.mode,
        "schedule": deployment.schedule,
        "tick_window": _tick_window(deployment.schedule, now),
        "caps": deployment.caps,
        "strategy_policy_version": deployment.deployment_config.get(
            "strategy_policy_version"
        ),
    }


def _cycle_record(
    cycle_id: str,
    platform_account_id: str,
    deployment_id: str,
    input_snapshot: object,
    *,
    status: str,
    decision: dict[str, object],
    action: dict[str, object],
    result: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "id": cycle_id,
        "platform_account_id": platform_account_id,
        "automation_deployment_id": deployment_id,
        "status": status,
        "input_snapshot": input_snapshot,
        "decision": decision,
        "action": action,
        "result": result or {},
    }


def _insert_cycle(
    cursor: object,
    tick: AutomationTick,
    *,
    status: str,
    decision: dict[str, object],
    action: dict[str, object],
    result: dict[str, object] | None = None,
) -> None:
    cursor.execute(  # type: ignore[attr-defined]
        """
        insert into automation_cycles (
          id, platform_account_id, supabase_user_id, supabase_profile_id,
          automation_deployment_id, strategy_version_id, environment, mode,
          schedule, tick_window, idempotency_key, status, input_snapshot,
          decision, action, result, completed_at
        )
        values (
          %s, %s, %s, %s, %s, %s, %s, %s,
          %s, %s, %s, %s, %s, %s, %s, %s,
          case when %s = 'skipped' then now() else null end
        )
        on conflict (id) do update
        set status = excluded.status,
            input_snapshot = excluded.input_snapshot,
            decision = excluded.decision,
            action = excluded.action,
            result = excluded.result,
            completed_at = excluded.completed_at,
            updated_at = now()
        where automation_cycles.status in ('queued', 'skipped')
          and automation_cycles.platform_account_id = excluded.platform_account_id
        """,
        (
            tick.cycle_id,
            tick.platform_account_id,
            tick.supabase_user_id,
            tick.supabase_profile_id,
            tick.automation_deployment_id,
            tick.job_payload["payload"]["strategy_version_id"],
            tick.job_payload["payload"]["environment"],
            tick.job_payload["payload"]["mode"],
            tick.job_payload["payload"]["schedule"],
            tick.job_payload["payload"]["tick_window"],
            tick.job_payload["request_key"],
            status,
            Jsonb(tick.job_payload["payload"]),
            Jsonb(decision),
            Jsonb(action),
            Jsonb(result or {}),
            status,
        ),
    )
