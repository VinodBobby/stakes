import unittest
from unittest.mock import patch

import httpx
from app.auth import AuthContext
from app.config import settings
from app.identity import PLATFORM_ACCOUNTS
from app.supabase_profiles import (
    list_accessible_platform_accounts,
    list_account_context_audit_events,
    list_account_membership_profiles,
    persist_active_platform_account,
    resolve_or_create_profile,
    update_platform_account_kill_switch,
)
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
                if path == "/rest/v1/app_user_profiles":
                    return _response(path, [_profile_row()])
                if path == "/rest/v1/account_memberships":
                    return _response(path, [_membership_row(role="strategy_author")])
                return _response(path, [])

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            profile = resolve_or_create_profile(
                auth_context(
                    "00000000-0000-0000-0000-000000000001",
                    "analyst@example.com",
                )
            )

        self.assertEqual(profile.profile_type, "regular_user")
        self.assertEqual(
            profile.accessible_platform_account_ids,
            [PLATFORM_ACCOUNTS[0].id],
        )
        self.assertIn("Create strategy drafts", profile.allowed_actions)

    def test_lists_only_membership_scoped_platform_accounts(self) -> None:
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
                if (
                    path == "/rest/v1/account_memberships"
                    and "supabase_user_id" in params
                ):
                    return _response(path, [_membership_row()])
                if path == "/rest/v1/platform_accounts":
                    return _response(
                        path,
                        [_platform_account_row(PLATFORM_ACCOUNTS[0])],
                    )
                if path == "/rest/v1/account_memberships":
                    return _response(path, [_membership_row()])
                return _response(path, [])

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            accounts = list_accessible_platform_accounts(
                auth_context(
                    "00000000-0000-0000-0000-000000000001",
                    "analyst@example.com",
                )
            )

        self.assertEqual(
            [account.id for account in accounts],
            [PLATFORM_ACCOUNTS[0].id],
        )
        self.assertEqual(accounts[0].member_count, 1)

    def test_persists_kill_switch_for_worker_guard(self) -> None:
        calls: list[dict[str, object]] = []

        class ProfileClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "ProfileClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def patch(
                self,
                path: str,
                *,
                params: dict[str, str],
                json: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                calls.append(
                    {
                        "path": path,
                        "params": params,
                        "json": json,
                        "headers": headers,
                    }
                )
                return httpx.Response(
                    204,
                    request=httpx.Request("PATCH", "https://project-ref.supabase.co"),
                )

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            update_platform_account_kill_switch(PLATFORM_ACCOUNTS[0].id, armed=True)

        self.assertEqual(calls[0]["path"], "/rest/v1/platform_accounts")
        self.assertEqual(calls[0]["params"], {"id": f"eq.{PLATFORM_ACCOUNTS[0].id}"})
        self.assertEqual(calls[0]["json"], {"kill_switch": "armed"})

    def test_persists_active_account_preference_for_user(self) -> None:
        calls: list[dict[str, object]] = []

        class ProfileClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "ProfileClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                *,
                json: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                calls.append(
                    {
                        "path": path,
                        "params": {},
                        "json": json,
                        "headers": headers,
                    }
                )
                return httpx.Response(
                    200,
                    json=[
                        {
                            "active_platform_account_id": PLATFORM_ACCOUNTS[1].id,
                        }
                    ],
                    request=httpx.Request(
                        "POST",
                        "https://project-ref.supabase.co",
                    ),
                )

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            persist_active_platform_account(
                auth_context(
                    "00000000-0000-0000-0000-000000000001",
                    "analyst@example.com",
                ),
                PLATFORM_ACCOUNTS[1].id,
            )

        self.assertEqual(calls[0]["path"], "/rest/v1/rpc/set_active_platform_account")
        self.assertEqual(calls[0]["params"], {})
        self.assertEqual(
            calls[0]["json"],
            {
                "p_supabase_user_id":
                "00000000-0000-0000-0000-000000000001",
                "p_platform_account_id": PLATFORM_ACCOUNTS[1].id,
            },
        )
        self.assertEqual(calls[0]["headers"], {"Prefer": "return=representation"})

    def test_atomic_active_account_switch_surfaces_transaction_failure(self) -> None:
        class ProfileClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "ProfileClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                *,
                json: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    500,
                    json={"message": "audit insert failed"},
                    request=httpx.Request(
                        "POST",
                        "https://project-ref.supabase.co",
                    ),
                )

        with (
            patch("app.supabase_profiles.httpx.Client", ProfileClientStub),
            self.assertRaises(HTTPException) as error,
        ):
            persist_active_platform_account(
                auth_context(
                    "00000000-0000-0000-0000-000000000001",
                    "analyst@example.com",
                ),
                PLATFORM_ACCOUNTS[1].id,
            )

        self.assertEqual(error.exception.status_code, 503)

    def test_lists_account_context_audits_in_canonical_shape(self) -> None:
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
                self.params = params
                if path == "/rest/v1/account_context_audit_events":
                    return _response(
                        path,
                        [
                            {
                                "id": "audit-row-1",
                                "supabase_user_id": (
                                    "00000000-0000-0000-0000-000000000001"
                                ),
                                "platform_account_id": PLATFORM_ACCOUNTS[0].id,
                                "event_type": "active_account_selected",
                                "created_at": "2026-08-23T23:00:00Z",
                            }
                        ],
                    )
                return _response(path, [])

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            events = list_account_context_audit_events(PLATFORM_ACCOUNTS[0].id)

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].action, "account.context_switched")
        self.assertEqual(events[0].object_type, "platform_account")
        self.assertEqual(events[0].actor_type, "user")
        self.assertEqual(events[0].idempotency_key, "audit:account-context-audit-row-1")

    def test_lists_account_users_from_memberships(self) -> None:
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
                if path == "/rest/v1/account_memberships":
                    return _response(path, [_membership_row(role="auditor")])
                if path == "/rest/v1/app_user_profiles":
                    return _response(path, [_profile_row()])
                return _response(path, [])

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            profiles = list_account_membership_profiles(PLATFORM_ACCOUNTS[0].id)

        self.assertEqual(
            [profile.user_id for profile in profiles],
            [_profile_row()["supabase_user_id"]],
        )
        self.assertEqual(
            profiles[0].accessible_platform_account_ids,
            [PLATFORM_ACCOUNTS[0].id],
        )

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
                return _response(path, [])

            def post(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, str],
                headers: dict[str, str],
            ) -> httpx.Response:
                self.__class__.posts.append(json)
                return _response(
                    path,
                    [
                        _profile_row(
                            supabase_user_id=json["supabase_user_id"],
                            email=json["email"],
                            display_name=json["display_name"],
                            assigned_platform_account_id=None,
                        )
                    ],
                    method="POST",
                )

        with patch("app.supabase_profiles.httpx.Client", ProfileClientStub):
            profile = resolve_or_create_profile(
                auth_context(
                    "00000000-0000-0000-0000-000000000002",
                    "new.user@example.com",
                )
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
                )
            )

        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(
            error.exception.detail,
            "SUPABASE_PROFILE_STORE_NOT_CONFIGURED",
        )


def _profile_row(
    *,
    supabase_user_id: str = "00000000-0000-0000-0000-000000000001",
    email: str = "analyst@example.com",
    display_name: str = "Analyst",
    assigned_platform_account_id: str | None = None,
    active_platform_account_id: str | None = None,
) -> dict[str, object]:
    return {
        "supabase_user_id": supabase_user_id,
        "email": email,
        "display_name": display_name,
        "profile_type": "regular_user",
        "status": "active",
        "assigned_platform_account_id": assigned_platform_account_id,
        "active_platform_account_id": active_platform_account_id,
        "updated_at": "2026-05-27T04:00:00Z",
        "created_at": "2026-05-27T04:00:00Z",
    }


def _membership_row(
    *,
    role: str = "auditor",
    platform_account_id: str = PLATFORM_ACCOUNTS[0].id,
) -> dict[str, object]:
    return {
        "supabase_user_id": "00000000-0000-0000-0000-000000000001",
        "platform_account_id": platform_account_id,
        "role": role,
        "status": "active",
        "created_at": "2026-05-27T04:00:00Z",
    }


def _platform_account_row(account) -> dict[str, object]:
    return account.model_dump(mode="json", exclude={"member_count"})


def _response(
    path: str,
    payload: list[dict[str, object]],
    *,
    method: str = "GET",
) -> httpx.Response:
    return httpx.Response(
        200 if method == "GET" else 201,
        json=payload,
        request=httpx.Request(method, f"https://project-ref.supabase.co{path}"),
    )
