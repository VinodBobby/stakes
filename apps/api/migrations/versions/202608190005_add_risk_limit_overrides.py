"""Persist time-bound, actor-scoped risk limit overrides.

Revision ID: 202608190005
Revises: 202608190004
Create Date: 2026-08-19 14:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608190005"
down_revision: str | Sequence[str] | None = "202608190004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "risk_limit_overrides",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("strategy_id", sa.String(length=160), nullable=False),
        sa.Column(
            "connected_financial_account_id",
            sa.String(length=64),
            nullable=True,
        ),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", sa.String(length=160), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "override_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.CheckConstraint(
            "scope in ('allocation', 'drawdown', 'both')",
            name="risk_limit_overrides_scope_check",
        ),
    )
    op.create_index(
        "risk_limit_overrides_platform_account_idx",
        "risk_limit_overrides",
        ["platform_account_id"],
    )
    op.create_index(
        "risk_limit_overrides_expires_at_idx",
        "risk_limit_overrides",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "risk_limit_overrides_expires_at_idx",
        table_name="risk_limit_overrides",
    )
    op.drop_index(
        "risk_limit_overrides_platform_account_idx",
        table_name="risk_limit_overrides",
    )
    op.drop_table("risk_limit_overrides")
