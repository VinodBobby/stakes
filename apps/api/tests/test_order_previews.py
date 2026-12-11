import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from app.audit_events import list_audit_events
from app.decisions import build_single_stock_decision, demo_single_stock_signal
from app.main import app
from app.order_previews import build_paper_order_preview
from app.portfolio import PortfolioPosition, build_portfolio_snapshot
from app.schemas import RiskOverrideResponse
from app.strategies import sample_strategy_versions
from fastapi.testclient import TestClient


class OrderPreviewTests(unittest.TestCase):
    def test_rejects_preview_when_aggregate_allocation_exceeds_limit(self) -> None:
        platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        strategy = sample_strategy_versions(platform_account_id)[0].model_copy(
            update={
                "target_stock_allocation_pct": 9,
                "target_cash_allocation_pct": 91,
                "max_stock_allocation_pct": 20,
            }
        )
        selected_portfolio = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=100_000,
            cash_balance=92_000,
            positions=[PortfolioPosition("AAPL", 100, 8_000, 80)],
            broker_capabilities=["order_submit", "paper_trading"],
            as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
        )
        other_portfolio = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-etf-paper",
            provider_environment="paper",
            total_equity=100_000,
            cash_balance=85_000,
            positions=[PortfolioPosition("AAPL", 150, 15_000, 100)],
            broker_capabilities=["order_submit", "paper_trading"],
            as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
        )
        decision = build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=selected_portfolio,
            signal=demo_single_stock_signal(),
        )

        with patch(
            "app.order_previews.list_portfolio_snapshots",
            return_value=[selected_portfolio, other_portfolio],
        ):
            preview = build_paper_order_preview(
                platform_account_id=platform_account_id,
                connected_financial_account_id="cfa-paper-lab",
                strategy=strategy,
                decision=decision,
                portfolio=selected_portfolio,
            )

        self.assertEqual(preview.status, "rejected")
        self.assertIn(
            "STRATEGY_AGGREGATE_ALLOCATION_LIMIT_EXCEEDED",
            preview.rejection_reasons,
        )

    def test_active_allocation_override_does_not_bypass_confidence_gate(
        self,
    ) -> None:
        platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        strategy = sample_strategy_versions(platform_account_id)[0].model_copy(
            update={
                "target_stock_allocation_pct": 20,
                "target_cash_allocation_pct": 80,
                "max_stock_allocation_pct": 20,
            }
        )
        portfolio = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=100_000,
            cash_balance=85_000,
            positions=[PortfolioPosition("AAPL", 100, 15_000, 100)],
            broker_capabilities=["order_submit", "paper_trading"],
            as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
        )
        decision = build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
            signal=demo_single_stock_signal(),
        )
        override = RiskOverrideResponse(
            id="risk-override-preview",
            platform_account_id=platform_account_id,
            strategy_id=strategy.strategy_id,
            connected_financial_account_id=None,
            scope="allocation",
            actor_user_id="usr-admin",
            reason="Approved paper validation",
            expires_at="2099-01-01T00:00:00Z",
            created_at="2026-05-13T15:30:00Z",
            status="active",
        )

        with patch(
            "app.operations.active_risk_overrides",
            return_value=[override],
        ):
            preview = build_paper_order_preview(
                platform_account_id=platform_account_id,
                connected_financial_account_id="cfa-paper-lab",
                strategy=strategy,
                decision=decision,
                portfolio=portfolio,
            )

        risk_gate = next(gate for gate in preview.gates if gate.gate == "risk")
        self.assertEqual(risk_gate.status, "passed")
        self.assertEqual(risk_gate.reason_codes, ["RISK_OVERRIDE_ACTIVE"])
        self.assertNotIn("RISK_OVERRIDE_ACTIVE", preview.rejection_reasons)
        self.assertIn("INVESTMENT_CONFIDENCE_UNAVAILABLE", preview.rejection_reasons)
        self.assertEqual(preview.status, "rejected")

    def test_blocks_preview_when_confidence_assessment_is_unavailable(self) -> None:
        platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        strategy = sample_strategy_versions(platform_account_id)[0].model_copy(
            update={
                "target_stock_allocation_pct": 10,
                "target_cash_allocation_pct": 90,
                "max_stock_allocation_pct": 30,
            }
        )
        portfolio = build_portfolio_snapshot(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=200000,
            cash_balance=190000,
            positions=[PortfolioPosition("AAPL", 20, 10000, 500)],
            broker_capabilities=["order_submit", "paper_trading"],
            as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
        )
        decision = build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
            signal=demo_single_stock_signal(),
        )

        preview = build_paper_order_preview(
            platform_account_id=platform_account_id,
            connected_financial_account_id="cfa-paper-lab",
            strategy=strategy,
            decision=decision,
            portfolio=portfolio,
        )

        self.assertEqual(preview.status, "rejected")
        self.assertEqual(preview.side, "buy")
        self.assertEqual(preview.estimated_notional, 10000)
        self.assertEqual(preview.estimated_cash_impact, 10000)
        self.assertEqual(preview.projected_cash_balance, 180000)
        self.assertEqual(preview.projected_allocation.projected_allocation_pct, 10)
        self.assertIn("INVESTMENT_CONFIDENCE_UNAVAILABLE", preview.rejection_reasons)
        self.assertFalse(preview.submitted)
        confidence_gate = next(
            gate for gate in preview.gates if gate.gate == "confidence"
        )
        self.assertEqual(confidence_gate.status, "blocked")

    def test_endpoint_rejects_sample_preview_without_confidence(
        self,
    ) -> None:
        platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            f"/accounts/{platform_account_id}/strategies/strat-aapl-cash/order-preview"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "rejected")
        self.assertEqual(body["side"], "buy")
        self.assertIn("INVESTMENT_CONFIDENCE_UNAVAILABLE", body["rejection_reasons"])
        self.assertEqual(body["policy_version"], 1)
        self.assertTrue(body["policy_evaluated_inputs"])
        self.assertTrue(body["policy_audit_evidence"])
        self.assertTrue(body["policy_evidence_fingerprint"])
        preview_audits = list_audit_events(
            platform_account_id,
            action="order_preview.created",
        )
        self.assertTrue(preview_audits)
        self.assertTrue(preview_audits[-1].policy_audit_evidence)
        self.assertEqual(body["projected_allocation"]["target_allocation_pct"], 10)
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
            broker_capabilities=["order_submit", "paper_trading"],
            as_of=datetime(2026, 5, 13, 15, 30, tzinfo=UTC),
        )
        decision = build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
            signal=demo_single_stock_signal(),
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
