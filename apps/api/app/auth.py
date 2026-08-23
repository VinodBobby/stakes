from __future__ import annotations

from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import Header, HTTPException, Request, status

from app.account_context import clear_current_account_context
from app.config import settings

PUBLIC_PATHS = {
    "/health",
    "/health/ready",
    "/docs",
    "/redoc",
    "/openapi.json",
}


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    email: str
    role: str
    claims: dict[str, Any]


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

    context_token = _current_auth_context.set(auth_context)
    try:
        yield auth_context
    finally:
        clear_current_account_context()
        _current_auth_context.reset(context_token)


async def verify_bearer_token(token: str) -> AuthContext:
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
