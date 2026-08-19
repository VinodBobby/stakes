"""Persist portfolio sync start times for monotonic refresh ordering.

Revision ID: 202608190002
Revises: 202608190001
Create Date: 2026-08-19 05:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "202608190002"
down_revision: str | Sequence[str] | None = "202608190001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "portfolio_snapshots",
        sa.Column("sync_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "portfolio_snapshots_platform_sync_started_idx",
        "portfolio_snapshots",
        ["platform_account_id", "sync_started_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "portfolio_snapshots_platform_sync_started_idx",
        table_name="portfolio_snapshots",
    )
    op.drop_column("portfolio_snapshots", "sync_started_at")
