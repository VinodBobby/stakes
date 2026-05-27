import os
import socket

from app.alpaca import AlpacaSettings, load_alpaca_settings


class Settings:
    def __init__(self) -> None:
        self.app_name = os.getenv("APP_NAME", "stakes-worker")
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
        self.worker_lock_ttl_seconds = int(os.getenv("WORKER_LOCK_TTL_SECONDS", "300"))
        self.worker_max_attempts = int(os.getenv("WORKER_MAX_ATTEMPTS", "3"))
        self.supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
        self.supabase_service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        self.supabase_timeout_seconds = float(
            os.getenv("SUPABASE_TIMEOUT_SECONDS", "5")
        )
        self.alpaca: AlpacaSettings = load_alpaca_settings()


settings = Settings()
