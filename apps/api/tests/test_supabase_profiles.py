import unittest
from unittest.mock import patch

import httpx
from app.auth import AuthContext
from app.config import settings
from app.identity import PLATFORM_ACCOUNTS
from app.supabase_profiles import resolve_or_create_profile
from fastapi import HTTPException


def auth_context(user_id: str, email: str) -> AuthContext:
    return AuthContext(
        user_id=user_id,
        email=email,
        role="authenticated",
        claims={"sub": user_id, "email": email, "role": "authenticated"},
    )


class SupabaseProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_supabase_url = settings.supabase_url
        self.original_supabase_service_role_key = settings.supabase_service_role_key
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

    def tearDown(self) -> None:
        settings.supabase_url = self.original_supabase_url
        settings.supabase_service_role_key = self.original_supabase_service_role_key

    def test_returns_existing_regular_profile(self) -> None:
        class ProfileClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "ProfileClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                path: str,
                params: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "supabase_user_id": "00000000-0000-0000-0000-000000000001",
                            "email": "analyst@example.com",
                            "display_name": "Analyst",
                            "profile_type": "regular_user",
                            "status": "active",
                            "assigned_platform_account_id": PLATFORM_ACCOUNTS[0].id,
                            "updated_at": "2026-05-27T04:00:00Z",
                            "created_at": "2026-05-27T04:00:00Z",
                        }
                    ],
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            profile = resolve_or_create_profile(
                auth_context(
                    "00000000-0000-0000-0000-000000000001",
                    "analyst@example.com",
                ),
                PLATFORM_ACCOUNTS,
            )

        self.assertEqual(profile.profile_type, "regular_user")
        self.assertEqual(
            profile.accessible_platform_account_ids,
            [PLATFORM_ACCOUNTS[0].id],
        )
        self.assertIn("View assigned account", profile.allowed_actions)

    def test_creates_profile_when_missing(self) -> None:
        class ProfileClientStub:
            posts: list[dict[str, str]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "ProfileClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                path: str,
                params: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    200,
                    json=[],
                    request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
                )

            def post(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.posts.append(json)
                return httpx.Response(
                    201,
                    json=[
                        {
                            "supabase_user_id": json["supabase_user_id"],
                            "email": json["email"],
                            "display_name": json["display_name"],
                            "profile_type": "regular_user",
                            "status": "active",
                            "assigned_platform_account_id": None,
                            "updated_at": "2026-05-27T04:00:00Z",
                            "created_at": "2026-05-27T04:00:00Z",
                        }
                    ],
                    request=httpx.Request("POST", f"https://project-ref.supabase.co{path}"),
                )

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            profile = resolve_or_create_profile(
                auth_context(
                    "00000000-0000-0000-0000-000000000002",
                    "new.user@example.com",
                ),
                PLATFORM_ACCOUNTS,
            )

        self.assertEqual(ProfileClientStub.posts[0]["display_name"], "New User")
        self.assertEqual(profile.status, "active")
        self.assertEqual(profile.accessible_platform_account_ids, [])

    def test_requires_service_role_key(self) -> None:
        settings.supabase_service_role_key = ""

        with self.assertRaises(HTTPException) as error:
            resolve_or_create_profile(
                auth_context(
                    "00000000-0000-0000-0000-000000000003",
                    "blocked@example.com",
                ),
                PLATFORM_ACCOUNTS,
            )

        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(
            error.exception.detail,
            "SUPABASE_PROFILE_STORE_NOT_CONFIGURED",
        )
