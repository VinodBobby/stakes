from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from app.alpaca import AlpacaBarRecord, StaticAlpacaHistoricalBarsGateway
from app.lean import LeanRuntime, materialize_historical_data


class LeanHistoricalDataMaterializerTests(unittest.TestCase):
    def test_materializes_static_daily_bars_to_lean_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:17748",
                engine_version="17748",
                workspace_root=Path(tmpdir),
            )

            dataset = materialize_historical_data(
                runtime=runtime,
                symbols=["AAPL"],
                start_date="2021-01-01",
                end_date="2025-12-31",
                gateway=StaticAlpacaHistoricalBarsGateway(),
            )

            self.assertEqual(dataset.symbols, ("AAPL",))
            self.assertEqual(
                dataset.files[0].relative_path,
                "equity/usa/daily/aapl.zip",
            )
            zip_path = runtime.data_dir / dataset.files[0].relative_path
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path) as archive:
                self.assertEqual(archive.namelist(), ["aapl.csv"])
                rows = archive.read("aapl.csv").decode("utf-8").splitlines()

            self.assertEqual(
                rows[0],
                "20210104 21:00,1294100,1294100,1294100,1294100,0",
            )
            self.assertEqual(dataset.files[0].row_count, 6)

    def test_materializes_multiple_symbols_with_deterministic_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:17748",
                engine_version="17748",
                workspace_root=Path(tmpdir),
            )

            first = materialize_historical_data(
                runtime=runtime,
                symbols=["SPY", "AAPL"],
                start_date="2021-01-01",
                end_date="2025-12-31",
                gateway=StaticAlpacaHistoricalBarsGateway(),
            )
            second = materialize_historical_data(
                runtime=runtime,
                symbols=["AAPL", "SPY"],
                start_date="2021-01-01",
                end_date="2025-12-31",
                gateway=StaticAlpacaHistoricalBarsGateway(),
            )

            self.assertEqual(first.symbols, ("AAPL", "SPY"))
            self.assertEqual(first.data_hash, second.data_hash)
            self.assertEqual(
                [file.relative_path for file in first.files],
                ["equity/usa/daily/aapl.zip", "equity/usa/daily/spy.zip"],
            )

    def test_supports_hourly_lean_output_path(self) -> None:
        gateway = StaticAlpacaHistoricalBarsGateway(
            {
                "AAPL": [
                    AlpacaBarRecord(
                        symbol="AAPL",
                        timestamp="2025-01-02T14:30:00Z",
                        open=240,
                        high=244,
                        low=239.5,
                        close=243.85,
                        volume=1200,
                    )
                ]
            }
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:17748",
                engine_version="17748",
                workspace_root=Path(tmpdir),
            )

            dataset = materialize_historical_data(
                runtime=runtime,
                symbols=["AAPL"],
                start_date="2025-01-02",
                end_date="2025-01-02",
                timeframe="1Hour",
                gateway=gateway,
            )

            self.assertEqual(dataset.files[0].relative_path, "equity/usa/hour/aapl.zip")
            zip_path = runtime.data_dir / dataset.files[0].relative_path
            with zipfile.ZipFile(zip_path) as archive:
                rows = archive.read("aapl.csv").decode("utf-8").splitlines()
            self.assertEqual(
                rows,
                ["20250102 14:30,2400000,2440000,2395000,2438500,1200"],
            )

    def test_rejects_unsupported_timeframe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:17748",
                engine_version="17748",
                workspace_root=Path(tmpdir),
            )

            with self.assertRaisesRegex(ValueError, "Unsupported LEAN"):
                materialize_historical_data(
                    runtime=runtime,
                    symbols=["AAPL"],
                    start_date="2021-01-01",
                    end_date="2025-12-31",
                    timeframe="5Minute",
                )

    def test_rejects_empty_bar_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            runtime = LeanRuntime(
                engine_image="quantconnect/lean:17748",
                engine_version="17748",
                workspace_root=Path(tmpdir),
            )

            with self.assertRaisesRegex(ValueError, "No historical bars"):
                materialize_historical_data(
                    runtime=runtime,
                    symbols=["AAPL"],
                    start_date="2030-01-01",
                    end_date="2030-12-31",
                    gateway=StaticAlpacaHistoricalBarsGateway(),
                )
