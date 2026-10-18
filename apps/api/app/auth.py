from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from fastapi import Header, HTTPException, Request, status

from app.account_context import clear_current_account_context
from app.config import settings
from app.service_principals import verify_service_key

PUBLIC_PATHS = {
    "/health",
    "/health/ready",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/notifications/webhooks/ses",
    "/subscriptions/subscribe",
    "/subscriptions/confirm",
    "/subscriptions/unsubscribe",
    "/subscriptions/unsubscribe/preview",
    "/subscriptions/unsubscribe/reason",
    "/subscriptions/resubscribe",
    "/subscriptions/preferences",
}

_SERVICE_ROUTE_PATTERNS = (
    ("POST", re.compile(r"/accounts/[^/]+/notifications/send")),
    ("POST", re.compile(r"/accounts/[^/]+/notifications/preview")),
    ("GET", re.compile(r"/accounts/[^/]+/notifications/broadcasts")),
    (
        "GET",
        re.compile(r"/accounts/[^/]+/notifications/broadcasts/[^/]+"),
    ),
    (
        "POST",
        re.compile(r"/accounts/[^/]+/notifications/broadcasts/[^/]+/cancel"),
    ),
    ("GET", re.compile(r"/accounts/[^/]+/lists")),
    ("POST", re.compile(r"/accounts/[^/]+/lists")),
    ("GET", re.compile(r"/accounts/[^/]+/lists/[^/]+")),
    ("PATCH", re.compile(r"/accounts/[^/]+/lists/[^/]+")),
    ("POST", re.compile(r"/accounts/[^/]+/lists/[^/]+/imports")),
    ("GET", re.compile(r"/accounts/[^/]+/lists/[^/]+/imports/[^/]+")),
    (
        "GET",
        re.compile(r"/accounts/[^/]+/lists/[^/]+/imports/[^/]+/rows"),
    ),
    ("PUT", re.compile(r"/accounts/[^/]+/lists/[^/]+/subscriptions")),
    ("DELETE", re.compile(r"/accounts/[^/]+/lists/[^/]+/subscriptions")),
    ("GET", re.compile(r"/accounts/[^/]+/contacts")),
    ("GET", re.compile(r"/accounts/[^/]+/contacts/[^/]+")),
)


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    email: str
    role: str
    claims: dict[str, Any]
    principal_type: Literal["user", "service"] = "user"
    service_principal_id: str | None = None
    service_key_id: str | None = None
    platform_account_id: str | None = None
    scopes: frozenset[str] = frozenset()
    allowed_list_ids: frozenset[str] | None = None
    allowed_audience_types: frozenset[str] = frozenset()
    allow_security: bool = False
    allow_raw_html: bool = False
    rate_limit_per_minute: int = 60


_current_auth_context: ContextVar[AuthContext | None] = ContextVar(
    "current_auth_context",
    default=None,
)


def get_current_auth_context() -> AuthContext | None:
    return _current_auth_context.get()


async def require_authenticated_request(
    request: Request,
    authorization: str | None = Header(default=None),
) -> AsyncIterator[AuthContext | None]:
    clear_current_account_context()
    if request.method == "OPTIONS" or request.url.path in PUBLIC_PATHS:
        yield None
        return

    token = _extract_bearer_token(authorization)
    auth_context = await verify_bearer_token(token)
    if auth_context.principal_type == "service" and not _service_route_allowed(
        request.method, request.url.path
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SERVICE_PRINCIPAL_NOT_ALLOWED",
        )

    context_token = _current_auth_context.set(auth_context)
    try:
        yield auth_context
    finally:
        clear_current_account_context()
        _current_auth_context.reset(context_token)


async def verify_bearer_token(token: str) -> AuthContext:
    if token.startswith("stk_svc_"):
        principal = verify_service_key(token)
        return AuthContext(
            user_id=f"service:{principal.id}",
            email="",
            role="service",
            claims={"sub": f"service:{principal.id}", "role": "service"},
            principal_type="service",
            service_principal_id=principal.id,
            service_key_id=principal.key_id,
            platform_account_id=principal.platform_account_id,
            scopes=principal.scopes,
            allowed_list_ids=principal.allowed_list_ids,
            allowed_audience_types=principal.allowed_audience_types,
            allow_security=principal.allow_security,
            allow_raw_html=principal.allow_raw_html,
            rate_limit_per_minute=principal.rate_limit_per_minute,
        )
    auth_mode = settings.auth_mode
    if auth_mode == "local":
        return _verify_local_token(token)
    if auth_mode == "supabase":
        return await _verify_supabase_token(token)
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="AUTH_MODE_NOT_SUPPORTED",
    )


def _extract_bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="AUTHORIZATION_REQUIRED",
            headers={"WWW-Authenticate": "Bearer"},
        )

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="BEARER_TOKEN_REQUIRED",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token


def _verify_local_token(token: str) -> AuthContext:
    if not settings.local_auth_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LOCAL_AUTH_TOKEN_NOT_CONFIGURED",
        )
    if token != settings.local_auth_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="INVALID_AUTH_TOKEN",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return AuthContext(
        user_id=settings.local_auth_user_id,
        email=settings.local_auth_email,
        role="authenticated",
        claims={
            "sub": settings.local_auth_user_id,
            "email": settings.local_auth_email,
            "role": "authenticated",
        },
    )


async def _verify_supabase_token(token: str) -> AuthContext:
    if not settings.supabase_url or not settings.supabase_publishable_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SUPABASE_AUTH_NOT_CONFIGURED",
        )

    try:
        async with httpx.AsyncClient(
            timeout=settings.supabase_auth_timeout_seconds,
        ) as client:
            response = await client.get(
                f"{settings.supabase_url}/auth/v1/user",
                headers={
                    "apikey": settings.supabase_publishable_key,
                    "Authorization": f"Bearer {token}",
                },
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SUPABASE_AUTH_UNAVAILABLE",
        ) from exc

    if response.status_code in {
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_403_FORBIDDEN,
    }:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="INVALID_AUTH_TOKEN",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SUPABASE_AUTH_UNAVAILABLE",
        )

    claims = response.json()
    user_id = _required_string(claims, "id")
    email = claims.get("email")
    if not isinstance(email, str) or not email:
        email = f"{user_id}@supabase.local"

    return AuthContext(
        user_id=user_id,
        email=email,
        role="authenticated",
        claims=claims,
    )


def _required_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="INVALID_AUTH_TOKEN",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return value


def _service_route_allowed(method: str, path: str) -> bool:
    return any(
        method == expected_method and pattern.fullmatch(path)
        for expected_method, pattern in _SERVICE_ROUTE_PATTERNS
    )
