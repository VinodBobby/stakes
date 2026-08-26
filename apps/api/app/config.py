from stakes_runtime.config import (
    AuthMode,
    Environment,
    EnvReader,
    validate_runtime_startup,
)

from app.alpaca import AlpacaSettings, load_alpaca_settings
from app.demo import is_explicit_demo_mode, parse_demo_mode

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
        self.redis_url = env.url(
            "REDIS_URL", "redis://localhost:6379/0", schemes=("redis", "rediss")
        )
        self.auth_mode = env.enum(
            "STAKES_AUTH_MODE", AuthMode.SUPABASE, AuthMode
        ).value
        self.demo_mode = is_explicit_demo_mode(
            environment=self.environment,
            auth_mode=self.auth_mode,
            demo_mode=parse_demo_mode(env.text("STAKES_DEMO_MODE")),
        )
        self.paper_order_store = env.text(
            "STAKES_PAPER_ORDER_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.operations_store = env.text(
            "STAKES_OPERATIONS_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.audit_event_store = env.text(
            "STAKES_AUDIT_EVENT_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.pilot_enrollment_store = env.text(
            "STAKES_PILOT_ENROLLMENT_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.strategy_policy_store = env.text(
            "STAKES_STRATEGY_POLICY_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.evaluation_scorecard_store = env.text(
            "STAKES_EVALUATION_SCORECARD_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.backtest_store = env.text(
            "STAKES_BACKTEST_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.trade_call_store = env.text(
            "STAKES_TRADE_CALL_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.portfolio_store = env.text(
            "STAKES_PORTFOLIO_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.trade_call_create_mode = env.text(
            "STAKES_TRADE_CALL_CREATE_MODE",
            "sync",
        ).lower()
        self.trade_call_queue_name = env.text(
            "STAKES_TRADE_CALL_QUEUE_NAME",
            "stakes:stream:strategy_validation",
        )
        self.queue_stream_maxlen = env.integer("STAKES_QUEUE_STREAM_MAXLEN", 10000)
        self.queue_consumer_group = env.text(
            "WORKER_CONSUMER_GROUP",
            "stakes-workers",
        )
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
        self.schwab_api_timeout_seconds = env.number("SCHWAB_API_TIMEOUT_SECONDS", 10)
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
        self.alpaca: AlpacaSettings = load_alpaca_settings()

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
        )


settings = Settings()
