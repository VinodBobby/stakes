from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import AccountContext
from app.alpaca import (
    AlpacaAccountActivityRecord,
    AlpacaCredentials,
    AlpacaOrderRecord,
    AlpacaPaperTradingGateway,
    StaticAlpacaPortfolioGateway,
    default_alpaca_portfolio_gateway,
    load_alpaca_settings,
)
from app.config import settings
from app.demo import DEMO_DATA_LABEL, DEMO_DATA_NOT_AVAILABLE, is_demo_mode_enabled
from app.provider_adapters import default_provider_registry
from app.schemas import (
    ConnectedAccountResponse,
    PortfolioHoldingResponse,
    PortfolioOrderFillResponse,
    PortfolioOrderResponse,
    PortfolioPerformanceResponse,
    PortfolioSnapshotHistoryPageResponse,
    PortfolioSnapshotMaintenanceResponse,
    PortfolioSnapshotResponse,
    ProviderRequestMetadataResponse,
    ProviderTransactionEvidenceResponse,
    UserProfileResponse,
)
from app.schwab import (
    SchwabPortfolioGateway,
    refresh_schwab_access_token,
)
from app.supabase_broker_credentials import (
    BrokerCredentialSecretMaterial,
    get_broker_credential_secret_material,
)

DEFAULT_PORTFOLIO_SNAPSHOT_RETENTION_DAYS = 730
DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE = 100
MAX_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE = 500
SNAPSHOT_HASH_VERSION = "v1-"


@dataclass(frozen=True)
class PortfolioPosition:
    symbol: str
    quantity: float
    market_value: float
    average_entry_price: float | None = None
    data_status: str = "fresh"


@dataclass(frozen=True)
class _PortfolioSnapshotHistoryRecord:
    snapshot: PortfolioSnapshotResponse
    history_id: str
    nickname: str
    last_attempted_refresh_at: str
    sync_error: str | None
    request_hash: str
    snapshot_hash: str
    recorded_at: datetime
    sequence: int


@dataclass(frozen=True)
class _PortfolioSnapshotHistoryCursor:
    observation_at: datetime
    sync_started_at: datetime | None
    history_id: str


class BrokerPortfolioSyncAdapter(Protocol):
    def refresh(
        self,
        *,
        material: BrokerCredentialSecretMaterial,
        platform_account_id: str,
    ) -> PortfolioSnapshotResponse: ...


class PortfolioSnapshotRepository(Protocol):
    def get_snapshot(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
    ) -> PortfolioSnapshotResponse | None: ...

    def list_snapshots(
        self,
        platform_account_id: str,
    ) -> list[PortfolioSnapshotResponse]: ...

    def list_snapshot_history(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
        *,
        limit: int = DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE,
        cursor: str | None = None,
    ) -> list[PortfolioSnapshotResponse]: ...

    def list_snapshot_history_page(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
        *,
        limit: int = DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE,
        cursor: str | None = None,
    ) -> PortfolioSnapshotHistoryPageResponse: ...

    def get_snapshot_at(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
        observed_at: datetime,
    ) -> PortfolioSnapshotResponse | None: ...

    def rebuild_current_projection(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
    ) -> None: ...

    def prune_snapshot_history(
        self,
        platform_account_id: str,
        *,
        retention_days: int,
        now: datetime | None = None,
    ) -> int: ...

    def prune_configured_snapshot_history(
        self,
        platform_account_id: str,
        *,
        now: datetime | None = None,
        retention_days: int | None = None,
    ) -> tuple[int, int]: ...

    def ensure_snapshot_history_partitions(
        self,
        *,
        now: datetime | None = None,
    ) -> int: ...

    def list_connected_accounts(
        self,
        platform_account_id: str,
    ) -> list[ConnectedAccountResponse]: ...

    def upsert(
        self,
        snapshot: PortfolioSnapshotResponse,
        *,
        nickname: str,
        last_attempted_refresh_at: str,
        sync_error: str | None,
    ) -> None: ...


def _database_timestamp(value: str | None) -> datetime | None:
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _normalise_datetime(value: datetime) -> datetime:
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _database_timestamp_value(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _normalise_datetime(value)
    if isinstance(value, str):
        return _database_timestamp(value)
    raise TypeError(f"Unsupported database timestamp value: {type(value).__name__}")


def _timestamp_iso(value: object) -> str | None:
    timestamp = _database_timestamp_value(value)
    return timestamp.isoformat().replace("+00:00", "Z") if timestamp else None


def _canonical_hash(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _snapshot_request_hash(snapshot: PortfolioSnapshotResponse) -> str:
    request_metadata = []
    for item in snapshot.request_metadata:
        metadata = item.model_dump(mode="json")
        metadata.pop("requested_at", None)
        request_metadata.append(metadata)
    return _canonical_hash(
        {
            "provider": snapshot.provider,
            "provider_environment": snapshot.provider_environment,
            "source": snapshot.source,
            "requests": request_metadata,
        }
    )


def _snapshot_content_hash(snapshot: PortfolioSnapshotResponse) -> str:
    payload = snapshot.model_dump(mode="json")
    for field in (
        "id",
        "as_of",
        "sync_started_at",
        "last_successful_refresh_at",
        "request_metadata",
        "transaction_evidence_watermark",
        "provider_observation_id",
    ):
        payload.pop(field, None)
    performance = payload.get("performance")
    if isinstance(performance, dict):
        performance.pop("period_start", None)
        performance.pop("period_end", None)
    transaction_evidence = payload.get("transaction_evidence")
    if isinstance(transaction_evidence, list):
        for evidence in transaction_evidence:
            if isinstance(evidence, dict):
                evidence.pop("evaluated_period_start", None)
                evidence.pop("evaluated_period_end", None)
    encoded = json.dumps(
        payload,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return SNAPSHOT_HASH_VERSION + hashlib.md5(
        encoded, usedforsecurity=False
    ).hexdigest()


def _snapshot_observation_identity(snapshot: PortfolioSnapshotResponse) -> str:
    provider_observation_id = snapshot.provider_observation_id
    if provider_observation_id and provider_observation_id.strip():
        return provider_observation_id.strip()
    observation_at = _snapshot_observation_at(snapshot)
    return f"capture:{observation_at.strftime('%Y-%m-%dT%H:%M:%S.%f+00:00')}"


def _snapshot_history_id(
    snapshot: PortfolioSnapshotResponse,
    snapshot_hash: str,
) -> str:
    identity = {
        "platform_account_id": snapshot.platform_account_id,
        "connected_financial_account_id": snapshot.connected_financial_account_id,
        "provider": snapshot.provider,
        "provider_environment": snapshot.provider_environment,
        "provider_observation_id": _snapshot_observation_identity(snapshot),
        "snapshot_hash": snapshot_hash,
    }
    return f"ph-{_canonical_hash(identity)}"


def _encode_snapshot_history_cursor(
    record: _PortfolioSnapshotHistoryRecord,
) -> str:
    payload = {
        "observation_at": _timestamp_iso(_snapshot_observation_at(record.snapshot)),
        "sync_started_at": _timestamp_iso(record.snapshot.sync_started_at),
        "history_id": record.history_id,
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).decode("ascii").rstrip("=")


def _decode_snapshot_history_cursor(
    cursor: str,
) -> _PortfolioSnapshotHistoryCursor:
    try:
        if not isinstance(cursor, str) or not cursor:
            raise ValueError
        padded_cursor = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(
            base64.urlsafe_b64decode(padded_cursor).decode("utf-8")
        )
        if not isinstance(payload, dict):
            raise ValueError
        observation_value = payload.get("observation_at")
        sync_started_value = payload.get("sync_started_at")
        history_id = payload.get("history_id")
        if not isinstance(observation_value, str):
            raise ValueError
        if sync_started_value is not None and not isinstance(
            sync_started_value, str
        ):
            raise ValueError
        if not isinstance(history_id, str) or not history_id.strip():
            raise ValueError
        observation_at = _database_timestamp(observation_value)
        if observation_at is None:
            raise ValueError
        return _PortfolioSnapshotHistoryCursor(
            observation_at=observation_at,
            sync_started_at=(
                _database_timestamp(sync_started_value)
                if sync_started_value is not None
                else None
            ),
            history_id=history_id,
        )
    except (
        AttributeError,
        binascii.Error,
        json.JSONDecodeError,
        TypeError,
        UnicodeDecodeError,
        ValueError,
    ) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "PORTFOLIO_SNAPSHOT_HISTORY_CURSOR_INVALID",
                "message": (
                    "The portfolio snapshot history cursor is invalid or expired."
                ),
            },
        ) from exc


def _snapshot_observation_at(snapshot: PortfolioSnapshotResponse) -> datetime:
    timestamp = _database_timestamp(snapshot.as_of)
    if timestamp is None:
        raise ValueError("Portfolio snapshots require an observation timestamp")
    return timestamp


def _snapshot_order_key(
    snapshot: PortfolioSnapshotResponse,
) -> tuple[datetime, datetime]:
    observation_at = _snapshot_observation_at(snapshot)
    sync_started_at = _database_timestamp(snapshot.sync_started_at) or observation_at
    return sync_started_at, observation_at


def _snapshot_projection_order_key(
    record: _PortfolioSnapshotHistoryRecord,
) -> tuple[datetime, datetime, datetime, str]:
    return (
        *_snapshot_order_key(record.snapshot),
        record.recorded_at,
        record.snapshot_hash,
    )


def _snapshot_history_sort_key(
    record: _PortfolioSnapshotHistoryRecord,
) -> tuple[datetime, datetime, str]:
    observation_at = _snapshot_observation_at(record.snapshot)
    sync_started_at = _database_timestamp(record.snapshot.sync_started_at)
    return (
        observation_at,
        sync_started_at or datetime.min.replace(tzinfo=UTC),
        record.history_id,
    )


def _snapshot_history_cursor_sort_key(
    cursor: _PortfolioSnapshotHistoryCursor,
) -> tuple[datetime, datetime, str]:
    return (
        cursor.observation_at,
        cursor.sync_started_at or datetime.min.replace(tzinfo=UTC),
        cursor.history_id,
    )


def _validate_snapshot_history_limit(limit: int) -> None:
    if not 1 <= limit <= MAX_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE:
        raise ValueError(
            "snapshot history limit must be between 1 and "
            f"{MAX_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE}"
        )


def _snapshot_history_page(
    records: list[_PortfolioSnapshotHistoryRecord],
    *,
    limit: int,
) -> PortfolioSnapshotHistoryPageResponse:
    _validate_snapshot_history_limit(limit)
    has_more = len(records) > limit
    items = records[:limit]
    return PortfolioSnapshotHistoryPageResponse(
        items=[record.snapshot for record in items],
        next_cursor=_encode_snapshot_history_cursor(items[-1])
        if has_more and items
        else None,
        has_more=has_more,
    )


def _month_start(value: datetime) -> datetime:
    normalized = _normalise_datetime(value)
    return normalized.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _provider_evidence(snapshot: PortfolioSnapshotResponse) -> dict[str, object]:
    return {
        "holdings": [item.model_dump(mode="json") for item in snapshot.holdings],
        "orders": [item.model_dump(mode="json") for item in snapshot.orders],
        "performance": snapshot.performance.model_dump(mode="json"),
        "transaction_evidence_status": snapshot.transaction_evidence_status,
        "transaction_evidence": [
            item.model_dump(mode="json") for item in snapshot.transaction_evidence
        ],
        "transaction_evidence_limitations": snapshot.transaction_evidence_limitations,
        "transaction_evidence_watermark": snapshot.transaction_evidence_watermark,
    }


def _reconciliation_metadata(snapshot: PortfolioSnapshotResponse) -> dict[str, object]:
    return {
        "status": snapshot.reconciliation_status,
        "warnings": snapshot.warnings,
        "sync_errors": snapshot.sync_errors,
        "transaction_evidence_status": snapshot.transaction_evidence_status,
        "transaction_evidence_limitations": snapshot.transaction_evidence_limitations,
    }


_HISTORY_SELECT_COLUMNS = """
    id,
    snapshot_id,
    platform_account_id,
    connected_financial_account_id,
    provider,
    provider_environment,
    provider_account_id,
    source,
    currency,
    total_equity,
    stock_market_value,
    cash_balance,
    buying_power,
    cash_allocation_pct,
    freshness_status,
    reconciliation_status,
    sync_status,
    observation_at,
    sync_started_at,
    last_successful_refresh_at,
    last_attempted_refresh_at,
    account_nickname,
    sync_error,
    request_hash,
    request_metadata,
    warnings,
    sync_errors,
    reconciliation_metadata,
    broker_capabilities,
    provider_evidence,
    snapshot_hash,
    provider_observation_id,
    recorded_at
"""


def _history_record_from_row(
    row: tuple[Any, ...],
) -> _PortfolioSnapshotHistoryRecord:
    evidence = row[29] if isinstance(row[29], Mapping) else {}
    performance = evidence.get("performance")
    request_metadata = row[24] if isinstance(row[24], list) else []
    warnings = row[25] if isinstance(row[25], list) else []
    sync_errors = row[26] if isinstance(row[26], list) else []
    broker_capabilities = row[28] if isinstance(row[28], list) else []
    observation_at = _timestamp_iso(row[17])
    if observation_at is None:
        raise ValueError("Portfolio history rows require an observation timestamp")
    recorded_at = _database_timestamp_value(row[32])
    if recorded_at is None:
        raise ValueError("Portfolio history rows require a recorded timestamp")
    snapshot = PortfolioSnapshotResponse.model_validate(
        {
            "id": row[1],
            "platform_account_id": row[2],
            "connected_financial_account_id": row[3],
            "provider": row[4],
            "provider_environment": row[5],
            "provider_account_id": row[6],
            "source": row[7],
            "currency": row[8],
            "total_equity": row[9],
            "stock_market_value": row[10],
            "cash_balance": row[11],
            "buying_power": row[12],
            "cash_allocation_pct": row[13],
            "freshness_status": row[14],
            "reconciliation_status": row[15],
            "sync_status": row[16],
            "as_of": observation_at,
            "sync_started_at": _timestamp_iso(row[18]),
            "last_successful_refresh_at": _timestamp_iso(row[19]),
            "performance": performance if isinstance(performance, Mapping) else {},
            "request_metadata": request_metadata,
            "warnings": warnings,
            "broker_capabilities": broker_capabilities,
            "orders": evidence.get("orders", []),
            "holdings": evidence.get("holdings", []),
            "transaction_evidence_status": evidence.get(
                "transaction_evidence_status", "unavailable"
            ),
            "transaction_evidence": evidence.get("transaction_evidence", []),
            "transaction_evidence_limitations": evidence.get(
                "transaction_evidence_limitations", []
            ),
            "transaction_evidence_watermark": evidence.get(
                "transaction_evidence_watermark"
            ),
            "sync_errors": sync_errors,
            "provider_observation_id": row[31],
        }
    )
    return _PortfolioSnapshotHistoryRecord(
        snapshot=snapshot,
        history_id=str(row[0]),
        nickname=row[21] or "Connected Account",
        last_attempted_refresh_at=(
            _timestamp_iso(row[20]) or snapshot.sync_started_at or snapshot.as_of
        ),
        sync_error=row[22],
        request_hash=row[23],
        snapshot_hash=row[30],
        recorded_at=recorded_at,
        sequence=0,
    )


class MemoryPortfolioSnapshotStore:
    def __init__(self) -> None:
        self.snapshots: dict[tuple[str, str], PortfolioSnapshotResponse] = {}
        self.connected_accounts: dict[
            tuple[str, str], ConnectedAccountResponse
        ] = {}
        self.history: dict[
            tuple[str, str, str, str, str, str], _PortfolioSnapshotHistoryRecord
        ] = {}
        self._history_sequence = 0

    def get_snapshot(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
    ) -> PortfolioSnapshotResponse | None:
        return self.snapshots.get((platform_account_id, connected_financial_account_id))

    def list_snapshots(
        self,
        platform_account_id: str,
    ) -> list[PortfolioSnapshotResponse]:
        return sorted(
            (
                snapshot
                for (account_id, _), snapshot in self.snapshots.items()
                if account_id == platform_account_id
            ),
            key=lambda snapshot: snapshot.sync_started_at or snapshot.as_of,
            reverse=True,
        )

    def list_snapshot_history(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
        *,
        limit: int = DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE,
        cursor: str | None = None,
    ) -> list[PortfolioSnapshotResponse]:
        return self.list_snapshot_history_page(
            platform_account_id,
            connected_financial_account_id,
            limit=limit,
            cursor=cursor,
        ).items

    def list_snapshot_history_page(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
        *,
        limit: int = DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE,
        cursor: str | None = None,
    ) -> PortfolioSnapshotHistoryPageResponse:
        _validate_snapshot_history_limit(limit)
        decoded_cursor = _decode_snapshot_history_cursor(cursor) if cursor else None
        cursor_key = (
            _snapshot_history_cursor_sort_key(decoded_cursor)
            if decoded_cursor is not None
            else None
        )
        records = [
            record
            for record in self.history.values()
            if record.snapshot.platform_account_id == platform_account_id
            and (
                connected_financial_account_id is None
                or record.snapshot.connected_financial_account_id
                == connected_financial_account_id
            )
            and (
                cursor_key is None or _snapshot_history_sort_key(record) < cursor_key
            )
        ]
        records.sort(key=_snapshot_history_sort_key, reverse=True)
        return _snapshot_history_page(records[: limit + 1], limit=limit)

    def get_snapshot_at(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
        observed_at: datetime,
    ) -> PortfolioSnapshotResponse | None:
        target = _normalise_datetime(observed_at)
        candidates = [
            record
            for record in self.history.values()
            if record.snapshot.platform_account_id == platform_account_id
            and record.snapshot.connected_financial_account_id
            == connected_financial_account_id
            and _snapshot_observation_at(record.snapshot) <= target
        ]
        if not candidates:
            return None
        return max(candidates, key=_snapshot_history_sort_key).snapshot

    def rebuild_current_projection(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
    ) -> None:
        scope = (
            platform_account_id,
            connected_financial_account_id,
        )
        self.snapshots = {
            key: snapshot
            for key, snapshot in self.snapshots.items()
            if key[0] != platform_account_id
            or (
                connected_financial_account_id is not None
                and key[1] != connected_financial_account_id
            )
        }
        self.connected_accounts = {
            key: account
            for key, account in self.connected_accounts.items()
            if key[0] != platform_account_id
            or (
                connected_financial_account_id is not None
                and key[1] != connected_financial_account_id
            )
        }
        records = [
            record
            for record in self.history.values()
            if record.snapshot.platform_account_id == scope[0]
            and (
                scope[1] is None
                or record.snapshot.connected_financial_account_id == scope[1]
            )
        ]
        latest_by_account: dict[str, _PortfolioSnapshotHistoryRecord] = {}
        for record in records:
            account_id = record.snapshot.connected_financial_account_id
            existing = latest_by_account.get(account_id)
            if existing is None or _snapshot_projection_order_key(
                record
            ) > _snapshot_projection_order_key(existing):
                latest_by_account[account_id] = record
        for record in latest_by_account.values():
            key = (
                record.snapshot.platform_account_id,
                record.snapshot.connected_financial_account_id,
            )
            self.snapshots[key] = record.snapshot
            self.connected_accounts[key] = _connected_account_from_snapshot(
                record.snapshot,
                nickname=record.nickname,
                last_attempted_refresh_at=record.last_attempted_refresh_at,
                sync_error=record.sync_error,
            )

    def prune_snapshot_history(
        self,
        platform_account_id: str,
        *,
        retention_days: int,
        now: datetime | None = None,
    ) -> int:
        if retention_days < 1:
            raise ValueError("retention_days must be at least 1")
        cutoff = _normalise_datetime(now or datetime.now(UTC)) - timedelta(
            days=retention_days
        )
        keys = [
            key
            for key, record in self.history.items()
            if record.snapshot.platform_account_id == platform_account_id
            and _snapshot_observation_at(record.snapshot) < cutoff
            and not (
                (current := self.snapshots.get(
                    (
                        record.snapshot.platform_account_id,
                        record.snapshot.connected_financial_account_id,
                    )
                ))
                is not None
                and _snapshot_content_hash(current) == record.snapshot_hash
            )
        ]
        for key in keys:
            del self.history[key]
        return len(keys)

    def prune_configured_snapshot_history(
        self,
        platform_account_id: str,
        *,
        now: datetime | None = None,
        retention_days: int | None = None,
    ) -> tuple[int, int]:
        resolved_retention_days = (
            DEFAULT_PORTFOLIO_SNAPSHOT_RETENTION_DAYS
            if retention_days is None
            else retention_days
        )
        removed = self.prune_snapshot_history(
            platform_account_id,
            retention_days=resolved_retention_days,
            now=now,
        )
        return resolved_retention_days, removed

    def ensure_snapshot_history_partitions(
        self,
        *,
        now: datetime | None = None,
    ) -> int:
        del now
        return 0

    def list_connected_accounts(
        self,
        platform_account_id: str,
    ) -> list[ConnectedAccountResponse]:
        return sorted(
            (
                account
                for (account_id, _), account in self.connected_accounts.items()
                if account_id == platform_account_id
            ),
            key=lambda account: account.id,
        )

    def upsert(
        self,
        snapshot: PortfolioSnapshotResponse,
        *,
        nickname: str,
        last_attempted_refresh_at: str,
        sync_error: str | None,
    ) -> None:
        key = (snapshot.platform_account_id, snapshot.connected_financial_account_id)
        snapshot_hash = _snapshot_content_hash(snapshot)
        history_key = (
            snapshot.platform_account_id,
            snapshot.connected_financial_account_id,
            snapshot.provider,
            snapshot.provider_environment,
            _snapshot_observation_identity(snapshot),
            snapshot_hash,
        )
        if history_key not in self.history:
            self._history_sequence += 1
            self.history[history_key] = _PortfolioSnapshotHistoryRecord(
                snapshot=snapshot,
                history_id=_snapshot_history_id(snapshot, snapshot_hash),
                nickname=nickname,
                last_attempted_refresh_at=last_attempted_refresh_at,
                sync_error=sync_error,
                request_hash=_snapshot_request_hash(snapshot),
                snapshot_hash=snapshot_hash,
                recorded_at=datetime.now(UTC),
                sequence=self._history_sequence,
            )

        existing = self.snapshots.get(key)
        if existing is not None and _snapshot_order_key(existing) > _snapshot_order_key(
            snapshot
        ):
            return
        self.snapshots[key] = snapshot
        self.connected_accounts[key] = _connected_account_from_snapshot(
            snapshot,
            nickname=nickname,
            last_attempted_refresh_at=last_attempted_refresh_at,
            sync_error=sync_error,
        )


class PostgresPortfolioSnapshotStore:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)

    @staticmethod
    def _acquire_projection_lock(cursor, platform_account_id: str) -> None:
        cursor.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
            (f"portfolio-snapshot:{platform_account_id}",),
        )

    @staticmethod
    def _acquire_partition_lock(cursor) -> None:
        cursor.execute(
            "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
            ("portfolio-snapshot-partitions",),
        )

    def _upsert_current_projection(
        self,
        cursor,
        snapshot: PortfolioSnapshotResponse,
        *,
        nickname: str,
        last_attempted_refresh_at: str,
        sync_error: str | None,
        snapshot_hash: str,
        recorded_at: datetime,
    ) -> None:
        recorded_at = _normalise_datetime(recorded_at)
        account = _connected_account_from_snapshot(
            snapshot,
            nickname=nickname,
            last_attempted_refresh_at=last_attempted_refresh_at,
            sync_error=sync_error,
        )
        account_payload = account.model_dump(mode="json")
        snapshot_payload = snapshot.model_dump(mode="json")
        cursor.execute(
            """
            insert into connected_financial_accounts (
              id, platform_account_id, connected_financial_account_id,
              provider, provider_environment, provider_account_id,
              nickname, kind, capabilities, status, sync_status,
              freshness_status, reconciliation_status, equity, cash,
              buying_power, last_attempted_refresh_at,
              last_successful_refresh_at, last_snapshot_as_of, sync_error,
              account_payload, updated_at
            )
            values (
              %(id)s, %(platform_account_id)s,
              %(connected_financial_account_id)s, %(provider)s,
              %(provider_environment)s, %(provider_account_id)s,
              %(nickname)s, %(kind)s, %(capabilities)s, %(status)s,
              %(sync_status)s, %(freshness_status)s,
              %(reconciliation_status)s, %(equity)s, %(cash)s,
              %(buying_power)s, %(last_attempted_refresh_at)s,
              %(last_successful_refresh_at)s, %(last_snapshot_as_of)s,
              %(sync_error)s, %(account_payload)s, %(recorded_at)s
            )
            on conflict (platform_account_id, connected_financial_account_id)
            do update set
              id = excluded.id,
              provider = excluded.provider,
              provider_environment = excluded.provider_environment,
              provider_account_id = excluded.provider_account_id,
              nickname = excluded.nickname,
              kind = excluded.kind,
              capabilities = excluded.capabilities,
              status = excluded.status,
              sync_status = excluded.sync_status,
              freshness_status = excluded.freshness_status,
              reconciliation_status = excluded.reconciliation_status,
              equity = excluded.equity,
              cash = excluded.cash,
              buying_power = excluded.buying_power,
              last_attempted_refresh_at = excluded.last_attempted_refresh_at,
              last_successful_refresh_at = excluded.last_successful_refresh_at,
              last_snapshot_as_of = excluded.last_snapshot_as_of,
              sync_error = excluded.sync_error,
              account_payload = excluded.account_payload,
              updated_at = excluded.updated_at
            where (
                    coalesce(
                      connected_financial_accounts.last_attempted_refresh_at,
                      connected_financial_accounts.last_snapshot_as_of,
                      '-infinity'::timestamptz
                    ),
                    coalesce(
                      connected_financial_accounts.last_snapshot_as_of,
                      '-infinity'::timestamptz
                    ),
                    connected_financial_accounts.updated_at
                  ) <= (
                    coalesce(
                      excluded.last_attempted_refresh_at,
                      excluded.last_snapshot_as_of,
                      '-infinity'::timestamptz
                    ),
                    coalesce(
                      excluded.last_snapshot_as_of,
                      '-infinity'::timestamptz
                    ),
                    excluded.updated_at
                  )
            """,
            {
                "id": account.id,
                "platform_account_id": account.platform_account_id,
                "connected_financial_account_id": account.id,
                "provider": account.provider,
                "provider_environment": snapshot.provider_environment,
                "provider_account_id": account.provider_account_id,
                "nickname": account.nickname,
                "kind": account.kind,
                "capabilities": Jsonb(account.capabilities),
                "status": account.status,
                "sync_status": account.sync_status,
                "freshness_status": account.freshness,
                "reconciliation_status": account.reconciliation_status,
                "equity": account.equity,
                "cash": account.cash,
                "buying_power": account.buying_power,
                "last_attempted_refresh_at": _database_timestamp(
                    account.last_attempted_refresh_at
                ),
                "last_successful_refresh_at": _database_timestamp(
                    account.last_successful_refresh_at
                ),
                "last_snapshot_as_of": _database_timestamp(snapshot.as_of),
                "sync_error": account.sync_error,
                "account_payload": Jsonb(account_payload),
                "recorded_at": recorded_at,
            },
        )
        cursor.execute(
            """
            insert into portfolio_snapshots (
              id, platform_account_id, connected_financial_account_id,
              provider, provider_environment, provider_observation_id,
              provider_account_id,
              source, currency, total_equity, stock_market_value,
              cash_balance, buying_power, cash_allocation_pct,
              freshness_status, reconciliation_status, sync_status,
              as_of, last_successful_refresh_at, warnings, sync_errors,
              sync_started_at, request_hash, request_metadata,
              reconciliation_metadata, snapshot_hash, snapshot_payload,
              updated_at
            )
            values (
              %(id)s, %(platform_account_id)s,
              %(connected_financial_account_id)s, %(provider)s,
              %(provider_environment)s, %(provider_observation_id)s,
              %(provider_account_id)s,
              %(source)s, %(currency)s, %(total_equity)s,
              %(stock_market_value)s, %(cash_balance)s,
              %(buying_power)s, %(cash_allocation_pct)s,
              %(freshness_status)s, %(reconciliation_status)s,
              %(sync_status)s, %(as_of)s, %(last_successful_refresh_at)s,
              %(warnings)s, %(sync_errors)s, %(sync_started_at)s,
              %(request_hash)s, %(request_metadata)s,
              %(reconciliation_metadata)s,
              %(snapshot_hash)s,
              %(snapshot_payload)s, %(recorded_at)s
            )
            on conflict (platform_account_id, connected_financial_account_id)
            do update set
              id = excluded.id,
              provider = excluded.provider,
              provider_environment = excluded.provider_environment,
              provider_observation_id = excluded.provider_observation_id,
              provider_account_id = excluded.provider_account_id,
              source = excluded.source,
              currency = excluded.currency,
              total_equity = excluded.total_equity,
              stock_market_value = excluded.stock_market_value,
              cash_balance = excluded.cash_balance,
              buying_power = excluded.buying_power,
              cash_allocation_pct = excluded.cash_allocation_pct,
              freshness_status = excluded.freshness_status,
              reconciliation_status = excluded.reconciliation_status,
              sync_status = excluded.sync_status,
              as_of = excluded.as_of,
              last_successful_refresh_at = excluded.last_successful_refresh_at,
              warnings = excluded.warnings,
              sync_errors = excluded.sync_errors,
              sync_started_at = excluded.sync_started_at,
              request_hash = excluded.request_hash,
              request_metadata = excluded.request_metadata,
              reconciliation_metadata = excluded.reconciliation_metadata,
              snapshot_hash = excluded.snapshot_hash,
              snapshot_payload = excluded.snapshot_payload,
              updated_at = excluded.updated_at
            where (
                    coalesce(
                      portfolio_snapshots.sync_started_at,
                      portfolio_snapshots.as_of
                    ),
                    portfolio_snapshots.as_of,
                    portfolio_snapshots.updated_at,
                    portfolio_snapshots.snapshot_hash
                  ) <= (
                    coalesce(excluded.sync_started_at, excluded.as_of),
                    excluded.as_of,
                    excluded.updated_at,
                    excluded.snapshot_hash
                  )
            """,
            {
                "id": snapshot.id,
                "platform_account_id": snapshot.platform_account_id,
                "connected_financial_account_id": (
                    snapshot.connected_financial_account_id
                ),
                "provider": snapshot.provider,
                "provider_environment": snapshot.provider_environment,
                "provider_observation_id": snapshot.provider_observation_id,
                "provider_account_id": snapshot.provider_account_id,
                "source": snapshot.source,
                "currency": snapshot.currency,
                "total_equity": snapshot.total_equity,
                "stock_market_value": snapshot.stock_market_value,
                "cash_balance": snapshot.cash_balance,
                "buying_power": snapshot.buying_power,
                "cash_allocation_pct": snapshot.cash_allocation_pct,
                "freshness_status": snapshot.freshness_status,
                "reconciliation_status": snapshot.reconciliation_status,
                "sync_status": snapshot.sync_status,
                "as_of": _database_timestamp(snapshot.as_of),
                "last_successful_refresh_at": _database_timestamp(
                    snapshot.last_successful_refresh_at
                ),
                "warnings": Jsonb(snapshot.warnings),
                "sync_errors": Jsonb(snapshot.sync_errors),
                "sync_started_at": _database_timestamp(snapshot.sync_started_at),
                "request_hash": _snapshot_request_hash(snapshot),
                "request_metadata": Jsonb(
                    [item.model_dump(mode="json") for item in snapshot.request_metadata]
                ),
                "reconciliation_metadata": Jsonb(_reconciliation_metadata(snapshot)),
                "snapshot_hash": snapshot_hash,
                "snapshot_payload": Jsonb(snapshot_payload),
                "recorded_at": recorded_at,
            },
        )

    def _insert_history(
        self,
        cursor,
        snapshot: PortfolioSnapshotResponse,
        *,
        nickname: str,
        last_attempted_refresh_at: str,
        sync_error: str | None,
        recorded_at: datetime,
    ) -> tuple[datetime, str]:
        snapshot_payload = snapshot.model_dump(mode="json")
        observation_identity = _snapshot_observation_identity(snapshot)
        cursor.execute(
            """
            insert into portfolio_snapshot_history_identities (
              platform_account_id, connected_financial_account_id,
              provider, provider_environment, provider_observation_id,
              snapshot_hash,
              first_observation_at
            )
            values (
              %s, %s, %s, %s, %s,
              portfolio_snapshot_content_hash(%s), %s
            )
            on conflict (
              platform_account_id, connected_financial_account_id, provider,
              provider_environment, provider_observation_id, snapshot_hash
            ) do nothing
            returning snapshot_hash
            """,
            (
                snapshot.platform_account_id,
                snapshot.connected_financial_account_id,
                snapshot.provider,
                snapshot.provider_environment,
                observation_identity,
                Jsonb(snapshot_payload),
                _snapshot_observation_at(snapshot),
            ),
        )
        identity_row = cursor.fetchone()
        if identity_row is None:
            cursor.execute(
                """
                select recorded_at, snapshot_hash
                from portfolio_snapshot_history
                where platform_account_id = %s
                  and connected_financial_account_id = %s
                  and provider = %s
                  and provider_environment = %s
                  and provider_observation_id = %s
                  and snapshot_hash = portfolio_snapshot_content_hash(%s)
                limit 1
                """,
                (
                    snapshot.platform_account_id,
                    snapshot.connected_financial_account_id,
                    snapshot.provider,
                    snapshot.provider_environment,
                    observation_identity,
                    Jsonb(snapshot_payload),
                ),
            )
            existing_row = cursor.fetchone()
            existing_recorded_at = (
                _database_timestamp_value(existing_row[0])
                if existing_row
                else None
            )
            if existing_recorded_at is None:
                raise RuntimeError(
                    "Portfolio snapshot history identity exists without a history row"
                )
            existing_snapshot_hash = existing_row[1]
            if (
                not isinstance(existing_snapshot_hash, str)
                or not existing_snapshot_hash
            ):
                raise RuntimeError(
                    "Portfolio snapshot history row returned no snapshot hash"
                )
            return existing_recorded_at, existing_snapshot_hash
        snapshot_hash = identity_row[0]
        if not isinstance(snapshot_hash, str) or not snapshot_hash:
            raise RuntimeError(
                "Portfolio snapshot history identity returned no snapshot hash"
            )
        cursor.execute(
            """
            insert into portfolio_snapshot_history (
              id, snapshot_id, platform_account_id,
              connected_financial_account_id, provider, provider_environment,
              provider_observation_id,
              provider_account_id, source, currency, total_equity,
              stock_market_value, cash_balance, buying_power,
              cash_allocation_pct, freshness_status, reconciliation_status,
              sync_status, observation_at, sync_started_at,
              last_successful_refresh_at, last_attempted_refresh_at,
              account_nickname, sync_error, request_hash, request_metadata,
              warnings, sync_errors, reconciliation_metadata,
              broker_capabilities, provider_evidence, snapshot_hash,
              recorded_at
            )
            values (
              %(id)s, %(snapshot_id)s, %(platform_account_id)s,
              %(connected_financial_account_id)s, %(provider)s,
              %(provider_environment)s, %(provider_observation_id)s,
              %(provider_account_id)s,
              %(source)s, %(currency)s, %(total_equity)s,
              %(stock_market_value)s, %(cash_balance)s, %(buying_power)s,
              %(cash_allocation_pct)s, %(freshness_status)s,
              %(reconciliation_status)s, %(sync_status)s,
              %(observation_at)s, %(sync_started_at)s,
              %(last_successful_refresh_at)s, %(last_attempted_refresh_at)s,
              %(account_nickname)s, %(sync_error)s, %(request_hash)s,
              %(request_metadata)s, %(warnings)s, %(sync_errors)s,
              %(reconciliation_metadata)s, %(broker_capabilities)s,
              %(provider_evidence)s, %(snapshot_hash)s, %(recorded_at)s
            )
            on conflict (
              platform_account_id, connected_financial_account_id, provider,
              provider_environment, provider_observation_id,
              observation_at, snapshot_hash
            ) do nothing
            """,
            {
                "id": _snapshot_history_id(snapshot, snapshot_hash),
                "snapshot_id": snapshot.id,
                "platform_account_id": snapshot.platform_account_id,
                "connected_financial_account_id": (
                    snapshot.connected_financial_account_id
                ),
                "provider": snapshot.provider,
                "provider_environment": snapshot.provider_environment,
                "provider_observation_id": observation_identity,
                "provider_account_id": snapshot.provider_account_id,
                "source": snapshot.source,
                "currency": snapshot.currency,
                "total_equity": snapshot.total_equity,
                "stock_market_value": snapshot.stock_market_value,
                "cash_balance": snapshot.cash_balance,
                "buying_power": snapshot.buying_power,
                "cash_allocation_pct": snapshot.cash_allocation_pct,
                "freshness_status": snapshot.freshness_status,
                "reconciliation_status": snapshot.reconciliation_status,
                "sync_status": snapshot.sync_status,
                "observation_at": _snapshot_observation_at(snapshot),
                "sync_started_at": _database_timestamp(snapshot.sync_started_at),
                "last_successful_refresh_at": _database_timestamp(
                    snapshot.last_successful_refresh_at
                ),
                "last_attempted_refresh_at": _database_timestamp(
                    last_attempted_refresh_at
                ),
                "account_nickname": nickname,
                "sync_error": sync_error,
                "request_hash": _snapshot_request_hash(snapshot),
                "request_metadata": Jsonb(
                    [item.model_dump(mode="json") for item in snapshot.request_metadata]
                ),
                "warnings": Jsonb(snapshot.warnings),
                "sync_errors": Jsonb(snapshot.sync_errors),
                "reconciliation_metadata": Jsonb(_reconciliation_metadata(snapshot)),
                "broker_capabilities": Jsonb(snapshot.broker_capabilities),
                "provider_evidence": Jsonb(_provider_evidence(snapshot)),
                "snapshot_hash": snapshot_hash,
                "recorded_at": _normalise_datetime(recorded_at),
            },
        )
        return _normalise_datetime(recorded_at), snapshot_hash

    def _fetch_history_records(
        self,
        cursor,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
        observed_at: datetime | None = None,
        *,
        limit: int | None = None,
        history_cursor: str | None = None,
    ) -> list[_PortfolioSnapshotHistoryRecord]:
        conditions = ["platform_account_id = %s"]
        parameters: list[object] = [platform_account_id]
        if connected_financial_account_id is not None:
            conditions.append("connected_financial_account_id = %s")
            parameters.append(connected_financial_account_id)
        if observed_at is not None:
            conditions.append("observation_at <= %s")
            parameters.append(_normalise_datetime(observed_at))
        if history_cursor is not None:
            decoded_cursor = _decode_snapshot_history_cursor(history_cursor)
            conditions.append(
                """
                (
                  observation_at,
                  coalesce(sync_started_at, '-infinity'::timestamptz),
                  id
                ) < (
                  %s::timestamptz,
                  coalesce(%s::timestamptz, '-infinity'::timestamptz),
                  %s::text
                )
                """
            )
            parameters.extend(
                (
                    decoded_cursor.observation_at,
                    decoded_cursor.sync_started_at,
                    decoded_cursor.history_id,
                )
            )
        limit_clause = ""
        if limit is not None:
            limit_clause = "\n            limit %s"
            parameters.append(limit)
        cursor.execute(
            f"""
            select {_HISTORY_SELECT_COLUMNS}
            from portfolio_snapshot_history
            where {' and '.join(conditions)}
            order by observation_at desc,
                     coalesce(sync_started_at, '-infinity'::timestamptz) desc,
                     id desc
            {limit_clause}
            """,
            tuple(parameters),
        )
        return [_history_record_from_row(row) for row in cursor.fetchall()]

    def get_snapshot(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
    ) -> PortfolioSnapshotResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select snapshot_payload
                    from portfolio_snapshots
                    where platform_account_id = %s
                      and connected_financial_account_id = %s
                    """,
                    (platform_account_id, connected_financial_account_id),
                )
                row = cursor.fetchone()
        return PortfolioSnapshotResponse.model_validate(row[0]) if row else None

    def list_snapshots(
        self,
        platform_account_id: str,
    ) -> list[PortfolioSnapshotResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select snapshot_payload
                    from portfolio_snapshots
                    where platform_account_id = %s
                    order by sync_started_at desc nulls last, as_of desc, id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [PortfolioSnapshotResponse.model_validate(row[0]) for row in rows]

    def list_connected_accounts(
        self,
        platform_account_id: str,
    ) -> list[ConnectedAccountResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select account_payload
                    from connected_financial_accounts
                    where platform_account_id = %s
                    order by id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [ConnectedAccountResponse.model_validate(row[0]) for row in rows]

    def list_snapshot_history(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
        *,
        limit: int = DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE,
        cursor: str | None = None,
    ) -> list[PortfolioSnapshotResponse]:
        return self.list_snapshot_history_page(
            platform_account_id,
            connected_financial_account_id,
            limit=limit,
            cursor=cursor,
        ).items

    def list_snapshot_history_page(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
        *,
        limit: int = DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE,
        cursor: str | None = None,
    ) -> PortfolioSnapshotHistoryPageResponse:
        _validate_snapshot_history_limit(limit)
        with self._connect() as connection:
            with connection.cursor() as db_cursor:
                records = self._fetch_history_records(
                    db_cursor,
                    platform_account_id,
                    connected_financial_account_id,
                    limit=limit + 1,
                    history_cursor=cursor,
                )
        return _snapshot_history_page(records, limit=limit)

    def get_snapshot_at(
        self,
        platform_account_id: str,
        connected_financial_account_id: str,
        observed_at: datetime,
    ) -> PortfolioSnapshotResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                records = self._fetch_history_records(
                    cursor,
                    platform_account_id,
                    connected_financial_account_id,
                    observed_at,
                    limit=1,
                )
        return records[0].snapshot if records else None

    def rebuild_current_projection(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
    ) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._acquire_projection_lock(cursor, platform_account_id)
                records = self._fetch_history_records(
                    cursor,
                    platform_account_id,
                    connected_financial_account_id,
                )
                latest_by_account: dict[str, _PortfolioSnapshotHistoryRecord] = {}
                for record in records:
                    account_id = record.snapshot.connected_financial_account_id
                    existing = latest_by_account.get(account_id)
                    if existing is None or _snapshot_projection_order_key(
                        record
                    ) > _snapshot_projection_order_key(existing):
                        latest_by_account[account_id] = record

                conditions = ["platform_account_id = %s"]
                parameters: list[object] = [platform_account_id]
                if connected_financial_account_id is not None:
                    conditions.append("connected_financial_account_id = %s")
                    parameters.append(connected_financial_account_id)
                scope = " and ".join(conditions)
                cursor.execute(
                    f"delete from portfolio_snapshots where {scope}",
                    tuple(parameters),
                )
                cursor.execute(
                    f"delete from connected_financial_accounts where {scope}",
                    tuple(parameters),
                )
                for record in latest_by_account.values():
                    self._upsert_current_projection(
                        cursor,
                        record.snapshot,
                        nickname=record.nickname,
                        last_attempted_refresh_at=record.last_attempted_refresh_at,
                        sync_error=record.sync_error,
                        snapshot_hash=record.snapshot_hash,
                        recorded_at=record.recorded_at,
                    )

    def prune_snapshot_history(
        self,
        platform_account_id: str,
        *,
        retention_days: int,
        now: datetime | None = None,
    ) -> int:
        if retention_days < 1:
            raise ValueError("retention_days must be at least 1")
        cutoff = _normalise_datetime(now or datetime.now(UTC)) - timedelta(
            days=retention_days
        )
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._acquire_projection_lock(cursor, platform_account_id)
                return self._prune_history_rows(
                    cursor,
                    platform_account_id,
                    cutoff,
                )

    @staticmethod
    def _prune_history_rows(
        cursor,
        platform_account_id: str,
        cutoff: datetime,
    ) -> int:
        cursor.execute(
            """
            select portfolio_snapshot_history_maintenance(%s::text, %s::timestamptz)
            """,
            (platform_account_id, cutoff),
        )
        row = cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    def prune_configured_snapshot_history(
        self,
        platform_account_id: str,
        *,
        now: datetime | None = None,
        retention_days: int | None = None,
    ) -> tuple[int, int]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._acquire_projection_lock(cursor, platform_account_id)
                if retention_days is None:
                    cursor.execute(
                        """
                        select coalesce(
                          (
                            select retention_days
                            from retention_policies
                            where platform_account_id = %s
                              and data_domain = 'portfolio_snapshot_history'
                              and status = 'active'
                          ),
                          (
                            select (
                              policy ->> 'portfolio_snapshot_history_days'
                            )::integer
                            from retention_policies
                            where platform_account_id = %s
                              and data_domain = 'account_retention'
                              and status = 'active'
                          ),
                          %s
                        )
                        """,
                        (
                            platform_account_id,
                            platform_account_id,
                            DEFAULT_PORTFOLIO_SNAPSHOT_RETENTION_DAYS,
                        ),
                    )
                    row = cursor.fetchone()
                    retention_days = (
                        int(row[0]) if row and row[0] is not None else 0
                    )
                if retention_days < 1:
                    raise ValueError("configured retention_days must be at least 1")
                cutoff = _normalise_datetime(now or datetime.now(UTC)) - timedelta(
                    days=retention_days
                )
                return retention_days, self._prune_history_rows(
                    cursor,
                    platform_account_id,
                    cutoff,
                )

    def ensure_snapshot_history_partitions(
        self,
        *,
        now: datetime | None = None,
    ) -> int:
        current_month = _month_start(now or datetime.now(UTC))
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._acquire_partition_lock(cursor)
                cursor.execute(
                    """
                    select portfolio_snapshot_history_ensure_partitions(
                        %s::timestamptz
                    )
                    """,
                    (current_month,),
                )
                row = cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    def upsert(
        self,
        snapshot: PortfolioSnapshotResponse,
        *,
        nickname: str,
        last_attempted_refresh_at: str,
        sync_error: str | None,
    ) -> None:
        recorded_at = datetime.now(UTC)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                self._acquire_projection_lock(
                    cursor,
                    snapshot.platform_account_id,
                )
                history_recorded_at, snapshot_hash = self._insert_history(
                    cursor,
                    snapshot,
                    nickname=nickname,
                    last_attempted_refresh_at=last_attempted_refresh_at,
                    sync_error=sync_error,
                    recorded_at=recorded_at,
                )
                self._upsert_current_projection(
                    cursor,
                    snapshot,
                    nickname=nickname,
                    last_attempted_refresh_at=last_attempted_refresh_at,
                    sync_error=sync_error,
                    snapshot_hash=snapshot_hash,
                    recorded_at=history_recorded_at,
                )


_memory_portfolio_store = MemoryPortfolioSnapshotStore()
_postgres_portfolio_store: PostgresPortfolioSnapshotStore | None = None


def default_portfolio_snapshot_store() -> PortfolioSnapshotRepository:
    global _postgres_portfolio_store
    if settings.portfolio_store == "memory":
        return _memory_portfolio_store
    if settings.portfolio_store != "postgres":
        raise RuntimeError("STAKES_PORTFOLIO_STORE must be memory or postgres")
    if _postgres_portfolio_store is None:
        from app.database import database_pool

        _postgres_portfolio_store = PostgresPortfolioSnapshotStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_portfolio_store


class SchwabBrokerPortfolioSyncAdapter:
    def __init__(
        self,
        *,
        gateway: SchwabPortfolioGateway | None = None,
        store: PortfolioSnapshotRepository | None = None,
    ) -> None:
        self.gateway = gateway
        self.store = store

    def refresh(
        self,
        *,
        material: BrokerCredentialSecretMaterial,
        platform_account_id: str,
    ) -> PortfolioSnapshotResponse:
        sync_started_at = datetime.now(UTC)
        try:
            app_secret, refresh_token = _schwab_oauth_secret_values(material)
            if not material.provider_account_id:
                raise HTTPException(
                    status_code=503,
                    detail="SCHWAB_CREDENTIAL_ACCOUNT_HASH_MISSING",
                )
            tokens = refresh_schwab_access_token(
                app_key=material.primary_key,
                app_secret=app_secret,
                refresh_token=refresh_token,
            )
        except Exception as error:
            _persist_schwab_sync_failure(
                platform_account_id=platform_account_id,
                connected_financial_account_id=material.connected_broker_account_id,
                provider_account_id=material.provider_account_id,
                sync_started_at=sync_started_at,
                error=error,
                store=self.store,
            )
            raise
        return refresh_schwab_portfolio(
            platform_account_id,
            material.connected_broker_account_id,
            access_token=tokens.access_token,
            account_hash=material.provider_account_id,
            gateway=self.gateway,
            store=self.store,
        )


class AlpacaBrokerPortfolioSyncAdapter:
    def __init__(self, *, store: PortfolioSnapshotRepository | None = None) -> None:
        self.store = store

    def refresh(
        self,
        *,
        material: BrokerCredentialSecretMaterial,
        platform_account_id: str,
    ) -> PortfolioSnapshotResponse:
        if material.status != "active" or not material.provider_account_id:
            raise HTTPException(
                status_code=503,
                detail="ALPACA_CREDENTIAL_NOT_READY",
            )
        return refresh_alpaca_portfolio(
            platform_account_id,
            material.connected_broker_account_id,
            gateway=build_alpaca_portfolio_gateway(material),
            store=self.store,
            expected_provider_account_id=material.provider_account_id,
        )


BrokerPortfolioSyncRegistry = Mapping[tuple[str, str], BrokerPortfolioSyncAdapter]


def _allocation_pct(market_value: float, total_equity: float) -> float:
    if total_equity <= 0:
        return 0
    return round((market_value / total_equity) * 100, 2)


def _freshness_status(
    holdings: list[PortfolioHoldingResponse],
) -> str:
    statuses = {holding.data_status for holding in holdings}
    if "missing" in statuses:
        return "missing"
    if "incomplete" in statuses:
        return "incomplete"
    if "stale" in statuses:
        return "stale"
    return "fresh"


def build_portfolio_snapshot(
    *,
    platform_account_id: str,
    connected_financial_account_id: str,
    provider_environment: str,
    total_equity: float,
    cash_balance: float,
    positions: list[PortfolioPosition],
    as_of: datetime,
    sync_started_at: datetime | None = None,
    request_metadata: list[ProviderRequestMetadataResponse] | None = None,
    extra_warnings: list[str] | None = None,
    provider: str = "Alpaca",
    currency: str = "USD",
    source: str = "alpaca_account_sync",
    provider_account_id: str | None = None,
    provider_observation_id: str | None = None,
    buying_power: float = 0,
    broker_capabilities: list[str] | None = None,
    orders: list[PortfolioOrderResponse] | None = None,
    cash_data_status: str = "fresh",
    sync_status: str = "succeeded",
    last_successful_refresh_at: str | None = None,
    sync_errors: list[str] | None = None,
    day_equity: float | None = None,
    period_baseline_equity: float | None = None,
    period_start: str | None = None,
    period_cash_flows: float | None = None,
    period_fees: float | None = None,
    period_other_adjustments: float | None = None,
    transaction_evidence: list[ProviderTransactionEvidenceResponse] | None = None,
    transaction_evidence_status: str | None = None,
    transaction_evidence_limitations: list[str] | None = None,
    transaction_evidence_watermark: str | None = None,
) -> PortfolioSnapshotResponse:
    stock_market_value = round(sum(position.market_value for position in positions), 2)
    reconciled_total = round(stock_market_value + cash_balance, 2)
    tolerance = max(1, round(total_equity * 0.001, 2))
    is_reconciled = abs(reconciled_total - total_equity) <= tolerance
    warnings = [] if is_reconciled else ["PORTFOLIO_TOTAL_UNRECONCILED"]
    warnings.extend(extra_warnings or [])

    holdings = [
        PortfolioHoldingResponse(
            holding_type="stock",
            symbol=position.symbol,
            quantity=position.quantity,
            market_value=position.market_value,
            allocation_pct=_allocation_pct(position.market_value, total_equity),
            average_entry_price=position.average_entry_price,
            data_status=position.data_status,  # type: ignore[arg-type]
        )
        for position in positions
    ]
    holdings.append(
        PortfolioHoldingResponse(
            holding_type="cash",
            symbol="CASH",
            quantity=None,
            market_value=cash_balance,
            allocation_pct=_allocation_pct(cash_balance, total_equity),
            data_status=cash_data_status,  # type: ignore[arg-type]
        )
    )
    freshness_status = _freshness_status(holdings)
    if freshness_status != "fresh":
        warnings.append("PORTFOLIO_DATA_NOT_FRESH")
    order_data_statuses = {order.data_status for order in orders or []}
    if "stale" in order_data_statuses and freshness_status == "fresh":
        freshness_status = "stale"
        warnings.append("PORTFOLIO_ORDERS_NOT_FRESH")
    elif "incomplete" in order_data_statuses and freshness_status == "fresh":
        freshness_status = "incomplete"
        warnings.append("PORTFOLIO_ORDERS_INCOMPLETE")
    elif "missing" in order_data_statuses and freshness_status == "fresh":
        freshness_status = "missing"
        warnings.append("PORTFOLIO_ORDERS_MISSING")
    if sync_status == "failed" and freshness_status == "fresh":
        freshness_status = "missing"
        warnings.append("PORTFOLIO_SYNC_FAILED")
    elif sync_status == "partial" and freshness_status == "fresh":
        freshness_status = "incomplete"
        warnings.append("PORTFOLIO_SYNC_INCOMPLETE")

    as_of_iso = as_of.astimezone(UTC).isoformat().replace("+00:00", "Z")
    day_change = (
        round(total_equity - day_equity, 2) if day_equity is not None else None
    )
    period_change = (
        round(total_equity - period_baseline_equity, 2)
        if period_baseline_equity is not None
        else None
    )
    performance = PortfolioPerformanceResponse(
        day_change=day_change,
        day_change_pct=(
            round(day_change / day_equity * 100, 2)
            if day_change is not None and day_equity
            else None
        ),
        day_period=(
            "Previous provider close → current snapshot"
            if day_change is not None
            else None
        ),
        day_source="provider_account" if day_equity is not None else "unavailable",
        period_change=period_change,
        period_change_pct=(
            round(period_change / period_baseline_equity * 100, 2)
            if period_change is not None and period_baseline_equity
            else None
        ),
        period_start=period_start if period_baseline_equity is not None else None,
        period_end=as_of_iso,
        period_source=(
            "snapshot_history"
            if period_baseline_equity is not None
            else "unavailable"
        ),
        cash_flows=period_cash_flows,
        fees=period_fees,
        other_adjustments=period_other_adjustments,
    )
    resolved_transaction_evidence_status = transaction_evidence_status
    if resolved_transaction_evidence_status is None:
        resolved_transaction_evidence_status = (
            "complete"
            if transaction_evidence is not None
            or all(
                value is not None
                for value in (
                    period_cash_flows,
                    period_fees,
                    period_other_adjustments,
                )
            )
            else "unavailable"
        )

    return PortfolioSnapshotResponse(
        id=f"ps-{platform_account_id[:8]}-{connected_financial_account_id}",
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        provider=provider,  # type: ignore[arg-type]
        provider_environment=provider_environment,  # type: ignore[arg-type]
        currency=currency,
        total_equity=total_equity,
        stock_market_value=stock_market_value,
        cash_balance=cash_balance,
        cash_allocation_pct=_allocation_pct(cash_balance, total_equity),
        holdings=holdings,
        freshness_status=freshness_status,  # type: ignore[arg-type]
        reconciliation_status="reconciled" if is_reconciled else "unreconciled",
        as_of=as_of_iso,
        sync_started_at=(
            (sync_started_at or as_of).astimezone(UTC).isoformat().replace(
                "+00:00", "Z"
            )
        ),
        source=source,  # type: ignore[arg-type]
        request_metadata=request_metadata or [],
        warnings=warnings,
        provider_account_id=provider_account_id,
        provider_observation_id=provider_observation_id,
        buying_power=buying_power,
        broker_capabilities=broker_capabilities or [],
        orders=orders or [],
        sync_status=sync_status,  # type: ignore[arg-type]
        last_successful_refresh_at=last_successful_refresh_at,
        sync_errors=sync_errors or [],
        performance=performance,
        transaction_evidence_status=resolved_transaction_evidence_status,  # type: ignore[arg-type]
        transaction_evidence=transaction_evidence or [],
        transaction_evidence_limitations=transaction_evidence_limitations or [],
        transaction_evidence_watermark=transaction_evidence_watermark,
    )


def _connected_account_from_snapshot(
    snapshot: PortfolioSnapshotResponse,
    *,
    nickname: str,
    last_attempted_refresh_at: str,
    sync_error: str | None,
) -> ConnectedAccountResponse:
    kind = {
        "paper": "paper",
        "live_read_only": "live_read_only",
        "manual": "live_read_only",
    }[snapshot.provider_environment]
    return ConnectedAccountResponse(
        id=snapshot.connected_financial_account_id,
        platform_account_id=snapshot.platform_account_id,
        provider=snapshot.provider,
        nickname=nickname,
        kind=kind,  # type: ignore[arg-type]
        status="active" if sync_error is None else "inactive",
        equity=snapshot.total_equity,
        cash=snapshot.cash_balance,
        buying_power=snapshot.buying_power,
        freshness=snapshot.freshness_status,
        reconciliation_status=snapshot.reconciliation_status,
        sync_status=(
            "synced" if snapshot.sync_status == "succeeded" else "needs_sync"
        ),
        request_metadata=snapshot.request_metadata,
        provider_account_id=snapshot.provider_account_id,
        capabilities=snapshot.broker_capabilities,
        last_attempted_refresh_at=last_attempted_refresh_at,
        last_successful_refresh_at=snapshot.last_successful_refresh_at,
        sync_error=sync_error,
    )


def _portfolio_capabilities(provider: str, environment: str) -> list[str]:
    return default_provider_registry().portfolio_capabilities(provider, environment)


def _order_response(
    order: AlpacaOrderRecord,
    *,
    data_status: str = "fresh",
) -> PortfolioOrderResponse:
    return PortfolioOrderResponse(
        provider_order_id=order.provider_order_id,
        client_order_id=order.client_order_id,
        symbol=order.symbol,
        side=order.side,
        notional=order.notional,
        quantity=order.quantity,
        status=order.status,
        provider_status=order.provider_status,
        filled=PortfolioOrderFillResponse(
            filled_quantity=order.filled_quantity,
            average_fill_price=order.filled_average_price,
            filled_at=order.filled_at,
        ),
        submitted_at=order.submitted_at,
        data_status=data_status,  # type: ignore[arg-type]
    )


def _transaction_evidence_response(
    activity: AlpacaAccountActivityRecord,
    *,
    connected_financial_account_id: str,
    period_start: str | None,
    period_end: str | None,
    previous_watermark: str | None = None,
) -> ProviderTransactionEvidenceResponse:
    limitations = list(activity.limitations)
    if (
        previous_watermark is not None
        and activity.provider_created_at is not None
        and datetime.fromisoformat(
            activity.provider_created_at.replace("Z", "+00:00")
        )
        > datetime.fromisoformat(previous_watermark.replace("Z", "+00:00"))
        and datetime.fromisoformat(activity.source_timestamp.replace("Z", "+00:00"))
        < datetime.fromisoformat(previous_watermark.replace("Z", "+00:00"))
    ):
        limitations.append("PROVIDER_TRANSACTION_LATE_ACTIVITY_REQUIRES_RECOMPUTATION")
    return ProviderTransactionEvidenceResponse(
        source_id=activity.source_id,
        evidence_type=activity.evidence_type,
        provider_activity_type=activity.provider_activity_type,
        connected_financial_account_id=connected_financial_account_id,
        source_timestamp=activity.source_timestamp,
        provider_created_at=activity.provider_created_at,
        evaluated_period_start=period_start,
        evaluated_period_end=period_end,
        data_status=activity.data_status,
        symbol=activity.symbol,
        side=activity.side,
        quantity=activity.quantity,
        unit_price=activity.unit_price,
        amount=activity.amount,
        order_id=activity.order_id,
        limitations=limitations,
    )


def _activity_fetch_after(watermark: str | None) -> str | None:
    if watermark is None:
        return None
    try:
        timestamp = datetime.fromisoformat(watermark.replace("Z", "+00:00"))
    except ValueError:
        return watermark
    return (timestamp - timedelta(days=1)).astimezone(UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _merge_transaction_evidence(
    previous: list[ProviderTransactionEvidenceResponse],
    current: list[ProviderTransactionEvidenceResponse],
) -> list[ProviderTransactionEvidenceResponse]:
    by_source_id = {entry.source_id: entry for entry in previous}
    by_source_id.update({entry.source_id: entry for entry in current})
    return sorted(by_source_id.values(), key=lambda entry: entry.source_timestamp)


def _positions_from_snapshot(
    snapshot: PortfolioSnapshotResponse,
) -> list[PortfolioPosition]:
    return [
        PortfolioPosition(
            symbol=holding.symbol,
            quantity=holding.quantity or 0,
            market_value=holding.market_value,
            average_entry_price=holding.average_entry_price,
            data_status="stale",
        )
        for holding in snapshot.holdings
        if holding.holding_type == "stock"
    ]


def _orders_from_snapshot(
    snapshot: PortfolioSnapshotResponse,
) -> list[PortfolioOrderResponse]:
    return [
        order.model_copy(update={"data_status": "stale"})
        for order in snapshot.orders
    ]


def _sync_error_code(
    section: str,
    error: Exception,
    *,
    provider: str = "ALPACA",
) -> str:
    if isinstance(error, HTTPException):
        detail = error.detail
        if isinstance(detail, str) and detail.isupper():
            return detail
        if isinstance(detail, dict) and isinstance(detail.get("code"), str):
            return detail["code"]
    return f"{provider}_{section.upper()}_SYNC_FAILED"


def _persist_schwab_sync_failure(
    *,
    platform_account_id: str,
    connected_financial_account_id: str,
    provider_account_id: str | None,
    sync_started_at: datetime,
    error: Exception,
    store: PortfolioSnapshotRepository | None,
) -> PortfolioSnapshotResponse:
    previous = (
        store.get_snapshot(platform_account_id, connected_financial_account_id)
        if store is not None
        else None
    )
    sync_error = _sync_error_code("portfolio", error, provider="SCHWAB")
    snapshot = build_portfolio_snapshot(
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        provider="Charles Schwab",
        provider_environment="live_read_only",
        total_equity=previous.total_equity if previous else 0,
        cash_balance=previous.cash_balance if previous else 0,
        currency=previous.currency if previous else "USD",
        positions=_positions_from_snapshot(previous) if previous else [],
        as_of=datetime.now(UTC),
        sync_started_at=sync_started_at,
        request_metadata=previous.request_metadata if previous else [],
        extra_warnings=[sync_error],
        source="schwab_account_sync",
        provider_account_id=(
            provider_account_id
            or (previous.provider_account_id if previous else None)
        ),
        buying_power=previous.buying_power if previous else 0,
        broker_capabilities=_portfolio_capabilities(
            "Charles Schwab", "live_read_only"
        ),
        orders=_orders_from_snapshot(previous) if previous else [],
        cash_data_status="stale" if previous else "missing",
        sync_status="failed",
        last_successful_refresh_at=(
            previous.last_successful_refresh_at if previous else None
        ),
        sync_errors=[sync_error],
    )
    if store is not None:
        store.upsert(
            snapshot,
            nickname="Charles Schwab",
            last_attempted_refresh_at=snapshot.sync_started_at or snapshot.as_of,
            sync_error=sync_error,
        )
    return snapshot


def refresh_alpaca_portfolio(
    platform_account_id: str,
    connected_financial_account_id: str,
    *,
    gateway: StaticAlpacaPortfolioGateway | AlpacaPaperTradingGateway | None = None,
    store: PortfolioSnapshotRepository | None = None,
    expected_provider_account_id: str | None = None,
) -> PortfolioSnapshotResponse:
    sync_started_at = datetime.now(UTC)
    adapter = gateway or default_alpaca_portfolio_gateway()
    previous = (
        store.get_snapshot(platform_account_id, connected_financial_account_id)
        if store is not None
        else None
    )
    metadata_by_request_id = {
        item.request_id: item
        for item in (previous.request_metadata if previous else [])
    }
    sync_errors: list[str] = []
    warnings: list[str] = []
    if isinstance(adapter, StaticAlpacaPortfolioGateway):
        warnings.append(f"{DEMO_DATA_LABEL.upper().replace(' ', '_')}")
    account = None
    account_metadata = None
    try:
        account, account_metadata = adapter.fetch_account(
            connected_financial_account_id
        )
        if (
            expected_provider_account_id is not None
            and account.account_id != expected_provider_account_id
        ):
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "ALPACA_ACCOUNT_ID_MISMATCH",
                    "expected_provider_account_id": expected_provider_account_id,
                    "actual_provider_account_id": account.account_id,
                },
            )
        metadata_by_request_id[account_metadata.request_id] = account_metadata
    except Exception as error:
        if (
            isinstance(error, HTTPException)
            and isinstance(error.detail, dict)
            and error.detail.get("code") == "ALPACA_ACCOUNT_ID_MISMATCH"
        ):
            raise
        sync_errors.append(_sync_error_code("account", error))
        warnings.append(sync_errors[-1])

    positions = []
    positions_metadata = None
    try:
        positions, positions_metadata = adapter.fetch_positions(
            connected_financial_account_id
        )
        metadata_by_request_id[positions_metadata.request_id] = positions_metadata
    except Exception as error:
        sync_errors.append(_sync_error_code("positions", error))
        warnings.append(sync_errors[-1])

    orders: list[AlpacaOrderRecord] = []
    orders_metadata = None
    fetch_orders = getattr(adapter, "fetch_orders", None)
    if fetch_orders is None:
        sync_errors.append("ALPACA_ORDERS_NOT_SUPPORTED")
        warnings.append(sync_errors[-1])
    else:
        try:
            orders, orders_metadata = fetch_orders(connected_financial_account_id)
            metadata_by_request_id[orders_metadata.request_id] = orders_metadata
        except Exception as error:
            sync_errors.append(_sync_error_code("orders", error))
            warnings.append(sync_errors[-1])

    as_of = datetime.now(UTC)
    transaction_evidence: list[ProviderTransactionEvidenceResponse] = []
    transaction_evidence_status = "unavailable"
    transaction_evidence_limitations: list[str] = []
    transaction_evidence_watermark = (
        previous.transaction_evidence_watermark
        if previous is not None
        else None
    )
    activity_after = _activity_fetch_after(transaction_evidence_watermark)
    fetch_activities = getattr(adapter, "fetch_activities", None)
    if fetch_activities is None:
        transaction_evidence_limitations.append("ALPACA_ACTIVITIES_NOT_SUPPORTED")
        if previous is not None:
            transaction_evidence = previous.transaction_evidence
            transaction_evidence_limitations = sorted(
                set(previous.transaction_evidence_limitations)
                | {"ALPACA_ACTIVITIES_NOT_SUPPORTED"}
            )
            transaction_evidence_status = "partial"
    else:
        try:
            activities, activities_metadata = fetch_activities(
                connected_financial_account_id,
                after=activity_after,
                until=as_of.isoformat().replace("+00:00", "Z"),
            )
            metadata_by_request_id[activities_metadata.request_id] = activities_metadata
            current_transaction_evidence = [
                _transaction_evidence_response(
                    activity,
                    connected_financial_account_id=connected_financial_account_id,
                    period_start=activity_after,
                    period_end=as_of.isoformat().replace("+00:00", "Z"),
                    previous_watermark=transaction_evidence_watermark,
                )
                for activity in activities
            ]
            transaction_evidence = _merge_transaction_evidence(
                previous.transaction_evidence if previous is not None else [],
                current_transaction_evidence,
            )
            transaction_evidence_limitations = sorted(
                {
                    limitation
                    for activity in transaction_evidence
                    for limitation in activity.limitations
                }
                | set(
                    f"PROVIDER_TRANSACTION_EVIDENCE_{activity.data_status.upper()}"
                    for activity in transaction_evidence
                    if activity.data_status != "fresh"
                )
            )
            transaction_evidence_status = (
                "partial"
                if transaction_evidence_limitations
                or any(
                    activity.data_status != "fresh" for activity in transaction_evidence
                )
                else "complete"
            )
            retry_limitations = set(transaction_evidence_limitations) - {
                "PROVIDER_TRANSACTION_LATE_ACTIVITY_REQUIRES_RECOMPUTATION"
            }
            if not retry_limitations:
                transaction_evidence_watermark = as_of.isoformat().replace(
                    "+00:00", "Z"
                )
        except Exception as error:
            transaction_evidence_limitations.append(
                _sync_error_code("activities", error)
            )
            sync_errors.append(transaction_evidence_limitations[-1])
            warnings.append(transaction_evidence_limitations[-1])
            if previous is not None:
                transaction_evidence = previous.transaction_evidence
                transaction_evidence_status = "partial"

    if account is None:
        if previous is None:
            total_equity = 0
            cash_balance = 0
            buying_power = 0
            currency = "USD"
            provider_account_id = None
            cash_data_status = "missing"
        else:
            total_equity = previous.total_equity
            cash_balance = previous.cash_balance
            buying_power = previous.buying_power
            currency = previous.currency
            provider_account_id = previous.provider_account_id
            cash_data_status = "stale"
            warnings.append("ALPACA_ACCOUNT_DATA_STALE")
    else:
        total_equity = account.equity
        cash_balance = account.cash
        buying_power = account.buying_power
        currency = account.currency
        provider_account_id = account.account_id
        cash_data_status = "fresh"

    if account is not None and account.status != "ACTIVE":
        warnings.append("ALPACA_ACCOUNT_NOT_ACTIVE")
    if account is not None and account.trading_blocked:
        warnings.append("ALPACA_TRADING_BLOCKED")
    if account is not None and account.transfers_blocked:
        warnings.append("ALPACA_TRANSFERS_BLOCKED")
    if account is not None and account.account_blocked:
        warnings.append("ALPACA_ACCOUNT_BLOCKED")

    if positions_metadata is None and previous is not None:
        portfolio_positions = _positions_from_snapshot(previous)
    else:
        portfolio_positions = [
            PortfolioPosition(
                symbol=position.symbol,
                quantity=position.quantity,
                market_value=position.market_value,
                average_entry_price=position.average_entry_price,
                data_status=position.data_status,
            )
            for position in positions
        ]
    if orders_metadata is None and previous is not None:
        portfolio_orders = _orders_from_snapshot(previous)
    else:
        portfolio_orders = [_order_response(order) for order in orders]

    last_successful_refresh_at = (
        as_of.isoformat().replace("+00:00", "Z")
        if not sync_errors
        else (previous.last_successful_refresh_at if previous else None)
    )
    snapshot = build_portfolio_snapshot(
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        provider_environment="paper",
        total_equity=total_equity,
        cash_balance=cash_balance,
        currency=currency,
        positions=portfolio_positions,
        as_of=as_of,
        sync_started_at=sync_started_at,
        request_metadata=list(metadata_by_request_id.values()),
        extra_warnings=warnings,
        provider_account_id=provider_account_id,
        buying_power=buying_power,
        broker_capabilities=_portfolio_capabilities("Alpaca", "paper"),
        orders=portfolio_orders,
        cash_data_status=cash_data_status,
        sync_status=(
            "failed"
            if account is None
            else "partial"
            if sync_errors
            else "succeeded"
        ),
        last_successful_refresh_at=last_successful_refresh_at,
        sync_errors=sync_errors,
        transaction_evidence=transaction_evidence,
        transaction_evidence_status=transaction_evidence_status,
        transaction_evidence_limitations=transaction_evidence_limitations,
        transaction_evidence_watermark=transaction_evidence_watermark,
        day_equity=account.last_equity if account is not None else None,
        period_baseline_equity=(
            previous.total_equity if account is not None and previous else None
        ),
        period_start=previous.as_of if previous else None,
    )
    if store is not None:
        store.upsert(
            snapshot,
            nickname="Alpaca Paper",
            last_attempted_refresh_at=sync_started_at.isoformat().replace(
                "+00:00", "Z"
            ),
            sync_error=sync_errors[0] if sync_errors else None,
        )
    return snapshot


def refresh_schwab_portfolio(
    platform_account_id: str,
    connected_financial_account_id: str,
    *,
    access_token: str,
    account_hash: str,
    gateway: SchwabPortfolioGateway | None = None,
    store: PortfolioSnapshotRepository | None = None,
) -> PortfolioSnapshotResponse:
    sync_started_at = datetime.now(UTC)
    adapter = gateway or SchwabPortfolioGateway()
    try:
        account, positions, metadata, warnings = adapter.fetch_account_positions(
            access_token=access_token,
            account_hash=account_hash,
        )
    except Exception as error:
        return _persist_schwab_sync_failure(
            platform_account_id=platform_account_id,
            connected_financial_account_id=connected_financial_account_id,
            provider_account_id=None,
            sync_started_at=sync_started_at,
            error=error,
            store=store,
        )

    snapshot = build_portfolio_snapshot(
        platform_account_id=platform_account_id,
        connected_financial_account_id=connected_financial_account_id,
        provider="Charles Schwab",
        provider_environment="live_read_only",
        total_equity=account.equity,
        cash_balance=account.cash,
        currency=account.currency,
        positions=[
            PortfolioPosition(
                symbol=position.symbol,
                quantity=position.quantity,
                market_value=position.market_value,
                average_entry_price=position.average_entry_price,
                data_status=position.data_status,
            )
            for position in positions
        ],
        as_of=datetime.now(UTC),
        sync_started_at=sync_started_at,
        request_metadata=[metadata],
        extra_warnings=warnings,
        source="schwab_account_sync",
        provider_account_id=account.account_id,
        buying_power=account.buying_power,
        broker_capabilities=_portfolio_capabilities(
            "Charles Schwab", "live_read_only"
        ),
    )
    if store is not None:
        store.upsert(
            snapshot,
            nickname="Charles Schwab",
            last_attempted_refresh_at=snapshot.sync_started_at or snapshot.as_of,
            sync_error=None,
        )
    return snapshot


def refresh_broker_credential_portfolio(
    profile: UserProfileResponse,
    platform_account_id: str,
    broker_credential_id: str,
    *,
    schwab_gateway: SchwabPortfolioGateway | None = None,
    sync_adapters: BrokerPortfolioSyncRegistry | None = None,
    store: PortfolioSnapshotRepository | None = None,
) -> PortfolioSnapshotResponse:
    material = get_broker_credential_secret_material(
        profile,
        platform_account_id,
        broker_credential_id=broker_credential_id,
    )
    active_store = store or default_portfolio_snapshot_store()
    adapter = _broker_portfolio_sync_adapter(
        material,
        sync_adapters=sync_adapters,
        schwab_gateway=schwab_gateway,
        store=active_store,
    )
    if adapter is None:
        raise HTTPException(
            status_code=422,
            detail="BROKER_CREDENTIAL_SYNC_NOT_SUPPORTED",
        )

    snapshot = adapter.refresh(
        material=material,
        platform_account_id=platform_account_id,
    )
    active_store.upsert(
        snapshot,
        nickname=material.provider.title(),
        last_attempted_refresh_at=snapshot.sync_started_at or snapshot.as_of,
        sync_error=snapshot.sync_errors[0] if snapshot.sync_errors else None,
    )
    return snapshot


def _broker_portfolio_sync_adapter(
    material: BrokerCredentialSecretMaterial,
    *,
    sync_adapters: BrokerPortfolioSyncRegistry | None = None,
    schwab_gateway: SchwabPortfolioGateway | None = None,
    store: PortfolioSnapshotRepository | None = None,
) -> BrokerPortfolioSyncAdapter | None:
    if sync_adapters is not None:
        return sync_adapters.get((material.provider, material.environment))

    registry = default_provider_registry()
    try:
        registration = registry.resolve(material.provider, material.environment)
    except ValueError:
        return None
    if not registration.supports("portfolio_sync"):
        return None
    return registration.build_portfolio_sync_adapter(
        store=store,
        schwab_gateway=schwab_gateway,
    )


def _schwab_oauth_secret_values(
    material: BrokerCredentialSecretMaterial,
) -> tuple[str, str]:
    try:
        payload = json.loads(material.secondary_secret)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=503,
            detail="SCHWAB_CREDENTIAL_MATERIAL_INVALID",
        ) from error
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=503,
            detail="SCHWAB_CREDENTIAL_MATERIAL_INVALID",
        )
    app_secret = payload.get("app_secret")
    refresh_token = payload.get("refresh_token")
    if (
        not isinstance(app_secret, str)
        or not app_secret.strip()
        or not isinstance(refresh_token, str)
        or not refresh_token.strip()
    ):
        raise HTTPException(
            status_code=503,
            detail="SCHWAB_CREDENTIAL_MATERIAL_INVALID",
        )
    return app_secret, refresh_token


def get_current_portfolio(
    platform_account_id: str,
    connected_financial_account_id: str | None = None,
    *,
    store: PortfolioSnapshotRepository | None = None,
) -> PortfolioSnapshotResponse:
    active_store = store or default_portfolio_snapshot_store()
    if connected_financial_account_id is None:
        snapshots = active_store.list_snapshots(platform_account_id)
        if snapshots:
            return snapshots[0]
        connected_financial_account_id = "cfa-paper-lab"
    snapshot = active_store.get_snapshot(
        platform_account_id,
        connected_financial_account_id,
    )
    if snapshot is not None:
        return snapshot
    if is_demo_mode_enabled() and connected_financial_account_id == "cfa-paper-lab":
        return sample_current_portfolio(
            platform_account_id,
            connected_financial_account_id,
        )
    raise HTTPException(status_code=404, detail="CONNECTED_ACCOUNT_NOT_FOUND")


def get_current_portfolio_for_context(
    context: AccountContext,
) -> PortfolioSnapshotResponse:
    """Read portfolio state only from the already-authorized account context."""

    return get_current_portfolio(
        context.platform_account_id,
        context.connected_financial_account_id,
    )


def build_alpaca_portfolio_gateway(
    material: BrokerCredentialSecretMaterial,
) -> AlpacaPaperTradingGateway:
    configured = load_alpaca_settings().credentials_for("paper")
    return AlpacaPaperTradingGateway(
        credentials=AlpacaCredentials(
            api_key=material.primary_key,
            api_secret=material.secondary_secret,
            api_url=configured.api_url,
        )
    )


def list_portfolio_snapshots(
    platform_account_id: str,
    *,
    store: PortfolioSnapshotRepository | None = None,
    include_sample: bool = True,
) -> list[PortfolioSnapshotResponse]:
    active_store = store or default_portfolio_snapshot_store()
    snapshots = active_store.list_snapshots(platform_account_id)
    if snapshots or not include_sample or not is_demo_mode_enabled():
        return snapshots
    return [sample_current_portfolio(platform_account_id)]


def list_portfolio_snapshot_history(
    platform_account_id: str,
    connected_financial_account_id: str | None = None,
    *,
    limit: int = DEFAULT_PORTFOLIO_SNAPSHOT_HISTORY_PAGE_SIZE,
    cursor: str | None = None,
    store: PortfolioSnapshotRepository | None = None,
) -> PortfolioSnapshotHistoryPageResponse:
    active_store = store or default_portfolio_snapshot_store()
    return active_store.list_snapshot_history_page(
        platform_account_id,
        connected_financial_account_id,
        limit=limit,
        cursor=cursor,
    )


def get_portfolio_snapshot_at(
    platform_account_id: str,
    connected_financial_account_id: str,
    observed_at: datetime,
    *,
    store: PortfolioSnapshotRepository | None = None,
) -> PortfolioSnapshotResponse | None:
    active_store = store or default_portfolio_snapshot_store()
    return active_store.get_snapshot_at(
        platform_account_id,
        connected_financial_account_id,
        observed_at,
    )


def rebuild_current_portfolio_projection(
    platform_account_id: str,
    connected_financial_account_id: str | None = None,
    *,
    store: PortfolioSnapshotRepository | None = None,
) -> None:
    active_store = store or default_portfolio_snapshot_store()
    active_store.rebuild_current_projection(
        platform_account_id,
        connected_financial_account_id,
    )


def maintain_portfolio_snapshot_history(
    platform_account_id: str,
    *,
    now: datetime | None = None,
    store: PortfolioSnapshotRepository | None = None,
) -> PortfolioSnapshotMaintenanceResponse:
    active_store = store or default_portfolio_snapshot_store()
    partitions_created = active_store.ensure_snapshot_history_partitions(now=now)
    configured_retention_days: int | None = None
    if isinstance(active_store, MemoryPortfolioSnapshotStore):
        from app.operations import get_retention_policy

        configured_retention_days = get_retention_policy(
            platform_account_id
        ).portfolio_snapshot_history_days
    retention_days, pruned_rows = active_store.prune_configured_snapshot_history(
        platform_account_id,
        now=now,
        retention_days=configured_retention_days,
    )
    return PortfolioSnapshotMaintenanceResponse(
        platform_account_id=platform_account_id,
        retention_days=retention_days,
        pruned_rows=pruned_rows,
        partitions_created=partitions_created,
    )


def list_connected_account_summaries(
    platform_account_id: str,
    *,
    store: PortfolioSnapshotRepository | None = None,
) -> list[ConnectedAccountResponse]:
    active_store = store or default_portfolio_snapshot_store()
    accounts = active_store.list_connected_accounts(platform_account_id)
    if is_demo_mode_enabled() and (
        not accounts
        or not any(account.id == "cfa-paper-lab" for account in accounts)
    ):
        snapshot = sample_current_portfolio(platform_account_id)
        sample_account = _connected_account_from_snapshot(
            snapshot,
            nickname="Lab Alpaca Paper",
            last_attempted_refresh_at=snapshot.as_of,
            sync_error=None,
        )
        if accounts:
            accounts.append(sample_account)
        else:
            return [sample_account]
    return accounts


def paper_trading_connected_account_id(
    platform_account_id: str,
    connected_financial_account_id: str | None = None,
) -> str | None:
    """The connected account paper-trading flows act on.

    Without an explicit account, the newest snapshot of any provider would be
    used, which can be a read-only Schwab or Robinhood account. Paper decisions,
    previews, and orders must target the account's Alpaca paper account.
    """

    if connected_financial_account_id is not None:
        return connected_financial_account_id
    return next(
        (
            account.id
            for account in list_connected_account_summaries(platform_account_id)
            if account.provider == "Alpaca" and account.kind == "paper"
        ),
        None,
    )


def sample_current_portfolio(
    platform_account_id: str,
    connected_financial_account_id: str = "cfa-paper-lab",
) -> PortfolioSnapshotResponse:
    if not is_demo_mode_enabled():
        raise HTTPException(status_code=503, detail=DEMO_DATA_NOT_AVAILABLE)
    return refresh_alpaca_portfolio(
        platform_account_id,
        connected_financial_account_id,
        gateway=StaticAlpacaPortfolioGateway(),
    )
