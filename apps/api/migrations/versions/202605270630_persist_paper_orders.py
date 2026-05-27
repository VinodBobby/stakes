"""Persist paper order API records.

Revision ID: 202605270630
Revises: 202605270600
Create Date: 2026-05-27 06:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202605270630"
down_revision: str | Sequence[str] | None = "202605270600"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.add_column(
        "paper_orders",
        sa.Column("client_order_id", sa.String(length=128), nullable=False),
    )
    op.add_column(
        "paper_orders",
        sa.Column("strategy_id", sa.String(length=64), nullable=False),
    )
    op.add_column(
        "paper_orders",
        sa.Column("strategy_version_id", sa.String(length=64), nullable=False),
    )
    op.add_column(
        "paper_orders",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
    )
    op.add_column(
        "paper_orders",
        sa.Column("preview_id", sa.String(length=64), nullable=False),
    )
    op.add_column(
        "paper_orders",
        sa.Column("confidence_id", sa.String(length=64), nullable=False),
    )
    op.add_column(
        "paper_orders",
        sa.Column(
            "connected_financial_account_id",
            sa.String(length=64),
            nullable=False,
        ),
    )
    op.add_column(
        "paper_orders",
        sa.Column("notional", sa.Numeric(20, 4), nullable=False),
    )
    op.add_column(
        "paper_orders",
        sa.Column(
            "risk_check_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'passed'"),
        ),
    )
    op.add_column(
        "paper_orders",
        sa.Column(
            "order_payload",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "paper_orders",
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.alter_column(
        "paper_orders",
        "quantity",
        existing_type=sa.Numeric(20, 6),
        nullable=True,
    )
    op.drop_constraint("paper_orders_status_check", "paper_orders", type_="check")
    op.create_check_constraint(
        "paper_orders_status_check",
        "paper_orders",
        "status in ("
        "'accepted', "
        "'filled', "
        "'partially_filled', "
        "'rejected', "
        "'cancelled'"
        ")",
    )

    op.create_unique_constraint(
        "paper_orders_client_order_id_key",
        "paper_orders",
        ["client_order_id"],
    )
    op.create_index(
        "paper_orders_client_order_idx",
        "paper_orders",
        ["client_order_id"],
    )
    op.create_index("paper_orders_strategy_idx", "paper_orders", ["strategy_id"])
    op.create_index("paper_orders_decision_idx", "paper_orders", ["decision_id"])


def downgrade() -> None:
    op.drop_index("paper_orders_decision_idx", table_name="paper_orders")
    op.drop_index("paper_orders_strategy_idx", table_name="paper_orders")
    op.drop_index("paper_orders_client_order_idx", table_name="paper_orders")
    op.drop_constraint(
        "paper_orders_client_order_id_key",
        "paper_orders",
        type_="unique",
    )

    op.drop_constraint("paper_orders_status_check", "paper_orders", type_="check")
    op.create_check_constraint(
        "paper_orders_status_check",
        "paper_orders",
        "status in ("
        "'submitted', "
        "'accepted', "
        "'filled', "
        "'partially_filled', "
        "'canceled', "
        "'rejected'"
        ")",
    )
    op.alter_column(
        "paper_orders",
        "quantity",
        existing_type=sa.Numeric(20, 6),
        nullable=False,
    )

    for column_name in (
        "reconciled_at",
        "order_payload",
        "risk_check_status",
        "notional",
        "connected_financial_account_id",
        "confidence_id",
        "preview_id",
        "decision_id",
        "strategy_version_id",
        "strategy_id",
        "client_order_id",
    ):
        op.drop_column("paper_orders", column_name)
