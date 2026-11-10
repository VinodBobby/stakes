from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.alpaca import StaticAlpacaHistoricalBarsGateway
from app.lean import (
    BacktestReproducibilityArtifact,
    LeanRuntime,
    build_backtest_reproducibility_record,
    materialize_historical_data,
    render_lean_project,
)
from tests.test_lean_materializer import single_stock_strategy


class LeanBacktestReproducibilityTests(unittest.TestCase):
    def test_builds_run_metadata_from_project_data_runtime_and_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:18245",
                engine_version="18245",
                workspace_root=Path(tmpdir),
            )
            project = render_lean_project(single_stock_strategy(), runtime=runtime)
            data_set = materialize_historical_data(
                runtime=runtime,
                symbols=["AAPL"],
                start_date="2021-01-01",
                end_date="2025-12-31",
                gateway=StaticAlpacaHistoricalBarsGateway(),
            )

            record = build_backtest_reproducibility_record(
                project=project,
                data_set=data_set,
                runtime=runtime,
                parameters={
                    "timeframe": "1Day",
                    "initial_capital": 100000,
                    "symbol": "AAPL",
                },
            )

        metadata = record.run_metadata()
        self.assertEqual(metadata["strategy_hash"], project.spec_hash)
        self.assertEqual(metadata["data_hash"], data_set.data_hash)
        self.assertEqual(metadata["lean_engine_version"], "18245")
        self.assertEqual(metadata["parameters"]["symbol"], "AAPL")
        self.assertIn("manifest_hash", metadata["reproducibility_manifest"])
        self.assertGreaterEqual(len(record.artifacts), 5)
        data_file = data_set.files[0]
        self.assertEqual(data_file.provider, "ALPACA")
        self.assertEqual(data_file.source, "static_fixture")
        self.assertIsNone(data_file.feed)
        data_artifact = next(
            artifact
            for artifact in record.artifacts
            if artifact.artifact_type == "lean_data_file"
        )
        self.assertEqual(data_artifact.metadata["provider"], "ALPACA")
        self.assertEqual(data_artifact.metadata["source"], "static_fixture")
        self.assertIsNone(data_artifact.metadata["feed"])

    def test_reproducibility_manifest_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:18245",
                engine_version="18245",
                workspace_root=Path(tmpdir),
            )
            project = render_lean_project(single_stock_strategy(), runtime=runtime)
            data_set = materialize_historical_data(
                runtime=runtime,
                symbols=["AAPL"],
                start_date="2021-01-01",
                end_date="2025-12-31",
                gateway=StaticAlpacaHistoricalBarsGateway(),
            )

            first = build_backtest_reproducibility_record(
                project=project,
                data_set=data_set,
                runtime=runtime,
                parameters={"symbol": "AAPL", "timeframe": "1Day"},
            )
            second = build_backtest_reproducibility_record(
                project=project,
                data_set=data_set,
                runtime=runtime,
                parameters={"timeframe": "1Day", "symbol": "AAPL"},
            )

        self.assertEqual(first.manifest_hash, second.manifest_hash)
        self.assertEqual(first.manifest(), second.manifest())

    def test_includes_result_artifacts_in_manifest_and_artifact_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:18245",
                engine_version="18245",
                workspace_root=Path(tmpdir),
            )
            project = render_lean_project(single_stock_strategy(), runtime=runtime)
            data_set = materialize_historical_data(
                runtime=runtime,
                symbols=["AAPL"],
                start_date="2021-01-01",
                end_date="2025-12-31",
                gateway=StaticAlpacaHistoricalBarsGateway(),
            )

            record = build_backtest_reproducibility_record(
                project=project,
                data_set=data_set,
                runtime=runtime,
                parameters={"symbol": "AAPL"},
                result_artifacts=[
                    BacktestReproducibilityArtifact(
                        artifact_type="lean_result_json",
                        storage_path="results/run-1/result.json",
                        checksum="abc123",
                        metadata={"source": "lean"},
                    )
                ],
            )

        artifact_rows = record.artifact_rows()
        result_row = next(
            row
            for row in artifact_rows
            if row["artifact_type"] == "lean_result_json"
        )
        self.assertEqual(result_row["storage_path"], "results/run-1/result.json")
        self.assertEqual(result_row["metadata"], {"source": "lean"})
