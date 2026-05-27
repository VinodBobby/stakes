import unittest
from unittest.mock import patch

import httpx
from app.config import settings
from app.schemas import CreateAlpacaBrokerCredentialRequest, UserProfileResponse
from app.supabase_broker_credentials import (
    create_alpaca_broker_credential,
    list_broker_credentials,
)
from fastapi import HTTPException

PROFILE = UserProfileResponse(
    user_id="00000000-0000-0000-0000-000000000001",
    email="operator@example.com",
    display_name="Operator",
    profile_type="admin",
    status="active",
    assigned_platform_account_id=None,
    accessible_platform_account_ids=["6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"],
    allowed_actions=[],
    restricted_actions=[],
    last_login_at="2026-05-27T04:00:00Z",
)


class SupabaseBrokerCredentialTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_supabase_url = settings.supabase_url
        self.original_supabase_service_role_key = settings.supabase_service_role_key
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

    def tearDown(self) -> None:
        settings.supabase_url = self.original_supabase_url
        settings.supabase_service_role_key = self.original_supabase_service_role_key

    def test_create_stores_raw_values_through_rpc_and_returns_metadata(self) -> None:
        class CredentialClientStub:
            last_json: dict[str, object] | None = None

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(self, path: str, json: dict[str, object]) -> httpx.Response:
                self.__class__.last_json = json
                return httpx.Response(
                    200,
                    json={
                        "id": "11111111-1111-1111-1111-111111111111",
                        "connected_broker_account_id": (
                            "22222222-2222-2222-2222-222222222222"
                        ),
                        "platform_account_id": (
                            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
                        ),
                        "provider": "alpaca",
                        "environment": "paper",
                        "credential_source": "user_supplied",
                        "secret_last4": "7890",
                        "provider_account_id": None,
                        "status": "pending_validation",
                        "is_default": True,
                        "last_validated_at": None,
                        "last_used_at": None,
                        "created_at": "2026-05-27T04:00:00Z",
                    },
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = create_alpaca_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    nickname="My paper account",
                    api_key="PK1234567890",
                    api_secret="raw-secret-value",
                ),
            )

        self.assertEqual(response.secret_last4, "7890")
        self.assertEqual(response.status, "pending_validation")
        self.assertNotIn("raw-secret-value", response.model_dump_json())
        self.assertEqual(
            CredentialClientStub.last_json,
            {
                "p_supabase_user_id": PROFILE.user_id,
                "p_platform_account_id": "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "p_environment": "paper",
                "p_nickname": "My paper account",
                "p_api_key": "PK1234567890",
                "p_api_secret": "raw-secret-value",
                "p_is_default": True,
            },
        )

    def test_lists_metadata_without_secret_references(self) -> None:
        class CredentialClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(
                self,
                path: str,
                params: dict[str, str],
            ) -> httpx.Response:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "11111111-1111-1111-1111-111111111111",
                            "connected_broker_account_id": (
                                "22222222-2222-2222-2222-222222222222"
                            ),
                            "platform_account_id": params[
                                "platform_account_id"
                            ].removeprefix("eq."),
                            "provider": "alpaca",
                            "environment": "paper",
                            "credential_source": "user_supplied",
                            "secret_last4": "7890",
                            "provider_account_id": None,
                            "status": "pending_validation",
                            "is_default": True,
                            "last_validated_at": None,
                            "last_used_at": None,
                            "created_at": "2026-05-27T04:00:00Z",
                        }
                    ],
                    request=httpx.Request(
                        "GET",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = list_broker_credentials(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            )

        serialized = response[0].model_dump_json()
        self.assertEqual(response[0].secret_last4, "7890")
        self.assertNotIn("secret_ref", serialized)
        self.assertNotIn("raw-secret", serialized)

    def test_requires_service_role_key(self) -> None:
        settings.supabase_service_role_key = ""

        with self.assertRaises(HTTPException) as error:
            list_broker_credentials(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            )

        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(
            error.exception.detail,
            "SUPABASE_CREDENTIAL_STORE_NOT_CONFIGURED",
        )
