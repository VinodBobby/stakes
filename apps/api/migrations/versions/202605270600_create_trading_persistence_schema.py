"""Create trading persistence schema.

Revision ID: 202605270600
Revises: 202605110001
Create Date: 2026-05-27 06:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "202605270600"
down_revision: str | Sequence[str] | None = "202605110001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def jsonb() -> postgresql.JSONB:
    return postgresql.JSONB(astext_type=sa.Text())


def now() -> sa.TextClause:
    return sa.text("now()")


def id_column() -> sa.Column[str]:
    return sa.Column("id", sa.String(length=64), primary_key=True)


def context_columns(*, include_broker: bool = False) -> list[sa.Column]:
    columns = [
        sa.Column("platform_account_id", sa.String(length=64), nullable=False),
        sa.Column("supabase_user_id", sa.String(length=64), nullable=True),
        sa.Column("supabase_profile_id", sa.String(length=64), nullable=True),
    ]
    if include_broker:
        columns.extend(
            [
                sa.Column(
                    "connected_broker_account_id",
                    sa.String(length=64),
                    nullable=True,
                ),
                sa.Column("broker_credential_id", sa.String(length=64), nullable=True),
                sa.Column(
                    "credential_source",
                    sa.String(length=32),
                    nullable=False,
                    server_default=sa.text("'none'"),
                ),
            ]
        )
    return columns


def timestamp_columns() -> list[sa.Column]:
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


def credential_source_check(name: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        "credential_source in ('user_supplied', 'env_paper_fallback', 'none')",
        name=name,
    )


def status_check(column: str, values: tuple[str, ...], name: str) -> sa.CheckConstraint:
    allowed = ", ".join(f"'{value}'" for value in values)
    return sa.CheckConstraint(f"{column} in ({allowed})", name=name)


def create_context_indexes(table_name: str, *, include_broker: bool = False) -> None:
    op.create_index(
        f"{table_name}_platform_account_idx", table_name, ["platform_account_id"]
    )
    op.create_index(f"{table_name}_supabase_user_idx", table_name, ["supabase_user_id"])
    if include_broker:
        op.create_index(
            f"{table_name}_broker_account_idx",
            table_name,
            ["connected_broker_account_id"],
        )
        op.create_index(
            f"{table_name}_broker_credential_idx",
            table_name,
            ["broker_credential_id"],
        )


def upgrade() -> None:
    op.create_table(
        "strategy_specs",
        id_column(),
        *context_columns(),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column(
            "asset_universe",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "parameters", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'draft'"),
        ),
        sa.Column("created_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("updated_by_user_id", sa.String(length=64), nullable=True),
        *timestamp_columns(),
        status_check(
            "status",
            ("draft", "active", "archived", "disabled"),
            "strategy_specs_status_check",
        ),
    )
    create_context_indexes("strategy_specs")
    op.create_index("strategy_specs_status_idx", "strategy_specs", ["status"])

    op.create_table(
        "strategy_versions",
        id_column(),
        *context_columns(),
        sa.Column("strategy_spec_id", sa.String(length=64), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("spec_snapshot", jsonb(), nullable=False),
        sa.Column(
            "lifecycle_status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'draft'"),
        ),
        sa.Column("created_by_user_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["strategy_spec_id"],
            ["strategy_specs.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "strategy_spec_id",
            "version_number",
            name="strategy_versions_spec_version_key",
        ),
        status_check(
            "lifecycle_status",
            ("draft", "in_review", "approved", "rejected", "archived"),
            "strategy_versions_lifecycle_status_check",
        ),
    )
    create_context_indexes("strategy_versions")
    op.create_index(
        "strategy_versions_spec_idx", "strategy_versions", ["strategy_spec_id"]
    )
    op.create_index(
        "strategy_versions_lifecycle_status_idx",
        "strategy_versions",
        ["lifecycle_status"],
    )

    op.create_table(
        "ai_strategy_proposals",
        id_column(),
        *context_columns(),
        sa.Column("strategy_spec_id", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column("prompt_hash", sa.String(length=128), nullable=True),
        sa.Column("proposal", jsonb(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'proposed'"),
        ),
        sa.Column("confidence_score", sa.Numeric(8, 4), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["strategy_spec_id"],
            ["strategy_specs.id"],
            ondelete="SET NULL",
        ),
        status_check(
            "status",
            ("proposed", "accepted", "rejected", "superseded"),
            "ai_strategy_proposals_status_check",
        ),
    )
    create_context_indexes("ai_strategy_proposals")
    op.create_index(
        "ai_strategy_proposals_status_idx", "ai_strategy_proposals", ["status"]
    )

    op.create_table(
        "strategy_reviews",
        id_column(),
        *context_columns(),
        sa.Column("strategy_version_id", sa.String(length=64), nullable=False),
        sa.Column("reviewer_user_id", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "evidence", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["strategy_version_id"],
            ["strategy_versions.id"],
            ondelete="CASCADE",
        ),
        status_check(
            "decision",
            ("approved", "rejected", "changes_requested"),
            "strategy_reviews_decision_check",
        ),
    )
    create_context_indexes("strategy_reviews")
    op.create_index(
        "strategy_reviews_version_idx",
        "strategy_reviews",
        ["strategy_version_id"],
    )

    op.create_table(
        "backtest_runs",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("strategy_version_id", sa.String(length=64), nullable=False),
        sa.Column(
            "engine",
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'lean'"),
        ),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "metrics", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["strategy_version_id"],
            ["strategy_versions.id"],
            ondelete="CASCADE",
        ),
        credential_source_check("backtest_runs_credential_source_check"),
        status_check(
            "status",
            ("queued", "running", "succeeded", "failed", "canceled"),
            "backtest_runs_status_check",
        ),
    )
    create_context_indexes("backtest_runs", include_broker=True)
    op.create_index("backtest_runs_status_idx", "backtest_runs", ["status"])
    op.create_index(
        "backtest_runs_version_idx", "backtest_runs", ["strategy_version_id"]
    )

    op.create_table(
        "backtest_artifacts",
        id_column(),
        *context_columns(),
        sa.Column("backtest_run_id", sa.String(length=64), nullable=False),
        sa.Column("artifact_type", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("checksum", sa.String(length=128), nullable=True),
        sa.Column(
            "metadata", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["backtest_run_id"],
            ["backtest_runs.id"],
            ondelete="CASCADE",
        ),
    )
    create_context_indexes("backtest_artifacts")
    op.create_index(
        "backtest_artifacts_run_idx",
        "backtest_artifacts",
        ["backtest_run_id"],
    )

    op.create_table(
        "optimization_runs",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("strategy_version_id", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column("objective", sa.String(length=128), nullable=False),
        sa.Column("parameter_space", jsonb(), nullable=False),
        sa.Column("best_trial_id", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["strategy_version_id"],
            ["strategy_versions.id"],
            ondelete="CASCADE",
        ),
        credential_source_check("optimization_runs_credential_source_check"),
        status_check(
            "status",
            ("queued", "running", "succeeded", "failed", "canceled"),
            "optimization_runs_status_check",
        ),
    )
    create_context_indexes("optimization_runs", include_broker=True)
    op.create_index("optimization_runs_status_idx", "optimization_runs", ["status"])
    op.create_index(
        "optimization_runs_version_idx",
        "optimization_runs",
        ["strategy_version_id"],
    )

    op.create_table(
        "optimization_trials",
        id_column(),
        *context_columns(),
        sa.Column("optimization_run_id", sa.String(length=64), nullable=False),
        sa.Column("trial_number", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column("parameters", jsonb(), nullable=False),
        sa.Column(
            "metrics", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["optimization_run_id"],
            ["optimization_runs.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "optimization_run_id",
            "trial_number",
            name="optimization_trials_run_trial_key",
        ),
        status_check(
            "status",
            ("queued", "running", "succeeded", "failed", "canceled"),
            "optimization_trials_status_check",
        ),
    )
    create_context_indexes("optimization_trials")
    op.create_index(
        "optimization_trials_run_idx",
        "optimization_trials",
        ["optimization_run_id"],
    )
    op.create_index(
        "optimization_trials_status_idx",
        "optimization_trials",
        ["status"],
    )

    op.create_table(
        "evaluation_scorecards",
        id_column(),
        *context_columns(),
        sa.Column("strategy_version_id", sa.String(length=64), nullable=False),
        sa.Column("backtest_run_id", sa.String(length=64), nullable=True),
        sa.Column("optimization_run_id", sa.String(length=64), nullable=True),
        sa.Column("score", sa.Numeric(8, 4), nullable=True),
        sa.Column("verdict", sa.String(length=32), nullable=False),
        sa.Column("scorecard", jsonb(), nullable=False),
        sa.Column("created_by_user_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["strategy_version_id"],
            ["strategy_versions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["backtest_run_id"],
            ["backtest_runs.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["optimization_run_id"],
            ["optimization_runs.id"],
            ondelete="SET NULL",
        ),
        status_check(
            "verdict",
            ("pass", "watch", "fail"),
            "evaluation_scorecards_verdict_check",
        ),
    )
    create_context_indexes("evaluation_scorecards")
    op.create_index(
        "evaluation_scorecards_version_idx",
        "evaluation_scorecards",
        ["strategy_version_id"],
    )
    op.create_index(
        "evaluation_scorecards_verdict_idx",
        "evaluation_scorecards",
        ["verdict"],
    )

    op.create_table(
        "risk_policy_versions",
        id_column(),
        *context_columns(),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'draft'"),
        ),
        sa.Column("policy", jsonb(), nullable=False),
        sa.Column("approved_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("created_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("active_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.UniqueConstraint(
            "platform_account_id",
            "version_number",
            name="risk_policy_versions_account_version_key",
        ),
        status_check(
            "status",
            ("draft", "active", "retired"),
            "risk_policy_versions_status_check",
        ),
    )
    create_context_indexes("risk_policy_versions")
    op.create_index(
        "risk_policy_versions_status_idx",
        "risk_policy_versions",
        ["status"],
    )

    op.create_table(
        "automation_deployments",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("strategy_version_id", sa.String(length=64), nullable=False),
        sa.Column("evaluation_scorecard_id", sa.String(length=64), nullable=True),
        sa.Column("risk_policy_version_id", sa.String(length=64), nullable=True),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'draft'"),
        ),
        sa.Column(
            "deployment_config",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("approved_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        *timestamp_columns(),
        sa.ForeignKeyConstraint(
            ["strategy_version_id"],
            ["strategy_versions.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_scorecard_id"],
            ["evaluation_scorecards.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["risk_policy_version_id"],
            ["risk_policy_versions.id"],
            ondelete="SET NULL",
        ),
        credential_source_check("automation_deployments_credential_source_check"),
        status_check(
            "environment",
            ("paper", "live"),
            "automation_deployments_environment_check",
        ),
        status_check(
            "status",
            ("draft", "active", "paused", "stopped", "failed"),
            "automation_deployments_status_check",
        ),
    )
    create_context_indexes("automation_deployments", include_broker=True)
    op.create_index(
        "automation_deployments_status_idx",
        "automation_deployments",
        ["status"],
    )
    op.create_index(
        "automation_deployments_version_idx",
        "automation_deployments",
        ["strategy_version_id"],
    )

    op.create_table(
        "automation_events",
        id_column(),
        *context_columns(),
        sa.Column("automation_deployment_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column(
            "severity",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'info'"),
        ),
        sa.Column(
            "payload", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["automation_deployment_id"],
            ["automation_deployments.id"],
            ondelete="CASCADE",
        ),
        status_check(
            "severity",
            ("info", "warning", "critical"),
            "automation_events_severity_check",
        ),
    )
    create_context_indexes("automation_events")
    op.create_index(
        "automation_events_deployment_idx",
        "automation_events",
        ["automation_deployment_id"],
    )
    op.create_index("automation_events_type_idx", "automation_events", ["event_type"])

    op.create_table(
        "decision_runs",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("automation_deployment_id", sa.String(length=64), nullable=True),
        sa.Column("strategy_version_id", sa.String(length=64), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column("signal_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "input_snapshot",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "decision_payload",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["automation_deployment_id"],
            ["automation_deployments.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["strategy_version_id"],
            ["strategy_versions.id"],
            ondelete="SET NULL",
        ),
        credential_source_check("decision_runs_credential_source_check"),
        status_check(
            "status",
            ("queued", "running", "approved", "rejected", "failed"),
            "decision_runs_status_check",
        ),
    )
    create_context_indexes("decision_runs", include_broker=True)
    op.create_index(
        "decision_runs_deployment_idx", "decision_runs", ["automation_deployment_id"]
    )
    op.create_index("decision_runs_status_idx", "decision_runs", ["status"])

    op.create_table(
        "order_previews",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("decision_run_id", sa.String(length=64), nullable=True),
        sa.Column(
            "provider",
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'alpaca'"),
        ),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=False),
        sa.Column("estimated_notional", sa.Numeric(20, 4), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'previewed'"),
        ),
        sa.Column(
            "risk_checks",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.ForeignKeyConstraint(
            ["decision_run_id"],
            ["decision_runs.id"],
            ondelete="SET NULL",
        ),
        credential_source_check("order_previews_credential_source_check"),
        status_check("side", ("buy", "sell"), "order_previews_side_check"),
        status_check(
            "status",
            ("previewed", "approved", "rejected", "expired", "submitted"),
            "order_previews_status_check",
        ),
    )
    create_context_indexes("order_previews", include_broker=True)
    op.create_index(
        "order_previews_decision_idx", "order_previews", ["decision_run_id"]
    )
    op.create_index("order_previews_status_idx", "order_previews", ["status"])

    op.create_table(
        "paper_orders",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("order_preview_id", sa.String(length=64), nullable=True),
        sa.Column(
            "provider",
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'alpaca'"),
        ),
        sa.Column("provider_order_id", sa.String(length=128), nullable=True),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.Column("filled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "provider_response",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.ForeignKeyConstraint(
            ["order_preview_id"],
            ["order_previews.id"],
            ondelete="SET NULL",
        ),
        credential_source_check("paper_orders_credential_source_check"),
        status_check("side", ("buy", "sell"), "paper_orders_side_check"),
        status_check(
            "status",
            (
                "submitted",
                "accepted",
                "filled",
                "partially_filled",
                "canceled",
                "rejected",
            ),
            "paper_orders_status_check",
        ),
    )
    create_context_indexes("paper_orders", include_broker=True)
    op.create_index("paper_orders_preview_idx", "paper_orders", ["order_preview_id"])
    op.create_index(
        "paper_orders_provider_order_idx", "paper_orders", ["provider_order_id"]
    )
    op.create_index("paper_orders_status_idx", "paper_orders", ["status"])

    op.create_table(
        "provider_requests",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("operation", sa.String(length=96), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column(
            "request_metadata",
            jsonb(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        credential_source_check("provider_requests_credential_source_check"),
    )
    create_context_indexes("provider_requests", include_broker=True)
    op.create_index("provider_requests_provider_idx", "provider_requests", ["provider"])
    op.create_index(
        "provider_requests_operation_idx", "provider_requests", ["operation"]
    )

    op.create_table(
        "account_settings",
        id_column(),
        *context_columns(),
        sa.Column(
            "settings", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("updated_by_user_id", sa.String(length=64), nullable=True),
        *timestamp_columns(),
        sa.UniqueConstraint(
            "platform_account_id",
            name="account_settings_platform_account_key",
        ),
    )
    create_context_indexes("account_settings")

    op.create_table(
        "retention_policies",
        id_column(),
        *context_columns(),
        sa.Column("data_domain", sa.String(length=64), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column(
            "policy", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        *timestamp_columns(),
        sa.UniqueConstraint(
            "platform_account_id",
            "data_domain",
            name="retention_policies_account_domain_key",
        ),
        status_check(
            "status",
            ("active", "disabled", "archived"),
            "retention_policies_status_check",
        ),
    )
    create_context_indexes("retention_policies")
    op.create_index("retention_policies_status_idx", "retention_policies", ["status"])

    op.create_table(
        "audit_events",
        id_column(),
        *context_columns(include_broker=True),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("actor_user_id", sa.String(length=64), nullable=True),
        sa.Column("action", sa.String(length=96), nullable=False),
        sa.Column("resource_type", sa.String(length=96), nullable=True),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column(
            "metadata", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        credential_source_check("audit_events_credential_source_check"),
    )
    create_context_indexes("audit_events", include_broker=True)
    op.create_index("audit_events_type_idx", "audit_events", ["event_type"])
    op.create_index("audit_events_actor_idx", "audit_events", ["actor_user_id"])

    op.create_table(
        "market_data_cache_index",
        id_column(),
        sa.Column("platform_account_id", sa.String(length=64), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=32), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("checksum", sa.String(length=128), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'ready'"),
        ),
        *timestamp_columns(),
        sa.UniqueConstraint(
            "provider",
            "symbol",
            "timeframe",
            "start_at",
            "end_at",
            name="market_data_cache_index_lookup_key",
        ),
        status_check(
            "status",
            ("ready", "stale", "refreshing", "failed"),
            "market_data_cache_index_status_check",
        ),
    )
    op.create_index(
        "market_data_cache_index_account_idx",
        "market_data_cache_index",
        ["platform_account_id"],
    )
    op.create_index(
        "market_data_cache_index_symbol_idx",
        "market_data_cache_index",
        ["provider", "symbol", "timeframe"],
    )
    op.create_index(
        "market_data_cache_index_status_idx",
        "market_data_cache_index",
        ["status"],
    )

    op.create_table(
        "worker_jobs",
        id_column(),
        *context_columns(),
        sa.Column("queue_name", sa.String(length=64), nullable=False),
        sa.Column("job_type", sa.String(length=96), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column(
            "priority", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column(
            "payload", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "result", jsonb(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "attempts", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "run_after",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        *timestamp_columns(),
        status_check(
            "status",
            ("queued", "running", "succeeded", "failed", "canceled"),
            "worker_jobs_status_check",
        ),
    )
    create_context_indexes("worker_jobs")
    op.create_index(
        "worker_jobs_queue_status_idx", "worker_jobs", ["queue_name", "status"]
    )
    op.create_index("worker_jobs_run_after_idx", "worker_jobs", ["run_after"])
    op.create_index("worker_jobs_type_idx", "worker_jobs", ["job_type"])


def downgrade() -> None:
    for table_name in (
        "worker_jobs",
        "market_data_cache_index",
        "audit_events",
        "retention_policies",
        "account_settings",
        "provider_requests",
        "paper_orders",
        "order_previews",
        "decision_runs",
        "automation_events",
        "automation_deployments",
        "risk_policy_versions",
        "evaluation_scorecards",
        "optimization_trials",
        "optimization_runs",
        "backtest_artifacts",
        "backtest_runs",
        "strategy_reviews",
        "ai_strategy_proposals",
        "strategy_versions",
        "strategy_specs",
    ):
        op.drop_table(table_name)
