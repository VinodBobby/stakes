import unittest
from datetime import UTC, datetime

from app.decisions import build_single_stock_decision
from app.main import app
from app.order_previews import build_paper_order_preview
from app.portfolio import PortfolioPosition, build_portfolio_snapshot
from app.strategies import sample_strategy_versions
from fastapi.testclient import TestClient


class OrderPreviewTests(unittest.TestCase):
    def test_builds_approved_paper_order_preview_when_gates_pass(self) -> None:
        platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        strategy = sample_strategy_versions(platform_account_id)[0].model_copy(
            update={
                "target_stock_allocation_pct": 30,
                "target_cash_allocation_pct": 70,
                "max_stock_allocation_pct": 30,
            }
        )
        portfolio = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=200000,
            cash_balance=150000,
            positions=[PortfolioPosition("SPY", 100, 50000)],
            as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
        )
        decision = build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
        )

        preview = build_paper_order_preview(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            strategy=strategy,
            decision=decision,
            portfolio=portfolio,
        )

        self.assertEqual(preview.status, "approved")
        self.assertEqual(preview.side, "buy")
        self.assertEqual(preview.estimated_notional, 60000)
        self.assertEqual(preview.estimated_cash_impact, 60000)
        self.assertEqual(preview.projected_cash_balance, 90000)
        self.assertEqual(preview.projected_allocation.projected_allocation_pct, 30)
        self.assertEqual(preview.rejection_reasons, [])
        self.assertFalse(preview.submitted)
        self.assertTrue(all(gate.status == "passed" for gate in preview.gates))

    def test_endpoint_rejects_preview_when_cash_buffer_would_be_breached(
        self,
    ) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-cash/order-preview"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "rejected")
        self.assertEqual(body["side"], "buy")
        self.assertIn("INSUFFICIENT_CASH_AFTER_BUFFER", body["rejection_reasons"])
        self.assertFalse(body["submitted"])

    def test_endpoint_rejects_preview_when_kill_switch_is_armed(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/7e15af42-8e5c-471f-bb25-8ef38cdd6887/strategies/strat-aapl-cash/order-preview"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "rejected")
        self.assertIn("KILL_SWITCH_ACTIVE", body["rejection_reasons"])
        account_gate = next(gate for gate in body["gates"] if gate["gate"] == "account")
        self.assertEqual(account_gate["status"], "blocked")
        self.assertIn("KILL_SWITCH_ACTIVE", account_gate["reason_codes"])

    def test_blocks_preview_when_portfolio_is_stale(self) -> None:
        platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        strategy = sample_strategy_versions(platform_account_id)[0]
        portfolio = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=200000,
            cash_balance=150000,
            positions=[PortfolioPosition("SPY", 100, 50000, data_status="stale")],
            as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
        )
        decision = build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
        )

        preview = build_paper_order_preview(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            strategy=strategy,
            decision=decision,
            portfolio=portfolio,
        )

        self.assertEqual(preview.status, "rejected")
        self.assertIn("PORTFOLIO_STATE_NOT_ELIGIBLE", preview.rejection_reasons)
        self.assertIn("DECISION_ORDER_INTENT_NOT_ALLOWED", preview.rejection_reasons)
