from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.lean import LeanRuntime, materialize_lean_project, render_lean_project


def single_stock_strategy() -> dict[str, object]:
    return {
        "strategy_id": "strat-aapl-cash",
        "strategy_version_id": "strat-aapl-cash-v1",
        "platform_account_id": "platform-account-id",
        "name": "AAPL vs Cash Momentum",
        "version": "v1",
        "strategy_type": "single_stock_vs_cash",
        "lifecycle": "validated",
        "source": "AI_GENERATED",
        "universe_symbols": ["AAPL", "CASH"],
        "cash_buffer_pct": 5,
        "max_stock_allocation_pct": 95,
        "target_stock_allocation_pct": 95,
        "target_cash_allocation_pct": 5,
        "entry_rule": {
            "rule_type": "trend_following",
            "condition": "price_above_moving_average",
            "moving_average_days": 50,
        },
        "exit_rule": {
            "rule_type": "trend_following_exit",
            "condition": "price_below_moving_average",
            "moving_average_days": 50,
        },
        "rebalance_rule": {
            "rule_type": "rebalance",
            "condition": "allocation_drift_exceeds_threshold",
            "drift_threshold_pct": 5,
        },
        "risk_rules": ["NO_MARGIN", "NO_SHORTING", "CASH_BUFFER_REQUIRED"],
        "version_immutable": True,
    }


def two_stock_strategy() -> dict[str, object]:
    return {
        "strategyId": "strat-aapl-msft-cash",
        "strategyVersionId": "strat-aapl-msft-cash-v1",
        "platformAccountId": "platform-account-id",
        "name": "AAPL MSFT Relative Strength",
        "version": "v1",
        "strategyType": "two_stock_relative_strength_vs_cash",
        "lifecycleStatus": "approved",
        "source": "MANUAL",
        "universeSymbols": ["AAPL", "MSFT", "CASH"],
        "cashBufferPct": 5,
        "targetStockAllocationsPct": [50, 45],
        "targetCashAllocationPct": 5,
        "switchRule": {
            "ruleType": "relative_strength_switch",
            "condition": "primary_relative_strength_above_secondary",
            "lookbackDays": 63,
        },
        "cashDefenseRule": {
            "ruleType": "cash_defense",
            "condition": "cash_defense_price_below_moving_average",
            "movingAverageDays": 100,
        },
        "rebalanceRule": {
            "ruleType": "rebalance",
            "condition": "allocation_drift_exceeds_threshold",
            "driftThresholdPct": 5,
        },
        "riskRules": ["NO_MARGIN", "NO_SHORTING", "MAX_TWO_STOCKS_PLUS_CASH"],
        "versionImmutable": True,
    }


class LeanMaterializerTests(unittest.TestCase):
    def test_renders_single_stock_strategy_project(self) -> None:
        project = render_lean_project(single_stock_strategy())

        self.assertEqual(project.strategy_version_id, "strat-aapl-cash-v1")
        self.assertIn("main.py", project.file_map)
        self.assertIn(
            'self.AddEquity("AAPL", Resolution.Daily)',
            project.file_map["main.py"],
        )
        compile(project.file_map["main.py"], "main.py", "exec")
        self.assertIn("strategy.json", project.file_map)
        self.assertIn("manifest.json", project.file_map)

        strategy_snapshot = json.loads(project.file_map["strategy.json"])
        self.assertEqual(strategy_snapshot["strategy_type"], "single_stock_vs_cash")
        self.assertEqual(strategy_snapshot["entry_rule"]["moving_average_days"], 50)

    def test_renders_two_stock_strategy_project_from_camel_case_payload(self) -> None:
        project = render_lean_project(two_stock_strategy())

        main = project.file_map["main.py"]
        self.assertIn('"AAPL"', main)
        self.assertIn('"MSFT"', main)
        self.assertIn("self.ROC(", main)
        compile(main, "main.py", "exec")

        strategy_snapshot = json.loads(project.file_map["strategy.json"])
        self.assertEqual(
            strategy_snapshot["strategy_type"],
            "two_stock_relative_strength_vs_cash",
        )
        self.assertEqual(strategy_snapshot["switch_rule"]["lookback_days"], 63)

    def test_materializer_is_deterministic(self) -> None:
        first = render_lean_project(single_stock_strategy())
        second = render_lean_project(single_stock_strategy())

        self.assertEqual(first.spec_hash, second.spec_hash)
        self.assertEqual(first.project_relative_path, second.project_relative_path)
        self.assertEqual(first.file_map, second.file_map)

    def test_materializes_project_files_to_runtime_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:18245",
                engine_version="18245",
                workspace_root=Path(tmpdir),
            )

            project = materialize_lean_project(
                single_stock_strategy(),
                runtime=runtime,
            )

            project_path = runtime.projects_dir / project.project_relative_path
            self.assertTrue((project_path / "main.py").is_file())
            self.assertTrue((project_path / "strategy.json").is_file())
            self.assertTrue((project_path / "project.json").is_file())
            self.assertTrue((project_path / "manifest.json").is_file())

    def test_rejects_unapproved_strategy_version(self) -> None:
        strategy = single_stock_strategy()
        strategy["lifecycle"] = "draft"

        with self.assertRaisesRegex(
            ValueError,
            "approved before materialization",
        ):
            render_lean_project(strategy)
