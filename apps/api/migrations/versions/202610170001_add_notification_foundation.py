"""Add the notification foundation tables.

Notification records use application-generated opaque string identifiers.  This
matches the existing application schema and avoids adding a database extension
solely to generate UUIDs.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202610170001"
down_revision: str | Sequence[str] | None = "202608300002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    ]


def _check(name: str, column: str, values: tuple[str, ...]) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} in ({allowed})", name=name)


def upgrade() -> None:
    op.create_table(
        "contacts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("email_normalized", sa.Text(), nullable=True),
        sa.Column("email_hash", sa.String(length=64), nullable=False),
        sa.Column("first_name", sa.String(length=256), nullable=True),
        sa.Column("last_name", sa.String(length=256), nullable=True),
        sa.Column(
            "attributes",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("user_id", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column("source", sa.String(length=32), nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "platform_account_id",
            "email_hash",
            name="contacts_account_email_hash_key",
        ),
        _check(
            "contacts_status_check",
            "status",
            ("active", "unsubscribed_all", "erased"),
        ),
        _check(
            "contacts_source_check",
            "source",
            ("user_sync", "signup_form", "import", "api", "admin"),
        ),
    )
    op.create_index(
        "contacts_account_user_idx",
        "contacts",
        ["platform_account_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id is not null"),
    )

    op.create_table(
        "subscription_lists",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column(
            "public_signup",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("public_id", sa.String(length=128), nullable=True),
        sa.Column(
            "signup_allowed_origins",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "platform_account_id",
            "key",
            name="subscription_lists_account_key",
        ),
        sa.UniqueConstraint("public_id", name="subscription_lists_public_id_key"),
        _check("subscription_lists_kind_check", "kind", ("system", "custom")),
        _check(
            "subscription_lists_category_check",
            "category",
            ("trading_activity", "strategy_alerts", "product", "marketing"),
        ),
        _check("subscription_lists_status_check", "status", ("active", "archived")),
    )
    op.create_index(
        "subscription_lists_account_status_idx",
        "subscription_lists",
        ["platform_account_id", "status"],
    )

    op.create_table(
        "list_subscriptions",
        sa.Column("list_id", sa.String(length=64), nullable=False),
        sa.Column("contact_id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_source", sa.String(length=32), nullable=False),
        sa.Column("subscribed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unsubscribed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["list_id"], ["subscription_lists.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("list_id", "contact_id"),
        _check(
            "list_subscriptions_status_check",
            "status",
            ("pending", "subscribed", "unsubscribed", "cleaned"),
        ),
        _check(
            "list_subscriptions_source_check",
            "last_source",
            (
                "signup_form",
                "import",
                "api",
                "admin",
                "user_settings",
                "preference_center",
                "link_click",
                "one_click",
                "undo",
                "provider",
            ),
        ),
    )
    op.create_index(
        "list_subscriptions_active_idx",
        "list_subscriptions",
        ["list_id", "contact_id"],
        postgresql_where=sa.text("status = 'subscribed'"),
    )

    op.create_table(
        "contact_compliance",
        sa.Column("contact_id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("region_code", sa.String(length=16), nullable=True),
        sa.Column(
            "jurisdiction",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'unknown'"),
        ),
        sa.Column("jurisdiction_source", sa.String(length=16), nullable=True),
        sa.Column(
            "gdpr_lawful_basis",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'unknown'"),
        ),
        sa.Column(
            "casl_consent_type",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'unknown'"),
        ),
        sa.Column("casl_implied_basis", sa.String(length=64), nullable=True),
        sa.Column(
            "casl_implied_consent_started_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "casl_implied_consent_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("contact_id"),
        _check(
            "contact_compliance_jurisdiction_check",
            "jurisdiction",
            ("eu_eea_uk", "ca", "us", "other", "unknown"),
        ),
        _check(
            "contact_compliance_source_check",
            "jurisdiction_source",
            ("declared", "ip_geo", "import", "api", "admin", "user_profile"),
        ),
        _check(
            "contact_compliance_gdpr_basis_check",
            "gdpr_lawful_basis",
            ("consent", "legitimate_interest", "contract", "unknown"),
        ),
        _check(
            "contact_compliance_casl_type_check",
            "casl_consent_type",
            ("express", "implied", "unknown"),
        ),
        _check(
            "contact_compliance_casl_basis_check",
            "casl_implied_basis",
            (
                "existing_business_relationship_purchase",
                "existing_business_relationship_inquiry",
                "conspicuous_publication",
                "business_card",
                "other",
            ),
        ),
    )
    op.create_index(
        "contact_compliance_jurisdiction_idx",
        "contact_compliance",
        ["platform_account_id", "jurisdiction"],
    )
    op.create_index(
        "contact_compliance_casl_expiry_idx",
        "contact_compliance",
        ["casl_implied_consent_expires_at"],
        postgresql_where=sa.text("casl_consent_type = 'implied'"),
    )

    op.create_table(
        "contact_imports",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("list_id", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("file_name", sa.Text(), nullable=False),
        sa.Column("consent_basis", sa.String(length=32), nullable=False),
        sa.Column("consent_description", sa.Text(), nullable=False),
        sa.Column("require_confirmation", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column(
            "cursor", sa.BigInteger(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "counts",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("requested_by_user_id", sa.String(length=64), nullable=False),
        *_timestamps(),
        sa.ForeignKeyConstraint(["list_id"], ["subscription_lists.id"]),
        sa.PrimaryKeyConstraint("id"),
        _check("contact_imports_mode_check", "mode", ("subscribe", "unsubscribe")),
        _check(
            "contact_imports_status_check",
            "status",
            ("queued", "processing", "completed", "failed", "cancelled"),
        ),
    )
    op.create_index(
        "contact_imports_account_status_idx",
        "contact_imports",
        ["platform_account_id", "status", "created_at"],
    )

    op.create_table(
        "contact_import_rows",
        sa.Column("import_id", sa.String(length=64), nullable=False),
        sa.Column("row_number", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("first_name", sa.String(length=256), nullable=True),
        sa.Column("last_name", sa.String(length=256), nullable=True),
        sa.Column(
            "attributes",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("result", sa.String(length=32), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["import_id"], ["contact_imports.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("import_id", "row_number"),
    )
    op.create_index(
        "contact_import_rows_result_idx",
        "contact_import_rows",
        ["import_id", "result", "row_number"],
    )

    op.create_table(
        "notification_broadcasts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("requested_by_user_id", sa.String(length=64), nullable=False),
        sa.Column("service_principal_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("list_id", sa.String(length=64), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("notification_type", sa.String(length=128), nullable=False),
        sa.Column(
            "channels",
            postgresql.ARRAY(sa.String(length=16)),
            nullable=False,
        ),
        sa.Column("audience", _jsonb(), nullable=False),
        sa.Column("content_mode", sa.String(length=16), nullable=False),
        sa.Column("template_key", sa.String(length=128), nullable=True),
        sa.Column("template_data", _jsonb(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("preheader", sa.Text(), nullable=True),
        sa.Column("html_body", sa.Text(), nullable=True),
        sa.Column("text_body", sa.Text(), nullable=True),
        sa.Column("channel_content", _jsonb(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column("fanout_cursor", sa.String(length=256), nullable=True),
        sa.Column(
            "total_recipients",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(["list_id"], ["subscription_lists.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "platform_account_id",
            "idempotency_key",
            name="notification_broadcasts_account_idempotency_key",
        ),
        _check(
            "notification_broadcasts_category_check",
            "category",
            (
                "security",
                "trading_activity",
                "strategy_alerts",
                "product",
                "marketing",
                "subscription",
            ),
        ),
        _check(
            "notification_broadcasts_content_mode_check",
            "content_mode",
            ("template", "html", "message"),
        ),
        _check(
            "notification_broadcasts_status_check",
            "status",
            ("queued", "fanning_out", "dispatched", "cancelled", "failed"),
        ),
    )
    op.create_index(
        "notification_broadcasts_account_created_idx",
        "notification_broadcasts",
        ["platform_account_id", "created_at"],
    )

    op.create_table(
        "notifications",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("broadcast_id", sa.String(length=64), nullable=True),
        sa.Column("service_principal_id", sa.String(length=64), nullable=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("contact_id", sa.String(length=64), nullable=True),
        sa.Column("destination_id", sa.String(length=64), nullable=True),
        sa.Column("list_id", sa.String(length=64), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("notification_type", sa.String(length=128), nullable=False),
        sa.Column("template_key", sa.String(length=128), nullable=True),
        sa.Column(
            "template_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column(
            "data",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["broadcast_id"], ["notification_broadcasts.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["list_id"], ["subscription_lists.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "platform_account_id",
            "dedupe_key",
            name="notifications_account_dedupe_key",
        ),
        _check(
            "notifications_category_check",
            "category",
            (
                "security",
                "trading_activity",
                "strategy_alerts",
                "product",
                "marketing",
                "subscription",
            ),
        ),
    )
    op.create_index(
        "notifications_contact_created_idx",
        "notifications",
        ["contact_id", "created_at"],
    )
    op.create_index(
        "notifications_broadcast_idx",
        "notifications",
        ["broadcast_id"],
        postgresql_where=sa.text("broadcast_id is not null"),
    )
    op.create_index(
        "notifications_service_contact_idx",
        "notifications",
        ["service_principal_id", "contact_id", "created_at"],
        postgresql_where=sa.text("service_principal_id is not null"),
    )

    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("notification_id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("address_hash", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column("provider_message_id", sa.String(length=256), nullable=True),
        sa.Column(
            "attempts", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("last_error_code", sa.String(length=128), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["notification_id"], ["notifications.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "notification_id",
            "channel",
            name="notification_deliveries_notification_channel_key",
        ),
        _check(
            "notification_deliveries_channel_check", "channel", ("email", "sms", "chat")
        ),
        _check(
            "notification_deliveries_status_check",
            "status",
            (
                "pending",
                "sending",
                "sent",
                "failed_retryable",
                "failed_permanent",
                "skipped_unsubscribed",
                "skipped_suppressed",
                "skipped_no_recipient",
                "skipped_cancelled",
                "skipped_rate_limited",
                "skipped_consent_expired",
                "skipped_consent_unknown",
            ),
        ),
    )
    op.create_index(
        "notification_deliveries_unpublished_idx",
        "notification_deliveries",
        ["created_at"],
        postgresql_where=sa.text("published_at is null"),
    )

    op.create_table(
        "notification_suppressions",
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("address_hash", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("channel", "address_hash"),
        _check(
            "notification_suppressions_channel_check",
            "channel",
            ("email", "sms", "chat"),
        ),
        _check(
            "notification_suppressions_reason_check",
            "reason",
            ("hard_bounce", "complaint", "manual", "sms_stop"),
        ),
    )

    op.create_table(
        "subscription_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("contact_id", sa.String(length=64), nullable=False),
        sa.Column("list_id", sa.String(length=64), nullable=True),
        sa.Column("event", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("delivery_id", sa.String(length=64), nullable=True),
        sa.Column("broadcast_id", sa.String(length=64), nullable=True),
        sa.Column("seconds_since_send", sa.Integer(), nullable=True),
        sa.Column(
            "suspected_automated",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("page_url", sa.Text(), nullable=True),
        sa.Column("consent_text_version", sa.String(length=128), nullable=True),
        sa.Column("consent_text_sha256", sa.String(length=64), nullable=True),
        sa.Column("consent_basis", sa.String(length=64), nullable=True),
        sa.Column("consent_description", sa.Text(), nullable=True),
        sa.Column("import_id", sa.String(length=64), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["contact_id"], ["contacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["list_id"], ["subscription_lists.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        _check(
            "subscription_events_event_check",
            "event",
            (
                "subscribed",
                "confirmed",
                "unsubscribed",
                "unsubscribed_all",
                "resubscribed",
                "cleaned",
                "erased",
            ),
        ),
    )
    op.create_index(
        "subscription_events_contact_idx",
        "subscription_events",
        ["contact_id", "occurred_at"],
    )
    op.create_index(
        "subscription_events_broadcast_idx",
        "subscription_events",
        ["broadcast_id", "event"],
        postgresql_where=sa.text("broadcast_id is not null"),
    )


def downgrade() -> None:
    op.drop_table("subscription_events")
    op.drop_table("notification_suppressions")
    op.drop_table("notification_deliveries")
    op.drop_table("notifications")
    op.drop_table("notification_broadcasts")
    op.drop_table("contact_import_rows")
    op.drop_table("contact_imports")
    op.drop_table("contact_compliance")
    op.drop_table("list_subscriptions")
    op.drop_table("subscription_lists")
    op.drop_table("contacts")
