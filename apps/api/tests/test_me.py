import unittest

from app.main import app
from fastapi.testclient import TestClient


class MeTests(unittest.TestCase):
    def test_me_shape(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get("/me")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["profile_type"], "admin")
        self.assertEqual(len(body["accessible_platform_account_ids"]), 2)

    def test_deployed_web_origin_can_preflight_authenticated_me_request(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        for origin in ("https://stakes.vinod.one", "https://stakes-app.vercel.app"):
            with self.subTest(origin=origin):
                response = client.options(
                    "/me",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "GET",
                        "Access-Control-Request-Headers": "authorization",
                    },
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.headers["access-control-allow-origin"],
                    origin,
                )

    def test_profile_and_accounts_are_available(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        profile_response = client.get("/me/profile")
        accounts_response = client.get("/me/accounts")

        self.assertEqual(profile_response.status_code, 200)
        self.assertEqual(accounts_response.status_code, 200)
        self.assertEqual(profile_response.json()["profile_type"], "admin")
        self.assertEqual(accounts_response.json()[0]["name"], "Internal Strategy Lab")

    def test_platform_account_users_are_account_scoped(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

        response = client.get(f"/platform-accounts/{account_id}/users")

        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.json()), 1)

    def test_connected_accounts_are_available(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

        response = client.get(f"/accounts/{account_id}/connected-accounts")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["kind"], "paper")

    def test_admin_can_switch_active_account(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"

        response = client.post(
            "/me/active-account",
            json={"platform_account_id": account_id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["active_platform_account_id"], account_id)
