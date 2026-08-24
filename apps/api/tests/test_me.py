import unittest
from unittest.mock import patch

from app.audit_events import list_audit_events, reset_audit_event_store
from app.identity import (
    PLATFORM_ACCOUNTS,
    current_me,
    reset_active_platform_account_preferences,
)
from app.main import app
from app.schemas import UserProfileResponse
from fastapi.testclient import TestClient

ACCOUNT_ONE_ID = PLATFORM_ACCOUNTS[0].id
ACCOUNT_TWO_ID = PLATFORM_ACCOUNTS[1].id


class MeTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_active_platform_account_preferences()
        reset_audit_event_store()

    def tearDown(self) -> None:
        reset_active_platform_account_preferences()
        reset_audit_event_store()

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

        response = client.post(
            "/me/active-account",
            json={"platform_account_id": ACCOUNT_TWO_ID},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["active_platform_account_id"], ACCOUNT_TWO_ID)

    def test_active_account_persists_across_requests_and_sessions(self) -> None:
        first_session = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )
        second_session = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

        response = first_session.post(
            "/me/active-account",
            json={"platform_account_id": ACCOUNT_TWO_ID},
        )
        self.assertEqual(response.status_code, 200)

        reloaded = second_session.get("/me")

        self.assertEqual(reloaded.status_code, 200)
        self.assertEqual(reloaded.json()["active_platform_account_id"], ACCOUNT_TWO_ID)
        switch_events = list_audit_events(
            ACCOUNT_TWO_ID,
            action="account.context_switched",
        )
        self.assertEqual(len(switch_events), 1)
        self.assertEqual(switch_events[0].actor_id, "usr-admin")

    def test_concurrent_sessions_use_last_valid_preference(self) -> None:
        first_session = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )
        second_session = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        )

        first_session.post(
            "/me/active-account",
            json={"platform_account_id": ACCOUNT_TWO_ID},
        )
        second_session.post(
            "/me/active-account",
            json={"platform_account_id": ACCOUNT_ONE_ID},
        )

        self.assertEqual(
            first_session.get("/me").json()["active_platform_account_id"],
            ACCOUNT_ONE_ID,
        )

    def test_missing_selection_does_not_fall_back_to_first_account(self) -> None:
        response = TestClient(
            app,
            headers={"Authorization": "Bearer local-test-token"},
        ).get("/me")

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["active_platform_account_id"])

    def test_suspended_selection_is_unavailable(self) -> None:
        suspended_account = PLATFORM_ACCOUNTS[1].model_copy(
            update={"status": "suspended"}
        )
        with patch(
            "app.identity.list_platform_accounts",
            return_value=[PLATFORM_ACCOUNTS[0], suspended_account],
        ):
            response = TestClient(
                app,
                headers={"Authorization": "Bearer local-test-token"},
            ).post(
                "/me/active-account",
                json={"platform_account_id": ACCOUNT_TWO_ID},
            )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "PLATFORM_ACCOUNT_UNAVAILABLE")

    def test_revoked_selection_is_not_effective(self) -> None:
        profile = UserProfileResponse(
            user_id="usr-admin",
            email="admin@stakes.example.com",
            display_name="Admin Operator",
            profile_type="admin",
            status="active",
            assigned_platform_account_id=None,
            accessible_platform_account_ids=[ACCOUNT_ONE_ID],
            allowed_actions=[],
            restricted_actions=[],
            last_login_at="2026-05-13T13:42:00Z",
            active_platform_account_id=ACCOUNT_TWO_ID,
        )
        with (
            patch("app.identity.current_user_profile", return_value=profile),
            patch(
                "app.identity.list_platform_accounts",
                return_value=[PLATFORM_ACCOUNTS[0]],
            ),
        ):
            response = current_me()

        self.assertIsNone(response.active_platform_account_id)

    def test_regular_profile_does_not_use_assigned_account_as_effective_context(
        self,
    ) -> None:
        profile = UserProfileResponse(
            user_id="usr-analyst",
            email="analyst@stakes.example.com",
            display_name="Strategy Analyst",
            profile_type="regular_user",
            status="active",
            assigned_platform_account_id=ACCOUNT_ONE_ID,
            accessible_platform_account_ids=[ACCOUNT_ONE_ID],
            allowed_actions=[],
            restricted_actions=[],
            last_login_at="2026-05-13T12:05:00Z",
            active_platform_account_id=None,
        )
        with (
            patch("app.identity.current_user_profile", return_value=profile),
            patch(
                "app.identity.list_platform_accounts",
                return_value=[PLATFORM_ACCOUNTS[0]],
            ),
        ):
            response = current_me()

        self.assertIsNone(response.active_platform_account_id)

    def test_failed_audit_does_not_leave_local_preference_persisted(self) -> None:
        with patch(
            "app.identity.record_audit_event",
            side_effect=RuntimeError("audit store unavailable"),
        ):
            response = TestClient(
                app,
                raise_server_exceptions=False,
                headers={"Authorization": "Bearer local-test-token"},
            ).post(
                "/me/active-account",
                json={"platform_account_id": ACCOUNT_TWO_ID},
            )

        self.assertEqual(response.status_code, 500)
        self.assertIsNone(current_me().active_platform_account_id)

    def test_route_account_id_remains_authoritative_when_active_selection_differs(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        client.post(
            "/me/active-account",
            json={"platform_account_id": ACCOUNT_TWO_ID},
        )

        response = client.get(f"/accounts/{ACCOUNT_ONE_ID}/portfolio/current")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["platform_account_id"], ACCOUNT_ONE_ID)
