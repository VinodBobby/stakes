import os

from app.alpaca import AlpacaSettings, load_alpaca_settings


class Settings:
    def __init__(self) -> None:
        self.app_name = os.getenv("APP_NAME", "stakes-worker")
        self.redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.worker_poll_timeout_seconds = float(
            os.getenv("WORKER_POLL_TIMEOUT_SECONDS", "5")
        )
        self.worker_idle_sleep_seconds = float(
            os.getenv("WORKER_IDLE_SLEEP_SECONDS", "1")
        )
        self.alpaca: AlpacaSettings = load_alpaca_settings()


settings = Settings()
