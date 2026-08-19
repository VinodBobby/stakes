"""Add versioned strategy policy and lifecycle history.

Revision ID: 202608190003
Revises: 202608190002
Create Date: 2026-08-19 07:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608190003"
down_revision: str | Sequence[str] | None = "202608190002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def now() -> sa.TextClause:
    return sa.text("now()")


def lifecycle_check(name: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        "lifecycle_status in "
        "('draft', 'review', 'approved', 'pilot', 'active', 'paused', 'retired')",
        name=name,
    )


def upgrade() -> None:
    op.create_table(
        "strategy_policy_versions",
        sa.Column("id", sa.String(length=96), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("strategy_id", sa.String(length=160), nullable=False),
        sa.Column("strategy_version_id", sa.String(length=160), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column(
            "lifecycle_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'draft'"),
        ),
        sa.Column("policy", jsonb(), nullable=False),
        sa.Column("owner_user_id", sa.String(length=160), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.UniqueConstraint(
            "platform_account_id",
            "strategy_id",
            "policy_version",
            name="strategy_policy_versions_account_strategy_version_key",
        ),
        lifecycle_check("strategy_policy_versions_lifecycle_check"),
    )
    op.create_index(
        "strategy_policy_versions_account_strategy_idx",
        "strategy_policy_versions",
        ["platform_account_id", "strategy_id", "policy_version"],
    )

    op.create_table(
        "strategy_policy_events",
        sa.Column("id", sa.String(length=96), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("strategy_id", sa.String(length=160), nullable=False),
        sa.Column("strategy_version_id", sa.String(length=160), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("event_payload", jsonb(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.CheckConstraint(
            "event_type in ('created', 'lifecycle_changed', 'policy_revised')",
            name="strategy_policy_events_type_check",
        ),
    )
    op.create_index(
        "strategy_policy_events_account_strategy_idx",
        "strategy_policy_events",
        ["platform_account_id", "strategy_id", "policy_version"],
    )


def downgrade() -> None:
    op.drop_index(
        "strategy_policy_events_account_strategy_idx",
        table_name="strategy_policy_events",
    )
    op.drop_table("strategy_policy_events")
    op.drop_index(
        "strategy_policy_versions_account_strategy_idx",
        table_name="strategy_policy_versions",
    )
    op.drop_table("strategy_policy_versions")
