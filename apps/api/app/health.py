from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

import psycopg

from app.alpaca import load_alpaca_settings
from app.config import settings
from app.database import database_pool
from app.demo import is_process_demo_mode_enabled
from app.schemas import ComponentHealthResponse, ReadinessResponse

ComponentStatus = Literal["ok", "warn", "fail"]


@dataclass(frozen=True)
class ComponentCheck:
    name: str
    status: ComponentStatus
    message: str
    details: dict[str, str | list[str]]


def _is_static_alpaca_enabled() -> bool:
    return is_process_demo_mode_enabled()


def _tcp_check(host: str, port: int, *, timeout_seconds: float = 2) -> None:
    with socket.create_connection((host, port), timeout=timeout_seconds):
        return


def check_database() -> ComponentCheck:
    try:
        connection_context = (
            database_pool.connection()
            if database_pool.opened
            else psycopg.connect(settings.database_url, connect_timeout=2)
        )
        with connection_context as connection:
            with connection.cursor() as cursor:
                cursor.execute("select 1")
                cursor.fetchone()
    except Exception as error:
        return ComponentCheck(
            name="database",
            status="fail",
            message="Database is unreachable or failed a simple query.",
            details={"error": error.__class__.__name__},
        )

    return ComponentCheck(
        name="database",
        status="ok",
        message="Database connection succeeded.",
        details={},
    )


def check_redis() -> ComponentCheck:
    parsed = urlparse(settings.redis_url)
    host = parsed.hostname
    port = parsed.port or 6379
    if host is None:
        return ComponentCheck(
            name="redis",
            status="fail",
            message="REDIS_URL is missing a host.",
            details={},
        )

    try:
        _tcp_check(host, port)
    except OSError as error:
        return ComponentCheck(
            name="redis",
            status="fail",
            message="Redis TCP connection failed.",
            details={
                "host": host,
                "port": str(port),
                "error": error.__class__.__name__,
            },
        )

    return ComponentCheck(
        name="redis",
        status="ok",
        message="Redis TCP connection succeeded.",
        details={"host": host, "port": str(port)},
    )


def check_alpaca_paper_config() -> ComponentCheck:
    alpaca = load_alpaca_settings()
    missing = [
        name
        for name, value in {
            "ALPACA_PAPER_API_KEY": alpaca.paper.api_key,
            "ALPACA_PAPER_API_SECRET": alpaca.paper.api_secret,
        }.items()
        if not value
    ]

    if missing and _is_static_alpaca_enabled():
        return ComponentCheck(
            name="alpaca_paper",
            status="warn",
            message=(
                "Using local demo Alpaca data because explicit demo mode is enabled."
            ),
            details={"missing_env": missing, "mode": "static"},
        )

    if missing:
        return ComponentCheck(
            name="alpaca_paper",
            status="fail",
            message=(
                "Alpaca paper credentials are missing; Doppler may not be injected."
            ),
            details={"missing_env": missing, "mode": "live"},
        )

    return ComponentCheck(
        name="alpaca_paper",
        status="ok",
        message="Alpaca paper credentials are configured.",
        details={"api_url": alpaca.paper.api_url, "mode": "live"},
    )


def build_readiness() -> ReadinessResponse:
    checks = [
        check_database(),
        check_redis(),
        check_alpaca_paper_config(),
    ]
    status: Literal["ok", "degraded", "fail"] = "ok"
    if any(check.status == "fail" for check in checks):
        status = "fail"
    elif any(check.status == "warn" for check in checks):
        status = "degraded"

    return ReadinessResponse(
        service=settings.app_name,
        status=status,
        version=settings.app_version,
        checks=[
            ComponentHealthResponse(
                name=check.name,
                status=check.status,
                message=check.message,
                details=check.details,
            )
            for check in checks
        ],
    )
