import os

from app.alpaca import AlpacaSettings, load_alpaca_settings


class Settings:
    def __init__(self) -> None:
        self.app_name = os.getenv("APP_NAME", "stakes-api")
        self.app_version = os.getenv("APP_VERSION", "0.2.0")
        self.database_url = os.getenv(
            "DATABASE_URL", "postgresql://stakes:stakes@localhost:5432/stakes"
        )
        self.redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.supabase_jwt_secret = os.getenv("SUPABASE_JWT_SECRET", "")
        self.alpaca: AlpacaSettings = load_alpaca_settings()


settings = Settings()
