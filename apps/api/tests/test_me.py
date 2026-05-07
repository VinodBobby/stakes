import unittest

from app.main import app
from fastapi.testclient import TestClient


class MeTests(unittest.TestCase):
    def test_me_shape(self) -> None:
        client = TestClient(app)

        response = client.get("/me")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["profile_type"], "admin")
        self.assertEqual(body["accessible_platform_account_ids"], [])
