"""Shared runtime configuration and error primitives."""

from .config import (
    WORKER_QUEUE_CLASSES,
    AuthMode,
    BrokerRuntimeSettings,
    Environment,
    EnvReader,
    ExecutionRuntimeSettings,
    StoreBackend,
    TradeCallCreateMode,
    WorkerProfile,
    WorkerQueueClass,
    is_safe_demo_mode,
    read_broker_settings,
    read_execution_settings,
    read_storage_settings,
    validate_runtime_startup,
)
from .errors import ErrorCategory, ErrorDescriptor, StakesError

__all__ = [
    "AuthMode",
    "BrokerRuntimeSettings",
    "ExecutionRuntimeSettings",
    "Environment",
    "EnvReader",
    "StoreBackend",
    "TradeCallCreateMode",
    "WorkerProfile",
    "WorkerQueueClass",
    "WORKER_QUEUE_CLASSES",
    "is_safe_demo_mode",
    "read_broker_settings",
    "read_execution_settings",
    "read_storage_settings",
    "ErrorCategory",
    "ErrorDescriptor",
    "StakesError",
    "validate_runtime_startup",
]
