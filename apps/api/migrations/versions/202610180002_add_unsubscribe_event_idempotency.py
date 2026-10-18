"""Make token-driven unsubscribe events idempotent."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "202610180002"
down_revision: str | Sequence[str] | None = "202610180001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "subscription_events_unsubscribe_delivery_key",
        "subscription_events",
        ["delivery_id"],
        unique=True,
        postgresql_where=sa.text("event = 'unsubscribed' and delivery_id is not null"),
    )


def downgrade() -> None:
    op.drop_index(
        "subscription_events_unsubscribe_delivery_key",
        table_name="subscription_events",
    )
