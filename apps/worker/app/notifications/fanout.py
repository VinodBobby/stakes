# ruff: noqa: E501

"""Paged broadcast fan-out with account-scoped idempotency."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_notifications.compliance import compliance_skip_reason
from stakes_notifications.contacts import new_id
from stakes_notifications.eligibility import EligibilityInput, check_eligibility
from stakes_runtime.config import NotificationRuntimeSettings
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope
from app.notifications.audience import AudienceSource, SystemAudienceMember


class NotificationFanoutError(RuntimeError):
    retryable = False


@dataclass(frozen=True)
class BroadcastRecord:
    id: str
    platform_account_id: str
    requested_by_user_id: str
    list_id: str
    list_kind: str
    list_category: str
    category: str
    notification_type: str
    channels: tuple[str, ...]
    template_key: str | None
    template_data: dict[str, object]
    status: str
    fanout_cursor: str | None


@dataclass(frozen=True)
class FanoutCandidate:
    contact_id: str
    address_hash: str | None
    contact_status: str
    user_id: str | None
    subscription_status: str | None
    is_active_account_member: bool
    is_suppressed: bool
    jurisdiction: str
    gdpr_lawful_basis: str
    casl_consent_type: str
    casl_implied_consent_expires_at: datetime | None


class FanoutRepository(Protocol):
    def load_broadcast(self, broadcast_id: str) -> BroadcastRecord | None: ...

    def custom_candidates(
        self,
        broadcast: BroadcastRecord,
        *,
        after: str | None,
        limit: int,
    ) -> list[FanoutCandidate]: ...

    def system_contact_candidates(
        self,
        broadcast: BroadcastRecord,
        *,
        after: str | None,
        limit: int,
    ) -> list[FanoutCandidate]: ...

    def upsert_system_member(
        self,
        broadcast: BroadcastRecord,
        member: SystemAudienceMember,
    ) -> FanoutCandidate: ...

    def materialize(
        self,
        broadcast: BroadcastRecord,
        candidates: list[FanoutCandidate],
        *,
        settings: NotificationRuntimeSettings,
    ) -> int: ...

    def mark_dispatched(self, broadcast: BroadcastRecord) -> None: ...

    def checkpoint(self, broadcast: BroadcastRecord, cursor: str) -> None: ...


class PostgresFanoutRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def load_broadcast(self, broadcast_id: str) -> BroadcastRecord | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select b.id, b.platform_account_id, b.requested_by_user_id,
                           b.list_id, b.category, b.notification_type, b.channels,
                           b.template_key, b.template_data, b.status, b.fanout_cursor,
                           l.kind as list_kind, l.category as list_category
                    from notification_broadcasts b
                    join subscription_lists l on l.id = b.list_id
                    where b.id = %s
                    """,
                    (broadcast_id,),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        channels = row.get("channels")
        return BroadcastRecord(
            id=str(row["id"]),
            platform_account_id=str(row["platform_account_id"]),
            requested_by_user_id=str(row["requested_by_user_id"]),
            list_id=str(row["list_id"]),
            list_kind=str(row["list_kind"]),
            list_category=str(row["list_category"]),
            category=str(row["category"]),
            notification_type=str(row["notification_type"]),
            channels=tuple(item for item in channels if isinstance(item, str))
            if isinstance(channels, list)
            else (),
            template_key=row["template_key"]
            if isinstance(row.get("template_key"), str)
            else None,
            template_data=_mapping(row.get("template_data")),
            status=str(row["status"]),
            fanout_cursor=_optional_string(row.get("fanout_cursor")),
        )

    def custom_candidates(
        self,
        broadcast: BroadcastRecord,
        *,
        after: str | None,
        limit: int,
    ) -> list[FanoutCandidate]:
        return self._candidates(
            """
            join list_subscriptions subscription
              on subscription.contact_id = contact.id and subscription.list_id = %s
            """,
            "subscription.status = 'subscribed'",
            (broadcast.list_id,),
            broadcast,
            after=after,
            limit=limit,
            active_members=False,
        )

    def system_contact_candidates(
        self,
        broadcast: BroadcastRecord,
        *,
        after: str | None,
        limit: int,
    ) -> list[FanoutCandidate]:
        return self._candidates(
            """
            join list_subscriptions subscription
              on subscription.contact_id = contact.id and subscription.list_id = %s
            """,
            "subscription.status = 'subscribed'",
            (broadcast.list_id,),
            broadcast,
            after=after,
            limit=limit,
            active_members=False,
        )

    def upsert_system_member(
        self,
        broadcast: BroadcastRecord,
        member: SystemAudienceMember,
    ) -> FanoutCandidate:
        from stakes_notifications.contacts import email_hash, normalize_email

        normalized_email = normalize_email(member.email)
        digest = email_hash(normalized_email)
        first_name = (
            member.display_name.split(" ", 1)[0] if member.display_name else None
        )
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    insert into contacts (
                      id, platform_account_id, email, email_normalized, email_hash,
                      first_name, user_id, status, source
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, 'active', 'user_sync')
                    on conflict (platform_account_id, email_hash) do update
                    set email = excluded.email,
                        email_normalized = excluded.email_normalized,
                        first_name = coalesce(excluded.first_name, contacts.first_name),
                        user_id = excluded.user_id,
                        updated_at = now()
                    returning id, email_hash, status, user_id
                    """,
                    (
                        new_id(),
                        broadcast.platform_account_id,
                        normalized_email,
                        normalized_email,
                        digest,
                        first_name,
                        member.user_id,
                    ),
                )
                contact = cursor.fetchone()
                if contact is None:
                    raise NotificationFanoutError(
                        "SYSTEM_AUDIENCE_CONTACT_UPSERT_FAILED"
                    )
                cursor.execute(
                    """
                    select subscription.status, exists (
                      select 1 from notification_suppressions suppression
                      where suppression.channel = 'email'
                        and suppression.address_hash = %s
                    ) as is_suppressed,
                    coalesce(compliance.jurisdiction, 'unknown') as jurisdiction,
                    coalesce(compliance.gdpr_lawful_basis, 'unknown') as gdpr_lawful_basis,
                    coalesce(compliance.casl_consent_type, 'unknown') as casl_consent_type,
                    compliance.casl_implied_consent_expires_at
                    from contacts contact
                    left join list_subscriptions subscription
                      on subscription.contact_id = contact.id and subscription.list_id = %s
                    left join contact_compliance compliance on compliance.contact_id = contact.id
                    where contact.id = %s and contact.platform_account_id = %s
                    """,
                    (
                        contact["email_hash"],
                        broadcast.list_id,
                        contact["id"],
                        broadcast.platform_account_id,
                    ),
                )
                details = cursor.fetchone()
        if details is None:
            raise NotificationFanoutError("SYSTEM_AUDIENCE_CONTACT_NOT_FOUND")
        return FanoutCandidate(
            contact_id=str(contact["id"]),
            address_hash=str(contact["email_hash"]),
            contact_status=str(contact["status"]),
            user_id=str(contact["user_id"]),
            subscription_status=_optional_string(details.get("status")),
            is_active_account_member=True,
            is_suppressed=bool(details.get("is_suppressed")),
            jurisdiction=str(details.get("jurisdiction") or "unknown"),
            gdpr_lawful_basis=str(details.get("gdpr_lawful_basis") or "unknown"),
            casl_consent_type=str(details.get("casl_consent_type") or "unknown"),
            casl_implied_consent_expires_at=_datetime_or_none(
                details.get("casl_implied_consent_expires_at")
            ),
        )

    def materialize(
        self,
        broadcast: BroadcastRecord,
        candidates: list[FanoutCandidate],
        *,
        settings: NotificationRuntimeSettings,
    ) -> int:
        inserted = 0
        with self._connect() as connection:
            with connection.cursor() as cursor:
                for candidate in candidates:
                    decision = check_eligibility(
                        EligibilityInput(
                            category=broadcast.category,
                            contact_status=candidate.contact_status,
                            is_suppressed=candidate.is_suppressed,
                            list_kind=broadcast.list_kind,
                            stored_subscription_status=candidate.subscription_status,
                            is_user_linked=bool(candidate.user_id),
                            is_active_account_member=candidate.is_active_account_member,
                            compliance_skip_reason=compliance_skip_reason(
                                enforce=settings.enforce_jurisdiction_rules,
                                list_kind=broadcast.list_kind,  # type: ignore[arg-type]
                                list_category=broadcast.list_category,  # type: ignore[arg-type]
                                jurisdiction=candidate.jurisdiction,  # type: ignore[arg-type]
                                gdpr_lawful_basis=candidate.gdpr_lawful_basis,  # type: ignore[arg-type]
                                casl_consent_type=candidate.casl_consent_type,  # type: ignore[arg-type]
                                casl_implied_consent_expires_at=(
                                    candidate.casl_implied_consent_expires_at
                                ),
                                now=datetime.now(UTC),
                            ),
                        )
                    )
                    notification_id = new_id()
                    cursor.execute(
                        """
                        insert into notifications (
                          id, broadcast_id, platform_account_id, contact_id, list_id,
                          category, notification_type, template_key, data, dedupe_key
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict (platform_account_id, dedupe_key) do nothing
                        """,
                        (
                            notification_id,
                            broadcast.id,
                            broadcast.platform_account_id,
                            candidate.contact_id,
                            broadcast.list_id,
                            broadcast.category,
                            broadcast.notification_type,
                            broadcast.template_key,
                            Jsonb(broadcast.template_data),
                            f"{broadcast.id}:{candidate.contact_id}",
                        ),
                    )
                    if cursor.rowcount != 1:
                        continue
                    inserted += 1
                    cursor.execute(
                        """
                        insert into notification_deliveries (
                          id, notification_id, platform_account_id, channel, status, address_hash
                        )
                        values (%s, %s, %s, 'email', %s, %s)
                        """,
                        (
                            new_id(),
                            notification_id,
                            broadcast.platform_account_id,
                            "pending" if decision.allowed else decision.result.value,
                            candidate.address_hash,
                        ),
                    )
                cursor.execute(
                    """
                    update notification_broadcasts
                    set total_recipients = total_recipients + %s,
                        status = 'fanning_out',
                        updated_at = now()
                    where id = %s and platform_account_id = %s
                    """,
                    (inserted, broadcast.id, broadcast.platform_account_id),
                )
        return inserted

    def mark_dispatched(self, broadcast: BroadcastRecord) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update notification_broadcasts
                    set status = 'dispatched', fanout_cursor = null, updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'fanning_out')
                    """,
                    (broadcast.id, broadcast.platform_account_id),
                )

    def checkpoint(self, broadcast: BroadcastRecord, cursor_value: str) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update notification_broadcasts
                    set fanout_cursor = %s, status = 'fanning_out', updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'fanning_out')
                    """,
                    (cursor_value, broadcast.id, broadcast.platform_account_id),
                )

    def _candidates(
        self,
        join: str,
        filter_clause: str,
        join_params: tuple[str, ...],
        broadcast: BroadcastRecord,
        *,
        after: str | None,
        limit: int,
        active_members: bool,
    ) -> list[FanoutCandidate]:
        del active_members
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    f"""
                    select contact.id as contact_id, contact.email_hash as address_hash,
                           contact.status as contact_status, contact.user_id,
                           subscription.status as subscription_status,
                           exists (
                             select 1 from notification_suppressions suppression
                             where suppression.channel = 'email'
                               and suppression.address_hash = contact.email_hash
                           ) as is_suppressed,
                           coalesce(compliance.jurisdiction, 'unknown') as jurisdiction,
                           coalesce(compliance.gdpr_lawful_basis, 'unknown') as gdpr_lawful_basis,
                           coalesce(compliance.casl_consent_type, 'unknown') as casl_consent_type,
                           compliance.casl_implied_consent_expires_at
                    from contacts contact
                    {join}
                    left join contact_compliance compliance on compliance.contact_id = contact.id
                    where contact.platform_account_id = %s
                      and {filter_clause}
                      and (%s::text is null or contact.id > %s)
                    order by contact.id
                    limit %s
                    """,
                    (*join_params, broadcast.platform_account_id, after, after, limit),
                )
                rows = cursor.fetchall()
        return [_candidate_from_row(row) for row in rows]

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class NotificationFanoutHandler:
    def __init__(
        self,
        *,
        repository: FanoutRepository,
        settings: NotificationRuntimeSettings,
        audience_source: AudienceSource | None,
    ) -> None:
        self.repository = repository
        self.settings = settings
        self.audience_source = audience_source

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, object]:
        broadcast_id = envelope.payload.get("broadcast_id")
        if not isinstance(broadcast_id, str) or not broadcast_id:
            raise NotificationFanoutError("NOTIFICATION_BROADCAST_ID_INVALID")
        broadcast = self.repository.load_broadcast(broadcast_id)
        if broadcast is None:
            raise NotificationFanoutError("NOTIFICATION_BROADCAST_NOT_FOUND")
        envelope.account_context.require_platform_account(broadcast.platform_account_id)
        if broadcast.status in {"cancelled", "dispatched", "failed"}:
            return {"broadcast_id": broadcast.id, "status": broadcast.status}
        if "email" not in broadcast.channels:
            raise NotificationFanoutError("NOTIFICATION_CHANNEL_NOT_SUPPORTED")

        total = 0
        if broadcast.list_kind == "system":
            if self.audience_source is None:
                raise NotificationFanoutError("SUPABASE_AUDIENCE_NOT_CONFIGURED")
            total += self._system_members(broadcast)
            total += self._system_contacts(broadcast)
        else:
            total += self._custom_contacts(broadcast)
        self.repository.mark_dispatched(broadcast)
        return {"broadcast_id": broadcast.id, "status": "dispatched", "created": total}

    def _system_members(self, broadcast: BroadcastRecord) -> int:
        if broadcast.fanout_cursor and broadcast.fanout_cursor.startswith("contacts:"):
            return 0
        after = _cursor_value(broadcast.fanout_cursor, "members")
        created = 0
        while True:
            members = self.audience_source.list_members(  # type: ignore[union-attr]
                broadcast.platform_account_id,
                after=after,
                limit=self.settings.fanout_page_size,
            )
            if not members:
                return created
            candidates = [
                self.repository.upsert_system_member(broadcast, member)
                for member in members
            ]
            created += self.repository.materialize(
                broadcast, candidates, settings=self.settings
            )
            self.repository.checkpoint(broadcast, f"members:{members[-1].user_id}")
            if len(members) < self.settings.fanout_page_size:
                self.repository.checkpoint(broadcast, "contacts:")
                return created
            after = members[-1].user_id

    def _system_contacts(self, broadcast: BroadcastRecord) -> int:
        return self._contacts(
            lambda after: self.repository.system_contact_candidates(
                broadcast, after=after, limit=self.settings.fanout_page_size
            ),
            broadcast,
            after=_cursor_value(broadcast.fanout_cursor, "contacts"),
            cursor_prefix="contacts",
        )

    def _custom_contacts(self, broadcast: BroadcastRecord) -> int:
        return self._contacts(
            lambda after: self.repository.custom_candidates(
                broadcast, after=after, limit=self.settings.fanout_page_size
            ),
            broadcast,
            after=broadcast.fanout_cursor,
            cursor_prefix="",
        )

    def _contacts(
        self,
        page,
        broadcast: BroadcastRecord,
        *,
        after: str | None,
        cursor_prefix: str,
    ) -> int:
        created = 0
        while True:
            candidates = page(after)
            if not candidates:
                return created
            created += self.repository.materialize(
                broadcast, candidates, settings=self.settings
            )
            next_cursor = candidates[-1].contact_id
            self.repository.checkpoint(
                broadcast,
                f"{cursor_prefix}:{next_cursor}" if cursor_prefix else next_cursor,
            )
            if len(candidates) < self.settings.fanout_page_size:
                return created
            after = next_cursor


def _candidate_from_row(row: Mapping[str, object]) -> FanoutCandidate:
    return FanoutCandidate(
        contact_id=str(row["contact_id"]),
        address_hash=_optional_string(row.get("address_hash")),
        contact_status=str(row["contact_status"]),
        user_id=_optional_string(row.get("user_id")),
        subscription_status=_optional_string(row.get("subscription_status")),
        is_active_account_member=False,
        is_suppressed=bool(row.get("is_suppressed")),
        jurisdiction=str(row.get("jurisdiction") or "unknown"),
        gdpr_lawful_basis=str(row.get("gdpr_lawful_basis") or "unknown"),
        casl_consent_type=str(row.get("casl_consent_type") or "unknown"),
        casl_implied_consent_expires_at=_datetime_or_none(
            row.get("casl_implied_consent_expires_at")
        ),
    )


def _mapping(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, Mapping) else {}


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _datetime_or_none(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _cursor_value(cursor: str | None, prefix: str) -> str | None:
    if cursor is None:
        return None
    expected_prefix = f"{prefix}:"
    if not cursor.startswith(expected_prefix):
        return None
    value = cursor.removeprefix(expected_prefix)
    return value or None
