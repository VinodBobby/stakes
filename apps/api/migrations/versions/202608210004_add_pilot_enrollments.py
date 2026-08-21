"""Add durable release-gated pilot enrollments."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608210004"
down_revision: str | Sequence[str] | None = "202608210003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pilot_enrollments",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "connected_financial_account_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "strategy_version_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "capital_limit_usd",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
        ),
        sa.Column(
            "max_strategy_allocation_pct",
            sa.Numeric(precision=5, scale=2),
            nullable=False,
        ),
        sa.Column("max_drawdown_pct", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("approval_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("activated_by", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "blocker_reason_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("last_transition", sa.String(length=16), nullable=True),
        sa.Column(
            "last_transition_idempotency_key",
            sa.String(length=128),
            nullable=True,
        ),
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
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "platform_account_id",
            "idempotency_key",
            name="pilot_enrollments_account_idempotency_key",
        ),
        sa.CheckConstraint(
            "status in ('pending', 'active', 'expired', 'withdrawn', 'blocked')",
            name="pilot_enrollments_status_check",
        ),
        sa.CheckConstraint(
            "capital_limit_usd > 0",
            name="pilot_enrollments_capital_limit_check",
        ),
        sa.CheckConstraint(
            "max_strategy_allocation_pct >= 0 and max_strategy_allocation_pct <= 10",
            name="pilot_enrollments_allocation_limit_check",
        ),
        sa.CheckConstraint(
            "max_drawdown_pct >= 0 and max_drawdown_pct <= 30",
            name="pilot_enrollments_drawdown_limit_check",
        ),
        sa.CheckConstraint(
            "last_transition in ('activated', 'deactivated', 'expired', 'renewed')",
            name="pilot_enrollments_transition_check",
        ),
    )
    op.create_index(
        "pilot_enrollments_account_status_idx",
        "pilot_enrollments",
        ["platform_account_id", "status", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "pilot_enrollments_account_status_idx",
        table_name="pilot_enrollments",
    )
    op.drop_table("pilot_enrollments")
