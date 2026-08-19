"""Add durable connected-account and portfolio synchronization state.

Revision ID: 202608190001
Revises: 202605270800
Create Date: 2026-08-19 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202608190001"
down_revision: str | Sequence[str] | None = "202605270800"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def now() -> sa.TextClause:
    return sa.text("now()")


def timestamps() -> list[sa.Column]:
    return [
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
    ]


def upgrade() -> None:
    op.create_table(
        "connected_financial_accounts",
        sa.Column("id", sa.String(length=160), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "connected_financial_account_id",
            sa.String(length=160),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("provider_environment", sa.String(length=32), nullable=False),
        sa.Column("provider_account_id", sa.String(length=160), nullable=True),
        sa.Column("nickname", sa.String(length=80), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'paper'"),
        ),
        sa.Column("capabilities", jsonb(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column(
            "sync_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'needs_sync'"),
        ),
        sa.Column("freshness_status", sa.String(length=32), nullable=False),
        sa.Column("reconciliation_status", sa.String(length=32), nullable=False),
        sa.Column("equity", sa.Numeric(20, 6), nullable=False),
        sa.Column("cash", sa.Numeric(20, 6), nullable=False),
        sa.Column("buying_power", sa.Numeric(20, 6), nullable=False),
        sa.Column("last_attempted_refresh_at", sa.DateTime(timezone=True)),
        sa.Column("last_successful_refresh_at", sa.DateTime(timezone=True)),
        sa.Column("sync_error", sa.String(length=160)),
        sa.Column("account_payload", jsonb(), nullable=False),
        *timestamps(),
        sa.UniqueConstraint(
            "platform_account_id",
            "connected_financial_account_id",
            name="connected_financial_accounts_account_key",
        ),
        sa.CheckConstraint(
            "provider_environment in ('paper', 'live_read_only', 'manual')",
            name="connected_financial_accounts_environment_check",
        ),
        sa.CheckConstraint(
            "kind in ('paper', 'live_read_only', 'live_executable')",
            name="connected_financial_accounts_kind_check",
        ),
        sa.CheckConstraint(
            "status in ('active', 'invalid', 'disabled')",
            name="connected_financial_accounts_status_check",
        ),
        sa.CheckConstraint(
            "sync_status in ('synced', 'partial', 'failed', 'needs_sync')",
            name="connected_financial_accounts_sync_status_check",
        ),
        sa.CheckConstraint(
            "freshness_status in ('fresh', 'stale', 'incomplete', 'missing')",
            name="connected_financial_accounts_freshness_check",
        ),
        sa.CheckConstraint(
            "reconciliation_status in ('reconciled', 'unreconciled')",
            name="connected_financial_accounts_reconciliation_check",
        ),
    )
    op.create_index(
        "connected_financial_accounts_platform_idx",
        "connected_financial_accounts",
        ["platform_account_id"],
    )
    op.create_index(
        "connected_financial_accounts_provider_idx",
        "connected_financial_accounts",
        ["provider", "provider_environment"],
    )

    op.create_table(
        "portfolio_snapshots",
        sa.Column("id", sa.String(length=160), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "connected_financial_account_id",
            sa.String(length=160),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("provider_environment", sa.String(length=32), nullable=False),
        sa.Column("provider_account_id", sa.String(length=160), nullable=True),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("total_equity", sa.Numeric(20, 6), nullable=False),
        sa.Column("stock_market_value", sa.Numeric(20, 6), nullable=False),
        sa.Column("cash_balance", sa.Numeric(20, 6), nullable=False),
        sa.Column("buying_power", sa.Numeric(20, 6), nullable=False),
        sa.Column("cash_allocation_pct", sa.Numeric(8, 4), nullable=False),
        sa.Column("freshness_status", sa.String(length=32), nullable=False),
        sa.Column("reconciliation_status", sa.String(length=32), nullable=False),
        sa.Column("sync_status", sa.String(length=32), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_successful_refresh_at", sa.DateTime(timezone=True)),
        sa.Column("warnings", jsonb(), nullable=False),
        sa.Column("sync_errors", jsonb(), nullable=False),
        sa.Column("request_metadata", jsonb(), nullable=False),
        sa.Column("snapshot_payload", jsonb(), nullable=False),
        *timestamps(),
        sa.UniqueConstraint(
            "platform_account_id",
            "connected_financial_account_id",
            name="portfolio_snapshots_account_key",
        ),
        sa.CheckConstraint(
            "provider_environment in ('paper', 'live_read_only', 'manual')",
            name="portfolio_snapshots_environment_check",
        ),
        sa.CheckConstraint(
            "freshness_status in ('fresh', 'stale', 'incomplete', 'missing')",
            name="portfolio_snapshots_freshness_check",
        ),
        sa.CheckConstraint(
            "reconciliation_status in ('reconciled', 'unreconciled')",
            name="portfolio_snapshots_reconciliation_check",
        ),
        sa.CheckConstraint(
            "sync_status in ('succeeded', 'partial', 'failed')",
            name="portfolio_snapshots_sync_status_check",
        ),
    )
    op.create_index(
        "portfolio_snapshots_platform_as_of_idx",
        "portfolio_snapshots",
        ["platform_account_id", "as_of"],
    )
    op.create_index(
        "portfolio_snapshots_provider_idx",
        "portfolio_snapshots",
        ["provider", "provider_environment"],
    )


def downgrade() -> None:
    op.drop_index(
        "portfolio_snapshots_provider_idx",
        table_name="portfolio_snapshots",
    )
    op.drop_index(
        "portfolio_snapshots_platform_as_of_idx",
        table_name="portfolio_snapshots",
    )
    op.drop_table("portfolio_snapshots")
    op.drop_index(
        "connected_financial_accounts_provider_idx",
        table_name="connected_financial_accounts",
    )
    op.drop_index(
        "connected_financial_accounts_platform_idx",
        table_name="connected_financial_accounts",
    )
    op.drop_table("connected_financial_accounts")
