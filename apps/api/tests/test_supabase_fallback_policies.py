import os
import unittest
from unittest.mock import patch

import httpx
from app.config import settings
from app.schemas import (
    BrokerCredentialResolutionRequest,
    UpdateBrokerFallbackPolicyRequest,
    UserProfileResponse,
)
from app.supabase_fallback_policies import (
    get_broker_fallback_policy,
    resolve_broker_credential_source,
    update_broker_fallback_policy,
)

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
PROFILE = UserProfileResponse(
    user_id="00000000-0000-0000-0000-000000000001",
    email="operator@example.com",
    display_name="Operator",
    profile_type="admin",
    status="active",
    assigned_platform_account_id=None,
    accessible_platform_account_ids=[ACCOUNT_ID],
    allowed_actions=[],
    restricted_actions=[],
    last_login_at="2026-05-27T04:00:00Z",
)


def policy_row(
    *,
    fallback_allowed: bool = True,
    status: str = "active",
) -> dict[str, object]:
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "platform_account_id": ACCOUNT_ID,
        "provider": "alpaca",
        "environment": "paper",
        "fallback_source": "env_paper_fallback",
        "fallback_allowed": fallback_allowed,
        "status": status,
        "reason": "Paper fallback allowed for onboarding",
        "last_used_at": None,
        "updated_at": "2026-05-27T04:00:00Z",
    }


class SupabaseFallbackPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_supabase_url = settings.supabase_url
        self.original_supabase_service_role_key = settings.supabase_service_role_key

    def tearDown(self) -> None:
        settings.supabase_url = self.original_supabase_url
        settings.supabase_service_role_key = self.original_supabase_service_role_key

    def test_default_policy_labels_env_paper_fallback_availability(self) -> None:
        settings.supabase_url = ""
        settings.supabase_service_role_key = ""
        env = {
            "ALPACA_PAPER_API_KEY": "paper-key",
            "ALPACA_PAPER_API_SECRET": "paper-secret",
        }

        with patch.dict(os.environ, env, clear=True):
            policy = get_broker_fallback_policy(PROFILE, ACCOUNT_ID)

        self.assertIsNone(policy.id)
        self.assertTrue(policy.fallback_allowed)
        self.assertTrue(policy.fallback_available)
        self.assertEqual(policy.display_label, "Environment Alpaca paper fallback")
        self.assertFalse(policy.raw_credentials_exposed)

    def test_update_policy_upserts_service_role_metadata(self) -> None:
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

        class PolicyClientStub:
            last_json: dict[str, object] | None = None

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "PolicyClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, object],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.last_json = json
                return httpx.Response(
                    201,
                    json=[policy_row(fallback_allowed=False, status="disabled")],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch("app.supabase_fallback_policies.httpx.Client", PolicyClientStub):
            policy = update_broker_fallback_policy(
                PROFILE,
                ACCOUNT_ID,
                UpdateBrokerFallbackPolicyRequest(
                    fallback_allowed=False,
                    reason="User credentials required",
                ),
            )

        self.assertFalse(policy.fallback_allowed)
        self.assertEqual(policy.status, "disabled")
        self.assertEqual(
            PolicyClientStub.last_json,
            {
                "platform_account_id": ACCOUNT_ID,
                "provider": "alpaca",
                "environment": "paper",
                "fallback_source": "env_paper_fallback",
                "fallback_allowed": False,
                "status": "disabled",
                "reason": "User credentials required",
                "updated_by": PROFILE.user_id,
            },
        )

    def test_resolver_prefers_active_user_credential(self) -> None:
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

        class PolicyClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "PolicyClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, path: str, params: dict[str, str]) -> httpx.Response:
                payload = (
                    [
                        {
                            "id": "22222222-2222-2222-2222-222222222222",
                            "connected_broker_account_id": (
                                "33333333-3333-3333-3333-333333333333"
                            ),
                        }
                    ]
                    if path == "/rest/v1/broker_credentials"
                    else [policy_row()]
                )
                return httpx.Response(
                    200,
                    json=payload,
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

        with patch("app.supabase_fallback_policies.httpx.Client", PolicyClientStub):
            resolution = resolve_broker_credential_source(PROFILE, ACCOUNT_ID)

        self.assertEqual(resolution.credential_source, "user_supplied")
        self.assertEqual(
            resolution.broker_credential_id,
            "22222222-2222-2222-2222-222222222222",
        )
        self.assertIsNone(resolution.credential_audit_event_id)
        self.assertEqual(PolicyClientStub.posts, [])

    def test_resolver_prefers_selected_schwab_credential_without_fallback(self) -> None:
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

        class PolicyClientStub:
            broker_params: dict[str, str] | None = None

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "PolicyClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, path: str, params: dict[str, str]) -> httpx.Response:
                self.__class__.broker_params = params
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "22222222-2222-2222-2222-222222222222",
                            "connected_broker_account_id": (
                                "33333333-3333-3333-3333-333333333333"
                            ),
                            "provider_account_id": "hash-ira",
                        }
                    ],
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

        with patch("app.supabase_fallback_policies.httpx.Client", PolicyClientStub):
            resolution = resolve_broker_credential_source(
                PROFILE,
                ACCOUNT_ID,
                BrokerCredentialResolutionRequest(
                    provider="schwab",
                    environment="live",
                    provider_account_id="hash-ira",
                ),
            )

        self.assertEqual(resolution.provider, "schwab")
        self.assertEqual(resolution.environment, "live")
        self.assertEqual(resolution.credential_source, "user_supplied")
        self.assertFalse(resolution.fallback_allowed)
        self.assertFalse(resolution.fallback_available)
        self.assertEqual(
            PolicyClientStub.broker_params,
            {
                "supabase_user_id": f"eq.{PROFILE.user_id}",
                "platform_account_id": f"eq.{ACCOUNT_ID}",
                "provider": "eq.schwab",
                "environment": "eq.live",
                "status": "eq.active",
                "select": "id,connected_broker_account_id,provider_account_id",
                "limit": "1",
                "provider_account_id": "eq.hash-ira",
            },
        )

    def test_resolver_does_not_fallback_for_missing_schwab_credential(self) -> None:
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

        class PolicyClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "PolicyClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, path: str, params: dict[str, str]) -> httpx.Response:
                return httpx.Response(
                    200,
                    json=[],
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

        with patch("app.supabase_fallback_policies.httpx.Client", PolicyClientStub):
            resolution = resolve_broker_credential_source(
                PROFILE,
                ACCOUNT_ID,
                BrokerCredentialResolutionRequest(
                    provider="schwab",
                    environment="live",
                ),
            )

        self.assertEqual(resolution.provider, "schwab")
        self.assertEqual(resolution.credential_source, "none")
        self.assertEqual(resolution.reason_codes, ["USER_CREDENTIAL_REQUIRED"])
        self.assertFalse(resolution.fallback_allowed)
        self.assertIsNone(resolution.fallback_policy_id)

    def test_resolver_labels_missing_robinhood_crypto_credential(self) -> None:
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

        class PolicyClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "PolicyClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, path: str, params: dict[str, str]) -> httpx.Response:
                return httpx.Response(
                    200,
                    json=[],
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

        with patch("app.supabase_fallback_policies.httpx.Client", PolicyClientStub):
            resolution = resolve_broker_credential_source(
                PROFILE,
                ACCOUNT_ID,
                BrokerCredentialResolutionRequest(
                    provider="robinhood",
                    environment="live",
                ),
            )

        self.assertEqual(resolution.provider, "robinhood")
        self.assertEqual(resolution.credential_source, "none")
        self.assertEqual(
            resolution.display_label,
            "No Robinhood Crypto live credential available",
        )
        self.assertEqual(resolution.reason_codes, ["USER_CREDENTIAL_REQUIRED"])
        self.assertFalse(resolution.fallback_allowed)

    def test_resolver_uses_and_audits_allowed_env_paper_fallback(self) -> None:
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"
        env = {
            "ALPACA_PAPER_API_KEY": "paper-key",
            "ALPACA_PAPER_API_SECRET": "paper-secret",
        }

        class PolicyClientStub:
            posts: list[dict[str, object]] = []
            patches: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "PolicyClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, path: str, params: dict[str, str]) -> httpx.Response:
                if path == "/rest/v1/broker_credentials":
                    payload: list[dict[str, object]] = []
                elif path == "/rest/v1/app_user_profiles":
                    payload = [{"id": "44444444-4444-4444-4444-444444444444"}]
                else:
                    payload = [policy_row()]
                return httpx.Response(
                    200,
                    json=payload,
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

            def post(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, object],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    201,
                    json=[{"id": "55555555-5555-5555-5555-555555555555"}],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def patch(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.patches.append({"path": path, "json": json})
                return httpx.Response(
                    204,
                    request=httpx.Request(
                        "PATCH",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with (
            patch.dict(os.environ, env, clear=True),
            patch("app.supabase_fallback_policies.httpx.Client", PolicyClientStub),
        ):
            resolution = resolve_broker_credential_source(PROFILE, ACCOUNT_ID)

        self.assertEqual(resolution.credential_source, "env_paper_fallback")
        self.assertEqual(
            resolution.credential_audit_event_id,
            "55555555-5555-5555-5555-555555555555",
        )
        self.assertIsNotNone(resolution.local_audit_event_id)
        audit_payload = PolicyClientStub.posts[0]["json"]
        self.assertEqual(audit_payload["event_type"], "fallback_used")
        self.assertNotIn("paper-secret", str(audit_payload))
        self.assertEqual(
            PolicyClientStub.patches[0]["path"],
            "/rest/v1/broker_fallback_policies",
        )
