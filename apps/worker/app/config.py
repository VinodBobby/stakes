import os
import socket

from app.alpaca import AlpacaSettings, load_alpaca_settings
from app.lean import (
    DEFAULT_LEAN_ENGINE_IMAGE,
    DEFAULT_LEAN_ENGINE_VERSION,
    DEFAULT_LEAN_WORKSPACE_ROOT,
)


class Settings:
    def __init__(self) -> None:
        self.app_name = os.getenv("APP_NAME", "stakes-worker")
        self.auth_mode = os.getenv("STAKES_AUTH_MODE", "supabase").lower()
        self.redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.database_url = os.getenv(
            "DATABASE_URL",
            "postgresql://stakes:stakes@localhost:5432/stakes",
        )
        self.worker_id = os.getenv(
            "WORKER_ID",
            f"{self.app_name}-{socket.gethostname()}",
        )
        self.worker_poll_timeout_seconds = float(
            os.getenv("WORKER_POLL_TIMEOUT_SECONDS", "5")
        )
        self.worker_idle_sleep_seconds = float(
            os.getenv("WORKER_IDLE_SLEEP_SECONDS", "1")
        )
        self.worker_lock_ttl_seconds = int(
            os.getenv("WORKER_LOCK_TTL_SECONDS", "240")
        )
        self.worker_visibility_timeout_seconds = float(
            os.getenv("WORKER_VISIBILITY_TIMEOUT_SECONDS", "300")
        )
        self.worker_consumer_group = os.getenv(
            "WORKER_CONSUMER_GROUP",
            "stakes-workers",
        )
        self.worker_stream_maxlen = int(
            os.getenv("WORKER_STREAM_MAXLEN", "10000")
        )
        if self.worker_visibility_timeout_seconds <= 0:
            raise ValueError("WORKER_VISIBILITY_TIMEOUT_SECONDS must be positive")
        if self.worker_lock_ttl_seconds <= 0:
            raise ValueError("WORKER_LOCK_TTL_SECONDS must be positive")
        if self.worker_lock_ttl_seconds > self.worker_visibility_timeout_seconds:
            raise ValueError(
                "WORKER_LOCK_TTL_SECONDS must not exceed visibility timeout"
            )
        self.worker_max_attempts = int(os.getenv("WORKER_MAX_ATTEMPTS", "3"))
        self.worker_automation_scheduler_interval_seconds = float(
            os.getenv("WORKER_AUTOMATION_SCHEDULER_INTERVAL_SECONDS", "30")
        )
        self.supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
        self.supabase_service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        self.supabase_timeout_seconds = float(
            os.getenv("SUPABASE_TIMEOUT_SECONDS", "5")
        )
        self.lean_engine_image = os.getenv(
            "LEAN_ENGINE_IMAGE",
            DEFAULT_LEAN_ENGINE_IMAGE,
        )
        self.lean_engine_version = os.getenv(
            "LEAN_ENGINE_VERSION",
            DEFAULT_LEAN_ENGINE_VERSION,
        )
        self.lean_workspace_root = os.getenv(
            "LEAN_WORKSPACE_ROOT",
            DEFAULT_LEAN_WORKSPACE_ROOT,
        )
        self.alpaca: AlpacaSettings = load_alpaca_settings()


settings = Settings()
