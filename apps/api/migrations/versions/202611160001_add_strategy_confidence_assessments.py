"""Store append-only strategy evidence assessments.

Revision ID: 202611160001
Revises: 202611150001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202611160001"
down_revision: str | Sequence[str] | None = "202611150001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "strategy_confidence_assessments",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("platform_account_id", sa.String(64), nullable=False),
        sa.Column("strategy_id", sa.String(128), nullable=False),
        sa.Column("strategy_version_id", sa.String(128), nullable=False),
        sa.Column("assessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("assessment", postgresql.JSONB(), nullable=False),
    )
    op.create_index(
        "strategy_confidence_assessments_history_idx",
        "strategy_confidence_assessments",
        ["platform_account_id", "strategy_id", "assessed_at", "id"],
    )
    op.execute("""
        create function strategy_confidence_assessments_immutable()
        returns trigger language plpgsql as $$
        begin
          raise exception 'strategy confidence assessments are immutable';
        end;
        $$
    """)
    op.execute("""
        create trigger strategy_confidence_assessments_immutable
        before update on strategy_confidence_assessments
        for each row execute function strategy_confidence_assessments_immutable()
    """)


def downgrade() -> None:
    op.execute(
        "drop trigger strategy_confidence_assessments_immutable "
        "on strategy_confidence_assessments"
    )
    op.execute("drop function strategy_confidence_assessments_immutable()")
    op.drop_index(
        "strategy_confidence_assessments_history_idx",
        table_name="strategy_confidence_assessments",
    )
    op.drop_table("strategy_confidence_assessments")
