from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.lean.data import MaterializedLeanDataSet
from app.lean.materializer import MaterializedLeanProject
from app.lean.runtime import LeanRuntime


@dataclass(frozen=True, slots=True)
class BacktestReproducibilityArtifact:
    artifact_type: str
    storage_path: str
    checksum: str
    metadata: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_type": self.artifact_type,
            "storage_path": self.storage_path,
            "checksum": self.checksum,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class BacktestReproducibilityRecord:
    strategy_hash: str
    data_hash: str
    lean_engine_version: str
    parameters: Mapping[str, Any]
    manifest_hash: str
    artifacts: tuple[BacktestReproducibilityArtifact, ...]

    def run_metadata(self) -> dict[str, Any]:
        return {
            "strategy_hash": self.strategy_hash,
            "data_hash": self.data_hash,
            "lean_engine_version": self.lean_engine_version,
            "parameters": _stable_json_value(self.parameters),
            "reproducibility_manifest": self.manifest(),
        }

    def manifest(self) -> dict[str, Any]:
        return {
            "manifest_hash": self.manifest_hash,
            "strategy_hash": self.strategy_hash,
            "data_hash": self.data_hash,
            "lean_engine_version": self.lean_engine_version,
            "parameters": _stable_json_value(self.parameters),
            "artifacts": [artifact.to_dict() for artifact in self.artifacts],
        }

    def artifact_rows(self) -> tuple[dict[str, Any], ...]:
        return tuple(artifact.to_dict() for artifact in self.artifacts)


def build_backtest_reproducibility_record(
    *,
    project: MaterializedLeanProject,
    data_set: MaterializedLeanDataSet,
    runtime: LeanRuntime,
    parameters: Mapping[str, Any],
    result_artifacts: Sequence[BacktestReproducibilityArtifact] = (),
) -> BacktestReproducibilityRecord:
    artifacts = (
        *_project_artifacts(project),
        *_data_artifacts(data_set),
        *_sorted_artifacts(result_artifacts),
    )
    manifest_payload = {
        "strategy_hash": project.spec_hash,
        "data_hash": data_set.data_hash,
        "lean_engine_version": runtime.engine_version,
        "parameters": _stable_json_value(parameters),
        "artifacts": [artifact.to_dict() for artifact in artifacts],
    }
    return BacktestReproducibilityRecord(
        strategy_hash=project.spec_hash,
        data_hash=data_set.data_hash,
        lean_engine_version=runtime.engine_version,
        parameters=_stable_json_value(parameters),
        manifest_hash=_hash_json(manifest_payload),
        artifacts=artifacts,
    )


def _project_artifacts(
    project: MaterializedLeanProject,
) -> tuple[BacktestReproducibilityArtifact, ...]:
    artifacts = [
        BacktestReproducibilityArtifact(
            artifact_type="lean_project_file",
            storage_path=(
                f"projects/{project.project_relative_path}/{file.relative_path}"
            ),
            checksum=file.sha256,
            metadata={
                "relative_path": file.relative_path,
                "strategy_type": project.strategy_type,
                "strategy_version_id": project.strategy_version_id,
            },
        )
        for file in project.files
    ]
    return tuple(sorted(artifacts, key=lambda artifact: artifact.storage_path))


def _data_artifacts(
    data_set: MaterializedLeanDataSet,
) -> tuple[BacktestReproducibilityArtifact, ...]:
    artifacts = [
        BacktestReproducibilityArtifact(
            artifact_type="lean_data_file",
            storage_path=f"data/{file.relative_path}",
            checksum=file.sha256,
            metadata={
                "adjustment": data_set.adjustment,
                "end_date": data_set.end_date,
                "feed": file.feed,
                "provider": file.provider,
                "request_id": file.request_id,
                "row_count": file.row_count,
                "source": file.source,
                "start_date": data_set.start_date,
                "symbol": file.symbol,
                "timeframe": file.timeframe,
                "zip_entry_name": file.zip_entry_name,
            },
        )
        for file in data_set.files
    ]
    return tuple(sorted(artifacts, key=lambda artifact: artifact.storage_path))


def _sorted_artifacts(
    artifacts: Sequence[BacktestReproducibilityArtifact],
) -> tuple[BacktestReproducibilityArtifact, ...]:
    return tuple(sorted(artifacts, key=lambda artifact: artifact.storage_path))


def _stable_json_value(value: Mapping[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(value, sort_keys=True, separators=(",", ":")))


def _hash_json(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
