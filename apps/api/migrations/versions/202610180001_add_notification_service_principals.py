"""Add account-scoped service principals for notification API callers."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202610180001"
down_revision: str | Sequence[str] | None = "202610170001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "service_principals",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("key_id", sa.String(length=12), nullable=False),
        sa.Column("secret_hash", sa.LargeBinary(length=32), nullable=False),
        sa.Column("previous_secret_hash", sa.LargeBinary(length=32), nullable=True),
        sa.Column(
            "previous_secret_expires_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column(
            "allowed_list_ids", postgresql.ARRAY(sa.String(length=64)), nullable=True
        ),
        sa.Column(
            "allow_security", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "allowed_audience_types",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{user,email,contact,contacts}'::text[]"),
        ),
        sa.Column("allowed_template_keys", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column(
            "allow_raw_html", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "allow_skip_confirmation",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "allowed_destination_ids",
            postgresql.ARRAY(sa.String(length=64)),
            nullable=True,
        ),
        sa.Column(
            "rate_limit_per_minute",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("60"),
        ),
        sa.Column(
            "daily_recipient_quota",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1000"),
        ),
        sa.Column(
            "per_recipient_hourly_cap",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("5"),
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now() + interval '90 days'"),
        ),
        sa.Column("created_by_user_id", sa.String(length=64), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_id", name="service_principals_key_id_key"),
        sa.CheckConstraint(
            "status in ('active', 'paused', 'revoked')",
            name="service_principals_status_check",
        ),
    )
    op.create_index(
        "service_principals_account_status_idx",
        "service_principals",
        ["platform_account_id", "status"],
    )
    op.create_foreign_key(
        "notification_broadcasts_service_principal_id_fkey",
        "notification_broadcasts",
        "service_principals",
        ["service_principal_id"],
        ["id"],
    )
    op.create_foreign_key(
        "notifications_service_principal_id_fkey",
        "notifications",
        "service_principals",
        ["service_principal_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "notifications_service_principal_id_fkey", "notifications", type_="foreignkey"
    )
    op.drop_constraint(
        "notification_broadcasts_service_principal_id_fkey",
        "notification_broadcasts",
        type_="foreignkey",
    )
    op.drop_index(
        "service_principals_account_status_idx", table_name="service_principals"
    )
    op.drop_table("service_principals")
