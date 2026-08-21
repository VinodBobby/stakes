"""Scope paper-order primary identity to the platform account.

Revision ID: 202608210003
Revises: 202608210002
Create Date: 2026-08-21 19:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "202608210003"
down_revision: str | Sequence[str] | None = "202608210002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("paper_orders_pkey", "paper_orders", type_="primary")
    op.create_primary_key(
        "paper_orders_pkey",
        "paper_orders",
        ["platform_account_id", "id"],
    )


def downgrade() -> None:
    op.drop_constraint("paper_orders_pkey", "paper_orders", type_="primary")
    op.create_primary_key("paper_orders_pkey", "paper_orders", ["id"])
