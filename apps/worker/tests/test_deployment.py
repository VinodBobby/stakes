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
    def test_caddy_healthcheck_does_not_follow_public_https_redirects(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        compose = (repo_root / "infra/docker-compose.yml").read_text()
        production_compose = (
            repo_root / "infra/docker-compose.production.yml"
        ).read_text()
        caddyfile = (repo_root / "infra/caddy/Caddyfile").read_text()
        linux_deploy = (repo_root / "infra/scripts/deploy.sh").read_text()
        windows_deploy = (repo_root / "infra/scripts/deploy.ps1").read_text()

        self.assertIn("http://127.0.0.1:2019/config/", compose)
        self.assertNotIn("wget --header='Host:", compose)
        self.assertIn("{$API_HOSTNAME}", caddyfile)
        self.assertIn(
            "API_HOSTNAME: ${API_HOSTNAME:?API_HOSTNAME is required in production}",
            production_compose,
        )
        self.assertIn(
            'API_HOST_HEADER="${API_HOST_HEADER:-${API_HOSTNAME}}"',
            linux_deploy,
        )
        self.assertIn(
            '$apiHostname = Normalize-ApiHostname (Require-Env "API_HOSTNAME")',
            windows_deploy,
        )
        self.assertIn(
            'Get-EnvOrDefault "API_HOST_HEADER" $apiHostname',
            windows_deploy,
        )
        self.assertIn("function Normalize-ApiHostname", windows_deploy)
        self.assertIn('$env:API_HOSTNAME = Normalize-ApiHostname', windows_deploy)
        self.assertIn(
            'Normalize-ApiHostname (Get-EnvOrDefault "API_HOST_HEADER" $apiHostname)',
            windows_deploy,
        )
        self.assertIn(
            'Get-EnvOrDefault "API_BASE_URL" "http://localhost:8000"',
            windows_deploy,
        )

    def test_windows_compose_capture_tolerates_native_stderr_progress(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        script = (repo_root / "infra/scripts/deploy.ps1").read_text()
        capture_function = script[
            script.index("function Invoke-ComposeCapture") :
            script.index("function Get-DatabaseUser")
        ]

        self.assertIn(
            '$nativeErrorActionPreference = $ErrorActionPreference',
            capture_function,
        )
        self.assertIn('$ErrorActionPreference = "Continue"', capture_function)
        self.assertIn(
            '$ErrorActionPreference = $nativeErrorActionPreference',
            capture_function,
        )

    def test_windows_deployment_script_changes_trigger_server_release(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        workflow = (repo_root / ".github/workflows/ci.yml").read_text()

        self.assertEqual(
            workflow.count(r"'^infra/scripts/.*\.(sh|ps1)$'"),
            2,
        )

    def test_api_only_deploy_uses_published_worker_image_and_restarts_worker(
        self,
    ) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        workflow = (repo_root / ".github/workflows/ci.yml").read_text()
        lean_security_workflow = (
            repo_root / ".github/workflows/lean-base-security.yml"
        ).read_text()
        self.assertIn(
            "publish:\n"
            "    if: github.event_name == 'push' && github.ref == 'refs/heads/main' "
            "&& needs.changes.outputs.server == 'true'",
            workflow,
        )
        self.assertIn("Deploy locally on Windows", workflow)
        self.assertIn("Ensure Docker engine on Windows", workflow)
        self.assertIn("infra\\scripts\\ensure-docker.ps1", workflow)
        self.assertIn("shell: bash", workflow)
        self.assertIn("bash ./infra/scripts/deploy.sh", workflow)
        self.assertIn("aquasecurity/trivy-action@v0.36.0", workflow)
        self.assertIn("version: v0.70.0", workflow)
        self.assertIn("runs-on: ubuntu-latest", workflow)
        self.assertNotIn("runs-on: ${{ matrix.app.runner }}", workflow)
        self.assertNotIn("runner: self-hosted", workflow)
        self.assertNotIn("max-parallel: 1", workflow)
        self.assertIn("push: true", workflow)
        self.assertNotIn("load:", workflow)
        self.assertIn("cache-from: type=registry", workflow)
        self.assertIn("cache-to: type=registry", workflow)
        self.assertIn("scanners: vuln", workflow)
        self.assertIn("scan-type: fs", workflow)
        self.assertIn("scanners: secret", workflow)
        self.assertIn('TRIVY_PARALLEL: "1"', workflow)
        self.assertIn("TRIVY_USERNAME: ${{ github.actor }}", workflow)
        self.assertIn("TRIVY_PASSWORD: ${{ secrets.GITHUB_TOKEN }}", workflow)
        self.assertNotIn("Install Trivy on Windows", workflow)
        self.assertNotIn("Scan published image on Windows", workflow)
        self.assertIn("anchore/sbom-action@v0", workflow)
        self.assertNotIn("Install Syft on Windows", workflow)
        self.assertNotIn("Generate image SBOM on Windows", workflow)
        self.assertIn("name: Publish latest after successful scans", workflow)
        self.assertIn("name: Sign latest image", workflow)
        self.assertNotIn("lean-base-scan:", workflow)
        self.assertNotIn("needs.changes.outputs.lean_base", workflow)
        self.assertIn("name: LEAN Base Security Audit", lean_security_workflow)
        self.assertIn("workflow_dispatch:", lean_security_workflow)
        self.assertNotIn("push:", lean_security_workflow)
        self.assertIn(
            "aquasecurity/trivy-action@v0.36.0",
            lean_security_workflow,
        )
        self.assertIn(
            "Dockerfile.compute must pin LEAN_ENGINE_IMAGE by digest.",
            lean_security_workflow,
        )
        self.assertIn(
            "WORKER_PROFILE=lean_compute",
            (repo_root / "apps/worker/Dockerfile.compute").read_text(),
        )
        self.assertLess(
            workflow.index("name: Scan published image"),
            workflow.index("name: Publish latest after successful scans"),
        )
        self.assertIn("sigstore/cosign-installer@v3.7.0", workflow)
        self.assertIn("Install Cosign on Windows", workflow)
        self.assertNotIn("Sign immutable image on Windows", workflow)
        self.assertIn("infra\\scripts\\deploy.ps1", workflow)
        windows_deploy = (repo_root / "infra/scripts/deploy.ps1").read_text()
        ensure_docker = (repo_root / "infra/scripts/ensure-docker.ps1").read_text()
        self.assertIn("ensure-docker.ps1", windows_deploy)
        self.assertIn("Test-DockerEngine", ensure_docker)
        self.assertIn("Start-DockerEngineAttempt", ensure_docker)
        self.assertIn("Start-DockerDesktopDetached", ensure_docker)
        self.assertIn("Win32_Process", ensure_docker)
        self.assertIn("Invoke-CimMethod", ensure_docker)
        self.assertNotIn("Register-ScheduledTask", ensure_docker)
        self.assertNotIn("Start-Process -FilePath", ensure_docker)
        self.assertIn("Docker Desktop.exe", ensure_docker)
        self.assertNotIn("Start-Process -FilePath $path", ensure_docker)
        self.assertIn('cron: "0 3 1 * *"', workflow)
        self.assertIn("STAKES_RUN_REDIS_INTEGRATION: \"1\"", workflow)
        self.assertNotIn("docker system prune -af", workflow)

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
                "if [[ \"$1\" == buildx && \"$2\" == inspect ]]; then exit 1; fi\n"
                "if [[ \"$*\" == *\"pg_dump -U\"* ]]; then "
                "printf 'postgres-dump-fixture'; fi\n"
                "if [[ \"$*\" == *\"redis-cli --rdb -\"* ]]; then "
                "printf 'redis-rdb-fixture'; fi\n"
                "if [[ \"$*\" == *\"alembic heads\"* ]]; then "
                "printf '202605110001 (head)\\n'; fi\n"
            )
            (bin_dir / "curl").write_text(
                "#!/usr/bin/env bash\nprintf '200\\n'\nexit 0\n"
            )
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
                    "VERIFY_IMAGE_SIGNATURES": "false",
                    "STAKES_ENVIRONMENT": "test",
                    "API_HOSTNAME": "api.example.com",
                    "POSTGRES_APP_USER": "stakes-app",
                    "POSTGRES_MIGRATION_USER": "migration",
                    "DOCKER_DATABASE_URL": "postgresql://stakes-app:app-secret@postgres:5432/stakes",
                    "API_IMAGE_DIGEST": "sha256:" + "a" * 64,
                    "WORKER_IMAGE_DIGEST": "sha256:" + "b" * 64,
                    "DOCKER_DATABASE_MIGRATION_URL": "postgresql://migration:secret@postgres:5432/stakes",
                }
            )

            deploy_result = subprocess.run(
                ["bash", "infra/scripts/deploy.sh"],
                cwd=repo_root,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                deploy_result.returncode,
                0,
                deploy_result.stderr,
            )

            commands = log_path.read_text().splitlines()
            pull_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml pull api worker"
            )
            wait_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml up -d --wait postgres redis"
            )
            stop_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml stop --timeout 30 caddy api worker"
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
            postgres_verify_index = commands.index(
                "docker compose -f infra/docker-compose.yml run --rm --no-deps "
                "-T --entrypoint pg_restore postgres --list"
            )
            redis_verify_index = next(
                index
                for index, command in enumerate(commands)
                if (
                    "docker compose -f infra/docker-compose.yml run --rm "
                    "--no-deps -T --entrypoint redis-check-rdb"
                ) in command
            )
            migration_url = "postgresql://migration:secret@postgres:5432/stakes"
            migration_index = next(
                index
                for index, command in enumerate(commands)
                if (
                    "docker compose -f infra/docker-compose.yml -f "
                    "infra/docker-compose.production.yml "
                    "run --rm --no-deps --env-file "
                ) in command
                and command.endswith("api alembic upgrade head")
            )
            start_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml up -d --wait api worker"
            )
            self.assertLess(wait_index, stop_index)
            self.assertLess(stop_index, postgres_backup_index)
            self.assertLess(postgres_backup_index, postgres_verify_index)
            self.assertLess(postgres_verify_index, redis_backup_index)
            self.assertLess(postgres_verify_index, redis_verify_index)
            self.assertLess(redis_backup_index, redis_verify_index)
            self.assertLess(redis_verify_index, migration_index)
            self.assertLess(migration_index, start_index)
            self.assertLess(pull_index, stop_index)
            self.assertIn(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml stop --timeout 30 "
                "caddy api worker",
                commands,
            )
            self.assertIn(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml up -d --wait api worker",
                commands,
            )
            self.assertTrue(
                any("provision-production.sh" in command for command in commands)
            )
            self.assertTrue(
                any("--env-file" in command for command in commands)
            )
            self.assertFalse(any(migration_url in command for command in commands))
            self.assertFalse(any("buildx create" in command for command in commands))
            self.assertFalse(any("buildx prune" in command for command in commands))
            self.assertFalse(any("buildx rm" in command for command in commands))

        self.assertNotIn("docker buildx create", workflow)
        self.assertNotIn("docker buildx rm", workflow)

    def test_production_compose_is_private_and_requires_injected_configuration(
        self,
    ) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        if shutil.which("docker") is None:
            self.skipTest("docker is required for rendered Compose validation")

        environment = os.environ.copy()
        environment.update(
            {
                "POSTGRES_DB": "stakes",
                "POSTGRES_MIGRATION_USER": "stakes-migration",
                "POSTGRES_MIGRATION_PASSWORD": "migration-secret",
                "POSTGRES_APP_USER": "stakes-app",
                "POSTGRES_APP_PASSWORD": "app-secret",
                "DOCKER_DATABASE_URL": "postgresql://stakes-app:app-secret@postgres:5432/stakes",
                "DOCKER_DATABASE_MIGRATION_URL": "postgresql://stakes-migration:migration-secret@postgres:5432/stakes",
                "REDIS_URL": "redis://redis:6379/0",
                "SUPABASE_URL": "https://example.supabase.co",
                "SUPABASE_PUBLISHABLE_KEY": "publishable",
                "SUPABASE_SERVICE_ROLE_KEY": "service-role",
                "API_HOSTNAME": "api.example.com",
                "ALPACA_MARKET_DATA_API_KEY": "market-key",
                "ALPACA_MARKET_DATA_API_SECRET": "market-secret",
                "ALPACA_MARKET_DATA_FEED": "sip",
                "STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID": "acct-market-data",
                "OPENAI_API_KEY": "openai-secret",
                "STAKES_AI_EXPLANATIONS_ENABLED": "true",
                "STAKES_AI_MODEL": "fixture-model",
            }
        )
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(repo_root / "infra/docker-compose.yml"),
                "-f",
                str(repo_root / "infra/docker-compose.production.yml"),
                "config",
                "--format",
                "json",
            ],
            cwd=repo_root,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
        services = json.loads(result.stdout)["services"]
        for service in ("postgres", "redis", "worker"):
            self.assertNotIn("ports", services[service])
        self.assertEqual(
            services["api"]["ports"],
            [
                {
                    "host_ip": "127.0.0.1",
                    "published": "8000",
                    "target": 8000,
                    "protocol": "tcp",
                    "mode": "ingress",
                }
            ],
        )
        self.assertEqual(
            {str(port["published"]) for port in services["caddy"]["ports"]},
            {"80", "443"},
        )
        self.assertEqual(services["api"]["environment"]["DATABASE_MIGRATION_URL"], "")
        self.assertEqual(
            services["worker"]["environment"]["DATABASE_MIGRATION_URL"],
            "",
        )
        self.assertEqual(
            services["worker"]["environment"]["WORKER_PROFILE"],
            "lightweight",
        )
        worker_environment = services["worker"]["environment"]
        for name, expected in (
            ("ALPACA_MARKET_DATA_API_KEY", "market-key"),
            ("ALPACA_MARKET_DATA_API_SECRET", "market-secret"),
            ("ALPACA_MARKET_DATA_FEED", "sip"),
            ("STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID", "acct-market-data"),
            ("STAKES_MARKET_DATA_UNIVERSE_ID", "platform_default"),
            ("STAKES_MARKET_DATA_INGESTION_DELAY_MINUTES", "30"),
            ("STAKES_PRE_OPEN_MAX_QUOTE_AGE_MINUTES", "30"),
            ("OPENAI_API_KEY", "openai-secret"),
            ("STAKES_AI_EXPLANATIONS_ENABLED", "true"),
            ("STAKES_AI_MODEL", "fixture-model"),
        ):
            with self.subTest(name=name):
                self.assertEqual(worker_environment[name], expected)
        self.assertEqual(
            services["api"]["environment"]["STAKES_AI_EXPLANATIONS_ENABLED"],
            "true",
        )
        self.assertNotIn("OPENAI_API_KEY", services["api"]["environment"])
        self.assertEqual(
            services["api"]["environment"]["DATABASE_URL"],
            "postgresql://stakes-app:app-secret@postgres:5432/stakes",
        )
        self.assertEqual(
            services["caddy"]["environment"]["API_HOSTNAME"],
            "api.example.com",
        )
        self.assertIn("POSTGRES_APP_USER", services["postgres"]["environment"])

    def test_rollback_rejects_corrupt_postgres_before_stopping_services(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]

        with tempfile.TemporaryDirectory() as temp_dir:
            temp_root = Path(temp_dir)
            bin_dir = temp_root / "bin"
            bin_dir.mkdir()
            log_path = temp_root / "docker.log"
            backup_path = temp_root / "stakes_20260823T131139Z.dump"
            redis_backup_path = temp_root / "stakes_20260823T131139Z.rdb"
            backup_path.write_text("corrupt")
            redis_backup_path.write_text("fixture")
            (bin_dir / "docker").write_text(
                "#!/usr/bin/env bash\n"
                "printf 'docker %s\\n' \"$*\" >> \"$DEPLOY_LOG\"\n"
                "if [[ \"$*\" == *\"--entrypoint pg_restore\"* ]]; then exit 1; fi\n"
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
                    "ROLLBACK_CONFIRM": "ROLLBACK",
                    "VERIFY_IMAGE_SIGNATURES": "false",
                    "STAKES_ENVIRONMENT": "test",
                    "POSTGRES_APP_USER": "stakes-app",
                    "POSTGRES_MIGRATION_USER": "stakes",
                    "DOCKER_DATABASE_URL": "postgresql://stakes-app:app-secret@postgres:5432/stakes",
                    "DOCKER_DATABASE_MIGRATION_URL": "postgresql://stakes:secret@postgres:5432/stakes",
                    "API_IMAGE_DIGEST": "sha256:" + "a" * 64,
                    "WORKER_IMAGE_DIGEST": "sha256:" + "b" * 64,
                }
            )
            result = subprocess.run(
                [
                    "bash",
                    "infra/scripts/rollback.sh",
                    str(backup_path),
                    str(redis_backup_path),
                ],
                cwd=repo_root,
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertNotEqual(result.returncode, 0)
            commands = log_path.read_text().splitlines()
            self.assertTrue(
                any("--entrypoint pg_restore" in command for command in commands)
            )
            self.assertFalse(any(" stop " in command for command in commands))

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
            (bin_dir / "curl").write_text(
                "#!/usr/bin/env bash\nprintf '200\\n'\nexit 0\n"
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
                    "VERIFY_IMAGE_SIGNATURES": "false",
                    "STAKES_ENVIRONMENT": "test",
                    "API_IMAGE_DIGEST": "sha256:" + "a" * 64,
                    "WORKER_IMAGE_DIGEST": "sha256:" + "b" * 64,
                    "POSTGRES_DB": "stakes",
                    "POSTGRES_USER": "stakes",
                    "POSTGRES_APP_USER": "stakes-app",
                    "POSTGRES_MIGRATION_USER": "stakes",
                    "DOCKER_DATABASE_URL": "postgresql://stakes-app:app-secret@postgres:5432/stakes",
                    "DOCKER_DATABASE_MIGRATION_URL": "postgresql://stakes:secret@postgres:5432/stakes",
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
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml pull api worker"
            )
            stop_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml stop --timeout 30 "
                "api worker redis caddy"
            )
            postgres_wait_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml up -d --wait postgres"
            )
            restore_commands = [
                (index, command)
                for index, command in enumerate(commands)
                if "--entrypoint sh" in command
            ]
            if not restore_commands:
                self.fail(f"Redis restore command not logged: {commands!r}")
            redis_restore_index = restore_commands[0][0]
            redis_wait_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml up -d --wait redis"
            )
            restore_index = next(
                index
                for index, command in enumerate(commands)
                if (
                    "docker compose -f infra/docker-compose.yml exec -T postgres "
                    "psql -v ON_ERROR_STOP=1 -U stakes -d postgres"
                ) in command
            )
            start_index = commands.index(
                "docker compose -f infra/docker-compose.yml -f "
                "infra/docker-compose.production.yml up -d --wait api worker caddy"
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
        self.repo_root = Path(__file__).resolve().parents[3]
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp_dir.name)
        self.compose_file = self.temp_root / "compose.yml"
        self.compose_file.write_text(
            "services:\n"
            "  redis:\n"
            "    image: redis:7-alpine\n"
            '    command: ["redis-server", "--appendonly", "yes"]\n'
            "    ports:\n"
            '      - "127.0.0.1::6379"\n'
            "    volumes:\n"
            "      - redis-data:/data\n"
            "volumes:\n"
            "  redis-data:\n"
        )
        self.compose_environment = os.environ.copy()
        self.compose_environment["COMPOSE_PROJECT_NAME"] = (
            f"stakes-redis-test-{os.getpid()}"
        )
        self.redis_client: redis.Redis[str] | None = None
        self._compose("up", "-d", "--wait", "redis")
        self._connect_redis()
        self._wait_for_redis()

    def tearDown(self) -> None:
        if self.redis_client is not None:
            self.redis_client.close()
        self._compose("down", "--volumes", check=False)
        self.temp_dir.cleanup()

    def _compose(
        self,
        *args: str,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                str(self.compose_file),
                *args,
            ],
            cwd=self.repo_root,
            env=self.compose_environment,
            check=False,
            capture_output=True,
            text=True,
        )
        if check and result.returncode:
            diagnostics = subprocess.run(
                [
                    "docker",
                    "compose",
                    "-f",
                    str(self.compose_file),
                    "logs",
                    "redis",
                ],
                cwd=self.repo_root,
                env=self.compose_environment,
                check=False,
                capture_output=True,
                text=True,
            )
            raise RuntimeError(
                (result.stderr.strip() or result.stdout.strip())
                + "\n"
                + diagnostics.stdout
                + diagnostics.stderr
            )
        return result

    def _wait_for_redis(self) -> None:
        assert self.redis_client is not None
        for _ in range(60):
            try:
                if self.redis_client.ping():
                    return
            except redis.exceptions.ConnectionError:
                time.sleep(0.1)
        diagnostics = self._compose("logs", "redis", check=False)
        self.fail(
            "Redis 7 container did not become ready: "
            f"{diagnostics.stdout} {diagnostics.stderr}"
        )

    def _connect_redis(self) -> None:
        if self.redis_client is not None:
            self.redis_client.close()
        port = self._compose("port", "redis", "6379").stdout.strip()
        self.redis_client = redis.Redis(
            host="127.0.0.1",
            port=int(port.rsplit(":", 1)[1]),
            decode_responses=True,
        )

    def test_rdb_round_trip_preserves_stream_pel_and_legacy_lists(self) -> None:
        assert self.redis_client is not None
        self.assertEqual(
            self.redis_client.config_get("appendonly")["appendonly"],
            "yes",
        )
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

        backup_dir = self.temp_root / "backups"
        backup_environment = self.compose_environment.copy()
        backup_environment.update(
            {
                "DOCKER_COMPOSE_FILE": str(self.compose_file),
                "REDIS_BACKUP_DIR": str(backup_dir),
                "BACKUP_TIMESTAMP": "20260823T141200Z",
            }
        )
        backup_result = subprocess.run(
            ["bash", "infra/scripts/backup-redis.sh"],
            cwd=self.repo_root,
            env=backup_environment,
            check=True,
            capture_output=True,
            text=True,
        )
        backup_path = Path(backup_result.stdout.strip())
        self.assertTrue(backup_path.is_file())

        self.redis_client.flushall()
        self._compose("stop", "redis")
        restore_environment = self.compose_environment.copy()
        restore_environment["DOCKER_COMPOSE_FILE"] = str(self.compose_file)
        subprocess.run(
            ["bash", "infra/scripts/restore-redis.sh", str(backup_path)],
            cwd=self.repo_root,
            env=restore_environment,
            check=True,
            capture_output=True,
            text=True,
        )
        self._compose("up", "-d", "--wait", "redis")
        self._connect_redis()
        self._wait_for_redis()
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
