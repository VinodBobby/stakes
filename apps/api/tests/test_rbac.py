import unittest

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
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.local_auth_user_id = self.original_local_auth_user_id
        settings.local_auth_email = self.original_local_auth_email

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
