"""Public subscription state changes.

The worker delivers confirmation email.  This module owns the short database
transactions that create, confirm, and revoke subscriptions.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlparse

import httpx
import psycopg
import redis
from psycopg.rows import dict_row
from stakes_notifications.compliance import (
    ComplianceValueError,
    jurisdiction_for_country,
    normalize_country_code,
    normalize_region_code,
)
from stakes_notifications.contacts import email_hash, new_id, normalize_email
from stakes_notifications.events import SubscriptionEvent
from stakes_notifications.subscriptions import (
    SubscribeActor,
    ensure_system_lists,
    subscribe_decision,
)
from stakes_notifications.tokens import (
    TokenError,
    parse_token_secrets,
    sign_undo_token,
    verify_confirmation_token,
    verify_undo_token,
    verify_unsubscribe_token,
)
from stakes_runtime.database import PostgresConnectionPool

from app.account_context import AccountContext, require_current_account_context
from app.audit_events import record_audit_event
from app.config import settings
from app.schemas import (
    ContactDeliveryResponse,
    ContactDetailResponse,
    ContactSubscriptionResponse,
    PublicSubscriptionAcceptedResponse,
    PublicSubscriptionRequest,
    SubscriptionConfirmationResponse,
    SubscriptionContactResponse,
    SubscriptionListCreateRequest,
    SubscriptionListResponse,
    SubscriptionListUpdateRequest,
    SubscriptionPreferenceResponse,
    SubscriptionPreferencesResponse,
    SubscriptionPreferencesUpdateRequest,
    SubscriptionPreviewResponse,
    SubscriptionUnsubscribeResponse,
)


@dataclass(frozen=True)
class PublicSubscriptionList:
    id: str
    platform_account_id: str
    name: str
    description: str | None
    signup_allowed_origins: frozenset[str]


@dataclass(frozen=True)
class SubscriptionMutation:
    platform_account_id: str
    contact_id: str
    list_id: str
    list_name: str
    changed: bool
    event_created: bool = False


@dataclass(frozen=True)
class UnsubscribeTarget:
    platform_account_id: str
    contact_id: str
    list_id: str
    list_name: str
    list_description: str | None
    delivery_id: str
    sent_at: datetime | None
    broadcast_id: str | None
    subscription_status: str | None


@dataclass(frozen=True)
class AdminSubscriptionList:
    id: str
    platform_account_id: str
    key: str
    name: str
    description: str | None
    kind: str
    category: str
    public_signup: bool
    public_id: str | None
    signup_allowed_origins: tuple[str, ...]
    status: str


@dataclass(frozen=True)
class SubscriptionContact:
    id: str
    platform_account_id: str
    email: str | None
    first_name: str | None
    last_name: str | None
    attributes: dict[str, object]
    status: str
    source: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class SubscriptionContactDetail:
    contact: SubscriptionContact
    subscriptions: tuple[ContactSubscriptionResponse, ...]
    deliveries: tuple[ContactDeliveryResponse, ...]


class SubscriptionRepository(Protocol):
    def public_list(self, public_id: str) -> PublicSubscriptionList | None: ...

    def subscribe(
        self,
        subscription_list: PublicSubscriptionList,
        *,
        email: str,
        first_name: str | None,
        country_code: str | None,
        region_code: str | None,
        jurisdiction_source: str | None,
        consent_text_version: str,
        ip: str | None,
        user_agent: str | None,
        page_url: str | None,
    ) -> SubscriptionMutation: ...

    def confirm(self, contact_id: str, list_id: str) -> SubscriptionMutation | None: ...

    def unsubscribe_target(
        self,
        contact_id: str,
        list_id: str,
        delivery_id: str,
    ) -> UnsubscribeTarget | None: ...

    def unsubscribe(
        self,
        target: UnsubscribeTarget,
        *,
        source: str,
        ip: str | None,
        user_agent: str | None,
        suspected_automated: bool,
        seconds_since_send: int | None,
    ) -> SubscriptionMutation: ...

    def preferences(
        self,
        contact_id: str,
        list_id: str,
    ) -> SubscriptionPreferencesResponse | None: ...

    def update_preferences(
        self,
        contact_id: str,
        list_id: str,
        request: SubscriptionPreferencesUpdateRequest,
    ) -> SubscriptionPreferencesResponse | None: ...

    def resubscribe(
        self,
        contact_id: str,
        list_id: str,
    ) -> SubscriptionMutation | None: ...

    def record_unsubscribe_reason(
        self,
        contact_id: str,
        list_id: str,
        reason: str,
    ) -> bool: ...


class SubscriptionAdminRepository(Protocol):
    def lists(self, platform_account_id: str) -> list[AdminSubscriptionList]: ...

    def get_list(
        self, platform_account_id: str, list_id: str
    ) -> AdminSubscriptionList | None: ...

    def create_list(
        self,
        platform_account_id: str,
        request: SubscriptionListCreateRequest,
        *,
        signup_allowed_origins: list[str],
    ) -> AdminSubscriptionList | None: ...

    def update_list(
        self,
        platform_account_id: str,
        list_id: str,
        request: SubscriptionListUpdateRequest,
        *,
        signup_allowed_origins: list[str] | None,
    ) -> AdminSubscriptionList | None: ...

    def find_contacts_by_email(
        self, platform_account_id: str, email: str
    ) -> list[SubscriptionContact]: ...

    def contact_detail(
        self, platform_account_id: str, contact_id: str
    ) -> SubscriptionContactDetail | None: ...

    def erase_contact(self, platform_account_id: str, contact_id: str) -> bool: ...


class PostgresSubscriptionRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def public_list(self, public_id: str) -> PublicSubscriptionList | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, name, description,
                           signup_allowed_origins
                    from subscription_lists
                    where public_id = %s
                      and public_signup = true
                      and status = 'active'
                    """,
                    (public_id,),
                )
                row = cursor.fetchone()
        return _public_list_from_row(row)

    def subscribe(
        self,
        subscription_list: PublicSubscriptionList,
        *,
        email: str,
        first_name: str | None,
        country_code: str | None,
        region_code: str | None,
        jurisdiction_source: str | None,
        consent_text_version: str,
        ip: str | None,
        user_agent: str | None,
        page_url: str | None,
    ) -> SubscriptionMutation:
        digest = email_hash(email)
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    insert into contacts (
                      id, platform_account_id, email, email_normalized, email_hash,
                      first_name, attributes, status, source
                    )
                    values (%s, %s, %s, %s, %s, %s, '{}'::jsonb,
                            'active', 'signup_form')
                    on conflict (platform_account_id, email_hash) do update
                    set email = excluded.email,
                        email_normalized = excluded.email_normalized,
                        first_name = coalesce(excluded.first_name, contacts.first_name),
                        updated_at = now()
                    returning id, status
                    """,
                    (
                        new_id(),
                        subscription_list.platform_account_id,
                        email,
                        email,
                        digest,
                        first_name,
                    ),
                )
                contact = cursor.fetchone()
                if contact is None:
                    raise RuntimeError("SUBSCRIPTION_CONTACT_UPSERT_FAILED")
                contact_id = str(contact["id"])
                cursor.execute(
                    """
                    select status
                    from list_subscriptions
                    where list_id = %s and contact_id = %s
                    """,
                    (subscription_list.id, contact_id),
                )
                existing_subscription = cursor.fetchone()
                decision = subscribe_decision(
                    actor=SubscribeActor.SIGNUP_FORM,
                    existing_contact_status=str(contact["status"]),
                    existing_subscription_status=(
                        str(existing_subscription["status"])
                        if existing_subscription is not None
                        else None
                    ),
                )
                changed = decision.subscription_status is not None
                if decision.subscription_status is not None:
                    cursor.execute(
                        """
                        insert into list_subscriptions (
                          list_id, contact_id, platform_account_id, status, last_source
                        )
                        values (%s, %s, %s, %s, 'signup_form')
                        on conflict (list_id, contact_id) do update
                        set status = excluded.status,
                            last_source = 'signup_form',
                            updated_at = now()
                        """,
                        (
                            subscription_list.id,
                            contact_id,
                            subscription_list.platform_account_id,
                            decision.subscription_status.value,
                        ),
                    )
                    _insert_subscription_event(
                        cursor,
                        SubscriptionEvent(
                            platform_account_id=subscription_list.platform_account_id,
                            contact_id=contact_id,
                            list_id=subscription_list.id,
                            event="subscribed",
                            source="signup_form",
                            ip=ip,
                            user_agent=user_agent,
                            page_url=page_url,
                            consent_text_version=consent_text_version,
                            consent_text_sha256=_consent_version_hash(
                                consent_text_version
                            ),
                        ),
                    )
                self._upsert_signup_compliance(
                    cursor,
                    platform_account_id=subscription_list.platform_account_id,
                    contact_id=contact_id,
                    country_code=country_code,
                    region_code=region_code,
                    jurisdiction_source=jurisdiction_source,
                )
                if decision.send_confirmation:
                    self._enqueue_confirmation(
                        cursor,
                        platform_account_id=subscription_list.platform_account_id,
                        contact_id=contact_id,
                        list_id=subscription_list.id,
                        digest=digest,
                    )
        return SubscriptionMutation(
            platform_account_id=subscription_list.platform_account_id,
            contact_id=contact_id,
            list_id=subscription_list.id,
            list_name=subscription_list.name,
            changed=changed,
            event_created=changed,
        )

    def confirm(self, contact_id: str, list_id: str) -> SubscriptionMutation | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select contact.platform_account_id,
                           contact.status as contact_status,
                           subscription.status as subscription_status,
                           list.name as list_name
                    from contacts contact
                    join subscription_lists list on list.id = %s
                    left join list_subscriptions subscription
                      on subscription.list_id = list.id
                     and subscription.contact_id = contact.id
                    where contact.id = %s
                    for update of contact
                    """,
                    (list_id, contact_id),
                )
                row = cursor.fetchone()
                if row is None or row["subscription_status"] is None:
                    return None
                mutation = SubscriptionMutation(
                    platform_account_id=str(row["platform_account_id"]),
                    contact_id=contact_id,
                    list_id=list_id,
                    list_name=str(row["list_name"]),
                    changed=str(row["subscription_status"]) != "subscribed",
                )
                if not mutation.changed:
                    return mutation
                cursor.execute(
                    """
                    update list_subscriptions
                    set status = 'subscribed', last_source = 'signup_form',
                        subscribed_at = now(), confirmed_at = now(), updated_at = now()
                    where list_id = %s and contact_id = %s and status = 'pending'
                    """,
                    (list_id, contact_id),
                )
                if cursor.rowcount != 1:
                    return SubscriptionMutation(
                        **{**mutation.__dict__, "changed": False}
                    )
                cursor.execute(
                    """
                    update contacts
                    set status = 'active', updated_at = now()
                    where id = %s and status in ('unsubscribed_all', 'erased')
                    """,
                    (contact_id,),
                )
                cursor.execute(
                    """
                    update contact_compliance
                    set gdpr_lawful_basis = 'consent', casl_consent_type = 'express',
                        casl_implied_basis = null,
                        casl_implied_consent_started_at = null,
                        casl_implied_consent_expires_at = null,
                        updated_at = now()
                    where contact_id = %s
                    """,
                    (contact_id,),
                )
                _insert_subscription_event(
                    cursor,
                    SubscriptionEvent(
                        platform_account_id=mutation.platform_account_id,
                        contact_id=contact_id,
                        list_id=list_id,
                        event="confirmed",
                        source="signup_form",
                    ),
                )
        return SubscriptionMutation(
            **{**mutation.__dict__, "event_created": mutation.changed}
        )

    def unsubscribe_target(
        self,
        contact_id: str,
        list_id: str,
        delivery_id: str,
    ) -> UnsubscribeTarget | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select contact.id as contact_id, list.id as list_id,
                           contact.platform_account_id, list.name as list_name,
                           list.description as list_description,
                           delivery.id as delivery_id,
                           delivery.sent_at, notification.broadcast_id,
                           subscription.status as subscription_status
                    from contacts contact
                    join subscription_lists list on list.id = %s
                    join notifications notification
                      on notification.contact_id = contact.id
                     and notification.list_id = list.id
                    join notification_deliveries delivery
                      on delivery.notification_id = notification.id
                     and delivery.id = %s
                    left join list_subscriptions subscription
                      on subscription.list_id = list.id
                     and subscription.contact_id = contact.id
                    where contact.id = %s
                    """,
                    (list_id, delivery_id, contact_id),
                )
                row = cursor.fetchone()
        return _unsubscribe_target_from_row(row)

    def unsubscribe(
        self,
        target: UnsubscribeTarget,
        *,
        source: str,
        ip: str | None,
        user_agent: str | None,
        suspected_automated: bool,
        seconds_since_send: int | None,
    ) -> SubscriptionMutation:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into subscription_events (
                      platform_account_id, contact_id, list_id, event, source,
                      delivery_id, broadcast_id, seconds_since_send,
                      suspected_automated, ip, user_agent
                    )
                    values (%s, %s, %s, 'unsubscribed', %s, %s, %s, %s, %s, %s, %s)
                    on conflict do nothing
                    """,
                    (
                        target.platform_account_id,
                        target.contact_id,
                        target.list_id,
                        source,
                        target.delivery_id,
                        target.broadcast_id,
                        seconds_since_send,
                        suspected_automated,
                        ip,
                        user_agent,
                    ),
                )
                event_created = cursor.rowcount == 1
                if event_created:
                    cursor.execute(
                        """
                        insert into list_subscriptions (
                          list_id, contact_id, platform_account_id, status,
                          last_source, unsubscribed_at
                        )
                        values (%s, %s, %s, 'unsubscribed', %s, now())
                        on conflict (list_id, contact_id) do update
                        set status = 'unsubscribed', last_source = excluded.last_source,
                            unsubscribed_at = now(), updated_at = now()
                        """,
                        (
                            target.list_id,
                            target.contact_id,
                            target.platform_account_id,
                            source,
                        ),
                    )
        return SubscriptionMutation(
            platform_account_id=target.platform_account_id,
            contact_id=target.contact_id,
            list_id=target.list_id,
            list_name=target.list_name,
            changed=event_created,
            event_created=event_created,
        )

    def preferences(
        self,
        contact_id: str,
        list_id: str,
    ) -> SubscriptionPreferencesResponse | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select contact.platform_account_id, contact.email, contact.user_id,
                           contact.status
                    from contacts contact
                    join subscription_lists list on list.id = %s
                    where contact.id = %s
                    """,
                    (list_id, contact_id),
                )
                contact = cursor.fetchone()
                if contact is None or not isinstance(contact["email"], str):
                    return None
                cursor.execute(
                    """
                    select list.id, list.name, list.description,
                           case
                             when subscription.status is not null then
                               subscription.status = 'subscribed'
                             when list.kind = 'system'
                               and %s is not null
                               and %s = 'active' then true
                             else false
                           end as subscribed
                    from subscription_lists list
                    left join list_subscriptions subscription
                      on subscription.list_id = list.id
                     and subscription.contact_id = %s
                    where list.platform_account_id = %s
                      and list.status = 'active'
                      and (
                        list.public_signup = true
                        or subscription.contact_id is not null
                        or (list.kind = 'system' and %s is not null)
                      )
                    order by list.name, list.id
                    """,
                    (
                        contact["user_id"],
                        contact["status"],
                        contact_id,
                        contact["platform_account_id"],
                        contact["user_id"],
                    ),
                )
                rows = cursor.fetchall()
        return _preferences_from_rows(str(contact["email"]), rows)

    def update_preferences(
        self,
        contact_id: str,
        list_id: str,
        request: SubscriptionPreferencesUpdateRequest,
    ) -> SubscriptionPreferencesResponse | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select contact.platform_account_id, contact.user_id
                    from contacts contact
                    join subscription_lists list
                      on list.id = %s
                     and list.platform_account_id = contact.platform_account_id
                    where contact.id = %s
                    for update
                    """,
                    (list_id, contact_id),
                )
                contact = cursor.fetchone()
                if contact is None:
                    return None
                platform_account_id = str(contact["platform_account_id"])
                for change in request.changes:
                    cursor.execute(
                        """
                        select id from subscription_lists
                        where id = %s and platform_account_id = %s and status = 'active'
                          and (
                            public_signup = true
                            or (kind = 'system' and %s is not null)
                          )
                        """,
                        (change.list_id, platform_account_id, contact["user_id"]),
                    )
                    if cursor.fetchone() is None:
                        continue
                    status = "subscribed" if change.subscribed else "unsubscribed"
                    source = "preference_center"
                    cursor.execute(
                        """
                        insert into list_subscriptions (
                          list_id, contact_id, platform_account_id, status, last_source,
                          subscribed_at, confirmed_at, unsubscribed_at
                        )
                        values (%s, %s, %s, %s, %s,
                                case when %s = 'subscribed' then now() else null end,
                                case when %s = 'subscribed' then now() else null end,
                                case when %s = 'unsubscribed' then now() else null end)
                        on conflict (list_id, contact_id) do update
                        set status = excluded.status,
                            last_source = excluded.last_source,
                            subscribed_at = case when excluded.status = 'subscribed'
                              then now() else list_subscriptions.subscribed_at end,
                            confirmed_at = case when excluded.status = 'subscribed'
                              then now() else list_subscriptions.confirmed_at end,
                            unsubscribed_at = case when excluded.status = 'unsubscribed'
                              then now() else list_subscriptions.unsubscribed_at end,
                            updated_at = now()
                        """,
                        (
                            change.list_id,
                            contact_id,
                            platform_account_id,
                            status,
                            source,
                            status,
                            status,
                            status,
                        ),
                    )
                    _insert_subscription_event(
                        cursor,
                        SubscriptionEvent(
                            platform_account_id=platform_account_id,
                            contact_id=contact_id,
                            list_id=change.list_id,
                            event=(
                                "resubscribed" if change.subscribed else "unsubscribed"
                            ),
                            source=source,
                        ),
                    )
                if request.unsubscribe_all:
                    cursor.execute(
                        """
                        update contacts
                        set status = 'unsubscribed_all', updated_at = now()
                        where id = %s
                        """,
                        (contact_id,),
                    )
                    cursor.execute(
                        """
                        update list_subscriptions
                        set status = 'unsubscribed', last_source = 'preference_center',
                            unsubscribed_at = now(), updated_at = now()
                        where contact_id = %s and platform_account_id = %s
                        """,
                        (contact_id, platform_account_id),
                    )
                    _insert_subscription_event(
                        cursor,
                        SubscriptionEvent(
                            platform_account_id=platform_account_id,
                            contact_id=contact_id,
                            event="unsubscribed_all",
                            source="preference_center",
                        ),
                    )
                elif any(change.subscribed for change in request.changes):
                    cursor.execute(
                        """
                        update contacts set status = 'active', updated_at = now()
                        where id = %s and status = 'unsubscribed_all'
                        """,
                        (contact_id,),
                    )
        return self.preferences(contact_id, list_id)

    def resubscribe(self, contact_id: str, list_id: str) -> SubscriptionMutation | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select contact.platform_account_id, list.name
                    from contacts contact join subscription_lists list on list.id = %s
                    where contact.id = %s
                    for update of contact
                    """,
                    (list_id, contact_id),
                )
                row = cursor.fetchone()
                if row is None:
                    return None
                cursor.execute(
                    """
                    update list_subscriptions
                    set status = 'subscribed',
                        last_source = 'undo',
                        subscribed_at = now(),
                        confirmed_at = now(), updated_at = now()
                    where list_id = %s and contact_id = %s
                      and status = 'unsubscribed'
                    """,
                    (list_id, contact_id),
                )
                changed = cursor.rowcount == 1
                if changed:
                    cursor.execute(
                        """
                        update contacts set status = 'active', updated_at = now()
                        where id = %s and status = 'unsubscribed_all'
                        """,
                        (contact_id,),
                    )
                    _insert_subscription_event(
                        cursor,
                        SubscriptionEvent(
                            platform_account_id=str(row["platform_account_id"]),
                            contact_id=contact_id,
                            list_id=list_id,
                            event="resubscribed",
                            source="undo",
                        ),
                    )
        return SubscriptionMutation(
            platform_account_id=str(row["platform_account_id"]),
            contact_id=contact_id,
            list_id=list_id,
            list_name=str(row["name"]),
            changed=changed,
            event_created=changed,
        )

    def record_unsubscribe_reason(
        self,
        contact_id: str,
        list_id: str,
        reason: str,
    ) -> bool:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update subscription_events
                    set reason = %s
                    where id = (
                      select id from subscription_events
                      where contact_id = %s and list_id = %s and event = 'unsubscribed'
                      order by occurred_at desc, id desc
                      limit 1
                    )
                    """,
                    (reason, contact_id, list_id),
                )
                return cursor.rowcount == 1

    def lists(self, platform_account_id: str) -> list[AdminSubscriptionList]:
        with self._connect() as connection:
            ensure_system_lists(connection, platform_account_id)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, key, name, description, kind,
                           category, public_signup, public_id, signup_allowed_origins,
                           status
                    from subscription_lists
                    where platform_account_id = %s
                    order by name, id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [_admin_list_from_row(row) for row in rows]

    def get_list(
        self, platform_account_id: str, list_id: str
    ) -> AdminSubscriptionList | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, key, name, description, kind,
                           category, public_signup, public_id, signup_allowed_origins,
                           status
                    from subscription_lists
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, list_id),
                )
                row = cursor.fetchone()
        return _admin_list_from_row(row) if row is not None else None

    def create_list(
        self,
        platform_account_id: str,
        request: SubscriptionListCreateRequest,
        *,
        signup_allowed_origins: list[str],
    ) -> AdminSubscriptionList | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    insert into subscription_lists (
                      id, platform_account_id, key, name, description, kind,
                      category, public_signup, public_id, signup_allowed_origins
                    )
                    values (%s, %s, %s, %s, %s, 'custom', %s, %s, %s, %s)
                    on conflict (platform_account_id, key) do nothing
                    returning id, platform_account_id, key, name, description, kind,
                      category, public_signup, public_id, signup_allowed_origins,
                      status
                    """,
                    (
                        new_id(),
                        platform_account_id,
                        request.key,
                        request.name,
                        request.description,
                        request.category,
                        request.public_signup,
                        new_id() if request.public_signup else None,
                        signup_allowed_origins,
                    ),
                )
                row = cursor.fetchone()
        return _admin_list_from_row(row) if row is not None else None

    def update_list(
        self,
        platform_account_id: str,
        list_id: str,
        request: SubscriptionListUpdateRequest,
        *,
        signup_allowed_origins: list[str] | None,
    ) -> AdminSubscriptionList | None:
        fields = request.model_fields_set
        if not fields:
            return self.get_list(platform_account_id, list_id)

        assignments: list[str] = []
        values: list[object] = []
        if "name" in fields:
            assignments.append("name = %s")
            values.append(request.name)
        if "description" in fields:
            assignments.append("description = %s")
            values.append(request.description)
        if "category" in fields:
            assignments.append("category = %s")
            values.append(request.category)
        if "public_signup" in fields:
            assignments.append("public_signup = %s")
            values.append(request.public_signup)
            if request.public_signup:
                assignments.append("public_id = coalesce(public_id, %s)")
                values.append(new_id())
        if "signup_allowed_origins" in fields:
            assignments.append("signup_allowed_origins = %s")
            values.append(signup_allowed_origins)
        if "status" in fields:
            assignments.append("status = %s")
            values.append(request.status)
        assignments.append("updated_at = now()")
        values.extend((platform_account_id, list_id))

        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    update subscription_lists
                    set {", ".join(assignments)}
                    where platform_account_id = %s and id = %s and kind = 'custom'
                    returning id, platform_account_id, key, name, description, kind,
                      category, public_signup, public_id, signup_allowed_origins,
                      status
                    """,
                    values,
                )
                row = cursor.fetchone()
        return _admin_list_from_row(row) if row is not None else None

    def find_contacts_by_email(
        self, platform_account_id: str, email: str
    ) -> list[SubscriptionContact]:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, email, first_name, last_name,
                           attributes, status, source, created_at, updated_at
                    from contacts
                    where platform_account_id = %s and email_normalized = %s
                    order by created_at desc, id desc
                    """,
                    (platform_account_id, email),
                )
                rows = cursor.fetchall()
        return [_contact_from_row(row) for row in rows]

    def contact_detail(
        self, platform_account_id: str, contact_id: str
    ) -> SubscriptionContactDetail | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, email, first_name, last_name,
                           attributes, status, source, created_at, updated_at
                    from contacts
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, contact_id),
                )
                contact_row = cursor.fetchone()
                if contact_row is None:
                    return None
                cursor.execute(
                    """
                    select list.id as list_id, list.key, list.name, list.kind,
                           subscription.status, subscription.last_source,
                           subscription.subscribed_at, subscription.confirmed_at,
                           subscription.unsubscribed_at, subscription.updated_at
                    from list_subscriptions subscription
                    join subscription_lists list on list.id = subscription.list_id
                    where subscription.platform_account_id = %s
                      and subscription.contact_id = %s
                    order by list.name, list.id
                    """,
                    (platform_account_id, contact_id),
                )
                subscription_rows = cursor.fetchall()
                cursor.execute(
                    """
                    select delivery.id as delivery_id, notification.notification_type,
                           notification.list_id, list.name as list_name,
                           delivery.channel, delivery.status, delivery.sent_at,
                           delivery.created_at
                    from notifications notification
                    join notification_deliveries delivery
                      on delivery.notification_id = notification.id
                    left join subscription_lists list on list.id = notification.list_id
                    where notification.platform_account_id = %s
                      and notification.contact_id = %s
                    order by delivery.created_at desc, delivery.id desc
                    limit 100
                    """,
                    (platform_account_id, contact_id),
                )
                delivery_rows = cursor.fetchall()
        return SubscriptionContactDetail(
            contact=_contact_from_row(contact_row),
            subscriptions=tuple(
                _contact_subscription_from_row(row) for row in subscription_rows
            ),
            deliveries=tuple(_contact_delivery_from_row(row) for row in delivery_rows),
        )

    def erase_contact(self, platform_account_id: str, contact_id: str) -> bool:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id
                    from contacts
                    where platform_account_id = %s and id = %s
                    for update
                    """,
                    (platform_account_id, contact_id),
                )
                if cursor.fetchone() is None:
                    return False
                cursor.execute(
                    """
                    update contacts
                    set email = null, email_normalized = null, first_name = null,
                        last_name = null, attributes = '{}'::jsonb, user_id = null,
                        status = 'erased', updated_at = now()
                    where id = %s
                    """,
                    (contact_id,),
                )
                cursor.execute(
                    "delete from contact_compliance where contact_id = %s",
                    (contact_id,),
                )
                cursor.execute(
                    """
                    update list_subscriptions
                    set status = 'unsubscribed', last_source = 'admin',
                        unsubscribed_at = now(), updated_at = now()
                    where platform_account_id = %s and contact_id = %s
                    """,
                    (platform_account_id, contact_id),
                )
                cursor.execute(
                    """
                    update subscription_events
                    set ip = null, user_agent = null, page_url = null,
                        consent_text_version = null, consent_text_sha256 = null,
                        consent_basis = null, consent_description = null
                    where platform_account_id = %s and contact_id = %s
                    """,
                    (platform_account_id, contact_id),
                )
                _insert_subscription_event(
                    cursor,
                    SubscriptionEvent(
                        platform_account_id=platform_account_id,
                        contact_id=contact_id,
                        event="erased",
                        source="admin",
                    ),
                )
        return True

    def _upsert_signup_compliance(
        self,
        cursor: object,
        *,
        platform_account_id: str,
        contact_id: str,
        country_code: str | None,
        region_code: str | None,
        jurisdiction_source: str | None,
    ) -> None:
        if country_code is None and region_code is None:
            return
        cursor.execute(
            """
            insert into contact_compliance (
              contact_id, platform_account_id, country_code, region_code,
              jurisdiction, jurisdiction_source, gdpr_lawful_basis,
              casl_consent_type
            )
            values (%s, %s, %s, %s, %s, %s, 'consent', 'unknown')
            on conflict (contact_id) do update
            set country_code = excluded.country_code,
                region_code = excluded.region_code,
                jurisdiction = excluded.jurisdiction,
                jurisdiction_source = excluded.jurisdiction_source,
                updated_at = now()
            """,
            (
                contact_id,
                platform_account_id,
                country_code,
                region_code,
                jurisdiction_for_country(country_code),
                jurisdiction_source,
            ),
        )

    def _enqueue_confirmation(
        self,
        cursor: object,
        *,
        platform_account_id: str,
        contact_id: str,
        list_id: str,
        digest: str,
    ) -> None:
        notification_id = new_id()
        cursor.execute(
            """
            insert into notifications (
              id, platform_account_id, contact_id, list_id, category,
              notification_type, template_key, dedupe_key
            )
            values (%s, %s, %s, %s, 'subscription', 'subscription.confirm',
                    'subscription_confirm', %s)
            """,
            (
                notification_id,
                platform_account_id,
                contact_id,
                list_id,
                f"signup-confirm:{contact_id}:{list_id}:{new_id()}",
            ),
        )
        cursor.execute(
            """
            insert into notification_deliveries (
              id, notification_id, platform_account_id, channel, address_hash
            )
            values (%s, %s, %s, 'email', %s)
            """,
            (new_id(), notification_id, platform_account_id, digest),
        )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_postgres_repository: PostgresSubscriptionRepository | None = None


def subscribe_from_public_form(
    request: PublicSubscriptionRequest,
    *,
    ip: str | None,
    user_agent: str | None,
    origin: str | None,
    country_from_ip: str | None,
    repository: SubscriptionRepository | None = None,
    rate_limiter: PublicSubscriptionRateLimiter | None = None,
) -> PublicSubscriptionAcceptedResponse:
    limiter = rate_limiter or PublicSubscriptionRateLimiter()
    if not limiter.allow_ip(ip):
        raise _too_many_requests("SUBSCRIPTION_IP_RATE_LIMITED")
    _verify_turnstile(request.turnstile_token, ip)
    subscription_list = (repository or default_subscription_repository()).public_list(
        request.public_id
    )
    if subscription_list is None:
        return _accepted()
    if origin and origin not in subscription_list.signup_allowed_origins:
        raise _forbidden("SUBSCRIPTION_ORIGIN_NOT_ALLOWED")
    try:
        email = normalize_email(str(request.email))
        country_code, region_code, source = _signup_location(
            request.country_code,
            request.region_code,
            country_from_ip,
        )
    except (ComplianceValueError, ValueError) as exc:
        raise _unprocessable("SUBSCRIPTION_COMPLIANCE_INVALID") from exc
    if not limiter.allow_email(email):
        raise _too_many_requests("SUBSCRIPTION_EMAIL_RATE_LIMITED")
    (repository or default_subscription_repository()).subscribe(
        subscription_list,
        email=email,
        first_name=request.first_name,
        country_code=country_code,
        region_code=region_code,
        jurisdiction_source=source,
        consent_text_version=request.consent_text_version,
        ip=ip,
        user_agent=user_agent,
        page_url=origin,
    )
    return _accepted()


def confirm_public_subscription(
    token: str,
    *,
    repository: SubscriptionRepository | None = None,
) -> SubscriptionConfirmationResponse:
    claims = _confirmation_claims(token)
    mutation = (repository or default_subscription_repository()).confirm(
        str(claims["ct"]), str(claims["l"])
    )
    if mutation is None:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID")
    if mutation.changed:
        record_audit_event(
            platform_account_id=mutation.platform_account_id,
            action="subscription.confirmed",
            object_type="subscription",
            object_id=f"{mutation.list_id}:{mutation.contact_id}",
            actor_id="public-subscription",
            reason_codes=["SUBSCRIPTION_CONFIRMATION_TOKEN"],
        )
    return SubscriptionConfirmationResponse(
        status="confirmed" if mutation.changed else "already_confirmed",
        list_name=mutation.list_name,
    )


def preview_public_unsubscribe(
    token: str,
    *,
    repository: SubscriptionRepository | None = None,
) -> SubscriptionPreviewResponse:
    target = _unsubscribe_target(token, repository=repository)
    return SubscriptionPreviewResponse(
        list_name=target.list_name,
        list_description=target.list_description,
        currently_subscribed=target.subscription_status == "subscribed",
    )


def unsubscribe_public_subscription(
    token: str,
    *,
    source: str,
    ip: str | None,
    user_agent: str | None,
    repository: SubscriptionRepository | None = None,
) -> SubscriptionUnsubscribeResponse:
    target = _unsubscribe_target(token, repository=repository)
    seconds_since_send = _seconds_since(target.sent_at)
    mutation = (repository or default_subscription_repository()).unsubscribe(
        target,
        source=source,
        ip=ip,
        user_agent=user_agent,
        seconds_since_send=seconds_since_send,
        suspected_automated=_suspected_automated(seconds_since_send, user_agent),
    )
    if mutation.event_created:
        record_audit_event(
            platform_account_id=mutation.platform_account_id,
            action="subscription.unsubscribed",
            object_type="subscription",
            object_id=f"{mutation.list_id}:{mutation.contact_id}",
            actor_id="public-subscription",
            reason_codes=["SUBSCRIPTION_UNSUBSCRIBE_TOKEN"],
        )
    return SubscriptionUnsubscribeResponse(
        list_name=target.list_name,
        undo_token=sign_undo_token(
            contact_id=target.contact_id,
            list_id=target.list_id,
            secrets=_token_secrets(),
            window=timedelta(days=settings.notifications.undo_window_days),
        ),
    )


def public_subscription_preferences(
    token: str,
    *,
    repository: SubscriptionRepository | None = None,
) -> SubscriptionPreferencesResponse:
    claims = _unsubscribe_claims(token)
    response = (repository or default_subscription_repository()).preferences(
        str(claims["ct"]), str(claims["l"])
    )
    if response is None:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID")
    return response


def update_public_subscription_preferences(
    token: str,
    request: SubscriptionPreferencesUpdateRequest,
    *,
    repository: SubscriptionRepository | None = None,
) -> SubscriptionPreferencesResponse:
    claims = _unsubscribe_claims(token)
    response = (repository or default_subscription_repository()).update_preferences(
        str(claims["ct"]), str(claims["l"]), request
    )
    if response is None:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID")
    return response


def resubscribe_public_subscription(
    token: str,
    *,
    repository: SubscriptionRepository | None = None,
) -> SubscriptionConfirmationResponse:
    claims = _undo_claims(token)
    mutation = (repository or default_subscription_repository()).resubscribe(
        str(claims["ct"]), str(claims["l"])
    )
    if mutation is None:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID")
    if mutation.changed:
        record_audit_event(
            platform_account_id=mutation.platform_account_id,
            action="subscription.resubscribed",
            object_type="subscription",
            object_id=f"{mutation.list_id}:{mutation.contact_id}",
            actor_id="public-subscription",
            reason_codes=["SUBSCRIPTION_UNDO_TOKEN"],
        )
    return SubscriptionConfirmationResponse(
        status="confirmed" if mutation.changed else "already_confirmed",
        list_name=mutation.list_name,
    )


def record_public_unsubscribe_reason(
    token: str,
    reason: str,
    *,
    repository: SubscriptionRepository | None = None,
) -> None:
    claims = _unsubscribe_claims(token)
    if not (repository or default_subscription_repository()).record_unsubscribe_reason(
        str(claims["ct"]), str(claims["l"]), reason
    ):
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID")


def list_account_subscription_lists(
    platform_account_id: str,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> list[SubscriptionListResponse]:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    lists = (repository or default_subscription_repository()).lists(
        platform_account_id
    )
    return [
        _subscription_list_response(subscription_list)
        for subscription_list in lists
    ]


def get_account_subscription_list(
    platform_account_id: str,
    list_id: str,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> SubscriptionListResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    subscription_list = (repository or default_subscription_repository()).get_list(
        platform_account_id, list_id
    )
    if subscription_list is None:
        raise _not_found("SUBSCRIPTION_LIST_NOT_FOUND")
    return _subscription_list_response(subscription_list)


def create_account_subscription_list(
    platform_account_id: str,
    request: SubscriptionListCreateRequest,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> SubscriptionListResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    subscription_list = (repository or default_subscription_repository()).create_list(
        platform_account_id,
        request,
        signup_allowed_origins=_normalize_signup_origins(request.signup_allowed_origins),
    )
    if subscription_list is None:
        raise _conflict("SUBSCRIPTION_LIST_KEY_EXISTS")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=context.actor.user_id,
        action="subscription_list.created",
        object_type="subscription_list",
        object_id=subscription_list.id,
        reason_codes=["SUBSCRIPTION_LIST_CREATED"],
    )
    return _subscription_list_response(subscription_list)


def update_account_subscription_list(
    platform_account_id: str,
    list_id: str,
    request: SubscriptionListUpdateRequest,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> SubscriptionListResponse:
    if not request.model_fields_set:
        raise _unprocessable("SUBSCRIPTION_LIST_UPDATE_EMPTY")
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    signup_allowed_origins = (
        _normalize_signup_origins(request.signup_allowed_origins or [])
        if "signup_allowed_origins" in request.model_fields_set
        else None
    )
    subscription_list = (repository or default_subscription_repository()).update_list(
        platform_account_id,
        list_id,
        request,
        signup_allowed_origins=signup_allowed_origins,
    )
    if subscription_list is None:
        raise _not_found("SUBSCRIPTION_LIST_NOT_FOUND")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=context.actor.user_id,
        action="subscription_list.updated",
        object_type="subscription_list",
        object_id=subscription_list.id,
        reason_codes=["SUBSCRIPTION_LIST_UPDATED"],
    )
    return _subscription_list_response(subscription_list)


def find_account_contacts_by_email(
    platform_account_id: str,
    email: str,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> list[SubscriptionContactResponse]:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    try:
        normalized_email = normalize_email(email)
    except ValueError as exc:
        raise _unprocessable("CONTACT_EMAIL_INVALID") from exc
    contacts = (repository or default_subscription_repository()).find_contacts_by_email(
        platform_account_id, normalized_email
    )
    return [_subscription_contact_response(contact) for contact in contacts]


def get_account_contact(
    platform_account_id: str,
    contact_id: str,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> ContactDetailResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    detail = (repository or default_subscription_repository()).contact_detail(
        platform_account_id, contact_id
    )
    if detail is None:
        raise _not_found("CONTACT_NOT_FOUND")
    contact = _subscription_contact_response(detail.contact)
    return ContactDetailResponse(
        **contact.model_dump(),
        subscriptions=list(detail.subscriptions),
        deliveries=list(detail.deliveries),
    )


def erase_account_contact(
    platform_account_id: str,
    contact_id: str,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> None:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    erased = (repository or default_subscription_repository()).erase_contact(
        platform_account_id, contact_id
    )
    if not erased:
        raise _not_found("CONTACT_NOT_FOUND")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=context.actor.user_id,
        action="contact.erased",
        object_type="contact",
        object_id=contact_id,
        reason_codes=["CONTACT_ERASURE_REQUESTED"],
    )


def default_subscription_repository() -> PostgresSubscriptionRepository:
    global _postgres_repository
    if _postgres_repository is None:
        from app.database import database_pool

        _postgres_repository = PostgresSubscriptionRepository(
            settings.database_url,
            pool=database_pool,
        )
    return _postgres_repository


class PublicSubscriptionRateLimiter:
    def __init__(self, *, client: object | None = None) -> None:
        self.client = client or redis.Redis.from_url(
            settings.redis_url,
            decode_responses=True,
        )

    def allow_ip(self, ip: str | None) -> bool:
        key_part = hashlib.sha256((ip or "unknown").encode()).hexdigest()
        return self._allow(f"stakes:subscription:ip:{key_part}", limit=10, ttl=60)

    def allow_email(self, email: str) -> bool:
        return self._allow(
            f"stakes:subscription:email:{email_hash(email)}",
            limit=3,
            ttl=86_400,
        )

    def _allow(self, key: str, *, limit: int, ttl: int) -> bool:
        try:
            count = int(self.client.incr(key))
            if count == 1:
                self.client.expire(key, ttl)
        except redis.RedisError as exc:
            raise _service_unavailable("SUBSCRIPTION_RATE_LIMIT_UNAVAILABLE") from exc
        return count <= limit


def _verify_turnstile(token: str, ip: str | None) -> None:
    secret = settings.notifications.turnstile_secret_key
    if not secret:
        raise _service_unavailable("TURNSTILE_NOT_CONFIGURED")
    try:
        response = httpx.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": secret, "response": token, "remoteip": ip or ""},
            timeout=5,
        )
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise _service_unavailable("TURNSTILE_UNAVAILABLE") from exc
    valid = (
        response.status_code == 200
        and isinstance(payload, Mapping)
        and bool(payload.get("success"))
    )
    if not valid:
        raise _forbidden("TURNSTILE_VERIFICATION_FAILED")


def _signup_location(
    country_code: str | None,
    region_code: str | None,
    country_from_ip: str | None,
) -> tuple[str | None, str | None, str | None]:
    declared_country = normalize_country_code(country_code)
    if declared_country is not None:
        return (
            declared_country,
            normalize_region_code(region_code, country_code=declared_country),
            "declared",
        )
    inferred_country = normalize_country_code(country_from_ip)
    return (
        inferred_country,
        normalize_region_code(region_code, country_code=inferred_country),
        "ip_geo" if inferred_country is not None else None,
    )


def _unsubscribe_target(
    token: str,
    *,
    repository: SubscriptionRepository | None,
) -> UnsubscribeTarget:
    claims = _unsubscribe_claims(token)
    target = (repository or default_subscription_repository()).unsubscribe_target(
        str(claims["ct"]), str(claims["l"]), str(claims["d"])
    )
    if target is None:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID")
    if str(claims["ch"]) != "email":
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID")
    return target


def _token_secrets() -> dict[str, str]:
    try:
        return parse_token_secrets(settings.notifications.unsubscribe_secrets)
    except TokenError as exc:
        raise _service_unavailable("SUBSCRIPTION_TOKEN_SECRET_UNAVAILABLE") from exc


def _confirmation_claims(token: str) -> dict[str, object]:
    try:
        return verify_confirmation_token(token, _token_secrets())
    except TokenError as exc:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID") from exc


def _unsubscribe_claims(token: str) -> dict[str, object]:
    try:
        return verify_unsubscribe_token(token, _token_secrets())
    except TokenError as exc:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID") from exc


def _undo_claims(token: str) -> dict[str, object]:
    try:
        return verify_undo_token(token, _token_secrets())
    except TokenError as exc:
        raise _bad_request("SUBSCRIPTION_TOKEN_INVALID") from exc


def _seconds_since(value: datetime | None) -> int | None:
    if value is None:
        return None
    current = datetime.now(UTC)
    sent_at = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return max(0, int((current - sent_at.astimezone(UTC)).total_seconds()))


def _suspected_automated(
    seconds_since_send: int | None,
    user_agent: str | None,
) -> bool:
    if (
        seconds_since_send is not None
        and seconds_since_send <= settings.notifications.suspected_automated_seconds
    ):
        return True
    agent = (user_agent or "").lower()
    return any(
        marker in agent
        for marker in (
            "barracuda",
            "googleimageproxy",
            "microsoft office",
            "proofpoint",
            "safelinks",
            "urlscan",
        )
    )


def _insert_subscription_event(cursor: object, event: SubscriptionEvent) -> None:
    values = event.database_values()
    cursor.execute(
        """
        insert into subscription_events (
          platform_account_id, contact_id, list_id, event, source, delivery_id,
          broadcast_id, seconds_since_send, suspected_automated, reason, ip,
          user_agent, page_url, consent_text_version, consent_text_sha256,
          consent_basis, consent_description, import_id, occurred_at
        ) values (
          %(platform_account_id)s, %(contact_id)s, %(list_id)s, %(event)s,
          %(source)s, %(delivery_id)s, %(broadcast_id)s, %(seconds_since_send)s,
          %(suspected_automated)s, %(reason)s, %(ip)s, %(user_agent)s,
          %(page_url)s, %(consent_text_version)s, %(consent_text_sha256)s,
          %(consent_basis)s, %(consent_description)s, %(import_id)s,
          %(occurred_at)s
        )
        """,
        values,
    )


def _admin_list_from_row(row: Mapping[str, object]) -> AdminSubscriptionList:
    origins = row.get("signup_allowed_origins")
    return AdminSubscriptionList(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        key=str(row["key"]),
        name=str(row["name"]),
        description=str(row["description"]) if row.get("description") else None,
        kind=str(row["kind"]),
        category=str(row["category"]),
        public_signup=bool(row["public_signup"]),
        public_id=str(row["public_id"]) if row.get("public_id") else None,
        signup_allowed_origins=tuple(
            value for value in origins if isinstance(value, str)
        )
        if isinstance(origins, list | tuple)
        else (),
        status=str(row["status"]),
    )


def _contact_from_row(row: Mapping[str, object]) -> SubscriptionContact:
    attributes = row.get("attributes")
    created_at = row.get("created_at")
    updated_at = row.get("updated_at")
    if not isinstance(created_at, datetime) or not isinstance(updated_at, datetime):
        raise RuntimeError("CONTACT_TIMESTAMP_INVALID")
    return SubscriptionContact(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        email=str(row["email"]) if row.get("email") else None,
        first_name=str(row["first_name"]) if row.get("first_name") else None,
        last_name=str(row["last_name"]) if row.get("last_name") else None,
        attributes=dict(attributes) if isinstance(attributes, Mapping) else {},
        status=str(row["status"]),
        source=str(row["source"]),
        created_at=created_at,
        updated_at=updated_at,
    )


def _contact_subscription_from_row(
    row: Mapping[str, object],
) -> ContactSubscriptionResponse:
    updated_at = row.get("updated_at")
    if not isinstance(updated_at, datetime):
        raise RuntimeError("SUBSCRIPTION_TIMESTAMP_INVALID")
    return ContactSubscriptionResponse(
        list_id=str(row["list_id"]),
        key=str(row["key"]),
        name=str(row["name"]),
        kind=str(row["kind"]),
        status=str(row["status"]),
        last_source=str(row["last_source"]),
        subscribed_at=_datetime_or_none(row.get("subscribed_at")),
        confirmed_at=_datetime_or_none(row.get("confirmed_at")),
        unsubscribed_at=_datetime_or_none(row.get("unsubscribed_at")),
        updated_at=updated_at,
    )


def _contact_delivery_from_row(row: Mapping[str, object]) -> ContactDeliveryResponse:
    created_at = row.get("created_at")
    if not isinstance(created_at, datetime):
        raise RuntimeError("DELIVERY_TIMESTAMP_INVALID")
    return ContactDeliveryResponse(
        delivery_id=str(row["delivery_id"]),
        notification_type=str(row["notification_type"]),
        list_id=str(row["list_id"]) if row.get("list_id") else None,
        list_name=str(row["list_name"]) if row.get("list_name") else None,
        channel=str(row["channel"]),
        status=str(row["status"]),
        sent_at=_datetime_or_none(row.get("sent_at")),
        created_at=created_at,
    )


def _subscription_list_response(
    subscription_list: AdminSubscriptionList,
) -> SubscriptionListResponse:
    return SubscriptionListResponse(
        list_id=subscription_list.id,
        platform_account_id=subscription_list.platform_account_id,
        key=subscription_list.key,
        name=subscription_list.name,
        description=subscription_list.description,
        kind=subscription_list.kind,
        category=subscription_list.category,
        public_signup=subscription_list.public_signup,
        public_id=subscription_list.public_id,
        signup_allowed_origins=list(subscription_list.signup_allowed_origins),
        status=subscription_list.status,
    )


def _subscription_contact_response(
    contact: SubscriptionContact,
) -> SubscriptionContactResponse:
    return SubscriptionContactResponse(
        contact_id=contact.id,
        platform_account_id=contact.platform_account_id,
        email=contact.email,
        first_name=contact.first_name,
        last_name=contact.last_name,
        attributes=contact.attributes,
        status=contact.status,
        source=contact.source,
        created_at=contact.created_at,
        updated_at=contact.updated_at,
    )


def _normalize_signup_origins(values: list[str]) -> list[str]:
    origins: dict[str, None] = {}
    for value in values:
        candidate = value.strip()
        try:
            parsed = urlparse(candidate)
            port = parsed.port
        except ValueError as exc:
            raise _unprocessable("SUBSCRIPTION_ORIGIN_INVALID") from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            raise _unprocessable("SUBSCRIPTION_ORIGIN_INVALID")
        hostname = parsed.hostname.lower()
        if ":" in hostname:
            hostname = f"[{hostname}]"
        default_port = 80 if parsed.scheme == "http" else 443
        suffix = f":{port}" if port is not None and port != default_port else ""
        origins[f"{parsed.scheme.lower()}://{hostname}{suffix}"] = None
    return list(origins)


def _datetime_or_none(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _public_list_from_row(
    row: Mapping[str, object] | None,
) -> PublicSubscriptionList | None:
    if row is None:
        return None
    origins = row.get("signup_allowed_origins")
    return PublicSubscriptionList(
        id=str(row["id"]),
        platform_account_id=str(row["platform_account_id"]),
        name=str(row["name"]),
        description=(str(row["description"]) if row.get("description") else None),
        signup_allowed_origins=frozenset(
            value for value in origins if isinstance(value, str)
        )
        if isinstance(origins, list | tuple)
        else frozenset(),
    )


def _unsubscribe_target_from_row(
    row: Mapping[str, object] | None,
) -> UnsubscribeTarget | None:
    if row is None:
        return None
    sent_at = row.get("sent_at")
    return UnsubscribeTarget(
        platform_account_id=str(row["platform_account_id"]),
        contact_id=str(row["contact_id"]) if "contact_id" in row else "",
        list_id=str(row["list_id"]) if "list_id" in row else "",
        list_name=str(row["list_name"]),
        list_description=(
            str(row["list_description"]) if row.get("list_description") else None
        ),
        delivery_id=str(row["delivery_id"]),
        sent_at=sent_at if isinstance(sent_at, datetime) else None,
        broadcast_id=(str(row["broadcast_id"]) if row.get("broadcast_id") else None),
        subscription_status=(
            str(row["subscription_status"])
            if row.get("subscription_status") is not None
            else None
        ),
    )


def _preferences_from_rows(
    email: str,
    rows: list[Mapping[str, object]],
) -> SubscriptionPreferencesResponse:
    return SubscriptionPreferencesResponse(
        email=_mask_email(email),
        lists=[
            SubscriptionPreferenceResponse(
                list_id=str(row["id"]),
                list_name=str(row["name"]),
                list_description=(
                    str(row["description"]) if row.get("description") else None
                ),
                subscribed=bool(row["subscribed"]),
            )
            for row in rows
        ],
    )


def _mask_email(value: str) -> str:
    from stakes_notifications.contacts import mask_email

    return mask_email(value)


def _consent_version_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _accepted() -> PublicSubscriptionAcceptedResponse:
    return PublicSubscriptionAcceptedResponse(status="check_your_inbox")


def _bad_request(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=400, detail=code)


def _not_found(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=404, detail=code)


def _conflict(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=409, detail=code)


def _forbidden(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=403, detail=code)


def _unprocessable(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=422, detail=code)


def _too_many_requests(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=429, detail=code, headers={"Retry-After": "60"})


def _service_unavailable(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=503, detail=code)
