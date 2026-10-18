"""The single recipient eligibility rule for notification delivery."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .subscriptions import (
    ContactStatus,
    ListKind,
    SubscriptionStatus,
    effective_subscription_status,
)


class NotificationCategory(StrEnum):
    SECURITY = "security"
    SUBSCRIPTION = "subscription"
    TRADING_ACTIVITY = "trading_activity"
    STRATEGY_ALERTS = "strategy_alerts"
    PRODUCT = "product"
    MARKETING = "marketing"


class EligibilityResult(StrEnum):
    SEND = "send"
    UNSUBSCRIBED = "skipped_unsubscribed"
    SUPPRESSED = "skipped_suppressed"
    NO_RECIPIENT = "skipped_no_recipient"
    CONSENT_EXPIRED = "skipped_consent_expired"
    CONSENT_UNKNOWN = "skipped_consent_unknown"


@dataclass(frozen=True)
class EligibilityInput:
    """The non-sensitive facts needed to approve one attempted delivery."""

    category: NotificationCategory | str
    contact_status: ContactStatus | str
    is_suppressed: bool
    list_kind: ListKind | str | None = None
    stored_subscription_status: SubscriptionStatus | str | None = None
    is_user_linked: bool = False
    is_active_account_member: bool = False
    security_event_matches_contact: bool = False
    compliance_skip_reason: str | None = None


@dataclass(frozen=True)
class EligibilityDecision:
    """A stable worker result that maps directly to delivery status."""

    allowed: bool
    result: EligibilityResult


def check_eligibility(context: EligibilityInput) -> EligibilityDecision:
    """Apply the mandatory recipient rule in one deterministic order."""

    contact_status = ContactStatus(context.contact_status)
    category = NotificationCategory(context.category)

    if context.is_suppressed:
        return _deny(EligibilityResult.SUPPRESSED)

    # A pending double-opt-in is the one transactional message that may be
    # sent before a self-service re-subscription restores contact status.
    if (
        category == NotificationCategory.SUBSCRIPTION
        and context.stored_subscription_status == SubscriptionStatus.PENDING
    ):
        return _allow()

    if contact_status == ContactStatus.ERASED:
        return _deny(EligibilityResult.NO_RECIPIENT)
    if contact_status == ContactStatus.UNSUBSCRIBED_ALL:
        return _deny(EligibilityResult.UNSUBSCRIBED)

    if category == NotificationCategory.SECURITY:
        if context.is_user_linked and context.security_event_matches_contact:
            return _allow()
        return _deny(EligibilityResult.NO_RECIPIENT)

    if category == NotificationCategory.SUBSCRIPTION:
        return _deny(EligibilityResult.UNSUBSCRIBED)

    if context.list_kind is None:
        return _deny(EligibilityResult.UNSUBSCRIBED)

    effective_status = effective_subscription_status(
        list_kind=context.list_kind,
        contact_status=contact_status,
        stored_status=context.stored_subscription_status,
        is_active_account_member=context.is_active_account_member,
        is_user_linked=context.is_user_linked,
    )
    if effective_status != SubscriptionStatus.SUBSCRIBED:
        return _deny(EligibilityResult.UNSUBSCRIBED)

    if context.compliance_skip_reason == EligibilityResult.CONSENT_EXPIRED:
        return _deny(EligibilityResult.CONSENT_EXPIRED)
    if context.compliance_skip_reason == EligibilityResult.CONSENT_UNKNOWN:
        return _deny(EligibilityResult.CONSENT_UNKNOWN)
    return _allow()


def _allow() -> EligibilityDecision:
    return EligibilityDecision(allowed=True, result=EligibilityResult.SEND)


def _deny(result: EligibilityResult) -> EligibilityDecision:
    return EligibilityDecision(allowed=False, result=result)
