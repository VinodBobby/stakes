"""Store setup-based trade plans and their append-only state events.

Revision ID: 202611120001
Revises: 202611110001
Create Date: 2026-11-12 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202611120001"
down_revision: str | Sequence[str] | None = "202611110001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PRICE = sa.Numeric(20, 6)
PLAN_STATES = (
    "WAITING",
    "ARMED",
    "GAPPED_ABANDON",
    "EXPIRED",
    "INVALIDATED",
    "CONVERTED",
)


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def now() -> sa.TextClause:
    return sa.text("now()")


def context_columns() -> list[sa.Column]:
    return [
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("supabase_user_id", sa.String(length=64), nullable=True),
        sa.Column("supabase_profile_id", sa.String(length=64), nullable=True),
    ]


def states_check(
    column: str, name: str, *, nullable: bool = False
) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{state}'" for state in PLAN_STATES)
    condition = f"{column} in ({allowed})"
    if nullable:
        condition = f"{column} is null or {condition}"
    return sa.CheckConstraint(condition, name=name)


def upgrade() -> None:
    op.create_table(
        "trade_plans",
        sa.Column("id", sa.String(length=128), primary_key=True),
        *context_columns(),
        sa.Column(
            "decision_run_id",
            sa.String(length=64),
            sa.ForeignKey("decision_runs.id"),
            nullable=False,
        ),
        sa.Column("scan_run_id", sa.String(length=64), nullable=True),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("setup_type", sa.String(length=32), nullable=False),
        sa.Column("trigger", jsonb(), nullable=False),
        sa.Column("entry_low", PRICE, nullable=False),
        sa.Column("entry_high", PRICE, nullable=False),
        sa.Column("invalidation_price", PRICE, nullable=False),
        sa.Column("invalidation_basis", sa.String(length=64), nullable=False),
        sa.Column(
            "targets",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("size_hint", jsonb(), nullable=False),
        sa.Column("event_check", sa.String(length=32), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("parameters_version", sa.Integer(), nullable=False),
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
        sa.CheckConstraint(
            "setup_type in ('breakout_base', 'pullback_trend', 'reclaim')",
            name="trade_plans_setup_type_check",
        ),
        sa.CheckConstraint(
            "event_check in ('PASS', 'BLOCKED', 'NOT_CONFIGURED')",
            name="trade_plans_event_check_check",
        ),
        states_check("state", "trade_plans_state_check"),
        sa.CheckConstraint(
            "entry_low <= entry_high and invalidation_price < entry_high",
            name="trade_plans_levels_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(targets) = 'array'",
            name="trade_plans_targets_check",
        ),
    )
    op.create_index(
        "trade_plans_platform_account_idx",
        "trade_plans",
        ["platform_account_id"],
    )
    op.create_index(
        "trade_plans_decision_run_idx",
        "trade_plans",
        ["decision_run_id"],
    )
    op.create_index(
        "trade_plans_account_state_idx",
        "trade_plans",
        ["platform_account_id", "state", "valid_until"],
    )
    op.create_index(
        "trade_plans_account_symbol_idx",
        "trade_plans",
        ["platform_account_id", "symbol", sa.text("created_at desc")],
    )

    op.create_table(
        "trade_plan_events",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column(
            "plan_id",
            sa.String(length=128),
            sa.ForeignKey("trade_plans.id"),
            nullable=False,
        ),
        *context_columns(),
        sa.Column("from_state", sa.String(length=32), nullable=True),
        sa.Column("to_state", sa.String(length=32), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("observed_price", PRICE, nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        states_check("from_state", "trade_plan_events_from_state_check", nullable=True),
        states_check("to_state", "trade_plan_events_to_state_check"),
    )
    op.create_index(
        "trade_plan_events_plan_idx",
        "trade_plan_events",
        ["plan_id", "observed_at"],
    )
    op.create_index(
        "trade_plan_events_platform_account_idx",
        "trade_plan_events",
        ["platform_account_id"],
    )
    op.execute(
        sa.text(
            """
            create function trade_plan_events_append_only()
            returns trigger
            language plpgsql
            as $$
            begin
              raise exception 'trade_plan_events rows are append-only';
            end;
            $$
            """
        )
    )
    op.execute(
        sa.text(
            """
            create trigger trade_plan_events_append_only
            before update or delete on trade_plan_events
            for each row execute function trade_plan_events_append_only()
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text("drop trigger trade_plan_events_append_only on trade_plan_events")
    )
    op.execute(sa.text("drop function trade_plan_events_append_only()"))
    op.drop_index(
        "trade_plan_events_platform_account_idx",
        table_name="trade_plan_events",
    )
    op.drop_index("trade_plan_events_plan_idx", table_name="trade_plan_events")
    op.drop_table("trade_plan_events")
    op.drop_index("trade_plans_account_symbol_idx", table_name="trade_plans")
    op.drop_index("trade_plans_account_state_idx", table_name="trade_plans")
    op.drop_index("trade_plans_decision_run_idx", table_name="trade_plans")
    op.drop_index("trade_plans_platform_account_idx", table_name="trade_plans")
    op.drop_table("trade_plans")
