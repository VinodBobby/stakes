"""Stable, safe error metadata shared by the API and worker."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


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
        self.details = dict(details or {})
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
            "details": dict(self.details),
        }

    def ui_payload(self) -> dict[str, Any]:
        return {
            "code": self.error_code,
            "category": self.failure_category,
            "message": self.public_message,
            "retryable": self.retryable,
            "details": dict(self.details),
        }

    def _boundary_payload(self) -> dict[str, Any]:
        return {
            "code": self.error_code,
            "category": self.failure_category,
            "message": self.public_message,
            "retryable": self.retryable,
            "details": dict(self.details),
        }
