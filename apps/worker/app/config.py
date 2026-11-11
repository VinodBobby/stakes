import socket

from stakes_runtime.config import (
    AiRuntimeSettings,
    AuthMode,
    Environment,
    EnvReader,
    read_ai_settings,
    read_broker_settings,
    read_execution_settings,
    read_notification_settings,
    read_storage_settings,
    validate_runtime_startup,
)
from stakes_runtime.database import DatabasePoolSettings, read_database_pool_settings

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
        self.execution = read_execution_settings(env)
        self.notifications = read_notification_settings(env)
        self.trade_call_create_mode = self.execution.trade_call_create_mode.value
        self.redis_url = env.url(
            "REDIS_URL", "redis://localhost:6379/0", schemes=("redis", "rediss")
        )
        self.database_url = env.url(
            "DATABASE_URL",
            "postgresql://stakes:stakes@localhost:5432/stakes",
            schemes=("postgres", "postgresql"),
        )
        self.database_pool: DatabasePoolSettings = read_database_pool_settings(env)
        self.worker_id = env.text(
            "WORKER_ID",
            f"{self.app_name}-{socket.gethostname()}",
        )
        self.worker_poll_timeout_seconds = self.execution.worker_poll_timeout_seconds
        self.worker_idle_sleep_seconds = self.execution.worker_idle_sleep_seconds
        self.worker_lock_ttl_seconds = self.execution.worker_lock_ttl_seconds
        self.worker_visibility_timeout_seconds = (
            self.execution.worker_visibility_timeout_seconds
        )
        self.worker_consumer_group = self.execution.queue_consumer_group
        self.worker_stream_maxlen = self.execution.worker_stream_maxlen
        self.worker_max_attempts = self.execution.worker_max_attempts
        self.worker_automation_scheduler_interval_seconds = (
            self.execution.worker_automation_scheduler_interval_seconds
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
        self.market_data_platform_account_id = env.text(
            "STAKES_MARKET_DATA_PLATFORM_ACCOUNT_ID"
        )
        self.market_data_universe_id = env.text(
            "STAKES_MARKET_DATA_UNIVERSE_ID", "platform_default"
        )
        self.market_data_ingestion_delay_minutes = env.positive_integer(
            "STAKES_MARKET_DATA_INGESTION_DELAY_MINUTES", 30
        )
        self.pre_open_max_quote_age_minutes = env.positive_integer(
            "STAKES_PRE_OPEN_MAX_QUOTE_AGE_MINUTES", 30
        )
        self.ai: AiRuntimeSettings = read_ai_settings(env)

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
            stores=self.storage,
            broker_settings=self.broker_settings,
            execution_settings=self.execution,
        )


settings = Settings()
