import unittest

from app.main import API_CONTRACT_VERSION, app
from fastapi.testclient import TestClient


class ApiLoggingTests(unittest.TestCase):
    def test_request_log_includes_trace_fields(self) -> None:
        client = TestClient(app)

        with self.assertLogs("stakes-api", level="INFO") as captured:
            response = client.get(
                "/health",
                headers={"x-request-id": "request-log-test"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["x-request-id"], "request-log-test")
        self.assertEqual(
            response.headers["x-stakes-contract-version"],
            str(API_CONTRACT_VERSION),
        )
        log_output = "\n".join(captured.output)
        self.assertIn("api request completed", log_output)
        self.assertIn("method=GET", log_output)
        self.assertIn("path=/health", log_output)
        self.assertIn("status_code=200", log_output)
        self.assertIn("request_id=request-log-test", log_output)

    def test_failed_request_is_logged(self) -> None:
        client = TestClient(app)

        with self.assertLogs("stakes-api", level="WARNING") as captured:
            response = client.get("/me", headers={"x-request-id": "failed-request"})

        self.assertEqual(response.status_code, 401)
        log_output = "\n".join(captured.output)
        self.assertIn("api request completed", log_output)
        self.assertIn("path=/me", log_output)
        self.assertIn("status_code=401", log_output)
        self.assertIn("request_id=failed-request", log_output)

    def test_rejects_unsupported_contract_version(self) -> None:
        client = TestClient(app)

        response = client.get(
            "/health",
            headers={"x-stakes-contract-version": "999"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"],
            "API_CONTRACT_VERSION_UNSUPPORTED",
        )
        self.assertEqual(
            response.headers["x-stakes-contract-version"],
            str(API_CONTRACT_VERSION),
        )

    def test_rejects_previous_contract_version(self) -> None:
        client = TestClient(app)

        response = client.get(
            "/health",
            headers={"x-stakes-contract-version": "1"},
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["error"]["code"],
            "API_CONTRACT_VERSION_UNSUPPORTED",
        )
