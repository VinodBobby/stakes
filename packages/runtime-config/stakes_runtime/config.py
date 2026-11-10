"""Typed environment parsing and fail-closed startup validation."""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlparse

from .errors import ErrorCategory, ErrorDescriptor, StakesError


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    SHARED = "shared"
    STAGING = "staging"
    PRODUCTION = "production"


class AuthMode(StrEnum):
    LOCAL = "local"
    SUPABASE = "supabase"


class StoreBackend(StrEnum):
    POSTGRES = "postgres"
    MEMORY = "memory"


class TradeCallCreateMode(StrEnum):
    SYNC = "sync"
    QUEUED = "queued"


class WorkerQueueClass(StrEnum):
    EXECUTION = "execution"
    SYNCHRONIZATION = "synchronization"
    NOTIFICATIONS = "notifications"
    COMPUTE = "compute"


class WorkerProfile(StrEnum):
    ALL = "all"
    LIGHTWEIGHT = "lightweight"
    EXECUTION = "execution"
    SYNCHRONIZATION = "synchronization"
    NOTIFICATIONS = "notifications"
    COMPUTE = "compute"
    LEAN_COMPUTE = "lean_compute"


class NotificationEmailProvider(StrEnum):
    CONSOLE = "console"
    SMTP = "smtp"


class MarketDataFeed(StrEnum):
    IEX = "iex"
    SIP = "sip"


WORKER_QUEUE_CLASSES = (
    WorkerQueueClass.EXECUTION,
    WorkerQueueClass.SYNCHRONIZATION,
    WorkerQueueClass.NOTIFICATIONS,
    WorkerQueueClass.COMPUTE,
)


ALPACA_PAPER_API_URL_DEFAULT = "https://paper-api.alpaca.markets"
ALPACA_REAL_API_URL_DEFAULT = "https://api.alpaca.markets"
ALPACA_MARKET_DATA_API_URL_DEFAULT = "https://data.alpaca.markets"
POLYMARKET_GAMMA_API_URL_DEFAULT = "https://gamma-api.polymarket.com"


@dataclass(frozen=True)
class BrokerRuntimeSettings:
    alpaca_paper_api_key: str
    alpaca_paper_api_secret: str
    alpaca_paper_api_url: str
    alpaca_real_api_key: str
    alpaca_real_api_secret: str
    alpaca_real_api_url: str
    alpaca_market_data_api_key: str
    alpaca_market_data_api_secret: str
    alpaca_market_data_api_url: str
    alpaca_request_timeout_seconds: float
    schwab_api_timeout_seconds: float
    polymarket_gamma_api_url: str
    polymarket_request_timeout_seconds: float
    alpaca_market_data_feed: MarketDataFeed = MarketDataFeed.IEX


@dataclass(frozen=True)
class ExecutionRuntimeSettings:
    trade_call_create_mode: TradeCallCreateMode
    trade_call_queue_name: str
    queue_stream_maxlen: int
    queue_consumer_group: str
    worker_poll_timeout_seconds: float
    worker_idle_sleep_seconds: float
    worker_lock_ttl_seconds: int
    worker_visibility_timeout_seconds: float
    worker_stream_maxlen: int
    worker_max_attempts: int
    worker_automation_scheduler_interval_seconds: float
    worker_profile: WorkerProfile
    worker_execution_concurrency: int
    worker_synchronization_concurrency: int
    worker_notifications_concurrency: int
    worker_compute_concurrency: int
    worker_execution_rate_per_minute: int
    worker_synchronization_rate_per_minute: int
    worker_notifications_rate_per_minute: int
    worker_compute_rate_per_minute: int
    worker_scheduler_lease_ttl_seconds: int
    worker_metrics_interval_seconds: float
    worker_queue_backpressure_limit: int


@dataclass(frozen=True)
class NotificationRuntimeSettings:
    email_enabled: bool
    email_provider: NotificationEmailProvider
    smtp_host: str
    smtp_port: int
    smtp_username: str
    smtp_password: str
    email_from: str
    reply_to: str
    ses_sns_topic_arn: str
    unsubscribe_secrets: str
    public_api_base_url: str
    web_base_url: str
    postal_address: str
    logo_url: str
    relay_interval_seconds: float
    fanout_page_size: int
    max_html_bytes: int
    confirmation_daily_cap: int
    import_max_rows: int
    import_max_bytes: int
    turnstile_secret_key: str
    enforce_jurisdiction_rules: bool
    consent_proof_retention_days: int | None
    undo_window_days: int
    suspected_automated_seconds: int


STORE_ENV_NAMES = (
    "STAKES_PAPER_ORDER_STORE",
    "STAKES_OPERATIONS_STORE",
    "STAKES_AUDIT_EVENT_STORE",
    "STAKES_PILOT_ENROLLMENT_STORE",
    "STAKES_STRATEGY_POLICY_STORE",
    "STAKES_EVALUATION_SCORECARD_STORE",
    "STAKES_BACKTEST_STORE",
    "STAKES_TRADE_CALL_STORE",
    "STAKES_PORTFOLIO_STORE",
)


def read_storage_settings(
    env: EnvReader, *, demo_mode: bool
) -> dict[str, StoreBackend]:
    default = StoreBackend.MEMORY if demo_mode else StoreBackend.POSTGRES
    return {
        name: env.enum(name, default, StoreBackend)
        for name in STORE_ENV_NAMES
    }


def read_broker_settings(env: EnvReader) -> BrokerRuntimeSettings:
    return BrokerRuntimeSettings(
        alpaca_paper_api_key=env.text("ALPACA_PAPER_API_KEY"),
        alpaca_paper_api_secret=env.text("ALPACA_PAPER_API_SECRET"),
        alpaca_paper_api_url=env.url(
            "ALPACA_PAPER_API_URL",
            ALPACA_PAPER_API_URL_DEFAULT,
            schemes=("https",),
        ),
        alpaca_real_api_key=env.text("ALPACA_REAL_API_KEY"),
        alpaca_real_api_secret=env.text("ALPACA_REAL_API_SECRET"),
        alpaca_real_api_url=env.url(
            "ALPACA_REAL_API_URL",
            ALPACA_REAL_API_URL_DEFAULT,
            schemes=("https",),
        ),
        alpaca_market_data_api_key=env.text("ALPACA_MARKET_DATA_API_KEY"),
        alpaca_market_data_api_secret=env.text("ALPACA_MARKET_DATA_API_SECRET"),
        alpaca_market_data_api_url=env.url(
            "ALPACA_MARKET_DATA_API_URL",
            ALPACA_MARKET_DATA_API_URL_DEFAULT,
            schemes=("https",),
        ),
        alpaca_request_timeout_seconds=env.positive_number(
            "ALPACA_REQUEST_TIMEOUT_SECONDS", 10
        ),
        schwab_api_timeout_seconds=env.positive_number(
            "SCHWAB_API_TIMEOUT_SECONDS", 10
        ),
        polymarket_gamma_api_url=env.url(
            "POLYMARKET_GAMMA_API_URL",
            POLYMARKET_GAMMA_API_URL_DEFAULT,
            schemes=("https",),
        ),
        polymarket_request_timeout_seconds=env.positive_number(
            "POLYMARKET_REQUEST_TIMEOUT_SECONDS", 10
        ),
        alpaca_market_data_feed=env.enum(
            "ALPACA_MARKET_DATA_FEED", MarketDataFeed.IEX, MarketDataFeed
        ),
    )


def is_safe_demo_mode(
    *,
    environment: str | Environment,
    auth_mode: str | AuthMode,
    demo_mode: bool,
) -> bool:
    return bool(
        demo_mode
        and str(environment).lower() in {Environment.LOCAL, Environment.TEST}
        and str(auth_mode).lower() == AuthMode.LOCAL
    )


class EnvReader:
    """Read and validate typed environment values without leaking raw values."""

    def __init__(self, values: Mapping[str, str] | None = None) -> None:
        self.values = values if values is not None else os.environ

    def text(self, name: str, default: str = "") -> str:
        return self.values.get(name, default).strip()

    def boolean(self, name: str, default: bool = False) -> bool:
        value = self.text(name, "true" if default else "false").lower()
        if value in {"1", "true", "yes", "on"}:
            return True
        if value in {"0", "false", "no", "off"}:
            return False
        raise StakesError(
            ErrorDescriptor(
                code="CONFIGURATION_VALUE_INVALID",
                category=ErrorCategory.CONFIGURATION,
                message=f"{name} must be a boolean.",
                http_status=503,
            ),
            details={"field": name},
        )

    def enum[T: StrEnum](
        self,
        name: str,
        default: T | str,
        enum_type: type[T],
    ) -> T:
        default_value = default.value if isinstance(default, StrEnum) else default
        value = self.text(name, default_value).lower()
        try:
            return enum_type(value)
        except ValueError as error:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_VALUE_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} has an unsupported value.",
                    http_status=503,
                ),
                details={"field": name},
            ) from error

    def integer(self, name: str, default: int) -> int:
        value = self.text(name, str(default))
        try:
            return int(value)
        except ValueError as error:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_VALUE_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} must be an integer.",
                    http_status=503,
                ),
                details={"field": name},
            ) from error

    def number(self, name: str, default: float) -> float:
        value = self.text(name, str(default))
        try:
            return float(value)
        except (OverflowError, ValueError) as error:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_VALUE_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} must be a number.",
                    http_status=503,
                ),
                details={"field": name},
            ) from error
        if not math.isfinite(value):
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_VALUE_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} must be a finite number.",
                    http_status=503,
                ),
                details={"field": name},
            )
        return value

    def positive_number(self, name: str, default: float) -> float:
        value = self.number(name, default)
        if value <= 0:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_VALUE_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} must be positive.",
                    http_status=503,
                ),
                details={"field": name},
            )
        return value

    def positive_integer(self, name: str, default: int) -> int:
        value = self.integer(name, default)
        if value <= 0:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_VALUE_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} must be positive.",
                    http_status=503,
                ),
                details={"field": name},
            )
        return value

    def optional_positive_integer(self, name: str) -> int | None:
        if not self.text(name):
            return None
        return self.positive_integer(name, 1)

    def nonnegative_number(self, name: str, default: float) -> float:
        value = self.number(name, default)
        if value < 0:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_VALUE_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} must not be negative.",
                    http_status=503,
                ),
                details={"field": name},
            )
        return value

    def url(self, name: str, default: str, *, schemes: tuple[str, ...]) -> str:
        value = self.text(name, default).rstrip("/")
        parsed = urlparse(value)
        if parsed.scheme not in schemes or not parsed.hostname:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_URL_INVALID",
                    category=ErrorCategory.CONFIGURATION,
                    message=f"{name} must be a valid configured URL.",
                    http_status=503,
                ),
                details={"field": name},
            )
        return value


def read_execution_settings(env: EnvReader) -> ExecutionRuntimeSettings:
    settings = ExecutionRuntimeSettings(
        trade_call_create_mode=env.enum(
            "STAKES_TRADE_CALL_CREATE_MODE",
            TradeCallCreateMode.SYNC,
            TradeCallCreateMode,
        ),
        trade_call_queue_name=env.text(
            "STAKES_TRADE_CALL_QUEUE_NAME",
            "stakes:stream:strategy_validation",
        ),
        queue_stream_maxlen=env.positive_integer(
            "STAKES_QUEUE_STREAM_MAXLEN", 10000
        ),
        queue_consumer_group=env.text("WORKER_CONSUMER_GROUP", "stakes-workers"),
        worker_poll_timeout_seconds=env.positive_number(
            "WORKER_POLL_TIMEOUT_SECONDS", 5
        ),
        worker_idle_sleep_seconds=env.nonnegative_number(
            "WORKER_IDLE_SLEEP_SECONDS", 1
        ),
        worker_lock_ttl_seconds=env.positive_integer("WORKER_LOCK_TTL_SECONDS", 240),
        worker_visibility_timeout_seconds=env.positive_number(
            "WORKER_VISIBILITY_TIMEOUT_SECONDS", 300
        ),
        worker_stream_maxlen=env.positive_integer("WORKER_STREAM_MAXLEN", 10000),
        worker_max_attempts=env.positive_integer("WORKER_MAX_ATTEMPTS", 3),
        worker_automation_scheduler_interval_seconds=env.positive_number(
            "WORKER_AUTOMATION_SCHEDULER_INTERVAL_SECONDS", 30
        ),
        worker_profile=env.enum("WORKER_PROFILE", WorkerProfile.ALL, WorkerProfile),
        worker_execution_concurrency=env.positive_integer(
            "WORKER_EXECUTION_CONCURRENCY", 2
        ),
        worker_synchronization_concurrency=env.positive_integer(
            "WORKER_SYNCHRONIZATION_CONCURRENCY", 2
        ),
        worker_notifications_concurrency=env.positive_integer(
            "WORKER_NOTIFICATIONS_CONCURRENCY", 1
        ),
        worker_compute_concurrency=env.positive_integer(
            "WORKER_COMPUTE_CONCURRENCY", 1
        ),
        worker_execution_rate_per_minute=env.positive_integer(
            "WORKER_EXECUTION_RATE_PER_MINUTE", 120
        ),
        worker_synchronization_rate_per_minute=env.positive_integer(
            "WORKER_SYNCHRONIZATION_RATE_PER_MINUTE", 120
        ),
        worker_notifications_rate_per_minute=env.positive_integer(
            "WORKER_NOTIFICATIONS_RATE_PER_MINUTE", 60
        ),
        worker_compute_rate_per_minute=env.positive_integer(
            "WORKER_COMPUTE_RATE_PER_MINUTE", 30
        ),
        worker_scheduler_lease_ttl_seconds=env.positive_integer(
            "WORKER_SCHEDULER_LEASE_TTL_SECONDS", 60
        ),
        worker_metrics_interval_seconds=env.positive_number(
            "WORKER_METRICS_INTERVAL_SECONDS", 30
        ),
        worker_queue_backpressure_limit=env.positive_integer(
            "WORKER_QUEUE_BACKPRESSURE_LIMIT", 8000
        ),
    )
    if settings.worker_lock_ttl_seconds > settings.worker_visibility_timeout_seconds:
        raise StakesError(
            ErrorDescriptor(
                code="CONFIGURATION_VALUE_INVALID",
                category=ErrorCategory.CONFIGURATION,
                message=(
                    "WORKER_LOCK_TTL_SECONDS must not exceed "
                    "WORKER_VISIBILITY_TIMEOUT_SECONDS."
                ),
                http_status=503,
            ),
            details={"field": "WORKER_LOCK_TTL_SECONDS"},
        )
    if not settings.trade_call_queue_name:
        raise StakesError(
            ErrorDescriptor(
                code="CONFIGURATION_REQUIRED_MISSING",
                category=ErrorCategory.CONFIGURATION,
                message="A trade-call queue name is required.",
                http_status=503,
            ),
            details={"missing": ["STAKES_TRADE_CALL_QUEUE_NAME"]},
        )
    if not settings.queue_consumer_group:
        raise StakesError(
            ErrorDescriptor(
                code="CONFIGURATION_REQUIRED_MISSING",
                category=ErrorCategory.CONFIGURATION,
                message="A worker consumer group is required.",
                http_status=503,
            ),
            details={"missing": ["WORKER_CONSUMER_GROUP"]},
        )
    return settings


def read_notification_settings(env: EnvReader) -> NotificationRuntimeSettings:
    """Read notification settings without requiring secrets while sending is off."""

    settings = NotificationRuntimeSettings(
        email_enabled=env.boolean("NOTIFICATIONS_EMAIL_ENABLED", False),
        email_provider=env.enum(
            "NOTIFICATIONS_EMAIL_PROVIDER",
            NotificationEmailProvider.CONSOLE,
            NotificationEmailProvider,
        ),
        smtp_host=env.text("NOTIFICATIONS_SMTP_HOST"),
        smtp_port=env.positive_integer("NOTIFICATIONS_SMTP_PORT", 587),
        smtp_username=env.text("NOTIFICATIONS_SMTP_USERNAME"),
        smtp_password=env.text("NOTIFICATIONS_SMTP_PASSWORD"),
        email_from=env.text("NOTIFICATIONS_EMAIL_FROM"),
        reply_to=env.text("NOTIFICATIONS_REPLY_TO"),
        ses_sns_topic_arn=env.text("NOTIFICATIONS_SES_SNS_TOPIC_ARN"),
        unsubscribe_secrets=env.text("NOTIFICATIONS_UNSUBSCRIBE_SECRETS"),
        public_api_base_url=_optional_http_url(
            env,
            "NOTIFICATIONS_PUBLIC_API_BASE_URL",
        ),
        web_base_url=_optional_http_url(env, "NOTIFICATIONS_WEB_BASE_URL"),
        postal_address=env.text("NOTIFICATIONS_POSTAL_ADDRESS"),
        logo_url=_optional_http_url(env, "NOTIFICATIONS_LOGO_URL"),
        relay_interval_seconds=env.positive_number(
            "NOTIFICATIONS_RELAY_INTERVAL_SECONDS",
            30,
        ),
        fanout_page_size=env.positive_integer("NOTIFICATIONS_FANOUT_PAGE_SIZE", 500),
        max_html_bytes=env.positive_integer("NOTIFICATIONS_MAX_HTML_BYTES", 100_000),
        confirmation_daily_cap=env.positive_integer(
            "NOTIFICATIONS_CONFIRMATION_DAILY_CAP",
            1_000,
        ),
        import_max_rows=env.positive_integer("NOTIFICATIONS_IMPORT_MAX_ROWS", 50_000),
        import_max_bytes=env.positive_integer(
            "NOTIFICATIONS_IMPORT_MAX_BYTES",
            10_485_760,
        ),
        turnstile_secret_key=env.text("TURNSTILE_SECRET_KEY"),
        enforce_jurisdiction_rules=env.boolean(
            "NOTIFICATIONS_ENFORCE_JURISDICTION_RULES",
            False,
        ),
        consent_proof_retention_days=env.optional_positive_integer(
            "NOTIFICATIONS_CONSENT_PROOF_RETENTION_DAYS"
        ),
        undo_window_days=env.positive_integer("NOTIFICATIONS_UNDO_WINDOW_DAYS", 30),
        suspected_automated_seconds=env.positive_integer(
            "NOTIFICATIONS_SUSPECTED_AUTOMATED_SECONDS",
            10,
        ),
    )
    if (
        settings.email_enabled
        and settings.email_provider == NotificationEmailProvider.SMTP
    ):
        missing = [
            name
            for name, value in {
                "NOTIFICATIONS_SMTP_HOST": settings.smtp_host,
                "NOTIFICATIONS_SMTP_USERNAME": settings.smtp_username,
                "NOTIFICATIONS_SMTP_PASSWORD": settings.smtp_password,
                "NOTIFICATIONS_EMAIL_FROM": settings.email_from,
            }.items()
            if not value
        ]
        if missing:
            raise StakesError(
                ErrorDescriptor(
                    code="CONFIGURATION_REQUIRED_MISSING",
                    category=ErrorCategory.CONFIGURATION,
                    message="SMTP notification settings are missing.",
                    http_status=503,
                ),
                details={"missing": missing},
            )
    return settings


OPENAI_DEFAULT_EXPLANATION_MODEL = "gpt-4.1-mini"


@dataclass(frozen=True)
class AiRuntimeSettings:
    """AI explanation settings. AI is off unless explicitly enabled."""

    explanations_enabled: bool
    model: str
    request_timeout_seconds: float
    openai_api_key: str = field(default="", repr=False)

    @property
    def provider_configured(self) -> bool:
        return self.explanations_enabled and bool(self.openai_api_key)


def read_ai_settings(env: EnvReader) -> AiRuntimeSettings:
    return AiRuntimeSettings(
        explanations_enabled=env.boolean("STAKES_AI_EXPLANATIONS_ENABLED", False),
        model=env.text("STAKES_AI_MODEL") or OPENAI_DEFAULT_EXPLANATION_MODEL,
        request_timeout_seconds=env.positive_number(
            "STAKES_AI_REQUEST_TIMEOUT_SECONDS", 30
        ),
        openai_api_key=env.text("OPENAI_API_KEY"),
    )


def _optional_http_url(env: EnvReader, name: str) -> str:
    value = env.text(name)
    if not value:
        return ""
    return env.url(name, value, schemes=("http", "https"))


@dataclass(frozen=True)
class StartupConfiguration:
    service: str
    environment: Environment
    auth_mode: AuthMode
    demo_mode: bool
    database_url: str
    redis_url: str
    supabase_url: str
    supabase_key: str
    required_secret_name: str


def validate_runtime_startup(
    *,
    service: str,
    environment: str | Environment,
    auth_mode: str | AuthMode,
    demo_mode: bool,
    database_url: str,
    redis_url: str,
    supabase_url: str,
    supabase_key: str,
    required_secret_name: str,
    supabase_keys: Mapping[str, str] | None = None,
    stores: Mapping[str, str | StoreBackend] | None = None,
    local_auth_token: str = "",
    broker_settings: BrokerRuntimeSettings | None = None,
    execution_settings: ExecutionRuntimeSettings | None = None,
) -> StartupConfiguration:
    """Validate the runtime boundary before serving requests or consuming jobs."""

    try:
        parsed_environment = Environment(str(environment).lower())
        parsed_auth_mode = AuthMode(str(auth_mode).lower())
    except ValueError as error:
        raise StakesError(
            ErrorDescriptor(
                code="CONFIGURATION_VALUE_INVALID",
                category=ErrorCategory.CONFIGURATION,
                message="Runtime environment or authentication mode is unsupported.",
                http_status=503,
            ),
            details={"field": "STAKES_ENVIRONMENT or STAKES_AUTH_MODE"},
        ) from error

    if demo_mode and not (
        parsed_environment in {Environment.LOCAL, Environment.TEST}
        and parsed_auth_mode == AuthMode.LOCAL
    ):
        raise StakesError(
            ErrorDescriptor(
                code="DEMO_MODE_UNSAFE",
                category=ErrorCategory.CONFIGURATION,
                message=(
                    "Demo mode is allowed only with local authentication in "
                    "local or test environments."
                ),
                http_status=503,
            ),
            details={"field": "STAKES_DEMO_MODE"},
        )

    missing: list[str] = []
    if (
        broker_settings is not None
        and broker_settings.alpaca_request_timeout_seconds <= 0
    ):
        missing.append("ALPACA_REQUEST_TIMEOUT_SECONDS")
    if execution_settings is not None:
        if execution_settings.queue_stream_maxlen <= 0:
            missing.append("STAKES_QUEUE_STREAM_MAXLEN")
        if execution_settings.worker_stream_maxlen <= 0:
            missing.append("WORKER_STREAM_MAXLEN")
        if execution_settings.worker_queue_backpressure_limit <= 0:
            missing.append("WORKER_QUEUE_BACKPRESSURE_LIMIT")
        if any(
            concurrency <= 0
            for concurrency in (
                execution_settings.worker_execution_concurrency,
                execution_settings.worker_synchronization_concurrency,
                execution_settings.worker_notifications_concurrency,
                execution_settings.worker_compute_concurrency,
                execution_settings.worker_execution_rate_per_minute,
                execution_settings.worker_synchronization_rate_per_minute,
                execution_settings.worker_notifications_rate_per_minute,
                execution_settings.worker_compute_rate_per_minute,
            )
        ):
            missing.append("WORKER_*_CONCURRENCY")
        if execution_settings.worker_scheduler_lease_ttl_seconds <= 0:
            missing.append("WORKER_SCHEDULER_LEASE_TTL_SECONDS")
        if execution_settings.worker_metrics_interval_seconds <= 0:
            missing.append("WORKER_METRICS_INTERVAL_SECONDS")
    if parsed_auth_mode == AuthMode.LOCAL and service == "api" and not local_auth_token:
        missing.append("STAKES_LOCAL_AUTH_TOKEN")
    if stores:
        for name, value in stores.items():
            try:
                backend = StoreBackend(str(value).lower())
            except ValueError as error:
                raise StakesError(
                    ErrorDescriptor(
                        code="CONFIGURATION_VALUE_INVALID",
                        category=ErrorCategory.CONFIGURATION,
                        message="A configured storage backend is unsupported.",
                        http_status=503,
                    ),
                    details={"field": name},
                ) from error
            if backend == StoreBackend.MEMORY and not (
                demo_mode
                and parsed_environment in {Environment.LOCAL, Environment.TEST}
                and parsed_auth_mode == AuthMode.LOCAL
            ):
                raise StakesError(
                    ErrorDescriptor(
                        code="MEMORY_STORE_UNSAFE",
                        category=ErrorCategory.SAFETY,
                        message="Memory storage is allowed only in local demo mode.",
                        http_status=503,
                    ),
                    details={"field": name},
                )
    if parsed_environment not in {Environment.LOCAL, Environment.TEST}:
        if parsed_auth_mode != AuthMode.SUPABASE:
            missing.append("STAKES_AUTH_MODE=supabase")
        if not supabase_url:
            missing.append("SUPABASE_URL")
        if supabase_keys is None:
            if not supabase_key:
                missing.append(required_secret_name)
        else:
            missing.extend(name for name, value in supabase_keys.items() if not value)
    if missing:
        raise StakesError(
            ErrorDescriptor(
                code="CONFIGURATION_REQUIRED_MISSING",
                category=ErrorCategory.CONFIGURATION,
                message="Required runtime configuration is missing.",
                http_status=503,
            ),
            details={"missing": missing, "service": service},
        )

    return StartupConfiguration(
        service=service,
        environment=parsed_environment,
        auth_mode=parsed_auth_mode,
        demo_mode=demo_mode,
        database_url=database_url,
        redis_url=redis_url,
        supabase_url=supabase_url,
        supabase_key=supabase_key,
        required_secret_name=required_secret_name,
    )
