from __future__ import annotations

import json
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
                "if [[ \"$*\" == *\"redis-cli --rdb -\"* ]]; then "
                "printf 'redis-rdb-fixture'; fi\n"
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
                    "REDIS_BACKUP_DIR": str(temp_root / "redis-backups"),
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
            pull_index = commands.index(
                "docker compose -f infra/docker-compose.yml pull api worker"
            )
            wait_index = commands.index(
                "docker compose -f infra/docker-compose.yml up -d --wait postgres redis"
            )
            stop_index = commands.index(
                "docker compose -f infra/docker-compose.yml stop api worker"
            )
            postgres_backup_index = commands.index(
                "docker compose -f infra/docker-compose.yml "
                "exec -T postgres sh -c pg_dump -U \"$POSTGRES_USER\" "
                "-d \"$POSTGRES_DB\" --format=custom --no-owner "
                "--no-privileges"
            )
            redis_backup_index = commands.index(
                "docker compose -f infra/docker-compose.yml "
                "exec -T redis redis-cli --rdb -"
            )
            migration_index = commands.index(
                "docker compose -f infra/docker-compose.yml "
                "run --rm --no-deps api alembic upgrade head"
            )
            start_index = commands.index(
                "docker compose -f infra/docker-compose.yml up -d --wait api worker"
            )
            self.assertLess(wait_index, stop_index)
            self.assertLess(stop_index, postgres_backup_index)
            self.assertLess(postgres_backup_index, redis_backup_index)
            self.assertLess(redis_backup_index, migration_index)
            self.assertLess(migration_index, start_index)
            self.assertLess(pull_index, stop_index)
            self.assertIn(
                "docker compose -f infra/docker-compose.yml stop api worker",
                commands,
            )
            self.assertIn(
                "docker compose -f infra/docker-compose.yml up -d --wait api worker",
                commands,
            )

    def test_rollback_restores_pre_migration_backup_before_old_images_start(
        self,
    ) -> None:
        repo_root = Path(__file__).resolve().parents[3]

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            bin_dir = temp_root / "bin"
            bin_dir.mkdir()
            log_path = temp_root / "docker.log"
            backup_path = temp_root / "pre-migration.dump"
            redis_backup_path = temp_root / "stakes_20260823T131139Z.rdb"
            restored_redis_path = temp_root / "restored-redis.rdb"
            redis_snapshot = {
                "streams": {
                    "stakes:stream:paper_execution": {
                        "entries": [{"id": "1-0", "event_id": "evt-1"}],
                        "pel": [{"id": "1-0", "consumer": "worker-1"}],
                    }
                },
                "legacy_lists": {
                    "stakes:backtest": ["legacy-job-1"],
                },
                "processing_lists": {
                    "stakes:backtest:processing": ["processing-job-1"],
                },
            }
            redis_snapshot_bytes = json.dumps(
                redis_snapshot,
                sort_keys=True,
            ).encode()
            backup_path.write_text("fixture")
            redis_backup_path.write_bytes(redis_snapshot_bytes)

            (bin_dir / "doppler").write_text(
                "#!/usr/bin/env bash\n"
                "while [[ \"$1\" != \"--\" ]]; do shift; done\n"
                "shift\n"
                "exec \"$@\"\n"
            )
            (bin_dir / "docker").write_text(
                "#!/usr/bin/env bash\n"
                "printf 'docker %s\\n' \"$*\" >> \"$DEPLOY_LOG\"\n"
                "if [[ \"$*\" == *\"cp /backup/\"*\" /data/dump.rdb\"* ]]; then "
                "cp \"$REDIS_BACKUP_SOURCE\" \"$REDIS_RESTORED_PATH\"; fi\n"
            )
            for executable in bin_dir.iterdir():
                executable.chmod(0o755)

            environment = os.environ.copy()
            environment.update(
                {
                    "PATH": f"{bin_dir}:{environment['PATH']}",
                    "DEPLOY_LOG": str(log_path),
                    "IMAGE_TAG": "known-good-sha",
                    "IMAGE_PREFIX": "ghcr.io/example/stakes",
                    "DOPPLER_PROJECT": "stakes",
                    "DOPPLER_CONFIG": "prd",
                    "REQUIRE_DOPPLER": "true",
                    "ROLLBACK_CONFIRM": "ROLLBACK",
                    "POSTGRES_DB": "stakes",
                    "POSTGRES_USER": "stakes",
                    "REDIS_BACKUP_SOURCE": str(redis_backup_path),
                    "REDIS_RESTORED_PATH": str(restored_redis_path),
                }
            )

            subprocess.run(
                [
                    "bash",
                    "infra/scripts/rollback.sh",
                    str(backup_path),
                    str(redis_backup_path),
                ],
                cwd=repo_root,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )

            commands = log_path.read_text().splitlines()
            pull_index = commands.index(
                "docker compose -f infra/docker-compose.yml pull api worker"
            )
            stop_index = commands.index(
                "docker compose -f infra/docker-compose.yml stop api worker redis"
            )
            postgres_wait_index = commands.index(
                "docker compose -f infra/docker-compose.yml up -d --wait postgres"
            )
            redis_restore_index = next(
                index
                for index, command in enumerate(commands)
                if (
                    "docker compose -f infra/docker-compose.yml "
                    "run --rm --no-deps --entrypoint sh"
                ) in command
            )
            redis_wait_index = commands.index(
                "docker compose -f infra/docker-compose.yml up -d --wait redis"
            )
            restore_index = commands.index(
                "docker compose -f infra/docker-compose.yml exec -T postgres "
                "psql -U stakes -d postgres"
            )
            start_index = commands.index(
                "docker compose -f infra/docker-compose.yml up -d --wait api worker"
            )
            self.assertLess(pull_index, stop_index)
            self.assertLess(stop_index, postgres_wait_index)
            self.assertLess(postgres_wait_index, redis_restore_index)
            self.assertLess(redis_restore_index, redis_wait_index)
            self.assertLess(redis_wait_index, restore_index)
            self.assertLess(restore_index, start_index)
            self.assertFalse(any("alembic" in command for command in commands))
            self.assertEqual(
                restored_redis_path.read_bytes(),
                redis_snapshot_bytes,
            )
            self.assertEqual(
                json.loads(restored_redis_path.read_text()),
                redis_snapshot,
            )


if __name__ == "__main__":
    unittest.main()
