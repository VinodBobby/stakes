import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stakes_market_signals.strategy_limits import (  # noqa: E402
    MAX_STRATEGY_ALLOCATION_PCT,
)
from stakes_market_signals.trade_call import trade_call_run_id  # noqa: E402
from stakes_market_signals.trade_call_enqueue import (  # noqa: E402
    DEFAULT_MAX_SPREAD_PCT,
    DEFAULT_MINIMUM_RR,
    DEFAULT_RISK_PER_TRADE_PCT,
    PortfolioPosition,
    PortfolioState,
    default_risk_policy,
    effective_policy_limits,
    trade_call_account_inputs,
    trade_call_job_envelope,
    trade_call_job_id,
)

ACCOUNT_UUID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"


def effective(policy: dict) -> dict:
    return {**policy, **effective_policy_limits(policy)}


def portfolio(*holdings: PortfolioPosition, equity: object = 100_000.0):
    return PortfolioState(
        as_of="2026-11-10T21:00:00Z",
        total_equity=equity,
        cash_balance=40_000.0,
        holdings=holdings,
    )


def inputs(policy: dict, state: PortfolioState | None):
    return trade_call_account_inputs(
        "AAPL",
        policy,
        asset_validated_at="2026-11-10T21:50:00Z",
        asset_request_id="asset-req",
        portfolio=state,
    )


class DefaultRiskPolicyTests(unittest.TestCase):
    def test_platform_limits_override_the_fallbacks(self) -> None:
        policy = default_risk_policy(
            {
                "maxStrategyAllocation": "25%",
                "maxSinglePosition": "15%",
                "minCashBuffer": "8%",
            }
        )

        self.assertEqual(policy["max_single_position_pct"], 15.0)
        self.assertEqual(policy["cash_buffer_pct"], 8.0)
        self.assertEqual(policy["max_strategy_allocation_pct"], 25.0)
        self.assertTrue(policy["paper_only"])
        self.assertTrue(policy["no_shorting"])
        self.assertEqual(policy["data_freshness_tolerance_minutes"], 15)

    def test_absent_or_unparsable_limits_take_the_platform_fallbacks(self) -> None:
        for limits in ({}, {"maxSinglePosition": "n/a", "minCashBuffer": ""}):
            with self.subTest(limits=limits):
                policy = default_risk_policy(limits)
                self.assertEqual(policy["max_single_position_pct"], 10)
                self.assertEqual(policy["cash_buffer_pct"], 5)
                self.assertEqual(
                    policy["max_strategy_allocation_pct"], MAX_STRATEGY_ALLOCATION_PCT
                )
                self.assertEqual(policy["max_strategy_drawdown_pct"], 30.0)

    def test_effective_limits_never_exceed_the_platform_cap(self) -> None:
        limits = effective_policy_limits(
            default_risk_policy({"maxStrategyAllocation": "25%"})
        )

        self.assertEqual(
            limits["max_strategy_allocation_pct"], MAX_STRATEGY_ALLOCATION_PCT
        )
        self.assertEqual(limits["max_strategy_drawdown_pct"], 30.0)


class AccountInputsTests(unittest.TestCase):
    def test_default_policy_sizes_with_the_strategy_cap(self) -> None:
        account = inputs(
            effective(default_risk_policy({})),
            portfolio(PortfolioPosition("AAPL", "stock", 10.0, 2_000.0)),
        )

        self.assertTrue(account.paper_only)
        self.assertEqual(account.max_single_position_pct, 10.0)
        self.assertEqual(account.position_quantity, 10.0)
        self.assertEqual(account.equity, 100_000.0)
        self.assertEqual(account.position_market_value, 2_000.0)
        self.assertEqual(account.cash_buffer_pct, 5.0)
        self.assertEqual(account.strategy_allocation_limit_pct, 10.0)
        self.assertEqual(account.strategy_remaining_budget_value, 8_000.0)

    def test_only_stock_holdings_of_the_symbol_count(self) -> None:
        account = inputs(
            effective(default_risk_policy({})),
            portfolio(
                PortfolioPosition("AAPL", "stock", 4.0, 800.0),
                PortfolioPosition("aapl", "stock", 1.0, 200.0),
                PortfolioPosition("AAPL", "option", 99.0, 9_900.0),
                PortfolioPosition("MSFT", "stock", 5.0, 2_000.0),
            ),
        )

        self.assertEqual(account.position_quantity, 5.0)
        self.assertEqual(account.position_market_value, 1_000.0)

    def test_an_unknown_quantity_leaves_the_position_unknown(self) -> None:
        account = inputs(
            effective(default_risk_policy({})),
            portfolio(PortfolioPosition("AAPL", "stock", None, 500.0)),
        )

        self.assertIsNone(account.position_quantity)
        self.assertEqual(account.position_as_of, "2026-11-10T21:00:00Z")

    def test_without_portfolio_or_equity_sizing_is_the_cash_buffer_only(self) -> None:
        for state in (None, portfolio(equity=None), portfolio(equity=float("nan"))):
            with self.subTest(state=state):
                account = inputs(effective(default_risk_policy({})), state)
                self.assertIsNone(account.equity)
                self.assertIsNone(account.strategy_allocation_limit_pct)
                self.assertEqual(account.cash_buffer_pct, 5.0)
        self.assertIsNone(
            inputs(effective(default_risk_policy({})), None).position_quantity
        )


class JobEnvelopeTests(unittest.TestCase):
    def test_job_id_fits_worker_jobs_for_the_longest_run_id(self) -> None:
        run_id = trade_call_run_id(
            ACCOUNT_UUID, "GOOGL", session_date="2026-11-10", nonce="a48e03df"
        )

        self.assertEqual(len(run_id), 63)
        self.assertLessEqual(len(trade_call_job_id(run_id)), 64)
        self.assertEqual(trade_call_job_id(run_id), trade_call_job_id(run_id))

    def test_envelope_carries_the_request_defaults_and_extra_payload(self) -> None:
        account = inputs(effective(default_risk_policy({})), None)
        envelope = trade_call_job_envelope(
            platform_account_id="acct",
            run_id="tc-acct-aapl-20261110-a48e03df",
            ticker="AAPL",
            account_inputs=account,
            request_key="acct:scan-1:AAPL",
            queue_name="stakes:strategy_validation",
            requested_by_user_id="system",
            trace_id="trace-scan:aapl",
            correlation_id="trace-scan",
            environment="worker",
            extra_payload={"scan_run_id": "scan-1"},
        )

        payload = envelope["payload"]
        self.assertEqual(envelope["job_id"], envelope["id"])
        self.assertEqual(envelope["job_id"], trade_call_job_id(payload["run_id"]))
        self.assertEqual(envelope["job_name"], "strategy_validation")
        self.assertEqual(envelope["context"]["platform_account_id"], "acct")
        self.assertEqual(payload["kind"], "verified_trade_call")
        self.assertEqual(payload["minimum_rr"], DEFAULT_MINIMUM_RR)
        self.assertEqual(payload["risk_per_trade_pct"], DEFAULT_RISK_PER_TRADE_PCT)
        self.assertEqual(payload["max_spread_pct"], DEFAULT_MAX_SPREAD_PCT)
        self.assertEqual(payload["account_inputs"], account.as_payload())
        self.assertEqual(payload["scan_run_id"], "scan-1")
        self.assertNotIn("minimum_liquidity", payload)
        self.assertNotIn("minimum_dollar_volume", payload)


if __name__ == "__main__":
    unittest.main()
