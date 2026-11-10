"""Store holdings review proposals and never-lowered trailing stops.

Revision ID: 202611110001
Revises: 202611100001
Create Date: 2026-11-11 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202611110001"
down_revision: str | Sequence[str] | None = "202611100001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRICE = sa.Numeric(20, 6)
WEIGHT = sa.Numeric(9, 4)


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "reposition_proposals",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "connected_financial_account_id", sa.String(length=160), nullable=False
        ),
        sa.Column("review_id", sa.String(length=64), nullable=False),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("current_weight", WEIGHT, nullable=False),
        sa.Column("target_weight", WEIGHT, nullable=True),
        sa.Column("band_low", WEIGHT, nullable=True),
        sa.Column("band_high", WEIGHT, nullable=True),
        sa.Column("proposed_action", jsonb(), nullable=False),
        sa.Column("trailing_stop", PRICE, nullable=True),
        sa.Column("tax_gate", jsonb(), nullable=True),
        sa.Column(
            "reason_codes",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "missing_inputs",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("input_snapshot", jsonb(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_preview_id", sa.String(length=200), nullable=True),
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
            "state in ('EXIT', 'TRIM', 'RAISE_STOP', 'ADD', 'HOLD')",
            name="reposition_proposals_state_check",
        ),
        sa.CheckConstraint(
            "status in ('open', 'superseded', 'converted')",
            name="reposition_proposals_status_check",
        ),
        sa.CheckConstraint(
            "state not in ('EXIT', 'TRIM') or tax_gate is not null",
            name="reposition_proposals_sale_tax_gate_check",
        ),
        sa.CheckConstraint(
            "band_low is null or band_high is null or band_low <= band_high",
            name="reposition_proposals_band_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(reason_codes) = 'array' "
            "and jsonb_typeof(missing_inputs) = 'array'",
            name="reposition_proposals_lists_check",
        ),
        sa.UniqueConstraint(
            "platform_account_id",
            "connected_financial_account_id",
            "session_date",
            "symbol",
            name="reposition_proposals_account_session_symbol_key",
        ),
    )
    op.create_index(
        "reposition_proposals_account_status_idx",
        "reposition_proposals",
        ["platform_account_id", "status", sa.text("session_date desc")],
    )

    op.create_table(
        "holding_trailing_stops",
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "connected_financial_account_id", sa.String(length=160), nullable=False
        ),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=True),
        sa.Column("highest_close", PRICE, nullable=False),
        sa.Column("trailing_stop", PRICE, nullable=False),
        sa.Column("last_session_date", sa.Date(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint(
            "platform_account_id",
            "connected_financial_account_id",
            "symbol",
            name="holding_trailing_stops_pkey",
        ),
        sa.CheckConstraint(
            "trailing_stop > 0 and highest_close > 0",
            name="holding_trailing_stops_positive_check",
        ),
    )
    op.execute(
        sa.text(
            """
            create function holding_trailing_stops_never_lowered()
            returns trigger
            language plpgsql
            as $$
            begin
              -- entry_date is the day the position last went from zero to a
              -- positive quantity; only a later reopening may restart the stop.
              if new.trailing_stop < old.trailing_stop
                 and not (
                   old.entry_date is not null
                   and new.entry_date is not null
                   and new.entry_date > old.entry_date
                 ) then
                raise exception 'holding_trailing_stops trailing_stop cannot decrease';
              end if;
              return new;
            end;
            $$
            """
        )
    )
    op.execute(
        sa.text(
            """
            create trigger holding_trailing_stops_never_lowered
            before update on holding_trailing_stops
            for each row execute function holding_trailing_stops_never_lowered()
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "drop trigger holding_trailing_stops_never_lowered "
            "on holding_trailing_stops"
        )
    )
    op.execute(sa.text("drop function holding_trailing_stops_never_lowered()"))
    op.drop_table("holding_trailing_stops")
    op.drop_index(
        "reposition_proposals_account_status_idx",
        table_name="reposition_proposals",
    )
    op.drop_table("reposition_proposals")
