"""Store AI explanation artifacts linked to verified trade-call decision runs.

Revision ID: 202611150001
Revises: 202611140001
Create Date: 2026-11-15 00:01:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202611150001"
down_revision: str | Sequence[str] | None = "202611140001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALIDATION_RESULTS = (
    "accepted",
    "rejected",
    "not_configured",
    "provider_error",
    "skipped",
    "superseded",
)


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "ai_artifacts",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column(
            "decision_run_id",
            sa.String(length=64),
            sa.ForeignKey("decision_runs.id"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("request_key", sa.String(length=256), nullable=True),
        sa.Column("requested_by_user_id", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("prompt_hash", sa.String(length=64), nullable=False),
        sa.Column("prompt_source_sha", sa.String(length=40), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("output", jsonb(), nullable=True),
        sa.Column("output_hash", sa.String(length=64), nullable=True),
        sa.Column("validation_result", sa.String(length=32), nullable=False),
        sa.Column("rejection_reason", sa.String(length=64), nullable=True),
        sa.Column(
            "reason_codes",
            jsonb(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("provider_request_id", sa.String(length=128), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "kind in ('trade_call_explanation', 'finalist_diligence')",
            name="ai_artifacts_kind_check",
        ),
        sa.CheckConstraint(
            "validation_result in ("
            + ", ".join(f"'{value}'" for value in VALIDATION_RESULTS)
            + ")",
            name="ai_artifacts_validation_result_check",
        ),
        sa.CheckConstraint(
            "validation_result <> 'rejected' or rejection_reason is not null",
            name="ai_artifacts_rejection_reason_check",
        ),
        sa.CheckConstraint(
            "attempts >= 1 and duration_ms >= 0 and completed_at >= started_at",
            name="ai_artifacts_timing_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(reason_codes) = 'array'",
            name="ai_artifacts_reason_codes_check",
        ),
    )
    op.create_index(
        "ai_artifacts_account_run_idx",
        "ai_artifacts",
        ["platform_account_id", "decision_run_id", sa.text("created_at desc")],
    )
    op.create_index(
        "ai_artifacts_decision_run_idx",
        "ai_artifacts",
        ["decision_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ai_artifacts_decision_run_idx", table_name="ai_artifacts")
    op.drop_index("ai_artifacts_account_run_idx", table_name="ai_artifacts")
    op.drop_table("ai_artifacts")
