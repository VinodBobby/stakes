"""Add backtest reproducibility metadata.

Revision ID: 202605270730
Revises: 202605270700
Create Date: 2026-05-27 07:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202605270730"
down_revision: str | Sequence[str] | None = "202605270700"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.add_column(
        "backtest_runs",
        sa.Column("strategy_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "backtest_runs",
        sa.Column("data_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "backtest_runs",
        sa.Column("lean_engine_version", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "backtest_runs",
        sa.Column(
            "parameters",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "backtest_runs",
        sa.Column(
            "reproducibility_manifest",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.create_index(
        "backtest_runs_reproducibility_idx",
        "backtest_runs",
        ["strategy_hash", "data_hash", "lean_engine_version"],
    )


def downgrade() -> None:
    op.drop_index("backtest_runs_reproducibility_idx", table_name="backtest_runs")
    op.drop_column("backtest_runs", "reproducibility_manifest")
    op.drop_column("backtest_runs", "parameters")
    op.drop_column("backtest_runs", "lean_engine_version")
    op.drop_column("backtest_runs", "data_hash")
    op.drop_column("backtest_runs", "strategy_hash")
