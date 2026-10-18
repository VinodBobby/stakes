# ruff: noqa: E501

"""Resumable contact-import processing without putting addresses on Redis."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_notifications.compliance import (
    implied_consent_expiry,
    jurisdiction_for_country,
    normalize_country_code,
    normalize_region_code,
)
from stakes_notifications.contacts import (
    ContactValueError,
    email_hash,
    new_id,
    normalize_email,
)
from stakes_notifications.events import SubscriptionEvent
from stakes_notifications.subscriptions import (
    SubscribeActor,
    subscribe_decision,
)
from stakes_runtime.database import PostgresConnectionPool

from app.jobs import WorkerJobEnvelope

_IMPORT_PAGE_SIZE = 1_000


class ContactImportError(RuntimeError):
    retryable = False


@dataclass(frozen=True)
class ContactImport:
    id: str
    platform_account_id: str
    list_id: str
    mode: str
    require_confirmation: bool
    status: str
    cursor: int
    requested_by_user_id: str
    consent_basis: str
    consent_description: str


@dataclass(frozen=True)
class ImportRow:
    row_number: int
    email: str | None
    first_name: str | None
    last_name: str | None
    attributes: dict[str, object]


class ContactImportRepository(Protocol):
    def load_import(self, import_id: str) -> ContactImport | None: ...

    def process_page(self, contact_import: ContactImport, *, limit: int) -> int: ...

    def complete(self, contact_import: ContactImport) -> None: ...


class PostgresContactImportRepository:
    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
        confirmation_daily_cap: int = 1_000,
    ) -> None:
        self.database_url = database_url
        self.pool = pool
        self.confirmation_daily_cap = confirmation_daily_cap

    def load_import(self, import_id: str) -> ContactImport | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select id, platform_account_id, list_id, mode, require_confirmation,
                           status, cursor, requested_by_user_id, consent_basis,
                           consent_description
                    from contact_imports
                    where id = %s
                    """,
                    (import_id,),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        return ContactImport(
            id=str(row["id"]),
            platform_account_id=str(row["platform_account_id"]),
            list_id=str(row["list_id"]),
            mode=str(row["mode"]),
            require_confirmation=bool(row["require_confirmation"]),
            status=str(row["status"]),
            cursor=int(row["cursor"]),
            requested_by_user_id=str(row["requested_by_user_id"]),
            consent_basis=str(row["consent_basis"]),
            consent_description=str(row["consent_description"]),
        )

    def process_page(self, contact_import: ContactImport, *, limit: int) -> int:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    select cursor, status, counts
                    from contact_imports
                    where id = %s and platform_account_id = %s
                    for update
                    """,
                    (contact_import.id, contact_import.platform_account_id),
                )
                state = cursor.fetchone()
                if state is None or state["status"] not in {"queued", "processing"}:
                    return 0
                current_cursor = int(state["cursor"])
                aggregate_counts = {
                    key: int(value)
                    for key, value in _mapping(state.get("counts")).items()
                    if isinstance(key, str)
                    and isinstance(value, int | str)
                    and str(value).isdigit()
                }
                cursor.execute(
                    """
                    select row_number, email, first_name, last_name, attributes,
                           result, reason
                    from contact_import_rows
                    where import_id = %s and row_number > %s
                    order by row_number
                    limit %s
                    """,
                    (contact_import.id, current_cursor, limit),
                )
                rows = cursor.fetchall()
                if not rows:
                    return 0
                cursor.execute(
                    """
                    update contact_imports
                    set status = 'processing', updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'processing')
                    """,
                    (contact_import.id, contact_import.platform_account_id),
                )
                for value in rows:
                    row = ImportRow(
                        row_number=int(value["row_number"]),
                        email=value["email"]
                        if isinstance(value.get("email"), str)
                        else None,
                        first_name=(
                            value["first_name"]
                            if isinstance(value.get("first_name"), str)
                            else None
                        ),
                        last_name=(
                            value["last_name"]
                            if isinstance(value.get("last_name"), str)
                            else None
                        ),
                        attributes=_mapping(value.get("attributes")),
                    )
                    if value.get("result") == "invalid":
                        result = "invalid"
                        reason = value.get("reason")
                    else:
                        result, reason = self._apply_row(cursor, contact_import, row)
                    aggregate_counts[result] = aggregate_counts.get(result, 0) + 1
                    cursor.execute(
                        """
                        update contact_import_rows
                        set result = %s, reason = %s
                        where import_id = %s and row_number = %s
                        """,
                        (result, reason, contact_import.id, row.row_number),
                    )
                next_cursor = int(rows[-1]["row_number"])
                cursor.execute(
                    """
                    update contact_imports
                    set cursor = %s,
                        counts = counts || %s,
                        updated_at = now()
                    where id = %s and platform_account_id = %s
                    """,
                    (
                        next_cursor,
                        Jsonb(aggregate_counts),
                        contact_import.id,
                        contact_import.platform_account_id,
                    ),
                )
        return len(rows)

    def complete(self, contact_import: ContactImport) -> None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    update contact_imports
                    set status = 'completed', updated_at = now()
                    where id = %s
                      and platform_account_id = %s
                      and status in ('queued', 'processing')
                    """,
                    (contact_import.id, contact_import.platform_account_id),
                )

    def _apply_row(
        self,
        cursor: object,
        contact_import: ContactImport,
        row: ImportRow,
    ) -> tuple[str, str | None]:
        if not row.email:
            return "invalid", "Email is required."
        try:
            normalized = normalize_email(row.email)
        except ContactValueError as error:
            return "invalid", str(error)
        digest = email_hash(normalized)
        attributes = dict(row.attributes)
        compliance = _mapping(attributes.pop("_notification_compliance", None))
        cursor.execute(
            """
            select id, status
            from contacts
            where platform_account_id = %s and email_hash = %s
            """,
            (contact_import.platform_account_id, digest),
        )
        existing = cursor.fetchone()
        if contact_import.mode == "unsubscribe":
            if existing is None:
                contact_id = new_id()
                cursor.execute(
                    """
                    insert into contacts (
                      id, platform_account_id, email, email_normalized, email_hash,
                      attributes, status, source
                    )
                    values (%s, %s, %s, %s, %s, '{}'::jsonb, 'active', 'import')
                    """,
                    (
                        contact_id,
                        contact_import.platform_account_id,
                        normalized,
                        normalized,
                        digest,
                    ),
                )
            else:
                contact_id = str(existing["id"])
            cursor.execute(
                """
                insert into list_subscriptions (
                  list_id, contact_id, platform_account_id, status, last_source,
                  unsubscribed_at
                )
                values (%s, %s, %s, 'unsubscribed', 'import', now())
                on conflict (list_id, contact_id) do update
                set status = 'unsubscribed', last_source = 'import',
                    unsubscribed_at = now(), updated_at = now()
                """,
                (
                    contact_import.list_id,
                    contact_id,
                    contact_import.platform_account_id,
                ),
            )
            _insert_event(
                cursor,
                SubscriptionEvent(
                    platform_account_id=contact_import.platform_account_id,
                    contact_id=contact_id,
                    list_id=contact_import.list_id,
                    event="unsubscribed",
                    source="import",
                    import_id=contact_import.id,
                ),
            )
            return "unsubscribed", None

        current_status = existing["status"] if existing is not None else None
        if current_status in {"unsubscribed_all", "erased"}:
            return "previously_unsubscribed", "Contact previously opted out."
        if existing is None:
            contact_id = new_id()
            cursor.execute(
                """
                insert into contacts (
                  id, platform_account_id, email, email_normalized, email_hash,
                  first_name, last_name, attributes, status, source
                )
                values (%s, %s, %s, %s, %s, %s, %s, %s, 'active', 'import')
                """,
                (
                    contact_id,
                    contact_import.platform_account_id,
                    normalized,
                    normalized,
                    digest,
                    row.first_name,
                    row.last_name,
                    Jsonb(attributes),
                ),
            )
        else:
            contact_id = str(existing["id"])
            cursor.execute(
                """
                update contacts
                set first_name = coalesce(%s, first_name),
                    last_name = coalesce(%s, last_name),
                    attributes = attributes || %s,
                    updated_at = now()
                where id = %s and platform_account_id = %s
                """,
                (
                    row.first_name,
                    row.last_name,
                    Jsonb(attributes),
                    contact_id,
                    contact_import.platform_account_id,
                ),
            )
        self._upsert_import_compliance(
            cursor,
            platform_account_id=contact_import.platform_account_id,
            contact_id=contact_id,
            compliance=compliance,
        )
        cursor.execute(
            """
            select status from list_subscriptions
            where list_id = %s and contact_id = %s
            """,
            (contact_import.list_id, contact_id),
        )
        existing_subscription = cursor.fetchone()
        decision = subscribe_decision(
            actor=SubscribeActor.IMPORT,
            existing_contact_status=current_status,
            existing_subscription_status=(
                existing_subscription["status"]
                if existing_subscription is not None
                else None
            ),
            require_confirmation=contact_import.require_confirmation,
        )
        if decision.subscription_status is None:
            return decision.result, None
        cursor.execute(
            """
            insert into list_subscriptions (
              list_id, contact_id, platform_account_id, status, last_source,
              subscribed_at, confirmed_at
            )
            values (%s, %s, %s, %s, 'import',
                    case when %s = 'subscribed' then now() else null end,
                    case when %s = 'subscribed' then now() else null end)
            on conflict (list_id, contact_id) do update
            set status = excluded.status, last_source = 'import',
                subscribed_at = case when excluded.status = 'subscribed' then now()
                                    else list_subscriptions.subscribed_at end,
                updated_at = now()
            """,
            (
                contact_import.list_id,
                contact_id,
                contact_import.platform_account_id,
                decision.subscription_status.value,
                decision.subscription_status.value,
                decision.subscription_status.value,
            ),
        )
        _insert_event(
            cursor,
            SubscriptionEvent(
                platform_account_id=contact_import.platform_account_id,
                contact_id=contact_id,
                list_id=contact_import.list_id,
                event="subscribed",
                source="import",
                consent_basis=contact_import.consent_basis,
                consent_description=contact_import.consent_description,
                import_id=contact_import.id,
                ip=_string_or_none(compliance.get("consent_ip")),
                consent_text_sha256=_consent_text_hash(compliance),
            ),
        )
        if decision.send_confirmation:
            self._enqueue_confirmation(cursor, contact_import, contact_id, digest)
        return decision.result, None

    def _upsert_import_compliance(
        self,
        cursor: object,
        *,
        platform_account_id: str,
        contact_id: str,
        compliance: dict[str, object],
    ) -> None:
        if not compliance:
            return
        country_code = normalize_country_code(
            _string_or_none(compliance.get("country_code"))
        )
        region_code = normalize_region_code(
            _string_or_none(compliance.get("region_code")),
            country_code=country_code,
        )
        consent_type = _string_or_none(compliance.get("consent_type")) or "unknown"
        consent_date = _parse_datetime(compliance.get("consent_date"))
        implied_started_at = consent_date if consent_type == "implied" else None
        implied_basis = _string_or_none(compliance.get("implied_consent_basis"))
        implied_expires_at = (
            implied_consent_expiry(consent_date, implied_basis or "other")
            if implied_started_at is not None and consent_date is not None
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
            values (%s, %s, %s, %s, %s, 'import', %s, %s, %s, %s, %s)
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
                _string_or_none(compliance.get("lawful_basis")) or "unknown",
                consent_type,
                implied_basis,
                implied_started_at,
                implied_expires_at,
            ),
        )

    def _enqueue_confirmation(
        self,
        cursor: object,
        contact_import: ContactImport,
        contact_id: str,
        digest: str,
    ) -> None:
        # Serialize the per-account cap across concurrent import jobs.
        cursor.execute(
            "select pg_advisory_xact_lock(hashtext(%s))",
            (contact_import.platform_account_id,),
        )
        cursor.execute(
            """
            select count(*) as count
            from notification_deliveries delivery
            join notifications notification on notification.id = delivery.notification_id
            where delivery.platform_account_id = %s
              and notification.template_key = 'subscription_confirm'
              and delivery.created_at >= date_trunc('day', now())
            """,
            (contact_import.platform_account_id,),
        )
        count_row = cursor.fetchone()
        if (
            count_row is not None
            and int(count_row["count"]) >= self.confirmation_daily_cap
        ):
            return
        notification_id = new_id()
        cursor.execute(
            """
            insert into notifications (
              id, platform_account_id, contact_id, list_id, category,
              notification_type, template_key, dedupe_key
            )
            values (%s, %s, %s, %s, 'subscription', 'subscription.confirm',
                    'subscription_confirm', %s)
            on conflict (platform_account_id, dedupe_key) do nothing
            """,
            (
                notification_id,
                contact_import.platform_account_id,
                contact_id,
                contact_import.list_id,
                f"{contact_import.id}:{contact_id}:subscription_confirm",
            ),
        )
        if cursor.rowcount != 1:
            return
        cursor.execute(
            """
            insert into notification_deliveries (
              id, notification_id, platform_account_id, channel, address_hash
            )
            values (%s, %s, %s, 'email', %s)
            """,
            (new_id(), notification_id, contact_import.platform_account_id, digest),
        )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


class ContactImportHandler:
    def __init__(self, *, repository: ContactImportRepository) -> None:
        self.repository = repository

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, object]:
        import_id = envelope.payload.get("import_id")
        if not isinstance(import_id, str) or not import_id:
            raise ContactImportError("CONTACT_IMPORT_ID_INVALID")
        contact_import = self.repository.load_import(import_id)
        if contact_import is None:
            raise ContactImportError("CONTACT_IMPORT_NOT_FOUND")
        envelope.account_context.require_platform_account(
            contact_import.platform_account_id
        )
        if contact_import.status in {"completed", "cancelled", "failed"}:
            return {"import_id": import_id, "status": contact_import.status}
        processed = 0
        while True:
            size = self.repository.process_page(contact_import, limit=_IMPORT_PAGE_SIZE)
            processed += size
            if size < _IMPORT_PAGE_SIZE:
                self.repository.complete(contact_import)
                return {
                    "import_id": import_id,
                    "status": "completed",
                    "processed": processed,
                }


def _insert_event(cursor: object, event: SubscriptionEvent) -> None:
    values = event.database_values()
    cursor.execute(
        """
        insert into subscription_events (
          platform_account_id, contact_id, list_id, event, source, delivery_id,
          broadcast_id, seconds_since_send, suspected_automated, reason, ip,
          user_agent, page_url, consent_text_version, consent_text_sha256,
          consent_basis, consent_description, import_id, occurred_at
        )
        values (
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


def _mapping(value: object) -> dict[str, object]:
    return dict(value) if isinstance(value, Mapping) else {}


def _string_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _consent_text_hash(compliance: dict[str, object]) -> str | None:
    consent_text = _string_or_none(compliance.get("consent_text"))
    if consent_text is None:
        return None
    return hashlib.sha256(consent_text.encode("utf-8")).hexdigest()
