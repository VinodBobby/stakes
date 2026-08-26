import os
import unittest
from unittest.mock import patch

from app.config import Settings
from stakes_runtime.config import validate_runtime_startup
from stakes_runtime.errors import ErrorCategory, ErrorDescriptor, StakesError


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
