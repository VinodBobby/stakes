"""Add append-only paper-order recovery events.

Revision ID: 202608210002
Revises: 202608210001
Create Date: 2026-08-21 15:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608210002"
down_revision: str | Sequence[str] | None = "202608210001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "paper_order_recovery_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("recovery_id", sa.String(length=128), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("paper_order_id", sa.String(length=64), nullable=False),
        sa.Column("client_order_id", sa.String(length=128), nullable=False),
        sa.Column("provider_order_id", sa.String(length=128), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_status", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=False),
        sa.Column("source_id", sa.String(length=256), nullable=False),
        sa.Column("source_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_sequence", sa.Integer(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "platform_account_id",
            "recovery_id",
            "event_sequence",
            name="paper_order_recovery_event_sequence_key",
        ),
        sa.CheckConstraint(
            "status in ('open', 'confirmed', 'cancelled', 'resolved')",
            name="paper_order_recovery_status_check",
        ),
        sa.CheckConstraint(
            "provider_status in ("
            "'accepted', 'partially_filled', 'filled', 'rejected', 'cancelled'"
            ")",
            name="paper_order_recovery_provider_status_check",
        ),
    )
    op.create_index(
        "paper_order_recovery_account_idx",
        "paper_order_recovery_events",
        ["platform_account_id", "status", "recovery_id", "event_sequence"],
        postgresql_using="btree",
    )
    op.create_index(
        "paper_order_recovery_paper_order_idx",
        "paper_order_recovery_events",
        ["platform_account_id", "paper_order_id", "event_sequence"],
        postgresql_using="btree",
    )


def downgrade() -> None:
    op.drop_index(
        "paper_order_recovery_paper_order_idx",
        table_name="paper_order_recovery_events",
    )
    op.drop_index(
        "paper_order_recovery_account_idx",
        table_name="paper_order_recovery_events",
    )
    op.drop_table("paper_order_recovery_events")
