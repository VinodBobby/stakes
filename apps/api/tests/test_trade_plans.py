import unittest
from contextlib import ExitStack
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.audit_events import MemoryAuditEventStore, list_audit_events
from app.schemas import CreateTradeCallRequest, RiskPolicyResponse
from app.trade_calls import (
    MemoryTradeCallStore,
    TradeCallMarketSources,
    create_trade_call,
    create_trade_call_paper_preview,
    resolve_trade_call_account_inputs,
)
from app.trade_plans import (
    MemoryTradePlanStore,
    PostgresTradePlanStore,
    record_trade_plan,
    transition_trade_plan,
)
from fastapi import HTTPException
from stakes_market_signals.setup_fixtures import breakout_base_bars, reclaim_bars
from tests.test_trade_calls import (
    PLATFORM_ACCOUNT_ID,
    _live_account_patches,
    _live_market,
    breakdown_bars,
    sessions,
)


def _policy(**overrides: object) -> RiskPolicyResponse:
    values: dict[str, object] = {
        "platform_account_id": PLATFORM_ACCOUNT_ID,
        "no_margin": True,
        "no_shorting": True,
        "no_options": True,
        "paper_only": True,
        "cash_buffer_pct": 5,
        "max_single_position_pct": 10,
        "max_strategy_allocation_pct": 50,
        "data_freshness_tolerance_minutes": 15,
        "confidence_threshold": 40,
    }
    values.update(overrides)
    return RiskPolicyResponse(**values)  # type: ignore[arg-type]


class TradePlanCreationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False)
        )
        self.stack.enter_context(_live_account_patches(held={"SPY": 10.0}))
        self.addCleanup(self.stack.close)
        self.plans = MemoryTradePlanStore()
        self.audit = MemoryAuditEventStore()

    def create(self, symbol: str, market: TradeCallMarketSources):
        return create_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker=symbol),
            store=MemoryTradeCallStore(),
            audit_store=self.audit,
            market=market,
            plan_store=self.plans,
        )

    def test_buy_call_persists_plan_with_initial_state_and_event(self) -> None:
        response = self.create(
            "NVDA", _live_market({"NVDA": breakout_base_bars(sessions(260))})
        )

        self.assertEqual(response.final_call, "BUY_CALL")
        plan = self.plans.get(PLATFORM_ACCOUNT_ID, response.plan_id)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.decision_run_id, response.run_id)
        self.assertIsNone(plan.scan_run_id)
        self.assertEqual(plan.setup_type, "breakout_base")
        self.assertIn(plan.state, {"WAITING", "ARMED"})
        self.assertEqual(plan.entry_high, response.entry_zone.high)
        self.assertEqual(plan.invalidation_price, response.invalidation.price)
        self.assertEqual(plan.event_check, "NOT_CONFIGURED")
        self.assertEqual(plan.valid_until, response.valid_until)
        events = self.plans.events(PLATFORM_ACCOUNT_ID, plan.id)
        self.assertEqual(len(events), 1)
        self.assertIsNone(events[0].from_state)
        self.assertEqual(events[0].to_state, plan.state)
        self.assertEqual(events[0].reason_code, "PLAN_CREATED")
        audits = list_audit_events(
            PLATFORM_ACCOUNT_ID, action="trade_plan.created", store=self.audit
        )
        self.assertEqual([audit.object_id for audit in audits], [plan.id])
        self.assertIn("SETUP_BREAKOUT_BASE", audits[0].reason_codes)

    def test_retried_writes_are_idempotent_and_each_run_gets_its_plan(self) -> None:
        market = _live_market({"NVDA": breakout_base_bars(sessions(260))})

        first = self.create("NVDA", market)
        record_trade_plan(first, store=self.plans, audit_store=self.audit)
        second = self.create("NVDA", market)

        self.assertNotEqual(first.plan_id, second.plan_id)
        self.assertEqual(set(self.plans.plans), {first.plan_id, second.plan_id})
        self.assertEqual(len(self.plans.plan_events), 2)
        audits = list_audit_events(
            PLATFORM_ACCOUNT_ID, action="trade_plan.created", store=self.audit
        )
        self.assertEqual(len(audits), 2)

    def test_non_buy_calls_create_no_plan(self) -> None:
        market = _live_market(
            {
                "SPY": breakdown_bars(),
                "AAA": reclaim_bars(sessions(60), reclaimed=False),
            }
        )

        sell = self.create("SPY", market)
        no_trade = self.create("AAA", market)

        self.assertEqual(sell.final_call, "SELL_CALL")
        self.assertEqual(no_trade.final_call, "NO_TRADE")
        self.assertIsNone(sell.plan_id)
        self.assertIsNone(no_trade.plan_id)
        self.assertEqual(self.plans.plans, {})

    def test_extended_setup_is_no_trade_without_plan(self) -> None:
        bars = breakout_base_bars(sessions(260), breakout_close_atr=4)

        response = self.create("NVDA", _live_market({"NVDA": bars}))

        self.assertEqual(response.final_call, "NO_TRADE")
        self.assertIn("EXTENDED_FROM_SMA20", response.verification.blocked_reason_codes)
        self.assertEqual(self.plans.plans, {})


class TradePlanTransitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = ExitStack()
        self.stack.enter_context(
            patch("app.trade_calls.is_demo_mode_enabled", return_value=False)
        )
        self.stack.enter_context(_live_account_patches())
        self.addCleanup(self.stack.close)
        self.plans = MemoryTradePlanStore()
        self.audit = MemoryAuditEventStore()
        self.calls = MemoryTradeCallStore()
        self.response = create_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA"),
            store=self.calls,
            audit_store=self.audit,
            market=_live_market({"NVDA": breakout_base_bars(sessions(260))}),
            plan_store=self.plans,
        )

    def test_valid_transition_appends_event_and_audit(self) -> None:
        plan = transition_trade_plan(
            PLATFORM_ACCOUNT_ID,
            self.response.plan_id,
            to_state="INVALIDATED",
            reason_code="CLOSE_BELOW_INVALIDATION",
            observed_price=140.0,
            observed_at="2026-11-11T21:00:00Z",
            store=self.plans,
            audit_store=self.audit,
        )

        self.assertEqual(plan.state, "INVALIDATED")
        events = self.plans.events(PLATFORM_ACCOUNT_ID, plan.id)
        self.assertEqual([event.to_state for event in events][-1], "INVALIDATED")
        self.assertEqual(len(events), 2)
        audits = list_audit_events(
            PLATFORM_ACCOUNT_ID, action="trade_plan.state_changed", store=self.audit
        )
        self.assertEqual(len(audits), 1)
        self.assertIn("CLOSE_BELOW_INVALIDATION", audits[0].reason_codes)

    def test_terminal_plans_reject_further_transitions(self) -> None:
        for to_state in ("EXPIRED", "ARMED"):
            with self.subTest(to_state=to_state):
                if to_state == "EXPIRED":
                    transition_trade_plan(
                        PLATFORM_ACCOUNT_ID,
                        self.response.plan_id,
                        to_state=to_state,
                        reason_code="PLAN_EXPIRED",
                        observed_price=None,
                        observed_at="2026-11-24T21:00:00Z",
                        store=self.plans,
                        audit_store=self.audit,
                    )
                    continue
                with self.assertRaises(HTTPException) as context:
                    transition_trade_plan(
                        PLATFORM_ACCOUNT_ID,
                        self.response.plan_id,
                        to_state=to_state,
                        reason_code="PRICE_ENTERED_ENTRY_ZONE",
                        observed_price=150.0,
                        observed_at="2026-11-25T21:00:00Z",
                        store=self.plans,
                        audit_store=self.audit,
                    )
                self.assertEqual(context.exception.status_code, 409)
                self.assertEqual(
                    context.exception.detail, "TRADE_PLAN_TRANSITION_INVALID"
                )

    def test_unknown_plan_is_not_found(self) -> None:
        with self.assertRaises(HTTPException) as context:
            transition_trade_plan(
                "other-account",
                self.response.plan_id,
                to_state="EXPIRED",
                reason_code="PLAN_EXPIRED",
                observed_price=None,
                observed_at="2026-11-24T21:00:00Z",
                store=self.plans,
                audit_store=self.audit,
            )
        self.assertEqual(context.exception.status_code, 404)

    def test_successful_paper_preview_converts_the_plan_once(self) -> None:
        preview = SimpleNamespace(
            preview_id="prev-1",
            status="approved",
            rejection_reasons=[],
            policy_evidence_fingerprint=None,
            policy_version=None,
            policy_evaluated_inputs=None,
            policy_audit_evidence=None,
            created_at="2026-11-10T14:05:00Z",
        )
        with (
            patch("app.trade_calls.ensure_current_strategy_can_execute"),
            patch(
                "app.trade_calls.strategy_for_execution",
                return_value=SimpleNamespace(strategy_type="single_stock_vs_cash"),
            ),
            patch(
                "app.trade_calls.get_current_portfolio",
                return_value=SimpleNamespace(connected_financial_account_id="cfa"),
            ),
            patch("app.trade_calls.build_single_stock_decision", MagicMock()),
            patch("app.trade_calls.build_paper_order_preview", return_value=preview),
        ):
            for _attempt in range(2):
                create_trade_call_paper_preview(
                    PLATFORM_ACCOUNT_ID,
                    self.response.run_id,
                    store=self.calls,
                    audit_store=self.audit,
                    plan_store=self.plans,
                )

        plan = self.plans.get(PLATFORM_ACCOUNT_ID, self.response.plan_id)
        self.assertEqual(plan.state, "CONVERTED")
        events = self.plans.events(PLATFORM_ACCOUNT_ID, plan.id)
        self.assertEqual(
            [(event.to_state, event.reason_code) for event in events][-1],
            ("CONVERTED", "PAPER_PREVIEW_CREATED"),
        )
        self.assertEqual(len(events), 2)

    def test_rejected_paper_preview_leaves_the_plan_open(self) -> None:
        preview = SimpleNamespace(
            preview_id="prev-2",
            status="rejected",
            rejection_reasons=["CASH_BUFFER_BREACH"],
            policy_evidence_fingerprint=None,
            policy_version=None,
            policy_evaluated_inputs=None,
            policy_audit_evidence=None,
            created_at="2026-11-10T14:05:00Z",
        )
        with (
            patch("app.trade_calls.ensure_current_strategy_can_execute"),
            patch(
                "app.trade_calls.strategy_for_execution",
                return_value=SimpleNamespace(strategy_type="single_stock_vs_cash"),
            ),
            patch(
                "app.trade_calls.get_current_portfolio",
                return_value=SimpleNamespace(connected_financial_account_id="cfa"),
            ),
            patch("app.trade_calls.build_single_stock_decision", MagicMock()),
            patch("app.trade_calls.build_paper_order_preview", return_value=preview),
        ):
            create_trade_call_paper_preview(
                PLATFORM_ACCOUNT_ID,
                self.response.run_id,
                store=self.calls,
                audit_store=self.audit,
                plan_store=self.plans,
            )

        plan = self.plans.get(PLATFORM_ACCOUNT_ID, self.response.plan_id)
        self.assertIn(plan.state, {"WAITING", "ARMED"})


class AccountSizingInputTests(unittest.TestCase):
    def test_portfolio_and_policy_feed_size_caps(self) -> None:
        portfolio = SimpleNamespace(
            as_of="2026-11-10T13:55:00Z",
            total_equity=100_000.0,
            cash_balance=40_000.0,
            holdings=[
                SimpleNamespace(
                    holding_type="stock",
                    symbol="NVDA",
                    quantity=20.0,
                    market_value=3_000.0,
                )
            ],
        )
        asset = SimpleNamespace(
            validated_at="2026-11-10T13:59:00Z",
            request_metadata=SimpleNamespace(request_id="asset-req"),
        )
        with (
            patch("app.trade_calls.validate_asset", return_value=asset),
            patch(
                "app.trade_calls.get_risk_policy",
                return_value=_policy(max_strategy_allocation_pct=8),
            ),
            patch("app.trade_calls.get_current_portfolio", return_value=portfolio),
        ):
            inputs = resolve_trade_call_account_inputs(PLATFORM_ACCOUNT_ID, "NVDA")

        self.assertEqual(inputs.position_quantity, 20.0)
        self.assertEqual(inputs.equity, 100_000.0)
        self.assertEqual(inputs.cash_balance, 40_000.0)
        self.assertEqual(inputs.position_market_value, 3_000.0)
        self.assertEqual(inputs.cash_buffer_pct, 5.0)
        self.assertEqual(inputs.strategy_allocation_limit_pct, 8.0)
        self.assertEqual(inputs.strategy_remaining_budget_value, 5_000.0)

    def test_unreadable_portfolio_leaves_equity_unknown(self) -> None:
        asset = SimpleNamespace(
            validated_at="2026-11-10T13:59:00Z",
            request_metadata=SimpleNamespace(request_id="asset-req"),
        )
        with (
            patch("app.trade_calls.validate_asset", return_value=asset),
            patch("app.trade_calls.get_risk_policy", return_value=_policy()),
            patch(
                "app.trade_calls.get_current_portfolio",
                side_effect=HTTPException(status_code=404, detail="NOT_FOUND"),
            ),
        ):
            inputs = resolve_trade_call_account_inputs(PLATFORM_ACCOUNT_ID, "NVDA")

        self.assertIsNone(inputs.equity)
        self.assertIsNone(inputs.strategy_remaining_budget_value)


class PostgresTradePlanStoreTests(unittest.TestCase):
    def test_create_writes_plan_then_event_and_skips_duplicates(self) -> None:
        cursor = _RecordingCursor(returning=[("plan",), None])
        connection = _RecordingConnection(cursor)
        store = PostgresTradePlanStore("postgresql://db/stakes")
        plan_response = _plan_response()

        with patch("app.trade_plans.psycopg.connect", return_value=connection):
            created = record_trade_plan(
                plan_response, store=store, audit_store=MemoryAuditEventStore()
            )
            duplicate = record_trade_plan(
                plan_response, store=store, audit_store=MemoryAuditEventStore()
            )

        self.assertIsNotNone(created)
        self.assertIsNotNone(duplicate)
        statements = [" ".join(query.split()) for query, _ in cursor.executed]
        self.assertTrue(statements[0].startswith("insert into trade_plans"))
        self.assertIn("on conflict (id) do nothing returning id", statements[0])
        self.assertTrue(statements[1].startswith("insert into trade_plan_events"))
        self.assertTrue(statements[2].startswith("insert into trade_plans"))
        self.assertEqual(len(statements), 3)
        params = cursor.executed[0][1]
        self.assertEqual(params["valid_until"], date.fromisoformat(created.valid_until))
        self.assertEqual(params["trigger"].obj["met"], True)

    def test_transition_is_compare_and_set_on_state(self) -> None:
        cursor = _RecordingCursor(returning=[None])
        store = PostgresTradePlanStore("postgresql://db/stakes")
        plans = MemoryTradePlanStore()
        plan = record_trade_plan(
            _plan_response(), store=plans, audit_store=MemoryAuditEventStore()
        )

        with patch(
            "app.trade_plans.psycopg.connect",
            return_value=_RecordingConnection(cursor),
        ):
            moved = store.transition(
                plan.model_copy(update={"state": "EXPIRED"}),
                plans.events(PLATFORM_ACCOUNT_ID, plan.id)[0].model_copy(
                    update={"from_state": plan.state, "to_state": "EXPIRED"}
                ),
            )

        self.assertFalse(moved)
        query, params = cursor.executed[0]
        self.assertIn("and state = %s", query)
        self.assertEqual(params[-1], plan.state)
        self.assertEqual(len(cursor.executed), 1)


def _plan_response():
    with (
        patch("app.trade_calls.is_demo_mode_enabled", return_value=False),
        _live_account_patches(),
    ):
        return create_trade_call(
            PLATFORM_ACCOUNT_ID,
            CreateTradeCallRequest(ticker="NVDA"),
            store=MemoryTradeCallStore(),
            audit_store=MemoryAuditEventStore(),
            market=_live_market({"NVDA": breakout_base_bars(sessions(260))}),
            plan_store=MemoryTradePlanStore(),
        )


class _RecordingCursor:
    def __init__(self, returning: list[object]) -> None:
        self.returning = list(returning)
        self.executed: list[tuple[str, object]] = []
        self._last: object = None

    def __enter__(self) -> "_RecordingCursor":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, query: str, params: object = None) -> None:
        self.executed.append((query, params))
        if "returning id" in query:
            self._last = self.returning.pop(0) if self.returning else None

    def fetchone(self) -> object:
        return self._last


class _RecordingConnection:
    def __init__(self, cursor: _RecordingCursor) -> None:
        self._cursor = cursor

    def __enter__(self) -> "_RecordingConnection":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def cursor(self, **_kwargs: object) -> _RecordingCursor:
        return self._cursor


if __name__ == "__main__":
    unittest.main()
