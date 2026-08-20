"""Scope paper-order client identifiers to their platform account."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "202608200002"
down_revision: str | Sequence[str] | None = "202608200001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("paper_orders_client_order_idx", table_name="paper_orders")
    op.drop_constraint(
        "paper_orders_client_order_id_key",
        "paper_orders",
        type_="unique",
    )
    op.create_unique_constraint(
        "paper_orders_platform_client_order_key",
        "paper_orders",
        ["platform_account_id", "client_order_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "paper_orders_platform_client_order_key",
        "paper_orders",
        type_="unique",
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
