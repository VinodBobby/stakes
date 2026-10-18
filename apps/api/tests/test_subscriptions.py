import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch

from app.config import settings
from app.main import app
from app.schemas import (
    PublicSubscriptionAcceptedResponse,
    PublicSubscriptionRequest,
    SubscriptionPreferencesResponse,
    SubscriptionUnsubscribeResponse,
)
from app.subscriptions import (
    PublicSubscriptionList,
    SubscriptionMutation,
    UnsubscribeTarget,
    confirm_public_subscription,
    subscribe_from_public_form,
    unsubscribe_public_subscription,
)
from fastapi import HTTPException
from fastapi.testclient import TestClient
from stakes_notifications.tokens import (
    sign_confirmation_token,
    sign_unsubscribe_token,
)


class SubscriptionApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_notification_settings = settings.notifications
        settings.notifications = replace(
            settings.notifications,
            turnstile_secret_key="turnstile-secret",
            unsubscribe_secrets="primary:test-secret",
        )

    def tearDown(self) -> None:
        settings.notifications = self.original_notification_settings

    def test_unknown_public_list_returns_the_standard_accepted_response(self) -> None:
        repository = FakeSubscriptionRepository(public_list=None)
        with patch("app.subscriptions._verify_turnstile"):
            response = subscribe_from_public_form(
                _signup_request(),
                ip="203.0.113.8",
                user_agent="test",
                origin=None,
                country_from_ip=None,
                repository=repository,
                rate_limiter=FakeRateLimiter(),
            )

        self.assertEqual(response.status, "check_your_inbox")
        self.assertIsNone(repository.subscribe_args)

    def test_signup_normalizes_location_and_creates_a_pending_subscription(
        self,
    ) -> None:
        repository = FakeSubscriptionRepository()
        with patch("app.subscriptions._verify_turnstile"):
            response = subscribe_from_public_form(
                _signup_request(country_code="ca", region_code="ca-on"),
                ip="203.0.113.8",
                user_agent="test",
                origin=None,
                country_from_ip="US",
                repository=repository,
                rate_limiter=FakeRateLimiter(),
            )

        self.assertEqual(response.status, "check_your_inbox")
        self.assertIsNotNone(repository.subscribe_args)
        self.assertEqual(repository.subscribe_args["country_code"], "CA")
        self.assertEqual(repository.subscribe_args["region_code"], "CA-ON")
        self.assertEqual(repository.subscribe_args["jurisdiction_source"], "declared")

    def test_signup_rejects_an_origin_not_allowlisted_for_the_list(self) -> None:
        subscription_list = PublicSubscriptionList(
            id="list-1",
            platform_account_id="account-1",
            name="News",
            description=None,
            signup_allowed_origins=frozenset({"https://allowed.example"}),
        )
        repository = FakeSubscriptionRepository(public_list=subscription_list)
        with (
            patch("app.subscriptions._verify_turnstile"),
            self.assertRaises(HTTPException) as raised,
        ):
            subscribe_from_public_form(
                _signup_request(),
                ip="203.0.113.8",
                user_agent="test",
                origin="https://blocked.example",
                country_from_ip=None,
                repository=repository,
                rate_limiter=FakeRateLimiter(),
            )

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.detail, "SUBSCRIPTION_ORIGIN_NOT_ALLOWED")

    def test_confirmation_token_changes_a_pending_subscription_once(self) -> None:
        repository = FakeSubscriptionRepository()
        token = sign_confirmation_token(
            contact_id="contact-1",
            list_id="list-1",
            secrets={"primary": "test-secret"},
        )
        with patch("app.subscriptions.record_audit_event") as audit_event:
            response = confirm_public_subscription(token, repository=repository)

        self.assertEqual(response.status, "confirmed")
        self.assertEqual(response.list_name, "News")
        audit_event.assert_called_once()

    def test_invalid_confirmation_token_is_rejected_without_a_mutation(self) -> None:
        with self.assertRaises(HTTPException) as raised:
            confirm_public_subscription(
                "not-a-token", repository=FakeSubscriptionRepository()
            )

        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail, "SUBSCRIPTION_TOKEN_INVALID")

    def test_unsubscribe_is_idempotent_and_returns_an_undo_token(self) -> None:
        repository = FakeSubscriptionRepository()
        token = sign_unsubscribe_token(
            contact_id="contact-1",
            list_id="list-1",
            delivery_id="delivery-1",
            channel="email",
            secrets={"primary": "test-secret"},
            now=datetime(2026, 10, 18, tzinfo=UTC),
        )
        with patch("app.subscriptions.record_audit_event") as audit_event:
            response = unsubscribe_public_subscription(
                token,
                source="one_click",
                ip="203.0.113.8",
                user_agent="test",
                repository=repository,
            )

        self.assertEqual(response.list_name, "News")
        self.assertTrue(response.undo_token)
        self.assertEqual(repository.unsubscribe_args["source"], "one_click")
        audit_event.assert_called_once()

    def test_public_signup_route_does_not_require_a_bearer_token(self) -> None:
        client = TestClient(app)
        with patch(
            "app.main.subscribe_from_public_form",
            return_value=PublicSubscriptionAcceptedResponse(status="check_your_inbox"),
        ):
            response = client.post(
                "/subscriptions/subscribe", json=_signup_request().model_dump()
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"status": "check_your_inbox"})

    def test_mail_client_one_click_body_selects_the_one_click_source(self) -> None:
        client = TestClient(app)
        result = SubscriptionUnsubscribeResponse(list_name="News", undo_token="undo")
        with patch(
            "app.main.unsubscribe_public_subscription",
            return_value=result,
        ) as unsubscribe:
            response = client.post(
                "/subscriptions/unsubscribe?token=signed-token",
                data="List-Unsubscribe=One-Click",
                headers={"content-type": "application/x-www-form-urlencoded"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(unsubscribe.call_args.kwargs["source"], "one_click")


class FakeSubscriptionRepository:
    def __init__(
        self,
        *,
        public_list: PublicSubscriptionList | None | object = ...,
    ) -> None:
        self.public_list_value = (
            PublicSubscriptionList(
                id="list-1",
                platform_account_id="account-1",
                name="News",
                description="Weekly market notes",
                signup_allowed_origins=frozenset(),
            )
            if public_list is ...
            else public_list
        )
        self.subscribe_args: dict[str, object] | None = None
        self.unsubscribe_args: dict[str, object] | None = None

    def public_list(self, _public_id: str) -> PublicSubscriptionList | None:
        return self.public_list_value  # type: ignore[return-value]

    def subscribe(
        self, subscription_list: PublicSubscriptionList, **kwargs: object
    ) -> SubscriptionMutation:
        self.subscribe_args = kwargs
        return SubscriptionMutation(
            platform_account_id=subscription_list.platform_account_id,
            contact_id="contact-1",
            list_id=subscription_list.id,
            list_name=subscription_list.name,
            changed=True,
            event_created=True,
        )

    def confirm(self, contact_id: str, list_id: str) -> SubscriptionMutation:
        return SubscriptionMutation(
            platform_account_id="account-1",
            contact_id=contact_id,
            list_id=list_id,
            list_name="News",
            changed=True,
            event_created=True,
        )

    def unsubscribe_target(
        self,
        contact_id: str,
        list_id: str,
        delivery_id: str,
    ) -> UnsubscribeTarget:
        return UnsubscribeTarget(
            platform_account_id="account-1",
            contact_id=contact_id,
            list_id=list_id,
            list_name="News",
            list_description="Weekly market notes",
            delivery_id=delivery_id,
            sent_at=datetime.now(UTC),
            broadcast_id="broadcast-1",
            subscription_status="subscribed",
        )

    def unsubscribe(
        self, target: UnsubscribeTarget, **kwargs: object
    ) -> SubscriptionMutation:
        self.unsubscribe_args = kwargs
        return SubscriptionMutation(
            platform_account_id=target.platform_account_id,
            contact_id=target.contact_id,
            list_id=target.list_id,
            list_name=target.list_name,
            changed=True,
            event_created=True,
        )

    def preferences(self, *_args: object) -> SubscriptionPreferencesResponse | None:
        return None

    def update_preferences(
        self,
        *_args: object,
    ) -> SubscriptionPreferencesResponse | None:
        return None

    def resubscribe(self, *_args: object) -> SubscriptionMutation | None:
        return None

    def record_unsubscribe_reason(self, *_args: object) -> bool:
        return False


class FakeRateLimiter:
    def allow_ip(self, _ip: str | None) -> bool:
        return True

    def allow_email(self, _email: str) -> bool:
        return True


def _signup_request(**overrides: object) -> PublicSubscriptionRequest:
    values = {
        "public_id": "public-list-1",
        "email": "person@example.com",
        "consent_text_version": "2026-10",
        "turnstile_token": "turnstile-token",
    }
    values.update(overrides)
    return PublicSubscriptionRequest.model_validate(values)
