"""Subscription state transitions and effective-state calculations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .categories import SYSTEM_LISTS, SystemList
from .contacts import new_id


class ContactStatus(StrEnum):
    ACTIVE = "active"
    UNSUBSCRIBED_ALL = "unsubscribed_all"
    ERASED = "erased"


class SubscriptionStatus(StrEnum):
    PENDING = "pending"
    SUBSCRIBED = "subscribed"
    UNSUBSCRIBED = "unsubscribed"
    CLEANED = "cleaned"


class ListKind(StrEnum):
    SYSTEM = "system"
    CUSTOM = "custom"


class SubscribeActor(StrEnum):
    SIGNUP_FORM = "signup_form"
    PREFERENCE_CENTER = "preference_center"
    USER_SETTINGS = "user_settings"
    IMPORT = "import"
    API = "api"
    ADMIN = "admin"


@dataclass(frozen=True)
class SubscriptionDecision:
    """The side effects the persistence layer should apply for one upsert."""

    result: str
    subscription_status: SubscriptionStatus | None
    send_confirmation: bool = False
    restore_contact_on_confirmation: bool = False


@dataclass(frozen=True)
class SystemListSeed:
    """The values required to create a missing account-scoped system list."""

    key: str
    name: str
    description: str
    category: str


def system_list_seeds() -> tuple[SystemListSeed, ...]:
    """Return idempotent seed data for lazy account initialization."""

    return tuple(_seed(system_list) for system_list in SYSTEM_LISTS)


def ensure_system_lists(
    connection: Any,
    platform_account_id: str,
    *,
    id_factory: Callable[[], str] = new_id,
) -> dict[str, str]:
    """Create missing system lists in the caller's current transaction.

    The application database does not own the platform-account table, so this
    helper seeds the three lists when an account first reaches this boundary.
    It does not update existing list metadata or create external contacts.
    """

    if not platform_account_id:
        raise ValueError("A platform account ID is required.")

    seeds = system_list_seeds()
    keys = [seed.key for seed in seeds]
    with connection.cursor() as cursor:
        for seed in seeds:
            cursor.execute(
                """
                insert into subscription_lists (
                  id, platform_account_id, key, name, description, kind, category
                )
                values (%s, %s, %s, %s, %s, 'system', %s)
                on conflict (platform_account_id, key) do nothing
                """,
                (
                    id_factory(),
                    platform_account_id,
                    seed.key,
                    seed.name,
                    seed.description,
                    seed.category,
                ),
            )
        cursor.execute(
            """
            select id, key
            from subscription_lists
            where platform_account_id = %s
              and key = any(%s)
            """,
            (platform_account_id, keys),
        )
        rows = cursor.fetchall()

    list_ids = {str(key): str(list_id) for list_id, key in rows}
    missing = set(keys).difference(list_ids)
    if missing:
        raise RuntimeError("System-list initialization did not return every list.")
    return list_ids


def subscribe_decision(
    *,
    actor: SubscribeActor | str,
    existing_contact_status: ContactStatus | str | None,
    existing_subscription_status: SubscriptionStatus | str | None,
    require_confirmation: bool = True,
) -> SubscriptionDecision:
    """Apply the plan's re-subscription rules without touching persistence."""

    resolved_actor = SubscribeActor(actor)
    contact_status = _optional_contact_status(existing_contact_status)
    subscription_status = _optional_subscription_status(existing_subscription_status)

    self_service = resolved_actor in {
        SubscribeActor.SIGNUP_FORM,
        SubscribeActor.PREFERENCE_CENTER,
        SubscribeActor.USER_SETTINGS,
    }
    direct_user_setting = resolved_actor == SubscribeActor.USER_SETTINGS

    if subscription_status == SubscriptionStatus.CLEANED:
        return SubscriptionDecision("suppressed", None)
    if contact_status in {ContactStatus.UNSUBSCRIBED_ALL, ContactStatus.ERASED}:
        if not self_service:
            return SubscriptionDecision("previously_unsubscribed", None)
        decision = _self_service_decision(direct_user_setting)
        return SubscriptionDecision(
            result=decision.result,
            subscription_status=decision.subscription_status,
            send_confirmation=decision.send_confirmation,
            restore_contact_on_confirmation=True,
        )

    if subscription_status == SubscriptionStatus.SUBSCRIBED:
        return SubscriptionDecision("duplicate", None)
    if subscription_status == SubscriptionStatus.PENDING:
        if self_service and not direct_user_setting:
            return SubscriptionDecision("pending", None, send_confirmation=True)
        return SubscriptionDecision("duplicate", None)
    if subscription_status == SubscriptionStatus.UNSUBSCRIBED:
        if not self_service:
            return SubscriptionDecision("previously_unsubscribed", None)
        return _self_service_decision(direct_user_setting)

    if direct_user_setting:
        return SubscriptionDecision("subscribed", SubscriptionStatus.SUBSCRIBED)
    if self_service:
        return SubscriptionDecision(
            "pending",
            SubscriptionStatus.PENDING,
            send_confirmation=True,
        )
    if require_confirmation:
        return SubscriptionDecision(
            "pending",
            SubscriptionStatus.PENDING,
            send_confirmation=True,
        )
    return SubscriptionDecision("subscribed", SubscriptionStatus.SUBSCRIBED)


def effective_subscription_status(
    *,
    list_kind: ListKind | str,
    contact_status: ContactStatus | str,
    stored_status: SubscriptionStatus | str | None,
    is_active_account_member: bool,
    is_user_linked: bool,
) -> SubscriptionStatus | None:
    """Resolve explicit preferences before a system-list default-on fallback."""

    resolved_contact_status = ContactStatus(contact_status)
    if resolved_contact_status != ContactStatus.ACTIVE:
        return SubscriptionStatus.UNSUBSCRIBED
    if stored_status is not None:
        return SubscriptionStatus(stored_status)
    if (
        ListKind(list_kind) == ListKind.SYSTEM
        and is_user_linked
        and is_active_account_member
    ):
        return SubscriptionStatus.SUBSCRIBED
    return None


def _self_service_decision(direct_user_setting: bool) -> SubscriptionDecision:
    if direct_user_setting:
        return SubscriptionDecision("subscribed", SubscriptionStatus.SUBSCRIBED)
    return SubscriptionDecision(
        "pending",
        SubscriptionStatus.PENDING,
        send_confirmation=True,
    )


def _optional_contact_status(value: ContactStatus | str | None) -> ContactStatus | None:
    return ContactStatus(value) if value is not None else None


def _optional_subscription_status(
    value: SubscriptionStatus | str | None,
) -> SubscriptionStatus | None:
    return SubscriptionStatus(value) if value is not None else None


def _seed(system_list: SystemList) -> SystemListSeed:
    return SystemListSeed(
        key=system_list.key,
        name=system_list.name,
        description=system_list.description,
        category=system_list.category,
    )
