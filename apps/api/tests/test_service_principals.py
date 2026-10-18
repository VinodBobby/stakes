import unittest
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.main import app
from app.schemas import ServicePrincipalCreateRequest
from app.service_principals import (
    NewServicePrincipal,
    ServicePrincipal,
    create_service_principal,
    reset_service_principal_cache,
    verify_service_key,
)
from fastapi.testclient import TestClient

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


class ServicePrincipalTests(unittest.TestCase):
    def tearDown(self) -> None:
        reset_service_principal_cache()

    def test_new_key_is_returned_once_and_verifies_against_its_digest(self) -> None:
        repository = MemoryServicePrincipalRepository()
        request = ServicePrincipalCreateRequest(
            name="Release bot",
            scopes=["notifications:broadcast"],
            allowed_audience_types=["subscribers"],
            allow_raw_html=True,
        )

        with patch("app.service_principals.record_audit_event"):
            result = create_service_principal(
                ACCOUNT_ID,
                request,
                created_by_user_id="user-1",
                repository=repository,
            )

        self.assertTrue(result.token.startswith("stk_svc_"))
        self.assertNotIn(result.token, str(repository.created.secret_hash))
        verified = verify_service_key(result.token, repository=repository)
        self.assertEqual(verified.id, result.principal.id)
        self.assertEqual(repository.touched_key_id, result.principal.key_id)

    def test_service_key_can_only_use_allowlisted_routes_and_scopes(self) -> None:
        principal = _principal(scopes=frozenset({"notifications:read"}))
        client = TestClient(app, headers={"Authorization": "Bearer stk_svc_fake"})

        with (
            patch("app.auth.verify_service_key", return_value=principal),
            patch("app.main.list_notification_broadcasts", return_value=([], None)),
        ):
            allowed = client.get(f"/accounts/{ACCOUNT_ID}/notifications/broadcasts")
            denied = client.get("/me")

        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["detail"], "SERVICE_PRINCIPAL_NOT_ALLOWED")

    def test_service_key_cannot_cross_accounts_or_skip_required_scope(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer stk_svc_fake"})

        with patch("app.auth.verify_service_key", return_value=_principal()):
            missing_scope = client.get(
                f"/accounts/{ACCOUNT_ID}/notifications/broadcasts"
            )
            other_account = client.get(
                "/accounts/another-account/notifications/broadcasts"
            )

        self.assertEqual(missing_scope.status_code, 403)
        self.assertEqual(
            missing_scope.json()["detail"], "SERVICE_PRINCIPAL_SCOPE_REQUIRED"
        )
        self.assertEqual(other_account.status_code, 404)


@dataclass
class MemoryServicePrincipalRepository:
    created: NewServicePrincipal | None = None
    touched_key_id: str | None = None

    def create(self, principal: NewServicePrincipal) -> ServicePrincipal:
        self.created = principal
        now = datetime.now(UTC)
        return ServicePrincipal(
            id=principal.id,
            key_id=principal.key_id,
            secret_hash=principal.secret_hash,
            previous_secret_hash=None,
            previous_secret_expires_at=None,
            platform_account_id=principal.platform_account_id,
            name=principal.request.name,
            scopes=frozenset(principal.request.scopes),
            allowed_list_ids=(
                frozenset(principal.request.allowed_list_ids)
                if principal.request.allowed_list_ids is not None
                else None
            ),
            allow_security=principal.request.allow_security,
            allowed_audience_types=frozenset(principal.request.allowed_audience_types),
            allow_raw_html=principal.request.allow_raw_html,
            rate_limit_per_minute=principal.request.rate_limit_per_minute,
            daily_recipient_quota=principal.request.daily_recipient_quota,
            per_recipient_hourly_cap=principal.request.per_recipient_hourly_cap,
            status="active",
            expires_at=principal.expires_at,
            last_used_at=None,
            created_at=now,
        )

    def find_by_key_id(self, key_id: str) -> ServicePrincipal | None:
        if self.created is None or self.created.key_id != key_id:
            return None
        return self.create(self.created)

    def touch_last_used(self, key_id: str) -> None:
        self.touched_key_id = key_id


def _principal(*, scopes: frozenset[str] = frozenset()) -> ServicePrincipal:
    now = datetime.now(UTC)
    return ServicePrincipal(
        id="service-1",
        key_id="ABCDEF234567",
        secret_hash=b"x" * 32,
        previous_secret_hash=None,
        previous_secret_expires_at=None,
        platform_account_id=ACCOUNT_ID,
        name="Test service",
        scopes=scopes,
        allowed_list_ids=None,
        allow_security=False,
        allowed_audience_types=frozenset({"subscribers"}),
        allow_raw_html=True,
        rate_limit_per_minute=60,
        daily_recipient_quota=1_000,
        per_recipient_hourly_cap=5,
        status="active",
        expires_at=now + timedelta(days=1),
        last_used_at=None,
        created_at=now,
    )
