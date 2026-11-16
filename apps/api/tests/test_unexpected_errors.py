import unittest
from unittest.mock import patch

from app.config import settings
from app.main import API_CONTRACT_VERSION, app
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
ORIGIN = "https://stakes.vinod.one"


class UnexpectedErrorResponseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_local_auth_token = settings.local_auth_token
        self.original_local_auth_user_id = settings.local_auth_user_id
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"
        settings.local_auth_user_id = "usr-admin"

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.local_auth_user_id = self.original_local_auth_user_id

    def test_unexpected_errors_stay_readable_by_the_browser(self) -> None:
        client = TestClient(app, raise_server_exceptions=False)
        with patch(
            "app.main.refresh_broker_credential_portfolio",
            side_effect=KeyError("provider"),
        ):
            response = client.post(
                f"/accounts/{ACCOUNT_ID}/broker-credentials/credential-1/sync",
                headers={
                    "Authorization": "Bearer local-test-token",
                    "Origin": ORIGIN,
                    "X-Request-Id": "req-sync-1",
                },
            )

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.headers["access-control-allow-origin"], ORIGIN)
        self.assertEqual(
            response.headers["x-stakes-contract-version"],
            str(API_CONTRACT_VERSION),
        )
        self.assertEqual(response.headers["x-request-id"], "req-sync-1")
        error = response.json()["error"]
        self.assertEqual(error["code"], "INTERNAL_SERVER_ERROR")
        self.assertEqual(error["details"]["exception_type"], "KeyError")
        self.assertEqual(error["details"]["request_id"], "req-sync-1")
        self.assertIn("KeyError, request req-sync-1", error["message"])
        self.assertNotIn("provider", error["message"])


if __name__ == "__main__":
    unittest.main()
