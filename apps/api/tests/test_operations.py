import unittest

from app.main import app
from fastapi.testclient import TestClient


class OperationsTests(unittest.TestCase):
    account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

    def test_account_operations_endpoints_are_available(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        for path in [
            f"/accounts/{self.account_id}/jobs",
            f"/accounts/{self.account_id}/alerts",
            f"/accounts/{self.account_id}/deployments",
            f"/accounts/{self.account_id}/risk-checks",
            f"/accounts/{self.account_id}/provider-requests",
        ]:
            response = client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIsInstance(response.json(), list)

    def test_risk_settings_and_retention_are_account_scoped(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        risk_response = client.get(f"/accounts/{self.account_id}/risk-policy")
        settings_response = client.get(f"/accounts/{self.account_id}/settings")
        retention_response = client.get(
            f"/accounts/{self.account_id}/retention-policy"
        )

        self.assertEqual(risk_response.status_code, 200)
        self.assertEqual(settings_response.status_code, 200)
        self.assertEqual(retention_response.status_code, 200)
        self.assertTrue(risk_response.json()["paper_only"])
        self.assertFalse(settings_response.json()["raw_debug_payloads_enabled"])
        self.assertFalse(retention_response.json()["full_historical_ohlcv_persisted"])

    def test_connected_account_positions_do_not_include_cash(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            f"/accounts/{self.account_id}/connected-accounts/cfa-paper-lab/positions"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreater(len(body), 0)
        self.assertNotIn("CASH", [position["symbol"] for position in body])

    def test_provider_requests_do_not_expose_raw_payloads(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(f"/accounts/{self.account_id}/provider-requests")

        self.assertEqual(response.status_code, 200)
        self.assertGreater(len(response.json()), 0)
        self.assertTrue(
            all(not request["raw_payload_stored"] for request in response.json())
        )
