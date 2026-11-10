from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "lean-base-security.yml"
IGNORE_FILE = REPO_ROOT / ".trivyignore.yaml"
FOUNDATION_PATH_PREFIXES = ("opt/miniconda3/", "root/ibgateway/", "Lean/")
FOUNDATION_PURL_TYPES = ("pkg:pypi/", "pkg:maven/", "pkg:nuget/")


def _ignore_entries(text: str) -> list[str]:
    return [
        "- id:" + chunk for chunk in re.split(r"^  - id:", text, flags=re.MULTILINE)[1:]
    ]


def _list_field(entry: str, name: str) -> list[str]:
    match = re.search(rf"^    {name}:\n((?:      - .*\n?)+)", entry, flags=re.MULTILINE)
    if match is None:
        return []
    return [
        line.removeprefix("      - ").strip('"') for line in match.group(1).splitlines()
    ]


class LeanBaseSecurityWorkflowTests(unittest.TestCase):
    def test_workflow_scans_the_built_compute_image(self) -> None:
        workflow = WORKFLOW.read_text()

        self.assertIn("--file apps/worker/Dockerfile.compute", workflow)
        self.assertIn('--tag "${LEAN_COMPUTE_IMAGE}"', workflow)
        self.assertIn(
            'docker tag "${LEAN_COMPUTE_IMAGE}" "${AUDIT_REGISTRY_IMAGE}"', workflow
        )
        self.assertIn("AUDIT_REGISTRY_IMAGE: 127.0.0.1:5000/", workflow)
        self.assertIn("image-ref: ${{ env.AUDIT_REGISTRY_IMAGE }}", workflow)
        self.assertIn("*@sha256:*", workflow)
        self.assertIn("trivyignores: .trivyignore.yaml", workflow)
        self.assertIn("df -h", workflow)
        for setting in (
            "version: v0.70.0",
            "severity: CRITICAL,HIGH",
            "ignore-unfixed: true",
            "exit-code: 1",
        ):
            self.assertIn(setting, workflow)

    def test_workflow_runs_on_pull_requests_touching_the_audit_inputs(self) -> None:
        workflow = WORKFLOW.read_text()

        self.assertIn("schedule:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("pull_request:", workflow)
        for path in (
            "apps/worker/Dockerfile.compute",
            ".github/workflows/lean-base-security.yml",
            ".trivyignore.yaml",
        ):
            self.assertIn(f"      - {path}\n", workflow)


class TrivyIgnoreFileTests(unittest.TestCase):
    def test_every_entry_is_scoped_expiring_and_tracked(self) -> None:
        entries = _ignore_entries(IGNORE_FILE.read_text())

        self.assertTrue(entries)
        for entry in entries:
            with self.subTest(entry=entry.splitlines()[0]):
                self.assertRegex(entry, r"^- id: (CVE|GHSA)-[0-9A-Za-z-]+\n")
                self.assertIn("    expired_at: 2027-02-10\n", entry)
                self.assertIn("Plane STAKES-64", entry)
                self.assertTrue(_list_field(entry, "purls"))
                self.assertTrue(_list_field(entry, "paths"))
                if any(
                    purl.startswith("pkg:nuget/")
                    for purl in _list_field(entry, "purls")
                ):
                    self.assertIn("ships in the upstream LEAN engine build", entry)
                else:
                    self.assertIn(
                        "ships in the upstream quantconnect/lean:foundation base",
                        entry,
                    )

    def test_entries_never_ignore_os_packages(self) -> None:
        text = IGNORE_FILE.read_text()

        self.assertNotIn("pkg:deb/", text)
        for entry in _ignore_entries(text):
            with self.subTest(entry=entry.splitlines()[0]):
                for purl in _list_field(entry, "purls"):
                    self.assertTrue(purl.startswith(FOUNDATION_PURL_TYPES), purl)
                for path in _list_field(entry, "paths"):
                    self.assertTrue(path.startswith(FOUNDATION_PATH_PREFIXES), path)


if __name__ == "__main__":
    unittest.main()
