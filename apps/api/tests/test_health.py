import unittest
from unittest.mock import patch

from app.main import app
from app.schemas import ComponentHealthResponse, ReadinessResponse
from fastapi.testclient import TestClient


class HealthTests(unittest.TestCase):
    def test_health(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "service": "stakes-api",
                "status": "ok",
                "version": "0.2.0",
            },
        )

    def test_readiness_returns_ok_when_components_are_ok(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        readiness = ReadinessResponse(
            service="stakes-api",
            status="ok",
            version="0.2.0",
            checks=[
                ComponentHealthResponse(
                    name="database",
                    status="ok",
                    message="Database connection succeeded.",
                    details={},
                )
            ],
        )

        with patch("app.main.build_readiness", return_value=readiness):
            response = client.get("/health/ready")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual(response.json()["checks"][0]["name"], "database")

    def test_readiness_returns_503_with_actionable_component_details(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        readiness = ReadinessResponse(
            service="stakes-api",
            status="fail",
            version="0.2.0",
            checks=[
                ComponentHealthResponse(
                    name="alpaca_paper",
                    status="fail",
                    message=(
                        "Alpaca paper credentials are missing; "
                        "Doppler may not be injected."
                    ),
                    details={
                        "missing_env": [
                            "ALPACA_PAPER_API_KEY",
                            "ALPACA_PAPER_API_SECRET",
                        ],
                        "mode": "live",
                    },
                )
            ],
        )

        with patch("app.main.build_readiness", return_value=readiness):
            response = client.get("/health/ready")

        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["status"], "fail")
        self.assertEqual(body["checks"][0]["name"], "alpaca_paper")
        self.assertEqual(
            body["checks"][0]["details"]["missing_env"],
            ["ALPACA_PAPER_API_KEY", "ALPACA_PAPER_API_SECRET"],
        )
