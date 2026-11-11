from __future__ import annotations

import ast
import json
import runpy
import sys
import tempfile
import types
import unittest
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import stakes_market_signals
from app.lean import CalibrationParameter, render_lean_project
from app.lean.materializer import MaterializedLeanProject
from app.lean.setup_calibration import (
    CALIBRATION_STATISTIC,
    baseline_backtest_aggregates,
    parse_setup_calibration,
    record_backtest_calibration,
    run_setup_calibration,
    setup_calibration_strategy_version,
)
from app.plan_outcomes import MemoryPlanOutcomeRepository
from stakes_market_signals import DailyBar
from stakes_market_signals.outcomes import calibration_for_trade_call
from stakes_market_signals.setup_fixtures import breakout_base_bars
from stakes_market_signals.setups import DEFAULT_SETUP_PARAMETERS

ACCOUNT = "platform-account-id"
NOW = datetime(2026, 11, 10, 22, 0, tzinfo=UTC)
VENDORED = ("__init__.py", "sessions.py", "regime.py", "setups.py", "outcomes.py")


def strategy(**overrides: object) -> dict[str, Any]:
    spec = setup_calibration_strategy_version(
        platform_account_id=ACCOUNT, start_date="2021-01-04", end_date="2025-12-31"
    )
    spec.update(overrides)
    return spec


def weekdays(count: int, start: date = date(2024, 1, 2)) -> list[str]:
    days: list[str] = []
    current = start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current.isoformat())
        current += timedelta(days=1)
    return days


def synthetic_bars() -> list[DailyBar]:
    """A breakout base followed by a steady advance through its targets."""

    dates = weekdays(90)
    bars = breakout_base_bars(dates[:60])
    close = bars[-1].close
    for day in dates[60:]:
        close += 1.2
        bars.append(
            DailyBar(day, close - 0.5, close + 0.6, close - 0.8, close, 900_000)
        )
    return bars


class _Symbol:
    def __init__(self, ticker: str) -> None:
        self.Value = ticker


class _Security:
    def __init__(self, ticker: str) -> None:
        self.Symbol = _Symbol(ticker)


class _Bars(dict):
    def ContainsKey(self, key: object) -> bool:  # noqa: N802
        return key in self


class _TradeBar:
    def __init__(self, bar: DailyBar) -> None:
        self.Time = datetime.fromisoformat(f"{bar.session_date}T00:00:00")
        self.Open, self.High, self.Low, self.Close = (
            bar.open,
            bar.high,
            bar.low,
            bar.close,
        )
        self.Volume = bar.volume


class _Slice:
    def __init__(self, bars: Mapping[object, _TradeBar]) -> None:
        self.Bars = _Bars(bars)


class _QCAlgorithm:
    """Records configuration; it has no order methods, so orders would fail."""

    def __init__(self) -> None:
        self.runtime_statistics: dict[str, str] = {}
        self.dates: list[tuple[int, int, int]] = []

    def SetStartDate(self, year: int, month: int, day: int) -> None:  # noqa: N802
        self.dates.append((year, month, day))

    def SetEndDate(self, year: int, month: int, day: int) -> None:  # noqa: N802
        self.dates.append((year, month, day))

    def SetCash(self, cash: int) -> None:  # noqa: N802
        self.cash = cash

    def AddEquity(self, ticker: str, resolution: str) -> _Security:  # noqa: N802
        return _Security(ticker)

    def SetRuntimeStatistic(self, name: str, value: str) -> None:  # noqa: N802
        self.runtime_statistics[name] = value


def fake_lean_module() -> types.ModuleType:
    module = types.ModuleType("AlgorithmImports")
    module.QCAlgorithm = _QCAlgorithm  # type: ignore[attr-defined]
    module.Resolution = types.SimpleNamespace(Daily="Daily")  # type: ignore[attr-defined]
    module.__all__ = ["QCAlgorithm", "Resolution"]  # type: ignore[attr-defined]
    return module


def run_project(
    project: MaterializedLeanProject,
    series: Mapping[str, Sequence[DailyBar]],
) -> _QCAlgorithm:
    """Execute the generated algorithm against an in-process LEAN stand-in.

    The project directory is the only source of ``stakes_market_signals``
    while it loads, as in a LEAN container.
    """

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for file in project.files:
            path = root / file.relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(file.content, encoding="utf-8")
        installed = {
            name: module
            for name, module in sys.modules.items()
            if name.split(".")[0] == "stakes_market_signals"
        }
        previous = sys.modules.get("AlgorithmImports")
        for name in installed:
            del sys.modules[name]
        sys.modules["AlgorithmImports"] = fake_lean_module()
        sys.path.insert(0, str(root))
        try:
            namespace = runpy.run_path(str(root / "main.py"))
            loaded_from = Path(sys.modules["stakes_market_signals.outcomes"].__file__)
            if root not in loaded_from.parents:
                raise AssertionError(f"Loaded the installed package: {loaded_from}")
        finally:
            sys.path.remove(str(root))
            for name in [
                name
                for name in sys.modules
                if name.split(".")[0] == "stakes_market_signals"
            ]:
                del sys.modules[name]
            sys.modules.update(installed)
            if previous is None:
                sys.modules.pop("AlgorithmImports", None)
            else:
                sys.modules["AlgorithmImports"] = previous
    algorithm = namespace["StakesMaterializedStrategy"]()
    algorithm.Initialize()
    sessions = sorted({bar.session_date for bars in series.values() for bar in bars})
    by_day = {
        ticker: {bar.session_date: bar for bar in bars}
        for ticker, bars in series.items()
    }
    for session in sessions:
        algorithm.OnData(
            _Slice(
                {
                    algorithm.symbols[ticker]: _TradeBar(bars[session])
                    for ticker, bars in by_day.items()
                    if session in bars
                }
            )
        )
    algorithm.OnEndOfAlgorithm()
    return algorithm


def fake_executor(seen: list[MaterializedLeanProject]):
    def execute(project: MaterializedLeanProject) -> Mapping[str, Any]:
        seen.append(project)
        algorithm = run_project(project, {"AAPL": synthetic_bars()})
        return {"Result": {"RuntimeStatistics": algorithm.runtime_statistics}}

    return execute


class SetupRuleTemplateTests(unittest.TestCase):
    def test_rendering_is_deterministic_and_vendors_the_live_rules(self) -> None:
        first = render_lean_project(strategy())
        second = render_lean_project(strategy())

        self.assertEqual(first.files, second.files)
        self.assertEqual(first.spec_hash, second.spec_hash)
        self.assertEqual(
            [file.relative_path for file in first.files],
            [
                "main.py",
                *(f"stakes_market_signals/{name}" for name in VENDORED),
                "strategy.json",
                "project.json",
                "manifest.json",
            ],
        )
        package = Path(stakes_market_signals.__file__).parent
        files = first.file_map
        for name in VENDORED:
            with self.subTest(module=name):
                self.assertEqual(
                    files[f"stakes_market_signals/{name}"],
                    (package / name).read_text(encoding="utf-8"),
                )
        manifest = json.loads(files["manifest.json"])
        self.assertEqual(
            {item["path"] for item in manifest["files"]},
            {file.relative_path for file in first.files[:-1]},
        )
        compile(files["main.py"], "main.py", "exec")

    def test_vendored_modules_import_only_vendored_package_modules(self) -> None:
        files = render_lean_project(strategy()).file_map
        vendored = {name.removesuffix(".py") for name in VENDORED} - {"__init__"}
        sources = {
            path: content
            for path, content in files.items()
            if path == "main.py" or path.startswith("stakes_market_signals/")
        }

        for path, content in sources.items():
            for node in ast.walk(ast.parse(content)):
                if not isinstance(node, ast.ImportFrom | ast.Import):
                    continue
                names = (
                    [node.module or ""]
                    if isinstance(node, ast.ImportFrom)
                    else [alias.name for alias in node.names]
                )
                for name in names:
                    if not name.startswith("stakes_market_signals."):
                        continue
                    with self.subTest(path=path, module=name):
                        self.assertIn(name.split(".", 1)[1], vendored)

    def test_template_embeds_parameters_universe_and_dates(self) -> None:
        main = render_lean_project(strategy()).file_map["main.py"]
        spec = json.loads(render_lean_project(strategy()).file_map["strategy.json"])

        self.assertNotIn("$", main)
        self.assertIn('"AAPL"', main)
        self.assertNotIn('"CASH"', main.split("SETUP_PARAMETERS")[0])
        self.assertIn("self.SetStartDate(2021, 1, 4)", main)
        self.assertIn("self.SetEndDate(2025, 12, 31)", main)
        self.assertIn("MINIMUM_RR = 2.0", main)
        self.assertEqual(spec["setup_parameters"], asdict(DEFAULT_SETUP_PARAMETERS))
        self.assertNotIn("SetHoldings", main)
        self.assertNotIn("MarketOrder", main)

    def test_parameter_overrides_change_the_spec(self) -> None:
        base = render_lean_project(strategy())
        changed = render_lean_project(
            strategy(
                setup_parameters={
                    **asdict(DEFAULT_SETUP_PARAMETERS),
                    "pullback_rsi_min": 35,
                }
            )
        )

        self.assertNotEqual(base.spec_hash, changed.spec_hash)
        self.assertIn('\\"pullback_rsi_min\\":35.0', changed.file_map["main.py"])

    def test_invalid_specs_are_rejected(self) -> None:
        for overrides in (
            {"setup_parameters": {"unknown_threshold": 1}},
            {"setup_parameters": {"base_min_sessions": 15.5}},
            {"setup_parameters": {"pullback_rsi_min": "40"}},
            {"start_date": "2026-01-01", "end_date": "2025-01-01"},
            {"end_date": "12/31/2025"},
            {"minimum_rr": 0},
            {"lifecycle": "draft"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    render_lean_project(strategy(**overrides))

    def test_generated_algorithm_scores_plans_without_orders(self) -> None:
        algorithm = run_project(
            render_lean_project(strategy()), {"AAPL": synthetic_bars()}
        )

        aggregates = parse_setup_calibration(
            {"RuntimeStatistics": algorithm.runtime_statistics}
        )
        self.assertTrue(aggregates)
        self.assertEqual({item.source for item in aggregates}, {"backtest"})
        self.assertEqual(
            {item.regime_at_entry for item in aggregates}, {"not_configured"}
        )
        self.assertEqual(
            sum(item.n for item in aggregates),
            int(algorithm.runtime_statistics["StakesSetupOutcomes"]),
        )
        self.assertEqual(algorithm.dates, [(2021, 1, 4), (2025, 12, 31)])

    def test_missing_statistic_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "LEAN_SETUP_CALIBRATION_MISSING"):
            parse_setup_calibration({"RuntimeStatistics": {}})


class SetupCalibrationOptimizerTests(unittest.TestCase):
    def test_sweep_stores_only_the_baseline_trial_as_backtest(self) -> None:
        seen: list[MaterializedLeanProject] = []
        spec, result = run_setup_calibration(
            optimization_run_id="opt-setup-1",
            platform_account_id=ACCOUNT,
            execute=fake_executor(seen),
            start_date="2021-01-04",
            end_date="2025-12-31",
            parameter_space=[
                CalibrationParameter(
                    name="setup_parameters.pullback_rsi_min", values=(35.0, 40.0)
                )
            ],
        )

        self.assertEqual(len(result.trials), 2)
        self.assertEqual(len({project.spec_hash for project in seen}), 2)
        self.assertTrue(all(trial.status == "succeeded" for trial in result.trials))
        self.assertIn("t1_before_stop_rate", result.trials[0].metrics)
        reference, aggregates = baseline_backtest_aggregates(spec, result)
        self.assertEqual(reference["trial_id"], result.trials[1].trial_id)
        self.assertEqual(reference["spec_hash"], render_lean_project(spec).spec_hash)

        store = MemoryPlanOutcomeRepository()
        store.calibration["live"] = {
            "source": "live",
            "platform_account_id": ACCOUNT,
            "parameters_version": 1,
        }
        written = record_backtest_calibration(
            spec, result, writer=store, computed_at=NOW
        )

        backtest = [
            row for row in store.calibration.values() if row["source"] == "backtest"
        ]
        self.assertEqual(written, len(aggregates))
        self.assertEqual(len(backtest), len(aggregates))
        self.assertTrue(all(row["platform_account_id"] is None for row in backtest))
        self.assertTrue(
            all(
                row["backtest_reference"]["optimization_run_id"] == "opt-setup-1"
                for row in backtest
            )
        )
        self.assertIn("live", store.calibration)

    def test_failed_baseline_writes_nothing(self) -> None:
        spec, result = run_setup_calibration(
            optimization_run_id="opt-setup-2",
            platform_account_id=ACCOUNT,
            execute=lambda project: {"RuntimeStatistics": {}},
            start_date="2021-01-04",
            end_date="2025-12-31",
        )

        self.assertEqual(result.trials[0].status, "failed")
        store = MemoryPlanOutcomeRepository()
        self.assertEqual(
            record_backtest_calibration(spec, result, writer=store, computed_at=NOW),
            0,
        )
        self.assertEqual(store.calibration, {})

    def test_backtest_rates_reach_trade_calls_only_at_the_minimum_sample(
        self,
    ) -> None:
        spec, result = run_setup_calibration(
            optimization_run_id="opt-setup-3",
            platform_account_id=ACCOUNT,
            execute=fake_executor([]),
            start_date="2021-01-04",
            end_date="2025-12-31",
        )
        _, aggregates = baseline_backtest_aggregates(spec, result)
        small = aggregates[0]

        self.assertLess(small.entered_n, 50)
        result_dict = calibration_for_trade_call(
            aggregates,
            setup_type=small.setup_type,
            regime=small.regime_at_entry,
            parameters_version=small.parameters_version,
        )
        self.assertIsNotNone(result_dict)
        self.assertEqual(result_dict.get("status"), "unavailable")
        self.assertEqual(result_dict.get("reason"), "BACKTEST_SAMPLE_BELOW_MINIMUM")
        self.assertFalse(result.trials[0].constraints_passed)


class CalibrationStatisticShapeTests(unittest.TestCase):
    def test_statistic_rejects_live_rows(self) -> None:
        payload = {
            "RuntimeStatistics": {
                CALIBRATION_STATISTIC: json.dumps([{"source": "live"}])
            }
        }

        with self.assertRaisesRegex(ValueError, "SOURCE_INVALID"):
            parse_setup_calibration(payload)


if __name__ == "__main__":
    unittest.main()
