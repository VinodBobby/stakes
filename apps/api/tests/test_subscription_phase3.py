import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.schemas import (
    ContactConsentRequest,
    ContactImportResponse,
    ContactSubscriptionBatchRequest,
    ContactSubscriptionUpsertRequest,
)
from app.subscriptions import (
    BatchSubscriptionResult,
    StoredContactImport,
    create_account_contact_import,
    get_account_contact_import,
    unsubscribe_account_subscriptions,
    upsert_account_subscriptions,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient


class SubscriptionPhase3Tests(unittest.TestCase):
    def test_import_stages_invalid_attribute_rows_and_enqueues_work(self) -> None:
        repository = FakePhase3Repository()
        queue = FakeQueue()
        contents = b"email,segment\nreader@example.com," + b"x" * 257

        with patch("app.subscriptions.record_audit_event"):
            response = create_account_contact_import(
                "account-1",
                "list-1",
                file_name="contacts.csv",
                contents=contents,
                mode="subscribe",
                consent_basis="event_registration",
                consent_description="Signed up at our October event.",
                require_confirmation=True,
                repository=repository,
                queue_producer=queue,
                account_context=FakeAccountContext(),
            )

        self.assertEqual(response.import_id, "import-1")
        self.assertEqual(repository.rows[0].result, "invalid")
        self.assertEqual(queue.entries[0][0], "stakes:contact_import")

    def test_import_lookup_rejects_a_list_path_that_does_not_match(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            get_account_contact_import(
                "account-1",
                "import-1",
                list_id="other-list",
                repository=FakePhase3Repository(),
                account_context=FakeAccountContext(),
            )

        self.assertEqual(raised.exception.status_code, 404)

    def test_batch_changes_use_the_admin_source(self) -> None:
        repository = FakePhase3Repository()

        with patch("app.subscriptions.record_audit_event"):
            response = upsert_account_subscriptions(
                "account-1",
                "list-1",
                _batch_request(),
                repository=repository,
                account_context=FakeAccountContext(),
            )

        self.assertEqual(repository.upsert_source, "admin")
        self.assertEqual(response.results[0].result, "pending")

    def test_service_key_cannot_skip_confirmation(self) -> None:
        request = _batch_request(require_confirmation=False)
        with self.assertRaises(HTTPException) as raised:
            upsert_account_subscriptions(
                "account-1",
                "list-1",
                request,
                repository=FakePhase3Repository(),
                account_context=FakeAccountContext(principal_type="service"),
            )

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(
            raised.exception.detail,
            "SERVICE_PRINCIPAL_CONFIRMATION_REQUIRED",
        )

    def test_batch_unsubscribe_uses_admin_source(self) -> None:
        repository = FakePhase3Repository()

        with patch("app.subscriptions.record_audit_event"):
            response = unsubscribe_account_subscriptions(
                "account-1",
                "list-1",
                emails=["reader@example.com"],
                repository=repository,
                account_context=FakeAccountContext(),
            )

        self.assertEqual(repository.unsubscribe_source, "admin")
        self.assertEqual(response.results[0].result, "unsubscribed")

    def test_import_route_accepts_a_csv_file(self) -> None:
        from app.main import app

        result = ContactImportResponse(
            import_id="import-1",
            list_id="list-1",
            mode="subscribe",
            status="queued",
            counts={},
        )
        client = TestClient(app)
        with patch(
            "app.main.create_account_contact_import",
            return_value=result,
        ) as create:
            response = client.post(
                "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/lists/list-1/imports",
                headers={"Authorization": "Bearer local-test-token"},
                data={
                    "consent_basis": "event_registration",
                    "consent_description": "October event",
                    "require_confirmation": "true",
                    "mode": "subscribe",
                },
                files={"file": ("contacts.csv", b"email\nreader@example.com\n")},
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(
            create.call_args.kwargs["contents"],
            b"email\nreader@example.com\n",
        )


class FakeAccountContext:
    def __init__(self, *, principal_type: str = "user") -> None:
        self.actor = SimpleNamespace(
            user_id="admin-1",
            principal_type=principal_type,
            allowed_list_ids=None,
        )
        self.request_id = "request-1"
        self.correlation_id = "request-1"

    def require_platform_account(self, platform_account_id: str) -> None:
        if platform_account_id != "account-1":
            raise AssertionError("unexpected platform account")


class FakePhase3Repository:
    def __init__(self) -> None:
        self.rows = []
        self.upsert_source: str | None = None
        self.unsubscribe_source: str | None = None

    def create_import(self, *_args: object, **kwargs: object) -> StoredContactImport:
        self.rows = kwargs["rows"]
        return StoredContactImport(
            id="import-1",
            list_id="list-1",
            mode="subscribe",
            status="queued",
            counts={},
        )

    @staticmethod
    def get_import(*_args: object) -> StoredContactImport:
        return StoredContactImport(
            id="import-1",
            list_id="list-1",
            mode="subscribe",
            status="queued",
            counts={},
        )

    def upsert_subscriptions(
        self, *_args: object, **kwargs: object
    ) -> list[BatchSubscriptionResult]:
        self.upsert_source = str(kwargs["source"])
        return [BatchSubscriptionResult(email="reader@example.com", result="pending")]

    def unsubscribe_subscriptions(
        self, *_args: object, **kwargs: object
    ) -> list[BatchSubscriptionResult]:
        self.unsubscribe_source = str(kwargs["source"])
        return [
            BatchSubscriptionResult(email="reader@example.com", result="unsubscribed")
        ]


class FakeQueue:
    def __init__(self) -> None:
        self.entries: list[tuple[str, object]] = []

    def enqueue(self, stream: str, envelope: object) -> None:
        self.entries.append((stream, envelope))


def _batch_request(
    *, require_confirmation: bool = True
) -> ContactSubscriptionBatchRequest:
    return ContactSubscriptionBatchRequest(
        require_confirmation=require_confirmation,
        items=[
            ContactSubscriptionUpsertRequest(
                email="reader@example.com",
                consent=ContactConsentRequest(
                    source="website",
                    captured_at=datetime(2026, 10, 18, tzinfo=UTC),
                ),
            )
        ],
    )
