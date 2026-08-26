from __future__ import annotations

import copy
import hashlib
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import product
from typing import Any, Literal, Protocol

from stakes_runtime.errors import legacy_error_payload

CalibrationSearchMethod = Literal["grid", "random"]
ObjectiveDirection = Literal["maximize", "minimize"]
ConstraintOperator = Literal["<", "<=", "==", ">=", ">"]
TrialStatus = Literal["succeeded", "failed", "canceled"]


class CalibrationBacktestRunner(Protocol):
    def __call__(
        self,
        strategy_version: Mapping[str, Any],
        *,
        parameters: Mapping[str, Any],
    ) -> CalibrationBacktestResult: ...


@dataclass(frozen=True, slots=True)
class CalibrationBacktestResult:
    metrics: Mapping[str, Any]
    backtest_id: str | None = None
    status: str = "completed"


@dataclass(frozen=True, slots=True)
class CalibrationParameter:
    name: str
    values: Sequence[Any] = ()
    min_value: float | None = None
    max_value: float | None = None
    step: float | None = None

    def __post_init__(self) -> None:
        name = self.name.strip()
        if not name:
            raise ValueError("Calibration parameter name is required")
        object.__setattr__(self, "name", name)
        if isinstance(self.values, str | bytes):
            raise ValueError(f"Calibration parameter {name} values must be a list")
        object.__setattr__(self, "values", tuple(self.values))

        if self.values:
            return
        if self.min_value is None or self.max_value is None:
            raise ValueError(f"Calibration parameter {name} needs bounds or values")
        if self.min_value > self.max_value:
            raise ValueError(f"Calibration parameter {name} bounds are invalid")
        if self.step is not None and self.step <= 0:
            raise ValueError(f"Calibration parameter {name} step must be positive")

    def grid_values(self) -> tuple[Any, ...]:
        if self.values:
            return tuple(self.values)
        if self.step is None:
            raise ValueError(
                f"Calibration parameter {self.name} needs values or step for grid"
            )
        return tuple(
            _bounded_range(
                min_value=_required_number(self.min_value, self.name),
                max_value=_required_number(self.max_value, self.name),
                step=self.step,
            )
        )

    def random_value(self, rng: random.Random) -> Any:
        if self.values:
            return rng.choice(tuple(self.values))
        if self.step is not None:
            return rng.choice(self.grid_values())
        return _clean_number(
            rng.uniform(
                _required_number(self.min_value, self.name),
                _required_number(self.max_value, self.name),
            )
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": self.name}
        if self.values:
            payload["values"] = list(self.values)
        else:
            payload["min_value"] = self.min_value
            payload["max_value"] = self.max_value
            if self.step is not None:
                payload["step"] = self.step
        return payload


@dataclass(frozen=True, slots=True)
class CalibrationMetricConstraint:
    metric: str
    operator: ConstraintOperator
    value: float

    def is_satisfied(self, metrics: Mapping[str, Any]) -> bool:
        actual = _numeric_metric(metrics, self.metric)
        if actual is None:
            return False
        if self.operator == "<":
            return actual < self.value
        if self.operator == "<=":
            return actual <= self.value
        if self.operator == "==":
            return actual == self.value
        if self.operator == ">=":
            return actual >= self.value
        if self.operator == ">":
            return actual > self.value
        raise ValueError(f"Unsupported calibration constraint: {self.operator}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "operator": self.operator,
            "value": self.value,
        }


@dataclass(frozen=True, slots=True)
class CalibrationTrial:
    trial_id: str
    trial_number: int
    parameters: Mapping[str, Any]
    status: TrialStatus
    metrics: Mapping[str, Any]
    objective_value: float | None
    constraints_passed: bool
    backtest_id: str | None = None
    error: str | None = None

    def trial_row(
        self,
        *,
        optimization_run_id: str,
        platform_account_id: str,
    ) -> dict[str, Any]:
        return {
            "id": self.trial_id,
            "platform_account_id": platform_account_id,
            "optimization_run_id": optimization_run_id,
            "trial_number": self.trial_number,
            "status": self.status,
            "parameters": _stable_json_value(self.parameters),
            "metrics": _stable_json_value(self.metrics),
        }


@dataclass(frozen=True, slots=True)
class CalibrationRunResult:
    optimization_run_id: str
    platform_account_id: str
    objective_metric: str
    objective_direction: ObjectiveDirection
    search_method: CalibrationSearchMethod
    max_trials: int | None
    random_seed: int
    parameter_space: tuple[CalibrationParameter, ...]
    constraints: tuple[CalibrationMetricConstraint, ...]
    trials: tuple[CalibrationTrial, ...]

    @property
    def best_trial(self) -> CalibrationTrial | None:
        eligible = [
            trial
            for trial in self.trials
            if (
                trial.status == "succeeded"
                and trial.constraints_passed
                and trial.objective_value is not None
            )
        ]
        if not eligible:
            return None
        reverse = self.objective_direction == "maximize"
        return sorted(
            eligible,
            key=lambda trial: trial.objective_value or 0,
            reverse=reverse,
        )[0]

    def optimization_run_update(self) -> dict[str, Any]:
        best_trial = self.best_trial
        return {
            "id": self.optimization_run_id,
            "platform_account_id": self.platform_account_id,
            "status": "succeeded" if best_trial is not None else "failed",
            "objective": self.objective_metric,
            "best_trial_id": best_trial.trial_id if best_trial is not None else None,
        }

    def trial_rows(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            trial.trial_row(
                optimization_run_id=self.optimization_run_id,
                platform_account_id=self.platform_account_id,
            )
            for trial in self.trials
        )

    def parameter_space_payload(self) -> dict[str, Any]:
        return {
            "search_method": self.search_method,
            "max_trials": self.max_trials,
            "random_seed": self.random_seed,
            "objective_metric": self.objective_metric,
            "objective_direction": self.objective_direction,
            "parameters": [parameter.to_dict() for parameter in self.parameter_space],
            "constraints": [constraint.to_dict() for constraint in self.constraints],
        }


def calibration_parameters_from_space(
    parameter_space: Sequence[Mapping[str, Any]],
) -> tuple[CalibrationParameter, ...]:
    return tuple(
        CalibrationParameter(
            name=_required_str(parameter, "name"),
            values=tuple(parameter.get("values") or ()),
            min_value=_optional_float(parameter, "min_value", "min"),
            max_value=_optional_float(parameter, "max_value", "max"),
            step=_optional_float(parameter, "step"),
        )
        for parameter in parameter_space
    )


def build_parameter_sets(
    parameters: Sequence[CalibrationParameter],
    *,
    search_method: CalibrationSearchMethod,
    max_trials: int | None = None,
    random_seed: int = 0,
) -> tuple[dict[str, Any], ...]:
    specs = tuple(parameters)
    _validate_parameter_specs(specs)
    if max_trials is not None and max_trials < 1:
        raise ValueError("Calibration max_trials must be positive")

    if search_method == "grid":
        return _grid_parameter_sets(specs, max_trials=max_trials)
    if search_method == "random":
        return _random_parameter_sets(
            specs,
            max_trials=max_trials,
            random_seed=random_seed,
        )
    raise ValueError(f"Unsupported calibration search method: {search_method}")


def apply_parameter_overrides(
    strategy_version: Mapping[str, Any],
    parameters: Mapping[str, Any],
) -> dict[str, Any]:
    calibrated = copy.deepcopy(dict(strategy_version))
    for path, value in parameters.items():
        _set_path(calibrated, path, value)
    return calibrated


def run_calibration_sweep(
    *,
    optimization_run_id: str,
    platform_account_id: str,
    strategy_version: Mapping[str, Any],
    parameter_space: Sequence[CalibrationParameter],
    runner: CalibrationBacktestRunner,
    objective_metric: str,
    objective_direction: ObjectiveDirection = "maximize",
    search_method: CalibrationSearchMethod = "grid",
    max_trials: int | None = None,
    random_seed: int = 0,
    constraints: Sequence[CalibrationMetricConstraint] = (),
) -> CalibrationRunResult:
    specs = tuple(parameter_space)
    metric_constraints = tuple(constraints)
    parameter_sets = build_parameter_sets(
        specs,
        search_method=search_method,
        max_trials=max_trials,
        random_seed=random_seed,
    )
    trials = tuple(
        _run_trial(
            optimization_run_id=optimization_run_id,
            trial_number=trial_number,
            strategy_version=strategy_version,
            parameters=parameters,
            runner=runner,
            objective_metric=objective_metric,
            constraints=metric_constraints,
        )
        for trial_number, parameters in enumerate(parameter_sets, start=1)
    )
    return CalibrationRunResult(
        optimization_run_id=optimization_run_id,
        platform_account_id=platform_account_id,
        objective_metric=objective_metric,
        objective_direction=objective_direction,
        search_method=search_method,
        max_trials=max_trials,
        random_seed=random_seed,
        parameter_space=specs,
        constraints=metric_constraints,
        trials=trials,
    )


def _run_trial(
    *,
    optimization_run_id: str,
    trial_number: int,
    strategy_version: Mapping[str, Any],
    parameters: Mapping[str, Any],
    runner: CalibrationBacktestRunner,
    objective_metric: str,
    constraints: Sequence[CalibrationMetricConstraint],
) -> CalibrationTrial:
    trial_id = _trial_id(
        optimization_run_id=optimization_run_id,
        trial_number=trial_number,
        parameters=parameters,
    )
    try:
        result = runner(
            apply_parameter_overrides(strategy_version, parameters),
            parameters=parameters,
        )
    except Exception as error:
        failure = legacy_error_payload(error, retry_scheduled=False)
        return CalibrationTrial(
            trial_id=trial_id,
            trial_number=trial_number,
            parameters=_stable_json_value(parameters),
            status="failed",
            metrics={
                "error": failure["message"],
                "error_code": failure["code"],
                "error_category": failure["category"],
                "error_details": failure["details"],
                "error_type": error.__class__.__name__,
            },
            objective_value=None,
            constraints_passed=False,
            error=failure["message"],
        )

    metrics = dict(result.metrics)
    status = _trial_status(result.status)
    objective_value = (
        _numeric_metric(metrics, objective_metric) if status == "succeeded" else None
    )
    constraints_passed = all(
        constraint.is_satisfied(metrics) for constraint in constraints
    )
    if result.backtest_id is not None:
        metrics["backtest_id"] = result.backtest_id
    metrics["constraints_passed"] = constraints_passed
    metrics["objective_metric"] = objective_metric
    metrics["objective_value"] = objective_value
    if status == "succeeded" and objective_value is None:
        status = "failed"
        metrics["error"] = f"Objective metric {objective_metric} is missing"

    return CalibrationTrial(
        trial_id=trial_id,
        trial_number=trial_number,
        parameters=_stable_json_value(parameters),
        status=status,
        metrics=_stable_json_value(metrics),
        objective_value=objective_value,
        constraints_passed=constraints_passed,
        backtest_id=result.backtest_id,
        error=metrics.get("error") if isinstance(metrics.get("error"), str) else None,
    )


def _grid_parameter_sets(
    parameters: Sequence[CalibrationParameter],
    *,
    max_trials: int | None,
) -> tuple[dict[str, Any], ...]:
    parameter_sets: list[dict[str, Any]] = []
    names = [parameter.name for parameter in parameters]
    for values in product(*(parameter.grid_values() for parameter in parameters)):
        parameter_sets.append(dict(zip(names, values, strict=True)))
        if max_trials is not None and len(parameter_sets) >= max_trials:
            break
    return tuple(parameter_sets)


def _random_parameter_sets(
    parameters: Sequence[CalibrationParameter],
    *,
    max_trials: int | None,
    random_seed: int,
) -> tuple[dict[str, Any], ...]:
    if max_trials is None:
        raise ValueError("Random calibration requires max_trials")

    rng = random.Random(random_seed)
    parameter_sets: list[dict[str, Any]] = []
    seen: set[str] = set()
    attempts = 0
    max_attempts = max(max_trials * 20, 100)
    while len(parameter_sets) < max_trials and attempts < max_attempts:
        attempts += 1
        candidate = {
            parameter.name: parameter.random_value(rng) for parameter in parameters
        }
        key = _hash_json(candidate)
        if key in seen:
            continue
        seen.add(key)
        parameter_sets.append(candidate)
    return tuple(parameter_sets)


def _bounded_range(
    *,
    min_value: float,
    max_value: float,
    step: float,
) -> list[int | float]:
    values: list[int | float] = []
    current = min_value
    while current <= max_value + 1e-9:
        values.append(_clean_number(current))
        current += step
    return values


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in path.split(".") if part]
    if not parts:
        raise ValueError("Calibration parameter path is required")

    cursor = target
    for part in parts[:-1]:
        nested = cursor.get(part)
        if not isinstance(nested, Mapping):
            nested = {}
        nested_copy = copy.deepcopy(dict(nested))
        cursor[part] = nested_copy
        cursor = nested_copy
    cursor[parts[-1]] = value


def _trial_status(status: str) -> TrialStatus:
    normalized = status.strip().lower()
    if normalized in {"completed", "complete", "success", "succeeded"}:
        return "succeeded"
    if normalized in {"cancelled", "canceled"}:
        return "canceled"
    return "failed"


def _validate_parameter_specs(parameters: Sequence[CalibrationParameter]) -> None:
    if not parameters:
        raise ValueError("At least one calibration parameter is required")
    names = [parameter.name for parameter in parameters]
    if len(set(names)) != len(names):
        raise ValueError("Calibration parameter names must be unique")


def _required_str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Calibration parameter is missing {key}")
    return value.strip()


def _optional_float(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
) -> float | None:
    value = data.get(key)
    if value is None and alt_key is not None:
        value = data.get(alt_key)
    if value is None:
        return None
    return _required_number(value, key)


def _required_number(value: Any, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"Calibration parameter {key} must be numeric")
    return float(value)


def _numeric_metric(metrics: Mapping[str, Any], metric: str) -> float | None:
    value = metrics.get(metric)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _clean_number(value: float) -> int | float:
    rounded = round(value, 10)
    return int(rounded) if rounded.is_integer() else rounded


def _trial_id(
    *,
    optimization_run_id: str,
    trial_number: int,
    parameters: Mapping[str, Any],
) -> str:
    digest = _hash_json(
        {
            "optimization_run_id": optimization_run_id,
            "parameters": parameters,
            "trial_number": trial_number,
        }
    )[:16]
    return f"opttr-{digest}"


def _stable_json_value(value: Any) -> Any:
    return json.loads(json.dumps(value, sort_keys=True, separators=(",", ":")))


def _hash_json(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
