import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.schemas import (
    ContactDeliveryResponse,
    ContactSubscriptionResponse,
    SubscriptionListCreateRequest,
    SubscriptionListUpdateRequest,
)
from app.subscriptions import (
    AdminSubscriptionList,
    SubscriptionContact,
    SubscriptionContactDetail,
    create_account_subscription_list,
    erase_account_contact,
    find_account_contacts_by_email,
    get_account_contact,
    update_account_subscription_list,
)
from fastapi import HTTPException


class SubscriptionAdminApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.context = FakeAccountContext()

    def test_create_list_normalizes_origins_and_records_an_audit_event(self) -> None:
        repository = FakeSubscriptionAdminRepository()
        request = SubscriptionListCreateRequest(
            key="weekly-market-notes",
            name="Weekly market notes",
            category="marketing",
            public_signup=True,
            signup_allowed_origins=[
                "https://www.example.com/",
                "https://www.example.com",
            ],
        )

        with patch("app.subscriptions.record_audit_event") as audit_event:
            response = create_account_subscription_list(
                "account-1",
                request,
                repository=repository,
                account_context=self.context,
            )

        self.assertEqual(repository.create_origins, ["https://www.example.com"])
        self.assertEqual(response.key, "weekly-market-notes")
        audit_event.assert_called_once()
        self.assertEqual(
            audit_event.call_args.kwargs["action"], "subscription_list.created"
        )

    def test_update_rejects_an_empty_payload(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            update_account_subscription_list(
                "account-1",
                "list-1",
                SubscriptionListUpdateRequest(),
                repository=FakeSubscriptionAdminRepository(),
                account_context=self.context,
            )

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail, "SUBSCRIPTION_LIST_UPDATE_EMPTY")

    def test_contact_search_normalizes_email_and_detail_keeps_delivery_history(
        self,
    ) -> None:
        repository = FakeSubscriptionAdminRepository()

        contacts = find_account_contacts_by_email(
            "account-1",
            "Recipient@Example.com",
            repository=repository,
            account_context=self.context,
        )
        detail = get_account_contact(
            "account-1",
            "contact-1",
            repository=repository,
            account_context=self.context,
        )

        self.assertEqual(repository.searched_email, "recipient@example.com")
        self.assertEqual(contacts[0].email, "recipient@example.com")
        self.assertEqual(detail.subscriptions[0].status, "subscribed")
        self.assertEqual(detail.deliveries[0].delivery_id, "delivery-1")

    def test_erase_contact_records_an_audit_event(self) -> None:
        repository = FakeSubscriptionAdminRepository()

        with patch("app.subscriptions.record_audit_event") as audit_event:
            erase_account_contact(
                "account-1",
                "contact-1",
                repository=repository,
                account_context=self.context,
            )

        self.assertEqual(repository.erased_contact_id, "contact-1")
        audit_event.assert_called_once()
        self.assertEqual(audit_event.call_args.kwargs["action"], "contact.erased")


class FakeAccountContext:
    def __init__(self) -> None:
        self.actor = SimpleNamespace(user_id="admin-1")

    def require_platform_account(self, platform_account_id: str) -> None:
        if platform_account_id != "account-1":
            raise AssertionError("unexpected platform account")


class FakeSubscriptionAdminRepository:
    def __init__(self) -> None:
        self.create_origins: list[str] | None = None
        self.searched_email: str | None = None
        self.erased_contact_id: str | None = None

    def lists(self, _platform_account_id: str) -> list[AdminSubscriptionList]:
        return [self._list()]

    def get_list(
        self, _platform_account_id: str, list_id: str
    ) -> AdminSubscriptionList | None:
        return self._list() if list_id == "list-1" else None

    def create_list(
        self,
        _platform_account_id: str,
        _request: SubscriptionListCreateRequest,
        *,
        signup_allowed_origins: list[str],
    ) -> AdminSubscriptionList:
        self.create_origins = signup_allowed_origins
        return self._list()

    def update_list(
        self,
        _platform_account_id: str,
        list_id: str,
        _request: SubscriptionListUpdateRequest,
        *,
        signup_allowed_origins: list[str] | None,
    ) -> AdminSubscriptionList | None:
        return self._list() if list_id == "list-1" else None

    def find_contacts_by_email(
        self, _platform_account_id: str, email: str
    ) -> list[SubscriptionContact]:
        self.searched_email = email
        return [self._contact()]

    def contact_detail(
        self, _platform_account_id: str, contact_id: str
    ) -> SubscriptionContactDetail | None:
        if contact_id != "contact-1":
            return None
        timestamp = datetime(2026, 10, 18, tzinfo=UTC)
        return SubscriptionContactDetail(
            contact=self._contact(),
            subscriptions=(
                ContactSubscriptionResponse(
                    list_id="list-1",
                    key="weekly-market-notes",
                    name="Weekly market notes",
                    kind="custom",
                    status="subscribed",
                    last_source="admin",
                    subscribed_at=timestamp,
                    confirmed_at=timestamp,
                    updated_at=timestamp,
                ),
            ),
            deliveries=(
                ContactDeliveryResponse(
                    delivery_id="delivery-1",
                    notification_type="market.notes",
                    list_id="list-1",
                    list_name="Weekly market notes",
                    channel="email",
                    status="sent",
                    sent_at=timestamp,
                    created_at=timestamp,
                ),
            ),
        )

    def erase_contact(self, _platform_account_id: str, contact_id: str) -> bool:
        self.erased_contact_id = contact_id
        return contact_id == "contact-1"

    @staticmethod
    def _list() -> AdminSubscriptionList:
        return AdminSubscriptionList(
            id="list-1",
            platform_account_id="account-1",
            key="weekly-market-notes",
            name="Weekly market notes",
            description=None,
            kind="custom",
            category="marketing",
            public_signup=True,
            public_id="public-list-1",
            signup_allowed_origins=("https://www.example.com",),
            status="active",
        )

    @staticmethod
    def _contact() -> SubscriptionContact:
        timestamp = datetime(2026, 10, 18, tzinfo=UTC)
        return SubscriptionContact(
            id="contact-1",
            platform_account_id="account-1",
            email="recipient@example.com",
            first_name="Recipient",
            last_name=None,
            attributes={},
            status="active",
            source="admin",
            created_at=timestamp,
            updated_at=timestamp,
        )
