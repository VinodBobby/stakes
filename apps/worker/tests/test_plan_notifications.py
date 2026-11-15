import unittest
from datetime import UTC, datetime

from app.holdings_review import HoldingsReviewHandler, MemoryHoldingsReviewRepository
from app.jobs import parse_worker_job
from app.plan_notifications import (
    FanoutPublisher,
    MemoryPlanNotificationStore,
    notification_broadcast_id,
    notify_reposition_proposal,
    plan_transition_notification,
    reposition_notification,
)
from stakes_market_signals.setups import PLAN_STATES
from tests.test_holdings_review import (
    LOTS,
    _envelope,
    _fill,
    _inputs,
    _market,
    _snapshot,
)
from tests.test_pre_open_check import FakeRedis

REVIEW_NOW = datetime(2026, 11, 10, 22, tzinfo=UTC)
BANNED_COPY = ("guarantee", "certain", "will rise", "profit", "recommend you")


def proposal(state: str, *, status: str | None = None) -> dict:
    row = {
        "id": "rp-1",
        "platform_account_id": "acct-a",
        "symbol": "AAPL",
        "state": state,
    }
    if status is not None:
        row["status"] = status
    return row


class PlanNotificationTests(unittest.TestCase):
    def test_only_armed_gapped_and_invalidated_plans_notify(self) -> None:
        notifiable = {
            state
            for state in PLAN_STATES
            if plan_transition_notification(
                platform_account_id="acct-a",
                plan_id="tp-1",
                event_id="tpe-1",
                to_state=state,
                symbol="MSFT",
                setup_type="pullback_trend",
                correlation_id="pre-open:2026-11-10",
            )
            is not None
        }
        self.assertEqual(notifiable, {"ARMED", "GAPPED_ABANDON", "INVALIDATED"})

    def test_each_plan_event_has_its_own_idempotency_key(self) -> None:
        def key(event_id: str) -> str:
            return plan_transition_notification(
                platform_account_id="acct-a",
                plan_id="tp-1",
                event_id=event_id,
                to_state="ARMED",
                symbol="MSFT",
                setup_type="pullback_trend",
                correlation_id="pre-open:2026-11-10",
            ).idempotency_key

        self.assertEqual(key("tpe-1"), "trade-plan-event:tpe-1")
        self.assertNotEqual(key("tpe-1"), key("tpe-2"))

    def test_only_open_exit_and_trim_proposals_notify(self) -> None:
        for state in ("EXIT", "TRIM"):
            with self.subTest(state=state):
                notification = reposition_notification(
                    proposal(state), correlation_id="hr-1"
                )
                self.assertEqual(
                    notification.notification_type,
                    f"recommendations.reposition_{state.lower()}",
                )
                self.assertEqual(
                    notification.idempotency_key, f"reposition:rp-1:{state}"
                )
        for state in ("HOLD", "ADD", "RAISE_STOP"):
            with self.subTest(state=state):
                self.assertIsNone(
                    reposition_notification(proposal(state), correlation_id="hr-1")
                )
        for status in ("superseded", "converted"):
            with self.subTest(status=status):
                self.assertIsNone(
                    reposition_notification(
                        proposal("EXIT", status=status), correlation_id="hr-1"
                    )
                )

    def test_copy_requires_approval_and_avoids_advice_language(self) -> None:
        notifications = [
            plan_transition_notification(
                platform_account_id="acct-a",
                plan_id="tp-1",
                event_id="tpe-1",
                to_state=state,
                symbol="MSFT",
                setup_type="pullback_trend",
                correlation_id="c",
            )
            for state in ("ARMED", "GAPPED_ABANDON", "INVALIDATED")
        ] + [
            reposition_notification(proposal(state), correlation_id="c")
            for state in ("EXIT", "TRIM")
        ]
        for notification in notifications:
            with self.subTest(type=notification.notification_type):
                text = f"{notification.title} {notification.body}".lower()
                self.assertIn("without your explicit approval", text)
                self.assertIn("not advice", text)
                for phrase in BANNED_COPY:
                    self.assertNotIn(phrase, text)
                data = notification.template_data()
                self.assertEqual(data["title"], notification.title)
                self.assertEqual(data["body"], notification.body)

    def test_new_proposal_notifies_once_and_publishes_fanout(self) -> None:
        store = MemoryPlanNotificationStore()
        redis = FakeRedis()
        publisher = FanoutPublisher(redis)

        self.assertTrue(
            notify_reposition_proposal(
                store=store,
                publisher=publisher,
                proposal=proposal("EXIT"),
                correlation_id="hr-1",
            )
        )
        self.assertFalse(
            notify_reposition_proposal(
                store=store,
                publisher=publisher,
                proposal=proposal("EXIT"),
                correlation_id="hr-1",
            )
        )

        self.assertEqual(len(store.broadcasts), 1)
        self.assertEqual(len(redis.items), 1)
        job = parse_worker_job(redis.items[0][1]["payload"])
        self.assertEqual(job.job_name, "notification_fanout")
        self.assertEqual(job.platform_account_id, "acct-a")
        self.assertEqual(
            job.payload["broadcast_id"],
            notification_broadcast_id("acct-a", "reposition:rp-1:EXIT"),
        )

    def test_state_change_on_the_same_proposal_is_a_new_notification(self) -> None:
        store = MemoryPlanNotificationStore()
        publisher = FanoutPublisher(FakeRedis())
        for state in ("TRIM", "EXIT", "EXIT"):
            notify_reposition_proposal(
                store=store,
                publisher=publisher,
                proposal=proposal(state),
                correlation_id="hr-1",
            )
        self.assertEqual(
            sorted(row["notification_type"] for row in store.broadcasts.values()),
            ["recommendations.reposition_exit", "recommendations.reposition_trim"],
        )


class HoldingsReviewNotificationTests(unittest.TestCase):
    def handler(self, repository, *, now=REVIEW_NOW) -> HoldingsReviewHandler:
        self.store = MemoryPlanNotificationStore()
        self.redis = FakeRedis()
        return HoldingsReviewHandler(
            repository=repository,
            now=lambda: now,
            notification_store=self.store,
            notification_publisher=FanoutPublisher(self.redis),
        )

    def trim_repository(self) -> MemoryHoldingsReviewRepository:
        return MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(
                    market_value=20_000,
                    quantity=200,
                    evidence=[
                        _fill("f1", "buy", 100, 60, "2024-01-05"),
                        _fill("f2", "buy", 100, 80, "2026-03-02"),
                    ],
                ),
                market=_market(sma_20=99.0),
            )
        )

    def test_new_trim_notifies_once_across_reruns(self) -> None:
        repository = self.trim_repository()
        handler = self.handler(repository)

        first = handler(_envelope())
        second = handler(_envelope())

        self.assertEqual(first["states"], {"TRIM": 1})
        self.assertEqual(first["notifications_created"], 1)
        self.assertEqual(second["notifications_created"], 0)
        self.assertEqual(len(self.store.broadcasts), 1)
        self.assertEqual(len(self.redis.items), 1)
        row = next(iter(self.store.broadcasts.values()))
        self.assertEqual(row["notification_type"], "recommendations.reposition_trim")
        self.assertEqual(row["correlation_id"], first["review_id"])

    def test_new_exit_notifies(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(
                _snapshot(
                    market_value=9_000,
                    quantity=100,
                    evidence=LOTS,
                    evidence_status="partial",
                ),
                market=_market(close=90.0, relative_strength_percentile=20.0),
            )
        )
        result = self.handler(repository)(_envelope())
        self.assertEqual(result["states"], {"EXIT": 1})
        self.assertEqual(result["notifications_created"], 1)

    def test_hold_does_not_notify(self) -> None:
        repository = MemoryHoldingsReviewRepository(
            _inputs(_snapshot(market_value=10_000, quantity=100, evidence=LOTS))
        )
        result = self.handler(repository)(_envelope())
        self.assertEqual(result["states"], {"HOLD": 1})
        self.assertEqual(result["notifications_created"], 0)
        self.assertEqual(self.redis.items, [])

    def test_review_of_an_older_session_does_not_notify(self) -> None:
        repository = self.trim_repository()
        result = self.handler(repository, now=datetime(2026, 11, 12, 22, tzinfo=UTC))(
            _envelope(session_date="2026-11-10")
        )
        self.assertEqual(result["states"], {"TRIM": 1})
        self.assertNotIn("notifications_created", result)
        self.assertEqual(self.store.broadcasts, {})

    def test_notification_failure_does_not_fail_the_review(self) -> None:
        repository = self.trim_repository()
        handler = self.handler(repository)
        self.redis.fail_xadd = True

        with self.assertLogs("app.plan_notifications", level="ERROR"):
            result = handler(_envelope())

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["notifications_created"], 0)
        self.assertEqual(len(self.store.broadcasts), 1)
        self.redis.fail_xadd = False
        handler(_envelope())
        self.assertEqual(len(self.redis.items), 1)

    def test_handler_without_a_store_behaves_as_before(self) -> None:
        repository = self.trim_repository()
        result = HoldingsReviewHandler(repository=repository, now=lambda: REVIEW_NOW)(
            _envelope()
        )
        self.assertNotIn("notifications_created", result)


if __name__ == "__main__":
    unittest.main()
