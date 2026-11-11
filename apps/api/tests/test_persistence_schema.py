import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202605270600_create_trading_persistence_schema.py"
)
PAPER_ORDER_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202605270630_persist_paper_orders.py"
)
SUPABASE_MIGRATION = (
    REPO_ROOT
    / "supabase/migrations/20260527060000_create_platform_accounts_memberships.sql"
)
ACTIVE_ACCOUNT_MIGRATION = (
    REPO_ROOT
    / "supabase/migrations/20260823000200_persist_active_platform_account.sql"
)
NOTIFICATION_AUDIENCE_MIGRATION = (
    REPO_ROOT / "supabase/migrations/20261017000100_add_notification_audience_rpc.sql"
)
BROKER_CREDENTIAL_LIFECYCLE_MIGRATION = (
    REPO_ROOT
    / "supabase/migrations/20260828050000_add_broker_credential_lifecycle.sql"
)
BROKER_CREDENTIAL_MUTATION_SECRET_MIGRATION = (
    REPO_ROOT
    / (
        "supabase/migrations/"
        "20260828110000_allow_broker_credential_lifecycle_secret_material.sql"
    )
)
WORKER_JOB_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202605270700_add_worker_job_request_keys.py"
)
WORKER_JOB_SCOPE_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608230001_scope_worker_job_request_keys.py"
)
BACKTEST_REPRODUCIBILITY_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/"
    "202605270730_add_backtest_reproducibility_metadata.py"
)
AUTOMATION_DEPLOYMENT_CONTROLS_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/"
    "202605270800_add_automation_deployment_controls.py"
)
DURABLE_PORTFOLIO_SYNC_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608190001_add_durable_portfolio_sync.py"
)
PORTFOLIO_SYNC_ORDERING_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608190002_add_portfolio_sync_ordering.py"
)
PORTFOLIO_SNAPSHOT_HISTORY_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608300001_add_portfolio_snapshot_history.py"
)
SCHEDULER_DUE_INDEX_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608300002_add_scheduler_due_indexes.py"
)
NOTIFICATION_FOUNDATION_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202610170001_add_notification_foundation.py"
)
SERVICE_PRINCIPAL_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/"
    "202610180001_add_notification_service_principals.py"
)
UNSUBSCRIBE_EVENT_IDEMPOTENCY_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/"
    "202610180002_add_unsubscribe_event_idempotency.py"
)
NOTIFICATION_FEEDBACK_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202610180003_add_notification_feedback.py"
)
MARKET_DAILY_FEATURES_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202611100001_add_market_daily_features.py"
)
TRADE_PLANS_MIGRATION = (
    REPO_ROOT / "apps/api/migrations/versions/202611120001_add_trade_plans.py"
)
REGIME_AND_SCAN_RUNS_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202611130001_add_regime_and_scan_runs.py"
)
PLAN_OUTCOMES_MIGRATION = (
    REPO_ROOT / "apps/api/migrations/versions/202611140001_add_plan_outcomes.py"
)
AI_ARTIFACTS_MIGRATION = (
    REPO_ROOT / "apps/api/migrations/versions/202611150001_add_ai_artifacts.py"
)
PRODUCTION_PROVISION_SCRIPT = REPO_ROOT / "infra/postgres/provision-production.sh"
POSTGRES_RESTORE_SCRIPT = REPO_ROOT / "infra/scripts/restore-postgres.sh"
RISK_LIMIT_OVERRIDES_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608190005_add_risk_limit_overrides.py"
)
AUTOMATION_CYCLES_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608200001_add_automation_cycles.py"
)
AUTOMATION_CYCLE_PAGINATION_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/"
    "202608210001_add_automation_cycle_pagination_index.py"
)
STRATEGY_LIFECYCLE_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608190003_add_strategy_lifecycle.py"
)
PAPER_ORDER_RECOVERY_MIGRATION = (
    REPO_ROOT
    / "apps/api/migrations/versions/202608210002_add_paper_order_recovery_events.py"
)


MIGRATION_VERSIONS = REPO_ROOT / "apps/api/migrations/versions"


class MigrationGraphTests(unittest.TestCase):
    def test_alembic_history_has_a_single_head(self) -> None:
        revision_pattern = re.compile(r'^revision: str = "([^"]+)"', re.MULTILINE)
        down_pattern = re.compile(r"^down_revision: [^=]+= (.+)$", re.MULTILINE)
        revisions: set[str] = set()
        parents: set[str] = set()
        for path in MIGRATION_VERSIONS.glob("*.py"):
            text = path.read_text()
            revision = revision_pattern.search(text)
            down = down_pattern.search(text)
            self.assertIsNotNone(revision, f"{path.name} has no revision")
            self.assertIsNotNone(down, f"{path.name} has no down_revision")
            revisions.add(revision.group(1))
            parents.update(re.findall(r'"([^"]+)"', down.group(1)))

        heads = sorted(revisions - parents)
        self.assertEqual(
            len(heads),
            1,
            f"Alembic has multiple heads {heads}; rebase and set down_revision "
            "to the current head",
        )
        self.assertFalse(parents - revisions, "down_revision points to a gap")


class PersistenceSchemaTests(unittest.TestCase):
    def test_local_migration_defines_trading_domain_tables(self) -> None:
        migration = ALEMBIC_MIGRATION.read_text()
        expected_tables = [
            "strategy_specs",
            "strategy_versions",
            "ai_strategy_proposals",
            "strategy_reviews",
            "backtest_runs",
            "backtest_artifacts",
            "optimization_runs",
            "optimization_trials",
            "evaluation_scorecards",
            "automation_deployments",
            "automation_events",
            "decision_runs",
            "order_previews",
            "paper_orders",
            "provider_requests",
            "risk_policy_versions",
            "account_settings",
            "retention_policies",
            "audit_events",
            "market_data_cache_index",
            "worker_jobs",
        ]

        for table_name in expected_tables:
            with self.subTest(table_name=table_name):
                self.assertIn(f'"{table_name}"', migration)

    def test_risk_limit_overrides_migration_persists_auditable_expiry_fields(
        self,
    ) -> None:
        migration = RISK_LIMIT_OVERRIDES_MIGRATION.read_text()

        for expected in (
            '"risk_limit_overrides"',
            '"actor_user_id"',
            '"reason"',
            '"expires_at"',
            '"override_payload"',
            "risk_limit_overrides_expires_at_idx",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_portfolio_snapshot_history_is_partitioned_and_redacted(self) -> None:
        migration = PORTFOLIO_SNAPSHOT_HISTORY_MIGRATION.read_text()

        for expected in (
            '"portfolio_snapshot_history"',
            '"portfolio_snapshot_history_identities"',
            '"observation_at"',
            '"request_hash"',
            '"snapshot_hash"',
            '"provider_evidence"',
            '"reconciliation_metadata"',
            "portfolio_snapshot_history_observation_key",
            "portfolio_snapshot_history_identity_pkey",
            "portfolio_snapshot_history_platform_observation_idx",
            "portfolio_snapshot_history_account_observation_idx",
            "RANGE (observation_at)",
            "portfolio_snapshot_history_2026_11",
            "portfolio_snapshot_history_default",
            "prevent_portfolio_snapshot_history_update",
            "portfolio_snapshot_history_identity_append_only",
            "portfolio_history_maintenance",
            "portfolio_snapshot_history_ensure_partitions",
            "detach partition",
            "attach partition",
            "portfolio_snapshot_history_default",
            "updated_at = history.recorded_at",
            'op.drop_table("portfolio_snapshot_history")',
            'op.drop_table("portfolio_snapshot_history_identities")',
            'op.drop_column("portfolio_snapshots", "snapshot_hash")',
            'op.drop_column("portfolio_snapshots", "provider_observation_id")',
            'op.drop_column("portfolio_snapshots", "reconciliation_metadata")',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

        migration_lower = migration.lower()
        partition_function = migration_lower[
            migration_lower.index(
                "create function portfolio_snapshot_history_ensure_partitions"
            ) : migration_lower.index("def downgrade")
        ]
        for expected in (
            "set_config(",
            "'stakes.portfolio_history_maintenance'",
            "'on'",
        ):
            self.assertIn(expected, partition_function)
        for disallowed in (
            "api_key",
            "api_secret",
            "raw_secret",
            "secret_ref",
            "raw_payload",
        ):
            with self.subTest(disallowed=disallowed):
                self.assertNotIn(disallowed, migration_lower)
        self.assertNotIn("md5(snapshot_payload::text)", migration_lower)
        self.assertNotIn("md5(s.snapshot_payload::text)", migration_lower)

    def test_portfolio_history_hash_and_delete_paths_are_restricted(self) -> None:
        migration = PORTFOLIO_SNAPSHOT_HISTORY_MIGRATION.read_text().lower()
        for expected in (
            "portfolio_snapshot_content_hash",
            "immutable",
            "security definer",
            "set search_path = pg_catalog, public",
            "revoke all on function",
            "portfolio_snapshot_history_ensure_partitions(timestamptz)",
            "current_user <> pg_get_userbyid",
            "to_char(",
            "nullif(btrim(s.snapshot_payload ->> 'provider_observation_id'), '')",
            "provider_observation_id",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

        for script_path in (PRODUCTION_PROVISION_SCRIPT, POSTGRES_RESTORE_SCRIPT):
            script = script_path.read_text()
            with self.subTest(script=script_path.name):
                self.assertIn(
                    "REVOKE DELETE ON TABLE public.portfolio_snapshot_history",
                    script,
                )
                self.assertIn(
                    "REVOKE DELETE ON TABLE public."
                    "portfolio_snapshot_history_identities",
                    script,
                )
                self.assertIn("GRANT EXECUTE ON FUNCTION", script)
                self.assertIn(
                    "portfolio_snapshot_history_ensure_partitions(timestamptz)",
                    script,
                )

    def test_local_migration_keeps_broker_secrets_out(self) -> None:
        migration = ALEMBIC_MIGRATION.read_text().lower()

        for disallowed in (
            "api_key",
            "api_secret",
            "api_secret_secret",
            "api_key_secret",
            "raw_secret",
            "secret_ref",
        ):
            with self.subTest(disallowed=disallowed):
                self.assertNotIn(disallowed, migration)

    def test_provisioning_avoids_psql_variables_inside_do_blocks(self) -> None:
        script = PRODUCTION_PROVISION_SCRIPT.read_text()
        self.assertIn("set_config('stakes.app_user', :'app_user', false)", script)
        self.assertIn("current_setting('stakes.app_user')", script)
        self.assertIn("current_setting('stakes.app_password')", script)
        self.assertNotIn("rolname = :'app_user'", script)
        self.assertIn("AS configured_app_password\n\\gset", script)

    def test_supabase_migration_defines_account_membership_tables(self) -> None:
        migration = SUPABASE_MIGRATION.read_text().lower()

        for expected in (
            "public.platform_accounts",
            "public.account_memberships",
            "alter table public.platform_accounts enable row level security",
            "alter table public.account_memberships enable row level security",
            "grant select on public.platform_accounts to authenticated",
            "grant select on public.account_memberships to authenticated",
            "users can read accounts they belong to",
            "users can read their own memberships",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_active_account_rpc_keeps_security_definer_private(self) -> None:
        migration = ACTIVE_ACCOUNT_MIGRATION.read_text().lower()

        for expected in (
            "create schema if not exists private",
            "create or replace function private.set_active_platform_account",
            "security definer",
            "create or replace function public.set_active_platform_account",
            "security invoker",
            "grant execute on function public.set_active_platform_account(uuid, uuid)",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

        private_function = migration.index(
            "create or replace function private.set_active_platform_account"
        )
        public_function = migration.index(
            "create or replace function public.set_active_platform_account"
        )
        self.assertLess(private_function, public_function)

    def test_notification_audience_rpc_is_service_role_only_and_paged(self) -> None:
        migration = NOTIFICATION_AUDIENCE_MIGRATION.read_text().lower()
        normalized_migration = " ".join(migration.split())

        for expected in (
            "create or replace function public.list_notification_audience",
            "security invoker",
            "profiles.status = 'active'",
            "memberships.status = 'active'",
            "accounts.status = 'active'",
            "least(coalesce(p_limit, 500), 500)",
            "grant select on public.app_user_profiles to service_role",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

        signature = "(uuid, uuid, integer)"
        self.assertIn(
            "revoke all on function public.list_notification_audience"
            f"{signature} from public, anon, authenticated",
            normalized_migration,
        )
        self.assertIn(
            "grant execute on function public.list_notification_audience"
            f"{signature} to service_role",
            normalized_migration,
        )

    def test_notification_foundation_migration_has_isolated_delivery_state(
        self,
    ) -> None:
        migration = NOTIFICATION_FOUNDATION_MIGRATION.read_text()

        for expected in (
            '"contacts"',
            '"subscription_lists"',
            '"list_subscriptions"',
            '"contact_compliance"',
            '"contact_imports"',
            '"contact_import_rows"',
            '"notification_broadcasts"',
            '"notifications"',
            '"notification_deliveries"',
            '"notification_suppressions"',
            '"subscription_events"',
            "contacts_account_email_hash_key",
            "notification_broadcasts_account_idempotency_key",
            "notifications_account_dedupe_key",
            "notification_deliveries_notification_channel_key",
            "server_default=sa.text(\"'active'\")",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_service_principal_migration_scopes_notification_callers(self) -> None:
        migration = SERVICE_PRINCIPAL_MIGRATION.read_text()

        for expected in (
            '"service_principals"',
            '"key_id"',
            '"secret_hash"',
            '"previous_secret_hash"',
            '"platform_account_id"',
            '"allowed_list_ids"',
            '"allowed_audience_types"',
            '"rate_limit_per_minute"',
            '"daily_recipient_quota"',
            '"per_recipient_hourly_cap"',
            "service_principals_status_check",
            "notification_broadcasts_service_principal_id_fkey",
            "notifications_service_principal_id_fkey",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_unsubscribe_event_migration_prevents_duplicate_token_events(self) -> None:
        migration = UNSUBSCRIBE_EVENT_IDEMPOTENCY_MIGRATION.read_text()

        self.assertIn(
            'down_revision: str | Sequence[str] | None = "202610180001"',
            migration,
        )
        self.assertIn("subscription_events_unsubscribe_delivery_key", migration)
        self.assertIn("event = 'unsubscribed' and delivery_id is not null", migration)

    def test_notification_feedback_migration_supports_pausing_and_correlation(
        self,
    ) -> None:
        migration = NOTIFICATION_FEEDBACK_MIGRATION.read_text()

        self.assertIn(
            'down_revision: str | Sequence[str] | None = "202610180002"',
            migration,
        )
        self.assertIn("'paused'", migration)
        self.assertIn("notification_deliveries_provider_message_idx", migration)

    def test_broker_replacement_promotions_clear_legacy_defaults(self) -> None:
        migration = BROKER_CREDENTIAL_LIFECYCLE_MIGRATION.read_text().lower()

        for marker in (
            "if p_is_default is false and v_was_default then",
            "if v_credential.is_default then",
        ):
            with self.subTest(marker=marker):
                branch = migration[
                    migration.index(marker) : migration.index(
                        "insert into public.credential_audit_events",
                        migration.index(marker),
                    )
                ]
                self.assertIn("update public.connected_broker_accounts", branch)
                self.assertIn("update public.broker_credentials", branch)
                self.assertIn("set is_default = false", branch)
                self.assertIn("status in ('pending_validation', 'active')", branch)

    def test_broker_lifecycle_migration_exposes_only_service_role_rpcs(self) -> None:
        migration = BROKER_CREDENTIAL_LIFECYCLE_MIGRATION.read_text().lower()
        normalized_migration = " ".join(migration.split())

        for function_name, signature in (
            (
                "update_broker_credential",
                "( uuid, uuid, uuid, text, text, boolean, jsonb )",
            ),
            ("revoke_broker_credential", "(uuid, uuid, uuid)"),
            (
                "record_broker_credential_lifecycle",
                "( uuid, uuid, uuid, uuid, text, text, text, jsonb )",
            ),
        ):
            with self.subTest(function_name=function_name):
                self.assertIn(
                    f"revoke all on function public.{function_name}"
                    f"{signature} from public,",
                    normalized_migration,
                )
                self.assertIn(
                    f"grant execute on function public.{function_name}"
                    f"{signature} to service_role",
                    normalized_migration,
                )

    def test_broker_mutation_secret_material_is_scoped_and_service_role_only(
        self,
    ) -> None:
        migration = BROKER_CREDENTIAL_MUTATION_SECRET_MIGRATION.read_text().lower()
        normalized_migration = " ".join(migration.split())

        self.assertIn(
            "broker_credentials.status in ('pending_validation', 'active', 'invalid')",
            normalized_migration,
        )
        self.assertNotIn(
            "status in ('pending_validation', 'active', 'invalid', 'revoked')",
            normalized_migration,
        )
        function_name = "get_broker_credential_mutation_secret_material"
        signature = "( uuid, uuid, uuid )"
        self.assertIn(
            f"revoke all on function public.{function_name}{signature} from public,",
            normalized_migration,
        )
        self.assertIn(
            f"grant execute on function public.{function_name}{signature}"
            " to service_role",
            normalized_migration,
        )

    def test_market_daily_features_migration_keeps_rows_reproducible(self) -> None:
        migration = MARKET_DAILY_FEATURES_MIGRATION.read_text()

        for expected in (
            'down_revision: str | Sequence[str] | None = "202610180003"',
            '"market_daily_features"',
            '"market_input_snapshots"',
            '"input_hash"',
            '"request_fingerprint"',
            '"provider_request_ids"',
            '"bars_snapshot_hash"',
            '"benchmark_snapshot_hash"',
            'sa.ForeignKey("market_input_snapshots.snapshot_hash")',
            "market_input_snapshots rows are immutable",
            "jsonb_array_length(bars) = bar_count",
            '"feature_version"',
            "data_status in ('fresh', 'stale', 'incomplete', 'missing')",
            '"market_daily_features_shared_key"',
            'postgresql_where=sa.text("platform_account_id is null")',
            'op.drop_table("market_daily_features")',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)
        self.assertIn(
            'sa.Column("sma_200", PRICE, nullable=True)',
            migration,
        )

    def test_ai_artifacts_migration_links_account_scoped_artifacts(self) -> None:
        migration = AI_ARTIFACTS_MIGRATION.read_text()

        for expected in (
            'revision: str = "202611150001"',
            'down_revision: str | Sequence[str] | None = "202611140001"',
            '"ai_artifacts"',
            '"platform_account_id", sa.String(length=64), nullable=False',
            'sa.ForeignKey("decision_runs.id")',
            "kind in ('trade_call_explanation', 'finalist_diligence')",
            "validation_result <> 'rejected' or rejection_reason is not null",
            '"ai_artifacts_account_run_idx"',
            'op.drop_table("ai_artifacts")',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)
        for column in (
            "prompt_hash",
            "prompt_source_sha",
            "model",
            "input_hash",
            "output",
            "output_hash",
            "validation_result",
            "rejection_reason",
            "started_at",
            "completed_at",
            "duration_ms",
            "requested_by_user_id",
        ):
            with self.subTest(column=column):
                self.assertIn(f'"{column}"', migration)
        for secret in ("api_key", "OPENAI", "authorization"):
            self.assertNotIn(secret, migration)

    def test_trade_plans_migration_scopes_plans_and_appends_events(self) -> None:
        migration = TRADE_PLANS_MIGRATION.read_text()

        for expected in (
            'revision: str = "202611120001"',
            'down_revision: str | Sequence[str] | None = "202611110001"',
            '"trade_plans"',
            '"trade_plan_events"',
            '"platform_account_id", sa.String(length=64), nullable=False',
            'sa.ForeignKey("decision_runs.id")',
            '"scan_run_id", sa.String(length=64), nullable=True',
            'sa.ForeignKey("trade_plans.id")',
            "setup_type in ('breakout_base', 'pullback_trend', 'reclaim')",
            "event_check in ('PASS', 'BLOCKED', 'NOT_CONFIGURED')",
            '"GAPPED_ABANDON"',
            '"CONVERTED"',
            "trade_plan_events rows are append-only",
            "before update or delete on trade_plan_events",
            'op.drop_table("trade_plan_events")',
            'op.drop_table("trade_plans")',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)
        for column in (
            "trigger",
            "entry_low",
            "entry_high",
            "invalidation_price",
            "invalidation_basis",
            "targets",
            "size_hint",
            "state",
            "valid_until",
            "parameters_version",
            "from_state",
            "to_state",
            "reason_code",
            "observed_price",
            "observed_at",
        ):
            with self.subTest(column=column):
                self.assertIn(f'"{column}"', migration)

    def test_regime_and_scan_runs_migration_scopes_scans_to_accounts(self) -> None:
        migration = REGIME_AND_SCAN_RUNS_MIGRATION.read_text()

        for expected in (
            'revision: str = "202611130001"',
            'down_revision: str | Sequence[str] | None = "202611120001"',
            '"market_regime_snapshots"',
            '"market_regime_snapshots_shared_key"',
            'postgresql_where=sa.text("platform_account_id is null")',
            '"scan_runs"',
            '"platform_account_id", sa.String(length=64), nullable=False',
            '"scan_runs_completed_check"',
            'op.drop_table("scan_runs")',
            'op.drop_table("market_regime_snapshots")',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)
        for column in (
            "spy_close",
            "spy_sma_50",
            "spy_sma_200",
            "breadth_above_sma50_pct",
            "spy_realized_vol_20",
            "spy_vol_percentile_252",
            "regime",
            "inputs_hash",
            "computed_at",
            "session_date",
            "universe_id",
            "universe_size",
            "feed",
            "filters",
            "match_count",
            "exclusions",
            "candidates",
            "finalists",
            "status",
            "started_at",
            "completed_at",
        ):
            with self.subTest(column=column):
                self.assertIn(f'"{column}"', migration)

    def test_plan_outcomes_migration_keeps_outcomes_and_sources_separate(
        self,
    ) -> None:
        migration = PLAN_OUTCOMES_MIGRATION.read_text()

        for expected in (
            'revision: str = "202611140001"',
            'down_revision: str | Sequence[str] | None = "202611130001"',
            '"plan_outcomes"',
            '"setup_calibration"',
            'sa.ForeignKey("trade_plans.id")',
            '"platform_account_id", sa.String(length=64), nullable=False',
            "outcome in ('t1_hit', 't2_hit', 'stopped', 'expired', 'abandoned')",
            "plan_outcomes rows are immutable",
            "(source = 'live' and platform_account_id is not null",
            "(source = 'backtest' and platform_account_id is null",
            '"setup_calibration_live_key"',
            '"setup_calibration_backtest_key"',
            'op.drop_table("setup_calibration")',
            'op.drop_table("plan_outcomes")',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)
        for column in (
            "plan_id",
            "setup_type",
            "regime_at_entry",
            "entry_price",
            "exit_reason",
            "outcome",
            "mfe_pct",
            "mae_pct",
            "mfe_r",
            "mae_r",
            "sessions_held",
            "ambiguous_bar",
            "closed_at",
            "parameters_version",
            "t1_before_stop_rate",
            "stop_rate",
            "expired_unfilled_rate",
            "horizon_expiry_rate",
            "median_mfe_pct",
            "median_mae_pct",
        ):
            with self.subTest(column=column):
                self.assertIn(f'"{column}"', migration)

    def test_worker_jobs_migration_adds_request_key_idempotency(self) -> None:
        migration = WORKER_JOB_MIGRATION.read_text()

        for expected in (
            '"request_key"',
            "worker_jobs_request_key_key",
            "worker_jobs_request_key_idx",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_worker_jobs_request_key_is_account_scoped(self) -> None:
        migration = WORKER_JOB_SCOPE_MIGRATION.read_text()

        for expected in (
            "worker_jobs_platform_account_request_key_key",
            '["platform_account_id", "request_key"]',
            "drop_constraint",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_worker_jobs_scope_migration_keeps_cutover_contract_explicit(
        self,
    ) -> None:
        migration = WORKER_JOB_SCOPE_MIGRATION.read_text()

        self.assertLess(
            migration.index('op.drop_constraint('),
            migration.index('op.create_unique_constraint('),
        )
        self.assertIn(
            '"worker_jobs_platform_account_request_key_key"',
            migration,
        )

    def test_worker_jobs_scope_migration_fails_closed_for_unsafe_downgrade(
        self,
    ) -> None:
        migration = WORKER_JOB_SCOPE_MIGRATION.read_text()

        self.assertIn("count(distinct platform_account_id)", migration)
        self.assertIn("Cannot downgrade worker job request-key scope", migration)
        self.assertIn("infra/scripts/rollback.sh", migration)

    def test_backtest_reproducibility_migration_adds_required_metadata(
        self,
    ) -> None:
        migration = BACKTEST_REPRODUCIBILITY_MIGRATION.read_text()

        for expected in (
            '"strategy_hash"',
            '"data_hash"',
            '"lean_engine_version"',
            '"parameters"',
            '"reproducibility_manifest"',
            "backtest_runs_reproducibility_idx",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_automation_deployment_controls_are_queryable(self) -> None:
        migration = AUTOMATION_DEPLOYMENT_CONTROLS_MIGRATION.read_text()

        for expected in (
            '"mode"',
            '"schedule"',
            '"caps"',
            "automation_deployments_mode_check",
            "automation_deployments_schedule_idx",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_automation_cycles_persist_lifecycle_and_idempotency(self) -> None:
        migration = AUTOMATION_CYCLES_MIGRATION.read_text()

        for expected in (
            '"automation_cycles"',
            '"input_snapshot"',
            '"decision"',
            '"action"',
            '"result"',
            '"idempotency_key"',
            '"automation_cycles_deployment_window_key"',
            '"automation_cycles_status_idx"',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_automation_cycle_pagination_is_account_scoped_and_ordered(self) -> None:
        migration = AUTOMATION_CYCLE_PAGINATION_MIGRATION.read_text()

        self.assertIn(
            "automation_cycles_platform_account_queued_at_idx",
            migration,
        )
        self.assertIn(
            '["platform_account_id", "queued_at", "id"]',
            migration,
        )

    def test_scheduler_due_index_covers_normalized_schedule_lookup(self) -> None:
        migration = SCHEDULER_DUE_INDEX_MIGRATION.read_text().lower()

        self.assertIn("automation_deployments_due_schedule_idx", migration)
        self.assertIn("status", migration)
        self.assertIn("environment", migration)
        self.assertIn("lower(btrim(schedule))", migration)

    def test_durable_portfolio_sync_migration_preserves_safe_state(self) -> None:
        migration = DURABLE_PORTFOLIO_SYNC_MIGRATION.read_text()

        for expected in (
            '"connected_financial_accounts"',
            '"portfolio_snapshots"',
            '"account_payload"',
            '"snapshot_payload"',
            "connected_financial_accounts_account_key",
            "portfolio_snapshots_account_key",
            "sync_errors",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

        for disallowed in ("api_key", "api_secret", "raw_secret", "secret_ref"):
            with self.subTest(disallowed=disallowed):
                self.assertNotIn(disallowed, migration.lower())

    def test_portfolio_sync_ordering_migration_persists_start_time(self) -> None:
        migration = PORTFOLIO_SYNC_ORDERING_MIGRATION.read_text()

        for expected in (
            '"sync_started_at"',
            '"portfolio_snapshots_platform_sync_started_idx"',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migration)

    def test_worker_release_evidence_sources_match_migrated_columns(self) -> None:
        migrations = "\n".join(
            path.read_text()
            for path in (
                ALEMBIC_MIGRATION,
                PAPER_ORDER_MIGRATION,
                DURABLE_PORTFOLIO_SYNC_MIGRATION,
                STRATEGY_LIFECYCLE_MIGRATION,
                RISK_LIMIT_OVERRIDES_MIGRATION,
                PAPER_ORDER_RECOVERY_MIGRATION,
            )
        )
        for expected in (
            '"connected_financial_accounts"',
            '"portfolio_snapshots"',
            '"strategy_policy_versions"',
            '"strategy_policy_events"',
            '"risk_policy_versions"',
            '"risk_limit_overrides"',
            '"backtest_runs"',
            '"paper_order_recovery_events"',
            '"paper_orders"',
            '"worker_jobs"',
            '"retention_policies"',
            '"created_at"',
            '"updated_at"',
            '"reconciled_at"',
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, migrations)
