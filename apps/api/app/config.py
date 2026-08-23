import os

from app.alpaca import AlpacaSettings, load_alpaca_settings
from app.demo import is_explicit_demo_mode, parse_demo_mode

DEFAULT_LEAN_WORKSPACE_ROOT = "/var/lib/stakes/lean"


class Settings:
    def __init__(self) -> None:
        self.app_name = os.getenv("APP_NAME", "stakes-api")
        self.app_version = os.getenv("APP_VERSION", "0.2.0")
        self.environment = os.getenv("STAKES_ENVIRONMENT", "local").lower()
        self.database_url = os.getenv(
            "DATABASE_URL", "postgresql://stakes:stakes@localhost:5432/stakes"
        )
        self.redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self.auth_mode = os.getenv("STAKES_AUTH_MODE", "supabase").lower()
        self.demo_mode = is_explicit_demo_mode(
            environment=self.environment,
            auth_mode=self.auth_mode,
            demo_mode=parse_demo_mode(os.getenv("STAKES_DEMO_MODE")),
        )
        self.paper_order_store = os.getenv(
            "STAKES_PAPER_ORDER_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.operations_store = os.getenv(
            "STAKES_OPERATIONS_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.audit_event_store = os.getenv(
            "STAKES_AUDIT_EVENT_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.pilot_enrollment_store = os.getenv(
            "STAKES_PILOT_ENROLLMENT_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.strategy_policy_store = os.getenv(
            "STAKES_STRATEGY_POLICY_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.evaluation_scorecard_store = os.getenv(
            "STAKES_EVALUATION_SCORECARD_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.backtest_store = os.getenv(
            "STAKES_BACKTEST_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.trade_call_store = os.getenv(
            "STAKES_TRADE_CALL_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.portfolio_store = os.getenv(
            "STAKES_PORTFOLIO_STORE",
            "memory" if self.demo_mode else "postgres",
        ).lower()
        self.trade_call_create_mode = os.getenv(
            "STAKES_TRADE_CALL_CREATE_MODE",
            "sync",
        ).lower()
        self.trade_call_queue_name = os.getenv(
            "STAKES_TRADE_CALL_QUEUE_NAME",
            "stakes:stream:strategy_validation",
        )
        self.queue_stream_maxlen = int(
            os.getenv("STAKES_QUEUE_STREAM_MAXLEN", "10000")
        )
        self.queue_consumer_group = os.getenv(
            "WORKER_CONSUMER_GROUP",
            "stakes-workers",
        )
        self.local_auth_token = os.getenv("STAKES_LOCAL_AUTH_TOKEN", "")
        self.local_auth_user_id = os.getenv("STAKES_LOCAL_AUTH_USER_ID", "usr-admin")
        self.local_auth_email = os.getenv(
            "STAKES_LOCAL_AUTH_EMAIL",
            "admin@stakes.example.com",
        )
        self.supabase_url = os.getenv(
            "SUPABASE_URL",
            os.getenv("NEXT_PUBLIC_SUPABASE_URL", ""),
        ).rstrip("/")
        self.supabase_publishable_key = os.getenv(
            "SUPABASE_PUBLISHABLE_KEY",
            os.getenv("NEXT_PUBLIC_SUPABASE_ANON_KEY", ""),
        )
        self.supabase_service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        self.supabase_auth_timeout_seconds = float(
            os.getenv("SUPABASE_AUTH_TIMEOUT_SECONDS", "5")
        )
        self.supabase_profile_timeout_seconds = float(
            os.getenv("SUPABASE_PROFILE_TIMEOUT_SECONDS", "5")
        )
        self.broker_oauth_state_secret = os.getenv(
            "STAKES_BROKER_OAUTH_STATE_SECRET",
            self.local_auth_token if self.demo_mode else "",
        )
        self.schwab_oauth_authorize_url = os.getenv(
            "SCHWAB_OAUTH_AUTHORIZE_URL",
            "https://api.schwabapi.com/v1/oauth/authorize",
        )
        self.schwab_oauth_token_url = os.getenv(
            "SCHWAB_OAUTH_TOKEN_URL",
            "https://api.schwabapi.com/v1/oauth/token",
        )
        self.schwab_trader_api_url = os.getenv(
            "SCHWAB_TRADER_API_URL",
            "https://api.schwabapi.com/trader/v1",
        ).rstrip("/")
        self.schwab_market_data_api_url = os.getenv(
            "SCHWAB_MARKET_DATA_API_URL",
            "https://api.schwabapi.com/marketdata/v1",
        ).rstrip("/")
        self.schwab_api_timeout_seconds = float(
            os.getenv("SCHWAB_API_TIMEOUT_SECONDS", "10")
        )
        self.robinhood_crypto_api_url = os.getenv(
            "ROBINHOOD_CRYPTO_API_URL",
            "https://trading.robinhood.com",
        ).rstrip("/")
        self.robinhood_crypto_api_timeout_seconds = float(
            os.getenv("ROBINHOOD_CRYPTO_API_TIMEOUT_SECONDS", "10")
        )
        self.schwab_oauth_state_ttl_seconds = int(
            os.getenv("SCHWAB_OAUTH_STATE_TTL_SECONDS", "600")
        )
        self.schwab_oauth_exchange_ttl_seconds = int(
            os.getenv("SCHWAB_OAUTH_EXCHANGE_TTL_SECONDS", "600")
        )
        self.lean_workspace_root = os.getenv(
            "LEAN_WORKSPACE_ROOT",
            DEFAULT_LEAN_WORKSPACE_ROOT,
        )
        self.alpaca: AlpacaSettings = load_alpaca_settings()


settings = Settings()
