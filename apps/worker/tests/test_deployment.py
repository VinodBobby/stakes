from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import redis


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
        self.assertIn(
            "powershell -NoProfile -ExecutionPolicy Bypass -Command "
            '\"([DateTime]::UtcNow).ToString(\'yyyyMMddTHHmmssZ\')\"',
            workflow,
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
            backup_path = temp_root / "stakes_20260823T131139Z.dump"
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

    def test_rollback_rejects_mismatched_backup_pair(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            postgres_backup = temp_root / "stakes_20260823T131139Z.dump"
            redis_backup = temp_root / "stakes_20260823T131140Z.rdb"
            postgres_backup.write_text("fixture")
            redis_backup.write_text("fixture")
            environment = os.environ.copy()
            environment.update(
                {
                    "IMAGE_TAG": "known-good-sha",
                    "IMAGE_PREFIX": "ghcr.io/example/stakes",
                    "ROLLBACK_CONFIRM": "ROLLBACK",
                }
            )

            result = subprocess.run(
                [
                    "bash",
                    "infra/scripts/rollback.sh",
                    str(postgres_backup),
                    str(redis_backup),
                ],
                cwd=repo_root,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn(
                "backup timestamps must match",
                result.stderr,
            )


@unittest.skipUnless(
    os.environ.get("STAKES_RUN_REDIS_INTEGRATION") == "1",
    "set STAKES_RUN_REDIS_INTEGRATION=1 to run the Redis 7 RDB integration test",
)
class RedisRdbIntegrationTests(unittest.TestCase):
    stream_name = "stakes:stream:paper_execution"
    consumer_group = "stakes-workers"

    def setUp(self) -> None:
        if shutil.which("docker") is None:
            self.skipTest("docker is required for Redis integration tests")
        self.container_id: str | None = None
        self.redis_client: redis.Redis[str] | None = None
        self._start_redis()

    def tearDown(self) -> None:
        if self.redis_client is not None:
            self.redis_client.close()
        if self.container_id is not None:
            subprocess.run(
                ["docker", "rm", "--force", self.container_id],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def _start_redis(self, data_dir: Path | None = None) -> None:
        command = [
            "docker",
            "run",
            "--detach",
            "--publish",
            "127.0.0.1::6379",
        ]
        if data_dir is not None:
            command.extend(["--volume", f"{data_dir}:/data"])
        command.extend(["redis:7-alpine"])
        if data_dir is not None:
            command.extend(
                [
                    "redis-server",
                    "--appendonly",
                    "no",
                    "--dir",
                    "/data",
                    "--dbfilename",
                    "dump.rdb",
                ]
            )
        self.container_id = subprocess.check_output(command, text=True).strip()
        port = subprocess.check_output(
            ["docker", "port", self.container_id, "6379/tcp"],
            text=True,
        ).strip()
        self.redis_client = redis.Redis(
            host="127.0.0.1",
            port=int(port.rsplit(":", 1)[1]),
            decode_responses=True,
        )
        for _ in range(60):
            try:
                if self.redis_client.ping():
                    return
            except redis.exceptions.ConnectionError:
                time.sleep(0.1)
        self.fail("Redis 7 container did not become ready")

    def test_rdb_round_trip_preserves_stream_pel_and_legacy_lists(self) -> None:
        assert self.redis_client is not None
        self.redis_client.flushall()
        stream_entry_id = self.redis_client.xadd(
            self.stream_name,
            {"payload": "paper-job"},
        )
        self.redis_client.xgroup_create(
            self.stream_name,
            self.consumer_group,
            id="0-0",
        )
        self.redis_client.xreadgroup(
            self.consumer_group,
            "worker-1",
            {self.stream_name: ">"},
            count=1,
        )
        self.redis_client.rpush("stakes:backtest", "legacy-job")
        self.redis_client.rpush(
            "stakes:backtest:processing",
            "processing-job",
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            backup_path = temp_root / "stakes_20260823T141200Z.rdb"
            with backup_path.open("wb") as backup_file:
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        self.container_id,
                        "redis-cli",
                        "--rdb",
                        "-",
                    ],
                    check=True,
                    stdout=backup_file,
                    stderr=subprocess.PIPE,
                )

            subprocess.run(
                ["docker", "rm", "--force", self.container_id],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            self.container_id = None
            shutil.copy2(backup_path, temp_root / "dump.rdb")
            self._start_redis(temp_root)
            assert self.redis_client is not None

            self.assertEqual(
                self.redis_client.xrange(self.stream_name),
                [(stream_entry_id, {"payload": "paper-job"})],
            )
            pending = self.redis_client.xpending(
                self.stream_name,
                self.consumer_group,
            )
            self.assertEqual(pending["pending"], 1)
            self.assertEqual(
                self.redis_client.lrange("stakes:backtest", 0, -1),
                ["legacy-job"],
            )
            self.assertEqual(
                self.redis_client.lrange("stakes:backtest:processing", 0, -1),
                ["processing-job"],
            )


if __name__ == "__main__":
    unittest.main()
