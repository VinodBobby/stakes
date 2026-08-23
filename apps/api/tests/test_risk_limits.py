import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.account_context import AccountContext, role_names_for_profile
from app.audit_events import list_audit_events
from app.auth import AuthContext
from app.identity import current_user_profile, get_platform_account
from app.operations import (
    MemoryOperationsStore,
    active_risk_overrides,
    create_risk_override,
    get_risk_policy,
    list_risk_checks,
    update_account_settings,
)
from app.portfolio import PortfolioPosition, build_portfolio_snapshot
from app.risk import evaluate_strategy_limits
from app.schemas import AccountSettingsUpdateRequest, CreateRiskOverrideRequest


class RiskLimitTests(unittest.TestCase):
    account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

    def _account_context(self) -> AccountContext:
        profile = current_user_profile()
        return AccountContext(
            actor=AuthContext(
                user_id="usr-admin",
                email="admin@stakes.example.com",
                role="authenticated",
                claims={"sub": "usr-admin"},
            ),
            profile=profile,
            platform_account=get_platform_account(self.account_id),
            roles=role_names_for_profile(profile),
            environment="test",
            connected_financial_account=None,
            request_id="test-request",
            correlation_id="test-correlation",
        )

    def test_allocation_limit_is_hard_capped_at_ten_percent(self) -> None:
        evaluation = evaluate_strategy_limits(
            total_equity=100_000,
            current_strategy_value=8_000,
            proposed_strategy_value=12_000,
            policy_max_allocation_pct=25,
        )

        self.assertEqual(evaluation.allocation_limit_pct, 10)
        self.assertEqual(evaluation.current_allocation_pct, 8)
        self.assertEqual(evaluation.projected_allocation_pct, 12)
        self.assertEqual(evaluation.remaining_budget_pct, 2)
        self.assertEqual(evaluation.remaining_budget_value, 2_000)
        self.assertIn("STRATEGY_ALLOCATION_LIMIT_EXCEEDED", evaluation.reason_codes)

    def test_drawdown_limit_blocks_losses_over_thirty_percent(self) -> None:
        evaluation = evaluate_strategy_limits(
            total_equity=100_000,
            current_strategy_value=8_000,
            proposed_strategy_value=8_000,
            drawdown_pct=31,
        )

        self.assertEqual(evaluation.drawdown_limit_pct, 30)
        self.assertEqual(evaluation.drawdown_pct, 31)
        self.assertEqual(evaluation.remaining_drawdown_budget_pct, 0)
        self.assertIn("STRATEGY_DRAWDOWN_LIMIT_EXCEEDED", evaluation.reason_codes)

    def test_live_strategy_drawdown_uses_snapshot_cost_basis(self) -> None:
        from app.risk import live_strategy_drawdown_pct

        drawdown = live_strategy_drawdown_pct(
            [
                {
                    "holding_type": "stock",
                    "symbol": "AAPL",
                    "quantity": 100,
                    "average_entry_price": 100,
                    "market_value": 6_500,
                }
            ],
            {"AAPL"},
        )

        self.assertEqual(drawdown, 35)

    def test_account_policy_exposes_hard_allocation_and_drawdown_caps(self) -> None:
        policy = get_risk_policy(self.account_id)

        self.assertEqual(policy.max_strategy_allocation_pct, 10)
        self.assertEqual(policy.max_strategy_drawdown_pct, 30)

    def test_account_settings_persist_hard_risk_caps(self) -> None:
        store = MemoryOperationsStore()
        settings = update_account_settings(
            self.account_id,
            AccountSettingsUpdateRequest(
                risk_settings={
                    "maxStrategyAllocation": "25%",
                    "maxStrategyDrawdown": "99%",
                }
            ),
            store=store,
        )

        self.assertEqual(settings.risk_settings["maxStrategyAllocation"], "10%")
        self.assertEqual(settings.risk_settings["maxStrategyDrawdown"], "30%")
        policy = get_risk_policy(self.account_id, store=store)
        self.assertEqual(policy.max_strategy_allocation_pct, 10)
        self.assertEqual(policy.max_strategy_drawdown_pct, 30)

    def test_override_is_expiring_actor_scoped_and_audited(self) -> None:
        store = MemoryOperationsStore()
        expires_at = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        override = create_risk_override(
            self.account_id,
            CreateRiskOverrideRequest(
                strategy_id="strat-aapl-cash",
                connected_financial_account_id="cfa-paper-lab",
                scope="allocation",
                reason="Approved migration window",
                expires_at=expires_at,
            ),
            account_context=self._account_context(),
            actor_user_id="usr-admin",
            store=store,
        )

        self.assertEqual(
            active_risk_overrides(self.account_id, store=store),
            [override],
        )
        snapshot = build_portfolio_snapshot(
            platform_account_id=self.account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=100_000,
            cash_balance=80_000,
            positions=[PortfolioPosition("AAPL", 100, 20_000)],
            as_of=datetime.now(UTC),
        )
        with patch(
            "app.operations.list_portfolio_snapshots",
            return_value=[snapshot],
        ):
            allocation_check = next(
                check
                for check in list_risk_checks(
                    self.account_id,
                    "cfa-paper-lab",
                    store=store,
                )
                if check.gate == "strategy_allocation"
            )
        self.assertEqual(allocation_check.status, "passed")
        self.assertEqual(allocation_check.reason_codes, ["RISK_OVERRIDE_ACTIVE"])
        self.assertEqual(allocation_check.override_id, override.id)
        self.assertTrue(
            any(
                event.action == "risk.override_created"
                and event.object_id == override.id
                for event in list_audit_events(self.account_id)
            )
        )

    def test_monitoring_blocks_strategy_drawdown_breach(self) -> None:
        snapshot = build_portfolio_snapshot(
            platform_account_id=self.account_id,
            connected_financial_account_id="cfa-paper-lab",
            provider_environment="paper",
            total_equity=100_000,
            cash_balance=93_500,
            positions=[PortfolioPosition("AAPL", 100, 6_500, 100)],
            as_of=datetime.now(UTC),
        )
        with patch("app.operations.list_portfolio_snapshots", return_value=[snapshot]):
            checks = list_risk_checks(self.account_id)

        drawdown_check = next(
            check for check in checks if check.gate == "strategy_drawdown"
        )
        self.assertEqual(drawdown_check.status, "blocked")
        self.assertEqual(drawdown_check.current_value, 35)
        self.assertEqual(drawdown_check.limit_value, 30)
        self.assertEqual(
            drawdown_check.reason_codes,
            ["STRATEGY_DRAWDOWN_LIMIT_EXCEEDED"],
        )

    def test_monitoring_keeps_account_and_aggregate_checks_distinct(self) -> None:
        snapshots = [
            build_portfolio_snapshot(
                platform_account_id=self.account_id,
                connected_financial_account_id="cfa-paper-lab",
                provider_environment="paper",
                total_equity=100_000,
                cash_balance=92_000,
                positions=[PortfolioPosition("AAPL", 100, 8_000, 80)],
                as_of=datetime.now(UTC),
            ),
            build_portfolio_snapshot(
                platform_account_id=self.account_id,
                connected_financial_account_id="cfa-etf-paper",
                provider_environment="paper",
                total_equity=100_000,
                cash_balance=85_000,
                positions=[PortfolioPosition("AAPL", 150, 15_000, 100)],
                as_of=datetime.now(UTC),
            ),
        ]
        with patch("app.operations.list_portfolio_snapshots", return_value=snapshots):
            aggregate_checks = list_risk_checks(self.account_id)
            account_checks = list_risk_checks(self.account_id, "cfa-paper-lab")

        aggregate_allocation = next(
            check
            for check in aggregate_checks
            if check.gate == "strategy_allocation"
        )
        account_allocation = next(
            check
            for check in account_checks
            if check.gate == "strategy_allocation"
        )
        self.assertEqual(aggregate_allocation.scope, "aggregate")
        self.assertEqual(account_allocation.scope, "account")
        self.assertNotEqual(aggregate_allocation.id, account_allocation.id)
        self.assertEqual(aggregate_allocation.status, "blocked")
        self.assertEqual(account_allocation.status, "passed")
