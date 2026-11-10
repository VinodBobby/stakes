"""Store reproducible daily market indicator rows.

Revision ID: 202611100001
Revises: 202610180003
Create Date: 2026-11-10 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "202611100001"
down_revision: str | Sequence[str] | None = "202610180003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRICE = sa.Numeric(20, 6)
RATIO = sa.Numeric(20, 6)


def upgrade() -> None:
    op.create_table(
        "market_daily_features",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("feed", sa.String(length=16), nullable=False),
        sa.Column("adjustment", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("close", PRICE, nullable=False),
        sa.Column("sma_20", PRICE, nullable=True),
        sa.Column("sma_50", PRICE, nullable=True),
        sa.Column("sma_200", PRICE, nullable=True),
        sa.Column("atr_14", PRICE, nullable=True),
        sa.Column("atr_pct", RATIO, nullable=True),
        sa.Column("rsi_14", RATIO, nullable=True),
        sa.Column("avg_volume_20", sa.Numeric(24, 4), nullable=True),
        sa.Column("avg_dollar_volume_20", sa.Numeric(28, 4), nullable=True),
        sa.Column("high_52w", PRICE, nullable=True),
        sa.Column("low_52w", PRICE, nullable=True),
        sa.Column("swing_high", PRICE, nullable=True),
        sa.Column("swing_low", PRICE, nullable=True),
        sa.Column("return_20", RATIO, nullable=True),
        sa.Column("return_60", RATIO, nullable=True),
        sa.Column("rs_spy_20", RATIO, nullable=True),
        sa.Column("rs_spy_60", RATIO, nullable=True),
        sa.Column("bars_used", sa.Integer(), nullable=False),
        sa.Column("input_hash", sa.String(length=128), nullable=False),
        sa.Column("feature_version", sa.Integer(), nullable=False),
        sa.Column("provider_request_id", sa.String(length=200), nullable=False),
        sa.Column("data_status", sa.String(length=16), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "data_status in ('fresh', 'stale', 'incomplete', 'missing')",
            name="market_daily_features_data_status_check",
        ),
        sa.CheckConstraint(
            "feed in ('iex', 'sip', 'static')",
            name="market_daily_features_feed_check",
        ),
        sa.CheckConstraint(
            "bars_used > 0",
            name="market_daily_features_bars_used_check",
        ),
    )
    op.create_index(
        "market_daily_features_shared_key",
        "market_daily_features",
        ["provider", "feed", "adjustment", "symbol", "session_date"],
        unique=True,
        postgresql_where=sa.text("platform_account_id is null"),
    )
    op.create_index(
        "market_daily_features_account_key",
        "market_daily_features",
        [
            "platform_account_id",
            "provider",
            "feed",
            "adjustment",
            "symbol",
            "session_date",
        ],
        unique=True,
        postgresql_where=sa.text("platform_account_id is not null"),
    )
    op.create_index(
        "market_daily_features_session_idx",
        "market_daily_features",
        ["session_date"],
    )
    op.create_index(
        "market_daily_features_symbol_session_idx",
        "market_daily_features",
        ["symbol", sa.text("session_date desc")],
    )


def downgrade() -> None:
    op.drop_index(
        "market_daily_features_symbol_session_idx",
        table_name="market_daily_features",
    )
    op.drop_index(
        "market_daily_features_session_idx",
        table_name="market_daily_features",
    )
    op.drop_index(
        "market_daily_features_account_key",
        table_name="market_daily_features",
    )
    op.drop_index(
        "market_daily_features_shared_key",
        table_name="market_daily_features",
    )
    op.drop_table("market_daily_features")
