from __future__ import annotations

import os
from dataclasses import dataclass

DEMO_DATA_LABEL = "Local demo data"
DEMO_DATA_NOT_AVAILABLE = "DEMO_DATA_NOT_AVAILABLE"
_DEMO_ENVIRONMENTS = frozenset({"local", "test"})
_DEMO_AUTH_MODES = frozenset({"local", "test"})
_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def parse_demo_mode(value: str | None, *, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in _TRUE_VALUES


def is_explicit_demo_mode(
    *,
    environment: str,
    auth_mode: str,
    demo_mode: bool,
) -> bool:
    """Allow fixtures only for an explicitly enabled local/test runtime."""

    return (
        demo_mode
        and environment.strip().lower() in _DEMO_ENVIRONMENTS
        and auth_mode.strip().lower() in _DEMO_AUTH_MODES
    )


def is_demo_mode_enabled() -> bool:
    """Read the current process mode without importing Settings at module load."""

    from app.config import settings

    environment_override = os.getenv("STAKES_ENVIRONMENT")
    auth_mode_override = os.getenv("STAKES_AUTH_MODE")
    demo_mode_override = os.getenv("STAKES_DEMO_MODE")
    return is_explicit_demo_mode(
        environment=environment_override or settings.environment,
        auth_mode=auth_mode_override or settings.auth_mode,
        demo_mode=(
            parse_demo_mode(demo_mode_override)
            if demo_mode_override is not None
            else settings.demo_mode
            if environment_override is None and auth_mode_override is None
            else False
        ),
    )


def is_process_demo_mode_enabled() -> bool:
    """Evaluate environment variables directly for gateway selection tests."""

    auth_mode = os.getenv("STAKES_AUTH_MODE", "").lower()
    return is_explicit_demo_mode(
        environment=os.getenv("STAKES_ENVIRONMENT", "").lower(),
        auth_mode=auth_mode,
        demo_mode=parse_demo_mode(os.getenv("STAKES_DEMO_MODE")),
    )


@dataclass(frozen=True)
class DemoDataAdapter:
    """Explicit marker for static data that is safe only in local demos."""

    label: str = DEMO_DATA_LABEL
    source: str = "static_fixture"


def demo_data_adapter() -> DemoDataAdapter | None:
    return DemoDataAdapter() if is_demo_mode_enabled() else None
