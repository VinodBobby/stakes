"""Scope worker job request-key idempotency by platform account.

Revision ID: 202608230001
Revises: 202608220002
Create Date: 2026-08-23 10:45:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "202608230001"
down_revision: str | Sequence[str] | None = "202608220002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("worker_jobs_request_key_idx", table_name="worker_jobs")
    op.drop_constraint(
        "worker_jobs_request_key_key",
        "worker_jobs",
        type_="unique",
    )
    op.create_unique_constraint(
        "worker_jobs_platform_account_request_key_key",
        "worker_jobs",
        ["platform_account_id", "request_key"],
    )
    op.create_index(
        "worker_jobs_request_key_idx",
        "worker_jobs",
        ["platform_account_id", "request_key"],
    )


def downgrade() -> None:
    duplicate_key = op.get_bind().execute(
        sa.text(
            """
            select request_key
            from worker_jobs
            where request_key is not null
            group by request_key
            having count(distinct platform_account_id) > 1
            limit 1
            """
        )
    ).scalar()
    if duplicate_key is not None:
        raise RuntimeError(
            "Cannot downgrade worker job request-key scope while cross-account "
            "duplicates exist. Restore the pre-migration backup with "
            "infra/scripts/rollback.sh before starting an older worker image."
        )

    op.drop_index("worker_jobs_request_key_idx", table_name="worker_jobs")
    op.drop_constraint(
        "worker_jobs_platform_account_request_key_key",
        "worker_jobs",
        type_="unique",
    )
    op.create_unique_constraint(
        "worker_jobs_request_key_key",
        "worker_jobs",
        ["request_key"],
    )
    op.create_index(
        "worker_jobs_request_key_idx",
        "worker_jobs",
        ["request_key"],
    )
