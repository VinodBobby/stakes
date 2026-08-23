"""Close pilot gating parity and account-limit gaps.

Revision ID: 202608220002
Revises: 202608220001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608220002"
down_revision: str | None = "202608220001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pilot_enrollments",
        sa.Column(
            "account_limits",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "pilot_enrollments",
        sa.Column(
            "release_gate_evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.create_unique_constraint(
        "pilot_enrollments_account_id_id_key",
        "pilot_enrollments",
        ["platform_account_id", "id"],
    )
    op.create_foreign_key(
        "pilot_enrollment_transitions_account_enrollment_fk",
        "pilot_enrollment_transitions",
        "pilot_enrollments",
        ["platform_account_id", "enrollment_id"],
        ["platform_account_id", "id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint(
        "pilot_enrollment_transitions_account_enrollment_fk",
        "pilot_enrollment_transitions",
        type_="foreignkey",
    )
    op.drop_constraint(
        "pilot_enrollments_account_id_id_key",
        "pilot_enrollments",
        type_="unique",
    )
    op.drop_column("pilot_enrollments", "release_gate_evidence")
    op.drop_column("pilot_enrollments", "account_limits")
