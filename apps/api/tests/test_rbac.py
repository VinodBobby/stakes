import unittest
from unittest.mock import patch

import httpx
from app.config import settings
from app.main import app
from fastapi.testclient import TestClient


class RbacTests(unittest.TestCase):
    lab_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
    etf_account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"

    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_local_auth_token = settings.local_auth_token
        self.original_local_auth_user_id = settings.local_auth_user_id
        self.original_local_auth_email = settings.local_auth_email
        self.original_supabase_url = settings.supabase_url
        self.original_supabase_publishable_key = settings.supabase_publishable_key
        self.original_supabase_service_role_key = settings.supabase_service_role_key
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.local_auth_user_id = self.original_local_auth_user_id
        settings.local_auth_email = self.original_local_auth_email
        settings.supabase_url = self.original_supabase_url
        settings.supabase_publishable_key = self.original_supabase_publishable_key
        settings.supabase_service_role_key = self.original_supabase_service_role_key

    def test_regular_user_can_read_assigned_account(self) -> None:
        self.use_regular_user()
        client = self.client()

        response = client.get(f"/accounts/{self.lab_account_id}/portfolio/current")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["platform_account_id"], self.lab_account_id)

    def test_regular_user_cannot_read_unassigned_account(self) -> None:
        self.use_regular_user()
        client = self.client()

        response = client.get(f"/accounts/{self.etf_account_id}/portfolio/current")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "PLATFORM_ACCOUNT_NOT_ALLOWED")

    def test_regular_user_cannot_manage_account_users(self) -> None:
        self.use_regular_user()
        client = self.client()

        response = client.get(f"/platform-accounts/{self.lab_account_id}/users")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "RBAC_ROLE_REQUIRED")

    def test_regular_user_cannot_patch_account_settings(self) -> None:
        self.use_regular_user()
        client = self.client()

        response = client.patch(f"/accounts/{self.lab_account_id}/settings")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "RBAC_ROLE_REQUIRED")

    def test_regular_user_cannot_patch_broker_credential(self) -> None:
        self.use_regular_user()
        client = self.client()

        with patch("app.routes.brokers.update_broker_credential") as update:
            response = client.patch(
                f"/accounts/{self.lab_account_id}/broker-credentials/credential-1",
                json={"is_default": True},
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "RBAC_ROLE_REQUIRED")
        update.assert_not_called()

    def test_regular_user_cannot_delete_broker_credential(self) -> None:
        self.use_regular_user()
        client = self.client()

        with patch("app.routes.brokers.remove_broker_credential") as remove:
            response = client.delete(
                f"/accounts/{self.lab_account_id}/broker-credentials/credential-1",
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "RBAC_ROLE_REQUIRED")
        remove.assert_not_called()

    def test_admin_broker_credential_mutations_reach_lifecycle_service(self) -> None:
        self.use_admin_user()
        client = self.client()
        response_body = {
            "id": "credential-1",
            "connected_broker_account_id": "connected-1",
            "platform_account_id": self.lab_account_id,
            "provider": "alpaca",
            "environment": "paper",
            "credential_source": "user_supplied",
            "secret_last4": "7890",
            "provider_account_id": None,
            "status": "active",
            "readiness_status": "validated",
            "validation_status": "validated",
            "sync_status": "ready",
            "execution_status": "ready",
            "is_default": True,
            "last_validated_at": None,
            "last_used_at": None,
            "created_at": "2026-05-27T04:00:00Z",
        }
        with patch(
            "app.routes.brokers.update_broker_credential",
            return_value=response_body,
        ) as update:
            response = client.patch(
                f"/accounts/{self.lab_account_id}/broker-credentials/credential-1",
                json={"is_default": True},
            )
        self.assertEqual(response.status_code, 200)
        update.assert_called_once()

        with patch(
            "app.routes.brokers.remove_broker_credential",
            return_value=response_body,
        ) as remove:
            response = client.delete(
                f"/accounts/{self.lab_account_id}/broker-credentials/credential-1",
            )
        self.assertEqual(response.status_code, 200)
        remove.assert_called_once()

    def test_regular_user_can_create_strategy_order_preview(self) -> None:
        self.use_regular_user()
        client = self.client()

        response = client.post(
            f"/accounts/{self.lab_account_id}/strategies/strat-aapl-cash/order-preview"
        )

        self.assertEqual(response.status_code, 200)

    def test_admin_can_manage_account_users(self) -> None:
        self.use_admin_user()
        client = self.client()

        response = client.get(f"/platform-accounts/{self.lab_account_id}/users")

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.json()), 1)

    def test_unknown_authenticated_user_has_no_account_memberships(self) -> None:
        settings.local_auth_user_id = "usr-new"
        settings.local_auth_email = "new-user@example.com"
        client = self.client()

        me_response = client.get("/me")
        accounts_response = client.get("/me/accounts")
        account_response = client.get(
            f"/accounts/{self.lab_account_id}/portfolio/current"
        )

        self.assertEqual(me_response.status_code, 200)
        self.assertIsNone(me_response.json()["active_platform_account_id"])
        self.assertEqual(accounts_response.status_code, 200)
        self.assertEqual(accounts_response.json(), [])
        self.assertEqual(account_response.status_code, 403)
        self.assertEqual(
            account_response.json()["detail"],
            "PLATFORM_ACCOUNT_NOT_ALLOWED",
        )

    def test_supabase_membership_scopes_account_access_and_account_list(self) -> None:
        settings.auth_mode = "supabase"
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_publishable_key = "sb_publishable_test"
        settings.supabase_service_role_key = "sb_service_role_test"
        client = TestClient(app)

        with (
            patch("app.auth.httpx.AsyncClient", SupabaseAuthClientStub),
            patch("app.supabase_profiles.httpx.Client", SupabaseProfileClientStub),
        ):
            accounts_response = client.get(
                "/me/accounts",
                headers={"Authorization": "Bearer supabase-session-jwt"},
            )
            allowed_response = client.get(
                f"/accounts/{self.lab_account_id}/portfolio/current",
                headers={"Authorization": "Bearer supabase-session-jwt"},
            )
            denied_response = client.get(
                f"/accounts/{self.etf_account_id}/portfolio/current",
                headers={"Authorization": "Bearer supabase-session-jwt"},
            )

        self.assertEqual(accounts_response.status_code, 200)
        self.assertEqual(
            [account["id"] for account in accounts_response.json()],
            [self.lab_account_id],
        )
        self.assertEqual(allowed_response.status_code, 200)
        self.assertEqual(denied_response.status_code, 403)
        self.assertEqual(
            denied_response.json()["detail"],
            "PLATFORM_ACCOUNT_NOT_ALLOWED",
        )

    def client(self) -> TestClient:
        return TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

    def use_regular_user(self) -> None:
        settings.local_auth_user_id = "usr-analyst"
        settings.local_auth_email = "analyst@stakes.example.com"

    def use_admin_user(self) -> None:
        settings.local_auth_user_id = "usr-admin"
        settings.local_auth_email = "admin@stakes.example.com"


class SupabaseAuthClientStub:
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
        return httpx.Response(
            200,
            json={
                "id": "00000000-0000-0000-0000-000000000001",
                "email": "analyst@example.com",
            },
            request=httpx.Request("GET", url),
        )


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
        if path == "/rest/v1/app_user_profiles":
            return _response(path, [_profile_row()])
        if path == "/rest/v1/platform_accounts":
            return _response(path, [_platform_account_row()])
        if path == "/rest/v1/account_memberships":
            return _response(path, [_membership_row()])
        return _response(path, [])


def _profile_row() -> dict[str, object]:
    return {
        "supabase_user_id": "00000000-0000-0000-0000-000000000001",
        "email": "analyst@example.com",
        "display_name": "Analyst",
        "profile_type": "regular_user",
        "status": "active",
        "assigned_platform_account_id": None,
        "updated_at": "2026-05-27T04:00:00Z",
        "created_at": "2026-05-27T04:00:00Z",
    }


def _membership_row() -> dict[str, object]:
    return {
        "supabase_user_id": "00000000-0000-0000-0000-000000000001",
        "platform_account_id": RbacTests.lab_account_id,
        "role": "auditor",
        "status": "active",
        "created_at": "2026-05-27T04:00:00Z",
    }


def _platform_account_row() -> dict[str, object]:
    return {
        "id": RbacTests.lab_account_id,
        "name": "Internal Strategy Lab",
        "status": "active",
        "default_currency": "USD",
        "created_at": "2026-01-18T14:30:00Z",
        "allowed_asset_classes": ["US equities", "ETFs", "cash"],
        "feature_flags": ["AI proposals", "Backtesting", "Paper deployment"],
        "risk_limits": {
            "maxStrategyAllocation": "25%",
            "maxSinglePosition": "10%",
            "minCashBuffer": "5%",
        },
        "kill_switch": "inactive",
    }


def _response(path: str, payload: list[dict[str, object]]) -> httpx.Response:
    return httpx.Response(
        200,
        json=payload,
        request=httpx.Request("GET", f"https://project-ref.supabase.co{path}"),
    )
