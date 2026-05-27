from __future__ import annotations

import unittest
from dataclasses import dataclass
from pathlib import Path

from app.lean import lean_runtime_from_settings


@dataclass(frozen=True)
class FakeSettings:
    lean_engine_image: str = "quantconnect/lean:17748"
    lean_engine_version: str = "17748"
    lean_workspace_root: str = "/var/lib/stakes/lean"


class LeanRuntimeTests(unittest.TestCase):
    def test_runtime_metadata_uses_settings(self) -> None:
        runtime = lean_runtime_from_settings(FakeSettings())

        self.assertEqual(
            runtime.metadata(),
            {
                "lean_engine_image": "quantconnect/lean:17748",
                "lean_engine_version": "17748",
                "lean_workspace_root": "/var/lib/stakes/lean",
            },
        )

    def test_runtime_workspace_paths_are_stable(self) -> None:
        runtime = lean_runtime_from_settings(FakeSettings())

        self.assertEqual(runtime.projects_dir, Path("/var/lib/stakes/lean/projects"))
        self.assertEqual(runtime.data_dir, Path("/var/lib/stakes/lean/data"))
        self.assertEqual(runtime.results_dir, Path("/var/lib/stakes/lean/results"))

    def test_worker_dockerfile_pins_lean_engine_base_image(self) -> None:
        dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
        dockerfile_text = dockerfile.read_text()

        self.assertIn("ARG LEAN_ENGINE_IMAGE=quantconnect/lean:17748", dockerfile_text)
        self.assertIn("ARG LEAN_ENGINE_VERSION=17748", dockerfile_text)
        self.assertIn("FROM ${LEAN_ENGINE_IMAGE} AS runtime", dockerfile_text)
        self.assertIn("LEAN_WORKSPACE_ROOT=/var/lib/stakes/lean", dockerfile_text)
        self.assertIn("ENTRYPOINT []", dockerfile_text)
