import unittest

from app.main import app
from fastapi.testclient import TestClient


class HealthTests(unittest.TestCase):
    def test_health(self) -> None:
        client = TestClient(app)

        response = client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "service": "stakes-api",
                "status": "ok",
                "version": "0.1.0",
            },
        )
