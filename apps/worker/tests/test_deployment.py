from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class DeploymentScriptTests(unittest.TestCase):
    def test_api_only_deploy_uses_published_worker_image_and_restarts_worker(
        self,
    ) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        workflow = (repo_root / ".github/workflows/ci.yml").read_text()
        publish_step = workflow[workflow.index("docker/build-push-action") :]
        self.assertIn(
            "if: needs.changes.outputs.server == 'true'",
            publish_step,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            bin_dir = temp_root / "bin"
            bin_dir.mkdir()
            log_path = temp_root / "docker.log"

            (bin_dir / "doppler").write_text(
                "#!/usr/bin/env bash\n"
                "while [[ \"$1\" != \"--\" ]]; do shift; done\n"
                "shift\n"
                "exec \"$@\"\n"
            )
            (bin_dir / "docker").write_text(
                "#!/usr/bin/env bash\n"
                "printf 'docker %s\\n' \"$*\" >> \"$DEPLOY_LOG\"\n"
            )
            (bin_dir / "curl").write_text("#!/usr/bin/env bash\nexit 0\n")
            for executable in bin_dir.iterdir():
                executable.chmod(0o755)

            environment = os.environ.copy()
            environment.update(
                {
                    "PATH": f"{bin_dir}:{environment['PATH']}",
                    "DEPLOY_LOG": str(log_path),
                    "DEPLOY_SERVICES": "api",
                    "IMAGE_TAG": "api-only-test",
                    "IMAGE_PREFIX": "ghcr.io/example/stakes",
                    "DOPPLER_PROJECT": "stakes",
                    "DOPPLER_CONFIG": "prd",
                    "REQUIRE_DOPPLER": "true",
                    "POSTGRES_BACKUP_DIR": str(temp_root / "backups"),
                    "SMOKE_CHECK_RETRIES": "1",
                    "SMOKE_CHECK_INTERVAL_SECONDS": "0",
                }
            )

            subprocess.run(
                ["bash", "infra/scripts/deploy.sh"],
                cwd=repo_root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )

            commands = log_path.read_text().splitlines()
            self.assertIn(
                "docker compose -f infra/docker-compose.yml stop worker",
                commands,
            )
            self.assertIn(
                "docker compose -f infra/docker-compose.yml up -d api worker",
                commands,
            )


if __name__ == "__main__":
    unittest.main()
