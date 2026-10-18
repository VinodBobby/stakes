from __future__ import annotations

import unittest
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import patch

from app.execution_controls import update_emergency_stop
from app.notification_producers import (
    PostgresSystemNotificationProducer,
    SystemNotification,
    emit_user_system_notification,
)
from app.paper_orders import _emit_paper_order_status_notification
from app.schemas import EmergencyStopRequest, UserProfileResponse
from app.supabase_broker_credentials import _emit_broker_validation_failure
from app.trade_calls import _emit_trade_call_ready_notification

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
PROFILE = UserProfileResponse(
    user_id="usr-admin",
    email="admin@stakes.example.com",
    display_name="Admin Operator",
    profile_type="admin",
    status="active",
    assigned_platform_account_id=None,
    accessible_platform_account_ids=[ACCOUNT_ID],
    allowed_actions=[],
    restricted_actions=[],
    last_login_at="2026-10-18T00:00:00Z",
)


@dataclass
class RecordingProducer:
    notifications: list[SystemNotification] = field(default_factory=list)

    def enqueue(self, notification: SystemNotification) -> bool:
        self.notifications.append(notification)
        return True


class SystemNotificationProducerTests(unittest.TestCase):
    def test_uses_the_current_account_profile_for_a_direct_notice(self) -> None:
        producer = RecordingProducer()
        context = SimpleNamespace(profile=PROFILE, correlation_id="correlation-1")

        with patch(
            "app.notification_producers.get_current_account_context",
            return_value=context,
        ):
            created = emit_user_system_notification(
                platform_account_id=ACCOUNT_ID,
                recipient_user_id=PROFILE.user_id,
                category="security",
                notification_type="kill_switch.activated",
                dedupe_key="kill-switch:1",
                title="Emergency stop activated",
                body="Broker incident",
                producer=producer,
            )

        self.assertTrue(created)
        self.assertEqual(producer.notifications[0].recipient, PROFILE)
        self.assertEqual(producer.notifications[0].correlation_id, "correlation-1")

    def test_persists_a_system_list_notice_and_pending_delivery(self) -> None:
        cursor = _Cursor(
            [
                {"id": "list-1"},
                {"id": "contact-1", "email_hash": "email-hash"},
                {"id": "notification-1"},
            ]
        )
        producer = PostgresSystemNotificationProducer(
            "postgresql://unused",
            pool=_Pool(_Connection(cursor)),
        )

        created = producer.enqueue(
            SystemNotification(
                platform_account_id=ACCOUNT_ID,
                recipient_user_id=PROFILE.user_id,
                category="trading_activity",
                notification_type="paper_order.filled",
                dedupe_key="paper-order:order-1:filled",
                title="Paper order Filled: BUY NVDA",
                body="Your paper order is filled.",
                recipient=PROFILE,
            )
        )

        self.assertTrue(created)
        queries = [query.lower() for query, _params in cursor.executed]
        self.assertIn("from subscription_lists", queries[0])
        self.assertIn("insert into contacts", queries[1])
        self.assertIn("insert into notifications", queries[2])
        self.assertIn("insert into notification_deliveries", queries[3])
        data = cursor.executed[2][1][6].obj
        self.assertEqual(data["recipient_user_id"], PROFILE.user_id)
        self.assertEqual(data["title"], "Paper order Filled: BUY NVDA")

    def test_duplicate_notice_does_not_create_another_delivery(self) -> None:
        cursor = _Cursor(
            [
                {"id": "list-1"},
                {"id": "contact-1", "email_hash": "email-hash"},
                None,
            ]
        )
        producer = PostgresSystemNotificationProducer(
            "postgresql://unused",
            pool=_Pool(_Connection(cursor)),
        )

        created = producer.enqueue(
            SystemNotification(
                platform_account_id=ACCOUNT_ID,
                recipient_user_id=PROFILE.user_id,
                category="strategy_alerts",
                notification_type="trade_call.ready",
                dedupe_key="trade-call:run-1:ready",
                title="Trade call ready: NVDA",
                body="Your NVDA trade call is BUY_CALL.",
                recipient=PROFILE,
            )
        )

        self.assertFalse(created)
        self.assertEqual(len(cursor.executed), 3)

    def test_paper_order_producer_uses_the_trading_activity_list(self) -> None:
        producer = RecordingProducer()
        order = SimpleNamespace(
            status="filled",
            platform_account_id=ACCOUNT_ID,
            paper_order_id="paper-order-1",
            side="buy",
            symbol="NVDA",
            approval=SimpleNamespace(approver_user_id=PROFILE.user_id),
        )

        _emit_paper_order_status_notification(order, producer=producer)

        self.assertEqual(producer.notifications[0].category, "trading_activity")
        self.assertEqual(
            producer.notifications[0].notification_type,
            "paper_order.filled",
        )

    def test_kill_switch_producer_uses_security_category(self) -> None:
        producer = RecordingProducer()

        with (
            patch("app.execution_controls.set_platform_account_kill_switch"),
            patch("app.execution_controls.record_audit_event"),
            patch(
                "app.execution_controls.get_execution_controls",
                return_value=SimpleNamespace(),
            ),
        ):
            update_emergency_stop(
                ACCOUNT_ID,
                EmergencyStopRequest(
                    armed=True,
                    reason="Broker incident",
                    confirmed=True,
                ),
                actor_user_id=PROFILE.user_id,
                notification_producer=producer,
            )

        self.assertEqual(producer.notifications[0].category, "security")
        self.assertEqual(
            producer.notifications[0].notification_type,
            "kill_switch.activated",
        )

    def test_broker_validation_failure_uses_security_category(self) -> None:
        producer = RecordingProducer()
        validation = SimpleNamespace(
            outcome="failed",
            platform_account_id=ACCOUNT_ID,
            id="validation-1",
            provider="alpaca",
            environment="paper",
        )

        _emit_broker_validation_failure(
            validation,
            profile=PROFILE,
            notification_producer=producer,
        )

        self.assertEqual(producer.notifications[0].category, "security")
        self.assertEqual(
            producer.notifications[0].notification_type,
            "broker_credential.validation_failed",
        )

    def test_trade_call_producer_uses_strategy_alerts_list(self) -> None:
        producer = RecordingProducer()
        response = SimpleNamespace(
            platform_account_id=ACCOUNT_ID,
            run_id="run-1",
            ticker="NVDA",
            final_call="BUY_CALL",
        )
        context = SimpleNamespace(actor=SimpleNamespace(user_id=PROFILE.user_id))

        _emit_trade_call_ready_notification(
            response,
            account_context=context,
            producer=producer,
        )

        self.assertEqual(producer.notifications[0].category, "strategy_alerts")
        self.assertEqual(
            producer.notifications[0].notification_type,
            "trade_call.ready",
        )


class _Cursor:
    def __init__(self, rows: list[dict[str, object] | None]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, object]] = []

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.executed.append((query, params))

    def fetchone(self) -> dict[str, object] | None:
        return self.rows.pop(0)


class _Connection:
    def __init__(self, cursor: _Cursor) -> None:
        self.cursor_instance = cursor

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self, **_kwargs: object) -> _Cursor:
        return self.cursor_instance


class _Pool:
    def __init__(self, connection: _Connection) -> None:
        self.connection_instance = connection

    def connection(self) -> _Connection:
        return self.connection_instance
