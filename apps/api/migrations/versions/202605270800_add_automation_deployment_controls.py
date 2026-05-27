"""Add automation deployment controls.

Revision ID: 202605270800
Revises: 202605270730
Create Date: 2026-05-27 08:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202605270800"
down_revision: str | Sequence[str] | None = "202605270730"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "automation_deployments",
        sa.Column(
            "mode",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'supervised'"),
        ),
    )
    op.add_column(
        "automation_deployments",
        sa.Column(
            "schedule",
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'manual'"),
        ),
    )
    op.add_column(
        "automation_deployments",
        sa.Column(
            "caps",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_check_constraint(
        "automation_deployments_mode_check",
        "automation_deployments",
        "mode in ('supervised', 'automatic')",
    )
    op.create_index(
        "automation_deployments_schedule_idx",
        "automation_deployments",
        ["status", "schedule"],
    )


def downgrade() -> None:
    op.drop_index(
        "automation_deployments_schedule_idx",
        table_name="automation_deployments",
    )
    op.drop_constraint(
        "automation_deployments_mode_check",
        "automation_deployments",
        type_="check",
    )
    op.drop_column("automation_deployments", "caps")
    op.drop_column("automation_deployments", "schedule")
    op.drop_column("automation_deployments", "mode")
