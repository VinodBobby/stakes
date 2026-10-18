import os
import unittest
from unittest.mock import patch

from app.config import Settings
from stakes_runtime.config import (
    EnvReader,
    WorkerProfile,
    read_broker_settings,
    read_execution_settings,
    read_notification_settings,
    validate_runtime_startup,
)
from stakes_runtime.errors import (
    ErrorCategory,
    ErrorDescriptor,
    StakesError,
    canonical_error_category,
    legacy_error_payload,
    legacy_http_payload,
)


class RuntimeConfigurationTests(unittest.TestCase):
    def test_local_demo_configuration_is_valid(self) -> None:
        with patch.dict(
            os.environ,
            {
                "STAKES_ENVIRONMENT": "local",
                "STAKES_AUTH_MODE": "local",
                "STAKES_DEMO_MODE": "true",
                "STAKES_LOCAL_AUTH_TOKEN": "local-test-token",
            },
            clear=True,
        ):
            settings = Settings()
            settings.validate_startup()

        self.assertTrue(settings.demo_mode)
        self.assertEqual(settings.environment, "local")

    def test_shared_runtime_rejects_memory_storage(self) -> None:
        with self.assertRaises(StakesError) as context:
            validate_runtime_startup(
                service="api",
                environment="shared",
                auth_mode="supabase",
                demo_mode=False,
                database_url="postgresql://stakes:stakes@db/stakes",
                redis_url="redis://redis:6379/0",
                supabase_url="https://example.supabase.co",
                supabase_key="publishable-key",
                required_secret_name="SUPABASE_PUBLISHABLE_KEY",
                stores={"STAKES_AUDIT_EVENT_STORE": "memory"},
            )

        self.assertEqual(context.exception.error_code, "MEMORY_STORE_UNSAFE")

    def test_unsafe_demo_mode_is_not_discarded(self) -> None:
        with self.assertRaises(StakesError) as context:
            validate_runtime_startup(
                service="api",
                environment="shared",
                auth_mode="supabase",
                demo_mode=True,
                database_url="postgresql://stakes:stakes@db/stakes",
                redis_url="redis://redis:6379/0",
                supabase_url="https://example.supabase.co",
                supabase_key="publishable-key",
                required_secret_name="SUPABASE_PUBLISHABLE_KEY",
            )

        self.assertEqual(context.exception.error_code, "DEMO_MODE_UNSAFE")

    def test_local_auth_requires_a_token(self) -> None:
        with self.assertRaises(StakesError) as context:
            validate_runtime_startup(
                service="api",
                environment="local",
                auth_mode="local",
                demo_mode=False,
                database_url="postgresql://stakes:stakes@localhost/stakes",
                redis_url="redis://localhost:6379/0",
                supabase_url="",
                supabase_key="",
                required_secret_name="SUPABASE_PUBLISHABLE_KEY",
            )

        self.assertEqual(context.exception.error_code, "CONFIGURATION_REQUIRED_MISSING")
        self.assertEqual(
            context.exception.details["missing"], ["STAKES_LOCAL_AUTH_TOKEN"]
        )

    def test_shared_runtime_requires_supabase_configuration(self) -> None:
        with self.assertRaises(StakesError) as context:
            validate_runtime_startup(
                service="api",
                environment="shared",
                auth_mode="supabase",
                demo_mode=False,
                database_url="postgresql://stakes:stakes@db/stakes",
                redis_url="redis://redis:6379/0",
                supabase_url="",
                supabase_key="",
                required_secret_name="SUPABASE_PUBLISHABLE_KEY",
            )

        self.assertEqual(context.exception.error_code, "CONFIGURATION_REQUIRED_MISSING")
        self.assertEqual(context.exception.failure_category, "configuration")
        self.assertEqual(
            context.exception.details["missing"],
            ["SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"],
        )

    def test_error_representations_keep_category_and_redacted_details(self) -> None:
        error = StakesError(
            ErrorDescriptor(
                code="PROVIDER_UNAVAILABLE",
                category=ErrorCategory.PROVIDER,
                message="The provider is temporarily unavailable.",
                retryable=True,
                http_status=503,
            ),
            details={
                "provider": "ALPACA",
                "context": [{"api_secret": "should-not-leak"}],
            },
        )

        self.assertEqual(error.http_detail()["category"], "provider")
        self.assertTrue(error.job_details(retry_scheduled=True)["retry_scheduled"])
        self.assertEqual(
            error.http_detail()["details"]["context"][0]["[REDACTED]"],
            "[REDACTED]",
        )
        self.assertEqual(
            error.ui_payload()["details"]["context"][0]["[REDACTED]"],
            "[REDACTED]",
        )
        self.assertNotIn("secret", repr(error.http_detail()).lower())
        self.assertEqual(error.audit_fields()["error_code"], "PROVIDER_UNAVAILABLE")

    def test_broker_timeout_is_typed_and_rejects_invalid_values(self) -> None:
        with self.assertRaises(StakesError) as context:
            read_broker_settings(
                EnvReader({"ALPACA_REQUEST_TIMEOUT_SECONDS": "not-a-number"})
            )

        self.assertEqual(context.exception.error_code, "CONFIGURATION_VALUE_INVALID")
        self.assertEqual(
            context.exception.details["field"], "ALPACA_REQUEST_TIMEOUT_SECONDS"
        )

    def test_provider_timeouts_are_positive_and_typed(self) -> None:
        with self.assertRaises(StakesError) as schwab_context:
            read_broker_settings(
                EnvReader({"SCHWAB_API_TIMEOUT_SECONDS": "-1"})
            )
        self.assertEqual(
            schwab_context.exception.details["field"],
            "SCHWAB_API_TIMEOUT_SECONDS",
        )

        with self.assertRaises(StakesError) as polymarket_context:
            read_broker_settings(
                EnvReader({"POLYMARKET_REQUEST_TIMEOUT_SECONDS": "invalid"})
            )
        self.assertEqual(
            polymarket_context.exception.details["field"],
            "POLYMARKET_REQUEST_TIMEOUT_SECONDS",
        )

    def test_execution_settings_validate_worker_ranges(self) -> None:
        with self.assertRaises(StakesError) as context:
            read_execution_settings(
                EnvReader(
                    {
                        "WORKER_LOCK_TTL_SECONDS": "301",
                        "WORKER_VISIBILITY_TIMEOUT_SECONDS": "300",
                    }
                )
            )

        self.assertEqual(context.exception.error_code, "CONFIGURATION_VALUE_INVALID")

    def test_execution_settings_define_isolated_worker_capacity_defaults(self) -> None:
        settings = read_execution_settings(EnvReader({}))

        self.assertEqual(settings.worker_profile, WorkerProfile.ALL)
        self.assertEqual(settings.worker_execution_concurrency, 2)
        self.assertEqual(settings.worker_synchronization_concurrency, 2)
        self.assertEqual(settings.worker_notifications_concurrency, 1)
        self.assertEqual(settings.worker_compute_concurrency, 1)
        self.assertEqual(settings.worker_execution_rate_per_minute, 120)
        self.assertEqual(settings.worker_synchronization_rate_per_minute, 120)
        self.assertEqual(settings.worker_notifications_rate_per_minute, 60)
        self.assertEqual(settings.worker_compute_rate_per_minute, 30)
        self.assertEqual(settings.worker_scheduler_lease_ttl_seconds, 60)
        self.assertEqual(settings.worker_metrics_interval_seconds, 30)
        self.assertEqual(settings.worker_queue_backpressure_limit, 8000)

    def test_execution_settings_reject_invalid_worker_profile(self) -> None:
        with self.assertRaises(StakesError) as context:
            read_execution_settings(EnvReader({"WORKER_PROFILE": "unknown"}))

        self.assertEqual(context.exception.error_code, "CONFIGURATION_VALUE_INVALID")

    def test_notification_settings_keep_delivery_disabled_by_default(self) -> None:
        settings = read_notification_settings(EnvReader({}))

        self.assertFalse(settings.email_enabled)
        self.assertEqual(settings.email_provider.value, "console")
        self.assertEqual(settings.smtp_port, 587)
        self.assertEqual(settings.ses_sns_topic_arn, "")
        self.assertFalse(settings.enforce_jurisdiction_rules)

    def test_enabled_smtp_requires_its_credentials(self) -> None:
        with self.assertRaises(StakesError) as context:
            read_notification_settings(
                EnvReader(
                    {
                        "NOTIFICATIONS_EMAIL_ENABLED": "true",
                        "NOTIFICATIONS_EMAIL_PROVIDER": "smtp",
                    }
                )
            )

        self.assertEqual(context.exception.error_code, "CONFIGURATION_REQUIRED_MISSING")
        self.assertEqual(
            context.exception.details["missing"],
            [
                "NOTIFICATIONS_SMTP_HOST",
                "NOTIFICATIONS_SMTP_USERNAME",
                "NOTIFICATIONS_SMTP_PASSWORD",
                "NOTIFICATIONS_EMAIL_FROM",
            ],
        )

    def test_legacy_http_categories_preserve_auth_and_tenancy_boundaries(self) -> None:
        self.assertEqual(
            canonical_error_category(
                "", error_code="AUTHORIZATION_REQUIRED"
            ).value,
            "auth",
        )
        self.assertEqual(
            legacy_http_payload(
                "CONNECTED_ACCOUNT_NOT_ALLOWED", status_code=403
            )["category"],
            "tenancy",
        )

    def test_internal_error_category_matches_shared_contract(self) -> None:
        self.assertEqual(ErrorCategory.INTERNAL.value, "internal")
        self.assertEqual(
            canonical_error_category("internal").value,
            "internal",
        )
        self.assertEqual(
            legacy_http_payload(
                {"code": "INTERNAL_SERVER_ERROR", "category": "internal"},
                status_code=500,
            )["category"],
            "internal",
        )

    def test_legacy_error_payload_prefers_specific_error_category(self) -> None:
        error = RuntimeError("api_secret=LEAKED")
        error.error_code = "AUTHORIZATION_REQUIRED"  # type: ignore[attr-defined]
        error.failure_category = "terminal"  # type: ignore[attr-defined]

        payload = legacy_error_payload(error, retry_scheduled=False)

        self.assertEqual(payload["category"], "auth")
        self.assertEqual(payload["message"], "Worker job failed.")
        self.assertNotIn("LEAKED", repr(payload))
