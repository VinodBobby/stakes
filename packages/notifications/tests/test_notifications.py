from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

from stakes_notifications.compliance import (
    ComplianceValueError,
    compliance_skip_reason,
    implied_consent_expiry,
    jurisdiction_for_country,
    normalize_country_code,
    normalize_region_code,
)
from stakes_notifications.contacts import ContactValueError, email_hash, normalize_email
from stakes_notifications.eligibility import (
    EligibilityInput,
    EligibilityResult,
    check_eligibility,
)
from stakes_notifications.render import (
    EmailRenderContext,
    RenderError,
    html_to_text,
    render_email,
    validate_merge_variables,
)
from stakes_notifications.subscriptions import (
    ContactStatus,
    ListKind,
    SubscribeActor,
    SubscriptionStatus,
    effective_subscription_status,
    ensure_system_lists,
    subscribe_decision,
)
from stakes_notifications.tokens import (
    TokenError,
    sign_confirmation_token,
    sign_undo_token,
    sign_unsubscribe_token,
    verify_confirmation_token,
    verify_undo_token,
    verify_unsubscribe_token,
)


class _SeedCursor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def __enter__(self) -> _SeedCursor:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, query: str, parameters: tuple[object, ...]) -> None:
        self.calls.append((" ".join(query.lower().split()), parameters))

    def fetchall(self) -> list[tuple[str, str]]:
        return [
            ("list-1", "system.trading_activity"),
            ("list-2", "system.strategy_alerts"),
            ("list-3", "system.product"),
        ]


class _SeedConnection:
    def __init__(self, cursor: _SeedCursor) -> None:
        self._cursor = cursor

    def cursor(self) -> _SeedCursor:
        return self._cursor


class ContactTests(unittest.TestCase):
    def test_normalizes_and_hashes_email(self) -> None:
        self.assertEqual(normalize_email("  Name@Example.COM "), "name@example.com")
        self.assertEqual(
            email_hash("Name@Example.COM"),
            email_hash(" name@example.com "),
        )

    def test_rejects_unsafe_email_values(self) -> None:
        with self.assertRaises(ContactValueError):
            normalize_email("person@example.com\nBcc: other@example.com")
        with self.assertRaises(ContactValueError):
            normalize_email("not-an-email")


class ComplianceTests(unittest.TestCase):
    def test_jurisdiction_map_handles_eu_eea_uk_canada_and_us(self) -> None:
        self.assertEqual(jurisdiction_for_country("DE"), "eu_eea_uk")
        self.assertEqual(jurisdiction_for_country("IS"), "eu_eea_uk")
        self.assertEqual(jurisdiction_for_country("GB"), "eu_eea_uk")
        self.assertEqual(jurisdiction_for_country("CA"), "ca")
        self.assertEqual(jurisdiction_for_country("US"), "us")
        self.assertEqual(jurisdiction_for_country(None), "unknown")

    def test_country_and_region_validation_rejects_bad_codes(self) -> None:
        self.assertEqual(normalize_country_code("ca"), "CA")
        self.assertEqual(normalize_region_code("ca-qc", country_code="CA"), "CA-QC")
        with self.assertRaises(ComplianceValueError):
            normalize_country_code("ZZ")
        with self.assertRaises(ComplianceValueError):
            normalize_region_code("US-CA", country_code="CA")

    def test_casl_expiry_uses_the_required_periods(self) -> None:
        started = datetime(2024, 2, 29, 10, tzinfo=UTC)
        self.assertEqual(
            implied_consent_expiry(
                started,
                "existing_business_relationship_purchase",
            ),
            datetime(2026, 2, 28, 10, tzinfo=UTC),
        )
        self.assertEqual(
            implied_consent_expiry(
                started,
                "existing_business_relationship_inquiry",
            ),
            datetime(2024, 8, 29, 10, tzinfo=UTC),
        )

    def test_enforcement_is_off_by_default_and_has_specific_skip_reasons(self) -> None:
        now = datetime(2026, 10, 17, tzinfo=UTC)
        expired = now - timedelta(seconds=1)
        self.assertIsNone(
            compliance_skip_reason(
                enforce=False,
                list_kind="custom",
                list_category="marketing",
                jurisdiction="ca",
                gdpr_lawful_basis="unknown",
                casl_consent_type="implied",
                casl_implied_consent_expires_at=expired,
                now=now,
            )
        )
        self.assertEqual(
            compliance_skip_reason(
                enforce=True,
                list_kind="custom",
                list_category="marketing",
                jurisdiction="ca",
                gdpr_lawful_basis="unknown",
                casl_consent_type="implied",
                casl_implied_consent_expires_at=expired,
                now=now,
            ),
            "skipped_consent_expired",
        )
        self.assertEqual(
            compliance_skip_reason(
                enforce=True,
                list_kind="custom",
                list_category="marketing",
                jurisdiction="eu_eea_uk",
                gdpr_lawful_basis="unknown",
                casl_consent_type="express",
                casl_implied_consent_expires_at=None,
                now=now,
            ),
            "skipped_consent_unknown",
        )


class TokenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 10, 17, 12, tzinfo=UTC)
        self.secrets = {"current": "current-secret", "old": "old-secret"}

    def test_unsubscribe_tokens_verify_after_key_rotation(self) -> None:
        token = sign_unsubscribe_token(
            contact_id="contact-1",
            list_id="list-1",
            delivery_id="delivery-1",
            channel="email",
            secrets={"old": "old-secret"},
            now=self.now,
        )

        claims = verify_unsubscribe_token(token, self.secrets)

        self.assertEqual(claims["ct"], "contact-1")
        self.assertEqual(claims["l"], "list-1")

    def test_tampered_and_expired_tokens_are_rejected(self) -> None:
        confirmation = sign_confirmation_token(
            contact_id="contact-1",
            list_id="list-1",
            secrets=self.secrets,
            now=self.now,
        )
        with self.assertRaises(TokenError):
            verify_confirmation_token(
                f"{confirmation[:-1]}x",
                self.secrets,
                now=self.now,
            )
        with self.assertRaises(TokenError):
            verify_confirmation_token(
                confirmation,
                self.secrets,
                now=self.now + timedelta(days=7),
            )

    def test_undo_token_honors_its_window(self) -> None:
        token = sign_undo_token(
            contact_id="contact-1",
            list_id="list-1",
            secrets=self.secrets,
            now=self.now,
            window=timedelta(days=30),
        )

        self.assertEqual(
            verify_undo_token(
                token,
                self.secrets,
                now=self.now + timedelta(days=29),
            )["ct"],
            "contact-1",
        )
        with self.assertRaises(TokenError):
            verify_undo_token(
                token,
                self.secrets,
                now=self.now + timedelta(days=30),
            )


class SubscriptionTests(unittest.TestCase):
    def test_system_lists_are_seeded_idempotently_for_an_account(self) -> None:
        cursor = _SeedCursor()
        connection = _SeedConnection(cursor)
        ids = iter(("list-1", "list-2", "list-3"))

        list_ids = ensure_system_lists(
            connection,
            "account-1",
            id_factory=lambda: next(ids),
        )

        self.assertEqual(
            list_ids,
            {
                "system.trading_activity": "list-1",
                "system.strategy_alerts": "list-2",
                "system.product": "list-3",
            },
        )
        insert_queries = [
            query
            for query, _ in cursor.calls
            if "insert into subscription_lists" in query
        ]
        self.assertEqual(len(insert_queries), 3)
        self.assertTrue(all("on conflict" in query for query in insert_queries))

    def test_re_subscription_rules_protect_opt_outs(self) -> None:
        self.assertEqual(
            subscribe_decision(
                actor=SubscribeActor.IMPORT,
                existing_contact_status=ContactStatus.ACTIVE,
                existing_subscription_status=SubscriptionStatus.UNSUBSCRIBED,
            ).result,
            "previously_unsubscribed",
        )
        signup = subscribe_decision(
            actor=SubscribeActor.SIGNUP_FORM,
            existing_contact_status=ContactStatus.ACTIVE,
            existing_subscription_status=SubscriptionStatus.UNSUBSCRIBED,
        )
        self.assertEqual(signup.subscription_status, SubscriptionStatus.PENDING)
        self.assertTrue(signup.send_confirmation)

    def test_pending_and_cleaned_subscription_actions_are_safe(self) -> None:
        self.assertEqual(
            subscribe_decision(
                actor=SubscribeActor.IMPORT,
                existing_contact_status=ContactStatus.ACTIVE,
                existing_subscription_status=SubscriptionStatus.PENDING,
            ).result,
            "duplicate",
        )
        self.assertTrue(
            subscribe_decision(
                actor=SubscribeActor.SIGNUP_FORM,
                existing_contact_status=ContactStatus.ACTIVE,
                existing_subscription_status=SubscriptionStatus.PENDING,
            ).send_confirmation
        )
        self.assertEqual(
            subscribe_decision(
                actor=SubscribeActor.SIGNUP_FORM,
                existing_contact_status=ContactStatus.ACTIVE,
                existing_subscription_status=SubscriptionStatus.CLEANED,
            ).result,
            "suppressed",
        )

    def test_unsubscribed_all_can_only_return_through_self_service(self) -> None:
        self.assertEqual(
            subscribe_decision(
                actor=SubscribeActor.ADMIN,
                existing_contact_status=ContactStatus.UNSUBSCRIBED_ALL,
                existing_subscription_status=SubscriptionStatus.SUBSCRIBED,
            ).result,
            "previously_unsubscribed",
        )
        decision = subscribe_decision(
            actor=SubscribeActor.PREFERENCE_CENTER,
            existing_contact_status=ContactStatus.UNSUBSCRIBED_ALL,
            existing_subscription_status=SubscriptionStatus.SUBSCRIBED,
        )
        self.assertEqual(decision.subscription_status, SubscriptionStatus.PENDING)
        self.assertTrue(decision.restore_contact_on_confirmation)

    def test_system_default_is_overridden_by_an_explicit_unsubscribe(self) -> None:
        self.assertEqual(
            effective_subscription_status(
                list_kind=ListKind.SYSTEM,
                contact_status=ContactStatus.ACTIVE,
                stored_status=None,
                is_user_linked=True,
                is_active_account_member=True,
            ),
            SubscriptionStatus.SUBSCRIBED,
        )
        self.assertEqual(
            effective_subscription_status(
                list_kind=ListKind.SYSTEM,
                contact_status=ContactStatus.ACTIVE,
                stored_status=SubscriptionStatus.UNSUBSCRIBED,
                is_user_linked=True,
                is_active_account_member=True,
            ),
            SubscriptionStatus.UNSUBSCRIBED,
        )
        self.assertIsNone(
            effective_subscription_status(
                list_kind=ListKind.CUSTOM,
                contact_status=ContactStatus.ACTIVE,
                stored_status=None,
                is_user_linked=False,
                is_active_account_member=False,
            )
        )


class EligibilityTests(unittest.TestCase):
    def test_only_eligible_contacts_can_receive_non_security_mail(self) -> None:
        self.assertEqual(
            check_eligibility(
                EligibilityInput(
                    category="trading_activity",
                    contact_status="active",
                    list_kind="system",
                    stored_subscription_status=None,
                    is_user_linked=True,
                    is_active_account_member=True,
                    is_suppressed=False,
                )
            ).result,
            EligibilityResult.SEND,
        )
        self.assertEqual(
            check_eligibility(
                EligibilityInput(
                    category="trading_activity",
                    contact_status="active",
                    list_kind="system",
                    stored_subscription_status="unsubscribed",
                    is_user_linked=True,
                    is_active_account_member=True,
                    is_suppressed=False,
                )
            ).result,
            EligibilityResult.UNSUBSCRIBED,
        )
        self.assertEqual(
            check_eligibility(
                EligibilityInput(
                    category="marketing",
                    contact_status="active",
                    list_kind="custom",
                    stored_subscription_status=None,
                    is_suppressed=False,
                )
            ).result,
            EligibilityResult.UNSUBSCRIBED,
        )

    def test_suppression_and_security_constraints_take_precedence(self) -> None:
        self.assertEqual(
            check_eligibility(
                EligibilityInput(
                    category="security",
                    contact_status="active",
                    is_suppressed=True,
                    is_user_linked=True,
                    security_event_matches_contact=True,
                )
            ).result,
            EligibilityResult.SUPPRESSED,
        )
        self.assertEqual(
            check_eligibility(
                EligibilityInput(
                    category="security",
                    contact_status="active",
                    is_suppressed=False,
                    is_user_linked=False,
                    security_event_matches_contact=True,
                )
            ).result,
            EligibilityResult.NO_RECIPIENT,
        )

    def test_pending_confirmation_can_restore_a_self_service_opt_out(self) -> None:
        self.assertEqual(
            check_eligibility(
                EligibilityInput(
                    category="subscription",
                    contact_status="unsubscribed_all",
                    stored_subscription_status="pending",
                    is_suppressed=False,
                )
            ).result,
            EligibilityResult.SEND,
        )
        self.assertEqual(
            check_eligibility(
                EligibilityInput(
                    category="subscription",
                    contact_status="erased",
                    stored_subscription_status="pending",
                    is_suppressed=True,
                )
            ).result,
            EligibilityResult.SUPPRESSED,
        )


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.context = EmailRenderContext(
            values={"first_name": "<Ada>", "account_name": "Stakes"},
            attributes={"ticker": "AAPL"},
            list_name="Weekly notes",
            unsubscribe_url="https://app.example/unsubscribe?x=1&y=2",
            preferences_url="https://app.example/preferences",
            postal_address="123 Main St",
        )

    def test_rendering_escapes_html_and_adds_list_footer(self) -> None:
        rendered = render_email(
            subject="Hi {{first_name}}",
            html_body="<p>Hello {{first_name}}: {{attr.ticker}}</p>",
            context=self.context,
        )

        self.assertEqual(rendered.subject, "Hi <Ada>")
        self.assertIn("Hello &lt;Ada&gt;: AAPL", rendered.html)
        self.assertIn("Unsubscribe", rendered.html)
        self.assertIn("(https://app.example/preferences)", rendered.text)

    def test_security_layout_omits_unsubscribe_and_unknown_values_fail(self) -> None:
        security_context = EmailRenderContext(
            values={},
            attributes={},
            is_security=True,
        )
        rendered = render_email(
            subject="Security notice",
            html_body="<p>Review your login.</p>",
            context=security_context,
        )
        self.assertNotIn("Unsubscribe", rendered.html)
        with self.assertRaises(RenderError):
            render_email(
                subject="Missing address",
                html_body="<p>Body</p>",
                context=EmailRenderContext(
                    values={},
                    attributes={},
                    list_name="Updates",
                    unsubscribe_url="https://app.example/unsubscribe",
                    preferences_url="https://app.example/preferences",
                ),
            )
        with self.assertRaises(RenderError):
            validate_merge_variables("{{unknown_value}}")

    def test_html_to_text_preserves_links_and_size_limit(self) -> None:
        self.assertEqual(
            html_to_text('<p>Read <a href="https://example.com">more</a>.</p>'),
            "Read more (https://example.com).",
        )
        with self.assertRaises(RenderError):
            render_email(
                subject="Large",
                html_body="x" * 100,
                context=self.context,
                max_html_bytes=1,
            )
