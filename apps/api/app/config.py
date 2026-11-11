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
from app.demo import parse_demo_mode

DEFAULT_LEAN_WORKSPACE_ROOT = "/var/lib/stakes/lean"


class Settings:
    def __init__(self) -> None:
        env = EnvReader()
        self.app_name = env.text("APP_NAME", "stakes-api")
        self.app_version = env.text("APP_VERSION", "0.2.0")
        self.environment = env.enum(
            "STAKES_ENVIRONMENT", Environment.LOCAL, Environment
        ).value
        self.database_url = env.url(
            "DATABASE_URL",
            "postgresql://stakes:stakes@localhost:5432/stakes",
            schemes=("postgres", "postgresql"),
        )
        self.database_pool: DatabasePoolSettings = read_database_pool_settings(env)
        self.redis_url = env.url(
            "REDIS_URL", "redis://localhost:6379/0", schemes=("redis", "rediss")
        )
        self.auth_mode = env.enum(
            "STAKES_AUTH_MODE", AuthMode.SUPABASE, AuthMode
        ).value
        self.requested_demo_mode = parse_demo_mode(env.text("STAKES_DEMO_MODE"))
        self.demo_mode = self.requested_demo_mode
        self.storage = read_storage_settings(env, demo_mode=self.requested_demo_mode)
        for environment_name, storage in self.storage.items():
            setattr(
                self,
                environment_name.removeprefix("STAKES_").lower(),
                storage.value,
            )
        self.execution = read_execution_settings(env)
        self.notifications = read_notification_settings(env)
        self.trade_call_create_mode = self.execution.trade_call_create_mode.value
        self.trade_call_queue_name = self.execution.trade_call_queue_name
        self.queue_stream_maxlen = self.execution.queue_stream_maxlen
        self.queue_consumer_group = self.execution.queue_consumer_group
        self.local_auth_token = env.text("STAKES_LOCAL_AUTH_TOKEN")
        self.local_auth_user_id = env.text("STAKES_LOCAL_AUTH_USER_ID", "usr-admin")
        self.local_auth_email = env.text(
            "STAKES_LOCAL_AUTH_EMAIL",
            "admin@stakes.example.com",
        )
        self.supabase_url = env.text(
            "SUPABASE_URL",
            env.text("NEXT_PUBLIC_SUPABASE_URL"),
        ).rstrip("/")
        self.supabase_publishable_key = env.text(
            "SUPABASE_PUBLISHABLE_KEY",
            env.text("NEXT_PUBLIC_SUPABASE_ANON_KEY"),
        )
        self.supabase_service_role_key = env.text("SUPABASE_SERVICE_ROLE_KEY")
        self.supabase_auth_timeout_seconds = env.number(
            "SUPABASE_AUTH_TIMEOUT_SECONDS", 5
        )
        self.supabase_profile_timeout_seconds = env.number(
            "SUPABASE_PROFILE_TIMEOUT_SECONDS", 5
        )
        self.broker_oauth_state_secret = env.text(
            "STAKES_BROKER_OAUTH_STATE_SECRET",
            self.local_auth_token if self.demo_mode else "",
        )
        self.schwab_oauth_authorize_url = env.text(
            "SCHWAB_OAUTH_AUTHORIZE_URL",
            "https://api.schwabapi.com/v1/oauth/authorize",
        )
        self.schwab_oauth_token_url = env.text(
            "SCHWAB_OAUTH_TOKEN_URL",
            "https://api.schwabapi.com/v1/oauth/token",
        )
        self.schwab_trader_api_url = env.text(
            "SCHWAB_TRADER_API_URL",
            "https://api.schwabapi.com/trader/v1",
        ).rstrip("/")
        self.schwab_market_data_api_url = env.text(
            "SCHWAB_MARKET_DATA_API_URL",
            "https://api.schwabapi.com/marketdata/v1",
        ).rstrip("/")
        self.robinhood_crypto_api_url = env.text(
            "ROBINHOOD_CRYPTO_API_URL",
            "https://trading.robinhood.com",
        ).rstrip("/")
        self.robinhood_crypto_api_timeout_seconds = env.number(
            "ROBINHOOD_CRYPTO_API_TIMEOUT_SECONDS", 10
        )
        self.schwab_oauth_state_ttl_seconds = env.integer(
            "SCHWAB_OAUTH_STATE_TTL_SECONDS", 600
        )
        self.schwab_oauth_exchange_ttl_seconds = env.integer(
            "SCHWAB_OAUTH_EXCHANGE_TTL_SECONDS", 600
        )
        self.lean_workspace_root = env.text(
            "LEAN_WORKSPACE_ROOT",
            DEFAULT_LEAN_WORKSPACE_ROOT,
        )
        self.broker_settings = read_broker_settings(env)
        self.schwab_api_timeout_seconds = (
            self.broker_settings.schwab_api_timeout_seconds
        )
        self.alpaca: AlpacaSettings = load_alpaca_settings(self.broker_settings)
        self.ai: AiRuntimeSettings = read_ai_settings(env)

    def validate_startup(self) -> None:
        validate_runtime_startup(
            service="api",
            environment=self.environment,
            auth_mode=self.auth_mode,
            demo_mode=self.demo_mode,
            database_url=self.database_url,
            redis_url=self.redis_url,
            supabase_url=self.supabase_url,
            supabase_key=self.supabase_publishable_key,
            required_secret_name="SUPABASE_PUBLISHABLE_KEY",
            supabase_keys={
                "SUPABASE_PUBLISHABLE_KEY": self.supabase_publishable_key,
                "SUPABASE_SERVICE_ROLE_KEY": self.supabase_service_role_key,
            },
            stores=self.storage,
            local_auth_token=self.local_auth_token,
            broker_settings=self.broker_settings,
            execution_settings=self.execution,
        )


settings = Settings()
