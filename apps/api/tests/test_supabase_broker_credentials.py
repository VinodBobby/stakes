import os
import unittest
from unittest.mock import patch

import httpx
from app.alpaca import AlpacaAccountRecord, AlpacaRequestError
from app.config import settings
from app.robinhood_crypto import RobinhoodCryptoAccountDiscovery
from app.schemas import (
    AlpacaRequestMetadataResponse,
    CreateAlpacaBrokerCredentialRequest,
    CreateRobinhoodBrokerCredentialRequest,
    CreateRobinhoodBrokerCredentialsRequest,
    CreateSchwabBrokerCredentialRequest,
    CreateSchwabBrokerCredentialsRequest,
    ProviderRequestMetadataResponse,
    RobinhoodCryptoDiscoveredAccountResponse,
    UpdateBrokerCredentialRequest,
    UserProfileResponse,
    ValidateAlpacaBrokerCredentialRequest,
)
from app.supabase_broker_credentials import (
    BrokerCredentialSecretMaterial,
    _build_update_material,
    _credential_from_row,
    _local_broker_credential_audit_events,
    _local_broker_credential_store,
    _raise_credential_store_error,
    _record_lifecycle_event,
    create_alpaca_broker_credential,
    create_robinhood_broker_credential,
    create_robinhood_broker_credentials,
    create_schwab_broker_credential,
    create_schwab_broker_credentials,
    get_broker_credential_secret_material,
    list_broker_credentials,
    remove_broker_credential,
    update_broker_credential,
    validate_alpaca_broker_credential,
    validate_broker_credential,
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


def _metadata() -> AlpacaRequestMetadataResponse:
    return AlpacaRequestMetadataResponse(
        provider="ALPACA",
        provider_environment="paper",
        request_id="alpaca-account-paper-credential-validation",
        endpoint="/v2/account",
        requested_at="2026-05-27T04:00:00Z",
        raw_payload_stored=False,
    )


def _credential_row(
    *,
    provider: str = "alpaca",
    environment: str = "paper",
    provider_account_id: str | None = "alpaca-account-id",
    status: str = "active",
) -> dict[str, object]:
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "connected_broker_account_id": "22222222-2222-2222-2222-222222222222",
        "platform_account_id": "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
        "provider": provider,
        "environment": environment,
        "credential_source": "user_supplied",
        "secret_last4": "7890",
        "provider_account_id": provider_account_id,
        "status": status,
        "is_default": True,
        "last_validated_at": "2026-05-27T04:00:00Z",
        "last_used_at": None,
        "created_at": "2026-05-27T04:00:00Z",
    }


def _validation_row(
    payload: dict[str, object],
    *,
    validation_id: str = "33333333-3333-3333-3333-333333333333",
) -> dict[str, object]:
    def value(name: str) -> object:
        return payload.get(name, payload.get(f"p_{name}"))

    return {
        "id": validation_id,
        "platform_account_id": value("platform_account_id"),
        "connected_broker_account_id": value("connected_broker_account_id"),
        "broker_credential_id": value("broker_credential_id"),
        "provider": value("provider"),
        "environment": value("environment"),
        "outcome": value("outcome"),
        "provider_account_id": value("provider_account_id"),
        "provider_status": value("provider_status"),
        "provider_status_code": value("provider_status_code"),
        "error_category": value("error_category"),
        "request_metadata": value("request_metadata"),
        "created_at": "2026-05-27T04:00:01Z",
    }


class SupabaseBrokerCredentialTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        self.original_supabase_url = settings.supabase_url
        self.original_supabase_service_role_key = settings.supabase_service_role_key
        settings.auth_mode = "supabase"
        settings.supabase_url = "https://project-ref.supabase.co"
        settings.supabase_service_role_key = "sb_service_role_test"

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode
        settings.supabase_url = self.original_supabase_url
        settings.supabase_service_role_key = self.original_supabase_service_role_key

    def test_credential_store_errors_name_the_failing_supabase_call(self) -> None:
        response = httpx.Response(
            404,
            json={
                "code": "PGRST202",
                "message": (
                    "Could not find the function public.create_broker_credential"
                ),
                "details": None,
                "hint": None,
            },
            request=httpx.Request(
                "POST",
                "https://project-ref.supabase.co/rest/v1/rpc/create_broker_credential",
            ),
        )

        with self.assertRaises(HTTPException) as raised:
            _raise_credential_store_error(response)

        detail = raised.exception.detail
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(detail["code"], "SUPABASE_CREDENTIAL_STORE_UNAVAILABLE")
        self.assertEqual(detail["supabase_path"], "rpc/create_broker_credential")
        self.assertEqual(detail["supabase_code"], "PGRST202")
        self.assertIn("PGRST202", detail["message"])
        self.assertIn("create_broker_credential", detail["message"])

    def test_postgrest_timestamps_use_the_contract_utc_form(self) -> None:
        row = _credential_row() | {
            "last_validated_at": "2026-11-16T07:55:00.123456+00:00",
            "created_at": "2026-11-16T01:55:00-06:00",
        }

        credential = _credential_from_row(row)

        self.assertEqual(credential.last_validated_at, "2026-11-16T07:55:00.123456Z")
        self.assertEqual(credential.created_at, "2026-11-16T07:55:00Z")
        self.assertIsNone(credential.last_used_at)

    def test_local_alpaca_credentials_are_available_to_the_local_ui(self) -> None:
        settings.auth_mode = "local"
        _local_broker_credential_store.clear()
        request = CreateAlpacaBrokerCredentialRequest(
            environment="paper",
            nickname="Local paper account",
            api_key="LOCAL-KEY-1234",
            api_secret="LOCAL-SECRET-5678",
        )

        created = create_alpaca_broker_credential(
            PROFILE,
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            request,
        )
        listed = list_broker_credentials(
            PROFILE,
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
        )

        self.assertEqual(created.status, "pending_validation")
        self.assertEqual(created.secret_last4, "1234")
        self.assertEqual([item.id for item in listed], [created.id])
        self.assertNotIn("LOCAL-SECRET-5678", created.model_dump_json())

    def test_local_credential_lifecycle_updates_default_and_records_audit(self) -> None:
        settings.auth_mode = "local"
        _local_broker_credential_store.clear()
        _local_broker_credential_audit_events.clear()
        with patch.dict(
            os.environ,
            {
                "STAKES_ENVIRONMENT": "local",
                "STAKES_AUTH_MODE": "local",
                "STAKES_DEMO_MODE": "true",
            },
        ):
            first = create_alpaca_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    nickname="First route",
                    api_key="FIRST-KEY-1234",
                    api_secret="FIRST-SECRET",
                    is_default=True,
                ),
            )
            second = create_alpaca_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    nickname="Second route",
                    api_key="SECOND-KEY-5678",
                    api_secret="SECOND-SECRET",
                    is_default=False,
                ),
            )
            updated = update_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                second.id,
                UpdateBrokerCredentialRequest(
                    api_secret="SECOND-ROTATED-SECRET",
                    is_default=True,
                ),
            )
            revoked = remove_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                updated.id,
            )

        listed = list_broker_credentials(
            PROFILE,
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
        )
        self.assertEqual(revoked.status, "revoked")
        self.assertEqual(
            [(item.id, item.is_default) for item in listed],
            [(first.id, True)],
        )
        self.assertEqual(
            [event["event_type"] for event in _local_broker_credential_audit_events],
            ["credential_updated", "credential_revoked"],
        )
        self.assertNotIn("SECOND-ROTATED-SECRET", updated.model_dump_json())

    def test_local_invalid_credential_cannot_become_default(self) -> None:
        settings.auth_mode = "local"
        _local_broker_credential_store.clear()
        _local_broker_credential_audit_events.clear()
        account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        with patch.dict(
            os.environ,
            {
                "STAKES_ENVIRONMENT": "local",
                "STAKES_AUTH_MODE": "local",
                "STAKES_DEMO_MODE": "true",
            },
        ):
            first = create_alpaca_broker_credential(
                PROFILE,
                account_id,
                CreateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    nickname="First route",
                    api_key="FIRST-KEY-1234",
                    api_secret="FIRST-SECRET",
                    is_default=True,
                ),
            )
            second = create_alpaca_broker_credential(
                PROFILE,
                account_id,
                CreateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    nickname="Invalid route",
                    api_key="INVALID-KEY-5678",
                    api_secret="INVALID-SECRET",
                    is_default=False,
                ),
            )
            next(
                row
                for row in _local_broker_credential_store[(PROFILE.user_id, account_id)]
                if row["id"] == second.id
            )["status"] = "invalid"

            with self.assertRaisesRegex(
                HTTPException,
                "BROKER_CREDENTIAL_NOT_ELIGIBLE_FOR_DEFAULT",
            ):
                update_broker_credential(
                    PROFILE,
                    account_id,
                    second.id,
                    UpdateBrokerCredentialRequest(is_default=True),
                )

        self.assertEqual(
            [
                (row["id"], row["is_default"])
                for row in _local_broker_credential_store[(PROFILE.user_id, account_id)]
            ],
            [(second.id, False), (first.id, True)],
        )
        self.assertEqual(
            _local_broker_credential_audit_events[-1]["event_type"],
            "credential_update_blocked",
        )

    def test_local_default_promotion_clears_legacy_invalid_default(self) -> None:
        settings.auth_mode = "local"
        _local_broker_credential_store.clear()
        _local_broker_credential_audit_events.clear()
        account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        with patch.dict(
            os.environ,
            {
                "STAKES_ENVIRONMENT": "local",
                "STAKES_AUTH_MODE": "local",
                "STAKES_DEMO_MODE": "true",
            },
        ):
            first = create_alpaca_broker_credential(
                PROFILE,
                account_id,
                CreateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    nickname="First route",
                    api_key="FIRST-KEY-1234",
                    api_secret="FIRST-SECRET",
                    is_default=True,
                ),
            )
            second = create_alpaca_broker_credential(
                PROFILE,
                account_id,
                CreateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    nickname="Legacy invalid route",
                    api_key="INVALID-KEY-5678",
                    api_secret="INVALID-SECRET",
                    is_default=False,
                ),
            )
            rows = _local_broker_credential_store[(PROFILE.user_id, account_id)]
            first_row = next(row for row in rows if row["id"] == first.id)
            first_row["is_default"] = False
            invalid_row = next(row for row in rows if row["id"] == second.id)
            invalid_row["status"] = "invalid"
            invalid_row["is_default"] = True

            update_broker_credential(
                PROFILE,
                account_id,
                first.id,
                UpdateBrokerCredentialRequest(is_default=True),
            )
            self.assertTrue(first_row["is_default"])
            self.assertFalse(invalid_row["is_default"])

            remove_broker_credential(PROFILE, account_id, first.id)

        self.assertFalse(invalid_row["is_default"])

    def test_supabase_update_uses_rpc_without_returning_secret_material(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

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
                    json=[_credential_row(status="active")],
                    request=httpx.Request(
                        "GET",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def post(
                self,
                path: str,
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=_credential_row(status="active"),
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = update_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                _credential_row()["id"],
                UpdateBrokerCredentialRequest(is_default=True),
            )

        self.assertEqual(response.id, _credential_row()["id"])
        self.assertNotIn("raw-secret-value", response.model_dump_json())
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/rpc/update_broker_credential",
        )
        self.assertIsNone(CredentialClientStub.posts[0]["json"]["p_primary_key"])
        self.assertIsNone(CredentialClientStub.posts[0]["json"]["p_secondary_secret"])

        CredentialClientStub.posts.clear()
        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            remove_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                _credential_row()["id"],
            )
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/rpc/revoke_broker_credential",
        )

    def test_supabase_mutation_rpc_failures_record_failed_lifecycle_events(
        self,
    ) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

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
                    json=[_credential_row(status="active")],
                    request=httpx.Request(
                        "GET",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def post(
                self,
                path: str,
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                status_code = 500 if path.endswith(
                    ("update_broker_credential", "revoke_broker_credential")
                ) else 204
                return httpx.Response(
                    status_code,
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        credential_id = _credential_row()["id"]
        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "SUPABASE_CREDENTIAL_STORE_UNAVAILABLE",
            ):
                update_broker_credential(
                    PROFILE,
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    credential_id,
                    UpdateBrokerCredentialRequest(is_default=True),
                )

        update_audit = CredentialClientStub.posts[-1]
        self.assertEqual(
            update_audit["path"],
            "/rest/v1/rpc/record_broker_credential_lifecycle",
        )
        self.assertEqual(
            update_audit["json"]["p_event_type"],
            "credential_update_failed",
        )
        self.assertNotIn("raw-secret-value", str(update_audit))

        CredentialClientStub.posts.clear()
        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "SUPABASE_CREDENTIAL_STORE_UNAVAILABLE",
            ):
                remove_broker_credential(
                    PROFILE,
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    credential_id,
                )

        remove_audit = CredentialClientStub.posts[-1]
        self.assertEqual(
            remove_audit["path"],
            "/rest/v1/rpc/record_broker_credential_lifecycle",
        )
        self.assertEqual(
            remove_audit["json"]["p_event_type"],
            "credential_revoke_failed",
        )
        self.assertNotIn("raw-secret-value", str(remove_audit))

    def test_invalid_supabase_credential_can_replace_secret_material(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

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
                    json=[_credential_row(status="invalid")],
                    request=httpx.Request(
                        "GET",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def post(
                self,
                path: str,
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                if path.endswith("get_broker_credential_mutation_secret_material"):
                    return httpx.Response(
                        200,
                        json=[
                            {
                                "broker_credential_id": _credential_row()["id"],
                                "connected_broker_account_id": _credential_row()[
                                    "connected_broker_account_id"
                                ],
                                "provider": "alpaca",
                                "environment": "paper",
                                "provider_account_id": None,
                                "status": "invalid",
                                "is_default": True,
                                "primary_key": "old-api-key",
                                "secondary_secret": "old-api-secret",
                                "display_metadata": {},
                            }
                        ],
                        request=httpx.Request(
                            "POST",
                            f"https://project-ref.supabase.co{path}",
                        ),
                    )
                return httpx.Response(
                    200,
                    json=_credential_row(status="pending_validation"),
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = update_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                _credential_row(status="invalid")["id"],
                UpdateBrokerCredentialRequest(api_key="new-api-key"),
            )

        self.assertEqual(response.status, "pending_validation")
        self.assertEqual(
            [post["path"] for post in CredentialClientStub.posts],
            [
                "/rest/v1/rpc/get_broker_credential_mutation_secret_material",
                "/rest/v1/rpc/update_broker_credential",
            ],
        )
        self.assertEqual(
            CredentialClientStub.posts[1]["json"]["p_secondary_secret"],
            "old-api-secret",
        )

    def test_update_rejects_incompatible_api_secret_for_non_alpaca_providers(
        self,
    ) -> None:
        for provider in ("schwab", "robinhood"):
            with self.subTest(provider=provider):
                with self.assertRaisesRegex(
                    HTTPException,
                    "BROKER_CREDENTIAL_FIELDS_DO_NOT_MATCH_PROVIDER",
                ):
                    _build_update_material(
                        PROFILE,
                        "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                        _credential_row(provider=provider),
                        UpdateBrokerCredentialRequest(api_secret="unsupported"),
                    )

    def test_missing_supabase_credential_is_audited_without_secret_material(
        self,
    ) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def get(self, path: str, params: dict[str, str]) -> httpx.Response:
                return httpx.Response(
                    200,
                    json=[],
                    request=httpx.Request(
                        "GET",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def post(
                self,
                path: str,
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    204,
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        credential_id = "44444444-4444-4444-4444-444444444444"
        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "BROKER_CREDENTIAL_NOT_FOUND",
            ):
                remove_broker_credential(
                    PROFILE,
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    credential_id,
                )

        audit = CredentialClientStub.posts[0]["json"]
        self.assertEqual(audit["p_event_type"], "credential_revoke_blocked")
        self.assertIsNone(audit["p_broker_credential_id"])
        self.assertEqual(audit["p_metadata"]["requested_credential_id"], credential_id)

    def test_lifecycle_audit_failure_is_not_silently_ignored(self) -> None:
        class FailingCredentialClient:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "FailingCredentialClient":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
            ) -> httpx.Response:
                return httpx.Response(
                    500,
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            FailingCredentialClient,
        ):
            with self.assertRaisesRegex(
                HTTPException,
                "SUPABASE_CREDENTIAL_STORE_UNAVAILABLE",
            ):
                _record_lifecycle_event(
                    profile=PROFILE,
                    platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    row=_credential_row(),
                    event_type="credential_update_blocked",
                    metadata={"outcome": "blocked", "reason": "test"},
                )

    def test_create_stores_raw_values_through_rpc_and_returns_metadata(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=_credential_row(
                        provider_account_id=None,
                        status="pending_validation",
                    ),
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
        self.assertEqual(response.readiness_status, "stored")
        self.assertEqual(response.validation_status, "pending")
        self.assertEqual(response.sync_status, "pending_validation")
        self.assertEqual(response.execution_status, "pending_validation")
        self.assertIsNone(response.provider_account_id)
        self.assertNotIn("raw-secret-value", response.model_dump_json())
        self.assertEqual(
            CredentialClientStub.posts[0],
            {
                "path": "/rest/v1/rpc/create_broker_credential",
                "json": {
                "p_supabase_user_id": PROFILE.user_id,
                "p_platform_account_id": "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "p_provider": "alpaca",
                "p_environment": "paper",
                "p_nickname": "My paper account",
                "p_primary_key": "PK1234567890",
                "p_secondary_secret": "raw-secret-value",
                "p_is_default": True,
                    "p_provider_account_id": None,
                    "p_status": "pending_validation",
                    "p_display_metadata": {"credential_kind": "alpaca_api_key"},
                },
            },
        )
        self.assertEqual(len(CredentialClientStub.posts), 1)

    def test_validate_records_attempt_without_saving_credentials(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    201,
                    json=[_validation_row(json)],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        def fake_validate(
            *,
            api_key: str,
            api_secret: str,
            environment: str,
        ) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]:
            return (
                AlpacaAccountRecord(
                    account_id="alpaca-account-id",
                    currency="USD",
                    equity=100,
                    cash=100,
                    buying_power=100,
                    status="ACTIVE",
                ),
                _metadata(),
            )

        with (
            patch(
                "app.supabase_broker_credentials.httpx.Client",
                CredentialClientStub,
            ),
            patch(
                "app.supabase_broker_credentials.validate_alpaca_account_credentials",
                fake_validate,
            ),
        ):
            response = validate_alpaca_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                ValidateAlpacaBrokerCredentialRequest(
                    environment="paper",
                    api_key="PK1234567890",
                    api_secret="raw-secret-value",
                ),
            )

        self.assertEqual(response.outcome, "validated")
        self.assertEqual(response.provider_account_id, "alpaca-account-id")
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/broker_credential_validations",
        )
        self.assertNotIn("raw-secret-value", str(CredentialClientStub.posts[0]))

    def test_validate_alpaca_stored_credential_records_and_marks_active(
        self,
    ) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []
            patches: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append(
                    {"path": path, "json": json, "params": params or {}}
                )
                return httpx.Response(
                    201,
                    json=[_validation_row(json)],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def patch(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.patches.append(
                    {"path": path, "params": params, "json": json}
                )
                return httpx.Response(
                    204,
                    request=httpx.Request(
                        "PATCH",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        def fake_material(
            *args: object,
            **kwargs: object,
        ) -> BrokerCredentialSecretMaterial:
            return BrokerCredentialSecretMaterial(
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                provider="alpaca",
                environment="paper",
                provider_account_id="alpaca-account-id",
                status="pending_validation",
                is_default=True,
                primary_key="PK1234567890",
                secondary_secret="raw-secret-value",
            )

        def fake_validate(
            *,
            api_key: str,
            api_secret: str,
            environment: str,
        ) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]:
            self.assertEqual(api_key, "PK1234567890")
            self.assertEqual(api_secret, "raw-secret-value")
            self.assertEqual(environment, "paper")
            return (
                AlpacaAccountRecord(
                    account_id="alpaca-account-id",
                    currency="USD",
                    equity=100,
                    cash=100,
                    buying_power=100,
                    status="ACTIVE",
                ),
                _metadata(),
            )

        with (
            patch(
                "app.supabase_broker_credentials.httpx.Client",
                CredentialClientStub,
            ),
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
                fake_material,
            ),
            patch(
                "app.supabase_broker_credentials.validate_alpaca_account_credentials",
                fake_validate,
            ),
        ):
            response = validate_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "11111111-1111-1111-1111-111111111111",
            )

        self.assertEqual(response.provider, "alpaca")
        self.assertEqual(response.outcome, "validated")
        self.assertEqual(response.provider_account_id, "alpaca-account-id")
        self.assertEqual(CredentialClientStub.posts[0]["json"]["p_provider"], "alpaca")
        self.assertNotIn("raw-secret-value", str(CredentialClientStub.posts[0]))
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/rpc/record_broker_credential_validation",
        )

    def test_validate_robinhood_stored_credential_records_and_marks_active(
        self,
    ) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []
            patches: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append(
                    {"path": path, "json": json, "params": params or {}}
                )
                return httpx.Response(
                    201,
                    json=[_validation_row(json)],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def patch(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.patches.append(
                    {"path": path, "params": params, "json": json}
                )
                return httpx.Response(
                    204,
                    request=httpx.Request(
                        "PATCH",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        def fake_material(
            *args: object,
            **kwargs: object,
        ) -> BrokerCredentialSecretMaterial:
            return BrokerCredentialSecretMaterial(
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                provider="robinhood",
                environment="live",
                provider_account_id="rh-crypto-account",
                status="pending_validation",
                is_default=True,
                primary_key="rh-api-1234567890",
                secondary_secret="base64-private-key",
            )

        def fake_discovery(
            *,
            api_key: str,
            base64_private_key: str,
        ) -> RobinhoodCryptoAccountDiscovery:
            self.assertEqual(api_key, "rh-api-1234567890")
            self.assertEqual(base64_private_key, "base64-private-key")
            return RobinhoodCryptoAccountDiscovery(
                accounts=[
                    RobinhoodCryptoDiscoveredAccountResponse(
                        account_number="rh-crypto-account",
                        account_number_last4="ount",
                        display_name="Robinhood Crypto account ****ount",
                        status="active",
                    )
                ],
                request_metadata=[
                    ProviderRequestMetadataResponse(
                        provider="ROBINHOOD",
                        provider_environment="live",
                        request_id="robinhood-crypto-live-get-test",
                        endpoint="/api/v2/crypto/trading/accounts/?limit=100",
                        requested_at="2026-05-27T04:00:00Z",
                        raw_payload_stored=False,
                    )
                ],
            )

        with (
            patch(
                "app.supabase_broker_credentials.httpx.Client",
                CredentialClientStub,
            ),
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
                fake_material,
            ),
            patch(
                "app.supabase_broker_credentials.discover_robinhood_crypto_accounts",
                fake_discovery,
            ),
        ):
            response = validate_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "11111111-1111-1111-1111-111111111111",
            )

        self.assertEqual(response.provider, "robinhood")
        self.assertEqual(response.outcome, "validated")
        self.assertEqual(response.provider_account_id, "rh-crypto-account")
        self.assertEqual(response.provider_status, "active")
        self.assertEqual(
            CredentialClientStub.posts[0]["json"]["p_provider"],
            "robinhood",
        )
        self.assertNotIn("base64-private-key", str(CredentialClientStub.posts[0]))
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/rpc/record_broker_credential_validation",
        )

    def test_failed_revalidation_uses_the_atomic_retryable_route_transition(
        self,
    ) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=[_validation_row(json)],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        def fake_material(
            *args: object,
            **kwargs: object,
        ) -> BrokerCredentialSecretMaterial:
            return BrokerCredentialSecretMaterial(
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                provider="alpaca",
                environment="paper",
                provider_account_id="alpaca-account-id",
                status="active",
                is_default=True,
                primary_key="PK1234567890",
                secondary_secret="raw-secret-value",
            )

        def fake_validate(
            *,
            api_key: str,
            api_secret: str,
            environment: str,
        ) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]:
            raise AlpacaRequestError(
                status_code=502,
                detail="ALPACA_REQUEST_FAILED",
                provider_status_code=401,
            )

        with (
            patch(
                "app.supabase_broker_credentials.httpx.Client",
                CredentialClientStub,
            ),
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
                fake_material,
            ),
            patch(
                "app.supabase_broker_credentials.validate_alpaca_account_credentials",
                fake_validate,
            ),
        ):
            response = validate_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "11111111-1111-1111-1111-111111111111",
            )

        self.assertEqual(response.outcome, "failed")
        self.assertEqual(response.error_category, "invalid_credentials")
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/rpc/record_broker_credential_validation",
        )
        self.assertEqual(
            CredentialClientStub.posts[0]["json"]["p_outcome"],
            "failed",
        )
        self.assertIsNone(
            CredentialClientStub.posts[0]["json"]["p_validated_at"]
        )

    def test_validate_robinhood_stored_credential_records_missing_account(
        self,
    ) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []
            patches: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    201,
                    json=[_validation_row(json)],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

            def patch(
                self,
                path: str,
                params: dict[str, str],
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.patches.append(
                    {"path": path, "params": params, "json": json}
                )
                return httpx.Response(
                    204,
                    request=httpx.Request(
                        "PATCH",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        def fake_material(
            *args: object,
            **kwargs: object,
        ) -> BrokerCredentialSecretMaterial:
            return BrokerCredentialSecretMaterial(
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                connected_broker_account_id="22222222-2222-2222-2222-222222222222",
                provider="robinhood",
                environment="live",
                provider_account_id="missing-account",
                status="pending_validation",
                is_default=True,
                primary_key="rh-api-1234567890",
                secondary_secret="base64-private-key",
            )

        def fake_discovery(
            *,
            api_key: str,
            base64_private_key: str,
        ) -> RobinhoodCryptoAccountDiscovery:
            return RobinhoodCryptoAccountDiscovery(
                accounts=[
                    RobinhoodCryptoDiscoveredAccountResponse(
                        account_number="different-account",
                        account_number_last4="ount",
                        display_name="Robinhood Crypto account ****ount",
                        status="active",
                    )
                ],
                request_metadata=[
                    ProviderRequestMetadataResponse(
                        provider="ROBINHOOD",
                        provider_environment="live",
                        request_id="robinhood-crypto-live-get-test",
                        endpoint="/api/v2/crypto/trading/accounts/?limit=100",
                        requested_at="2026-05-27T04:00:00Z",
                        raw_payload_stored=False,
                    )
                ],
            )

        with (
            patch(
                "app.supabase_broker_credentials.httpx.Client",
                CredentialClientStub,
            ),
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
                fake_material,
            ),
            patch(
                "app.supabase_broker_credentials.discover_robinhood_crypto_accounts",
                fake_discovery,
            ),
        ):
            response = validate_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                "11111111-1111-1111-1111-111111111111",
            )

        self.assertEqual(response.provider, "robinhood")
        self.assertEqual(response.outcome, "failed")
        self.assertEqual(response.provider_account_id, "missing-account")
        self.assertEqual(response.provider_status_code, 404)
        self.assertEqual(response.error_category, "not_found")
        self.assertEqual(CredentialClientStub.patches, [])

    def test_create_schwab_stores_oauth_details_through_generic_rpc(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=_credential_row(
                        provider="schwab",
                        environment="live",
                        provider_account_id="hash-abc",
                    ),
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = create_schwab_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateSchwabBrokerCredentialRequest(
                    nickname="Schwab taxable",
                    app_key="schwab-app-key-7890",
                    app_secret="schwab-app-secret",
                    refresh_token="schwab-refresh-token",
                    redirect_uri="https://stakes.example.com/oauth/schwab",
                    account_hash="hash-abc",
                ),
            )

        self.assertEqual(response.provider, "schwab")
        self.assertEqual(response.provider_account_id, "hash-abc")
        self.assertEqual(response.readiness_status, "stored")
        self.assertEqual(response.validation_status, "unavailable")
        self.assertEqual(response.sync_status, "ready")
        self.assertEqual(response.execution_status, "unavailable")
        payload = CredentialClientStub.posts[0]["json"]
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/rpc/create_broker_credential",
        )
        self.assertEqual(payload["p_provider"], "schwab")
        self.assertEqual(payload["p_environment"], "live")
        self.assertEqual(payload["p_provider_account_id"], "hash-abc")
        self.assertNotIn("schwab-app-secret", response.model_dump_json())
        self.assertNotIn("schwab-refresh-token", response.model_dump_json())

    def test_create_schwab_batch_stores_each_selected_account(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=_credential_row(
                        provider="schwab",
                        environment="live",
                        provider_account_id=str(json["p_provider_account_id"]),
                    ),
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = create_schwab_broker_credentials(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateSchwabBrokerCredentialsRequest(
                    nickname="Charles Schwab",
                    app_key="schwab-app-key-7890",
                    app_secret="schwab-app-secret",
                    refresh_token="schwab-refresh-token",
                    redirect_uri="https://stakes.example.com/oauth/schwab",
                    accounts=[
                        {
                            "account_hash": "hash-taxable",
                            "nickname": "Schwab taxable",
                        },
                        {"account_hash": "hash-ira"},
                    ],
                    default_account_hash="hash-ira",
                ),
            )

        self.assertEqual(
            [credential.provider_account_id for credential in response],
            ["hash-taxable", "hash-ira"],
        )
        self.assertEqual(len(CredentialClientStub.posts), 2)
        self.assertEqual(
            [
                post["json"]["p_provider_account_id"]
                for post in CredentialClientStub.posts
            ],
            ["hash-taxable", "hash-ira"],
        )
        self.assertEqual(
            [post["json"]["p_is_default"] for post in CredentialClientStub.posts],
            [False, True],
        )
        self.assertEqual(
            [post["json"]["p_nickname"] for post in CredentialClientStub.posts],
            ["Schwab taxable", "Charles Schwab"],
        )
        self.assertNotIn("schwab-app-secret", str(response))
        self.assertNotIn("schwab-refresh-token", str(response))

    def test_create_robinhood_stores_crypto_details_through_generic_rpc(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=_credential_row(
                        provider="robinhood",
                        environment="live",
                        provider_account_id="rh-crypto-account",
                        status="pending_validation",
                    ),
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = create_robinhood_broker_credential(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateRobinhoodBrokerCredentialRequest(
                    nickname="Robinhood Crypto",
                    api_key="rh-api-1234567890",
                    base64_private_key="base64-private-key",
                    account_number="rh-crypto-account",
                ),
            )

        self.assertEqual(response.provider, "robinhood")
        self.assertEqual(response.provider_account_id, "rh-crypto-account")
        self.assertEqual(response.readiness_status, "stored")
        self.assertEqual(response.validation_status, "pending")
        self.assertEqual(response.sync_status, "unavailable")
        self.assertEqual(response.execution_status, "unavailable")
        payload = CredentialClientStub.posts[0]["json"]
        self.assertEqual(
            CredentialClientStub.posts[0]["path"],
            "/rest/v1/rpc/create_broker_credential",
        )
        self.assertEqual(payload["p_provider"], "robinhood")
        self.assertEqual(payload["p_display_metadata"]["api_version"], "v2")
        self.assertNotIn("base64-private-key", response.model_dump_json())

    def test_create_robinhood_batch_stores_each_selected_account(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=_credential_row(
                        provider="robinhood",
                        environment="live",
                        provider_account_id=str(json["p_provider_account_id"]),
                    ),
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            response = create_robinhood_broker_credentials(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateRobinhoodBrokerCredentialsRequest(
                    nickname="Robinhood Crypto",
                    api_key="rh-api-1234567890",
                    base64_private_key="base64-private-key",
                    accounts=[
                        {
                            "account_number": "rh-crypto-taxable",
                            "nickname": "Robinhood taxable",
                        },
                        {"account_number": "rh-crypto-rollover"},
                    ],
                    default_account_number="rh-crypto-rollover",
                ),
            )

        self.assertEqual(
            [credential.provider_account_id for credential in response],
            ["rh-crypto-taxable", "rh-crypto-rollover"],
        )
        self.assertEqual(len(CredentialClientStub.posts), 2)
        self.assertEqual(
            [
                post["json"]["p_provider_account_id"]
                for post in CredentialClientStub.posts
            ],
            ["rh-crypto-taxable", "rh-crypto-rollover"],
        )
        self.assertEqual(
            [post["json"]["p_is_default"] for post in CredentialClientStub.posts],
            [False, True],
        )
        self.assertEqual(
            [post["json"]["p_nickname"] for post in CredentialClientStub.posts],
            ["Robinhood taxable", "Robinhood Crypto"],
        )
        self.assertNotIn("base64-private-key", str(response))

    def test_create_robinhood_batch_rejects_duplicate_accounts(self) -> None:
        with self.assertRaises(HTTPException) as error:
            create_robinhood_broker_credentials(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateRobinhoodBrokerCredentialsRequest(
                    api_key="rh-api-1234567890",
                    base64_private_key="base64-private-key",
                    accounts=[
                        {"account_number": "rh-crypto-account"},
                        {"account_number": "rh-crypto-account"},
                    ],
                ),
            )

        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(
            error.exception.detail,
            "DUPLICATE_ROBINHOOD_ACCOUNT_NUMBER",
        )

    def test_create_robinhood_batch_requires_default_account_selection(self) -> None:
        with self.assertRaises(HTTPException) as error:
            create_robinhood_broker_credentials(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                CreateRobinhoodBrokerCredentialsRequest(
                    api_key="rh-api-1234567890",
                    base64_private_key="base64-private-key",
                    accounts=[{"account_number": "rh-crypto-account"}],
                    default_account_number="not-selected",
                ),
            )

        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(
            error.exception.detail,
            "DEFAULT_ROBINHOOD_ACCOUNT_NOT_SELECTED",
        )

    def test_create_preserves_pending_route_when_provider_validation_fails(
        self,
    ) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
                params: dict[str, str] | None = None,
                headers: dict[str, str] | None = None,
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    201,
                    json=[
                        _credential_row(
                            provider_account_id=None,
                            status="pending_validation",
                        )
                    ],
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

        self.assertEqual(response.status, "pending_validation")
        self.assertIsNone(response.provider_account_id)
        self.assertEqual(
            [post["path"] for post in CredentialClientStub.posts],
            ["/rest/v1/rpc/create_broker_credential"],
        )
        self.assertNotIn("raw-secret-value", response.model_dump_json())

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
                payload = (
                    [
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
                    ]
                    if path == "/rest/v1/broker_credentials"
                    else []
                )
                return httpx.Response(
                    200,
                    json=payload,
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

    def test_lists_latest_failed_validation_as_retryable(self) -> None:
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
                if path == "/rest/v1/broker_credentials":
                    payload: list[dict[str, object]] = [_credential_row(
                        provider_account_id=None,
                        status="pending_validation",
                    )]
                else:
                    payload = [
                        {
                            "broker_credential_id": _credential_row()["id"],
                            "outcome": "failed",
                            "created_at": "2026-05-27T04:00:02Z",
                        }
                    ]
                return httpx.Response(
                    200,
                    json=payload,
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

        self.assertEqual(response[0].validation_status, "failed")

    def test_get_secret_material_calls_service_role_rpc(self) -> None:
        class CredentialClientStub:
            posts: list[dict[str, object]] = []

            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
            ) -> httpx.Response:
                self.__class__.posts.append({"path": path, "json": json})
                return httpx.Response(
                    200,
                    json=[
                        {
                            "broker_credential_id": (
                                "11111111-1111-1111-1111-111111111111"
                            ),
                            "connected_broker_account_id": (
                                "22222222-2222-2222-2222-222222222222"
                            ),
                            "provider": "schwab",
                            "environment": "live",
                            "provider_account_id": "hash-ira",
                            "status": "pending_validation",
                            "is_default": True,
                            "primary_key": "schwab-app-key",
                            "secondary_secret": (
                                '{"app_secret":"schwab-app-secret",'
                                '"refresh_token":"schwab-refresh-token"}'
                            ),
                        }
                    ],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            material = get_broker_credential_secret_material(
                PROFILE,
                "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                broker_credential_id="11111111-1111-1111-1111-111111111111",
                provider="schwab",
                environment="live",
            )

        self.assertEqual(
            CredentialClientStub.posts[0],
            {
                "path": "/rest/v1/rpc/get_broker_credential_secret_material",
                "json": {
                    "p_supabase_user_id": PROFILE.user_id,
                    "p_platform_account_id": (
                        "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
                    ),
                    "p_broker_credential_id": (
                        "11111111-1111-1111-1111-111111111111"
                    ),
                    "p_connected_broker_account_id": None,
                    "p_provider": "schwab",
                    "p_environment": "live",
                },
            },
        )
        self.assertEqual(material.provider, "schwab")
        self.assertEqual(material.provider_account_id, "hash-ira")
        self.assertEqual(material.primary_key, "schwab-app-key")
        self.assertIn("schwab-refresh-token", material.secondary_secret)

    def test_get_secret_material_returns_not_found_without_leaking_details(
        self,
    ) -> None:
        class CredentialClientStub:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def __enter__(self) -> "CredentialClientStub":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def post(
                self,
                path: str,
                json: dict[str, object],
            ) -> httpx.Response:
                return httpx.Response(
                    200,
                    json=[],
                    request=httpx.Request(
                        "POST",
                        f"https://project-ref.supabase.co{path}",
                    ),
                )

        with patch(
            "app.supabase_broker_credentials.httpx.Client",
            CredentialClientStub,
        ):
            with self.assertRaises(HTTPException) as error:
                get_broker_credential_secret_material(
                    PROFILE,
                    "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
                    broker_credential_id="11111111-1111-1111-1111-111111111111",
                )

        self.assertEqual(error.exception.status_code, 404)
        self.assertEqual(
            error.exception.detail,
            "BROKER_CREDENTIAL_SECRET_MATERIAL_NOT_FOUND",
        )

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
