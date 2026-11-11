"""Store market regime snapshots and per-account daily scan runs.

Revision ID: 202611130001
Revises: 202611120001
Create Date: 2026-11-13 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202611130001"
down_revision: str | Sequence[str] | None = "202611120001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRICE = sa.Numeric(20, 6)
RATIO = sa.Numeric(20, 6)
REGIMES = ("risk_on", "neutral", "risk_off")
SCAN_STATUSES = ("queued", "running", "completed", "failed")


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def now() -> sa.TextClause:
    return sa.text("now()")


def allowed(column: str, values: Sequence[str], name: str) -> sa.CheckConstraint:
    listed = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} in ({listed})", name=name)


def upgrade() -> None:
    op.create_table(
        "market_regime_snapshots",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=True),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("feed", sa.String(length=16), nullable=False),
        sa.Column("spy_close", PRICE, nullable=True),
        sa.Column("spy_sma_50", PRICE, nullable=True),
        sa.Column("spy_sma_200", PRICE, nullable=True),
        sa.Column("breadth_above_sma50_pct", RATIO, nullable=True),
        sa.Column("breadth_symbols", sa.Integer(), nullable=False),
        sa.Column("breadth_excluded_null_sma50", sa.Integer(), nullable=False),
        sa.Column("spy_realized_vol_20", RATIO, nullable=True),
        sa.Column("spy_vol_percentile_252", RATIO, nullable=True),
        sa.Column("regime", sa.String(length=16), nullable=False),
        sa.Column("inputs_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "missing_inputs",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("regime_version", sa.Integer(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        allowed("regime", REGIMES, "market_regime_snapshots_regime_check"),
        allowed("feed", ("iex", "sip", "static"), "market_regime_snapshots_feed_check"),
        sa.CheckConstraint(
            "breadth_symbols >= 0 and breadth_excluded_null_sma50 >= 0",
            name="market_regime_snapshots_breadth_counts_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(missing_inputs) = 'array'",
            name="market_regime_snapshots_missing_inputs_check",
        ),
    )
    op.create_index(
        "market_regime_snapshots_shared_key",
        "market_regime_snapshots",
        ["feed", "session_date"],
        unique=True,
        postgresql_where=sa.text("platform_account_id is null"),
    )
    op.create_index(
        "market_regime_snapshots_account_key",
        "market_regime_snapshots",
        ["platform_account_id", "feed", "session_date"],
        unique=True,
        postgresql_where=sa.text("platform_account_id is not null"),
    )

    op.create_table(
        "scan_runs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("supabase_user_id", sa.String(length=64), nullable=True),
        sa.Column("supabase_profile_id", sa.String(length=64), nullable=True),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("universe_id", sa.String(length=64), nullable=False),
        sa.Column("universe_size", sa.Integer(), nullable=True),
        sa.Column(
            "universe_sources",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("feed", sa.String(length=16), nullable=True),
        sa.Column("regime", sa.String(length=16), nullable=True),
        sa.Column("regime_inputs_hash", sa.String(length=64), nullable=True),
        sa.Column("max_finalists", sa.Integer(), nullable=False),
        sa.Column(
            "filter_overrides",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "filters",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("match_count", sa.Integer(), nullable=True),
        sa.Column(
            "exclusions",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "candidates",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "finalists",
            postgresql.ARRAY(sa.String(length=32)),
            nullable=False,
            server_default=sa.text("'{}'::varchar[]"),
        ),
        sa.Column(
            "fan_out",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("requested_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("job_id", sa.String(length=128), nullable=True),
        sa.Column("request_key", sa.String(length=256), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        allowed("status", SCAN_STATUSES, "scan_runs_status_check"),
        sa.CheckConstraint(
            "regime is null or regime in "
            "('risk_on', 'neutral', 'risk_off', 'not_configured')",
            name="scan_runs_regime_check",
        ),
        sa.CheckConstraint(
            "max_finalists between 1 and 25",
            name="scan_runs_max_finalists_check",
        ),
        sa.CheckConstraint(
            "match_count is null or match_count >= 0",
            name="scan_runs_match_count_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(exclusions) = 'array' "
            "and jsonb_typeof(candidates) = 'array' "
            "and jsonb_typeof(fan_out) = 'array'",
            name="scan_runs_json_arrays_check",
        ),
        sa.CheckConstraint(
            "status <> 'completed' or (completed_at is not null "
            "and match_count is not null and universe_size is not null)",
            name="scan_runs_completed_check",
        ),
    )
    op.create_index(
        "scan_runs_account_session_idx",
        "scan_runs",
        [
            "platform_account_id",
            sa.text("session_date desc"),
            sa.text("created_at desc"),
        ],
    )
    op.create_index(
        "scan_runs_platform_account_idx",
        "scan_runs",
        ["platform_account_id"],
    )
    op.create_index("trade_plans_scan_run_idx", "trade_plans", ["scan_run_id"])


def downgrade() -> None:
    op.drop_index("trade_plans_scan_run_idx", table_name="trade_plans")
    op.drop_index("scan_runs_platform_account_idx", table_name="scan_runs")
    op.drop_index("scan_runs_account_session_idx", table_name="scan_runs")
    op.drop_table("scan_runs")
    op.drop_index(
        "market_regime_snapshots_account_key",
        table_name="market_regime_snapshots",
    )
    op.drop_index(
        "market_regime_snapshots_shared_key",
        table_name="market_regime_snapshots",
    )
    op.drop_table("market_regime_snapshots")
