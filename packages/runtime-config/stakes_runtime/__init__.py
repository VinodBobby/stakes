"""Shared runtime configuration and error primitives."""

from .config import (
    AuthMode,
    Environment,
    EnvReader,
    is_safe_demo_mode,
    validate_runtime_startup,
)
from .errors import ErrorCategory, ErrorDescriptor, StakesError

__all__ = [
    "AuthMode",
    "Environment",
    "EnvReader",
    "is_safe_demo_mode",
    "ErrorCategory",
    "ErrorDescriptor",
    "StakesError",
    "validate_runtime_startup",
]
