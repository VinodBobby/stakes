"""Generated IDs and keys fit the columns they are stored in.

Column widths are read by replaying every Alembic ``upgrade()`` against a
recording stand-in for ``alembic.op``, so a later migration that changes a
width is picked up without editing this test.
"""

import importlib.util
import json
import sys
import types
import unittest
from datetime import date
from functools import cache
from pathlib import Path
from unittest import mock

import sqlalchemy as sa
from app.holdings_review import build_holdings_review_job
from app.jobs import parse_worker_job
from app.market_scan import build_market_scan_job
from app.plan_notifications import (
    SYSTEM_REQUESTER,
    FanoutPublisher,
    reposition_notification,
)
from app.post_ingestion_scheduler import build_plan_outcomes_job
from app.pre_open_check import (
    OpenPlan,
    PlanTransition,
    build_pre_open_check_job,
    pre_open_request_key,
)
from stakes_market_signals import setups
from stakes_market_signals.setups import (
    PRE_OPEN_BELOW_INVALIDATION,
    PRE_OPEN_ENTERED_ENTRY_ZONE,
    PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE,
    PRE_OPEN_PLAN_EXPIRED,
    PRE_OPEN_REASON_CODES,
)
from tests.test_pre_open_check import FakeRedis

PLAN_REASON_CODES = (
    setups.CLOSE_BELOW_INVALIDATION,
    setups.EARNINGS_WITHIN_PLAN_WINDOW,
    setups.EVENT_CHECK_NOT_CONFIGURED,
    setups.EXTENDED_FROM_SMA20,
    setups.GAPPED_ABOVE_ENTRY_ZONE,
    setups.INDICATOR_HISTORY_INSUFFICIENT,
    setups.INVALIDATION_NOT_BELOW_ENTRY,
    setups.PAPER_PREVIEW_CREATED,
    setups.PLAN_CREATED,
    setups.PLAN_EXPIRED,
    setups.PRE_OPEN_BELOW_INVALIDATION,
    setups.PRE_OPEN_ENTERED_ENTRY_ZONE,
    setups.PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE,
    setups.PRE_OPEN_PLAN_EXPIRED,
    setups.PRICE_ABOVE_ENTRY_ZONE,
    setups.PRICE_BELOW_ENTRY_ZONE,
    setups.PRICE_ENTERED_ENTRY_ZONE,
    setups.REGIME_RISK_OFF,
    setups.REWARD_RISK_BELOW_MINIMUM,
    setups.TARGETS_R_MULTIPLE_ONLY,
    setups.TRADE_PLAN_TRANSITION_INVALID,
)
NON_REASON_STRING_CONSTANTS = frozenset(
    {"EARNINGS_CALENDAR_INPUT", "REGIME_NOT_CONFIGURED", "SIZE_HINT_METHOD"}
)
LONGEST_REASON_CODE = max(PLAN_REASON_CODES, key=len)

MIGRATIONS = Path(__file__).resolve().parents[2] / "api" / "migrations" / "versions"
SESSION = date(2026, 12, 31)


class _RecordingOp:
    def __init__(self) -> None:
        self.tables: dict[str, dict[str, sa.types.TypeEngine]] = {}

    def create_table(self, name, *items, **_kwargs) -> None:
        self.tables[name] = {
            item.name: item.type for item in items if isinstance(item, sa.Column)
        }

    def add_column(self, table, column, **_kwargs) -> None:
        self.tables.setdefault(table, {})[column.name] = column.type

    def alter_column(self, table, column, **kwargs) -> None:
        if kwargs.get("type_") is not None:
            self.tables[table][column] = kwargs["type_"]
        if kwargs.get("new_column_name"):
            self.tables[table][kwargs["new_column_name"]] = self.tables[table].pop(
                column
            )

    def drop_column(self, table, column, **_kwargs) -> None:
        self.tables.get(table, {}).pop(column, None)

    def drop_table(self, name, **_kwargs) -> None:
        self.tables.pop(name, None)

    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


@cache
def schema() -> dict[str, dict[str, sa.types.TypeEngine]]:
    op = _RecordingOp()
    alembic = types.ModuleType("alembic")
    alembic.op = op  # type: ignore[attr-defined]
    with mock.patch.dict(sys.modules, {"alembic": alembic}):
        for path in sorted(MIGRATIONS.glob("*.py")):
            spec = importlib.util.spec_from_file_location(
                f"stakes_migration_{path.stem}", path
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.upgrade()
    return op.tables


def width(table: str, column: str) -> int:
    length = getattr(schema()[table][column], "length", None)
    if length is None:
        raise AssertionError(f"{table}.{column} is not a bounded string column")
    return length


ACCOUNT = "a" * width("trade_plans", "platform_account_id")
CONNECTED = "c" * width("reposition_proposals", "connected_financial_account_id")
PLAN_ID = "p" * width("trade_plans", "id")
PROPOSAL_ID = "r" * width("reposition_proposals", "id")
REVIEW_ID = "h" * width("reposition_proposals", "review_id")
SYMBOL = "S" * width("trade_plans", "symbol")
SETUP = "pullback_trend"
CONTACT_ID = "k" * width("contacts", "id")


def longest_plan(state: str = "WAITING") -> OpenPlan:
    return OpenPlan(
        id=PLAN_ID,
        platform_account_id=ACCOUNT,
        symbol=SYMBOL,
        setup_type=SETUP,
        state=state,
        entry_low=100.0,
        entry_high=102.0,
        invalidation_price=96.0,
        valid_until="2026-12-31",
    )


def longest_transitions() -> list[PlanTransition]:
    return [
        PlanTransition(
            plan=longest_plan(from_state),
            to_state=to_state,
            reason_code=reason,
            observed_price=123456789.123456,
            observed_at="2026-12-31T13:59:59.999999Z",
            session_date=SESSION.isoformat(),
        )
        for from_state, to_state, reason in (
            ("WAITING", "ARMED", PRE_OPEN_ENTERED_ENTRY_ZONE),
            ("ARMED", "GAPPED_ABANDON", PRE_OPEN_GAPPED_ABOVE_ENTRY_ZONE),
            ("WAITING", "INVALIDATED", PRE_OPEN_BELOW_INVALIDATION),
            ("ARMED", "EXPIRED", PRE_OPEN_PLAN_EXPIRED),
        )
    ]


class DailyWorkflowColumnLengthTests(unittest.TestCase):
    def assertFits(self, value: str | None, table: str, column: str) -> None:
        self.assertIsNotNone(value)
        self.assertLessEqual(
            len(value),
            width(table, column),
            f"{table}.{column} overflows: {len(value)} chars ({value!r})",
        )

    def assertJobFits(self, job: dict) -> None:
        envelope = parse_worker_job(json.dumps(job))
        self.assertFits(envelope.job_id, "worker_jobs", "id")
        self.assertFits(
            envelope.platform_account_id, "worker_jobs", "platform_account_id"
        )
        self.assertFits(
            envelope.requested_by_user_id, "worker_jobs", "supabase_user_id"
        )
        self.assertFits(envelope.queue_name, "worker_jobs", "queue_name")
        self.assertFits(envelope.job_name, "worker_jobs", "job_type")
        self.assertFits(envelope.idempotency_key, "worker_jobs", "request_key")

    def test_inputs_use_the_real_column_maximums(self) -> None:
        self.assertEqual(len(ACCOUNT), 64)
        self.assertEqual(len(CONNECTED), 160)
        self.assertEqual(len(PLAN_ID), 128)

    def test_trade_plan_event_and_audit_ids_fit(self) -> None:
        for transition in longest_transitions():
            with self.subTest(to_state=transition.to_state):
                event = transition.event()
                self.assertFits(event["id"], "trade_plan_events", "id")
                self.assertFits(event["plan_id"], "trade_plan_events", "plan_id")
                self.assertFits(
                    event["reason_code"], "trade_plan_events", "reason_code"
                )
                self.assertFits(event["to_state"], "trade_plan_events", "to_state")
                audit = transition.audit()
                self.assertFits(audit["audit_event_id"], "audit_events", "id")
                self.assertFits(audit["object_id"], "audit_events", "resource_id")
                self.assertFits(audit["action"], "audit_events", "action")
                self.assertFits(audit["action"], "audit_events", "event_type")
                self.assertFits(audit["object_type"], "audit_events", "resource_type")

    def test_reason_code_list_matches_every_exported_string_constant(self) -> None:
        exported = {
            name
            for name, value in vars(setups).items()
            if name.isupper() and isinstance(value, str)
        }
        listed = {
            name for name in exported if getattr(setups, name) in PLAN_REASON_CODES
        }
        self.assertEqual(len(set(PLAN_REASON_CODES)), len(PLAN_REASON_CODES))
        self.assertEqual(listed, exported - NON_REASON_STRING_CONSTANTS)
        self.assertEqual(
            {getattr(setups, name) for name in listed}, set(PLAN_REASON_CODES)
        )

    def test_every_plan_reason_code_fits_the_event_column(self) -> None:
        self.assertTrue(PRE_OPEN_REASON_CODES <= set(PLAN_REASON_CODES))
        for code in PLAN_REASON_CODES:
            with self.subTest(code=code):
                self.assertFits(code, "trade_plan_events", "reason_code")
        transition = longest_transitions()[0]
        event = PlanTransition(
            plan=transition.plan,
            to_state=transition.to_state,
            reason_code=LONGEST_REASON_CODE,
            observed_price=transition.observed_price,
            observed_at=transition.observed_at,
            session_date=transition.session_date,
        ).event()
        self.assertEqual(event["reason_code"], LONGEST_REASON_CODE)
        self.assertFits(event["reason_code"], "trade_plan_events", "reason_code")
        self.assertFits(event["id"], "trade_plan_events", "id")

    def test_plan_notification_broadcast_fields_fit(self) -> None:
        correlation_id = pre_open_request_key(SESSION)
        for transition in longest_transitions():
            notification = transition.notification(correlation_id)
            if notification is None:
                continue
            with self.subTest(to_state=transition.to_state):
                self.assertFits(
                    notification.broadcast_id, "notification_broadcasts", "id"
                )
                self.assertFits(
                    notification.idempotency_key,
                    "notification_broadcasts",
                    "idempotency_key",
                )
                self.assertFits(
                    notification.notification_type,
                    "notification_broadcasts",
                    "notification_type",
                )
                self.assertFits(
                    notification.correlation_id,
                    "notification_broadcasts",
                    "correlation_id",
                )
                self.assertFits(
                    f"{notification.broadcast_id}:{CONTACT_ID}",
                    "notifications",
                    "dedupe_key",
                )
        self.assertFits(
            SYSTEM_REQUESTER, "notification_broadcasts", "requested_by_user_id"
        )

    def test_reposition_notification_fields_fit(self) -> None:
        for state in ("EXIT", "TRIM"):
            with self.subTest(state=state):
                notification = reposition_notification(
                    {
                        "id": PROPOSAL_ID,
                        "platform_account_id": ACCOUNT,
                        "symbol": SYMBOL,
                        "state": state,
                    },
                    correlation_id=REVIEW_ID,
                )
                self.assertFits(
                    notification.broadcast_id, "notification_broadcasts", "id"
                )
                self.assertFits(
                    notification.idempotency_key,
                    "notification_broadcasts",
                    "idempotency_key",
                )
                self.assertFits(
                    notification.correlation_id,
                    "notification_broadcasts",
                    "correlation_id",
                )

    def test_scheduled_jobs_fit_worker_jobs(self) -> None:
        jobs = {
            "pre_open_check": build_pre_open_check_job(
                platform_account_id=ACCOUNT, session_date=SESSION
            ),
            "holdings_review": build_holdings_review_job(
                platform_account_id=ACCOUNT,
                connected_financial_account_id=CONNECTED,
                requested_by_user_id="system",
                trace_id=f"holdings-review-{SESSION}",
                session_date=SESSION,
            ),
            "plan_outcomes": build_plan_outcomes_job(
                platform_account_id=ACCOUNT, session_date=SESSION.isoformat()
            ),
            "market_scan": build_market_scan_job(
                platform_account_id=ACCOUNT,
                session_date=SESSION.isoformat(),
                universe_id="platform_default",
            ),
        }
        for name, job in jobs.items():
            with self.subTest(job=name):
                self.assertJobFits(job)

    def test_fanout_job_fits_worker_jobs(self) -> None:
        redis = FakeRedis()
        notification = longest_transitions()[0].notification(
            pre_open_request_key(SESSION)
        )
        FanoutPublisher(redis).publish(
            ACCOUNT, notification.broadcast_id, notification.correlation_id
        )
        job = json.loads(redis.items[0][1]["payload"])
        self.assertJobFits(job)


if __name__ == "__main__":
    unittest.main()
