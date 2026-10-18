"""Support SES feedback correlation and pausing a subscription list."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "202610180003"
down_revision: str | Sequence[str] | None = "202610180002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "subscription_lists_status_check",
        "subscription_lists",
        type_="check",
    )
    op.create_check_constraint(
        "subscription_lists_status_check",
        "subscription_lists",
        "status in ('active', 'paused', 'archived')",
    )
    op.create_index(
        "notification_deliveries_provider_message_idx",
        "notification_deliveries",
        ["provider_message_id"],
        postgresql_where=sa.text("provider_message_id is not null"),
    )


def downgrade() -> None:
    op.execute("""
        update subscription_lists
        set status = 'archived'
        where status = 'paused'
    """)
    op.drop_index(
        "notification_deliveries_provider_message_idx",
        table_name="notification_deliveries",
    )
    op.drop_constraint(
        "subscription_lists_status_check",
        "subscription_lists",
        type_="check",
    )
    op.create_check_constraint(
        "subscription_lists_status_check",
        "subscription_lists",
        "status in ('active', 'archived')",
    )
