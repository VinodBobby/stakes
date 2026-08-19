from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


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
    event_id: str
    queue_name: str
    job_payload: dict[str, object]
    event_payload: dict[str, object]
    platform_account_id: str
    supabase_user_id: str | None
    supabase_profile_id: str | None
    automation_deployment_id: str


class AutomationDeploymentRepository(Protocol):
    def list_due_deployments(
        self,
        now: datetime,
    ) -> list[AutomationDeploymentRecord]: ...

    def tick_was_enqueued(self, event_id: str) -> bool: ...

    def record_tick_enqueued(self, tick: AutomationTick) -> None: ...

    def strategy_execution_allowed(
        self,
        deployment: AutomationDeploymentRecord,
    ) -> tuple[bool, str]: ...

    def record_tick_blocked(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None: ...


class RedisPushClient(Protocol):
    def rpush(self, name: str, value: str) -> object: ...


class MemoryAutomationDeploymentRepository:
    def __init__(
        self,
        deployments: list[AutomationDeploymentRecord] | None = None,
    ) -> None:
        self.deployments = deployments or []
        self.events: dict[str, AutomationTick] = {}
        self.blocked_events: list[dict[str, object]] = []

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
        return event_id in self.events

    def record_tick_enqueued(self, tick: AutomationTick) -> None:
        self.events[tick.event_id] = tick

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


class PostgresAutomationDeploymentRepository:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def list_due_deployments(
        self,
        now: datetime,
    ) -> list[AutomationDeploymentRecord]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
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
                    from automation_deployments
                    where status = 'active'
                      and environment = 'paper'
                      and schedule <> 'manual'
                    order by platform_account_id, id
                    """
                )
                rows = cursor.fetchall()

        deployments = [_deployment_from_row(row) for row in rows]
        return [
            deployment
            for deployment in deployments
            if _is_due_deployment(deployment, now)
        ]

    def tick_was_enqueued(self, event_id: str) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select 1
                    from automation_events
                    where id = %s
                    limit 1
                    """,
                    (event_id,),
                )
                return cursor.fetchone() is not None

    def record_tick_enqueued(self, tick: AutomationTick) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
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
                        Jsonb(tick.event_payload),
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

    def record_tick_blocked(
        self,
        deployment: AutomationDeploymentRecord,
        now: datetime,
        reason: str,
    ) -> None:
        tick_window = _tick_window(deployment.schedule, now)
        event_id = f"evt-{_digest(f'{deployment.id}:{tick_window}:{reason}')}"
        with self._connect() as connection:
            with connection.cursor() as cursor:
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
                            }
                        ),
                    ),
                )

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, connect_timeout=2)


class AutomationScheduler:
    def __init__(
        self,
        *,
        repository: AutomationDeploymentRepository,
        queue_client: RedisPushClient,
        queue_name: str = "stakes:paper_execution",
    ) -> None:
        self.repository = repository
        self.queue_client = queue_client
        self.queue_name = queue_name

    def enqueue_due_ticks(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        enqueued = 0
        for deployment in self.repository.list_due_deployments(now):
            allowed, reason = self.repository.strategy_execution_allowed(deployment)
            if not allowed:
                self.repository.record_tick_blocked(deployment, now, reason)
                continue
            tick = build_automation_tick(deployment, now, self.queue_name)
            if self.repository.tick_was_enqueued(tick.event_id):
                continue

            self.queue_client.rpush(
                tick.queue_name,
                json.dumps(tick.job_payload, sort_keys=True),
            )
            self.repository.record_tick_enqueued(tick)
            enqueued += 1
        return enqueued


def build_automation_tick(
    deployment: AutomationDeploymentRecord,
    now: datetime,
    queue_name: str = "stakes:paper_execution",
) -> AutomationTick:
    tick_window = _tick_window(deployment.schedule, now)
    request_key = (
        f"{deployment.platform_account_id}:"
        f"{deployment.id}:"
        f"{tick_window}:automation_tick"
    )
    job_id = f"job-{_digest(request_key)}"
    event_id = f"evt-{_digest(request_key)}"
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
    }
    policy_version = deployment.deployment_config.get("strategy_policy_version")
    if policy_version is not None:
        payload["strategy_policy_version"] = policy_version
    job_payload = {
        "job_id": job_id,
        "job_name": "paper_execution",
        "queue_name": queue_name,
        "platform_account_id": deployment.platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "request_key": request_key,
        "payload": payload,
    }
    event_payload = {
        **payload,
        "job_id": job_id,
        "queue_name": queue_name,
        "request_key": request_key,
        "enqueued_at": now.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }
    return AutomationTick(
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
    if deployment.schedule.strip().lower() == "manual":
        return False
    return bool(_tick_window(deployment.schedule, now))


def _tick_window(schedule: str, now: datetime) -> str:
    utc_now = now.astimezone(UTC)
    normalized_schedule = schedule.strip().lower()
    if normalized_schedule.startswith("daily"):
        window = utc_now.strftime("%Y-%m-%d")
    elif normalized_schedule.startswith("hourly"):
        window = utc_now.strftime("%Y-%m-%dT%H")
    else:
        window = utc_now.strftime("%Y-%m-%dT%H:%M")
    return f"{_schedule_slug(normalized_schedule)}:{window}"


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
