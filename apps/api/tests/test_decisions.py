import ast
import unittest
from datetime import date
from pathlib import Path

from app.decisions import (
    DecisionFeatureRow,
    SingleStockDecisionSignal,
    TwoStockDecisionSignal,
    build_reposition_decision,
    build_single_stock_decision,
    single_stock_decision_signal,
    two_stock_decision_signal,
)
from app.main import app
from app.portfolio import sample_current_portfolio
from app.schemas import (
    CreateSingleStockStrategyRequest,
    CreateTwoStockStrategyRequest,
)
from app.strategies import (
    build_single_stock_strategy_version,
    build_two_stock_strategy_version,
)
from fastapi.testclient import TestClient


def signal(
    *,
    entry: bool = True,
    exit: bool = False,
    risk: bool = True,
) -> SingleStockDecisionSignal:
    return SingleStockDecisionSignal(
        price_above_entry_moving_average=entry,
        price_below_exit_moving_average=exit,
        risk_checks_passed=risk,
    )


class DecisionTests(unittest.TestCase):
    def build_strategy(
        self,
        *,
        symbol: str,
        max_stock_allocation_pct: float,
        rebalance_drift_threshold_pct: float = 5,
    ):
        return build_single_stock_strategy_version(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            CreateSingleStockStrategyRequest(
                name=f"{symbol} vs Cash",
                symbol=symbol,
                cash_buffer_pct=5,
                max_stock_allocation_pct=max_stock_allocation_pct,
                rebalance_drift_threshold_pct=rebalance_drift_threshold_pct,
            ),
        )

    def test_current_single_stock_decision_endpoint_returns_buy(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-cash/decision/current"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(
            body["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body["strategy_id"], "strat-aapl-cash")
        self.assertEqual(body["strategy_type"], "single_stock_vs_cash")
        self.assertEqual(body["action"], "BUY")
        self.assertEqual(body["current_stock_allocation_pct"], 0)
        self.assertEqual(body["target_stock_allocation_pct"], 10)
        self.assertEqual(body["drift_pct"], 10)
        self.assertEqual(body["risk_check_status"], "passed")
        self.assertFalse(body["order_intent_allowed"])
        self.assertIn("ENTRY_SIGNAL_ACTIVE", body["reason_codes"])
        self.assertIn("INVESTMENT_CONFIDENCE_UNAVAILABLE", body["reason_codes"])
        self.assertIsNone(body["confidence_snapshot"])

    def test_current_two_stock_decision_endpoint_returns_each_allocation(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/strategies/strat-aapl-msft-cash/decision/current"
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["strategy_type"], "two_stock_relative_strength_vs_cash")
        self.assertEqual(body["action"], "REBALANCE")
        self.assertEqual(body["primary_symbol"], "AAPL")
        self.assertEqual(body["secondary_symbol"], "MSFT")
        self.assertEqual(
            [allocation["symbol"] for allocation in body["allocation_drift"]],
            ["AAPL", "MSFT", "CASH"],
        )
        self.assertEqual(body["primary_target_allocation_pct"], 5)
        self.assertEqual(body["secondary_target_allocation_pct"], 5)
        self.assertIn("MULTI_STOCK_ORDER_PREVIEW_REQUIRED", body["reason_codes"])
        self.assertFalse(body["order_intent_allowed"])

    def test_decision_holds_cash_when_entry_signal_is_inactive(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=signal(entry=False),
        )

        self.assertEqual(decision.action, "HOLD_CASH")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("ENTRY_SIGNAL_INACTIVE", decision.reason_codes)

    def test_decision_sells_when_exit_signal_is_active(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="SPY", max_stock_allocation_pct=90),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=signal(exit=True),
        )

        self.assertEqual(decision.action, "SELL")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("EXIT_SIGNAL_ACTIVE", decision.reason_codes)
        self.assertIn("INVESTMENT_CONFIDENCE_UNAVAILABLE", decision.reason_codes)

    def test_decision_rebalances_when_drift_exceeds_threshold(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="SPY", max_stock_allocation_pct=90),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=signal(),
        )

        self.assertEqual(decision.action, "REBALANCE")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("ALLOCATION_DRIFT_EXCEEDS_THRESHOLD", decision.reason_codes)
        self.assertIn("INVESTMENT_CONFIDENCE_UNAVAILABLE", decision.reason_codes)

    def test_decision_holds_stock_when_drift_is_within_threshold(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="SPY", max_stock_allocation_pct=42),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=signal(),
        )

        self.assertEqual(decision.action, "HOLD_STOCK")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("DRIFT_WITHIN_THRESHOLD", decision.reason_codes)

    def test_decision_pauses_when_data_is_stale(self) -> None:
        stale_portfolio = sample_current_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        ).model_copy(update={"freshness_status": "stale"})

        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=stale_portfolio,
            signal=signal(),
        )

        self.assertEqual(decision.action, "PAUSE")
        self.assertEqual(decision.risk_check_status, "blocked")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("PORTFOLIO_DATA_NOT_FRESH", decision.risk_reason_codes)

    def test_decision_pauses_when_sync_is_incomplete(self) -> None:
        incomplete_portfolio = sample_current_portfolio(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        ).model_copy(update={"sync_status": "partial"})

        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=incomplete_portfolio,
            signal=signal(),
        )

        self.assertEqual(decision.action, "PAUSE")
        self.assertEqual(decision.risk_check_status, "blocked")
        self.assertIn("PORTFOLIO_SYNC_NOT_COMPLETE", decision.risk_reason_codes)

    def test_decision_pauses_when_risk_check_fails(self) -> None:
        decision = build_single_stock_decision(
            platform_account_id="6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            strategy=self.build_strategy(symbol="AAPL", max_stock_allocation_pct=95),
            portfolio=sample_current_portfolio("6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"),
            signal=signal(risk=False),
        )

        self.assertEqual(decision.action, "PAUSE")
        self.assertEqual(decision.risk_check_status, "blocked")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("RISK_CHECK_FAILED", decision.risk_reason_codes)


class FakeFeatureReader:
    def __init__(self, rows: dict[str, DecisionFeatureRow]) -> None:
        self.rows = rows

    def latest(self, symbols):
        return {
            symbol: self.rows[symbol] for symbol in symbols if symbol in self.rows
        }


def feature_row(symbol: str, **overrides: object) -> DecisionFeatureRow:
    values: dict[str, object] = {
        "symbol": symbol,
        "session_date": date(2026, 11, 9),
        "close": 100.0,
        "sma_20": 98.0,
        "sma_50": 95.0,
        "sma_200": 90.0,
        "rs_spy_20": 1.0,
        "rs_spy_60": 2.0,
        "data_status": "fresh",
    }
    values.update(overrides)
    return DecisionFeatureRow(**values)  # type: ignore[arg-type]


class MarketSignalTests(unittest.TestCase):
    account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
    today = date(2026, 11, 10)

    def single_strategy(self, **overrides: object):
        return build_single_stock_strategy_version(
            self.account_id,
            CreateSingleStockStrategyRequest(
                name="AAPL vs Cash",
                symbol="AAPL",
                cash_buffer_pct=5,
                max_stock_allocation_pct=50,
                **overrides,  # type: ignore[arg-type]
            ),
        )

    def two_strategy(self, **overrides: object):
        return build_two_stock_strategy_version(
            self.account_id,
            CreateTwoStockStrategyRequest(
                name="AAPL MSFT",
                symbols=["AAPL", "MSFT"],
                cash_buffer_pct=5,
                target_stock_allocations_pct=[45, 45],
                target_cash_allocation_pct=10,
                **overrides,  # type: ignore[arg-type]
            ),
        )

    def test_signal_is_a_required_argument(self) -> None:
        with self.assertRaises(TypeError):
            build_single_stock_decision(  # type: ignore[call-arg]
                platform_account_id=self.account_id,
                strategy=self.single_strategy(),
                portfolio=sample_current_portfolio(self.account_id),
            )
        with self.assertRaises(TypeError):
            SingleStockDecisionSignal()  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            TwoStockDecisionSignal()  # type: ignore[call-arg]

    def test_single_stock_signal_comes_from_stored_features(self) -> None:
        strategy = self.single_strategy()
        above = single_stock_decision_signal(
            strategy,
            reader=FakeFeatureReader({"AAPL": feature_row("AAPL")}),
            today=self.today,
        )
        self.assertTrue(above.price_above_entry_moving_average)
        self.assertFalse(above.price_below_exit_moving_average)
        self.assertTrue(above.risk_checks_passed)
        below = single_stock_decision_signal(
            strategy,
            reader=FakeFeatureReader({"AAPL": feature_row("AAPL", close=90.0)}),
            today=self.today,
        )
        self.assertFalse(below.price_above_entry_moving_average)
        self.assertTrue(below.price_below_exit_moving_average)

    def test_missing_features_block_the_decision(self) -> None:
        strategy = self.single_strategy()
        for reader, reason in (
            (FakeFeatureReader({}), "MARKET_SIGNAL_UNAVAILABLE"),
            (
                FakeFeatureReader(
                    {"AAPL": feature_row("AAPL", data_status="incomplete")}
                ),
                "MARKET_SIGNAL_NOT_FRESH",
            ),
            (
                FakeFeatureReader(
                    {"AAPL": feature_row("AAPL", session_date=date(2026, 10, 1))}
                ),
                "MARKET_SIGNAL_NOT_FRESH",
            ),
        ):
            with self.subTest(reason=reason):
                decision = build_single_stock_decision(
                    platform_account_id=self.account_id,
                    strategy=strategy,
                    portfolio=sample_current_portfolio(self.account_id),
                    signal=single_stock_decision_signal(
                        strategy, reader=reader, today=self.today
                    ),
                )
                self.assertEqual(decision.action, "PAUSE")
                self.assertFalse(decision.order_intent_allowed)
                self.assertIn(reason, decision.risk_reason_codes)

    def test_unsupported_moving_average_window_blocks_the_decision(self) -> None:
        signal_value = single_stock_decision_signal(
            self.single_strategy(entry_moving_average_days=30),
            reader=FakeFeatureReader({"AAPL": feature_row("AAPL")}),
            today=self.today,
        )
        self.assertFalse(signal_value.risk_checks_passed)
        self.assertEqual(
            signal_value.risk_reason_codes, ("MARKET_SIGNAL_WINDOW_UNAVAILABLE",)
        )

    def test_two_stock_signal_uses_relative_strength_and_cash_defense(self) -> None:
        strategy = self.two_strategy(
            relative_strength_lookback_days=60,
            cash_defense_moving_average_days=50,
        )
        reader = FakeFeatureReader(
            {
                "AAPL": feature_row("AAPL", rs_spy_60=1.0),
                "MSFT": feature_row("MSFT", rs_spy_60=3.0, close=90.0),
            }
        )
        signal_value = two_stock_decision_signal(
            strategy, reader=reader, today=self.today
        )
        self.assertFalse(signal_value.primary_relative_strength_above_secondary)
        self.assertTrue(signal_value.cash_defense_active)
        self.assertTrue(signal_value.risk_checks_passed)

    def test_two_stock_default_windows_are_not_approximated(self) -> None:
        signal_value = two_stock_decision_signal(
            self.two_strategy(),
            reader=FakeFeatureReader(
                {"AAPL": feature_row("AAPL"), "MSFT": feature_row("MSFT")}
            ),
            today=self.today,
        )
        self.assertFalse(signal_value.risk_checks_passed)
        self.assertTrue(signal_value.cash_defense_active)
        self.assertIn(
            "MARKET_SIGNAL_WINDOW_UNAVAILABLE", signal_value.risk_reason_codes
        )

    def test_no_production_caller_omits_the_signal(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        offenders: list[str] = []
        for path in [
            *(repo_root / "apps/api/app").rglob("*.py"),
            *(repo_root / "apps/worker/app").rglob("*.py"),
        ]:
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", getattr(node.func, "attr", None))
                if name not in {
                    "build_single_stock_decision",
                    "build_two_stock_decision",
                }:
                    continue
                if not any(keyword.arg == "signal" for keyword in node.keywords):
                    offenders.append(f"{path.name}:{node.lineno}")
        self.assertEqual(offenders, [])


class RepositionDecisionTests(unittest.TestCase):
    account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

    def test_reposition_decision_blocks_on_stale_portfolio(self) -> None:
        strategy = DecisionTests().build_strategy(
            symbol="AAPL", max_stock_allocation_pct=95
        )
        portfolio = sample_current_portfolio(self.account_id).model_copy(
            update={"freshness_status": "stale"}
        )
        decision = build_reposition_decision(
            platform_account_id=self.account_id,
            proposal_id="rp-1",
            strategy=strategy,
            portfolio=portfolio,
            proposed_action="sell",
            full_exit=True,
            confidence=strategy.latest_confidence,
        )
        self.assertEqual(decision.action, "PAUSE")
        self.assertFalse(decision.order_intent_allowed)

    def test_reposition_exit_decision_allows_preview(self) -> None:
        strategy = DecisionTests().build_strategy(
            symbol="AAPL", max_stock_allocation_pct=95
        )
        decision = build_reposition_decision(
            platform_account_id=self.account_id,
            proposal_id="rp-1",
            strategy=strategy.model_copy(
                update={
                    "target_stock_allocation_pct": 0,
                    "target_cash_allocation_pct": 100,
                }
            ),
            portfolio=sample_current_portfolio(self.account_id),
            proposed_action="sell",
            full_exit=True,
            confidence=strategy.latest_confidence,
        )
        self.assertEqual(decision.action, "SELL")
        self.assertFalse(decision.order_intent_allowed)
        self.assertIn("INVESTMENT_CONFIDENCE_UNAVAILABLE", decision.reason_codes)
        self.assertEqual(decision.decision_id, "dec-rp-1")
