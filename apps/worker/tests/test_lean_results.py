from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.lean import (
    LeanBacktestParseContext,
    parse_lean_backtest_result,
    parse_lean_backtest_result_file,
)


def parse_context() -> LeanBacktestParseContext:
    return LeanBacktestParseContext(
        backtest_id="bt-strat-aapl-cash-v1-aapl",
        platform_account_id="platform-account-id",
        strategy_id="strat-aapl-cash",
        strategy_version_id="strat-aapl-cash-v1",
        strategy_name="AAPL vs Cash Momentum",
        strategy_type="single_stock_vs_cash",
        symbol="AAPL",
        benchmark_symbol="SPY",
        start_date="2021-01-01",
        end_date="2025-12-31",
        timeframe="1Day",
        adjustment="all",
        input_hash="input-hash",
        initial_capital=100000,
        request_metadata={
            "provider": "ALPACA",
            "provider_environment": "paper",
            "request_id": "alpaca-bars-paper-aapl",
            "endpoint": "/v2/stocks/bars",
            "requested_at": "2026-05-13T15:30:00Z",
            "raw_payload_stored": False,
        },
        started_at="2026-05-13T15:31:00Z",
        completed_at="2026-05-13T15:32:00Z",
    )


def lean_result_payload() -> dict[str, object]:
    return {
        "RuntimeStatistics": {
            "Return": "12.50%",
            "Equity": "$112,500.00",
        },
        "Statistics": {
            "Compounding Annual Return": "2.45%",
            "Drawdown": "4.25%",
            "Portfolio Turnover": "11.00%",
        },
        "Charts": {
            "Strategy Equity": {
                "Series": {
                    "Equity": {
                        "Values": [
                            {"x": "2021-01-04T21:00:00Z", "y": 100000},
                            {"x": "2022-01-03T21:00:00Z", "y": 112500},
                            {"x": "2023-01-03T21:00:00Z", "y": 107500},
                        ]
                    },
                    "Stock Market Value": {
                        "Values": [
                            {"x": "2021-01-04T21:00:00Z", "y": 95000},
                            {"x": "2022-01-03T21:00:00Z", "y": 107000},
                            {"x": "2023-01-03T21:00:00Z", "y": 0},
                        ]
                    },
                    "Cash Balance": {
                        "Values": [
                            {"x": "2021-01-04T21:00:00Z", "y": 5000},
                            {"x": "2022-01-03T21:00:00Z", "y": 5500},
                            {"x": "2023-01-03T21:00:00Z", "y": 107500},
                        ]
                    },
                }
            }
        },
        "OrderEvents": [
            {
                "OrderId": 1,
                "Symbol": {"Value": "AAPL"},
                "FillQuantity": 733,
                "FillPrice": 129.41,
                "Status": "Filled",
                "UtcTime": "2021-01-04T21:00:00Z",
            },
            {
                "OrderId": 2,
                "Symbol": {"Value": "AAPL"},
                "FillQuantity": -733,
                "FillPrice": 146.25,
                "Status": "Filled",
                "UtcTime": "2023-01-03T21:00:00Z",
            },
        ],
    }


class LeanBacktestResultParserTests(unittest.TestCase):
    def test_parses_lean_result_into_backtest_payload_shape(self) -> None:
        parsed = parse_lean_backtest_result(
            lean_result_payload(),
            context=parse_context(),
        )

        self.assertEqual(parsed.result["status"], "completed")
        self.assertEqual(parsed.result["total_return_pct"], 12.5)
        self.assertEqual(parsed.result["annualized_return_pct"], 2.45)
        self.assertEqual(parsed.result["max_drawdown_pct"], -4.25)
        self.assertEqual(parsed.result["turnover_pct"], 11.0)
        self.assertEqual(parsed.result["bar_count"], 3)
        self.assertEqual(
            parsed.result["decision_counts"],
            {
                "buy": 1,
                "hold_stock": 1,
                "sell": 1,
                "hold_cash": 0,
                "rebalance": 0,
                "pause": 0,
            },
        )
        self.assertEqual(parsed.warnings, ())

    def test_parses_equity_curve_points(self) -> None:
        parsed = parse_lean_backtest_result(
            lean_result_payload(),
            context=parse_context(),
        )

        self.assertEqual(len(parsed.equity_curve), 3)
        self.assertEqual(parsed.equity_curve[1]["equity"], 112500)
        self.assertEqual(parsed.equity_curve[1]["stock_allocation_pct"], 95.11)
        self.assertEqual(parsed.equity_curve[2]["drawdown_pct"], -4.44)
        self.assertEqual(parsed.equity_curve[2]["cash_allocation_pct"], 100.0)

    def test_parses_order_events_into_trade_payload_shape(self) -> None:
        parsed = parse_lean_backtest_result(
            lean_result_payload(),
            context=parse_context(),
        )

        self.assertEqual(len(parsed.trades), 2)
        self.assertEqual(
            parsed.trades[0]["trade_id"],
            "tr-bt-strat-aapl-cash-v1-aapl-1",
        )
        self.assertEqual(parsed.trades[0]["side"], "buy")
        self.assertEqual(parsed.trades[0]["quantity"], 733)
        self.assertEqual(parsed.trades[0]["notional"], 94857.53)
        self.assertEqual(parsed.trades[1]["side"], "sell")
        self.assertEqual(parsed.trades[1]["decision_action"], "SELL")

    def test_reads_sibling_order_events_file_for_local_lean_results(self) -> None:
        payload = lean_result_payload()
        order_events = payload.pop("OrderEvents")

        with tempfile.TemporaryDirectory() as tmpdir:
            result_path = Path(tmpdir) / "algorithm-id.json"
            events_path = Path(tmpdir) / "algorithm-id-order-events.json"
            result_path.write_text(json.dumps(payload), encoding="utf-8")
            events_path.write_text(json.dumps(order_events), encoding="utf-8")

            parsed = parse_lean_backtest_result_file(
                result_path,
                context=parse_context(),
            )

        self.assertEqual(len(parsed.trades), 2)
        self.assertEqual(parsed.warnings, ())

    def test_reports_missing_optional_lean_artifacts_as_warnings(self) -> None:
        parsed = parse_lean_backtest_result(
            {"Statistics": {"Net Profit": "0.00%"}},
            context=parse_context(),
        )

        self.assertEqual(parsed.result["bar_count"], 0)
        self.assertEqual(parsed.trades, ())
        self.assertIn("LEAN_EQUITY_CURVE_MISSING", parsed.warnings)
        self.assertIn("LEAN_ORDER_EVENTS_MISSING", parsed.warnings)

    def test_maps_failed_lean_status(self) -> None:
        parsed = parse_lean_backtest_result(
            {"State": {"Status": "Error"}, "Error": "Algorithm failed"},
            context=parse_context(),
        )

        self.assertEqual(parsed.result["status"], "failed")

    def test_does_not_treat_dollar_net_profit_as_return_percentage(self) -> None:
        parsed = parse_lean_backtest_result(
            {"RuntimeStatistics": {"Net Profit": "$12,500.00"}},
            context=parse_context(),
        )

        self.assertEqual(parsed.result["total_return_pct"], 0.0)

    def test_uses_order_direction_when_order_quantity_is_positive(self) -> None:
        payload = lean_result_payload()
        payload["OrderEvents"] = [
            {
                "OrderId": 3,
                "Symbol": "AAPL",
                "Quantity": 10,
                "Price": 150,
                "Direction": "Sell",
                "UtcTime": "2023-01-03T21:00:00Z",
            }
        ]

        parsed = parse_lean_backtest_result(payload, context=parse_context())

        self.assertEqual(parsed.trades[0]["side"], "sell")
