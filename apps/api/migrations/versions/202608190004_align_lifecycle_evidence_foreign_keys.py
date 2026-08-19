"""Align evidence persistence with versioned strategy policies.

Revision ID: 202608190004
Revises: 202608190003
Create Date: 2026-08-19 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "202608190004"
down_revision: str | Sequence[str] | None = "202608190003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Lifecycle execution versions are immutable IDs stored in the policy JSON.
    # They do not have rows in the legacy strategy_versions table.
    op.drop_constraint(
        "backtest_runs_strategy_version_id_fkey",
        "backtest_runs",
        type_="foreignkey",
    )
    op.drop_constraint(
        "evaluation_scorecards_strategy_version_id_fkey",
        "evaluation_scorecards",
        type_="foreignkey",
    )


def downgrade() -> None:
    op.create_foreign_key(
        "evaluation_scorecards_strategy_version_id_fkey",
        "evaluation_scorecards",
        "strategy_versions",
        ["strategy_version_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "backtest_runs_strategy_version_id_fkey",
        "backtest_runs",
        "strategy_versions",
        ["strategy_version_id"],
        ["id"],
        ondelete="CASCADE",
    )
