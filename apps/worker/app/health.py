from __future__ import annotations

import os

import redis
from stakes_runtime.errors import StakesError

from app.alpaca import load_alpaca_settings
from app.config import settings


def _static_alpaca_enabled() -> bool:
    return (
        os.getenv("STAKES_DEMO_MODE", "").lower() in {"1", "true", "yes", "on"}
        and os.getenv("STAKES_ENVIRONMENT", "").lower() in {"local", "test"}
        and os.getenv("STAKES_AUTH_MODE", "").lower() in {"local", "test"}
    )


def check_worker_readiness() -> tuple[bool, list[str]]:
    failures: list[str] = []

    try:
        settings.validate_startup()
    except StakesError as error:
        failures.append(f"config:{error.error_code}")

    try:
        client = redis.Redis.from_url(
            settings.redis_url,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        client.ping()
    except redis.RedisError as error:
        failures.append(f"redis:{error.__class__.__name__}")

    alpaca = load_alpaca_settings()
    missing_alpaca = [
        name
        for name, value in {
            "ALPACA_PAPER_API_KEY": alpaca.paper.api_key,
            "ALPACA_PAPER_API_SECRET": alpaca.paper.api_secret,
        }.items()
        if not value
    ]
    if missing_alpaca and not _static_alpaca_enabled():
        failures.append(f"alpaca_paper_missing:{','.join(missing_alpaca)}")

    return len(failures) == 0, failures
