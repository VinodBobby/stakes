"""Stable, safe error metadata shared by the API and worker."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

_SENSITIVE_KEY_PARTS = frozenset(
    {
        "accesskey",
        "apikey",
        "authorization",
        "credential",
        "password",
        "privatekey",
        "secret",
        "token",
    }
)

def _is_sensitive_key(key: object) -> bool:
    normalized = "".join(
        character for character in str(key).lower() if character.isalnum()
    )
    return any(part in normalized for part in _SENSITIVE_KEY_PARTS)


def sanitize_details(value: Any, *, key: object | None = None) -> Any:
    """Keep boundary metadata safe even when nested provider data is supplied."""

    if key is not None and _is_sensitive_key(key):
        return "[REDACTED]"
    if isinstance(value, Mapping):
        return {
            "[REDACTED]" if _is_sensitive_key(item_key) else str(item_key): (
                sanitize_details(item_value, key=item_key)
            )
            for item_key, item_value in value.items()
        }
    if isinstance(value, list):
        return [sanitize_details(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_details(item) for item in value]
    return value


def canonical_error_category(value: object, *, error_code: str = "") -> ErrorCategory:
    normalized = str(value).lower()
    if normalized in _CATEGORY_BY_LEGACY_VALUE:
        return _CATEGORY_BY_LEGACY_VALUE[normalized]
    prefix = error_code.upper().split("_", 1)[0]
    return {
        "AUTH": ErrorCategory.AUTH,
        "ACCOUNT": ErrorCategory.TENANCY,
        "CONNECTED": ErrorCategory.TENANCY,
        "PLATFORM": ErrorCategory.TENANCY,
        "RBAC": ErrorCategory.AUTH,
        "PROVIDER": ErrorCategory.PROVIDER,
        "ALPACA": ErrorCategory.PROVIDER,
        "QUEUE": ErrorCategory.QUEUE,
        "PERSISTENCE": ErrorCategory.PERSISTENCE,
        "SAFETY": ErrorCategory.SAFETY,
        "KILL": ErrorCategory.SAFETY,
        "CONFIGURATION": ErrorCategory.CONFIGURATION,
        "CONTRACT": ErrorCategory.CONTRACT,
        "JOB": ErrorCategory.CONTRACT,
    }.get(prefix, ErrorCategory.VALIDATION)


def legacy_http_payload(detail: Any, *, status_code: int) -> dict[str, Any]:
    """Adapt legacy HTTP details to the shared error contract."""

    if isinstance(detail, Mapping):
        code = str(detail.get("code", "HTTP_ERROR"))
        message = str(detail.get("message", code))
        category = canonical_error_category(
            detail.get("category", ""), error_code=code
        )
        details = sanitize_details(detail)
    else:
        code = str(detail or "HTTP_ERROR")
        message = code
        category = canonical_error_category("", error_code=code)
        details = {}
    return {
        "code": code,
        "category": category.value,
        "message": message,
        "retryable": status_code >= 500,
        "details": details,
    }


class ErrorCategory(StrEnum):
    AUTH = "auth"
    TENANCY = "tenancy"
    VALIDATION = "validation"
    PROVIDER = "provider"
    QUEUE = "queue"
    PERSISTENCE = "persistence"
    SAFETY = "safety"
    CONTRACT = "contract"
    CONFIGURATION = "configuration"


_CATEGORY_BY_LEGACY_VALUE = {
    "auth": ErrorCategory.AUTH,
    "authentication": ErrorCategory.AUTH,
    "tenancy": ErrorCategory.TENANCY,
    "provider": ErrorCategory.PROVIDER,
    "queue": ErrorCategory.QUEUE,
    "retryable": ErrorCategory.QUEUE,
    "persistence": ErrorCategory.PERSISTENCE,
    "safety": ErrorCategory.SAFETY,
    "validation": ErrorCategory.VALIDATION,
    "malformed": ErrorCategory.CONTRACT,
    "unknown": ErrorCategory.CONTRACT,
    "unsupported": ErrorCategory.CONTRACT,
    "disabled": ErrorCategory.SAFETY,
    "terminal": ErrorCategory.VALIDATION,
}


@dataclass(frozen=True)
class ErrorDescriptor:
    code: str
    category: ErrorCategory
    message: str
    retryable: bool = False
    http_status: int = 500


class StakesError(Exception):
    """An application error with safe representations for each boundary.

    Callers provide only redacted details. Raw provider payloads, credentials,
    and exception strings are never copied into these representations.
    """

    def __init__(
        self,
        descriptor: ErrorDescriptor,
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.descriptor = descriptor
        self.details = sanitize_details(details or {})
        super().__init__(descriptor.code)

    @property
    def error_code(self) -> str:
        return self.descriptor.code

    @property
    def failure_category(self) -> str:
        return self.descriptor.category.value

    @property
    def retryable(self) -> bool:
        return self.descriptor.retryable

    @property
    def public_message(self) -> str:
        return self.descriptor.message

    def http_detail(self) -> dict[str, Any]:
        return self._boundary_payload()

    def job_details(self, *, retry_scheduled: bool) -> dict[str, Any]:
        return {
            **self._boundary_payload(),
            "retry_scheduled": retry_scheduled,
        }

    def audit_fields(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "error_category": self.failure_category,
            "retryable": self.retryable,
            "details": sanitize_details(self.details),
        }

    def ui_payload(self) -> dict[str, Any]:
        return {
            "code": self.error_code,
            "category": self.failure_category,
            "message": self.public_message,
            "retryable": self.retryable,
            "details": sanitize_details(self.details),
        }

    def _boundary_payload(self) -> dict[str, Any]:
        return {
            "code": self.error_code,
            "category": self.failure_category,
            "message": self.public_message,
            "retryable": self.retryable,
            "details": sanitize_details(self.details),
        }
