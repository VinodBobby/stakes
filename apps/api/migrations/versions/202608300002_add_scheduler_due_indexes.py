"""Index normalized deployment schedules used by the worker scheduler.

Revision ID: 202608300002
Revises: 202608300001
Create Date: 2026-08-30 14:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "202608300002"
down_revision: str | Sequence[str] | None = "202608300001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        create index automation_deployments_due_schedule_idx
        on automation_deployments (
          status,
          environment,
          lower(btrim(schedule))
        )
        """
    )


def downgrade() -> None:
    op.execute("drop index automation_deployments_due_schedule_idx")
