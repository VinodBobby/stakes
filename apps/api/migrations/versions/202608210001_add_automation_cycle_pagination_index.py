"""Add the account-scoped keyset pagination index for automation cycles.

Revision ID: 202608210001
Revises: 202608200002
Create Date: 2026-08-21 08:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "202608210001"
down_revision: str | Sequence[str] | None = "202608200002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "automation_cycles_platform_account_queued_at_idx",
        "automation_cycles",
        ["platform_account_id", "queued_at", "id"],
        postgresql_using="btree",
    )


def downgrade() -> None:
    op.drop_index(
        "automation_cycles_platform_account_queued_at_idx",
        table_name="automation_cycles",
    )
