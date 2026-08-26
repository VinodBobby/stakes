import socket

from stakes_runtime.config import (
    AuthMode,
    Environment,
    EnvReader,
    TradeCallCreateMode,
    read_broker_settings,
    read_storage_settings,
    validate_runtime_startup,
)

from app.alpaca import AlpacaSettings, load_alpaca_settings
from app.lean import (
    DEFAULT_LEAN_ENGINE_IMAGE,
    DEFAULT_LEAN_ENGINE_VERSION,
    DEFAULT_LEAN_WORKSPACE_ROOT,
)


class Settings:
    def __init__(self) -> None:
        env = EnvReader()
        self.app_name = env.text("APP_NAME", "stakes-worker")
        self.environment = env.enum(
            "STAKES_ENVIRONMENT", Environment.LOCAL, Environment
        ).value
        self.auth_mode = env.enum("STAKES_AUTH_MODE", AuthMode.SUPABASE, AuthMode).value
        self.requested_demo_mode = env.text("STAKES_DEMO_MODE").lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        self.demo_mode = self.requested_demo_mode
        self.storage = read_storage_settings(env, demo_mode=self.requested_demo_mode)
        self.trade_call_create_mode = env.enum(
            "STAKES_TRADE_CALL_CREATE_MODE",
            TradeCallCreateMode.SYNC,
            TradeCallCreateMode,
        ).value
        self.redis_url = env.url(
            "REDIS_URL", "redis://localhost:6379/0", schemes=("redis", "rediss")
        )
        self.database_url = env.url(
            "DATABASE_URL",
            "postgresql://stakes:stakes@localhost:5432/stakes",
            schemes=("postgres", "postgresql"),
        )
        self.worker_id = env.text(
            "WORKER_ID",
            f"{self.app_name}-{socket.gethostname()}",
        )
        self.worker_poll_timeout_seconds = env.number("WORKER_POLL_TIMEOUT_SECONDS", 5)
        self.worker_idle_sleep_seconds = env.number("WORKER_IDLE_SLEEP_SECONDS", 1)
        self.worker_lock_ttl_seconds = env.integer("WORKER_LOCK_TTL_SECONDS", 240)
        self.worker_visibility_timeout_seconds = env.number(
            "WORKER_VISIBILITY_TIMEOUT_SECONDS", 300
        )
        self.worker_consumer_group = env.text(
            "WORKER_CONSUMER_GROUP",
            "stakes-workers",
        )
        self.worker_stream_maxlen = env.integer("WORKER_STREAM_MAXLEN", 10000)
        if self.worker_visibility_timeout_seconds <= 0:
            raise ValueError("WORKER_VISIBILITY_TIMEOUT_SECONDS must be positive")
        if self.worker_lock_ttl_seconds <= 0:
            raise ValueError("WORKER_LOCK_TTL_SECONDS must be positive")
        if self.worker_lock_ttl_seconds > self.worker_visibility_timeout_seconds:
            raise ValueError(
                "WORKER_LOCK_TTL_SECONDS must not exceed visibility timeout"
            )
        self.worker_max_attempts = env.integer("WORKER_MAX_ATTEMPTS", 3)
        self.worker_automation_scheduler_interval_seconds = env.number(
            "WORKER_AUTOMATION_SCHEDULER_INTERVAL_SECONDS", 30
        )
        self.supabase_url = env.text("SUPABASE_URL").rstrip("/")
        self.supabase_service_role_key = env.text("SUPABASE_SERVICE_ROLE_KEY")
        self.supabase_timeout_seconds = env.number("SUPABASE_TIMEOUT_SECONDS", 5)
        self.lean_engine_image = env.text(
            "LEAN_ENGINE_IMAGE",
            DEFAULT_LEAN_ENGINE_IMAGE,
        )
        self.lean_engine_version = env.text(
            "LEAN_ENGINE_VERSION",
            DEFAULT_LEAN_ENGINE_VERSION,
        )
        self.lean_workspace_root = env.text(
            "LEAN_WORKSPACE_ROOT",
            DEFAULT_LEAN_WORKSPACE_ROOT,
        )
        self.broker_settings = read_broker_settings(env)
        self.alpaca: AlpacaSettings = load_alpaca_settings(self.broker_settings)

    def validate_startup(self) -> None:
        validate_runtime_startup(
            service="worker",
            environment=self.environment,
            auth_mode=self.auth_mode,
            demo_mode=self.demo_mode,
            database_url=self.database_url,
            redis_url=self.redis_url,
            supabase_url=self.supabase_url,
            supabase_key=self.supabase_service_role_key,
            required_secret_name="SUPABASE_SERVICE_ROLE_KEY",
        )


settings = Settings()
