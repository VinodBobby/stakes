"""Account-scoped service keys for the notification API.

The secret is only used for verification. Database rows contain its SHA-256
digest, never the token or plain secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

import psycopg
from fastapi import HTTPException, status
from psycopg.rows import dict_row
from stakes_runtime.database import PostgresConnectionPool

from app.audit_events import record_audit_event
from app.config import settings
from app.schemas import (
    ServicePrincipalCreateRequest,
    ServicePrincipalCreateResponse,
    ServicePrincipalResponse,
)

_SERVICE_KEY_PREFIX = "stk_svc_"
_SERVICE_KEY_CACHE_SECONDS = 60.0
_ROTATION_OVERLAP = timedelta(hours=24)
_DEFAULT_EXPIRY = timedelta(days=90)
_BASE32_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")
_SELECT_COLUMNS = """
    id, key_id, secret_hash, previous_secret_hash, previous_secret_expires_at,
    platform_account_id, name, scopes, allowed_list_ids, allow_security,
    allowed_audience_types, allow_raw_html, rate_limit_per_minute,
    daily_recipient_quota, per_recipient_hourly_cap, status, expires_at,
    last_used_at, created_at
"""


@dataclass(frozen=True)
class ServicePrincipal:
    id: str
    key_id: str
    secret_hash: bytes
    previous_secret_hash: bytes | None
    previous_secret_expires_at: datetime | None
    platform_account_id: str
    name: str
    scopes: frozenset[str]
    allowed_list_ids: frozenset[str] | None
    allow_security: bool
    allowed_audience_types: frozenset[str]
    allow_raw_html: bool
    rate_limit_per_minute: int
    daily_recipient_quota: int
    per_recipient_hourly_cap: int
    status: str
    expires_at: datetime
    last_used_at: datetime | None
    created_at: datetime


@dataclass(frozen=True)
class NewServicePrincipal:
    id: str
    key_id: str
    secret_hash: bytes
    platform_account_id: str
    created_by_user_id: str
    request: ServicePrincipalCreateRequest
    expires_at: datetime


class ServicePrincipalRepository(Protocol):
    def create(self, principal: NewServicePrincipal) -> ServicePrincipal: ...

    def find_by_key_id(self, key_id: str) -> ServicePrincipal | None: ...

    def list_for_account(self, platform_account_id: str) -> list[ServicePrincipal]: ...

    def rotate(
        self,
        platform_account_id: str,
        principal_id: str,
        secret_hash: bytes,
        previous_secret_expires_at: datetime,
    ) -> ServicePrincipal | None: ...

    def set_status(
        self, platform_account_id: str, principal_id: str, status: str
    ) -> ServicePrincipal | None: ...

    def touch_last_used(self, key_id: str) -> None: ...


class PostgresServicePrincipalRepository:
    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def create(self, principal: NewServicePrincipal) -> ServicePrincipal:
        request = principal.request
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    insert into service_principals (
                      id, key_id, secret_hash, platform_account_id, name, scopes,
                      allowed_list_ids, allow_security, allowed_audience_types,
                      allow_raw_html, rate_limit_per_minute, daily_recipient_quota,
                      per_recipient_hourly_cap, expires_at, created_by_user_id
                    )
                    values (
                      %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    returning {_SELECT_COLUMNS}
                    """,
                    (
                        principal.id,
                        principal.key_id,
                        principal.secret_hash,
                        principal.platform_account_id,
                        request.name,
                        request.scopes,
                        request.allowed_list_ids,
                        request.allow_security,
                        request.allowed_audience_types,
                        request.allow_raw_html,
                        request.rate_limit_per_minute,
                        request.daily_recipient_quota,
                        request.per_recipient_hourly_cap,
                        principal.expires_at,
                        principal.created_by_user_id,
                    ),
                )
                row = cursor.fetchone()
        if row is None:
            raise RuntimeError("SERVICE_PRINCIPAL_CREATE_FAILED")
        return _principal_from_row(row)

    def find_by_key_id(self, key_id: str) -> ServicePrincipal | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select {_SELECT_COLUMNS}
                    from service_principals
                    where key_id = %s
                    """,
                    (key_id,),
                )
                row = cursor.fetchone()
        return _principal_from_row(row) if row is not None else None

    def list_for_account(self, platform_account_id: str) -> list[ServicePrincipal]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select {_SELECT_COLUMNS}
                    from service_principals
                    where platform_account_id = %s
                    order by created_at desc, id desc
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [_principal_from_row(row) for row in rows]

    def rotate(
        self,
        platform_account_id: str,
        principal_id: str,
        secret_hash: bytes,
        previous_secret_expires_at: datetime,
    ) -> ServicePrincipal | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    update service_principals
                    set previous_secret_hash = secret_hash,
                        previous_secret_expires_at = %s,
                        secret_hash = %s
                    where platform_account_id = %s and id = %s and status != 'revoked'
                    returning {_SELECT_COLUMNS}
                    """,
                    (
                        previous_secret_expires_at,
                        secret_hash,
                        platform_account_id,
                        principal_id,
                    ),
                )
                row = cursor.fetchone()
        return _principal_from_row(row) if row is not None else None

    def set_status(
        self, platform_account_id: str, principal_id: str, status_value: str
    ) -> ServicePrincipal | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    update service_principals
                    set status = %s,
                        revoked_at = case when %s = 'revoked' then now()
                          else revoked_at end
                    where platform_account_id = %s and id = %s
                    returning {_SELECT_COLUMNS}
                    """,
                    (status_value, status_value, platform_account_id, principal_id),
                )
                row = cursor.fetchone()
        return _principal_from_row(row) if row is not None else None

    def touch_last_used(self, key_id: str) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update service_principals
                    set last_used_at = now()
                    where key_id = %s
                      and (last_used_at is null or last_used_at < now()
                        - interval '1 minute')
                    """,
                    (key_id,),
                )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_postgres_repository: PostgresServicePrincipalRepository | None = None
_key_cache: dict[str, tuple[float, ServicePrincipal]] = {}


def create_service_principal(
    platform_account_id: str,
    request: ServicePrincipalCreateRequest,
    *,
    created_by_user_id: str,
    repository: ServicePrincipalRepository | None = None,
) -> ServicePrincipalCreateResponse:
    secret = _new_secret()
    new_principal = NewServicePrincipal(
        id=_new_id(),
        key_id=_new_key_id(),
        secret_hash=_secret_hash(secret),
        platform_account_id=platform_account_id,
        created_by_user_id=created_by_user_id,
        request=request,
        expires_at=request.expires_at or datetime.now(UTC) + _DEFAULT_EXPIRY,
    )
    if new_principal.expires_at <= datetime.now(UTC):
        raise _unprocessable("SERVICE_PRINCIPAL_EXPIRY_INVALID")
    principal = (repository or default_service_principal_repository()).create(
        new_principal
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=created_by_user_id,
        action="service_principal.created",
        object_type="service_principal",
        object_id=principal.id,
        outcome="succeeded",
        reason_codes=["SERVICE_PRINCIPAL_CREATED"],
    )
    return ServicePrincipalCreateResponse(
        principal=_response(principal),
        token=_format_token(principal.key_id, secret),
    )


def list_service_principals(
    platform_account_id: str,
    *,
    repository: ServicePrincipalRepository | None = None,
) -> list[ServicePrincipalResponse]:
    active_repository = repository or default_service_principal_repository()
    principals = active_repository.list_for_account(platform_account_id)
    return [_response(principal) for principal in principals]


def rotate_service_principal(
    platform_account_id: str,
    principal_id: str,
    *,
    actor_id: str,
    repository: ServicePrincipalRepository | None = None,
) -> ServicePrincipalCreateResponse:
    secret = _new_secret()
    active_repository = repository or default_service_principal_repository()
    principal = active_repository.rotate(
        platform_account_id,
        principal_id,
        _secret_hash(secret),
        datetime.now(UTC) + _ROTATION_OVERLAP,
    )
    if principal is None:
        raise _not_found("SERVICE_PRINCIPAL_NOT_FOUND")
    _key_cache.pop(principal.key_id, None)
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_id,
        action="service_principal.rotated",
        object_type="service_principal",
        object_id=principal.id,
        outcome="succeeded",
        reason_codes=["SERVICE_PRINCIPAL_ROTATED"],
    )
    return ServicePrincipalCreateResponse(
        principal=_response(principal),
        token=_format_token(principal.key_id, secret),
    )


def pause_service_principal(
    platform_account_id: str,
    principal_id: str,
    *,
    actor_id: str,
    repository: ServicePrincipalRepository | None = None,
) -> ServicePrincipalResponse:
    return _change_status(
        platform_account_id,
        principal_id,
        status_value="paused",
        actor_id=actor_id,
        repository=repository,
    )


def revoke_service_principal(
    platform_account_id: str,
    principal_id: str,
    *,
    actor_id: str,
    repository: ServicePrincipalRepository | None = None,
) -> ServicePrincipalResponse:
    return _change_status(
        platform_account_id,
        principal_id,
        status_value="revoked",
        actor_id=actor_id,
        repository=repository,
    )


def verify_service_key(
    token: str,
    *,
    repository: ServicePrincipalRepository | None = None,
) -> ServicePrincipal:
    key_id, secret = _parse_token(token)
    principal = _find_principal(
        key_id, repository=repository or default_service_principal_repository()
    )
    if principal is None or not _principal_accepts_secret(principal, secret):
        raise _unauthorized()
    if principal.status != "active" or principal.expires_at <= datetime.now(UTC):
        raise _unauthorized()
    (repository or default_service_principal_repository()).touch_last_used(key_id)
    return principal


def reset_service_principal_cache() -> None:
    _key_cache.clear()


def default_service_principal_repository() -> ServicePrincipalRepository:
    global _postgres_repository
    if _postgres_repository is None:
        from app.database import database_pool

        _postgres_repository = PostgresServicePrincipalRepository(
            settings.database_url, pool=database_pool
        )
    return _postgres_repository


def _change_status(
    platform_account_id: str,
    principal_id: str,
    *,
    status_value: str,
    actor_id: str,
    repository: ServicePrincipalRepository | None,
) -> ServicePrincipalResponse:
    principal = (repository or default_service_principal_repository()).set_status(
        platform_account_id, principal_id, status_value
    )
    if principal is None:
        raise _not_found("SERVICE_PRINCIPAL_NOT_FOUND")
    _key_cache.pop(principal.key_id, None)
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_id,
        action=f"service_principal.{status_value}",
        object_type="service_principal",
        object_id=principal.id,
        outcome="succeeded",
        reason_codes=[f"SERVICE_PRINCIPAL_{status_value.upper()}"],
    )
    return _response(principal)


def _find_principal(
    key_id: str, *, repository: ServicePrincipalRepository
) -> ServicePrincipal | None:
    cached = _key_cache.get(key_id)
    if cached is not None and time.monotonic() - cached[0] < _SERVICE_KEY_CACHE_SECONDS:
        return cached[1]
    principal = repository.find_by_key_id(key_id)
    if principal is not None:
        _key_cache[key_id] = (time.monotonic(), principal)
    return principal


def _principal_accepts_secret(principal: ServicePrincipal, secret: str) -> bool:
    secret_hash = _secret_hash(secret)
    if hmac.compare_digest(principal.secret_hash, secret_hash):
        return True
    return bool(
        principal.previous_secret_hash
        and principal.previous_secret_expires_at
        and principal.previous_secret_expires_at > datetime.now(UTC)
        and hmac.compare_digest(principal.previous_secret_hash, secret_hash)
    )


def _response(principal: ServicePrincipal) -> ServicePrincipalResponse:
    return ServicePrincipalResponse(
        id=principal.id,
        key_id=principal.key_id,
        platform_account_id=principal.platform_account_id,
        name=principal.name,
        scopes=sorted(principal.scopes),
        allowed_list_ids=(
            sorted(principal.allowed_list_ids)
            if principal.allowed_list_ids is not None
            else None
        ),
        allowed_audience_types=sorted(principal.allowed_audience_types),
        allow_security=principal.allow_security,
        allow_raw_html=principal.allow_raw_html,
        rate_limit_per_minute=principal.rate_limit_per_minute,
        daily_recipient_quota=principal.daily_recipient_quota,
        per_recipient_hourly_cap=principal.per_recipient_hourly_cap,
        status=principal.status,
        expires_at=principal.expires_at,
        last_used_at=principal.last_used_at,
        created_at=principal.created_at,
    )


def _principal_from_row(row: Mapping[str, object]) -> ServicePrincipal:
    return ServicePrincipal(
        id=str(row["id"]),
        key_id=str(row["key_id"]),
        secret_hash=bytes(row["secret_hash"]),
        previous_secret_hash=(
            bytes(row["previous_secret_hash"])
            if row["previous_secret_hash"] is not None
            else None
        ),
        previous_secret_expires_at=_datetime_or_none(
            row["previous_secret_expires_at"]
        ),
        platform_account_id=str(row["platform_account_id"]),
        name=str(row["name"]),
        scopes=frozenset(str(value) for value in row["scopes"]),
        allowed_list_ids=(
            frozenset(str(value) for value in row["allowed_list_ids"])
            if row["allowed_list_ids"] is not None
            else None
        ),
        allow_security=bool(row["allow_security"]),
        allowed_audience_types=frozenset(
            str(value) for value in row["allowed_audience_types"]
        ),
        allow_raw_html=bool(row["allow_raw_html"]),
        rate_limit_per_minute=int(row["rate_limit_per_minute"]),
        daily_recipient_quota=int(row["daily_recipient_quota"]),
        per_recipient_hourly_cap=int(row["per_recipient_hourly_cap"]),
        status=str(row["status"]),
        expires_at=_required_datetime(row["expires_at"]),
        last_used_at=_datetime_or_none(row["last_used_at"]),
        created_at=_required_datetime(row["created_at"]),
    )


def _new_key_id() -> str:
    return base64.b32encode(secrets.token_bytes(8)).decode("ascii").rstrip("=")[:12]


def _new_secret() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")


def _new_id() -> str:
    from stakes_notifications.contacts import new_id

    return new_id()


def _format_token(key_id: str, secret: str) -> str:
    return f"{_SERVICE_KEY_PREFIX}{key_id}_{secret}"


def _parse_token(token: str) -> tuple[str, str]:
    parts = token.split("_", 3)
    if (
        len(parts) != 4
        or parts[0] != "stk"
        or parts[1] != "svc"
        or len(parts[2]) != 12
        or any(character not in _BASE32_ALPHABET for character in parts[2])
        or not parts[3]
    ):
        raise _unauthorized()
    return parts[2], parts[3]


def _secret_hash(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8")).digest()


def _datetime_or_none(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _required_datetime(value: object) -> datetime:
    if not isinstance(value, datetime):
        raise RuntimeError("SERVICE_PRINCIPAL_TIMESTAMP_INVALID")
    return value


def _not_found(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=code)


def _unprocessable(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=code)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="INVALID_SERVICE_PRINCIPAL_TOKEN",
        headers={"WWW-Authenticate": "Bearer"},
    )
