from __future__ import annotations

import unittest
from collections.abc import Mapping
from typing import Any

from app.lean import (
    CalibrationBacktestResult,
    CalibrationMetricConstraint,
    CalibrationParameter,
    apply_parameter_overrides,
    build_parameter_sets,
    run_calibration_sweep,
)
from tests.test_lean_materializer import single_stock_strategy


class LeanCalibrationManagerTests(unittest.TestCase):
    def test_failed_trial_redacts_exception_details(self) -> None:
        def runner(
            _strategy_version: Mapping[str, Any],
            *,
            parameters: Mapping[str, Any],
        ) -> CalibrationBacktestResult:
            raise RuntimeError("api_secret=LEAKED")

        result = run_calibration_sweep(
            optimization_run_id="opt-run-failure",
            platform_account_id="platform-account-id",
            strategy_version=single_stock_strategy(),
            parameter_space=[CalibrationParameter(name="cash_buffer_pct", values=(5,))],
            runner=runner,
            objective_metric="total_return_pct",
        )

        trial = result.trials[0]
        self.assertEqual(trial.error, "Worker job failed.")
        self.assertNotIn("LEAKED", repr(trial.metrics))

    def test_grid_sweep_runs_parameter_overrides_and_selects_best(self) -> None:
        seen_strategies: list[Mapping[str, Any]] = []

        def runner(
            strategy_version: Mapping[str, Any],
            *,
            parameters: Mapping[str, Any],
        ) -> CalibrationBacktestResult:
            seen_strategies.append(strategy_version)
            moving_average_days = float(parameters["entry_rule.moving_average_days"])
            cash_buffer_pct = float(parameters["cash_buffer_pct"])
            return CalibrationBacktestResult(
                backtest_id=f"bt-{len(seen_strategies)}",
                metrics={
                    "total_return_pct": cash_buffer_pct - (moving_average_days / 100),
                    "max_drawdown_pct": -8.0,
                },
            )

        result = run_calibration_sweep(
            optimization_run_id="opt-run-1",
            platform_account_id="platform-account-id",
            strategy_version=single_stock_strategy(),
            parameter_space=[
                CalibrationParameter(
                    name="entry_rule.moving_average_days",
                    values=(20, 50),
                ),
                CalibrationParameter(name="cash_buffer_pct", values=(5, 10)),
            ],
            runner=runner,
            objective_metric="total_return_pct",
            search_method="grid",
        )

        self.assertEqual(len(result.trials), 4)
        self.assertEqual(
            seen_strategies[0]["entry_rule"]["moving_average_days"],
            20,
        )
        self.assertEqual(result.best_trial.parameters["cash_buffer_pct"], 10)
        self.assertEqual(
            result.optimization_run_update()["best_trial_id"],
            result.best_trial.trial_id,
        )
        self.assertEqual(result.trial_rows()[0]["status"], "succeeded")

    def test_random_sweep_is_deterministic_and_bounded(self) -> None:
        parameters = [
            CalibrationParameter(
                name="entry_rule.moving_average_days",
                min_value=20,
                max_value=60,
                step=10,
            ),
            CalibrationParameter(
                name="cash_buffer_pct",
                min_value=3,
                max_value=9,
                step=3,
            ),
        ]

        first = build_parameter_sets(
            parameters,
            search_method="random",
            max_trials=4,
            random_seed=42,
        )
        second = build_parameter_sets(
            parameters,
            search_method="random",
            max_trials=4,
            random_seed=42,
        )

        self.assertEqual(first, second)
        self.assertEqual(len(first), 4)
        for parameter_set in first:
            self.assertIn(
                parameter_set["entry_rule.moving_average_days"],
                {20, 30, 40, 50, 60},
            )
            self.assertIn(parameter_set["cash_buffer_pct"], {3, 6, 9})

    def test_constraints_filter_best_trial_without_failing_execution(self) -> None:
        def runner(
            _strategy_version: Mapping[str, Any],
            *,
            parameters: Mapping[str, Any],
        ) -> CalibrationBacktestResult:
            cash_buffer_pct = float(parameters["cash_buffer_pct"])
            drawdown = -20.0 if cash_buffer_pct == 10 else -8.0
            return CalibrationBacktestResult(
                metrics={
                    "total_return_pct": cash_buffer_pct,
                    "max_drawdown_pct": drawdown,
                },
            )

        result = run_calibration_sweep(
            optimization_run_id="opt-run-2",
            platform_account_id="platform-account-id",
            strategy_version=single_stock_strategy(),
            parameter_space=[
                CalibrationParameter(name="cash_buffer_pct", values=(5, 10)),
            ],
            runner=runner,
            objective_metric="total_return_pct",
            constraints=[
                CalibrationMetricConstraint(
                    metric="max_drawdown_pct",
                    operator=">=",
                    value=-10,
                )
            ],
        )

        self.assertEqual(result.best_trial.parameters, {"cash_buffer_pct": 5})
        self.assertEqual(result.trials[1].status, "succeeded")
        self.assertFalse(result.trials[1].constraints_passed)

    def test_parameter_override_does_not_mutate_source_strategy(self) -> None:
        strategy = single_stock_strategy()
        calibrated = apply_parameter_overrides(
            strategy,
            {
                "entry_rule.moving_average_days": 25,
                "rebalance_rule.drift_threshold_pct": 3,
            },
        )

        self.assertEqual(strategy["entry_rule"]["moving_average_days"], 50)
        self.assertEqual(calibrated["entry_rule"]["moving_average_days"], 25)
        self.assertEqual(calibrated["rebalance_rule"]["drift_threshold_pct"], 3)


if __name__ == "__main__":
    unittest.main()
