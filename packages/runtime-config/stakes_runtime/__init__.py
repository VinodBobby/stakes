"""Shared runtime configuration and error primitives."""

from .config import (
    AuthMode,
    BrokerRuntimeSettings,
    Environment,
    EnvReader,
    StoreBackend,
    TradeCallCreateMode,
    is_safe_demo_mode,
    read_broker_settings,
    read_storage_settings,
    validate_runtime_startup,
)
from .errors import ErrorCategory, ErrorDescriptor, StakesError

__all__ = [
    "AuthMode",
    "BrokerRuntimeSettings",
    "Environment",
    "EnvReader",
    "StoreBackend",
    "TradeCallCreateMode",
    "is_safe_demo_mode",
    "read_broker_settings",
    "read_storage_settings",
    "ErrorCategory",
    "ErrorDescriptor",
    "StakesError",
    "validate_runtime_startup",
]
