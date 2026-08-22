"""Add durable pilot enrollment transition and audit replay ledger."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608220001"
down_revision: str | Sequence[str] | None = "202608210004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pilot_enrollment_transitions",
        sa.Column("id", sa.String(length=80), nullable=False),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("enrollment_id", sa.String(length=64), nullable=False),
        sa.Column("transition", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("audit_event_id", sa.String(length=64), nullable=False),
        sa.Column("audit_recorded", sa.Boolean(), nullable=False),
        sa.Column(
            "audit_payload",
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
            "enrollment_id",
            "transition",
            "idempotency_key",
            name="pilot_enrollment_transitions_idempotency_key",
        ),
        sa.ForeignKeyConstraint(
            ["enrollment_id"],
            ["pilot_enrollments.id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "pilot_enrollment_transitions_account_idx",
        "pilot_enrollment_transitions",
        ["platform_account_id", "enrollment_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "pilot_enrollment_transitions_account_idx",
        table_name="pilot_enrollment_transitions",
    )
    op.drop_table("pilot_enrollment_transitions")
