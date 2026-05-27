"""Add worker job request keys.

Revision ID: 202605270700
Revises: 202605270630
Create Date: 2026-05-27 07:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "202605270700"
down_revision: str | Sequence[str] | None = "202605270630"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "worker_jobs",
        sa.Column("request_key", sa.String(length=256), nullable=True),
    )
    op.create_unique_constraint(
        "worker_jobs_request_key_key",
        "worker_jobs",
        ["request_key"],
    )
    op.create_index("worker_jobs_request_key_idx", "worker_jobs", ["request_key"])


def downgrade() -> None:
    op.drop_index("worker_jobs_request_key_idx", table_name="worker_jobs")
    op.drop_constraint("worker_jobs_request_key_key", "worker_jobs", type_="unique")
    op.drop_column("worker_jobs", "request_key")
