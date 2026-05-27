import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import DEFAULT_LEAN_WORKSPACE_ROOT, Settings

REPO_ROOT = Path(__file__).resolve().parents[3]


class LeanWorkspaceConfigTests(unittest.TestCase):
    def test_api_uses_default_lean_workspace_root(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                Settings().lean_workspace_root,
                DEFAULT_LEAN_WORKSPACE_ROOT,
            )

    def test_api_allows_lean_workspace_override(self) -> None:
        with patch.dict(
            os.environ,
            {"LEAN_WORKSPACE_ROOT": "/tmp/stakes-lean"},
            clear=True,
        ):
            self.assertEqual(Settings().lean_workspace_root, "/tmp/stakes-lean")

    def test_api_image_creates_default_workspace_path(self) -> None:
        dockerfile = (REPO_ROOT / "apps/api/Dockerfile").read_text(encoding="utf-8")

        self.assertIn("LEAN_WORKSPACE_ROOT=/var/lib/stakes/lean", dockerfile)
        self.assertIn('mkdir -p "${LEAN_WORKSPACE_ROOT}"', dockerfile)

    def test_compose_mounts_shared_lean_workspace_into_api_and_worker(self) -> None:
        compose = (REPO_ROOT / "infra/docker-compose.yml").read_text(encoding="utf-8")

        self.assertEqual(
            compose.count(
                "LEAN_WORKSPACE_ROOT: ${LEAN_WORKSPACE_ROOT:-/var/lib/stakes/lean}"
            ),
            2,
        )
        self.assertEqual(
            compose.count("lean-workspace:/var/lib/stakes/lean"),
            2,
        )
        self.assertIn("\n  lean-workspace:\n", compose)
