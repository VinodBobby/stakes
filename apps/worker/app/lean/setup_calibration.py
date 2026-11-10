"""LEAN prior for setup hit rates: the live setup rules, run by the optimizer.

The ``setup_rule_calibration`` project vendors ``stakes_market_signals`` so the
backtest proposes plans and scores outcomes with the same functions as the
live tracker. Its aggregates come back as a runtime statistic. Only the trial
whose parameters equal the versioned ``SetupParameters`` is stored, with
``source = 'backtest'``; other trials stay optimizer evidence, because
parameter changes are manual and versioned.

Executing LEAN is injected; nothing here starts a container.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any

from stakes_market_signals.outcomes import (
    BACKTEST_SOURCE,
    MINIMUM_CALIBRATION_SAMPLE,
    OUTCOME_TYPES,
    CalibrationAggregate,
)
from stakes_market_signals.setups import DEFAULT_SETUP_PARAMETERS, SetupParameters

from app.lean.materializer import (
    SETUP_RULE_CALIBRATION,
    MaterializedLeanProject,
    render_lean_project,
)
from app.lean.optimizer import (
    CalibrationBacktestResult,
    CalibrationBacktestRunner,
    CalibrationMetricConstraint,
    CalibrationParameter,
    CalibrationRunResult,
    apply_parameter_overrides,
    run_calibration_sweep,
)
from app.lean.results import lean_runtime_statistics
from app.lean.runtime import LeanRuntime
from app.plan_outcomes import SetupCalibrationWriter
from app.universes import PLATFORM_DEFAULT_UNIVERSE_ID, resolve_universe

CALIBRATION_STATISTIC = "StakesSetupCalibration"
OBJECTIVE_METRIC = "t1_before_stop_rate"
CLOSED_PLANS_METRIC = "closed_plans"
SETUP_CALIBRATION_STRATEGY_ID = "stakes-setup-rules"

LeanSetupBacktestExecutor = Callable[[MaterializedLeanProject], Mapping[str, Any]]


def setup_calibration_strategy_version(
    *,
    platform_account_id: str,
    start_date: str,
    end_date: str,
    universe_id: str = PLATFORM_DEFAULT_UNIVERSE_ID,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
    minimum_rr: float = 2.0,
) -> dict[str, Any]:
    """Strategy spec for the setup backtest over a configured universe."""

    return {
        "strategy_id": SETUP_CALIBRATION_STRATEGY_ID,
        "strategy_version_id": f"{SETUP_CALIBRATION_STRATEGY_ID}-v{parameters.version}",
        "platform_account_id": platform_account_id,
        "name": "Stakes setup rules calibration",
        "version": f"v{parameters.version}",
        "strategy_type": SETUP_RULE_CALIBRATION,
        "lifecycle": "validated",
        "source": "PLATFORM",
        "universe_id": universe_id,
        "universe_symbols": [*resolve_universe(universe_id), "CASH"],
        "setup_parameters": asdict(parameters),
        "minimum_rr": minimum_rr,
        "start_date": start_date,
        "end_date": end_date,
        "risk_rules": ["LONG_ONLY", "NO_ORDERS"],
        "version_immutable": True,
    }


def parse_setup_calibration(
    payload: Mapping[str, Any],
) -> tuple[CalibrationAggregate, ...]:
    raw = lean_runtime_statistics(payload).get(CALIBRATION_STATISTIC)
    if raw is None:
        raise ValueError("LEAN_SETUP_CALIBRATION_MISSING")
    items = json.loads(raw)
    if not isinstance(items, list):
        raise ValueError("LEAN_SETUP_CALIBRATION_INVALID")
    return tuple(aggregate_from_mapping(item) for item in items)


def aggregate_from_mapping(item: Mapping[str, Any]) -> CalibrationAggregate:
    if item.get("source") != BACKTEST_SOURCE:
        raise ValueError("LEAN_SETUP_CALIBRATION_SOURCE_INVALID")
    counts = item.get("outcome_counts") or {}
    return CalibrationAggregate(
        source=BACKTEST_SOURCE,
        setup_type=str(item["setup_type"]),
        regime_at_entry=str(item["regime_at_entry"]),
        parameters_version=int(item["parameters_version"]),
        n=int(item["n"]),
        entered_n=int(item["entered_n"]),
        fill_rate=float(item["fill_rate"]),
        t1_before_stop_rate=float(item["t1_before_stop_rate"]),
        stop_rate=float(item["stop_rate"]),
        expired_unfilled_rate=float(item["expired_unfilled_rate"]),
        horizon_expiry_rate=float(item["horizon_expiry_rate"]),
        abandoned_rate=float(item["abandoned_rate"]),
        median_mfe_pct=_optional_float(item.get("median_mfe_pct")),
        median_mae_pct=_optional_float(item.get("median_mae_pct")),
        median_mfe_r=_optional_float(item.get("median_mfe_r")),
        median_mae_r=_optional_float(item.get("median_mae_r")),
        window_start=item.get("window_start"),
        window_end=item.get("window_end"),
        outcome_counts={name: int(counts.get(name, 0)) for name in OUTCOME_TYPES},
    )


def setup_calibration_runner(
    execute: LeanSetupBacktestExecutor,
    *,
    runtime: LeanRuntime | None = None,
) -> CalibrationBacktestRunner:
    """Optimizer runner: render the project, execute it, read the aggregates."""

    def run(
        strategy_version: Mapping[str, Any],
        *,
        parameters: Mapping[str, Any],
    ) -> CalibrationBacktestResult:
        project = render_lean_project(strategy_version, runtime=runtime)
        aggregates = parse_setup_calibration(execute(project))
        closed = sum(aggregate.n for aggregate in aggregates)
        reached_t1 = sum(
            aggregate.outcome_counts.get("t1_hit", 0)
            + aggregate.outcome_counts.get("t2_hit", 0)
            for aggregate in aggregates
        )
        stopped = sum(
            aggregate.outcome_counts.get("stopped", 0) for aggregate in aggregates
        )
        return CalibrationBacktestResult(
            backtest_id=f"lean-{project.spec_hash[:16]}",
            metrics={
                CLOSED_PLANS_METRIC: closed,
                OBJECTIVE_METRIC: round(reached_t1 / closed, 4) if closed else None,
                "stop_rate": round(stopped / closed, 4) if closed else None,
                "spec_hash": project.spec_hash,
                "aggregates": [aggregate.as_dict() for aggregate in aggregates],
            },
        )

    return run


def run_setup_calibration(
    *,
    optimization_run_id: str,
    platform_account_id: str,
    execute: LeanSetupBacktestExecutor,
    start_date: str,
    end_date: str,
    universe_id: str = PLATFORM_DEFAULT_UNIVERSE_ID,
    parameters: SetupParameters = DEFAULT_SETUP_PARAMETERS,
    minimum_rr: float = 2.0,
    parameter_space: Sequence[CalibrationParameter] = (),
    runtime: LeanRuntime | None = None,
) -> tuple[dict[str, Any], CalibrationRunResult]:
    """Sweep the setup backtest; the baseline trial is always included.

    Paths in ``parameter_space`` address the spec, for example
    ``setup_parameters.pullback_rsi_min``. Without one, only the versioned
    parameters run.
    """

    strategy = setup_calibration_strategy_version(
        platform_account_id=platform_account_id,
        start_date=start_date,
        end_date=end_date,
        universe_id=universe_id,
        parameters=parameters,
        minimum_rr=minimum_rr,
    )
    space = tuple(parameter_space) or (
        CalibrationParameter(name="minimum_rr", values=(minimum_rr,)),
    )
    result = run_calibration_sweep(
        optimization_run_id=optimization_run_id,
        platform_account_id=platform_account_id,
        strategy_version=strategy,
        parameter_space=space,
        runner=setup_calibration_runner(execute, runtime=runtime),
        objective_metric=OBJECTIVE_METRIC,
        constraints=(
            CalibrationMetricConstraint(
                CLOSED_PLANS_METRIC, ">=", MINIMUM_CALIBRATION_SAMPLE
            ),
        ),
    )
    return strategy, result


def baseline_backtest_aggregates(
    strategy_version: Mapping[str, Any],
    result: CalibrationRunResult,
) -> tuple[dict[str, Any], tuple[CalibrationAggregate, ...]] | None:
    """The reference and aggregates of the trial that used the base spec."""

    baseline_hash = render_lean_project(strategy_version).spec_hash
    for trial in result.trials:
        if trial.status != "succeeded":
            continue
        trial_hash = render_lean_project(
            apply_parameter_overrides(strategy_version, trial.parameters)
        ).spec_hash
        if trial_hash != baseline_hash:
            continue
        aggregates = tuple(
            aggregate_from_mapping(item) for item in trial.metrics["aggregates"]
        )
        reference = {
            "optimization_run_id": result.optimization_run_id,
            "trial_id": trial.trial_id,
            "backtest_id": trial.backtest_id,
            "spec_hash": baseline_hash,
            "strategy_version_id": strategy_version["strategy_version_id"],
            "universe_id": strategy_version.get("universe_id"),
            "start_date": strategy_version["start_date"],
            "end_date": strategy_version["end_date"],
            "minimum_rr": strategy_version["minimum_rr"],
        }
        return reference, aggregates
    return None


def record_backtest_calibration(
    strategy_version: Mapping[str, Any],
    result: CalibrationRunResult,
    *,
    writer: SetupCalibrationWriter,
    computed_at: datetime,
) -> int:
    """Store the baseline trial's rates as ``backtest``; 0 when none succeeded."""

    baseline = baseline_backtest_aggregates(strategy_version, result)
    if baseline is None:
        return 0
    reference, aggregates = baseline
    version = int(strategy_version["setup_parameters"]["version"])
    if any(aggregate.parameters_version != version for aggregate in aggregates):
        raise ValueError("LEAN_SETUP_CALIBRATION_VERSION_MISMATCH")
    if not aggregates:
        return 0
    return writer.replace_backtest_calibration(
        aggregates, reference=reference, computed_at=computed_at
    )


def _optional_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None
