from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.audit_events import _audit_event_row, _build_audit_event, record_audit_event
from app.config import settings
from app.schemas import (
    AuditEventResponse,
    BacktestResultResponse,
    CreateStrategyRequest,
    StrategyExecutionRulesResponse,
    StrategyLifecycleEventResponse,
    StrategyLifecycleStatus,
    StrategyLifecycleTransitionRequest,
    StrategyPolicyResponse,
    StrategyPolicyRevisionRequest,
    StrategyTargetResponse,
    StrategyTriggersResponse,
    StrategyVersionResponse,
)

APPROVED_LIFECYCLES = frozenset({"approved", "pilot", "active"})
_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"review", "retired"}),
    "review": frozenset({"draft", "approved", "retired"}),
    "approved": frozenset({"pilot", "active", "paused", "retired"}),
    "pilot": frozenset({"active", "paused", "retired"}),
    "active": frozenset({"paused", "retired"}),
    "paused": frozenset({"pilot", "active", "retired"}),
    "retired": frozenset(),
}


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class StrategyPolicyRepository(Protocol):
    def get(
        self,
        platform_account_id: str,
        strategy_id: str,
    ) -> StrategyPolicyResponse | None: ...

    def list_policies(
        self,
        platform_account_id: str,
    ) -> list[StrategyPolicyResponse]: ...

    def upsert(self, policy: StrategyPolicyResponse) -> None: ...

    def list_events(
        self,
        platform_account_id: str,
        strategy_id: str,
    ) -> list[StrategyLifecycleEventResponse]: ...

    def append_event(self, event: StrategyLifecycleEventResponse) -> None: ...

    def save(
        self,
        policy: StrategyPolicyResponse,
        event: StrategyLifecycleEventResponse,
        audit_event: AuditEventResponse | None = None,
        expected_previous: StrategyPolicyResponse | None = None,
    ) -> None: ...


class MemoryStrategyPolicyRepository:
    """In-process strategy policy store for local auth mode and unit tests."""

    def __init__(self) -> None:
        self._policies: dict[tuple[str, str], StrategyPolicyResponse] = {}
        self._events: dict[str, StrategyLifecycleEventResponse] = {}

    def get(
        self,
        platform_account_id: str,
        strategy_id: str,
    ) -> StrategyPolicyResponse | None:
        return self._policies.get((platform_account_id, strategy_id))

    def list_policies(
        self,
        platform_account_id: str,
    ) -> list[StrategyPolicyResponse]:
        return sorted(
            (
                policy
                for (account_id, _), policy in self._policies.items()
                if account_id == platform_account_id
            ),
            key=lambda policy: policy.strategy_id,
        )

    def upsert(self, policy: StrategyPolicyResponse) -> None:
        self._policies[(policy.platform_account_id, policy.strategy_id)] = policy

    def list_events(
        self,
        platform_account_id: str,
        strategy_id: str,
    ) -> list[StrategyLifecycleEventResponse]:
        return sorted(
            (
                event
                for event in self._events.values()
                if event.platform_account_id == platform_account_id
                and event.strategy_id == strategy_id
            ),
            key=lambda event: (event.policy_version, event.created_at, event.event_id),
        )

    def append_event(self, event: StrategyLifecycleEventResponse) -> None:
        self._events.setdefault(event.event_id, event)

    def save(
        self,
        policy: StrategyPolicyResponse,
        event: StrategyLifecycleEventResponse,
        audit_event: AuditEventResponse | None = None,
        expected_previous: StrategyPolicyResponse | None = None,
    ) -> None:
        if expected_previous is not None:
            current = self.get(policy.platform_account_id, policy.strategy_id)
            if current is None or _persisted_policy_identity(
                current
            ) != _persisted_policy_identity(expected_previous):
                raise HTTPException(status_code=409, detail="STRATEGY_DRAFT_CONFLICT")
        existing_event = self._events.get(event.event_id)
        if existing_event is not None:
            if _event_payload_identity(existing_event) != _event_payload_identity(
                event
            ):
                raise HTTPException(
                    status_code=409,
                    detail="STRATEGY_EVENT_CONFLICT",
                )
            return
        self.upsert(policy)
        self._events.setdefault(event.event_id, event)

    def clear(self) -> None:
        self._policies.clear()
        self._events.clear()


class PostgresStrategyPolicyRepository:
    """Postgres-backed version store with append-only policy events."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def get(
        self,
        platform_account_id: str,
        strategy_id: str,
    ) -> StrategyPolicyResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select policy
                    from strategy_policy_versions
                    where platform_account_id = %s
                      and strategy_id = %s
                    order by policy_version desc
                    limit 1
                    """,
                    (platform_account_id, strategy_id),
                )
                row = cursor.fetchone()
        return StrategyPolicyResponse.model_validate(row[0]) if row else None

    def list_policies(
        self,
        platform_account_id: str,
    ) -> list[StrategyPolicyResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct on (strategy_id) policy
                    from strategy_policy_versions
                    where platform_account_id = %s
                    order by strategy_id, policy_version desc
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [StrategyPolicyResponse.model_validate(row[0]) for row in rows]

    def upsert(self, policy: StrategyPolicyResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into strategy_policy_versions (
                      id,
                      platform_account_id,
                      strategy_id,
                      strategy_version_id,
                      policy_version,
                      lifecycle_status,
                      policy,
                      owner_user_id
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do update
                    set lifecycle_status = excluded.lifecycle_status,
                        policy = excluded.policy,
                        owner_user_id = excluded.owner_user_id,
                        updated_at = now()
                    """,
                    (
                        _policy_row_id(policy),
                        policy.platform_account_id,
                        policy.strategy_id,
                        policy.strategy_version_id,
                        policy.policy_version,
                        policy.lifecycle,
                        Jsonb(policy.model_dump(mode="json")),
                        policy.owner_user_id,
                    ),
                )

    def list_events(
        self,
        platform_account_id: str,
        strategy_id: str,
    ) -> list[StrategyLifecycleEventResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select event_payload
                    from strategy_policy_events
                    where platform_account_id = %s
                      and strategy_id = %s
                    order by policy_version, created_at, id
                    """,
                    (platform_account_id, strategy_id),
                )
                rows = cursor.fetchall()
        return [StrategyLifecycleEventResponse.model_validate(row[0]) for row in rows]

    def append_event(self, event: StrategyLifecycleEventResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into strategy_policy_events (
                      id,
                      platform_account_id,
                      strategy_id,
                      strategy_version_id,
                      policy_version,
                      event_type,
                      event_payload
                    )
                    values (%s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do nothing
                    """,
                    (
                        event.event_id,
                        event.platform_account_id,
                        event.strategy_id,
                        event.strategy_version_id,
                        event.policy_version,
                        event.event_type,
                        Jsonb(event.model_dump(mode="json")),
                    ),
                )

    def save(
        self,
        policy: StrategyPolicyResponse,
        event: StrategyLifecycleEventResponse,
        audit_event: AuditEventResponse | None = None,
        expected_previous: StrategyPolicyResponse | None = None,
    ) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select pg_advisory_xact_lock(
                        hashtextextended(%s, 0)
                    )
                    """,
                    (
                        f"stakes:strategy-policy:{policy.platform_account_id}:"
                        f"{policy.strategy_id}",
                    ),
                )
                if expected_previous is not None:
                    cursor.execute(
                        """
                        select policy from strategy_policy_versions
                        where platform_account_id = %s and strategy_id = %s
                        order by policy_version desc limit 1
                        """,
                        (policy.platform_account_id, policy.strategy_id),
                    )
                    row = cursor.fetchone()
                    current = (
                        StrategyPolicyResponse.model_validate(row[0]) if row else None
                    )
                    if current is None or _persisted_policy_identity(
                        current
                    ) != _persisted_policy_identity(expected_previous):
                        raise HTTPException(
                            status_code=409, detail="STRATEGY_DRAFT_CONFLICT"
                        )
                cursor.execute(
                    """
                    insert into strategy_policy_versions (
                      id, platform_account_id, strategy_id, strategy_version_id,
                      policy_version, lifecycle_status, policy, owner_user_id
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (
                        platform_account_id, strategy_id, policy_version
                    ) do nothing
                    returning policy
                    """,
                    (
                        _policy_row_id(policy),
                        policy.platform_account_id,
                        policy.strategy_id,
                        policy.strategy_version_id,
                        policy.policy_version,
                        policy.lifecycle,
                        Jsonb(policy.model_dump(mode="json")),
                        policy.owner_user_id,
                    ),
                )
                inserted_policy = cursor.fetchone()
                if inserted_policy is None:
                    cursor.execute(
                        """
                        select policy
                        from strategy_policy_versions
                        where platform_account_id = %s
                          and strategy_id = %s
                          and policy_version = %s
                        for update
                        """,
                        (
                            policy.platform_account_id,
                            policy.strategy_id,
                            policy.policy_version,
                        ),
                    )
                    existing_row = cursor.fetchone()
                    if existing_row is None:
                        raise HTTPException(
                            status_code=409,
                            detail="STRATEGY_POLICY_CONFLICT_RETRY",
                        )
                    existing_policy = StrategyPolicyResponse.model_validate(
                        existing_row[0]
                    )
                    if _persisted_policy_identity(
                        existing_policy
                    ) != _persisted_policy_identity(policy):
                        raise HTTPException(
                            status_code=409,
                            detail="STRATEGY_POLICY_VERSION_CONFLICT",
                        )

                cursor.execute(
                    """
                    insert into strategy_policy_events (
                      id, platform_account_id, strategy_id, strategy_version_id,
                      policy_version, event_type, event_payload
                    )
                    values (%s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do nothing
                    returning id
                    """,
                    (
                        event.event_id,
                        event.platform_account_id,
                        event.strategy_id,
                        event.strategy_version_id,
                        event.policy_version,
                        event.event_type,
                        Jsonb(event.model_dump(mode="json")),
                    ),
                )
                event_inserted = cursor.fetchone() is not None
                if not event_inserted:
                    cursor.execute(
                        """
                        select event_payload
                        from strategy_policy_events
                        where id = %s
                        for update
                        """,
                        (event.event_id,),
                    )
                    existing_event_row = cursor.fetchone()
                    if existing_event_row is None:
                        raise HTTPException(
                            status_code=409,
                            detail="STRATEGY_EVENT_CONFLICT_RETRY",
                        )
                    existing_event = StrategyLifecycleEventResponse.model_validate(
                        existing_event_row[0]
                    )
                    if _event_payload_identity(
                        existing_event
                    ) != _event_payload_identity(event):
                        raise HTTPException(
                            status_code=409,
                            detail="STRATEGY_EVENT_CONFLICT",
                        )
                if audit_event is not None and event_inserted:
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
                          %(id)s, %(platform_account_id)s, %(supabase_user_id)s,
                          %(supabase_profile_id)s, %(connected_broker_account_id)s,
                          %(broker_credential_id)s, %(credential_source)s,
                          %(event_type)s, %(actor_user_id)s, %(action)s,
                          %(resource_type)s, %(resource_id)s, %(metadata)s,
                          %(created_at)s
                        )
                        on conflict (id) do nothing
                        """,
                        _audit_event_row(audit_event),
                    )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_repository = MemoryStrategyPolicyRepository()
_postgres_repository: PostgresStrategyPolicyRepository | None = None


def default_strategy_policy_repository() -> StrategyPolicyRepository:
    if settings.strategy_policy_store == "memory":
        return _memory_repository
    if settings.strategy_policy_store != "postgres":
        raise RuntimeError("STAKES_STRATEGY_POLICY_STORE must be memory or postgres")

    global _postgres_repository
    if _postgres_repository is None:
        from app.database import database_pool

        _postgres_repository = PostgresStrategyPolicyRepository(
            settings.database_url, pool=database_pool
        )
    return _postgres_repository


def reset_strategy_policy_repository() -> None:
    _memory_repository.clear()


def _policy_row_id(policy: StrategyPolicyResponse) -> str:
    return "sp-" + _stable_key(
        [policy.platform_account_id, policy.strategy_id, str(policy.policy_version)]
    )


def _stable_key(parts: Sequence[str]) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def _event_id(
    *,
    policy: StrategyPolicyResponse,
    event_type: str,
    policy_version: int,
    from_lifecycle: StrategyLifecycleStatus | None,
    to_lifecycle: StrategyLifecycleStatus,
    event_sequence: int,
) -> str:
    return "spe-" + _stable_key(
        [
            policy.platform_account_id,
            policy.strategy_id,
            policy.strategy_version_id,
            event_type,
            str(policy_version),
            from_lifecycle or "none",
            to_lifecycle,
            str(event_sequence),
        ]
    )


def _validate_target_range(
    target_range_min: float | None,
    target_range_max: float | None,
) -> None:
    if (target_range_min is None) != (target_range_max is None):
        raise HTTPException(
            status_code=422,
            detail="TARGET_RANGE_REQUIRES_MIN_AND_MAX",
        )
    if (
        target_range_min is not None
        and target_range_max is not None
        and target_range_min > target_range_max
    ):
        raise HTTPException(
            status_code=422,
            detail="TARGET_RANGE_MIN_EXCEEDS_MAX",
        )


def _canonical_exit_plan(
    strategy_type: str,
    exit_plan: list[str],
    default_exit_plan: list[str],
) -> list[str]:
    if not exit_plan:
        return default_exit_plan
    allowed = (
        {"price_below_moving_average"}
        if strategy_type == "single_stock_vs_cash"
        else {"cash_defense_price_below_moving_average"}
    )
    if len(exit_plan) != 1 or exit_plan[0] not in allowed:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "EXIT_PLAN_NOT_COMPILABLE",
                "allowed_conditions": sorted(allowed),
            },
        )
    return [exit_plan[0]]


def _policy_identity(policy: StrategyPolicyResponse) -> dict[str, object]:
    return policy.model_dump(
        mode="json",
        exclude={
            "lifecycle",
            "execution_version_id",
            "policy_version",
            "approval_history",
            "updated_at",
        },
    )


def _persisted_policy_identity(policy: StrategyPolicyResponse) -> dict[str, object]:
    return policy.model_dump(
        mode="json",
        exclude={"approval_history", "updated_at"},
    )


def _event_payload_identity(
    event: StrategyLifecycleEventResponse,
) -> dict[str, object]:
    return event.model_dump(mode="json", exclude={"created_at"})


def _risk_policy(platform_account_id: str):
    from app.operations import get_risk_policy

    return get_risk_policy(platform_account_id)


def _policy_risk_violations(policy: StrategyPolicyResponse) -> list[str]:
    risk_policy = _risk_policy(policy.platform_account_id)
    allocations = policy.position_size_by_symbol
    violations = [
        f"POLICY_POSITION_EXCEEDS_SINGLE_POSITION_LIMIT:{symbol}"
        for symbol, allocation in allocations.items()
        if allocation > risk_policy.max_single_position_pct
    ]
    if sum(allocations.values()) > risk_policy.max_strategy_allocation_pct:
        violations.append("POLICY_ALLOCATION_EXCEEDS_STRATEGY_LIMIT")
    if 100 - sum(allocations.values()) < risk_policy.cash_buffer_pct:
        violations.append("POLICY_CASH_BUFFER_BELOW_ACCOUNT_LIMIT")
    return violations


def _enforce_policy_risk_limits(policy: StrategyPolicyResponse) -> None:
    violations = _policy_risk_violations(policy)
    if violations:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "STRATEGY_RISK_LIMITS_EXCEEDED",
                "reason_codes": violations,
            },
        )


def _cap_legacy_policy_to_risk_limits(
    policy: StrategyPolicyResponse,
) -> StrategyPolicyResponse:
    risk_policy = _risk_policy(policy.platform_account_id)
    allocations = {
        symbol: min(allocation, risk_policy.max_single_position_pct)
        for symbol, allocation in policy.position_size_by_symbol.items()
    }
    total = sum(allocations.values())
    if total > risk_policy.max_strategy_allocation_pct:
        scale = risk_policy.max_strategy_allocation_pct / total
        allocations = {
            symbol: round(allocation * scale, 2)
            for symbol, allocation in allocations.items()
        }
    return policy.model_copy(
        update={
            "position_size_pct": round(sum(allocations.values()), 2),
            "position_size_by_symbol": allocations,
        }
    )


def _record_event(
    *,
    policy: StrategyPolicyResponse,
    event_type: str,
    from_lifecycle: StrategyLifecycleStatus | None,
    to_lifecycle: StrategyLifecycleStatus,
    policy_version: int,
    changed_fields: list[str],
    reason: str,
    evidence: list[str],
    actor_user_id: str,
) -> StrategyLifecycleEventResponse:
    event = StrategyLifecycleEventResponse(
        event_id=_event_id(
            policy=policy,
            event_type=event_type,
            policy_version=policy_version,
            from_lifecycle=from_lifecycle,
            to_lifecycle=to_lifecycle,
            event_sequence=len(policy.approval_history),
        ),
        platform_account_id=policy.platform_account_id,
        strategy_id=policy.strategy_id,
        strategy_version_id=policy.strategy_version_id,
        event_type=event_type,  # type: ignore[arg-type]
        from_lifecycle=from_lifecycle,
        to_lifecycle=to_lifecycle,
        policy_version=policy_version,
        changed_fields=changed_fields,
        reason=reason,
        evidence=evidence,
        actor_user_id=actor_user_id,
        created_at=_timestamp(),
    )
    return event


def _save_event(
    *,
    repository: StrategyPolicyRepository,
    policy: StrategyPolicyResponse,
    event: StrategyLifecycleEventResponse,
    expected_previous: StrategyPolicyResponse | None = None,
) -> None:
    action_by_event = {
        "created": "strategy.created",
        "lifecycle_changed": "strategy.lifecycle_changed",
        "policy_revised": "strategy.policy_revised",
    }
    reason_codes_by_event = {
        "created": ["STRATEGY_VERSION_CREATED"],
        "lifecycle_changed": [f"STRATEGY_LIFECYCLE_{event.to_lifecycle.upper()}"],
        "policy_revised": ["STRATEGY_POLICY_VERSION_CREATED", *event.changed_fields],
    }
    action = action_by_event[event.event_type]
    audit_event = _build_audit_event(
        platform_account_id=policy.platform_account_id,
        actor_type="system" if event.actor_user_id == "system" else "user",
        actor_id=event.actor_user_id,
        action=action,  # type: ignore[arg-type]
        object_type="strategy",
        object_id=event.event_id,
        reason_codes=reason_codes_by_event[event.event_type],
        occurred_at=event.created_at,
    )
    if isinstance(repository, PostgresStrategyPolicyRepository):
        repository.save(
            policy, event, audit_event=audit_event, expected_previous=expected_previous
        )
        return
    if expected_previous is None:
        repository.save(policy, event)
    else:
        repository.save(policy, event, expected_previous=expected_previous)
    record_audit_event(
        platform_account_id=policy.platform_account_id,
        actor_type=audit_event.actor_type,
        actor_id=audit_event.actor_id,
        action=action,  # type: ignore[arg-type]
        object_type="strategy",
        object_id=event.event_id,
        reason_codes=audit_event.reason_codes,
        occurred_at=event.created_at,
    )


def _policy_from_version(
    version: StrategyVersionResponse,
    *,
    platform_account_id: str,
    thesis: str,
    cadence: str,
    review_date: str | None,
    target_unit: str,
    target_value: float | None,
    target_range_min: float | None,
    target_range_max: float | None,
    sentiment_triggers: list[str],
    condition_triggers: list[str],
    position_size_pct: float | None,
    exit_plan: list[str],
    owner_user_id: str,
    lifecycle: StrategyLifecycleStatus,
) -> StrategyPolicyResponse:
    _validate_target_range(target_range_min, target_range_max)
    symbols = [symbol for symbol in version.universe_symbols if symbol != "CASH"]
    if len(symbols) not in {1, 2}:
        raise HTTPException(status_code=422, detail="STOCK_SCOPE_MUST_BE_ONE_OR_TWO")
    if target_value is not None and (
        target_range_min is not None or target_range_max is not None
    ):
        raise HTTPException(
            status_code=422,
            detail="TARGET_VALUE_AND_RANGE_ARE_MUTUALLY_EXCLUSIVE",
        )
    if version.strategy_type == "single_stock_vs_cash":
        if position_size_pct is None:
            position_size_pct = version.target_stock_allocation_pct
        default_exit_plan = [version.exit_rule.condition]
    else:
        position_size_pct = sum(version.target_stock_allocations_pct)
        default_exit_plan = [version.cash_defense_rule.condition]
    exit_plan = _canonical_exit_plan(
        version.strategy_type, exit_plan, default_exit_plan
    )
    if version.strategy_type == "single_stock_vs_cash":
        position_size_by_symbol = {symbols[0]: position_size_pct}
    else:
        position_size_by_symbol = dict(
            zip(symbols, version.target_stock_allocations_pct, strict=True)
        )

    return StrategyPolicyResponse(
        strategy_id=version.strategy_id,
        strategy_version_id=version.strategy_version_id,
        execution_version_id=version.strategy_version_id,
        platform_account_id=platform_account_id,
        name=version.name,
        strategy_type=version.strategy_type,
        lifecycle=lifecycle,
        cadence=cadence,  # type: ignore[arg-type]
        thesis=thesis,
        symbols=symbols,
        target=StrategyTargetResponse(
            unit=target_unit,  # type: ignore[arg-type]
            value=target_value,
            range_min=target_range_min,
            range_max=target_range_max,
        ),
        execution_rules=(
            StrategyExecutionRulesResponse(
                entry=version.entry_rule,
                exit=version.exit_rule,
                rebalance=version.rebalance_rule,
            )
            if version.strategy_type == "single_stock_vs_cash"
            else StrategyExecutionRulesResponse(
                rebalance=version.rebalance_rule,
                switch=version.switch_rule,
                cash_defense=version.cash_defense_rule,
            )
        ),
        review_date=review_date,
        triggers=StrategyTriggersResponse(
            sentiment=sentiment_triggers,
            conditions=condition_triggers,
        ),
        position_size_pct=position_size_pct,
        position_size_by_symbol=position_size_by_symbol,
        exit_plan=exit_plan,
        owner_user_id=owner_user_id,
        policy_version=1,
        approval_history=[],
        version_immutable=True,
        updated_at=_timestamp(),
    )


def register_strategy_policy(
    platform_account_id: str,
    version: StrategyVersionResponse,
    request: CreateStrategyRequest,
    *,
    owner_user_id: str,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    active_repository = repository or default_strategy_policy_repository()
    policy = _policy_from_version(
        version,
        platform_account_id=platform_account_id,
        thesis=request.thesis,
        cadence=request.cadence,
        review_date=request.review_date,
        target_unit=request.target_unit,
        target_value=request.target_value,
        target_range_min=request.target_range_min,
        target_range_max=request.target_range_max,
        sentiment_triggers=request.sentiment_triggers,
        condition_triggers=request.condition_triggers,
        position_size_pct=request.position_size_pct,
        exit_plan=request.exit_plan,
        owner_user_id=owner_user_id,
        lifecycle="draft",
    )
    policy = policy.model_copy(
        update={"draft_request": request.model_copy(update={"owner_user_id": None})}
    )
    policy = (
        _cap_legacy_policy_to_risk_limits(policy)
        if request.position_size_pct is None
        or version.strategy_type == "two_stock_relative_strength_vs_cash"
        else policy
    )
    _enforce_policy_risk_limits(policy)
    existing = active_repository.get(platform_account_id, version.strategy_id)
    if existing is not None:
        if _policy_identity(existing) != _policy_identity(policy):
            raise HTTPException(
                status_code=409,
                detail="STRATEGY_ID_ALREADY_EXISTS_WITH_DIFFERENT_POLICY",
            )
        raise HTTPException(status_code=409, detail="STRATEGY_ALREADY_EXISTS")
    event = _record_event(
        policy=policy,
        event_type="created",
        from_lifecycle=None,
        to_lifecycle="draft",
        policy_version=1,
        changed_fields=[],
        reason="STRATEGY_POLICY_CREATED",
        evidence=[],
        actor_user_id=owner_user_id,
    )
    policy = policy.model_copy(update={"approval_history": [event]})
    _save_event(repository=active_repository, policy=policy, event=event)
    return policy


def update_strategy_draft(
    platform_account_id: str,
    strategy_id: str,
    request: CreateStrategyRequest,
    *,
    expected_policy_version: int,
    actor_user_id: str,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    from app.strategies import build_strategy_version

    active_repository = repository or default_strategy_policy_repository()
    current = get_strategy_policy(
        platform_account_id, strategy_id, repository=active_repository
    )
    if current.lifecycle != "draft":
        raise HTTPException(status_code=409, detail="STRATEGY_NOT_DRAFT")
    if current.policy_version != expected_policy_version:
        raise HTTPException(status_code=409, detail="STRATEGY_DRAFT_CONFLICT")
    if request.ai_generated:
        raise HTTPException(
            status_code=422, detail="STRATEGY_GENERATION_NOT_CONFIGURED"
        )
    version = build_strategy_version(platform_account_id, request)
    if version.strategy_type != current.strategy_type:
        raise HTTPException(status_code=422, detail="STRATEGY_DRAFT_TYPE_IMMUTABLE")
    updated = _policy_from_version(
        version,
        platform_account_id=platform_account_id,
        thesis=request.thesis,
        cadence=request.cadence,
        review_date=request.review_date,
        target_unit=request.target_unit,
        target_value=request.target_value,
        target_range_min=request.target_range_min,
        target_range_max=request.target_range_max,
        sentiment_triggers=request.sentiment_triggers,
        condition_triggers=request.condition_triggers,
        position_size_pct=request.position_size_pct,
        exit_plan=request.exit_plan,
        owner_user_id=current.owner_user_id,
        lifecycle="draft",
    )
    if (
        request.position_size_pct is None
        or version.strategy_type == "two_stock_relative_strength_vs_cash"
    ):
        updated = _cap_legacy_policy_to_risk_limits(updated)
    _enforce_policy_risk_limits(updated)
    next_version = current.policy_version + 1
    updated = updated.model_copy(
        update={
            "strategy_id": current.strategy_id,
            "strategy_version_id": current.strategy_version_id,
            "execution_version_id": (
                f"{current.strategy_version_id}-policy-v{next_version}"
            ),
            "policy_version": next_version,
            "approval_history": current.approval_history,
            "draft_request": request.model_copy(update={"owner_user_id": None}),
        }
    )
    event = _record_event(
        policy=updated,
        event_type="policy_revised",
        from_lifecycle="draft",
        to_lifecycle="draft",
        policy_version=next_version,
        changed_fields=["draft"],
        reason="STRATEGY_DRAFT_UPDATED",
        evidence=[],
        actor_user_id=actor_user_id,
    )
    updated = updated.model_copy(
        update={"approval_history": [*current.approval_history, event]}
    )
    _save_event(
        repository=active_repository,
        policy=updated,
        event=event,
        expected_previous=current,
    )
    return updated


def _sample_policy(
    platform_account_id: str,
    strategy_id: str,
    repository: StrategyPolicyRepository,
) -> StrategyPolicyResponse | None:
    from app.strategies import sample_strategy_versions

    strategy = next(
        (
            version
            for version in sample_strategy_versions(platform_account_id)
            if version.strategy_id == strategy_id
        ),
        None,
    )
    if strategy is None:
        return None
    policy = _policy_from_version(
        strategy,
        platform_account_id=platform_account_id,
        thesis="Approved sample strategy for paper-only workflow.",
        cadence="long_term",
        review_date=None,
        target_unit="price",
        target_value=None,
        target_range_min=None,
        target_range_max=None,
        sentiment_triggers=[],
        condition_triggers=[],
        position_size_pct=None,
        exit_plan=[],
        owner_user_id="system",
        lifecycle="approved",
    )
    policy = _cap_legacy_policy_to_risk_limits(policy)
    event = _record_event(
        policy=policy,
        event_type="created",
        from_lifecycle=None,
        to_lifecycle="approved",
        policy_version=1,
        changed_fields=[],
        reason="APPROVED_SAMPLE_STRATEGY",
        evidence=[],
        actor_user_id="system",
    )
    policy = policy.model_copy(update={"approval_history": [event]})
    _save_event(repository=repository, policy=policy, event=event)
    return policy


def get_strategy_policy(
    platform_account_id: str,
    strategy_id: str,
    *,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    active_repository = repository or default_strategy_policy_repository()
    policy = active_repository.get(platform_account_id, strategy_id)
    if policy is not None:
        return policy
    policy = _sample_policy(platform_account_id, strategy_id, active_repository)
    if policy is None:
        raise HTTPException(status_code=404, detail="STRATEGY_NOT_FOUND")
    return policy


def strategy_id_from_version_id(strategy_version_id: str) -> str:
    normalized = re.sub(r"-policy-v\d+$", "", strategy_version_id)
    if "-v" not in normalized:
        raise HTTPException(status_code=422, detail="INVALID_STRATEGY_VERSION_ID")
    return normalized.rsplit("-v", maxsplit=1)[0]


def validate_backtest_strategy(
    platform_account_id: str,
    strategy_version_id: str,
    symbol: str,
    *,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    """Require a backtest to use the current stored single-stock policy."""
    strategy_id = strategy_id_from_version_id(strategy_version_id)
    policy = get_strategy_policy(
        platform_account_id,
        strategy_id,
        repository=repository,
    )
    normalized_symbol = symbol.strip().upper()
    if policy.execution_version_id != strategy_version_id:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "STRATEGY_VERSION_MISMATCH",
                "expected": policy.execution_version_id,
                "received": strategy_version_id,
            },
        )
    if policy.strategy_type != "single_stock_vs_cash":
        raise HTTPException(
            status_code=422,
            detail="BACKTEST_STRATEGY_TYPE_UNSUPPORTED",
        )
    if policy.symbols != [normalized_symbol]:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "BACKTEST_SYMBOL_MISMATCH",
                "expected": policy.symbols,
                "received": normalized_symbol,
            },
        )
    return policy


def backtest_strategy_definition(
    policy: StrategyPolicyResponse,
) -> dict[str, object]:
    entry_rule = policy.execution_rules.entry
    exit_rule = policy.execution_rules.exit
    rebalance_rule = policy.execution_rules.rebalance
    return {
        "strategy_id": policy.strategy_id,
        "strategy_version_id": policy.execution_version_id,
        "strategy_type": policy.strategy_type,
        "symbols": list(policy.symbols),
        "execution_rules_applied": True,
        "position_size_by_symbol": dict(policy.position_size_by_symbol),
        "target_stock_allocation_pct": policy.position_size_by_symbol[
            policy.symbols[0]
        ],
        "entry_moving_average_days": (
            entry_rule.moving_average_days if entry_rule else None
        ),
        "exit_moving_average_days": (
            exit_rule.moving_average_days if exit_rule else None
        ),
        "rebalance_drift_threshold_pct": (
            rebalance_rule.drift_threshold_pct if rebalance_rule else None
        ),
    }


def strategy_for_execution(
    policy: StrategyPolicyResponse,
) -> StrategyVersionResponse:
    from app.schemas import (
        CreateSingleStockStrategyRequest,
        CreateTwoStockStrategyRequest,
    )
    from app.strategies import (
        build_single_stock_strategy_version,
        build_two_stock_strategy_version,
    )

    risk_policy = _risk_policy(policy.platform_account_id)
    use_configured_symbols = policy.owner_user_id != "system"
    if policy.strategy_type == "single_stock_vs_cash":
        position_size = policy.position_size_by_symbol[policy.symbols[0]]
        entry_rule = policy.execution_rules.entry
        exit_rule = policy.execution_rules.exit
        rebalance_rule = policy.execution_rules.rebalance
        strategy = build_single_stock_strategy_version(
            policy.platform_account_id,
            CreateSingleStockStrategyRequest(
                name=policy.name,
                symbol=policy.symbols[0],
                ai_generated=policy.owner_user_id == "system",
                cash_buffer_pct=risk_policy.cash_buffer_pct,
                max_stock_allocation_pct=position_size,
                entry_moving_average_days=(
                    entry_rule.moving_average_days if entry_rule else 50
                ),
                exit_moving_average_days=(
                    exit_rule.moving_average_days if exit_rule else 50
                ),
                rebalance_drift_threshold_pct=(rebalance_rule.drift_threshold_pct or 5),
            ),
            use_configured_symbols=use_configured_symbols,
            lifecycle=policy.lifecycle,
        )
        return strategy.model_copy(
            update={
                "strategy_id": policy.strategy_id,
                "strategy_version_id": policy.execution_version_id,
                "version": policy.execution_version_id.rsplit("-", maxsplit=1)[-1],
                "target_stock_allocation_pct": position_size,
                "target_cash_allocation_pct": round(100 - position_size, 2),
                "policy_exit_plan": policy.exit_plan,
                "entry_rule": entry_rule or strategy.entry_rule,
                "exit_rule": exit_rule or strategy.exit_rule,
                "rebalance_rule": rebalance_rule,
                "risk_rules": [
                    *strategy.risk_rules,
                    "POLICY_POSITION_SIZE_CAP",
                    "POLICY_EXIT_PLAN_REQUIRED",
                ],
                "latest_confidence": strategy.latest_confidence.model_copy(
                    update={
                        "strategy_id": policy.strategy_id,
                        "strategy_version_id": policy.execution_version_id,
                        "confidence_id": f"conf-{policy.execution_version_id}",
                    }
                ),
            }
        )

    allocations = [policy.position_size_by_symbol[symbol] for symbol in policy.symbols]
    switch_rule = policy.execution_rules.switch
    cash_defense_rule = policy.execution_rules.cash_defense
    rebalance_rule = policy.execution_rules.rebalance
    strategy = build_two_stock_strategy_version(
        policy.platform_account_id,
        CreateTwoStockStrategyRequest(
            name=policy.name,
            symbols=policy.symbols,
            cash_buffer_pct=risk_policy.cash_buffer_pct,
            target_stock_allocations_pct=allocations,
            target_cash_allocation_pct=round(100 - sum(allocations), 2),
            relative_strength_lookback_days=(
                switch_rule.lookback_days if switch_rule else 63
            ),
            cash_defense_moving_average_days=(
                cash_defense_rule.moving_average_days if cash_defense_rule else 100
            ),
            rebalance_drift_threshold_pct=rebalance_rule.drift_threshold_pct or 5,
        ),
        use_configured_symbols=use_configured_symbols,
        lifecycle=policy.lifecycle,
    )
    return strategy.model_copy(
        update={
            "strategy_id": policy.strategy_id,
            "strategy_version_id": policy.execution_version_id,
            "version": policy.execution_version_id.rsplit("-", maxsplit=1)[-1],
            "policy_exit_plan": policy.exit_plan,
            "switch_rule": switch_rule or strategy.switch_rule,
            "cash_defense_rule": cash_defense_rule or strategy.cash_defense_rule,
            "rebalance_rule": rebalance_rule,
            "latest_confidence": strategy.latest_confidence.model_copy(
                update={
                    "strategy_id": policy.strategy_id,
                    "strategy_version_id": policy.execution_version_id,
                    "confidence_id": f"conf-{policy.execution_version_id}",
                }
            ),
        }
    )


def list_strategy_versions(
    platform_account_id: str,
    *,
    repository: StrategyPolicyRepository | None = None,
) -> list[StrategyVersionResponse]:
    active_repository = repository or default_strategy_policy_repository()
    persisted_by_id = {
        policy.strategy_id: policy
        for policy in active_repository.list_policies(platform_account_id)
    }
    from app.strategies import sample_strategy_versions

    ordered_policies: list[StrategyPolicyResponse] = []
    for sample in sample_strategy_versions(platform_account_id):
        policy = persisted_by_id.pop(sample.strategy_id, None)
        if policy is None:
            policy = _sample_policy(
                platform_account_id,
                sample.strategy_id,
                active_repository,
            )
        if policy is not None:
            ordered_policies.append(policy)
    ordered_policies.extend(
        sorted(persisted_by_id.values(), key=lambda policy: policy.strategy_id)
    )
    return [strategy_for_execution(policy) for policy in ordered_policies]


def list_strategy_policy_events(
    platform_account_id: str,
    strategy_id: str,
    *,
    repository: StrategyPolicyRepository | None = None,
) -> list[StrategyLifecycleEventResponse]:
    active_repository = repository or default_strategy_policy_repository()
    policy = get_strategy_policy(
        platform_account_id,
        strategy_id,
        repository=active_repository,
    )
    events = active_repository.list_events(platform_account_id, strategy_id)
    return events or policy.approval_history


def transition_strategy_lifecycle(
    platform_account_id: str,
    strategy_id: str,
    request: StrategyLifecycleTransitionRequest,
    *,
    actor_user_id: str,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    active_repository = repository or default_strategy_policy_repository()
    policy = get_strategy_policy(
        platform_account_id,
        strategy_id,
        repository=active_repository,
    )
    current = policy.lifecycle
    target = request.lifecycle
    if target == current:
        return policy
    if target not in _TRANSITIONS[current]:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "INVALID_STRATEGY_LIFECYCLE_TRANSITION",
                "from": current,
                "to": target,
            },
        )
    if target == "approved" and current != "review":
        raise HTTPException(status_code=422, detail="STRATEGY_REVIEW_REQUIRED")
    if target == "approved":
        _require_backtest_approval_evidence(
            platform_account_id=platform_account_id,
            strategy_version_id=policy.execution_version_id,
            evidence=request.evidence,
        )
    if target in APPROVED_LIFECYCLES:
        _enforce_policy_risk_limits(policy)
    event = _record_event(
        policy=policy,
        event_type="lifecycle_changed",
        from_lifecycle=current,
        to_lifecycle=target,
        policy_version=policy.policy_version,
        changed_fields=["lifecycle"],
        reason=request.reason,
        evidence=request.evidence,
        actor_user_id=actor_user_id,
    )
    updated = policy.model_copy(
        update={
            "lifecycle": target,
            "approval_history": [*policy.approval_history, event],
            "updated_at": event.created_at,
        }
    )
    _save_event(repository=active_repository, policy=updated, event=event)
    return updated


def _require_backtest_approval_evidence(
    *,
    platform_account_id: str,
    strategy_version_id: str,
    evidence: list[str],
) -> None:
    from app.backtests import (
        get_persisted_backtest_result,
        market_data_snapshot_is_valid,
    )

    for evidence_id in evidence:
        try:
            result = get_persisted_backtest_result(platform_account_id, evidence_id)
        except HTTPException:
            continue
        if (
            _backtest_matches_strategy_policy(
                platform_account_id=platform_account_id,
                strategy_version_id=strategy_version_id,
                result=result,
            )
            and result.status == "completed"
            and result.completed_at is not None
            and not result.missing_data_flags
            and not result.failure_cases
            and market_data_snapshot_is_valid(result)
        ):
            return
    raise HTTPException(
        status_code=422,
        detail={
            "code": "BACKTEST_APPROVAL_EVIDENCE_REQUIRED",
            "strategy_version_id": strategy_version_id,
        },
    )


def _backtest_matches_strategy_policy(
    *,
    platform_account_id: str,
    strategy_version_id: str,
    result: BacktestResultResponse,
) -> bool:
    try:
        policy = get_strategy_policy(
            platform_account_id,
            strategy_id_from_version_id(strategy_version_id),
        )
    except HTTPException:
        return False
    return (
        policy.execution_version_id == strategy_version_id
        and policy.strategy_type == result.strategy_type
        and policy.strategy_id == result.strategy_id
        and policy.symbols == [result.symbol]
        and result.universe_symbols == [result.symbol, "CASH"]
        and result.strategy_definition == backtest_strategy_definition(policy)
    )


def revise_strategy_policy(
    platform_account_id: str,
    strategy_id: str,
    request: StrategyPolicyRevisionRequest,
    *,
    actor_user_id: str,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    active_repository = repository or default_strategy_policy_repository()
    policy = get_strategy_policy(
        platform_account_id,
        strategy_id,
        repository=active_repository,
    )
    changed_fields = [
        field
        for field in (
            "target_unit",
            "target_value",
            "target_range_min",
            "target_range_max",
            "exit_moving_average_days",
            "cash_defense_moving_average_days",
            "exit_plan",
        )
        if field in request.model_fields_set
    ]
    if not changed_fields:
        raise HTTPException(
            status_code=422,
            detail="TARGET_OR_EXIT_RULE_CHANGE_REQUIRED",
        )

    target_value = (
        request.target_value
        if "target_value" in request.model_fields_set
        else policy.target.value
    )
    target_unit = (
        request.target_unit
        if "target_unit" in request.model_fields_set
        else policy.target.unit
    )
    target_range_min = (
        request.target_range_min
        if "target_range_min" in request.model_fields_set
        else policy.target.range_min
    )
    target_range_max = (
        request.target_range_max
        if "target_range_max" in request.model_fields_set
        else policy.target.range_max
    )
    if "target_value" in request.model_fields_set:
        target_range_min = None
        target_range_max = None
    elif "target_range_min" in request.model_fields_set or (
        "target_range_max" in request.model_fields_set
    ):
        target_value = None
    _validate_target_range(target_range_min, target_range_max)
    if target_value is not None and (
        target_range_min is not None or target_range_max is not None
    ):
        raise HTTPException(
            status_code=422,
            detail="TARGET_VALUE_AND_RANGE_ARE_MUTUALLY_EXCLUSIVE",
        )

    new_lifecycle = (
        "review"
        if policy.lifecycle in APPROVED_LIFECYCLES or policy.lifecycle == "paused"
        else policy.lifecycle
    )
    next_version = policy.policy_version + 1
    if (
        request.exit_moving_average_days is not None
        and policy.strategy_type != "single_stock_vs_cash"
    ):
        raise HTTPException(
            status_code=422,
            detail="SINGLE_STOCK_EXIT_RULE_REQUIRED",
        )
    if (
        request.cash_defense_moving_average_days is not None
        and policy.strategy_type != "two_stock_relative_strength_vs_cash"
    ):
        raise HTTPException(
            status_code=422,
            detail="TWO_STOCK_CASH_DEFENSE_RULE_REQUIRED",
        )
    next_execution_rules = policy.execution_rules
    if request.exit_moving_average_days is not None:
        current_exit_rule = policy.execution_rules.exit
        if current_exit_rule is None:
            raise HTTPException(status_code=422, detail="EXIT_RULE_REQUIRED")
        next_execution_rules = next_execution_rules.model_copy(
            update={
                "exit": current_exit_rule.model_copy(
                    update={
                        "moving_average_days": request.exit_moving_average_days,
                    }
                )
            }
        )
    if request.cash_defense_moving_average_days is not None:
        current_cash_defense_rule = policy.execution_rules.cash_defense
        if current_cash_defense_rule is None:
            raise HTTPException(
                status_code=422,
                detail="CASH_DEFENSE_RULE_REQUIRED",
            )
        next_execution_rules = next_execution_rules.model_copy(
            update={
                "cash_defense": current_cash_defense_rule.model_copy(
                    update={
                        "moving_average_days": request.cash_defense_moving_average_days,
                    }
                )
            }
        )
    default_exit_plan = (
        [next_execution_rules.exit.condition]
        if policy.strategy_type == "single_stock_vs_cash"
        and next_execution_rules.exit is not None
        else [next_execution_rules.cash_defense.condition]
        if next_execution_rules.cash_defense is not None
        else []
    )
    requested_exit_plan = (
        request.exit_plan
        if "exit_plan" in request.model_fields_set and request.exit_plan
        else []
    )
    next_exit_plan = _canonical_exit_plan(
        policy.strategy_type, requested_exit_plan, default_exit_plan
    )
    draft_request = policy.draft_request
    if draft_request is not None:
        draft_changes: dict[str, object] = {
            "target_unit": target_unit,
            "target_value": target_value,
            "target_range_min": target_range_min,
            "target_range_max": target_range_max,
            "exit_plan": next_exit_plan
            if "exit_plan" in request.model_fields_set
            else policy.exit_plan,
        }
        if request.exit_moving_average_days is not None:
            draft_changes["exit_moving_average_days"] = request.exit_moving_average_days
        if request.cash_defense_moving_average_days is not None:
            draft_changes["cash_defense_moving_average_days"] = (
                request.cash_defense_moving_average_days
            )
        draft_request = draft_request.model_copy(update=draft_changes)
    updated_base = policy.model_copy(
        update={
            "lifecycle": new_lifecycle,
            "execution_rules": next_execution_rules,
            "target": StrategyTargetResponse(
                unit=target_unit,  # type: ignore[arg-type]
                value=target_value,
                range_min=target_range_min,
                range_max=target_range_max,
            ),
            "exit_plan": next_exit_plan
            if "exit_plan" in request.model_fields_set
            else policy.exit_plan,
            "draft_request": draft_request,
            "execution_version_id": (
                f"{policy.strategy_version_id}-policy-v{next_version}"
            ),
            "policy_version": next_version,
            "updated_at": _timestamp(),
        }
    )
    _enforce_policy_risk_limits(updated_base)
    event = _record_event(
        policy=updated_base,
        event_type="policy_revised",
        from_lifecycle=policy.lifecycle,
        to_lifecycle=new_lifecycle,
        policy_version=next_version,
        changed_fields=changed_fields,
        reason=request.reason,
        evidence=[],
        actor_user_id=actor_user_id,
    )
    updated = updated_base.model_copy(
        update={"approval_history": [*policy.approval_history, event]}
    )
    _save_event(repository=active_repository, policy=updated, event=event)
    return updated


def ensure_strategy_can_execute(
    platform_account_id: str,
    strategy_id: str,
    *,
    strategy_version_id: str | None = None,
    policy_version: int | None = None,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    policy = get_strategy_policy(
        platform_account_id,
        strategy_id,
        repository=repository,
    )
    if policy.lifecycle not in APPROVED_LIFECYCLES:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "STRATEGY_APPROVAL_REQUIRED",
                "lifecycle": policy.lifecycle,
            },
        )
    _enforce_policy_risk_limits(policy)
    if (
        strategy_version_id is not None
        and strategy_version_id != policy.execution_version_id
    ):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "STRATEGY_VERSION_MISMATCH",
                "expected": policy.execution_version_id,
                "received": strategy_version_id,
            },
        )
    if policy.policy_version > 1 and policy_version is None:
        raise HTTPException(status_code=422, detail="STRATEGY_POLICY_VERSION_REQUIRED")
    if policy_version is not None and policy_version != policy.policy_version:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "STRATEGY_POLICY_VERSION_MISMATCH",
                "expected": policy.policy_version,
                "received": policy_version,
            },
        )
    return policy


def require_persisted_backtest_for_execution(
    *,
    platform_account_id: str,
    strategy_version_id: str,
) -> None:
    from app.backtests import list_persisted_backtest_results

    for result in list_persisted_backtest_results(platform_account_id):
        if (
            _backtest_matches_strategy_policy(
                platform_account_id=platform_account_id,
                strategy_version_id=strategy_version_id,
                result=result,
            )
            and result.status == "completed"
            and result.completed_at is not None
            and not result.missing_data_flags
            and not result.failure_cases
        ):
            return
    raise HTTPException(
        status_code=422,
        detail={
            "code": "BACKTEST_APPROVAL_EVIDENCE_REQUIRED",
            "strategy_version_id": strategy_version_id,
        },
    )


def ensure_current_strategy_can_execute(
    platform_account_id: str,
    strategy_id: str,
    *,
    strategy_version_id: str | None = None,
    repository: StrategyPolicyRepository | None = None,
) -> StrategyPolicyResponse:
    current_policy = get_strategy_policy(
        platform_account_id,
        strategy_id,
        repository=repository,
    )
    return ensure_strategy_can_execute(
        platform_account_id,
        strategy_id,
        strategy_version_id=strategy_version_id,
        policy_version=current_policy.policy_version,
        repository=repository,
    )
