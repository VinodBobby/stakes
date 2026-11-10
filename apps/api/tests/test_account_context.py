import unittest
from unittest.mock import patch

from app.account_context import clear_current_account_context
from app.auth import AuthContext
from app.config import settings
from app.identity import resolve_account_context
from app.main import app
from app.schemas import ConnectedAccountResponse
from app.trade_calls import MemoryTradeCallQueueProducer
from fastapi import HTTPException
from fastapi.testclient import TestClient

LAB_ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class AccountContextTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_local_auth_token = settings.local_auth_token
        self.original_environment = settings.environment
        settings.auth_mode = "local"
        settings.local_auth_token = "local-test-token"
        settings.environment = "test"

    def tearDown(self) -> None:
        clear_current_account_context()
        settings.auth_mode = self.original_auth_mode
        settings.local_auth_token = self.original_local_auth_token
        settings.environment = self.original_environment

    def test_context_contains_actor_scope_roles_environment_and_correlation(
        self,
    ) -> None:
        with patch(
            "app.identity.get_current_auth_context",
            return_value=AuthContext(
                user_id="usr-admin",
                email="admin@stakes.example.com",
                role="authenticated",
                claims={"sub": "usr-admin"},
            ),
        ):
            context = resolve_account_context(
                LAB_ACCOUNT_ID,
                connected_financial_account_id="cfa-paper-lab",
                request_id="request-123",
                correlation_id="correlation-123",
            )

        self.assertEqual(context.platform_account_id, LAB_ACCOUNT_ID)
        self.assertEqual(context.connected_financial_account_id, "cfa-paper-lab")
        self.assertEqual(context.actor.user_id, "usr-admin")
        self.assertIn("admin", context.roles)
        self.assertEqual(context.environment, "test")
        self.assertEqual(context.request_id, "request-123")
        self.assertEqual(context.correlation_id, "correlation-123")

    def test_context_rejects_missing_authentication(self) -> None:
        with patch("app.identity.get_current_auth_context", return_value=None):
            with self.assertRaisesRegex(HTTPException, "AUTHENTICATION_REQUIRED"):
                resolve_account_context(LAB_ACCOUNT_ID)

    def test_unknown_connected_account_is_not_found_at_api_seam(self) -> None:
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

        response = client.get(
            f"/accounts/{LAB_ACCOUNT_ID}/portfolio/current",
            params={"connected_financial_account_id": "cfa-other-account"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "CONNECTED_ACCOUNT_NOT_FOUND")

    def test_known_connected_account_from_another_scope_is_denied(self) -> None:
        other_account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"
        other_connected_account = ConnectedAccountResponse(
            id="cfa-other-account",
            platform_account_id=other_account_id,
            provider="Alpaca",
            nickname="Other account",
            kind="paper",
            equity=100_000,
            cash=100_000,
            buying_power=100_000,
            freshness="fresh",
            reconciliation_status="reconciled",
            sync_status="synced",
            request_metadata=[],
        )
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

        with patch(
            "app.identity.list_connected_accounts",
            side_effect=[[], [other_connected_account]],
        ):
            response = client.get(
                f"/accounts/{LAB_ACCOUNT_ID}/portfolio/current",
                params={
                    "connected_financial_account_id": other_connected_account.id
                },
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "CONNECTED_ACCOUNT_NOT_ALLOWED")

    def test_deployment_body_connected_account_must_match_platform_scope(self) -> None:
        other_account_id = "7e15af42-8e5c-471f-bb25-8ef38cdd6887"
        other_connected_account = ConnectedAccountResponse(
            id="cfa-other-account",
            platform_account_id=other_account_id,
            provider="Alpaca",
            nickname="Other account",
            kind="paper",
            equity=100_000,
            cash=100_000,
            buying_power=100_000,
            freshness="fresh",
            reconciliation_status="reconciled",
            sync_status="synced",
            request_metadata=[],
        )
        client = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

        with patch(
            "app.operations.list_connected_account_summaries",
            return_value=[other_connected_account],
        ):
            response = client.post(
                f"/accounts/{LAB_ACCOUNT_ID}/deployments",
                json={
                    "strategy_version_id": "strat-aapl-cash-v1",
                    "strategy_name": "AAPL vs Cash Momentum",
                    "connected_financial_account_id": other_connected_account.id,
                    "environment": "live",
                    "status": "running",
                },
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "CONNECTED_ACCOUNT_NOT_ALLOWED")

    def test_account_context_is_carried_into_queued_worker_envelope(self) -> None:
        producer = MemoryTradeCallQueueProducer()
        with (
            patch.object(settings, "trade_call_create_mode", "queued"),
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False),
            patch.object(
                settings,
                "trade_call_queue_name",
                "stakes:strategy_validation",
            ),
        ):
            client = TestClient(
                app,
                headers={
                    "Authorization": "Bearer local-test-token",
                    "x-request-id": "request-123",
                    "x-correlation-id": "correlation-123",
                },
            )
            with patch(
                "app.trade_calls.default_trade_call_queue_producer",
                return_value=producer,
            ):
                response = client.post(
                    f"/accounts/{LAB_ACCOUNT_ID}/trade-calls",
                    json={"ticker": "NVDA"},
                )

        self.assertEqual(response.status_code, 201)
        envelope = producer.items[0][1]
        self.assertEqual(envelope["platform_account_id"], LAB_ACCOUNT_ID)
        self.assertEqual(envelope["correlation_id"], "correlation-123")
        self.assertEqual(
            envelope["context"],
            {
                "platform_account_id": LAB_ACCOUNT_ID,
                "requested_by_user_id": "usr-admin",
                "trace_id": envelope["trace_id"],
                "correlation_id": "correlation-123",
                "environment": "test",
            },
        )


if __name__ == "__main__":
    unittest.main()
