"""Public subscription state changes.

The worker delivers confirmation email.  This module owns the short database
transactions that create, confirm, and revoke subscriptions.
"""

from __future__ import annotations

import csv
import hashlib
import io
import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlparse

import httpx
import psycopg
import redis
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_notifications.compliance import (
    ComplianceValueError,
    implied_consent_expiry,
    jurisdiction_for_country,
    normalize_country_code,
    normalize_region_code,
)
from stakes_notifications.contacts import email_hash, new_id, normalize_email
from stakes_notifications.enqueue import import_envelope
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
from app.identity import current_user_profile
from app.schemas import (
    ContactDeliveryResponse,
    ContactDetailResponse,
    ContactExportResponse,
    ContactImportResponse,
    ContactImportRowResponse,
    ContactSubscriptionBatchRequest,
    ContactSubscriptionBatchResponse,
    ContactSubscriptionResponse,
    ContactSubscriptionResultResponse,
    ContactSubscriptionUpsertRequest,
    MeSubscriptionResponse,
    MeSubscriptionsUpdateRequest,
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


@dataclass(frozen=True)
class StagedContactImportRow:
    row_number: int
    email: str | None
    first_name: str | None
    last_name: str | None
    attributes: dict[str, object]
    result: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class StoredContactImport:
    id: str
    list_id: str
    mode: str
    status: str
    counts: dict[str, int]


@dataclass(frozen=True)
class BatchSubscriptionResult:
    email: str
    result: str
    reason: str | None = None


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

    def create_import(
        self,
        platform_account_id: str,
        list_id: str,
        *,
        file_name: str,
        mode: str,
        consent_basis: str,
        consent_description: str,
        require_confirmation: bool,
        requested_by_user_id: str,
        rows: list[StagedContactImportRow],
    ) -> StoredContactImport | None: ...

    def get_import(
        self, platform_account_id: str, import_id: str
    ) -> StoredContactImport | None: ...

    def import_rows(
        self,
        platform_account_id: str,
        import_id: str,
        *,
        result: str | None,
    ) -> list[ContactImportRowResponse] | None: ...

    def user_subscriptions(
        self,
        platform_account_id: str,
        user_id: str,
    ) -> list[MeSubscriptionResponse]: ...

    def update_user_subscriptions(
        self,
        platform_account_id: str,
        *,
        user_id: str,
        email: str,
        display_name: str,
        request: MeSubscriptionsUpdateRequest,
    ) -> list[MeSubscriptionResponse]: ...

    def export_contact(
        self, platform_account_id: str, contact_id: str
    ) -> ContactExportResponse | None: ...

    def upsert_subscriptions(
        self,
        platform_account_id: str,
        list_id: str,
        *,
        request: ContactSubscriptionBatchRequest,
        source: str,
    ) -> list[BatchSubscriptionResult] | None: ...

    def unsubscribe_subscriptions(
        self,
        platform_account_id: str,
        list_id: str,
        *,
        emails: list[str],
        source: str,
    ) -> list[BatchSubscriptionResult] | None: ...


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

    def upsert_subscriptions(
        self,
        platform_account_id: str,
        list_id: str,
        *,
        request: ContactSubscriptionBatchRequest,
        source: str,
    ) -> list[BatchSubscriptionResult] | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id from subscription_lists
                    where platform_account_id = %s and id = %s and status = 'active'
                    for share
                    """,
                    (platform_account_id, list_id),
                )
                if cursor.fetchone() is None:
                    return None
                results = [
                    self._upsert_subscription(
                        cursor,
                        platform_account_id=platform_account_id,
                        list_id=list_id,
                        item=item,
                        require_confirmation=request.require_confirmation,
                        source=source,
                    )
                    for item in request.items
                ]
        return results

    def unsubscribe_subscriptions(
        self,
        platform_account_id: str,
        list_id: str,
        *,
        emails: list[str],
        source: str,
    ) -> list[BatchSubscriptionResult] | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id from subscription_lists
                    where platform_account_id = %s and id = %s and status = 'active'
                    for share
                    """,
                    (platform_account_id, list_id),
                )
                if cursor.fetchone() is None:
                    return None
                results = [
                    self._unsubscribe_subscription(
                        cursor,
                        platform_account_id=platform_account_id,
                        list_id=list_id,
                        email=normalize_email(email),
                        source=source,
                    )
                    for email in emails
                ]
        return results

    def _upsert_subscription(
        self,
        cursor: object,
        *,
        platform_account_id: str,
        list_id: str,
        item: ContactSubscriptionUpsertRequest,
        require_confirmation: bool,
        source: str,
    ) -> BatchSubscriptionResult:
        email = normalize_email(str(item.email))
        digest = email_hash(email)
        cursor.execute(
            """
            select id, status
            from contacts
            where platform_account_id = %s and email_hash = %s
            for update
            """,
            (platform_account_id, digest),
        )
        contact = cursor.fetchone()
        contact_status = str(contact["status"]) if contact is not None else None
        if contact is None:
            contact_id = new_id()
            cursor.execute(
                """
                insert into contacts (
                  id, platform_account_id, email, email_normalized, email_hash,
                  first_name, last_name, attributes, status, source
                )
                values (%s, %s, %s, %s, %s, %s, %s, %s, 'active', %s)
                """,
                (
                    contact_id,
                    platform_account_id,
                    email,
                    email,
                    digest,
                    item.first_name,
                    item.last_name,
                    Jsonb(item.attributes),
                    source,
                ),
            )
        else:
            contact_id = str(contact["id"])
            cursor.execute(
                """
                update contacts
                set first_name = coalesce(%s, first_name),
                    last_name = coalesce(%s, last_name),
                    attributes = attributes || %s, updated_at = now()
                where id = %s and platform_account_id = %s
                """,
                (
                    item.first_name,
                    item.last_name,
                    Jsonb(item.attributes),
                    contact_id,
                    platform_account_id,
                ),
            )
        cursor.execute(
            """
            select status from list_subscriptions
            where list_id = %s and contact_id = %s
            """,
            (list_id, contact_id),
        )
        subscription = cursor.fetchone()
        decision = subscribe_decision(
            actor=source,
            existing_contact_status=contact_status,
            existing_subscription_status=(
                str(subscription["status"]) if subscription is not None else None
            ),
            require_confirmation=require_confirmation,
        )
        if decision.subscription_status is None:
            return BatchSubscriptionResult(email=email, result=decision.result)
        cursor.execute(
            """
            insert into list_subscriptions (
              list_id, contact_id, platform_account_id, status, last_source,
              subscribed_at, confirmed_at
            )
            values (%s, %s, %s, %s, %s,
                    case when %s = 'subscribed' then now() else null end,
                    case when %s = 'subscribed' then now() else null end)
            on conflict (list_id, contact_id) do update
            set status = excluded.status, last_source = excluded.last_source,
                subscribed_at = case when excluded.status = 'subscribed' then now()
                                    else list_subscriptions.subscribed_at end,
                confirmed_at = case when excluded.status = 'subscribed' then now()
                                   else list_subscriptions.confirmed_at end,
                updated_at = now()
            """,
            (
                list_id,
                contact_id,
                platform_account_id,
                decision.subscription_status.value,
                source,
                decision.subscription_status.value,
                decision.subscription_status.value,
            ),
        )
        self._upsert_api_compliance(
            cursor,
            platform_account_id=platform_account_id,
            contact_id=contact_id,
            item=item,
        )
        _insert_subscription_event(
            cursor,
            SubscriptionEvent(
                platform_account_id=platform_account_id,
                contact_id=contact_id,
                list_id=list_id,
                event="subscribed",
                source=source,
                ip=item.consent.ip,
                user_agent=item.consent.user_agent,
                consent_text_version=item.consent.text_version,
                consent_text_sha256=_consent_version_hash(item.consent.text_version),
                consent_basis=item.consent.source,
            ),
        )
        if decision.send_confirmation:
            self._enqueue_confirmation(
                cursor,
                platform_account_id=platform_account_id,
                contact_id=contact_id,
                list_id=list_id,
                digest=digest,
            )
        return BatchSubscriptionResult(email=email, result=decision.result)

    def _unsubscribe_subscription(
        self,
        cursor: object,
        *,
        platform_account_id: str,
        list_id: str,
        email: str,
        source: str,
    ) -> BatchSubscriptionResult:
        digest = email_hash(email)
        cursor.execute(
            """
            select id from contacts
            where platform_account_id = %s and email_hash = %s
            for update
            """,
            (platform_account_id, digest),
        )
        contact = cursor.fetchone()
        if contact is None:
            contact_id = new_id()
            cursor.execute(
                """
                insert into contacts (
                  id, platform_account_id, email, email_normalized, email_hash,
                  attributes, status, source
                )
                values (%s, %s, %s, %s, %s, '{}'::jsonb, 'active', %s)
                """,
                (contact_id, platform_account_id, email, email, digest, source),
            )
        else:
            contact_id = str(contact["id"])
        cursor.execute(
            """
            insert into list_subscriptions (
              list_id, contact_id, platform_account_id, status, last_source,
              unsubscribed_at
            )
            values (%s, %s, %s, 'unsubscribed', %s, now())
            on conflict (list_id, contact_id) do update
            set status = 'unsubscribed', last_source = excluded.last_source,
                unsubscribed_at = now(), updated_at = now()
            """,
            (list_id, contact_id, platform_account_id, source),
        )
        _insert_subscription_event(
            cursor,
            SubscriptionEvent(
                platform_account_id=platform_account_id,
                contact_id=contact_id,
                list_id=list_id,
                event="unsubscribed",
                source=source,
            ),
        )
        return BatchSubscriptionResult(email=email, result="unsubscribed")

    def _upsert_api_compliance(
        self,
        cursor: object,
        *,
        platform_account_id: str,
        contact_id: str,
        item: ContactSubscriptionUpsertRequest,
    ) -> None:
        country_code = normalize_country_code(item.country_code)
        region_code = normalize_region_code(
            item.region_code,
            country_code=country_code,
        )
        consent = item.consent
        implied_started_at = (
            consent.captured_at if consent.consent_type == "implied" else None
        )
        implied_expires_at = (
            implied_consent_expiry(
                consent.captured_at,
                consent.implied_consent_basis or "other",
            )
            if implied_started_at is not None
            else None
        )
        cursor.execute(
            """
            insert into contact_compliance (
              contact_id, platform_account_id, country_code, region_code,
              jurisdiction, jurisdiction_source, gdpr_lawful_basis,
              casl_consent_type, casl_implied_basis,
              casl_implied_consent_started_at, casl_implied_consent_expires_at
            )
            values (%s, %s, %s, %s, %s, 'api', %s, %s, %s, %s, %s)
            on conflict (contact_id) do update
            set country_code = excluded.country_code,
                region_code = excluded.region_code,
                jurisdiction = excluded.jurisdiction,
                jurisdiction_source = excluded.jurisdiction_source,
                gdpr_lawful_basis = excluded.gdpr_lawful_basis,
                casl_consent_type = excluded.casl_consent_type,
                casl_implied_basis = excluded.casl_implied_basis,
                casl_implied_consent_started_at =
                  excluded.casl_implied_consent_started_at,
                casl_implied_consent_expires_at =
                  excluded.casl_implied_consent_expires_at,
                updated_at = now()
            """,
            (
                contact_id,
                platform_account_id,
                country_code,
                region_code,
                jurisdiction_for_country(country_code),
                consent.lawful_basis or "unknown",
                consent.consent_type or "unknown",
                consent.implied_consent_basis,
                implied_started_at,
                implied_expires_at,
            ),
        )

    def create_import(
        self,
        platform_account_id: str,
        list_id: str,
        *,
        file_name: str,
        mode: str,
        consent_basis: str,
        consent_description: str,
        require_confirmation: bool,
        requested_by_user_id: str,
        rows: list[StagedContactImportRow],
    ) -> StoredContactImport | None:
        import_id = new_id()
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    insert into contact_imports (
                      id, platform_account_id, list_id, mode, file_name,
                      consent_basis, consent_description, require_confirmation,
                      requested_by_user_id
                    )
                    select %s, list.platform_account_id, list.id, %s, %s, %s, %s,
                           %s, %s
                    from subscription_lists list
                    where list.platform_account_id = %s and list.id = %s
                      and list.status = 'active'
                    returning id, list_id, mode, status, counts
                    """,
                    (
                        import_id,
                        mode,
                        file_name,
                        consent_basis,
                        consent_description,
                        require_confirmation,
                        requested_by_user_id,
                        platform_account_id,
                        list_id,
                    ),
                )
                row = cursor.fetchone()
                if row is None:
                    return None
                with cursor.copy(
                    """
                    copy contact_import_rows (
                      import_id, row_number, email, first_name, last_name,
                      attributes, result, reason
                    ) from stdin
                    """
                ) as copy:
                    for staged in rows:
                        copy.write_row(
                            (
                                import_id,
                                staged.row_number,
                                staged.email,
                                staged.first_name,
                                staged.last_name,
                                Jsonb(staged.attributes),
                                staged.result,
                                staged.reason,
                            )
                        )
        return _stored_import_from_row(row)

    def get_import(
        self, platform_account_id: str, import_id: str
    ) -> StoredContactImport | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, list_id, mode, status, counts
                    from contact_imports
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, import_id),
                )
                row = cursor.fetchone()
        return _stored_import_from_row(row) if row is not None else None

    def import_rows(
        self,
        platform_account_id: str,
        import_id: str,
        *,
        result: str | None,
    ) -> list[ContactImportRowResponse] | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select 1 from contact_imports
                    where platform_account_id = %s and id = %s
                    """,
                    (platform_account_id, import_id),
                )
                if cursor.fetchone() is None:
                    return None
                if result is None:
                    cursor.execute(
                        """
                        select row_number, email, first_name, last_name, attributes,
                               result, reason
                        from contact_import_rows
                        where import_id = %s
                        order by row_number
                        """,
                        (import_id,),
                    )
                else:
                    cursor.execute(
                        """
                        select row_number, email, first_name, last_name, attributes,
                               result, reason
                        from contact_import_rows
                        where import_id = %s and result = %s
                        order by row_number
                        """,
                        (import_id, result),
                    )
                rows = cursor.fetchall()
        return [_import_row_response(row) for row in rows]

    def user_subscriptions(
        self,
        platform_account_id: str,
        user_id: str,
    ) -> list[MeSubscriptionResponse]:
        with self._connect() as connection:
            ensure_system_lists(connection, platform_account_id)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select contact.id as contact_id, contact.status as contact_status
                    from contacts contact
                    where contact.platform_account_id = %s and contact.user_id = %s
                    """,
                    (platform_account_id, user_id),
                )
                contact = cursor.fetchone()
                contact_id = contact["contact_id"] if contact is not None else None
                contact_status = (
                    str(contact["contact_status"]) if contact is not None else None
                )
                cursor.execute(
                    """
                    select list.id, list.key, list.name, list.description, list.kind,
                           list.category,
                           case
                             when subscription.status is not null then
                               subscription.status = 'subscribed'
                             when list.kind = 'system' then true
                             else false
                           end as subscribed
                    from subscription_lists list
                    left join list_subscriptions subscription
                      on subscription.list_id = list.id
                     and subscription.contact_id = %s
                    where list.platform_account_id = %s
                      and list.status = 'active'
                      and (list.kind = 'system' or list.public_signup = true)
                    order by list.name, list.id
                    """,
                    (contact_id, platform_account_id),
                )
                rows = cursor.fetchall()
        if contact_status in {"unsubscribed_all", "erased"}:
            return [_me_subscription_from_row(row, subscribed=False) for row in rows]
        return [_me_subscription_from_row(row) for row in rows]

    def update_user_subscriptions(
        self,
        platform_account_id: str,
        *,
        user_id: str,
        email: str,
        display_name: str,
        request: MeSubscriptionsUpdateRequest,
    ) -> list[MeSubscriptionResponse]:
        normalized_email = normalize_email(email)
        digest = email_hash(normalized_email)
        requested_resubscription = any(change.subscribed for change in request.changes)
        with self._connect() as connection:
            ensure_system_lists(connection, platform_account_id)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, status from contacts
                    where platform_account_id = %s and user_id = %s
                    for update
                    """,
                    (platform_account_id, user_id),
                )
                existing = cursor.fetchone()
                if existing is None:
                    cursor.execute(
                        """
                        insert into contacts (
                          id, platform_account_id, email, email_normalized, email_hash,
                          first_name, attributes, user_id, status, source
                        )
                        values (%s, %s, %s, %s, %s, %s, '{}'::jsonb, %s,
                                'active', 'user_sync')
                        on conflict (platform_account_id, email_hash) do update
                        set user_id = excluded.user_id,
                            email = excluded.email,
                            email_normalized = excluded.email_normalized,
                            first_name = excluded.first_name,
                            status = case
                              when contacts.status = 'unsubscribed_all' and %s
                                then 'active'
                              else contacts.status
                            end,
                            updated_at = now()
                        returning id
                        """,
                        (
                            new_id(),
                            platform_account_id,
                            normalized_email,
                            normalized_email,
                            digest,
                            display_name,
                            user_id,
                            requested_resubscription,
                        ),
                    )
                    contact_id = str(cursor.fetchone()["id"])
                else:
                    contact_id = str(existing["id"])
                    cursor.execute(
                        """
                        update contacts
                        set email = %s, email_normalized = %s, email_hash = %s,
                            first_name = %s,
                            status = case
                              when status = 'unsubscribed_all' and %s then 'active'
                              else status
                            end,
                            updated_at = now()
                        where id = %s
                        """,
                        (
                            normalized_email,
                            normalized_email,
                            digest,
                            display_name,
                            requested_resubscription,
                            contact_id,
                        ),
                    )
                for change in request.changes:
                    cursor.execute(
                        """
                        select id from subscription_lists
                        where platform_account_id = %s and id = %s and status = 'active'
                          and (kind = 'system' or public_signup = true)
                        """,
                        (platform_account_id, change.list_id),
                    )
                    if cursor.fetchone() is None:
                        continue
                    subscription_status = (
                        "subscribed" if change.subscribed else "unsubscribed"
                    )
                    cursor.execute(
                        """
                        insert into list_subscriptions (
                          list_id, contact_id, platform_account_id, status, last_source,
                          subscribed_at, confirmed_at, unsubscribed_at
                        )
                        values (%s, %s, %s, %s, 'user_settings',
                                case when %s = 'subscribed' then now() else null end,
                                case when %s = 'subscribed' then now() else null end,
                                case when %s = 'unsubscribed' then now() else null end)
                        on conflict (list_id, contact_id) do update
                        set status = excluded.status, last_source = 'user_settings',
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
                            subscription_status,
                            subscription_status,
                            subscription_status,
                            subscription_status,
                        ),
                    )
                    _insert_subscription_event(
                        cursor,
                        SubscriptionEvent(
                            platform_account_id=platform_account_id,
                            contact_id=contact_id,
                            list_id=change.list_id,
                            event=(
                                "resubscribed"
                                if change.subscribed
                                else "unsubscribed"
                            ),
                            source="user_settings",
                        ),
                    )
        return self.user_subscriptions(platform_account_id, user_id)

    def export_contact(
        self, platform_account_id: str, contact_id: str
    ) -> ContactExportResponse | None:
        detail = self.contact_detail(platform_account_id, contact_id)
        if detail is None:
            return None
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select country_code, region_code, jurisdiction,
                           jurisdiction_source, gdpr_lawful_basis,
                           casl_consent_type, casl_implied_basis,
                           casl_implied_consent_started_at,
                           casl_implied_consent_expires_at, updated_at
                    from contact_compliance
                    where contact_id = %s and platform_account_id = %s
                    """,
                    (contact_id, platform_account_id),
                )
                compliance = cursor.fetchone()
                cursor.execute(
                    """
                    select id, list_id, event, source, delivery_id, broadcast_id,
                           seconds_since_send, suspected_automated, reason, ip,
                           user_agent, page_url, consent_text_version,
                           consent_text_sha256, consent_basis, consent_description,
                           import_id, occurred_at
                    from subscription_events
                    where platform_account_id = %s and contact_id = %s
                    order by occurred_at, id
                    """,
                    (platform_account_id, contact_id),
                )
                events = cursor.fetchall()
        contact = _subscription_contact_response(detail.contact)
        return ContactExportResponse(
            contact=contact,
            compliance=dict(compliance) if compliance is not None else None,
            subscriptions=list(detail.subscriptions),
            events=[dict(event) for event in events],
            deliveries=list(detail.deliveries),
        )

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
    allowed_list_ids = _allowed_list_ids(context)
    return [
        _subscription_list_response(subscription_list)
        for subscription_list in lists
        if allowed_list_ids is None or subscription_list.id in allowed_list_ids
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
    _require_list_access(context, list_id)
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
    _require_list_creation_access(context)
    subscription_list = (repository or default_subscription_repository()).create_list(
        platform_account_id,
        request,
        signup_allowed_origins=_normalize_signup_origins(request.signup_allowed_origins),
    )
    if subscription_list is None:
        raise _conflict("SUBSCRIPTION_LIST_KEY_EXISTS")
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type=_audit_actor_type(context),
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
    _require_list_access(context, list_id)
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
        actor_type=_audit_actor_type(context),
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


def upsert_account_subscriptions(
    platform_account_id: str,
    list_id: str,
    request: ContactSubscriptionBatchRequest,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> ContactSubscriptionBatchResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    _require_list_access(context, list_id)
    if not request.require_confirmation and _is_service_principal(context):
        raise _forbidden("SERVICE_PRINCIPAL_CONFIRMATION_REQUIRED")
    source = "api" if _is_service_principal(context) else "admin"
    results = (repository or default_subscription_repository()).upsert_subscriptions(
        platform_account_id,
        list_id,
        request=request,
        source=source,
    )
    if results is None:
        raise _not_found("SUBSCRIPTION_LIST_NOT_FOUND")
    _record_subscription_batch_audit(
        context,
        platform_account_id=platform_account_id,
        list_id=list_id,
        action="subscription.batch_upserted",
        result_count=len(results),
    )
    return ContactSubscriptionBatchResponse(
        results=[_batch_subscription_result_response(result) for result in results]
    )


def unsubscribe_account_subscriptions(
    platform_account_id: str,
    list_id: str,
    *,
    emails: list[str],
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> ContactSubscriptionBatchResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    _require_list_access(context, list_id)
    source = "api" if _is_service_principal(context) else "admin"
    active_repository = repository or default_subscription_repository()
    results = active_repository.unsubscribe_subscriptions(
        platform_account_id, list_id, emails=emails, source=source
    )
    if results is None:
        raise _not_found("SUBSCRIPTION_LIST_NOT_FOUND")
    _record_subscription_batch_audit(
        context,
        platform_account_id=platform_account_id,
        list_id=list_id,
        action="subscription.batch_unsubscribed",
        result_count=len(results),
    )
    return ContactSubscriptionBatchResponse(
        results=[_batch_subscription_result_response(result) for result in results]
    )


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
        actor_type=_audit_actor_type(context),
        actor_id=context.actor.user_id,
        action="contact.erased",
        object_type="contact",
        object_id=contact_id,
        reason_codes=["CONTACT_ERASURE_REQUESTED"],
    )


def create_account_contact_import(
    platform_account_id: str,
    list_id: str,
    *,
    file_name: str,
    contents: bytes,
    mode: str,
    consent_basis: str,
    consent_description: str,
    require_confirmation: bool,
    repository: SubscriptionAdminRepository | None = None,
    queue_producer: object | None = None,
    account_context: AccountContext | None = None,
) -> ContactImportResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    _require_list_access(context, list_id)
    if not require_confirmation and _is_service_principal(context):
        raise _forbidden("SERVICE_PRINCIPAL_CONFIRMATION_REQUIRED")
    if mode not in {"subscribe", "unsubscribe"}:
        raise _unprocessable("CONTACT_IMPORT_MODE_INVALID")
    if consent_basis not in {
        "opted_in_elsewhere",
        "existing_customer",
        "event_registration",
        "other",
    }:
        raise _unprocessable("CONTACT_IMPORT_CONSENT_BASIS_INVALID")
    if not consent_description.strip():
        raise _unprocessable("CONTACT_IMPORT_CONSENT_DESCRIPTION_REQUIRED")
    rows = _parse_import_rows(contents)
    contact_import = (repository or default_subscription_repository()).create_import(
        platform_account_id,
        list_id,
        file_name=file_name or "contacts.csv",
        mode=mode,
        consent_basis=consent_basis,
        consent_description=consent_description.strip(),
        require_confirmation=require_confirmation,
        requested_by_user_id=context.actor.user_id,
        rows=rows,
    )
    if contact_import is None:
        raise _not_found("SUBSCRIPTION_LIST_NOT_FOUND")
    envelope = import_envelope(
        platform_account_id=platform_account_id,
        requested_by_user_id=context.actor.user_id,
        trace_id=context.request_id,
        import_id=contact_import.id,
        correlation_id=context.correlation_id,
    )
    try:
        if queue_producer is None:
            from app.notifications import default_notification_queue_producer

            queue_producer = default_notification_queue_producer()
        queue_producer.enqueue("stakes:contact_import", envelope)  # type: ignore[attr-defined]
    except redis.RedisError as exc:
        raise _service_unavailable("CONTACT_IMPORT_QUEUE_UNAVAILABLE") from exc
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type=_audit_actor_type(context),
        actor_id=context.actor.user_id,
        action="contact_import.queued",
        object_type="contact_import",
        object_id=contact_import.id,
        reason_codes=["CONTACT_IMPORT_QUEUED"],
    )
    return _contact_import_response(contact_import)


def get_account_contact_import(
    platform_account_id: str,
    import_id: str,
    *,
    list_id: str | None = None,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> ContactImportResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    contact_import = (repository or default_subscription_repository()).get_import(
        platform_account_id, import_id
    )
    if contact_import is None:
        raise _not_found("CONTACT_IMPORT_NOT_FOUND")
    if list_id is not None and contact_import.list_id != list_id:
        raise _not_found("CONTACT_IMPORT_NOT_FOUND")
    _require_list_access(context, contact_import.list_id)
    return _contact_import_response(contact_import)


def get_account_contact_import_rows(
    platform_account_id: str,
    import_id: str,
    *,
    result: str | None,
    list_id: str | None = None,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> list[ContactImportRowResponse]:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    active_repository = repository or default_subscription_repository()
    contact_import = active_repository.get_import(platform_account_id, import_id)
    if contact_import is None or (
        list_id is not None and contact_import.list_id != list_id
    ):
        raise _not_found("CONTACT_IMPORT_NOT_FOUND")
    _require_list_access(context, contact_import.list_id)
    rows = active_repository.import_rows(
        platform_account_id, import_id, result=result
    )
    if rows is None:
        raise _not_found("CONTACT_IMPORT_NOT_FOUND")
    return rows


def my_subscriptions(platform_account_id: str) -> list[MeSubscriptionResponse]:
    profile = current_user_profile()
    if platform_account_id not in profile.accessible_platform_account_ids:
        raise _forbidden("PLATFORM_ACCOUNT_NOT_ALLOWED")
    return default_subscription_repository().user_subscriptions(
        platform_account_id, profile.user_id
    )


def update_my_subscriptions(
    platform_account_id: str,
    request: MeSubscriptionsUpdateRequest,
) -> list[MeSubscriptionResponse]:
    profile = current_user_profile()
    if platform_account_id not in profile.accessible_platform_account_ids:
        raise _forbidden("PLATFORM_ACCOUNT_NOT_ALLOWED")
    return default_subscription_repository().update_user_subscriptions(
        platform_account_id,
        user_id=profile.user_id,
        email=str(profile.email),
        display_name=profile.display_name,
        request=request,
    )


def export_account_contact(
    platform_account_id: str,
    contact_id: str,
    *,
    repository: SubscriptionAdminRepository | None = None,
    account_context: AccountContext | None = None,
) -> ContactExportResponse:
    context = account_context or require_current_account_context()
    context.require_platform_account(platform_account_id)
    export = (repository or default_subscription_repository()).export_contact(
        platform_account_id, contact_id
    )
    if export is None:
        raise _not_found("CONTACT_NOT_FOUND")
    return export


def _require_list_access(context: AccountContext, list_id: str) -> None:
    allowed_list_ids = _allowed_list_ids(context)
    if allowed_list_ids is not None and list_id not in allowed_list_ids:
        raise _forbidden("SERVICE_PRINCIPAL_LIST_NOT_ALLOWED")


def _require_list_creation_access(context: AccountContext) -> None:
    if (
        _is_service_principal(context) and _allowed_list_ids(context) is not None
    ):
        raise _forbidden("SERVICE_PRINCIPAL_LIST_NOT_ALLOWED")


def _record_subscription_batch_audit(
    context: AccountContext,
    *,
    platform_account_id: str,
    list_id: str,
    action: str,
    result_count: int,
) -> None:
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type=(
            "service" if _is_service_principal(context) else "user"
        ),
        actor_id=context.actor.user_id,
        action=action,  # type: ignore[arg-type]
        object_type="subscription_list",
        object_id=list_id,
        reason_codes=[f"SUBSCRIPTION_BATCH_COUNT_{result_count}"],
    )


def _is_service_principal(context: AccountContext) -> bool:
    return getattr(context.actor, "principal_type", "user") == "service"


def _audit_actor_type(context: AccountContext) -> str:
    return "service" if _is_service_principal(context) else "user"


def _allowed_list_ids(context: AccountContext) -> frozenset[str] | None:
    return getattr(context.actor, "allowed_list_ids", None)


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


def _stored_import_from_row(row: Mapping[str, object]) -> StoredContactImport:
    counts = row.get("counts")
    return StoredContactImport(
        id=str(row["id"]),
        list_id=str(row["list_id"]),
        mode=str(row["mode"]),
        status=str(row["status"]),
        counts={
            str(key): int(value)
            for key, value in counts.items()
            if isinstance(value, int)
        }
        if isinstance(counts, Mapping)
        else {},
    )


def _contact_import_response(
    contact_import: StoredContactImport,
) -> ContactImportResponse:
    return ContactImportResponse(
        import_id=contact_import.id,
        list_id=contact_import.list_id,
        mode=contact_import.mode,
        status=contact_import.status,
        counts=contact_import.counts,
    )


def _batch_subscription_result_response(
    result: BatchSubscriptionResult,
) -> ContactSubscriptionResultResponse:
    return ContactSubscriptionResultResponse(
        email=result.email,
        result=result.result,
        reason=result.reason,
    )


def _import_row_response(row: Mapping[str, object]) -> ContactImportRowResponse:
    attributes = row.get("attributes")
    return ContactImportRowResponse(
        row_number=int(row["row_number"]),
        email=str(row["email"]) if row.get("email") else None,
        first_name=str(row["first_name"]) if row.get("first_name") else None,
        last_name=str(row["last_name"]) if row.get("last_name") else None,
        attributes=dict(attributes) if isinstance(attributes, Mapping) else {},
        result=str(row["result"]) if row.get("result") else None,
        reason=str(row["reason"]) if row.get("reason") else None,
    )


def _me_subscription_from_row(
    row: Mapping[str, object],
    *,
    subscribed: bool | None = None,
) -> MeSubscriptionResponse:
    return MeSubscriptionResponse(
        list_id=str(row["id"]),
        key=str(row["key"]),
        name=str(row["name"]),
        description=str(row["description"]) if row.get("description") else None,
        kind=str(row["kind"]),
        category=str(row["category"]),
        subscribed=bool(row["subscribed"]) if subscribed is None else subscribed,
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


def _parse_import_rows(contents: bytes) -> list[StagedContactImportRow]:
    if len(contents) > settings.notifications.import_max_bytes:
        raise _payload_too_large("CONTACT_IMPORT_FILE_TOO_LARGE")
    try:
        decoded = contents.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _unprocessable("CONTACT_IMPORT_ENCODING_INVALID") from exc
    reader = csv.DictReader(io.StringIO(decoded))
    if reader.fieldnames is None:
        raise _unprocessable("CONTACT_IMPORT_HEADER_REQUIRED")
    field_names = [name.strip() for name in reader.fieldnames if name]
    if (
        reader.fieldnames != field_names
        or "email" not in field_names
        or len(field_names) != len(set(field_names))
    ):
        raise _unprocessable("CONTACT_IMPORT_HEADERS_INVALID")
    known = {
        "email",
        "first_name",
        "last_name",
        "country",
        "region",
        "lawful_basis",
        "consent_type",
        "implied_consent_basis",
        "consent_date",
        "consent_ip",
        "consent_text",
    }
    attribute_names = [name for name in field_names if name not in known]
    if len(attribute_names) > 20:
        raise _unprocessable("CONTACT_IMPORT_ATTRIBUTES_TOO_MANY")

    rows: list[StagedContactImportRow] = []
    for row_number, value in enumerate(reader, start=2):
        if row_number - 1 > settings.notifications.import_max_rows:
            raise _payload_too_large("CONTACT_IMPORT_ROWS_TOO_MANY")
        attributes: dict[str, object] = {}
        invalid_reason: str | None = None
        for name in attribute_names:
            raw_value = value.get(name)
            if raw_value is None or not raw_value.strip():
                continue
            if len(raw_value) > 256:
                invalid_reason = "Attribute values must not exceed 256 characters."
                break
            attributes[name] = raw_value
        if invalid_reason is None:
            try:
                compliance = _import_compliance_from_row(value)
            except (ComplianceValueError, ValueError) as exc:
                invalid_reason = str(exc)
            else:
                if compliance:
                    attributes["_notification_compliance"] = compliance
        rows.append(
            StagedContactImportRow(
                row_number=row_number,
                email=_csv_value(value.get("email")),
                first_name=_csv_value(value.get("first_name")),
                last_name=_csv_value(value.get("last_name")),
                attributes=attributes,
                result="invalid" if invalid_reason else None,
                reason=invalid_reason,
            )
        )
    if not rows:
        raise _unprocessable("CONTACT_IMPORT_ROWS_REQUIRED")
    return rows


def _csv_value(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _import_compliance_from_row(
    row: Mapping[str, str | None],
) -> dict[str, str]:
    country_code = normalize_country_code(_csv_value(row.get("country")))
    region_code = normalize_region_code(
        _csv_value(row.get("region")),
        country_code=country_code,
    )
    lawful_basis = _csv_value(row.get("lawful_basis"))
    if lawful_basis and lawful_basis not in {
        "consent",
        "legitimate_interest",
        "contract",
        "unknown",
    }:
        raise ValueError("lawful_basis is invalid.")
    consent_type = _csv_value(row.get("consent_type"))
    if consent_type and consent_type not in {"express", "implied", "unknown"}:
        raise ValueError("consent_type is invalid.")
    implied_basis = _csv_value(row.get("implied_consent_basis"))
    if implied_basis and implied_basis not in {
        "existing_business_relationship_purchase",
        "existing_business_relationship_inquiry",
        "conspicuous_publication",
        "business_card",
        "other",
    }:
        raise ValueError("implied_consent_basis is invalid.")
    consent_date = _csv_value(row.get("consent_date"))
    if consent_date:
        parsed_date = datetime.fromisoformat(consent_date.replace("Z", "+00:00"))
        if parsed_date.tzinfo is None:
            raise ValueError("consent_date must include a timezone.")
        consent_date = parsed_date.isoformat()
    consent_ip = _csv_value(row.get("consent_ip"))
    if consent_ip:
        ipaddress.ip_address(consent_ip)
    consent_text = _csv_value(row.get("consent_text"))
    if consent_text and len(consent_text) > 10_000:
        raise ValueError("consent_text must not exceed 10000 characters.")
    return {
        key: value
        for key, value in {
            "country_code": country_code,
            "region_code": region_code,
            "lawful_basis": lawful_basis,
            "consent_type": consent_type,
            "implied_consent_basis": implied_basis,
            "consent_date": consent_date,
            "consent_ip": consent_ip,
            "consent_text": consent_text,
        }.items()
        if value is not None
    }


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


def _payload_too_large(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=413, detail=code)


def _service_unavailable(code: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=503, detail=code)
