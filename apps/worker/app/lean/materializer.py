from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from string import Template
from typing import Any

import stakes_market_signals
from stakes_market_signals.setups import SetupParameters

from app.lean.runtime import (
    DEFAULT_LEAN_ENGINE_IMAGE,
    DEFAULT_LEAN_ENGINE_VERSION,
    DEFAULT_LEAN_WORKSPACE_ROOT,
    LeanRuntime,
)

APPROVED_STRATEGY_STATUSES = frozenset({"approved", "validated"})
SETUP_RULE_CALIBRATION = "setup_rule_calibration"
SUPPORTED_STRATEGY_TYPES = frozenset(
    {
        "single_stock_vs_cash",
        "two_stock_relative_strength_vs_cash",
        SETUP_RULE_CALIBRATION,
    }
)
TEMPLATE_DIR = Path(__file__).with_name("templates")
# The setup backtest imports these unchanged so it scores the live rules.
SIGNAL_PACKAGE_DIR = Path(stakes_market_signals.__file__).parent
VENDORED_SIGNAL_MODULES = (
    "__init__.py",
    "sessions.py",
    "regime.py",
    "setups.py",
    "outcomes.py",
)
SETUP_CALIBRATION_HISTORY_SESSIONS = 300


@dataclass(frozen=True, slots=True)
class MaterializedLeanFile:
    relative_path: str
    content: str
    sha256: str


@dataclass(frozen=True, slots=True)
class MaterializedLeanProject:
    platform_account_id: str
    strategy_version_id: str
    strategy_type: str
    spec_hash: str
    project_relative_path: str
    files: tuple[MaterializedLeanFile, ...]

    @property
    def file_map(self) -> dict[str, str]:
        return {file.relative_path: file.content for file in self.files}


def render_lean_project(
    strategy_version: Mapping[str, Any],
    *,
    runtime: LeanRuntime | None = None,
) -> MaterializedLeanProject:
    runtime = runtime or LeanRuntime(
        engine_image=DEFAULT_LEAN_ENGINE_IMAGE,
        engine_version=DEFAULT_LEAN_ENGINE_VERSION,
        workspace_root=Path(DEFAULT_LEAN_WORKSPACE_ROOT),
    )
    strategy = _normalize_strategy_version(strategy_version)
    spec_hash = _hash_json(strategy)
    project_relative_path = _project_relative_path(strategy, spec_hash)

    files = [
        _render_algorithm_file(strategy),
        *_vendored_files(strategy),
        _json_file("strategy.json", strategy),
        _json_file("project.json", _project_metadata(strategy, spec_hash, runtime)),
    ]
    manifest = _project_manifest(
        strategy=strategy,
        spec_hash=spec_hash,
        runtime=runtime,
        project_relative_path=project_relative_path,
        files=files,
    )
    files.append(_json_file("manifest.json", manifest))

    return MaterializedLeanProject(
        platform_account_id=strategy["platform_account_id"],
        strategy_version_id=strategy["strategy_version_id"],
        strategy_type=strategy["strategy_type"],
        spec_hash=spec_hash,
        project_relative_path=project_relative_path,
        files=tuple(files),
    )


def materialize_lean_project(
    strategy_version: Mapping[str, Any],
    *,
    runtime: LeanRuntime,
) -> MaterializedLeanProject:
    project = render_lean_project(strategy_version, runtime=runtime)
    project_path = runtime.projects_dir / project.project_relative_path

    for file in project.files:
        output_path = project_path / file.relative_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(file.content, encoding="utf-8")

    return project


def _normalize_strategy_version(strategy_version: Mapping[str, Any]) -> dict[str, Any]:
    strategy_type = _required_str(
        strategy_version,
        "strategy_type",
        "strategyType",
    )
    if strategy_type not in SUPPORTED_STRATEGY_TYPES:
        raise ValueError(f"Unsupported LEAN strategy type: {strategy_type}")

    status = _optional_str(strategy_version, "lifecycle_status", "lifecycleStatus")
    if status is None:
        status = _optional_str(strategy_version, "lifecycle")
    if status not in APPROVED_STRATEGY_STATUSES:
        raise ValueError("Strategy version must be approved before materialization")

    version_immutable = _optional_bool(
        strategy_version,
        "version_immutable",
        "versionImmutable",
    )
    if version_immutable is False:
        raise ValueError("Strategy version must be immutable before materialization")

    normalized: dict[str, Any] = {
        "strategy_id": _required_str(strategy_version, "strategy_id", "strategyId"),
        "strategy_version_id": _required_str(
            strategy_version,
            "strategy_version_id",
            "strategyVersionId",
        ),
        "platform_account_id": _required_str(
            strategy_version,
            "platform_account_id",
            "platformAccountId",
        ),
        "name": _required_str(strategy_version, "name"),
        "version": _required_str(strategy_version, "version"),
        "strategy_type": strategy_type,
        "lifecycle_status": status,
        "source": _optional_str(strategy_version, "source") or "MANUAL",
        "universe_symbols": _symbols(strategy_version),
        "risk_rules": _string_list(strategy_version, "risk_rules", "riskRules"),
    }

    if strategy_type != SETUP_RULE_CALIBRATION:
        normalized["cash_buffer_pct"] = _required_float(
            strategy_version,
            "cash_buffer_pct",
            "cashBufferPct",
        )
        normalized["target_cash_allocation_pct"] = _required_float(
            strategy_version,
            "target_cash_allocation_pct",
            "targetCashAllocationPct",
        )

    if strategy_type == SETUP_RULE_CALIBRATION:
        normalized.update(_setup_calibration_parameters(strategy_version))
    elif strategy_type == "single_stock_vs_cash":
        normalized.update(_single_stock_parameters(strategy_version))
    else:
        normalized.update(_two_stock_parameters(strategy_version))

    return normalized


def _single_stock_parameters(strategy_version: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "target_stock_allocation_pct": _required_float(
            strategy_version,
            "target_stock_allocation_pct",
            "targetStockAllocationPct",
        ),
        "max_stock_allocation_pct": _optional_float(
            strategy_version,
            "max_stock_allocation_pct",
            "maxStockAllocationPct",
        ),
        "entry_rule": _rule(strategy_version, "entry_rule", "entryRule"),
        "exit_rule": _rule(strategy_version, "exit_rule", "exitRule"),
        "rebalance_rule": _rule(strategy_version, "rebalance_rule", "rebalanceRule"),
    }


def _two_stock_parameters(strategy_version: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "target_stock_allocations_pct": _float_list(
            strategy_version,
            "target_stock_allocations_pct",
            "targetStockAllocationsPct",
            expected_length=2,
        ),
        "switch_rule": _rule(strategy_version, "switch_rule", "switchRule"),
        "cash_defense_rule": _rule(
            strategy_version,
            "cash_defense_rule",
            "cashDefenseRule",
        ),
        "rebalance_rule": _rule(strategy_version, "rebalance_rule", "rebalanceRule"),
    }


def _render_algorithm_file(strategy: Mapping[str, Any]) -> MaterializedLeanFile:
    if strategy["strategy_type"] == SETUP_RULE_CALIBRATION:
        template_name = "setup_rule_calibration.py.tmpl"
        substitutions = _setup_calibration_template_values(strategy)
    elif strategy["strategy_type"] == "single_stock_vs_cash":
        template_name = "single_stock_vs_cash.py.tmpl"
        substitutions = _single_stock_template_values(strategy)
    else:
        template_name = "two_stock_relative_strength_vs_cash.py.tmpl"
        substitutions = _two_stock_template_values(strategy)

    content = Template(
        (TEMPLATE_DIR / template_name).read_text(encoding="utf-8")
    ).substitute(substitutions)
    return _text_file("main.py", content)


def _single_stock_template_values(strategy: Mapping[str, Any]) -> dict[str, str]:
    symbols = _stock_symbols(strategy, expected_count=1)
    entry_rule = _as_mapping(strategy["entry_rule"], "entry_rule")
    exit_rule = _as_mapping(strategy["exit_rule"], "exit_rule")
    rebalance_rule = _as_mapping(strategy["rebalance_rule"], "rebalance_rule")

    return {
        "SYMBOL": _python_literal(symbols[0]),
        "CASH_BUFFER": _python_number(strategy["cash_buffer_pct"]),
        "TARGET_STOCK_ALLOCATION": _python_number(
            strategy["target_stock_allocation_pct"]
        ),
        "ENTRY_MOVING_AVERAGE_DAYS": _python_int(
            entry_rule["moving_average_days"],
            "entry_rule.moving_average_days",
        ),
        "EXIT_MOVING_AVERAGE_DAYS": _python_int(
            exit_rule["moving_average_days"],
            "exit_rule.moving_average_days",
        ),
        "REBALANCE_DRIFT_THRESHOLD": _python_number(
            rebalance_rule["drift_threshold_pct"],
        ),
    }


def _two_stock_template_values(strategy: Mapping[str, Any]) -> dict[str, str]:
    symbols = _stock_symbols(strategy, expected_count=2)
    target_allocations = _as_float_sequence(
        strategy["target_stock_allocations_pct"],
        "target_stock_allocations_pct",
    )
    switch_rule = _as_mapping(strategy["switch_rule"], "switch_rule")
    cash_defense_rule = _as_mapping(strategy["cash_defense_rule"], "cash_defense_rule")
    rebalance_rule = _as_mapping(strategy["rebalance_rule"], "rebalance_rule")

    return {
        "PRIMARY_SYMBOL": _python_literal(symbols[0]),
        "SECONDARY_SYMBOL": _python_literal(symbols[1]),
        "CASH_BUFFER": _python_number(strategy["cash_buffer_pct"]),
        "PRIMARY_TARGET_ALLOCATION": _python_number(target_allocations[0]),
        "SECONDARY_TARGET_ALLOCATION": _python_number(target_allocations[1]),
        "RELATIVE_STRENGTH_LOOKBACK_DAYS": _python_int(
            switch_rule["lookback_days"],
            "switch_rule.lookback_days",
        ),
        "CASH_DEFENSE_MOVING_AVERAGE_DAYS": _python_int(
            cash_defense_rule["moving_average_days"],
            "cash_defense_rule.moving_average_days",
        ),
        "REBALANCE_DRIFT_THRESHOLD": _python_number(
            rebalance_rule["drift_threshold_pct"],
        ),
    }


def _setup_calibration_parameters(
    strategy_version: Mapping[str, Any],
) -> dict[str, Any]:
    raw = _as_mapping(
        _field(strategy_version, "setup_parameters", "setupParameters"),
        "setup_parameters",
    )
    declared = {item.name: item.type for item in fields(SetupParameters)}
    unknown = sorted(set(raw) - set(declared))
    if unknown:
        raise ValueError(f"Unknown setup parameters: {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for name, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"Setup parameter {name} must be numeric")
        if declared[name] in {"int", int}:
            if not float(value).is_integer():
                raise ValueError(f"Setup parameter {name} must be an integer")
            values[name] = int(value)
        else:
            values[name] = float(value)
    start_date = _iso_date(strategy_version, "start_date", "startDate")
    end_date = _iso_date(strategy_version, "end_date", "endDate")
    if start_date >= end_date:
        raise ValueError("Setup calibration start_date must precede end_date")
    minimum_rr = _required_float(strategy_version, "minimum_rr", "minimumRr")
    if minimum_rr <= 0:
        raise ValueError("Setup calibration minimum_rr must be positive")
    return {
        "setup_parameters": asdict(SetupParameters(**values)),
        "minimum_rr": minimum_rr,
        "start_date": start_date,
        "end_date": end_date,
        "universe_id": _optional_str(strategy_version, "universe_id", "universeId"),
    }


def _setup_calibration_template_values(strategy: Mapping[str, Any]) -> dict[str, str]:
    symbols = sorted(
        symbol for symbol in strategy["universe_symbols"] if symbol != "CASH"
    )
    if not symbols:
        raise ValueError("Setup calibration universe must contain stock symbols")
    start = date.fromisoformat(strategy["start_date"])
    end = date.fromisoformat(strategy["end_date"])
    return {
        "SYMBOLS": json.dumps(symbols),
        "SETUP_PARAMETERS_JSON": _python_literal(
            json.dumps(
                strategy["setup_parameters"], sort_keys=True, separators=(",", ":")
            )
        ),
        "MINIMUM_RR": _python_number(strategy["minimum_rr"]),
        "HISTORY_SESSIONS": str(SETUP_CALIBRATION_HISTORY_SESSIONS),
        "START_YEAR": str(start.year),
        "START_MONTH": str(start.month),
        "START_DAY": str(start.day),
        "END_YEAR": str(end.year),
        "END_MONTH": str(end.month),
        "END_DAY": str(end.day),
    }


def _vendored_files(strategy: Mapping[str, Any]) -> list[MaterializedLeanFile]:
    if strategy["strategy_type"] != SETUP_RULE_CALIBRATION:
        return []
    return [
        _text_file(
            f"stakes_market_signals/{name}",
            (SIGNAL_PACKAGE_DIR / name).read_text(encoding="utf-8"),
        )
        for name in VENDORED_SIGNAL_MODULES
    ]


def _iso_date(data: Mapping[str, Any], key: str, alt_key: str) -> str:
    value = _required_str(data, key, alt_key)
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise ValueError(f"Strategy version {key} must be an ISO date") from error


def _project_metadata(
    strategy: Mapping[str, Any],
    spec_hash: str,
    runtime: LeanRuntime,
) -> dict[str, Any]:
    return {
        "algorithm-language": "Python",
        "algorithm-location": "main.py",
        "algorithm-type-name": "StakesMaterializedStrategy",
        "lean-engine-image": runtime.engine_image,
        "lean-engine-version": runtime.engine_version,
        "parameters": {
            "strategy_spec_hash": spec_hash,
            "strategy_spec_path": "strategy.json",
        },
        "strategy-version-id": strategy["strategy_version_id"],
    }


def _project_manifest(
    *,
    strategy: Mapping[str, Any],
    spec_hash: str,
    runtime: LeanRuntime,
    project_relative_path: str,
    files: Sequence[MaterializedLeanFile],
) -> dict[str, Any]:
    return {
        "artifact_type": "lean_project",
        "lean_engine_image": runtime.engine_image,
        "lean_engine_version": runtime.engine_version,
        "platform_account_id": strategy["platform_account_id"],
        "project_relative_path": project_relative_path,
        "strategy_id": strategy["strategy_id"],
        "strategy_version_id": strategy["strategy_version_id"],
        "strategy_type": strategy["strategy_type"],
        "strategy_spec_hash": spec_hash,
        "files": [
            {"path": file.relative_path, "sha256": file.sha256} for file in files
        ],
    }


def _project_relative_path(strategy: Mapping[str, Any], spec_hash: str) -> str:
    account_id = _slug(str(strategy["platform_account_id"]))
    version_id = _slug(str(strategy["strategy_version_id"]))
    return f"{account_id}/{version_id}-{spec_hash[:12]}"


def _text_file(relative_path: str, content: str) -> MaterializedLeanFile:
    if not content.endswith("\n"):
        content = f"{content}\n"
    return MaterializedLeanFile(
        relative_path=relative_path,
        content=content,
        sha256=_hash_text(content),
    )


def _json_file(relative_path: str, data: Mapping[str, Any]) -> MaterializedLeanFile:
    return _text_file(
        relative_path,
        f"{json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True)}\n",
    )


def _hash_json(data: Mapping[str, Any]) -> str:
    return _hash_text(json.dumps(data, sort_keys=True, separators=(",", ":")))


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", value.strip()).strip("-")
    if not slug:
        raise ValueError("Strategy materialization path cannot be empty")
    return slug


def _required_str(data: Mapping[str, Any], key: str, alt_key: str | None = None) -> str:
    value = _field(data, key, alt_key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Strategy version is missing {key}")
    return value.strip()


def _optional_str(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
) -> str | None:
    value = _field(data, key, alt_key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _optional_bool(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
) -> bool | None:
    value = _field(data, key, alt_key)
    return value if isinstance(value, bool) else None


def _required_float(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
) -> float:
    value = _field(data, key, alt_key)
    if not isinstance(value, int | float):
        raise ValueError(f"Strategy version is missing numeric {key}")
    return float(value)


def _optional_float(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
) -> float | None:
    value = _field(data, key, alt_key)
    return float(value) if isinstance(value, int | float) else None


def _float_list(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
    *,
    expected_length: int,
) -> list[float]:
    values = _field(data, key, alt_key)
    floats = _as_float_sequence(values, key)
    if len(floats) != expected_length:
        raise ValueError(f"Strategy version {key} must contain {expected_length} items")
    return floats


def _string_list(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
) -> list[str]:
    value = _field(data, key, alt_key)
    if value is None:
        return []
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError(f"Strategy version {key} must be a list")
    return [str(item) for item in value]


def _symbols(data: Mapping[str, Any]) -> list[str]:
    value = _field(data, "universe_symbols", "universeSymbols")
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError("Strategy version is missing universe_symbols")

    symbols = [str(symbol).strip().upper() for symbol in value if str(symbol).strip()]
    if "CASH" not in symbols:
        raise ValueError("Strategy universe must include CASH")
    return symbols


def _rule(data: Mapping[str, Any], key: str, alt_key: str) -> dict[str, Any]:
    value = _field(data, key, alt_key)
    rule = _as_mapping(value, key)
    return {
        "rule_type": _optional_str(rule, "rule_type", "ruleType"),
        "condition": _optional_str(rule, "condition"),
        "moving_average_days": _optional_int(
            rule,
            "moving_average_days",
            "movingAverageDays",
        ),
        "lookback_days": _optional_int(rule, "lookback_days", "lookbackDays"),
        "drift_threshold_pct": _optional_float(
            rule,
            "drift_threshold_pct",
            "driftThresholdPct",
        ),
    }


def _optional_int(
    data: Mapping[str, Any],
    key: str,
    alt_key: str | None = None,
) -> int | None:
    value = _field(data, key, alt_key)
    if value is None:
        return None
    if not isinstance(value, int):
        raise ValueError(f"Strategy rule {key} must be an integer")
    return value


def _field(data: Mapping[str, Any], key: str, alt_key: str | None = None) -> Any:
    if key in data:
        return data[key]
    if alt_key is not None and alt_key in data:
        return data[alt_key]
    return None


def _as_mapping(value: Any, key: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"Strategy version is missing {key}")
    return value


def _as_float_sequence(value: Any, key: str) -> list[float]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError(f"Strategy version {key} must be a numeric list")
    if not all(isinstance(item, int | float) for item in value):
        raise ValueError(f"Strategy version {key} must be a numeric list")
    return [float(item) for item in value]


def _stock_symbols(
    strategy: Mapping[str, Any],
    *,
    expected_count: int,
) -> list[str]:
    symbols = [symbol for symbol in strategy["universe_symbols"] if symbol != "CASH"]
    if len(symbols) != expected_count:
        raise ValueError(
            f"Strategy universe must contain {expected_count} stock symbols for "
            f"{strategy['strategy_type']}"
        )
    return symbols


def _python_literal(value: str) -> str:
    return json.dumps(value)


def _python_number(value: Any) -> str:
    if not isinstance(value, int | float):
        raise ValueError("Strategy template value must be numeric")
    return repr(float(value))


def _python_int(value: Any, key: str) -> str:
    if not isinstance(value, int):
        raise ValueError(f"Strategy template value {key} must be an integer")
    return str(value)
