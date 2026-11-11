"""Store plan outcomes and setup calibration aggregates.

``plan_outcomes`` holds one immutable row per closed trade plan. Aggregates
live in the ``setup_calibration`` table rather than a SQL view: backtest
priors from LEAN runs have no outcome rows to aggregate, and live and backtest
rows must share one shape while staying separate by ``source``. The outcome
tracker recomputes the account's live rows after each run.

Revision ID: 202611140001
Revises: 202611130001
Create Date: 2026-11-14 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202611140001"
down_revision: str | Sequence[str] | None = "202611130001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRICE = sa.Numeric(20, 6)
RATIO = sa.Numeric(12, 4)
SETUP_TYPES_CHECK = "setup_type in ('breakout_base', 'pullback_trend', 'reclaim')"


def now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "plan_outcomes",
        sa.Column(
            "plan_id",
            sa.String(length=128),
            sa.ForeignKey("trade_plans.id"),
            primary_key=True,
        ),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("supabase_user_id", sa.String(length=64), nullable=True),
        sa.Column("supabase_profile_id", sa.String(length=64), nullable=True),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("setup_type", sa.String(length=32), nullable=False),
        sa.Column("regime_at_entry", sa.String(length=32), nullable=False),
        sa.Column("entry_session", sa.Date(), nullable=True),
        sa.Column("entry_price", PRICE, nullable=False),
        sa.Column("exit_price", PRICE, nullable=True),
        sa.Column("exit_reason", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("mfe_pct", RATIO, nullable=True),
        sa.Column("mae_pct", RATIO, nullable=True),
        sa.Column("mfe_r", RATIO, nullable=True),
        sa.Column("mae_r", RATIO, nullable=True),
        sa.Column("sessions_held", sa.Integer(), nullable=False),
        sa.Column("ambiguous_bar", sa.Boolean(), nullable=False),
        sa.Column("closed_session", sa.Date(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("parameters_version", sa.Integer(), nullable=False),
        sa.Column("bars_snapshot_hash", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.CheckConstraint(SETUP_TYPES_CHECK, name="plan_outcomes_setup_type_check"),
        sa.CheckConstraint(
            "outcome in ('t1_hit', 't2_hit', 'stopped', 'expired', 'abandoned')",
            name="plan_outcomes_outcome_check",
        ),
        sa.CheckConstraint(
            "sessions_held >= 0", name="plan_outcomes_sessions_held_check"
        ),
        sa.CheckConstraint(
            "(entry_session is null) = (mfe_pct is null)"
            " and (mfe_pct is null) = (mae_pct is null)"
            " and (mfe_pct is null) = (mfe_r is null)"
            " and (mfe_pct is null) = (mae_r is null)",
            name="plan_outcomes_excursions_check",
        ),
    )
    op.create_index(
        "plan_outcomes_calibration_idx",
        "plan_outcomes",
        [
            "platform_account_id",
            "setup_type",
            "regime_at_entry",
            "parameters_version",
            "closed_session",
        ],
    )
    op.execute(
        sa.text(
            """
            create function plan_outcomes_immutable()
            returns trigger
            language plpgsql
            as $$
            begin
              raise exception 'plan_outcomes rows are immutable';
            end;
            $$
            """
        )
    )
    op.execute(
        sa.text(
            """
            create trigger plan_outcomes_immutable
            before update on plan_outcomes
            for each row execute function plan_outcomes_immutable()
            """
        )
    )

    op.create_table(
        "setup_calibration",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("setup_type", sa.String(length=32), nullable=False),
        sa.Column("regime_at_entry", sa.String(length=32), nullable=False),
        sa.Column("parameters_version", sa.Integer(), nullable=False),
        sa.Column("window_days", sa.Integer(), nullable=True),
        sa.Column("window_start", sa.Date(), nullable=True),
        sa.Column("window_end", sa.Date(), nullable=True),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("entered_n", sa.Integer(), nullable=False),
        sa.Column("fill_rate", RATIO, nullable=False),
        sa.Column("t1_before_stop_rate", RATIO, nullable=False),
        sa.Column("stop_rate", RATIO, nullable=False),
        sa.Column("expired_unfilled_rate", RATIO, nullable=False),
        sa.Column("horizon_expiry_rate", RATIO, nullable=False),
        sa.Column("abandoned_rate", RATIO, nullable=False),
        sa.Column("median_mfe_pct", RATIO, nullable=True),
        sa.Column("median_mae_pct", RATIO, nullable=True),
        sa.Column("median_mfe_r", RATIO, nullable=True),
        sa.Column("median_mae_r", RATIO, nullable=True),
        sa.Column(
            "outcome_counts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "backtest_reference",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(source = 'live' and platform_account_id is not null"
            " and backtest_reference is null)"
            " or (source = 'backtest' and platform_account_id is null"
            " and backtest_reference is not null)",
            name="setup_calibration_source_check",
        ),
        sa.CheckConstraint(
            SETUP_TYPES_CHECK, name="setup_calibration_setup_type_check"
        ),
        sa.CheckConstraint("n > 0", name="setup_calibration_n_check"),
        sa.CheckConstraint(
            "entered_n >= 0 and entered_n <= n",
            name="setup_calibration_entered_n_check",
        ),
    )
    op.create_index(
        "setup_calibration_live_key",
        "setup_calibration",
        ["platform_account_id", "setup_type", "regime_at_entry", "parameters_version"],
        unique=True,
        postgresql_where=sa.text("source = 'live'"),
    )
    op.create_index(
        "setup_calibration_backtest_key",
        "setup_calibration",
        ["setup_type", "regime_at_entry", "parameters_version"],
        unique=True,
        postgresql_where=sa.text("source = 'backtest'"),
    )


def downgrade() -> None:
    op.drop_index("setup_calibration_backtest_key", table_name="setup_calibration")
    op.drop_index("setup_calibration_live_key", table_name="setup_calibration")
    op.drop_table("setup_calibration")
    op.execute(sa.text("drop trigger plan_outcomes_immutable on plan_outcomes"))
    op.execute(sa.text("drop function plan_outcomes_immutable()"))
    op.drop_index("plan_outcomes_calibration_idx", table_name="plan_outcomes")
    op.drop_table("plan_outcomes")
