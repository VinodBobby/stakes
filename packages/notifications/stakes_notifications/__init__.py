"""Shared notification policy primitives for the API and worker.

This package has no application-service imports.  It keeps recipient,
subscription, compliance, token, and rendering behavior identical on both
runtime boundaries.
"""

from .categories import SYSTEM_LISTS, SystemList
from .contacts import email_hash, normalize_email
from .eligibility import EligibilityDecision, EligibilityInput, check_eligibility
from .enqueue import delivery_envelope, fanout_envelope, import_envelope
from .subscriptions import (
    SubscriptionDecision,
    effective_subscription_status,
    ensure_system_lists,
)

__all__ = [
    "SYSTEM_LISTS",
    "EligibilityDecision",
    "EligibilityInput",
    "SubscriptionDecision",
    "SystemList",
    "check_eligibility",
    "ensure_system_lists",
    "effective_subscription_status",
    "email_hash",
    "delivery_envelope",
    "fanout_envelope",
    "import_envelope",
    "normalize_email",
]
