from __future__ import annotations

import base64
import binascii
import hashlib
import math
from datetime import UTC, datetime, timedelta
from typing import Protocol

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_market_signals.trade_call_enqueue import (
    default_risk_policy,
    effective_policy_limits,
)
from stakes_runtime.database import PostgresConnectionPool
from stakes_runtime.errors import sanitize_details

from app.account_context import AccountContext
from app.alpaca import (
    SAMPLE_ALPACA_ASSETS,
    StaticAlpacaAssetGateway,
    default_alpaca_asset_gateway,
    normalize_alpaca_symbol,
    validate_tradable_alpaca_asset,
)
from app.audit_events import list_audit_events, record_audit_event
from app.backtests import (
    get_backtest_result,
    list_backtest_results,
    list_persisted_backtest_results,
)
from app.config import settings
from app.demo import is_demo_mode_enabled
from app.identity import get_platform_account
from app.kill_switch import KILL_SWITCH_REASON_CODE
from app.paper_orders import list_paper_orders
from app.portfolio import (
    get_current_portfolio,
    list_connected_account_summaries,
    list_portfolio_snapshots,
)
from app.risk import (
    effective_strategy_allocation_limit_pct,
    effective_strategy_drawdown_limit_pct,
    evaluate_strategy_limits,
    live_strategy_drawdown_pct,
)
from app.schemas import (
    AccountSettingsResponse,
    AccountSettingsUpdateRequest,
    AlertResponse,
    AutomationCyclePageResponse,
    AutomationCycleResponse,
    BacktestResultResponse,
    ConnectedAccountPositionResponse,
    ConnectedAccountResponse,
    CreateDeploymentRequest,
    CreateRiskOverrideRequest,
    DeploymentCapsResponse,
    DeploymentPaperOrderResponse,
    DeploymentResponse,
    JobDetailResponse,
    JobResponse,
    PaperOrderResponse,
    PortfolioSnapshotResponse,
    ProviderRequestResponse,
    RetentionPolicyResponse,
    RetentionPolicyUpdateRequest,
    RiskCheckResponse,
    RiskOverrideResponse,
    RiskPolicyResponse,
    SupportedStrategySymbolsResponse,
    SupportedStrategySymbolsUpdateRequest,
)
from app.strategy_lifecycle import (
    ensure_strategy_can_execute,
    get_strategy_policy,
    require_persisted_backtest_for_execution,
    strategy_id_from_version_id,
)


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 45, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _timestamp_value(value: object) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return str(value)


def _optional_timestamp_value(value: object) -> str | None:
    return None if value is None else _timestamp_value(value)


AUTOMATION_CYCLE_DEFAULT_PAGE_SIZE = 100
AUTOMATION_CYCLE_MAX_PAGE_SIZE = 100


def _validate_automation_cycle_limit(limit: int) -> None:
    if not 1 <= limit <= AUTOMATION_CYCLE_MAX_PAGE_SIZE:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "AUTOMATION_CYCLE_LIMIT_INVALID",
                "message": (
                    "Automation cycle limit must be between 1 and "
                    f"{AUTOMATION_CYCLE_MAX_PAGE_SIZE}."
                ),
            },
        )


def _encode_automation_cycle_cursor(cycle: AutomationCycleResponse) -> str:
    value = f"{cycle.queued_at}|{cycle.id}".encode()
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _decode_automation_cycle_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded_cursor = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded_cursor).decode()
        queued_at, cycle_id = decoded.rsplit("|", maxsplit=1)
        if not cycle_id:
            raise ValueError
        return _parse_timestamp(queued_at), cycle_id
    except (ValueError, UnicodeDecodeError, binascii.Error) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "AUTOMATION_CYCLE_CURSOR_INVALID",
                "message": "The automation cycle cursor is invalid or expired.",
            },
        ) from exc


def _automation_cycle_page(
    cycles: list[AutomationCycleResponse],
    *,
    limit: int,
) -> AutomationCyclePageResponse:
    _validate_automation_cycle_limit(limit)
    has_more = len(cycles) > limit
    items = cycles[:limit]
    return AutomationCyclePageResponse(
        items=items,
        next_cursor=_encode_automation_cycle_cursor(items[-1])
        if has_more and items
        else None,
        has_more=has_more,
    )


def _expires_at(minutes: int = 15) -> str:
    return (
        datetime(2026, 5, 13, 15, 45, tzinfo=UTC) + timedelta(minutes=minutes)
    ).isoformat().replace("+00:00", "Z")


def _pct_value(percent: str, fallback: float) -> float:
    try:
        return float(percent.replace("%", ""))
    except ValueError:
        return fallback


def _minutes_value(value: str, fallback: int) -> int:
    try:
        return int(value.split(maxsplit=1)[0])
    except (IndexError, ValueError):
        return fallback


def _yes_no(value: str, fallback: bool) -> bool:
    normalized = value.strip().lower()
    if normalized in {"yes", "true", "enabled"}:
        return True
    if normalized in {"no", "false", "disabled"}:
        return False
    return fallback


def _fallback_supported_strategy_symbols() -> list[str]:
    return sorted(SAMPLE_ALPACA_ASSETS) if is_demo_mode_enabled() else []


def _normalize_supported_strategy_symbols(symbols: list[str]) -> list[str]:
    normalized_symbols: list[str] = []
    seen_symbols: set[str] = set()
    asset_gateway = default_alpaca_asset_gateway()
    for symbol in symbols:
        try:
            normalized = normalize_alpaca_symbol(symbol)
        except HTTPException as exc:
            if exc.status_code != 422:
                raise
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "SUPPORTED_STRATEGY_SYMBOL_INVALID",
                    "symbol": symbol,
                    "message": (
                        "Supported strategy symbols must be 1-5 letter US "
                        f"equity or ETF tickers. Invalid symbol: {symbol or 'blank'}."
                    ),
                },
            ) from exc
        if not isinstance(asset_gateway, StaticAlpacaAssetGateway):
            validate_tradable_alpaca_asset(normalized, gateway=asset_gateway)
        if normalized in seen_symbols:
            continue
        normalized_symbols.append(normalized)
        seen_symbols.add(normalized)
    return normalized_symbols


class OperationsRepository(Protocol):
    def list_worker_jobs(self, platform_account_id: str) -> list[JobResponse]: ...

    def get_worker_job(
        self, platform_account_id: str, job_id: str
    ) -> JobDetailResponse | None: ...

    def list_automation_cycles(
        self,
        platform_account_id: str,
        *,
        limit: int = AUTOMATION_CYCLE_DEFAULT_PAGE_SIZE,
        cursor: str | None = None,
    ) -> AutomationCyclePageResponse: ...

    def list_deployments(
        self,
        platform_account_id: str,
    ) -> list[DeploymentResponse]: ...

    def upsert_deployment(self, deployment: DeploymentResponse) -> None: ...

    def get_account_settings(
        self,
        platform_account_id: str,
    ) -> AccountSettingsResponse | None: ...

    def upsert_account_settings(self, settings: AccountSettingsResponse) -> None: ...

    def get_risk_policy(
        self,
        platform_account_id: str,
    ) -> RiskPolicyResponse | None: ...

    def upsert_risk_policy(self, policy: RiskPolicyResponse) -> None: ...

    def list_risk_overrides(
        self,
        platform_account_id: str,
    ) -> list[RiskOverrideResponse]: ...

    def upsert_risk_override(self, override: RiskOverrideResponse) -> None: ...

    def get_retention_policy(
        self,
        platform_account_id: str,
    ) -> RetentionPolicyResponse | None: ...

    def upsert_retention_policy(self, policy: RetentionPolicyResponse) -> None: ...


class MemoryOperationsStore:
    def __init__(self) -> None:
        self.automation_cycles: dict[str, AutomationCycleResponse] = {}
        self.deployments: dict[str, DeploymentResponse] = {}
        self.account_settings: dict[str, AccountSettingsResponse] = {}
        self.risk_policies: dict[str, RiskPolicyResponse] = {}
        self.retention_policies: dict[str, RetentionPolicyResponse] = {}
        self.risk_overrides: dict[str, RiskOverrideResponse] = {}

    def list_worker_jobs(self, platform_account_id: str) -> list[JobResponse]:
        del platform_account_id
        return []

    def get_worker_job(
        self, platform_account_id: str, job_id: str
    ) -> JobDetailResponse | None:
        del platform_account_id, job_id
        return None

    def list_deployments(self, platform_account_id: str) -> list[DeploymentResponse]:
        return sorted(
            (
                deployment
                for deployment in self.deployments.values()
                if deployment.platform_account_id == platform_account_id
            ),
            key=lambda deployment: deployment.id,
        )

    def list_automation_cycles(
        self,
        platform_account_id: str,
        *,
        limit: int = AUTOMATION_CYCLE_DEFAULT_PAGE_SIZE,
        cursor: str | None = None,
    ) -> AutomationCyclePageResponse:
        _validate_automation_cycle_limit(limit)
        cursor_key = _decode_automation_cycle_cursor(cursor) if cursor else None
        cycles = sorted(
            (
                cycle
                for cycle in self.automation_cycles.values()
                if cycle.platform_account_id == platform_account_id
            ),
            key=lambda cycle: (_parse_timestamp(cycle.queued_at), cycle.id),
            reverse=True,
        )
        if cursor_key is not None:
            cycles = [
                cycle
                for cycle in cycles
                if (_parse_timestamp(cycle.queued_at), cycle.id) < cursor_key
            ]
        return _automation_cycle_page(cycles[: limit + 1], limit=limit)

    def upsert_deployment(self, deployment: DeploymentResponse) -> None:
        self.deployments[deployment.id] = deployment

    def get_account_settings(
        self,
        platform_account_id: str,
    ) -> AccountSettingsResponse | None:
        return self.account_settings.get(platform_account_id)

    def upsert_account_settings(self, settings: AccountSettingsResponse) -> None:
        self.account_settings[settings.platform_account_id] = settings

    def get_risk_policy(self, platform_account_id: str) -> RiskPolicyResponse | None:
        return self.risk_policies.get(platform_account_id)

    def upsert_risk_policy(self, policy: RiskPolicyResponse) -> None:
        self.risk_policies[policy.platform_account_id] = policy

    def get_retention_policy(
        self,
        platform_account_id: str,
    ) -> RetentionPolicyResponse | None:
        return self.retention_policies.get(platform_account_id)

    def upsert_retention_policy(self, policy: RetentionPolicyResponse) -> None:
        self.retention_policies[policy.platform_account_id] = policy

    def list_risk_overrides(
        self,
        platform_account_id: str,
    ) -> list[RiskOverrideResponse]:
        return sorted(
            (
                override
                for override in self.risk_overrides.values()
                if override.platform_account_id == platform_account_id
            ),
            key=lambda override: (override.expires_at, override.id),
        )

    def upsert_risk_override(self, override: RiskOverrideResponse) -> None:
        self.risk_overrides.setdefault(override.id, override)


class PostgresOperationsStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def list_worker_jobs(self, platform_account_id: str) -> list[JobResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, job_type, status, updated_at, result
                    from worker_jobs
                    where platform_account_id = %s
                    order by updated_at desc, id desc
                    limit 100
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [
            JobResponse(**_worker_job_detail_from_row(row).model_dump(exclude={"result"}))
            for row in rows
        ]

    def get_worker_job(
        self, platform_account_id: str, job_id: str
    ) -> JobDetailResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, job_type, status, updated_at, result
                    from worker_jobs
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, job_id),
                )
                row = cursor.fetchone()
        return _worker_job_detail_from_row(row) if row is not None else None

    def list_deployments(self, platform_account_id: str) -> list[DeploymentResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select connected_broker_account_id, deployment_config
                    from automation_deployments
                    where platform_account_id = %s
                    order by created_at, id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [
            DeploymentResponse.model_validate(
                {
                    **row[1],
                    "connected_financial_account_id": row[1].get(
                        "connected_financial_account_id"
                    )
                    or row[0],
                }
            )
            for row in rows
        ]

    def list_automation_cycles(
        self,
        platform_account_id: str,
        *,
        limit: int = AUTOMATION_CYCLE_DEFAULT_PAGE_SIZE,
        cursor: str | None = None,
    ) -> AutomationCyclePageResponse:
        _validate_automation_cycle_limit(limit)
        cursor_key = _decode_automation_cycle_cursor(cursor) if cursor else None
        query = """
                    select
                      id,
                      platform_account_id,
                      automation_deployment_id,
                      strategy_version_id,
                      environment,
                      mode,
                      schedule,
                      tick_window,
                      idempotency_key,
                      status,
                      attempt,
                      input_snapshot,
                      decision,
                      action,
                      result,
                      queued_at,
                      started_at,
                      completed_at,
                      updated_at
                    from automation_cycles
                    where platform_account_id = %s
        """
        params: tuple[object, ...]
        if cursor_key is None:
            query += """
                    order by queued_at desc, id desc
                    limit %s
            """
            params = (platform_account_id, limit + 1)
        else:
            query += """
                      and (queued_at, id) < (%s, %s)
                    order by queued_at desc, id desc
                    limit %s
            """
            params = (platform_account_id, cursor_key[0], cursor_key[1], limit + 1)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(query, params)
                rows = cursor.fetchall()
        cycles = [
            AutomationCycleResponse(
                id=row[0],
                platform_account_id=row[1],
                automation_deployment_id=row[2],
                strategy_version_id=row[3],
                environment=row[4],
                mode=row[5],
                schedule=row[6],
                tick_window=row[7],
                idempotency_key=row[8],
                status=row[9],
                attempt=row[10],
                input_snapshot=row[11] or {},
                decision=row[12] or {},
                action=row[13] or {},
                result=row[14] or {},
                queued_at=_timestamp_value(row[15]),
                started_at=_optional_timestamp_value(row[16]),
                completed_at=_optional_timestamp_value(row[17]),
                updated_at=_timestamp_value(row[18]),
            )
            for row in rows
        ]
        return _automation_cycle_page(cycles, limit=limit)

    def upsert_deployment(self, deployment: DeploymentResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into automation_deployments (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      connected_broker_account_id,
                      broker_credential_id,
                      credential_source,
                      strategy_version_id,
                      environment,
                      mode,
                      schedule,
                      caps,
                      status,
                      deployment_config,
                      approved_by_user_id,
                      started_at,
                      paused_at,
                      stopped_at
                    )
                    values (
                      %(id)s,
                      %(platform_account_id)s,
                      %(supabase_user_id)s,
                      %(supabase_profile_id)s,
                      %(connected_broker_account_id)s,
                      %(broker_credential_id)s,
                      %(credential_source)s,
                      %(strategy_version_id)s,
                      %(environment)s,
                      %(mode)s,
                      %(schedule)s,
                      %(caps)s,
                      %(status)s,
                      %(deployment_config)s,
                      %(approved_by_user_id)s,
                      %(started_at)s,
                      %(paused_at)s,
                      %(stopped_at)s
                    )
                    on conflict (id) do update
                    set environment = excluded.environment,
                        mode = excluded.mode,
                        schedule = excluded.schedule,
                        caps = excluded.caps,
                        status = excluded.status,
                        deployment_config = excluded.deployment_config,
                        approved_by_user_id = excluded.approved_by_user_id,
                        started_at = excluded.started_at,
                        paused_at = excluded.paused_at,
                        stopped_at = excluded.stopped_at,
                        updated_at = now()
                    """,
                    _deployment_row(deployment),
                )

    def get_account_settings(
        self,
        platform_account_id: str,
    ) -> AccountSettingsResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select settings
                    from account_settings
                    where platform_account_id = %s
                    """,
                    (platform_account_id,),
                )
                row = cursor.fetchone()
        return AccountSettingsResponse.model_validate(row[0]) if row else None

    def upsert_account_settings(self, settings: AccountSettingsResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into account_settings (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      settings,
                      updated_by_user_id
                    )
                    values (%s, %s, %s, %s, %s, %s)
                    on conflict (platform_account_id) do update
                    set settings = account_settings.settings || excluded.settings,
                        updated_by_user_id = excluded.updated_by_user_id,
                        updated_at = now()
                    """,
                    (
                        f"settings-{settings.platform_account_id}",
                        settings.platform_account_id,
                        None,
                        None,
                        Jsonb(settings.model_dump(mode="json")),
                        None,
                    ),
                )

    def get_risk_policy(self, platform_account_id: str) -> RiskPolicyResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select policy
                    from risk_policy_versions
                    where platform_account_id = %s
                    order by version_number desc
                    limit 1
                    """,
                    (platform_account_id,),
                )
                row = cursor.fetchone()
        return RiskPolicyResponse.model_validate(row[0]) if row else None

    def upsert_risk_policy(self, policy: RiskPolicyResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into risk_policy_versions (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      version_number,
                      status,
                      policy
                    )
                    values (%s, %s, %s, %s, %s, %s, %s)
                    on conflict (platform_account_id, version_number) do update
                    set status = excluded.status,
                        policy = excluded.policy
                    """,
                    (
                        f"risk-{policy.platform_account_id}-v1",
                        policy.platform_account_id,
                        None,
                        None,
                        1,
                        "active",
                        Jsonb(policy.model_dump(mode="json")),
                    ),
                )

    def list_risk_overrides(
        self,
        platform_account_id: str,
    ) -> list[RiskOverrideResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select override_payload
                    from risk_limit_overrides
                    where platform_account_id = %s
                    order by expires_at, id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [RiskOverrideResponse.model_validate(row[0]) for row in rows]

    def upsert_risk_override(self, override: RiskOverrideResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into risk_limit_overrides (
                      id, platform_account_id, strategy_id,
                      connected_financial_account_id, scope, actor_user_id,
                      reason, expires_at, created_at, override_payload
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (id) do nothing
                    """,
                    (
                        override.id,
                        override.platform_account_id,
                        override.strategy_id,
                        override.connected_financial_account_id,
                        override.scope,
                        override.actor_user_id,
                        override.reason,
                        _parse_timestamp(override.expires_at),
                        _parse_timestamp(override.created_at),
                        Jsonb(override.model_dump(mode="json")),
                    ),
                )

    def get_retention_policy(
        self,
        platform_account_id: str,
    ) -> RetentionPolicyResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select policy
                    from retention_policies
                    where platform_account_id = %s
                      and data_domain = 'account_retention'
                    """,
                    (platform_account_id,),
                )
                row = cursor.fetchone()
        return RetentionPolicyResponse.model_validate(row[0]) if row else None

    def upsert_retention_policy(self, policy: RetentionPolicyResponse) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into retention_policies (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      data_domain,
                      retention_days,
                      status,
                      policy
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (platform_account_id, data_domain) do update
                    set retention_days = excluded.retention_days,
                        status = excluded.status,
                        policy = excluded.policy,
                        updated_at = now()
                    """,
                    (
                        f"retention-{policy.platform_account_id}",
                        policy.platform_account_id,
                        None,
                        None,
                        "account_retention",
                        max(
                            policy.decision_runs_days,
                            policy.backtest_results_days,
                            policy.audit_events_days,
                            policy.provider_request_metadata_days,
                            policy.raw_debug_payload_days,
                            policy.portfolio_snapshot_history_days,
                        ),
                        "active",
                        Jsonb(policy.model_dump(mode="json")),
                    ),
                )
                cursor.execute(
                    """
                    insert into retention_policies (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      data_domain,
                      retention_days,
                      status,
                      policy
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (platform_account_id, data_domain) do update
                    set retention_days = excluded.retention_days,
                        status = excluded.status,
                        policy = excluded.policy,
                        updated_at = now()
                    """,
                    (
                        f"retention-{policy.platform_account_id}-portfolio-history",
                        policy.platform_account_id,
                        None,
                        None,
                        "portfolio_snapshot_history",
                        policy.portfolio_snapshot_history_days,
                        "active",
                        Jsonb(
                            {
                                "platform_account_id": policy.platform_account_id,
                                "portfolio_snapshot_history_days": (
                                    policy.portfolio_snapshot_history_days
                                ),
                            }
                        ),
                    ),
                )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_operations_store = MemoryOperationsStore()
_postgres_operations_store: PostgresOperationsStore | None = None


def default_operations_store() -> OperationsRepository:
    if settings.operations_store == "memory":
        return _memory_operations_store
    if settings.operations_store != "postgres":
        raise RuntimeError("STAKES_OPERATIONS_STORE must be memory or postgres")

    global _postgres_operations_store
    if _postgres_operations_store is None:
        from app.database import database_pool

        _postgres_operations_store = PostgresOperationsStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_operations_store


def _active_store(store: OperationsRepository | None) -> OperationsRepository:
    return store or default_operations_store()


def _worker_job_detail_from_row(row: tuple[object, ...]) -> JobDetailResponse:
    job_id, platform_account_id, job_type, raw_status, updated_at, raw_result = row
    status = {
        "queued": "queued",
        "running": "running",
        "succeeded": "completed",
        "failed": "failed",
        "canceled": "cancelled",
    }[str(raw_status)]
    sanitized_result = sanitize_details(
        raw_result if isinstance(raw_result, dict) else {}
    )
    result = sanitized_result if isinstance(sanitized_result, dict) else {}
    is_terminal = status in {"completed", "failed", "cancelled"}
    progress = result.get("progress_pct")
    if not isinstance(progress, int) or not 0 <= progress <= 100:
        progress = 100 if is_terminal else 0
    summary = {
        str(key): str(value)[:500]
        for key, value in result.items()
        if isinstance(value, str | int | float)
    }
    log_lines = result.get("log_lines")

    return JobDetailResponse(
        id=str(job_id),
        platform_account_id=str(platform_account_id),
        name=str(job_type).replace("_", " ").title(),
        status=status,
        updated_at=_timestamp_value(updated_at),
        progress_pct=progress,
        log_lines=(
            [line for line in log_lines if isinstance(line, str)]
            if isinstance(log_lines, list)
            else []
        ),
        result_summary=summary,
        result=result,
    )


def _backtest_job_summary(result: BacktestResultResponse) -> JobResponse:
    result_summary = {
        "symbol": result.symbol,
        "start_date": result.start_date,
        "end_date": result.end_date,
        "bar_count": str(result.bar_count),
        "total_return_pct": str(result.total_return_pct),
    }
    if result.benchmark_delta_pct is not None:
        result_summary["benchmark_delta_pct"] = str(result.benchmark_delta_pct)
    if result.failure_cases:
        result_summary["failure_cases"] = ", ".join(result.failure_cases)

    return JobResponse(
        id=result.backtest_id,
        platform_account_id=result.platform_account_id,
        name=f"{result.strategy_name} backtest · {result.symbol}",
        status=result.status,
        updated_at=result.completed_at or result.started_at,
        progress_pct=(
            100 if result.status in {"completed", "failed", "cancelled"} else 0
        ),
        result_summary=result_summary,
    )


def list_jobs(
    platform_account_id: str,
    *,
    store: OperationsRepository | None = None,
) -> list[JobResponse]:
    get_platform_account(platform_account_id)
    if is_demo_mode_enabled():
        demo_jobs = [
            JobResponse(
                id=f"job-sync-{platform_account_id[:8]}",
                platform_account_id=platform_account_id,
                name="Alpaca account sync",
                status="completed",
                updated_at="2026-05-13T15:20:00Z",
                progress_pct=100,
                log_lines=[
                    "Resolved account-scoped Alpaca credential reference",
                    "Fetched account cash, equity, and positions",
                    "Stored normalized portfolio snapshot",
                ],
                result_summary={
                    "freshness": "fresh",
                    "positions": "2",
                    "raw_payload_stored": "false",
                },
            ),
            JobResponse(
                id=f"job-backtest-{platform_account_id[:8]}",
                platform_account_id=platform_account_id,
                name="LEAN backtest result refresh",
                status="running",
                updated_at="2026-05-13T15:25:00Z",
                progress_pct=72,
                log_lines=[
                    "Queued LEAN backtest worker job",
                    "Materialized strategy project and historical data workspace",
                    "Waiting for normalized metrics and artifacts",
                ],
                result_summary={
                    "strategy_version": "strat-aapl-cash-v1",
                    "latest_stage": "parse_results",
                    "artifacts": "pending",
                },
            ),
            JobResponse(
                id=f"job-confidence-{platform_account_id[:8]}",
                platform_account_id=platform_account_id,
                name="Confidence assessment refresh",
                status="running",
                updated_at="2026-05-13T15:30:00Z",
                progress_pct=55,
                log_lines=[
                    "Loaded latest validation evidence",
                    "Waiting for backtest scorecard input",
                ],
                result_summary={
                    "source": "SYSTEM_VALIDATION",
                    "score": "pending",
                },
            ),
            JobResponse(
                id=f"job-polymarket-sync-{platform_account_id[:8]}",
                platform_account_id=platform_account_id,
                name="Polymarket metadata sync",
                status="failed",
                updated_at="2026-05-13T15:35:00Z",
                progress_pct=100,
                log_lines=[
                    "Queued selective Polymarket metadata sync",
                    "Skipped provider request because live sync is disabled",
                    "Recorded final failure reason for operations review",
                ],
                result_summary={
                    "provider": "POLYMARKET",
                    "worker": "prediction_market_metadata_sync",
                    "retry_count": "0",
                    "max_retries": "0",
                    "idempotency_key": (
                        f"polymarket-metadata-sync-{platform_account_id[:8]}"
                    ),
                    "final_failure_reason": "POLYMARKET_SYNC_DISABLED",
                },
            ),
        ]
        return [
            *demo_jobs,
            *(
                _backtest_job_summary(backtest)
                for backtest in list_persisted_backtest_results(platform_account_id)
            ),
        ]

    active_store = _active_store(store)
    jobs_by_id = {
        job.id: job for job in active_store.list_worker_jobs(platform_account_id)
    }
    for backtest in list_persisted_backtest_results(platform_account_id):
        jobs_by_id.setdefault(backtest.backtest_id, _backtest_job_summary(backtest))

    return sorted(
        jobs_by_id.values(),
        key=lambda job: (job.updated_at, job.id),
        reverse=True,
    )[:100]


def get_job(
    platform_account_id: str,
    job_id: str,
    *,
    store: OperationsRepository | None = None,
) -> JobDetailResponse:
    get_platform_account(platform_account_id)
    if is_demo_mode_enabled():
        demo_job = next(
            (
                job
                for job in list_jobs(platform_account_id)
                if job.id == job_id and job.id.startswith("job-")
            ),
            None,
        )
        if demo_job is not None:
            return JobDetailResponse(
                **demo_job.model_dump(),
                result=demo_job.result_summary,
            )

    worker_job = _active_store(store).get_worker_job(platform_account_id, job_id)
    if worker_job is not None:
        return worker_job

    try:
        backtest = get_backtest_result(platform_account_id, job_id)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        raise HTTPException(status_code=404, detail="JOB_NOT_FOUND") from error

    return JobDetailResponse(
        **_backtest_job_summary(backtest).model_dump(),
        result=backtest.model_dump(mode="json", by_alias=True),
    )


def list_automation_cycles(
    platform_account_id: str,
    *,
    limit: int = AUTOMATION_CYCLE_DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
    store: OperationsRepository | None = None,
) -> AutomationCyclePageResponse:
    get_platform_account(platform_account_id)
    return _active_store(store).list_automation_cycles(
        platform_account_id,
        limit=limit,
        cursor=cursor,
    )


def list_alerts(platform_account_id: str) -> list[AlertResponse]:
    account = get_platform_account(platform_account_id)
    alerts: list[AlertResponse] = []
    if account.kill_switch == "armed":
        alerts.append(
            AlertResponse(
                id=f"alert-kill-switch-{platform_account_id[:8]}",
                platform_account_id=platform_account_id,
                severity="critical",
                title="Kill switch armed",
                reason_codes=["KILL_SWITCH_ACTIVE"],
                created_at=_timestamp(),
                acknowledged=False,
            )
        )
    for check in list_risk_checks(platform_account_id):
        if check.status != "blocked":
            continue
        if check.gate not in {"strategy_allocation", "strategy_drawdown"}:
            continue
        alerts.append(
            AlertResponse(
                id=f"alert-{check.id}",
                platform_account_id=platform_account_id,
                severity="critical",
                title=(
                    "Strategy allocation limit breached"
                    if check.gate == "strategy_allocation"
                    else "Strategy drawdown limit breached"
                ),
                reason_codes=check.reason_codes,
                created_at=check.evaluated_at,
                acknowledged=False,
            )
        )
    return alerts


def list_connected_account_positions(
    platform_account_id: str,
    connected_financial_account_id: str,
) -> list[ConnectedAccountPositionResponse]:
    snapshot = get_current_portfolio(
        platform_account_id,
        connected_financial_account_id,
    )
    if snapshot.connected_financial_account_id != connected_financial_account_id:
        raise HTTPException(status_code=404, detail="CONNECTED_ACCOUNT_NOT_FOUND")

    return [
        ConnectedAccountPositionResponse(
            connected_financial_account_id=connected_financial_account_id,
            symbol=holding.symbol,
            quantity=holding.quantity or 0,
            market_value=holding.market_value,
            average_entry_price=holding.average_entry_price,
            data_status=holding.data_status,
        )
        for holding in snapshot.holdings
        if holding.holding_type == "stock"
    ]


def _currency(value: float) -> str:
    return f"${value:,.0f}"


def _deployment_id(
    platform_account_id: str,
    strategy_version_id: str,
    environment: str,
    mode: str,
    schedule: str,
    policy_version: int | None = None,
) -> str:
    key = ":".join(
        (
            platform_account_id,
            strategy_version_id,
            str(policy_version or ""),
            environment,
            mode,
            schedule,
        )
    )
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    return f"dep-{platform_account_id[:8]}-{digest}"


def _paper_order_rows(
    orders: list[PaperOrderResponse],
) -> list[DeploymentPaperOrderResponse]:
    return [
        DeploymentPaperOrderResponse(
            client_order_id=order.client_order_id,
            symbol=order.symbol,
            side=order.side,
            notional=f"${order.notional:,.0f}",
            status=order.status,
            filled_quantity=f"{order.filled.filled_quantity:g}",
            average_fill_price=(
                f"${order.filled.average_fill_price:,.2f}"
                if order.filled.average_fill_price is not None
                else None
            ),
            approver_user_id=order.approval.approver_user_id,
            submitted_at=order.submitted_at,
            reconciled_at=order.reconciled_at,
            paper_order_id=order.paper_order_id,
            strategy_id=order.strategy_id,
            strategy_version_id=order.strategy_version_id,
            automation_deployment_id=order.automation_deployment_id,
            decision_id=order.decision_id,
            preview_id=order.preview_id,
            confidence_id=order.confidence_id,
            connected_financial_account_id=order.connected_financial_account_id,
            provider_request_metadata=order.provider_request_metadata,
        )
        for order in orders
    ]


def _deployment_for_kill_switch(
    deployment: DeploymentResponse,
    *,
    kill_switch_armed: bool,
) -> DeploymentResponse:
    if not kill_switch_armed:
        return deployment

    rejection_reasons = list(deployment.rejection_reasons)
    if KILL_SWITCH_REASON_CODE not in rejection_reasons:
        rejection_reasons.insert(0, KILL_SWITCH_REASON_CODE)

    return deployment.model_copy(
        update={
            "status": "paused",
            "next_run": "blocked by kill switch",
            "rejection_reasons": rejection_reasons,
        }
    )


def _default_deployment(platform_account_id: str) -> DeploymentResponse:
    orders = list_paper_orders(platform_account_id)
    rejection_reasons = ["INSUFFICIENT_CASH_AFTER_BUFFER"]

    return DeploymentResponse(
        id=f"dep-paper-{platform_account_id[:8]}",
        platform_account_id=platform_account_id,
        strategy_version_id="strat-aapl-cash-v1",
        strategy_name="AAPL vs Cash Momentum",
        strategy_version="v1",
        connected_account_name="Lab Alpaca Paper",
        connected_financial_account_id="cfa-paper-lab",
        allocation="$50,000",
        environment="paper",
        mode="supervised",
        schedule="manual",
        status="ready" if not orders else "running",
        caps=DeploymentCapsResponse(
            max_notional_per_order=50_000,
            max_daily_notional=50_000,
            max_daily_orders=1,
        ),
        drift="n/a" if not orders else "1.8%",
        last_run="2026-05-13T15:05:00Z",
        next_run="manual",
        preview_status="rejected",
        preview_side="buy",
        estimated_cash_impact="$236,189",
        projected_cash_allocation="0.0%",
        gate_summary="5 passed, 1 blocked",
        rejection_reasons=rejection_reasons,
        paper_orders=_paper_order_rows(orders),
        strategy_drawdown_pct=0,
    )


def _db_deployment_status(status: str) -> str:
    if status == "running":
        return "active"
    if status == "paused":
        return "paused"
    return "draft"


def _deployment_row(deployment: DeploymentResponse) -> dict[str, object]:
    return {
        "id": deployment.id,
        "platform_account_id": deployment.platform_account_id,
        "supabase_user_id": None,
        "supabase_profile_id": None,
        "connected_broker_account_id": deployment.connected_financial_account_id,
        "broker_credential_id": None,
        "credential_source": "none",
        "strategy_version_id": deployment.strategy_version_id,
        "environment": deployment.environment,
        "mode": deployment.mode,
        "schedule": deployment.schedule,
        "caps": Jsonb(deployment.caps.model_dump(mode="json")),
        "status": _db_deployment_status(deployment.status),
        "deployment_config": Jsonb(deployment.model_dump(mode="json")),
        "approved_by_user_id": deployment.approved_by_user_id,
        "started_at": None,
        "paused_at": None,
        "stopped_at": None,
    }


def _ensure_deployment_account_environment(
    connected_account: ConnectedAccountResponse,
    deployment_environment: str,
) -> None:
    expected_kind = {
        "paper": "paper",
        "live": "live_executable",
    }[deployment_environment]
    if connected_account.kind != expected_kind:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "DEPLOYMENT_CONNECTED_ACCOUNT_ENVIRONMENT_MISMATCH",
                "message": (
                    f"A {deployment_environment} deployment requires a "
                    f"{expected_kind} connected account."
                ),
            },
        )


def create_automation_deployment(
    platform_account_id: str,
    request: CreateDeploymentRequest,
    *,
    account_context: AccountContext,
    approved_by_user_id: str | None = None,
    store: OperationsRepository | None = None,
) -> DeploymentResponse:
    account_context.require_platform_account(platform_account_id)
    platform_account_id = account_context.platform_account_id
    approved_by_user_id = account_context.actor.user_id
    connected_financial_account_id = request.connected_financial_account_id
    connected_account: ConnectedAccountResponse | None = None
    connected_accounts: list[ConnectedAccountResponse] = []
    if connected_financial_account_id is not None:
        connected_financial_account_id = _validate_connected_account_id(
            account_context,
            connected_financial_account_id,
        )
    elif account_context.connected_financial_account_id is not None:
        connected_account = account_context.require_connected_financial_account(
            account_context.connected_financial_account_id,
        )
        connected_financial_account_id = connected_account.id
    if connected_financial_account_id is None:
        connected_accounts = list_connected_account_summaries(platform_account_id)
        expected_kind = (
            "paper" if request.environment == "paper" else "live_executable"
        )
        connected_account = next(
            (
                account
                for account in connected_accounts
                if account.nickname == request.connected_account_name
            ),
            next(
                (
                    account
                    for account in connected_accounts
                    if account.kind == expected_kind
                ),
                connected_accounts[0] if connected_accounts else None,
            ),
        )
        connected_financial_account_id = (
            connected_account.id if connected_account is not None else None
        )
    elif connected_account is None:
        connected_accounts = list_connected_account_summaries(platform_account_id)
        connected_account = next(
            (
                account
                for account in connected_accounts
                if account.id == connected_financial_account_id
            ),
            None,
        )
    if connected_financial_account_id is not None and connected_account is None:
        raise HTTPException(
            status_code=403,
            detail="CONNECTED_ACCOUNT_NOT_ALLOWED",
        )
    if connected_account is not None:
        _ensure_deployment_account_environment(
            connected_account,
            request.environment,
        )
    strategy_policy_version = request.strategy_policy_version
    running_portfolio = None
    if request.environment == "live" and request.status == "running":
        from app.pilot_enrollment import ensure_pilot_action_allowed

        ensure_pilot_action_allowed(
            platform_account_id,
            connected_financial_account_id=connected_financial_account_id or "",
            strategy_version_id=request.strategy_version_id,
        )
    if request.status == "running":
        strategy_id = strategy_id_from_version_id(request.strategy_version_id)
        policy = ensure_strategy_can_execute(
            platform_account_id,
            strategy_id,
            strategy_version_id=request.strategy_version_id,
            policy_version=request.strategy_policy_version,
        )
        if request.environment == "live":
            from app.pilot_enrollment import ensure_pilot_action_allowed

            running_portfolio = get_current_portfolio(
                platform_account_id,
                connected_financial_account_id,
            )
            requested_allocation = _allocation_value(
                request.allocation,
                running_portfolio.total_equity,
            )
            if requested_allocation is None:
                raise HTTPException(
                    status_code=422,
                    detail="DEPLOYMENT_ALLOCATION_VALUE_INVALID",
                )
            strategy_symbols = {
                symbol.upper() for symbol in policy.position_size_by_symbol
            }
            current_drawdown = live_strategy_drawdown_pct(
                (
                    holding.model_dump(mode="python")
                    for holding in running_portfolio.holdings
                ),
                strategy_symbols,
            )
            if current_drawdown is None:
                raise HTTPException(
                    status_code=422,
                    detail="DEPLOYMENT_DRAWDOWN_DATA_UNAVAILABLE",
                )
            ensure_pilot_action_allowed(
                platform_account_id,
                connected_financial_account_id=connected_financial_account_id or "",
                strategy_version_id=request.strategy_version_id,
                capital_limit_usd=requested_allocation,
                order_notional_limit_usd=request.caps.max_notional_per_order,
                daily_notional_limit_usd=request.caps.max_daily_notional,
                strategy_allocation_pct=(
                    requested_allocation / running_portfolio.total_equity * 100
                ),
                drawdown_pct=current_drawdown,
            )
        require_persisted_backtest_for_execution(
            platform_account_id=platform_account_id,
            strategy_version_id=policy.execution_version_id,
        )
        risk_policy = get_risk_policy(platform_account_id, store=store)
        portfolio = running_portfolio or get_current_portfolio(
            platform_account_id,
            connected_financial_account_id,
        )
        single_position_limit = (
            portfolio.total_equity * risk_policy.max_single_position_pct / 100
        )
        strategy_allocation_limit = (
            portfolio.total_equity
            * effective_strategy_allocation_limit_pct(
                risk_policy.max_strategy_allocation_pct
            )
            / 100
        )
        if request.caps.max_notional_per_order > single_position_limit:
            raise HTTPException(
                status_code=422,
                detail="DEPLOYMENT_ORDER_CAP_EXCEEDS_ACCOUNT_POSITION_LIMIT",
            )
        if request.caps.max_daily_notional > strategy_allocation_limit:
            raise HTTPException(
                status_code=422,
                detail="DEPLOYMENT_DAILY_CAP_EXCEEDS_ACCOUNT_ALLOCATION_LIMIT",
            )
        requested_allocation = _allocation_value(
            request.allocation,
            portfolio.total_equity,
        )
        if requested_allocation is None:
            raise HTTPException(
                status_code=422,
                detail="DEPLOYMENT_ALLOCATION_VALUE_INVALID",
            )
        if requested_allocation > strategy_allocation_limit:
            raise HTTPException(
                status_code=422,
                detail="DEPLOYMENT_ALLOCATION_EXCEEDS_ACCOUNT_ALLOCATION_LIMIT",
            )
        strategy_policy_version = policy.policy_version
    account = get_platform_account(platform_account_id)
    deployment = DeploymentResponse(
        id=_deployment_id(
            platform_account_id,
            request.strategy_version_id,
            request.environment,
            request.mode,
            request.schedule,
            strategy_policy_version,
        ),
        platform_account_id=platform_account_id,
        strategy_version_id=request.strategy_version_id,
        strategy_policy_version=strategy_policy_version,
        strategy_name=request.strategy_name,
        strategy_version=request.strategy_version,
        connected_account_name=request.connected_account_name,
        connected_financial_account_id=connected_financial_account_id,
        allocation=request.allocation,
        environment=request.environment,
        mode=request.mode,
        schedule=request.schedule,
        status=request.status,
        caps=request.caps,
        approved_by_user_id=approved_by_user_id,
        drift="n/a",
        last_run="not started",
        next_run=request.schedule,
        preview_status="rejected",
        preview_side="none",
        estimated_cash_impact=_currency(0),
        projected_cash_allocation="n/a",
        gate_summary="Pending preview",
        rejection_reasons=["ORDER_PREVIEW_REQUIRED"],
        paper_orders=[],
    )
    _active_store(store).upsert_deployment(deployment)
    return _deployment_for_kill_switch(
        deployment,
        kill_switch_armed=account.kill_switch == "armed",
    )


def list_deployments(
    platform_account_id: str,
    *,
    store: OperationsRepository | None = None,
) -> list[DeploymentResponse]:
    account = get_platform_account(platform_account_id)
    persisted = _active_store(store).list_deployments(platform_account_id)
    deployments = persisted or (
        [_default_deployment(platform_account_id)] if is_demo_mode_enabled() else []
    )
    return [
        _deployment_for_kill_switch(
            deployment,
            kill_switch_armed=account.kill_switch == "armed",
        )
        for deployment in deployments
    ]


def _default_risk_policy(platform_account_id: str) -> RiskPolicyResponse:
    account = get_platform_account(platform_account_id)
    return RiskPolicyResponse(
        platform_account_id=platform_account_id,
        **default_risk_policy(account.risk_limits),
    )


def get_risk_policy(
    platform_account_id: str,
    *,
    store: OperationsRepository | None = None,
) -> RiskPolicyResponse:
    get_platform_account(platform_account_id)
    persisted = _active_store(store).get_risk_policy(platform_account_id)
    policy = persisted or _default_risk_policy(platform_account_id)
    return policy.model_copy(update=effective_policy_limits(policy.model_dump()))


def active_risk_overrides(
    platform_account_id: str,
    *,
    strategy_id: str | None = None,
    connected_financial_account_id: str | None = None,
    store: OperationsRepository | None = None,
) -> list[RiskOverrideResponse]:
    now = datetime.now(UTC)
    get_platform_account(platform_account_id)
    return [
        override
        for override in _active_store(store).list_risk_overrides(platform_account_id)
        if _parse_timestamp(override.expires_at) > now
        and (strategy_id is None or override.strategy_id == strategy_id)
        and (
            connected_financial_account_id is None
            or override.connected_financial_account_id is None
            or override.connected_financial_account_id
            == connected_financial_account_id
        )
    ]


def create_risk_override(
    platform_account_id: str,
    request: CreateRiskOverrideRequest,
    *,
    account_context: AccountContext,
    actor_user_id: str,
    store: OperationsRepository | None = None,
) -> RiskOverrideResponse:
    account_context.require_platform_account(platform_account_id)
    platform_account_id = account_context.platform_account_id
    connected_financial_account_id = _validate_connected_account_id(
        account_context,
        request.connected_financial_account_id,
    )
    actor_user_id = account_context.actor.user_id
    get_platform_account(platform_account_id)
    try:
        expires_at = _parse_timestamp(request.expires_at)
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "RISK_OVERRIDE_EXPIRY_INVALID",
                "message": "expires_at must be an ISO-8601 timestamp with timezone",
            },
        ) from error
    if expires_at.tzinfo is None or expires_at <= datetime.now(UTC):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "RISK_OVERRIDE_EXPIRY_INVALID",
                "message": "Risk overrides must expire in the future",
            },
        )

    created_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    override_key = ":".join(
        (
            platform_account_id,
            request.strategy_id,
            connected_financial_account_id or "all",
            request.scope,
            actor_user_id,
            request.reason,
            request.expires_at,
        )
    )
    override = RiskOverrideResponse(
        id=f"risk-override-{hashlib.sha256(override_key.encode()).hexdigest()[:16]}",
        platform_account_id=platform_account_id,
        strategy_id=request.strategy_id,
        connected_financial_account_id=connected_financial_account_id,
        scope=request.scope,
        actor_user_id=actor_user_id,
        reason=request.reason.strip(),
        expires_at=expires_at.isoformat().replace("+00:00", "Z"),
        created_at=created_at,
        status="active",
    )
    active_store = _active_store(store)
    active_store.upsert_risk_override(override)
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="risk.override_created",
        object_type="risk_override",
        object_id=override.id,
        reason_codes=[
            "RISK_OVERRIDE_CREATED",
            f"RISK_OVERRIDE_SCOPE_{request.scope.upper()}",
        ],
        occurred_at=created_at,
    )
    return override


def _validate_connected_account_id(
    account_context: AccountContext,
    connected_financial_account_id: str | None,
) -> str | None:
    if connected_financial_account_id is None:
        return None
    if account_context.connected_financial_account_id is not None:
        account_context.require_connected_financial_account(
            connected_financial_account_id,
        )
        return account_context.connected_financial_account_id

    connected_account = next(
        (
            account
            for account in list_connected_account_summaries(
                account_context.platform_account_id,
            )
            if account.id == connected_financial_account_id
        ),
        None,
    )
    if connected_account is None:
        raise HTTPException(
            status_code=403,
            detail="CONNECTED_ACCOUNT_NOT_ALLOWED",
        )
    if connected_account.platform_account_id != account_context.platform_account_id:
        raise HTTPException(
            status_code=403,
            detail="CONNECTED_ACCOUNT_NOT_ALLOWED",
        )
    return connected_account.id


def _allocation_value(allocation: str, total_equity: float) -> float | None:
    normalized = allocation.strip().replace("$", "").replace(",", "")
    try:
        value = float(normalized.rstrip("%"))
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return total_equity * value / 100 if normalized.endswith("%") else value


def _strategy_market_value(
    snapshots: list[object],
    symbols: set[str],
) -> float | None:
    if not snapshots or not symbols:
        return None
    total = 0.0
    for snapshot in snapshots:
        for holding in snapshot.holdings:  # type: ignore[union-attr]
            if holding.holding_type != "stock" or holding.symbol not in symbols:
                continue
            if not math.isfinite(holding.market_value) or holding.market_value < 0:
                return None
            total += holding.market_value
    return round(total, 2)


def list_risk_checks(
    platform_account_id: str,
    connected_financial_account_id: str | None = None,
    *,
    store: OperationsRepository | None = None,
) -> list[RiskCheckResponse]:
    get_platform_account(platform_account_id)
    risk_scope = "account" if connected_financial_account_id else "aggregate"
    risk_scope_key = connected_financial_account_id or "all"
    snapshots = list_portfolio_snapshots(
        platform_account_id,
        include_sample=False,
    )
    if connected_financial_account_id is not None:
        snapshots = [
            snapshot
            for snapshot in snapshots
            if snapshot.connected_financial_account_id == connected_financial_account_id
        ]
    try:
        portfolio = (
            snapshots[0]
            if snapshots
            else get_current_portfolio(
                platform_account_id,
                connected_financial_account_id,
            )
        )
    except HTTPException:
        portfolio = None
    if not snapshots and portfolio is not None and is_demo_mode_enabled():
        snapshots = [portfolio]

    portfolio_reason_codes: list[str] = []
    if not snapshots:
        portfolio_reason_codes.append("PORTFOLIO_DATA_UNAVAILABLE")
    for snapshot in snapshots:
        if snapshot.freshness_status != "fresh":
            portfolio_reason_codes.append("PORTFOLIO_DATA_NOT_FRESH")
        if snapshot.reconciliation_status != "reconciled":
            portfolio_reason_codes.append("PORTFOLIO_UNRECONCILED")
        if snapshot.sync_status != "succeeded":
            portfolio_reason_codes.append("PORTFOLIO_SYNC_NOT_COMPLETE")
    portfolio_reason_codes = list(dict.fromkeys(portfolio_reason_codes))
    checks = [
        RiskCheckResponse(
            id=(
                f"risk-portfolio-{platform_account_id[:8]}"
                f"-{risk_scope}-{risk_scope_key}"
            ),
            platform_account_id=platform_account_id,
            scope=risk_scope,
            gate="portfolio",
            status="blocked" if portfolio_reason_codes else "passed",
            object_type="portfolio_snapshot",
            object_id=(
                portfolio.id
                if portfolio is not None
                else f"portfolio-unavailable-{platform_account_id[:8]}"
            ),
            reason_codes=portfolio_reason_codes,
            evaluated_at=_timestamp(),
        ),
        RiskCheckResponse(
            id=(
                f"risk-cash-{platform_account_id[:8]}"
                f"-{risk_scope}-{risk_scope_key}"
            ),
            platform_account_id=platform_account_id,
            scope=risk_scope,
            gate="cash",
            status="blocked",
            object_type="order_preview",
            object_id="op-dec-strat-aapl-cash-v1",
            reason_codes=["INSUFFICIENT_CASH_AFTER_BUFFER"],
            evaluated_at=_timestamp(),
        ),
    ]
    risk_policy = get_risk_policy(platform_account_id, store=store)
    total_equity = round(sum(snapshot.total_equity for snapshot in snapshots), 2)
    portfolio_data_usable = (
        bool(snapshots)
        and total_equity > 0
        and not portfolio_reason_codes
    )
    deployments = list_deployments(platform_account_id, store=store)
    for deployment in deployments:
        deployment_account_id = deployment.connected_financial_account_id
        if (
            connected_financial_account_id is not None
            and deployment_account_id != connected_financial_account_id
        ):
            continue
        strategy_id = strategy_id_from_version_id(deployment.strategy_version_id)
        try:
            strategy_policy = get_strategy_policy(platform_account_id, strategy_id)
            strategy_symbols = {
                symbol.upper() for symbol in strategy_policy.position_size_by_symbol
            }
        except HTTPException:
            strategy_symbols = set()

        strategy_value = _strategy_market_value(snapshots, strategy_symbols)
        strategy_drawdown = live_strategy_drawdown_pct(
            (
                holding.model_dump(mode="python")
                for snapshot in snapshots
                for holding in snapshot.holdings
            ),
            strategy_symbols,
        )
        allocation_data_unavailable = (
            not portfolio_data_usable or strategy_value is None
        )
        evaluation = None
        if not allocation_data_unavailable:
            try:
                evaluation = evaluate_strategy_limits(
                    total_equity=total_equity,
                    current_strategy_value=strategy_value,
                    proposed_strategy_value=strategy_value,
                    policy_max_allocation_pct=risk_policy.max_strategy_allocation_pct,
                    policy_max_drawdown_pct=risk_policy.max_strategy_drawdown_pct,
                    drawdown_pct=strategy_drawdown,
                )
            except ValueError:
                allocation_data_unavailable = True

        overrides = active_risk_overrides(
            platform_account_id,
            strategy_id=strategy_id,
            connected_financial_account_id=connected_financial_account_id,
            store=store,
        )
        if connected_financial_account_id is None:
            overrides = [
                override
                for override in overrides
                if override.connected_financial_account_id is None
            ]
        allocation_override = next(
            (
                override
                for override in overrides
                if override.scope in {"allocation", "both"}
            ),
            None,
        )
        drawdown_override = next(
            (
                override
                for override in overrides
                if override.scope in {"drawdown", "both"}
            ),
            None,
        )
        allocation_breached = bool(
            evaluation
            and "STRATEGY_ALLOCATION_LIMIT_EXCEEDED" in evaluation.reason_codes
        )
        drawdown_limit = effective_strategy_drawdown_limit_pct(
            risk_policy.max_strategy_drawdown_pct
        )
        drawdown_value = strategy_drawdown
        drawdown_breached = bool(
            drawdown_value is not None and drawdown_value > drawdown_limit
        )
        drawdown_data_unavailable = strategy_drawdown is None
        allocation_reasons = (
            ["STRATEGY_ALLOCATION_DATA_UNAVAILABLE"]
            if allocation_data_unavailable
            else ["RISK_OVERRIDE_ACTIVE"]
            if allocation_breached and allocation_override
            else ["STRATEGY_ALLOCATION_LIMIT_EXCEEDED"]
            if allocation_breached
            else []
        )
        drawdown_reasons = (
            ["STRATEGY_DRAWDOWN_DATA_UNAVAILABLE"]
            if drawdown_data_unavailable
            else ["RISK_OVERRIDE_ACTIVE"]
            if drawdown_breached and drawdown_override
            else ["STRATEGY_DRAWDOWN_LIMIT_EXCEEDED"]
            if drawdown_breached
            else []
        )
        checks.extend(
            [
                RiskCheckResponse(
                    id=(
                        f"risk-allocation-{deployment.id}"
                        f"-{risk_scope}-{risk_scope_key}"
                    ),
                    platform_account_id=platform_account_id,
                    scope=risk_scope,
                    gate="strategy_allocation",
                    status=(
                        "passed"
                        if not allocation_data_unavailable
                        and (not allocation_breached or allocation_override)
                        else "blocked"
                    ),
                    object_type="automation_deployment",
                    object_id=deployment.id,
                    reason_codes=allocation_reasons,
                    evaluated_at=_timestamp(),
                    strategy_id=strategy_id,
                    connected_financial_account_id=connected_financial_account_id,
                    current_value=(
                        evaluation.current_allocation_pct if evaluation else None
                    ),
                    limit_value=(
                        evaluation.allocation_limit_pct if evaluation else None
                    ),
                    remaining_budget=(
                        evaluation.remaining_budget_pct if evaluation else None
                    ),
                    unit="percent",
                    override_id=(
                        allocation_override.id if allocation_override else None
                    ),
                ),
                RiskCheckResponse(
                    id=(
                        f"risk-drawdown-{deployment.id}"
                        f"-{risk_scope}-{risk_scope_key}"
                    ),
                    platform_account_id=platform_account_id,
                    scope=risk_scope,
                    gate="strategy_drawdown",
                    status=(
                        "passed"
                        if not drawdown_data_unavailable
                        and (not drawdown_breached or drawdown_override)
                        else "blocked"
                    ),
                    object_type="automation_deployment",
                    object_id=deployment.id,
                    reason_codes=drawdown_reasons,
                    evaluated_at=_timestamp(),
                    strategy_id=strategy_id,
                    connected_financial_account_id=connected_financial_account_id,
                    current_value=drawdown_value,
                    limit_value=drawdown_limit,
                    remaining_budget=(
                        round(max(0.0, drawdown_limit - drawdown_value), 2)
                        if drawdown_value is not None
                        else None
                    ),
                    unit="percent",
                    override_id=drawdown_override.id if drawdown_override else None,
                ),
            ]
        )
    return checks


def list_provider_requests(platform_account_id: str) -> list[ProviderRequestResponse]:
    get_platform_account(platform_account_id)
    snapshot: PortfolioSnapshotResponse | None
    try:
        snapshot = get_current_portfolio(platform_account_id)
    except HTTPException as error:
        # A new account has no portfolio until a broker route is synced.
        if error.status_code != 404:
            raise
        snapshot = None
    backtests = list_backtest_results(platform_account_id)
    audits = list_audit_events(platform_account_id)
    requests: list[ProviderRequestResponse] = []

    if snapshot is not None:
        for metadata in snapshot.request_metadata:
            requests.append(
                ProviderRequestResponse(
                    id=metadata.request_id,
                    platform_account_id=platform_account_id,
                    provider=metadata.provider,
                    provider_environment=metadata.provider_environment,
                    endpoint_family="portfolio",
                    request_type=metadata.endpoint,
                    symbols=[holding.symbol for holding in snapshot.holdings],
                    timeframe=None,
                    feed=None,
                    adjustment=None,
                    request_hash=f"hash-{metadata.request_id}",
                    response_hash=f"response-{metadata.request_id}",
                    bar_count=None,
                    missing_data_flags=snapshot.warnings,
                    provider_request_id=metadata.request_id,
                    retrieved_at=metadata.requested_at,
                    expires_at=_expires_at(),
                    error=None,
                    raw_payload_stored=False,
                    source=metadata.source,
                )
            )

    for backtest in backtests:
        metadata = backtest.request_metadata
        market_data_snapshot = backtest.market_data_snapshot
        requests.append(
            ProviderRequestResponse(
                id=metadata.request_id,
                platform_account_id=platform_account_id,
                provider=metadata.provider,
                provider_environment=metadata.provider_environment,
                endpoint_family="market_data",
                request_type=metadata.endpoint,
                symbols=[backtest.symbol, backtest.benchmark_symbol],
                timeframe=(
                    market_data_snapshot.timeframe
                    if market_data_snapshot is not None
                    else backtest.timeframe
                ),
                feed=metadata.feed,
                adjustment=(
                    market_data_snapshot.adjustment
                    if market_data_snapshot is not None
                    else backtest.adjustment
                ),
                request_hash=backtest.input_hash,
                response_hash=(
                    market_data_snapshot.content_hash
                    if market_data_snapshot is not None
                    else None
                ),
                bar_count=backtest.bar_count,
                missing_data_flags=backtest.missing_data_flags,
                provider_request_id=metadata.request_id,
                retrieved_at=metadata.requested_at,
                expires_at=_expires_at(60),
                error=None if backtest.status != "failed" else "BACKTEST_FAILED",
                raw_payload_stored=False,
                source=metadata.source,
            )
        )

    for event in audits:
        if event.request_metadata is None:
            continue
        metadata = event.request_metadata
        requests.append(
            ProviderRequestResponse(
                id=f"audit-{metadata.request_id}",
                platform_account_id=platform_account_id,
                provider=metadata.provider,
                provider_environment=metadata.provider_environment,
                endpoint_family="audit",
                request_type=metadata.endpoint,
                symbols=[],
                timeframe=None,
                feed=None,
                adjustment=None,
                request_hash=event.idempotency_key,
                response_hash=None,
                bar_count=None,
                missing_data_flags=[],
                provider_request_id=metadata.request_id,
                retrieved_at=metadata.requested_at,
                expires_at=_expires_at(1440),
                error=None,
                raw_payload_stored=False,
                source=metadata.source,
            )
        )

    if is_demo_mode_enabled():
        polymarket_requested_at = _timestamp()
        requests.extend(
            [
                ProviderRequestResponse(
                    id=f"polymarket-market-discovery-{platform_account_id[:8]}",
                    platform_account_id=platform_account_id,
                    provider="POLYMARKET",
                    provider_environment="live",
                    endpoint_family="prediction_market_data",
                    request_type="static_market_discovery",
                    symbols=["mkt-fed-cut-september-2026"],
                    timeframe=None,
                    feed=None,
                    adjustment=None,
                    request_hash=(
                        f"hash-polymarket-market-discovery-{platform_account_id[:8]}"
                    ),
                    response_hash=None,
                    bar_count=None,
                    missing_data_flags=[
                        "PROVIDER_REQUEST_NOT_ATTEMPTED",
                        "POLYMARKET_FAILURE_CATEGORY_STATIC_FALLBACK",
                        "STATIC_SAMPLE_DATA",
                    ],
                    provider_request_id=(
                        f"polymarket-market-discovery-{platform_account_id[:8]}"
                    ),
                    retrieved_at=polymarket_requested_at,
                    expires_at=_expires_at(60),
                    error=None,
                    raw_payload_stored=False,
                    source="static_fixture",
                ),
                ProviderRequestResponse(
                    id=f"polymarket-orderbook-read-{platform_account_id[:8]}",
                    platform_account_id=platform_account_id,
                    provider="POLYMARKET",
                    provider_environment="live",
                    endpoint_family="prediction_market_orderbook",
                    request_type="static_orderbook_snapshot",
                    symbols=["mkt-fed-cut-september-2026"],
                    timeframe=None,
                    feed=None,
                    adjustment=None,
                    request_hash=(
                        f"hash-polymarket-orderbook-read-{platform_account_id[:8]}"
                    ),
                    response_hash=None,
                    bar_count=None,
                    missing_data_flags=[
                        "PROVIDER_REQUEST_NOT_ATTEMPTED",
                        "POLYMARKET_FAILURE_CATEGORY_STATIC_FALLBACK",
                        "STATIC_SAMPLE_DATA",
                    ],
                    provider_request_id=(
                        f"polymarket-orderbook-read-{platform_account_id[:8]}"
                    ),
                    retrieved_at=polymarket_requested_at,
                    expires_at=_expires_at(15),
                    error=None,
                    raw_payload_stored=False,
                    source="static_fixture",
                ),
                ProviderRequestResponse(
                    id=f"polymarket-real-preview-blocked-{platform_account_id[:8]}",
                    platform_account_id=platform_account_id,
                    provider="POLYMARKET",
                    provider_environment="live",
                    endpoint_family="prediction_market_real_execution",
                    request_type="real_order_preview_gate",
                    symbols=["mkt-fed-cut-september-2026"],
                    timeframe=None,
                    feed=None,
                    adjustment=None,
                    request_hash=(
                        f"hash-polymarket-real-preview-blocked-"
                        f"{platform_account_id[:8]}"
                    ),
                    response_hash=None,
                    bar_count=None,
                    missing_data_flags=[
                        "PROVIDER_REQUEST_NOT_ATTEMPTED",
                        "POLYMARKET_FAILURE_CATEGORY_EXECUTION_BLOCKED",
                        "REAL_EXECUTION_DISABLED",
                        "GEOBLOCK_NOT_CHECKED",
                    ],
                    provider_request_id=(
                        f"polymarket-real-preview-blocked-{platform_account_id[:8]}"
                    ),
                    retrieved_at=polymarket_requested_at,
                    expires_at=_expires_at(15),
                    error="REAL_EXECUTION_DISABLED",
                    raw_payload_stored=False,
                    source="static_fixture",
                ),
            ]
        )

    return requests


def _settings_from_risk_policy(policy: RiskPolicyResponse) -> AccountSettingsResponse:
    return AccountSettingsResponse(
        platform_account_id=policy.platform_account_id,
        decision_settings={
            "freshnessTolerance": f"{policy.data_freshness_tolerance_minutes} minutes",
            "reconciliationRequired": "yes",
            "paperOnly": "yes" if policy.paper_only else "no",
        },
        risk_settings={
            "maxStrategyAllocation": f"{policy.max_strategy_allocation_pct:g}%",
            "maxStrategyDrawdown": f"{policy.max_strategy_drawdown_pct:g}%",
            "maxSinglePosition": f"{policy.max_single_position_pct:g}%",
            "minCashBuffer": f"{policy.cash_buffer_pct:g}%",
        },
        alpaca_data_settings={
            "historicalFeed": "iex",
            "adjustment": "all",
            "directBrowserCalls": "disabled",
        },
        confidence_thresholds={
            "paperPreview": str(policy.confidence_threshold),
            "paperReady": "70",
        },
        cache_ttls={
            "marketData": "5 minutes",
            "portfolioSnapshot": "15 minutes",
            "assetValidation": "24 hours",
        },
        supported_strategy_symbols=[],
        raw_debug_payloads_enabled=False,
    )


def get_account_settings(
    platform_account_id: str,
    *,
    store: OperationsRepository | None = None,
) -> AccountSettingsResponse:
    get_platform_account(platform_account_id)
    active_store = _active_store(store)
    persisted = active_store.get_account_settings(platform_account_id)
    if persisted is not None:
        return persisted
    return _settings_from_risk_policy(get_risk_policy(platform_account_id, store=store))


def _risk_policy_from_settings(
    current: RiskPolicyResponse,
    settings_response: AccountSettingsResponse,
) -> RiskPolicyResponse:
    decision_settings = settings_response.decision_settings
    risk_settings = settings_response.risk_settings
    confidence_thresholds = settings_response.confidence_thresholds

    return current.model_copy(
        update={
            "paper_only": _yes_no(
                decision_settings.get("paperOnly", ""),
                current.paper_only,
            ),
            "cash_buffer_pct": _pct_value(
                risk_settings.get("minCashBuffer", ""),
                current.cash_buffer_pct,
            ),
            "max_single_position_pct": _pct_value(
                risk_settings.get("maxSinglePosition", ""),
                current.max_single_position_pct,
            ),
            "max_strategy_allocation_pct": effective_strategy_allocation_limit_pct(
                _pct_value(
                    risk_settings.get("maxStrategyAllocation", ""),
                    current.max_strategy_allocation_pct,
                )
            ),
            "max_strategy_drawdown_pct": effective_strategy_drawdown_limit_pct(
                _pct_value(
                    risk_settings.get("maxStrategyDrawdown", ""),
                    current.max_strategy_drawdown_pct,
                )
            ),
            "data_freshness_tolerance_minutes": _minutes_value(
                decision_settings.get("freshnessTolerance", ""),
                current.data_freshness_tolerance_minutes,
            ),
            "confidence_threshold": int(
                confidence_thresholds.get(
                    "paperPreview",
                    current.confidence_threshold,
                )
            ),
        }
    )


def _merge_account_settings(
    current: AccountSettingsResponse,
    request: AccountSettingsUpdateRequest | None,
) -> AccountSettingsResponse:
    if request is None:
        return current

    updates: dict[str, object] = {}
    for field_name in (
        "decision_settings",
        "risk_settings",
        "alpaca_data_settings",
        "confidence_thresholds",
        "cache_ttls",
    ):
        value = getattr(request, field_name)
        if value is not None:
            updates[field_name] = {**getattr(current, field_name), **value}

    if request.supported_strategy_symbols is not None:
        updates["supported_strategy_symbols"] = _normalize_supported_strategy_symbols(
            request.supported_strategy_symbols
        )

    if request.raw_debug_payloads_enabled is not None:
        updates["raw_debug_payloads_enabled"] = request.raw_debug_payloads_enabled

    return current.model_copy(update=updates)


def update_account_settings(
    platform_account_id: str,
    request: AccountSettingsUpdateRequest | None = None,
    *,
    store: OperationsRepository | None = None,
) -> AccountSettingsResponse:
    active_store = _active_store(store)
    current = get_account_settings(platform_account_id, store=active_store)
    updated = _merge_account_settings(current, request)
    updated_policy = _risk_policy_from_settings(
        get_risk_policy(platform_account_id, store=active_store),
        updated,
    )
    updated = updated.model_copy(
        update={
            "risk_settings": {
                **updated.risk_settings,
                "maxStrategyAllocation": (
                    f"{updated_policy.max_strategy_allocation_pct:g}%"
                ),
                "maxStrategyDrawdown": (
                    f"{updated_policy.max_strategy_drawdown_pct:g}%"
                ),
            }
        }
    )
    active_store.upsert_account_settings(updated)
    active_store.upsert_risk_policy(updated_policy)
    return updated


def get_supported_strategy_symbols(
    platform_account_id: str,
    *,
    store: OperationsRepository | None = None,
) -> SupportedStrategySymbolsResponse:
    settings_response = get_account_settings(platform_account_id, store=store)
    return SupportedStrategySymbolsResponse(
        platform_account_id=platform_account_id,
        symbols=settings_response.supported_strategy_symbols,
        fallback_symbols=_fallback_supported_strategy_symbols(),
    )


def update_supported_strategy_symbols(
    platform_account_id: str,
    request: SupportedStrategySymbolsUpdateRequest,
    *,
    store: OperationsRepository | None = None,
) -> SupportedStrategySymbolsResponse:
    active_store = _active_store(store)
    update_account_settings(
        platform_account_id,
        AccountSettingsUpdateRequest(
            supported_strategy_symbols=request.symbols,
        ),
        store=active_store,
    )
    return get_supported_strategy_symbols(platform_account_id, store=active_store)


def _default_retention_policy(platform_account_id: str) -> RetentionPolicyResponse:
    return RetentionPolicyResponse(
        platform_account_id=platform_account_id,
        decision_runs_days=90,
        backtest_results_days=180,
        audit_events_days=365,
        provider_request_metadata_days=365,
        raw_debug_payload_days=7,
        portfolio_snapshot_history_days=730,
        raw_debug_payloads_enabled=False,
        full_historical_ohlcv_persisted=True,
    )


def get_retention_policy(
    platform_account_id: str,
    *,
    store: OperationsRepository | None = None,
) -> RetentionPolicyResponse:
    get_platform_account(platform_account_id)
    persisted = _active_store(store).get_retention_policy(platform_account_id)
    return persisted or _default_retention_policy(platform_account_id)


def update_retention_policy(
    platform_account_id: str,
    request: RetentionPolicyUpdateRequest | None = None,
    *,
    store: OperationsRepository | None = None,
) -> RetentionPolicyResponse:
    active_store = _active_store(store)
    current = get_retention_policy(platform_account_id, store=active_store)
    data = request.model_dump(exclude_none=True) if request else {}
    updated = current.model_copy(update=data)
    active_store.upsert_retention_policy(updated)
    return updated
