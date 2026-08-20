"""Persist scheduled automation cycle lifecycle records.

Revision ID: 202608200001
Revises: 202608190005
Create Date: 2026-08-20 01:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608200001"
down_revision: str | Sequence[str] | None = "202608190005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "automation_cycles",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("supabase_user_id", sa.String(length=64), nullable=True),
        sa.Column("supabase_profile_id", sa.String(length=64), nullable=True),
        sa.Column(
            "automation_deployment_id",
            sa.String(length=64),
            nullable=False,
        ),
        sa.Column("strategy_version_id", sa.String(length=64), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False),
        sa.Column("schedule", sa.String(length=64), nullable=False),
        sa.Column("tick_window", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "input_snapshot",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "decision",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "action",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "result",
            _jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["automation_deployment_id"],
            ["automation_deployments.id"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "environment in ('paper', 'live')",
            name="automation_cycles_environment_check",
        ),
        sa.CheckConstraint(
            "mode in ('supervised', 'automatic')",
            name="automation_cycles_mode_check",
        ),
        sa.CheckConstraint(
            "status in ('queued', 'running', 'completed', 'failed', 'skipped')",
            name="automation_cycles_status_check",
        ),
        sa.UniqueConstraint(
            "automation_deployment_id",
            "tick_window",
            name="automation_cycles_deployment_window_key",
        ),
        sa.UniqueConstraint(
            "idempotency_key",
            name="automation_cycles_idempotency_key",
        ),
    )
    op.create_index(
        "automation_cycles_platform_account_idx",
        "automation_cycles",
        ["platform_account_id"],
    )
    op.create_index(
        "automation_cycles_deployment_idx",
        "automation_cycles",
        ["automation_deployment_id", "queued_at"],
    )
    op.create_index(
        "automation_cycles_status_idx",
        "automation_cycles",
        ["platform_account_id", "status", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "automation_cycles_status_idx",
        table_name="automation_cycles",
    )
    op.drop_index(
        "automation_cycles_deployment_idx",
        table_name="automation_cycles",
    )
    op.drop_index(
        "automation_cycles_platform_account_idx",
        table_name="automation_cycles",
    )
    op.drop_table("automation_cycles")
