import unittest
from unittest.mock import patch

import httpx
from app.config import settings
from app.main import app
from fastapi.testclient import TestClient


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_local_auth_token = settings.local_auth_token
        self.original_supabase_url = settings.supabase_url
        self.original_supabase_publishable_key = settings.supabase_publishable_key
        self.original_supabase_service_role_key = settings.supabase_service_role_key
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.supabase_url = self.original_supabase_url
        settings.supabase_publishable_key = self.original_supabase_publishable_key
        settings.supabase_service_role_key = self.original_supabase_service_role_key

    def test_health_remains_public(self) -> None:
        client = TestClient(app)

        response = client.get("/health")

        self.assertEqual(response.status_code, 200)

    def test_protected_route_requires_bearer_token(self) -> None:
        client = TestClient(app)

        response = client.get("/me")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "AUTHORIZATION_REQUIRED")
        self.assertEqual(response.json()["error"]["category"], "auth")

    def test_protected_route_rejects_invalid_bearer_token(self) -> None:
        client = TestClient(app)

        response = client.get(
            "/me",
            headers={"Authorization": "Bearer wrong-token"},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "INVALID_AUTH_TOKEN")
        self.assertEqual(response.json()["error"]["category"], "auth")

    def test_protected_route_accepts_valid_bearer_token(self) -> None:
        client = TestClient(app)

        response = client.get(
            "/me",
            headers={"Authorization": "Bearer local-test-token"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["user_id"], "usr-admin")

    def test_supabase_mode_validates_token_with_auth_user_endpoint(self) -> None:
        settings.auth_mode = "supabase"
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_publishable_key = "sb_publishable_test"
        settings.supabase_service_role_key = "sb_service_role_test"
        client = TestClient(app)
        auth_response = httpx.Response(
            200,
            json={"id": "user-123", "email": "operator@example.com"},
            request=httpx.Request(
                "GET",
                "https://project-ref.supabase.co/auth/v1/user",
            ),
        )

        class SupabaseAuthClientStub:
            last_url: str | None = None
            last_headers: dict[str, str] | None = None

            def __init__(self, timeout: float) -> None:
                self.timeout = timeout

            async def __aenter__(self) -> "SupabaseAuthClientStub":
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def get(
                self,
                url: str,
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.last_url = url
                self.__class__.last_headers = headers
                return auth_response

        class SupabaseProfileClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "SupabaseProfileClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                path: str,
                params: dict[str, str],
            ) -> httpx.Response:
                if path == "/rest/v1/account_memberships":
                    return httpx.Response(
                        200,
                        json=[],
                        request=httpx.Request(
                            "GET",
                            f"https://project-ref.supabase.co{path}",
                        ),
                    )
                return httpx.Response(
                    200,
                    json=[
                        {
                            "supabase_user_id": "user-123",
                            "email": "operator@example.com",
                            "display_name": "Operator",
                            "profile_type": "regular_user",
                            "status": "active",
                            "assigned_platform_account_id": None,
                            "updated_at": "2026-05-27T04:00:00Z",
                            "created_at": "2026-05-27T04:00:00Z",
                        }
                    ],
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

        with (
            patch("app.auth.httpx.AsyncClient", SupabaseAuthClientStub),
            patch("app.supabase_profiles.httpx.Client", SupabaseProfileClientStub),
        ):
            response = client.get(
                "/me",
                headers={"Authorization": "Bearer supabase-session-jwt"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["user_id"], "user-123")
        self.assertEqual(
            SupabaseAuthClientStub.last_url,
            "https://project-ref.supabase.co/auth/v1/user",
        )
        headers = SupabaseAuthClientStub.last_headers
        self.assertIsNotNone(headers)
        if headers is None:
            self.fail("Supabase auth request headers were not captured.")
        self.assertEqual(headers["apikey"], "sb_publishable_test")
        self.assertEqual(
            headers["Authorization"],
            "Bearer supabase-session-jwt",
        )
