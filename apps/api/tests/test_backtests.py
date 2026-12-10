import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from app.alpaca import (
    ALPACA_MARKET_DATA_API_URL_DEFAULT,
    AlpacaBarRecord,
    AlpacaPaperTradingGateway,
    StaticAlpacaAssetGateway,
    StaticAlpacaHistoricalBarsGateway,
)
from app.backtests import (
    MemoryBacktestStore,
    _stored_backtest_result,
    build_backtest_equity_curve,
    build_backtest_trades,
    list_backtest_results,
    persist_backtest_result,
    run_single_stock_backtest,
)
from app.main import app
from app.schemas import CreateBacktestRequest
from app.strategy_lifecycle import backtest_strategy_definition, get_strategy_policy
from fastapi import HTTPException
from fastapi.testclient import TestClient


class BacktestTests(unittest.TestCase):
    platform_account_id = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"

    def test_live_backtest_accepts_national_day_of_mourning_gap(self) -> None:
        closes_by_symbol = {"AAPL": (100, 110), "SPY": (100, 105)}

        def fake_request_json(
            credentials,
            *,
            method,
            path,
            body=None,
            query=None,
        ):
            symbol = query["symbols"]
            bars = []
            for day, close in zip(
                ("2025-01-08", "2025-01-10"),
                closes_by_symbol[symbol],
                strict=True,
            ):
                bars.append(
                    {
                        "t": f"{day}T00:00:00Z",
                        "o": str(close - 1),
                        "h": str(close + 1),
                        "l": str(close - 2),
                        "c": str(close),
                        "v": 100,
                    }
                )
            return {"bars": {symbol: bars}}

        with patch.dict(
            os.environ,
            {
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_API_URL": ALPACA_MARKET_DATA_API_URL_DEFAULT,
            },
            clear=True,
        ), patch(
            "app.alpaca._alpaca_http_json",
            side_effect=fake_request_json,
        ):
            result = run_single_stock_backtest(
                self.platform_account_id,
                CreateBacktestRequest(
                    strategy_version_id="strat-aapl-cash-v1",
                    symbol="AAPL",
                    start_date="2025-01-08",
                    end_date="2025-01-10",
                    initial_capital=100000,
                    benchmark_symbol="SPY",
                ),
                gateway=AlpacaPaperTradingGateway(),
            )

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.bar_count, 2)
        self.assertEqual(result.request_metadata.source, "provider")
        assert result.market_data_snapshot is not None
        self.assertEqual(
            [series.symbol for series in result.market_data_snapshot.series],
            ["AAPL", "SPY"],
        )

    def test_run_single_stock_backtest_returns_summary_only(self) -> None:
        result = run_single_stock_backtest(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="aapl",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )

        self.assertEqual(result.symbol, "AAPL")
        self.assertEqual(result.strategy_id, "strat-aapl-cash")
        self.assertEqual(result.strategy_name, "AAPL vs Cash Momentum v1")
        self.assertEqual(result.strategy_type, "single_stock_vs_cash")
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.start_date, "2021-01-01")
        self.assertEqual(result.end_date, "2025-12-31")
        self.assertEqual(result.bar_count, 6)
        self.assertEqual(result.request_metadata.endpoint, "/v2/stocks/bars")
        self.assertFalse(result.request_metadata.raw_payload_stored)
        self.assertEqual(result.decision_counts.buy, 1)
        self.assertGreater(result.time_in_stock_pct, result.time_in_cash_pct)
        self.assertEqual(result.warnings, [])
        self.assertIsNotNone(result.market_data_snapshot)
        assert result.market_data_snapshot is not None
        self.assertEqual(
            result.market_data_snapshot.series[0].request_metadata.source,
            "static_fixture",
        )
        self.assertEqual(
            [series.symbol for series in result.market_data_snapshot.series],
            ["AAPL", "SPY"],
        )
        self.assertEqual(len(result.market_data_snapshot.series[0].bars), 6)
        self.assertEqual(len(result.market_data_snapshot.content_hash), 64)
        self.assertEqual(len(result.input_hash), 64)
        self.assertNotIn("secret", result.model_dump_json().lower())

    def test_benchmark_delta_covers_positive_negative_and_zero_returns(self) -> None:
        cases = (
            ("positive", (100, 110), (100, 105), 4.5),
            ("negative", (100, 90), (100, 105), -14.5),
            ("zero", (100, 100), (100, 100), 0.0),
        )

        for name, primary_closes, benchmark_closes, expected_delta in cases:
            with self.subTest(name=name):
                timestamps = (
                    "2024-01-02T21:00:00Z",
                    "2024-01-03T21:00:00Z",
                )
                gateway = StaticAlpacaHistoricalBarsGateway(
                    bars={
                        "AAPL": [
                            AlpacaBarRecord("AAPL", timestamp, close)
                            for timestamp, close in zip(
                                timestamps, primary_closes, strict=True
                            )
                        ],
                        "SPY": [
                            AlpacaBarRecord("SPY", timestamp, close)
                            for timestamp, close in zip(
                                timestamps, benchmark_closes, strict=True
                            )
                        ],
                    }
                )

                result = run_single_stock_backtest(
                    self.platform_account_id,
                    CreateBacktestRequest(
                        strategy_version_id="strat-aapl-cash-v1",
                        symbol="AAPL",
                        start_date="2024-01-01",
                        end_date="2024-01-04",
                        initial_capital=100000,
                        benchmark_symbol="SPY",
                    ),
                    gateway=gateway,
                )

                self.assertEqual(result.status, "completed")
                self.assertEqual(result.benchmark_delta_pct, expected_delta)

    def test_legacy_stored_backtest_derives_benchmark_delta(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        legacy_metrics = result.model_dump(mode="json")
        legacy_metrics.pop("benchmark_delta_pct")

        restored = _stored_backtest_result(
            legacy_metrics,
            result.market_data_snapshot.content_hash
            if result.market_data_snapshot is not None
            else None,
        )

        self.assertEqual(restored.benchmark_delta_pct, result.benchmark_delta_pct)

    def test_invalid_benchmark_prices_leave_benchmark_delta_unavailable(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 110),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-03T21:00:00Z", 0),
                ],
            }
        )

        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-04",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.failure_cases, ["BENCHMARK_PRICES_INVALID"])
        self.assertIsNone(result.benchmark_return_pct)
        self.assertIsNone(result.benchmark_delta_pct)

    def test_mismatched_benchmark_period_leaves_delta_unavailable(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 110),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-01T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 102),
                    AlpacaBarRecord("SPY", "2024-01-03T21:00:00Z", 105),
                ],
            }
        )

        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-04",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(
            result.failure_cases,
            ["BENCHMARK_EVALUATION_PERIOD_MISMATCH"],
        )
        self.assertIsNone(result.benchmark_return_pct)
        self.assertIsNone(result.benchmark_delta_pct)

    def test_configured_backtest_uses_provider_bars_and_records_provenance(
        self,
    ) -> None:
        def fake_request_json(
            credentials,
            *,
            method,
            path,
            body=None,
            query=None,
        ):
            symbol = query["symbols"]
            return {
                "bars": {
                    symbol: [
                        {
                            "t": "2026-01-02T14:30:00Z",
                            "o": "100",
                            "h": "101",
                            "l": "99",
                            "c": "100",
                            "v": 100,
                        },
                        {
                            "t": "2026-01-05T14:30:00Z",
                            "o": "110",
                            "h": "111",
                            "l": "109",
                            "c": "110",
                            "v": 120,
                        },
                    ]
                }
            }

        with patch.dict(
            os.environ,
            {
                "STAKES_AUTH_MODE": "supabase",
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
            },
            clear=True,
        ), patch("app.alpaca._alpaca_http_json", side_effect=fake_request_json):
            result = run_single_stock_backtest(
                self.platform_account_id,
                CreateBacktestRequest(
                    strategy_version_id="strat-aapl-cash-v1",
                    symbol="AAPL",
                    start_date="2026-01-02",
                    end_date="2026-01-05",
                    initial_capital=100000,
                    benchmark_symbol="SPY",
                ),
            )

        self.assertEqual(result.status, "completed")
        self.assertEqual(
            result.market_data_snapshot.series[0].request_metadata.source,
            "provider",
        )
        self.assertEqual(result.market_data_snapshot.series[0].bars[0].volume, 100)
        self.assertEqual(
            result.market_data_snapshot.provider,
            "ALPACA",
        )

    def test_production_backtest_fails_closed_without_provider_credentials(
        self,
    ) -> None:
        with patch.dict(
            os.environ,
            {"STAKES_AUTH_MODE": "supabase"},
            clear=True,
        ):
            with self.assertRaises(HTTPException) as context:
                run_single_stock_backtest(
                    self.platform_account_id,
                    CreateBacktestRequest(
                        strategy_version_id="strat-aapl-cash-v1",
                        symbol="AAPL",
                        start_date="2026-01-01",
                        end_date="2026-01-03",
                        initial_capital=100000,
                        benchmark_symbol="SPY",
                    ),
                    asset_gateway=StaticAlpacaAssetGateway(),
                )

        self.assertEqual(
            context.exception.detail,
            {"code": "ALPACA_MARKET_DATA_CREDENTIALS_REQUIRED"},
        )

    def test_backtest_captures_approval_evidence_inputs(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
                fees_pct=0.1,
                slippage_pct=0.2,
            ),
        )

        self.assertEqual(result.universe_symbols, ["AAPL", "CASH"])
        self.assertEqual(result.fees_pct, 0.1)
        self.assertEqual(result.slippage_pct, 0.2)
        self.assertGreaterEqual(result.volatility_pct, 0)
        self.assertTrue(result.assumptions)
        self.assertTrue(result.limitations)
        self.assertEqual(result.failure_cases, [])

    def test_stored_strategy_definition_controls_backtest_allocation(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            strategy_definition={
                "strategy_version_id": "strat-aapl-cash-v1",
                "target_stock_allocation_pct": 8,
                "entry_moving_average_days": 2,
                "exit_moving_average_days": 2,
            },
        )

        trades = build_backtest_trades(result)

        self.assertEqual(result.target_stock_allocation_pct, 8)
        self.assertEqual(result.strategy_definition["target_stock_allocation_pct"], 8)
        self.assertEqual(trades[0].notional, 8000)
        self.assertEqual(trades[0].stock_allocation_after_pct, 8)
        default_result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        self.assertLess(result.turnover_pct, default_result.turnover_pct)

    def test_system_policy_applies_stored_moving_average_rules(self) -> None:
        policy = get_strategy_policy(self.platform_account_id, "strat-aapl-cash")
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 90),
                    AlpacaBarRecord("AAPL", "2024-01-04T21:00:00Z", 95),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-03T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-04T21:00:00Z", 100),
                ],
            }
        )

        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id=policy.execution_version_id,
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-05",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
            strategy_id=policy.strategy_id,
            strategy_name=policy.name,
            strategy_definition=backtest_strategy_definition(policy),
        )

        trades = build_backtest_trades(result, gateway=gateway)

        self.assertTrue(result.strategy_definition["execution_rules_applied"])
        self.assertEqual(trades[1].executed_at, "2024-01-03T21:00:00Z")
        self.assertEqual(trades[1].reason_codes[0], "EXIT_SIGNAL_ACTIVE")

    def test_list_prefers_persisted_result_over_matching_demo_fixture(self) -> None:
        store = MemoryBacktestStore()
        persisted_result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        ).model_copy(update={"backtest_id": "bt-persisted-aapl-cash-v1"})
        persist_backtest_result(persisted_result, store=store)

        results = list_backtest_results(self.platform_account_id, store=store)

        matching_results = [
            result
            for result in results
            if result.input_hash == persisted_result.input_hash
        ]
        self.assertEqual(len(matching_results), 1)
        self.assertEqual(matching_results[0].backtest_id, persisted_result.backtest_id)

    def test_incomplete_benchmark_is_failed_and_flagged(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 105),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                ],
            }
        )

        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-04",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.completed_at, None)
        self.assertEqual(result.missing_data_flags, ["BENCHMARK_BARS_INSUFFICIENT"])
        self.assertEqual(result.failure_cases, ["BENCHMARK_BARS_INSUFFICIENT"])
        self.assertIsNone(result.benchmark_delta_pct)
        for builder in (build_backtest_trades, build_backtest_equity_curve):
            with self.assertRaises(HTTPException) as context:
                builder(result, gateway=gateway)
            self.assertEqual(
                context.exception.detail["code"],
                "BACKTEST_BENCHMARK_DATA_INVALID",
            )

    def test_invalid_primary_prices_are_failed_without_trade_calculation(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 0),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 105),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-03T21:00:00Z", 101),
                ],
            }
        )

        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-04",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )

        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.completed_at)
        self.assertEqual(result.failure_cases, ["PRIMARY_PRICES_INVALID"])
        self.assertEqual(result.missing_data_flags, ["PRIMARY_PRICES_INVALID"])
        self.assertEqual(build_backtest_trades(result, gateway=gateway), [])
        self.assertEqual(build_backtest_equity_curve(result, gateway=gateway), [])

    def test_benchmark_must_cover_every_primary_bar(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 105),
                    AlpacaBarRecord("AAPL", "2024-01-04T21:00:00Z", 110),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-04T21:00:00Z", 101),
                ],
            }
        )

        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-05",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )

        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.completed_at)
        self.assertEqual(
            result.missing_data_flags,
            ["BENCHMARK_COVERAGE_INCOMPLETE"],
        )
        self.assertEqual(result.failure_cases, ["BENCHMARK_COVERAGE_INCOMPLETE"])

    def test_non_positive_equity_is_a_failed_backtest(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
                fees_pct=100,
                slippage_pct=100,
            ),
        )

        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.completed_at)
        self.assertEqual(result.annualized_return_pct, -100)
        self.assertIn("PORTFOLIO_EQUITY_NON_POSITIVE", result.failure_cases)

    def test_risk_metrics_use_strategy_portfolio_equity(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("AAPL", "2024-01-03T21:00:00Z", 80),
                    AlpacaBarRecord("AAPL", "2024-01-04T21:00:00Z", 120),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2024-01-02T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-03T21:00:00Z", 100),
                    AlpacaBarRecord("SPY", "2024-01-04T21:00:00Z", 100),
                ],
            }
        )

        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2024-01-05",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )

        self.assertEqual(result.max_drawdown_pct, -19.0)
        self.assertEqual(result.volatility_pct, 439.75)

    def test_backtest_timestamps_are_generated_at_runtime(self) -> None:
        before = datetime.now(UTC) - timedelta(seconds=1)
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        after = datetime.now(UTC) + timedelta(seconds=1)
        started_at = datetime.fromisoformat(result.started_at.replace("Z", "+00:00"))
        completed_at = datetime.fromisoformat(
            result.completed_at.replace("Z", "+00:00")
        )

        self.assertGreaterEqual(started_at, before)
        self.assertLessEqual(completed_at, after)
        self.assertLessEqual(started_at, completed_at)

    def test_persisted_backtest_result_is_immutable(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        store = MemoryBacktestStore()
        persist_backtest_result(result, store=store)

        with self.assertRaises(HTTPException) as context:
            persist_backtest_result(
                result.model_copy(update={"fees_pct": 0.1}),
                store=store,
            )

        self.assertEqual(context.exception.status_code, 409)

    def test_backtest_ids_are_unique_per_account_and_input(self) -> None:
        request = CreateBacktestRequest(
            strategy_version_id="strat-aapl-cash-v1",
            symbol="AAPL",
            start_date="2021-01-01",
            end_date="2025-12-31",
            initial_capital=100000,
            benchmark_symbol="SPY",
        )
        account_result = run_single_stock_backtest(self.platform_account_id, request)
        alternate_input = run_single_stock_backtest(
            "another-account",
            request.model_copy(update={"fees_pct": 0.1}),
        )

        self.assertNotEqual(account_result.backtest_id, alternate_input.backtest_id)
        self.assertNotEqual(account_result.input_hash, alternate_input.input_hash)

    def test_create_backtest_endpoint(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/backtests",
            json={
                "strategy_version_id": "strat-aapl-cash-v1",
                "symbol": "AAPL",
                "start_date": "2021-01-01",
                "end_date": "2025-12-31",
                "initial_capital": 100000,
                "benchmark_symbol": "SPY",
            },
        )

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(
            body["platform_account_id"], "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
        )
        self.assertEqual(body["strategy_id"], "strat-aapl-cash")
        self.assertEqual(body["symbol"], "AAPL")
        self.assertEqual(body["start_date"], "2021-01-01")
        self.assertEqual(body["end_date"], "2025-12-31")
        self.assertEqual(body["bar_count"], 6)
        self.assertEqual(body["missing_data_flags"], [])
        self.assertIn("benchmark_delta_pct", body)
        self.assertEqual(
            body["request_metadata"]["request_id"],
            "alpaca-bars-paper-aapl-1day-all-20210101-20251231",
        )

    def test_create_backtest_requires_policy_symbol(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/backtests",
            json={
                "strategy_version_id": "strat-aapl-cash-v1",
                "symbol": "MSFT",
                "start_date": "2021-01-01",
                "end_date": "2025-12-31",
                "initial_capital": 100000,
                "benchmark_symbol": "SPY",
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"]["code"],
            "BACKTEST_SYMBOL_MISMATCH",
        )

    def test_lists_and_reads_backtest_results(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        list_response = client.get(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/backtests"
        )

        self.assertEqual(list_response.status_code, 200)
        body = list_response.json()
        self.assertEqual(len(body), 2)
        detail_response = client.get(
            f"/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/backtests/{body[0]['backtest_id']}"
        )
        self.assertEqual(detail_response.status_code, 200)
        self.assertEqual(detail_response.json()["backtest_id"], body[0]["backtest_id"])

    def test_builds_backtest_trades_and_equity_curve(self) -> None:
        result = run_single_stock_backtest(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )

        trades = build_backtest_trades(result)
        equity_curve = build_backtest_equity_curve(result)

        self.assertEqual([trade.side for trade in trades], ["buy", "sell"])
        self.assertEqual(trades[0].decision_action, "BUY")
        self.assertEqual(trades[1].decision_action, "SELL")
        self.assertEqual(trades[1].reason_codes[0], "BACKTEST_PERIOD_CLOSED")
        self.assertEqual(len(equity_curve), result.bar_count)
        self.assertEqual(equity_curve[0].cash_allocation_pct, 5)
        self.assertEqual(equity_curve[-1].cash_allocation_pct, 100)
        self.assertEqual(
            min(point.drawdown_pct for point in equity_curve), result.max_drawdown_pct
        )
        self.assertEqual(
            round((equity_curve[-1].equity / result.initial_capital - 1) * 100, 2),
            result.total_return_pct,
        )

    def test_backtest_detail_series_uses_result_date_range(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway()
        result = run_single_stock_backtest(
            "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1",
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2024-01-01",
                end_date="2025-01-03",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            gateway=gateway,
        )

        trades = build_backtest_trades(result, gateway=gateway)
        equity_curve = build_backtest_equity_curve(result, gateway=gateway)

        self.assertEqual(result.bar_count, 2)
        self.assertEqual(trades[0].executed_at, "2024-01-02T21:00:00Z")
        self.assertEqual(trades[1].executed_at, "2025-01-02T21:00:00Z")
        self.assertEqual(
            [point.timestamp for point in equity_curve],
            ["2024-01-02T21:00:00Z", "2025-01-02T21:00:00Z"],
        )

    def test_backtest_detail_replays_the_stored_snapshot(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        changed_gateway = StaticAlpacaHistoricalBarsGateway(
            bars={
                "AAPL": [
                    AlpacaBarRecord("AAPL", "2021-01-04T21:00:00Z", 1),
                    AlpacaBarRecord("AAPL", "2025-12-31T21:00:00Z", 2),
                ],
                "SPY": [
                    AlpacaBarRecord("SPY", "2021-01-04T21:00:00Z", 1),
                    AlpacaBarRecord("SPY", "2025-12-31T21:00:00Z", 2),
                ],
            }
        )

        trades = build_backtest_trades(result, gateway=changed_gateway)

        self.assertEqual(trades[0].price, 129.41)
        self.assertEqual(trades[1].price, 256.42)

    def test_backtest_detail_fails_closed_when_snapshot_hash_changes(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        assert result.market_data_snapshot is not None
        tampered = result.model_copy(
            update={
                "market_data_snapshot": result.market_data_snapshot.model_copy(
                    update={"content_hash": "0" * 64}
                )
            }
        )

        with self.assertRaises(HTTPException) as context:
            build_backtest_trades(tampered)

        self.assertEqual(context.exception.status_code, 409)
        self.assertEqual(
            context.exception.detail,
            "BACKTEST_MARKET_DATA_SNAPSHOT_VERSION_MISMATCH",
        )

    def test_backtest_detail_rejects_snapshot_bar_symbol_mismatch(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        assert result.market_data_snapshot is not None
        first_series = result.market_data_snapshot.series[0]
        tampered_series = first_series.model_copy(
            update={
                "bars": [
                    first_series.bars[0].model_copy(update={"symbol": "SPY"}),
                    *first_series.bars[1:],
                ]
            }
        )
        tampered = result.model_copy(
            update={
                "market_data_snapshot": result.market_data_snapshot.model_copy(
                    update={
                        "series": [
                            tampered_series,
                            *result.market_data_snapshot.series[1:],
                        ]
                    }
                )
            }
        )

        with self.assertRaises(HTTPException) as context:
            build_backtest_trades(tampered)

        self.assertEqual(context.exception.status_code, 409)
        self.assertEqual(
            context.exception.detail,
            "BACKTEST_MARKET_DATA_SNAPSHOT_BINDING_MISMATCH",
        )

    def test_backtest_detail_rejects_duplicate_snapshot_series(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        assert result.market_data_snapshot is not None
        tampered = result.model_copy(
            update={
                "market_data_snapshot": result.market_data_snapshot.model_copy(
                    update={
                        "series": [
                            result.market_data_snapshot.series[0],
                            result.market_data_snapshot.series[0],
                            result.market_data_snapshot.series[1],
                        ]
                    }
                )
            }
        )

        with self.assertRaises(HTTPException) as context:
            build_backtest_trades(tampered)

        self.assertEqual(context.exception.status_code, 409)
        self.assertEqual(
            context.exception.detail,
            "BACKTEST_MARKET_DATA_SNAPSHOT_BINDING_MISMATCH",
        )

    def test_expired_snapshot_cannot_be_replayed(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        assert result.market_data_snapshot is not None
        expired = result.model_copy(
            update={
                "market_data_snapshot": result.market_data_snapshot.model_copy(
                    update={
                        "captured_at": (
                            datetime.now(UTC) - timedelta(days=181)
                        ).isoformat().replace("+00:00", "Z")
                    }
                )
            }
        )

        with self.assertRaises(HTTPException) as context:
            build_backtest_trades(expired)

        self.assertEqual(context.exception.status_code, 410)
        self.assertEqual(
            context.exception.detail,
            "BACKTEST_MARKET_DATA_SNAPSHOT_EXPIRED",
        )

    def test_expired_snapshot_detail_endpoint_returns_gone(self) -> None:
        result = run_single_stock_backtest(
            self.platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
        )
        assert result.market_data_snapshot is not None
        expired = result.model_copy(
            update={
                "backtest_id": "bt-expired-market-data-snapshot-api",
                "market_data_snapshot": result.market_data_snapshot.model_copy(
                    update={
                        "captured_at": (
                            datetime.now(UTC) - timedelta(days=181)
                        ).isoformat().replace("+00:00", "Z")
                    }
                ),
            }
        )
        persist_backtest_result(expired)

        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        response = client.get(
            f"/accounts/{self.platform_account_id}/backtests/"
            f"{expired.backtest_id}/trades"
        )

        self.assertEqual(response.status_code, 410)
        self.assertEqual(
            response.json()["detail"],
            "BACKTEST_MARKET_DATA_SNAPSHOT_EXPIRED",
        )

    def test_reads_backtest_trades_and_equity_curve_endpoints(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})
        backtest_id = "bt-strat-aapl-cash-v1-aapl"

        trades_response = client.get(
            f"/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/backtests/{backtest_id}/trades"
        )
        curve_response = client.get(
            f"/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/backtests/{backtest_id}/equity-curve"
        )

        self.assertEqual(trades_response.status_code, 200)
        self.assertEqual(curve_response.status_code, 200)
        self.assertEqual(trades_response.json()[0]["backtest_id"], backtest_id)
        self.assertEqual(curve_response.json()[0]["backtest_id"], backtest_id)
        self.assertIn("ENTRY_SIGNAL_ACTIVE", trades_response.json()[0]["reason_codes"])

    def test_rejects_invalid_backtest_date_range(self) -> None:
        client = TestClient(app, headers={"Authorization": "Bearer local-test-token"})

        response = client.post(
            "/accounts/6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1/backtests",
            json={
                "strategy_version_id": "strat-aapl-cash-v1",
                "symbol": "AAPL",
                "start_date": "2025-12-31",
                "end_date": "2021-01-01",
                "initial_capital": 100000,
                "benchmark_symbol": "SPY",
            },
        )

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "BACKTEST_DATE_RANGE_INVALID")
