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

    def test_worker_dockerfile_keeps_lean_metadata_without_embedding_engine(
        self,
    ) -> None:
        dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile"
        dockerfile_text = dockerfile.read_text()

        self.assertIn("ARG LEAN_ENGINE_IMAGE=quantconnect/lean:17748", dockerfile_text)
        self.assertIn("ARG LEAN_ENGINE_VERSION=17748", dockerfile_text)
        self.assertIn("FROM python:3.12-slim AS os-packages", dockerfile_text)
        self.assertIn("FROM os-packages AS runtime", dockerfile_text)
        self.assertNotIn("FROM ${LEAN_ENGINE_IMAGE}", dockerfile_text)
        self.assertIn("LEAN_WORKSPACE_ROOT=/var/lib/stakes/lean", dockerfile_text)
        self.assertIn('"${LEAN_WORKSPACE_ROOT}/projects"', dockerfile_text)
        self.assertIn('"${LEAN_WORKSPACE_ROOT}/data"', dockerfile_text)
        self.assertIn('"${LEAN_WORKSPACE_ROOT}/results"', dockerfile_text)
        self.assertIn("ENTRYPOINT []", dockerfile_text)

    def test_compute_dockerfile_owns_the_heavy_lean_engine_base(self) -> None:
        dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile.compute"
        dockerfile_text = dockerfile.read_text()

        self.assertIn(
            "ARG LEAN_ENGINE_IMAGE=quantconnect/lean:17748@sha256:",
            dockerfile_text,
        )
        self.assertIn("FROM ${LEAN_ENGINE_IMAGE} AS runtime", dockerfile_text)
        self.assertIn("WORKER_PROFILE=lean_compute", dockerfile_text)
        self.assertIn("LEAN_WORKSPACE_ROOT=/var/lib/stakes/lean", dockerfile_text)
        self.assertIn('"${LEAN_WORKSPACE_ROOT}/projects"', dockerfile_text)
        self.assertIn('"${LEAN_WORKSPACE_ROOT}/data"', dockerfile_text)
        self.assertIn('"${LEAN_WORKSPACE_ROOT}/results"', dockerfile_text)

    def test_compute_dockerfile_upgrades_os_packages_right_after_from(self) -> None:
        dockerfile = Path(__file__).resolve().parents[1] / "Dockerfile.compute"
        dockerfile_text = dockerfile.read_text()
        instructions = [
            line
            for line in dockerfile_text.splitlines()
            if line and not line.startswith((" ", "#"))
        ]

        from_index = instructions.index("FROM ${LEAN_ENGINE_IMAGE} AS runtime")
        self.assertTrue(instructions[from_index + 1].startswith("RUN "))
        self.assertIn("apt-get update", dockerfile_text)
        self.assertIn("apt-get upgrade -y --no-install-recommends", dockerfile_text)
        self.assertIn("rm -rf /var/lib/apt/lists/*", dockerfile_text)
        self.assertIn("grep -E '^(dotnet|aspnetcore|netstandard)-'", dockerfile_text)
        self.assertIn("apt-mark hold", dockerfile_text)
        self.assertLess(
            dockerfile_text.index("apt-get upgrade"),
            dockerfile_text.index("pip install"),
        )
