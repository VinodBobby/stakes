from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from stakes_market_signals.trade_call_enqueue import (
    DEFAULT_MAX_SPREAD_PCT,
    DEFAULT_MINIMUM_RR,
    DEFAULT_RISK_PER_TRADE_PCT,
)

DECIMAL_STRING_PATTERN = (
    r"^\$?(?:0|[1-9]\d{0,2}(?:,\d{3})*|[1-9]\d*)(?:\.\d+)?$"
)
ISO_DATETIME_PATTERN = (
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
    r"(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)


class ContractResponseModel(BaseModel):
    """Strict API response boundary for the shared wire contract."""

    model_config = ConfigDict(extra="forbid")


class NotificationHtmlContentRequest(BaseModel):
    """The safe, list-scoped content accepted by the first send API slice."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["html"]
    subject: str = Field(min_length=1, max_length=998)
    html: str = Field(min_length=1)
    text: str | None = None
    preheader: str | None = Field(default=None, max_length=256)


class NotificationSubscribersAudienceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["subscribers"]


class NotificationSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=160)
    list_key: str = Field(min_length=1, max_length=128)
    notification_type: str = Field(min_length=1, max_length=128)
    channels: list[Literal["email"]] = Field(min_length=1, max_length=1)
    audience: NotificationSubscribersAudienceRequest
    content: NotificationHtmlContentRequest


class NotificationPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_key: str = Field(min_length=1, max_length=128)
    content: NotificationHtmlContentRequest


class NotificationPreviewResponse(ContractResponseModel):
    subject: str
    html: str
    text: str


class NotificationBroadcastResponse(ContractResponseModel):
    broadcast_id: str
    platform_account_id: str
    status: Literal["queued", "fanning_out", "dispatched", "cancelled", "failed"]
    audience_type: Literal["subscribers"]
    total_recipients: int = Field(default=0, ge=0)
    sent_count: int = Field(default=0, ge=0)
    complaint_count: int = Field(default=0, ge=0)
    complaint_rate: float = Field(default=0, ge=0)


class NotificationBroadcastPageResponse(ContractResponseModel):
    items: list[NotificationBroadcastResponse]
    next_cursor: str | None = None


class PublicSubscriptionRequest(BaseModel):
    """The deliberately small, public signup contract."""

    model_config = ConfigDict(extra="forbid")

    public_id: str = Field(min_length=1, max_length=128)
    email: EmailStr
    first_name: str | None = Field(default=None, max_length=256)
    country_code: str | None = Field(default=None, max_length=2)
    region_code: str | None = Field(default=None, max_length=16)
    consent_text_version: str = Field(min_length=1, max_length=128)
    turnstile_token: str = Field(min_length=1, max_length=2048)


class PublicSubscriptionAcceptedResponse(ContractResponseModel):
    status: Literal["check_your_inbox"]


class SubscriptionConfirmationResponse(ContractResponseModel):
    status: Literal["confirmed", "already_confirmed"]
    list_name: str


class SubscriptionUnsubscribeResponse(ContractResponseModel):
    list_name: str
    undo_token: str


class SubscriptionPreviewResponse(ContractResponseModel):
    list_name: str
    list_description: str | None = None
    currently_subscribed: bool


class SubscriptionPreferenceResponse(ContractResponseModel):
    list_id: str
    list_name: str
    list_description: str | None = None
    subscribed: bool


class SubscriptionPreferencesResponse(ContractResponseModel):
    email: str
    lists: list[SubscriptionPreferenceResponse]


class SubscriptionPreferenceChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_id: str = Field(min_length=1, max_length=64)
    subscribed: bool


class SubscriptionPreferencesUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[SubscriptionPreferenceChangeRequest] = Field(
        default_factory=list,
        max_length=100,
    )
    unsubscribe_all: bool = False


class SubscriptionReasonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1_000)


class SubscriptionListCreateRequest(BaseModel):
    """An administrator-created custom subscription list."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z][a-z0-9._-]*$",
    )
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=5_000)
    category: Literal[
        "trading_activity", "strategy_alerts", "product", "marketing"
    ]
    public_signup: bool = False
    signup_allowed_origins: list[str] = Field(default_factory=list, max_length=25)


class SubscriptionListUpdateRequest(BaseModel):
    """Mutable fields of a custom subscription list."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=5_000)
    category: Literal[
        "trading_activity", "strategy_alerts", "product", "marketing"
    ] | None = None
    public_signup: bool | None = None
    signup_allowed_origins: list[str] | None = Field(default=None, max_length=25)
    status: Literal["active", "paused", "archived"] | None = None


class SubscriptionListResponse(ContractResponseModel):
    list_id: str
    platform_account_id: str
    key: str
    name: str
    description: str | None = None
    kind: Literal["system", "custom"]
    category: Literal[
        "trading_activity", "strategy_alerts", "product", "marketing"
    ]
    public_signup: bool
    public_id: str | None = None
    signup_allowed_origins: list[str]
    status: Literal["active", "paused", "archived"]


class SubscriptionContactResponse(ContractResponseModel):
    contact_id: str
    platform_account_id: str
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    status: Literal["active", "unsubscribed_all", "erased"]
    source: Literal["user_sync", "signup_form", "import", "api", "admin"]
    created_at: datetime
    updated_at: datetime


class ContactSubscriptionResponse(ContractResponseModel):
    list_id: str
    key: str
    name: str
    kind: Literal["system", "custom"]
    status: Literal["pending", "subscribed", "unsubscribed", "cleaned"]
    last_source: Literal[
        "signup_form",
        "import",
        "api",
        "admin",
        "user_settings",
        "preference_center",
        "link_click",
        "one_click",
        "undo",
        "provider",
    ]
    subscribed_at: datetime | None = None
    confirmed_at: datetime | None = None
    unsubscribed_at: datetime | None = None
    updated_at: datetime


class ContactDeliveryResponse(ContractResponseModel):
    delivery_id: str
    notification_type: str
    list_id: str | None = None
    list_name: str | None = None
    channel: Literal["email", "sms", "chat"]
    status: str
    sent_at: datetime | None = None
    created_at: datetime


class ContactDetailResponse(SubscriptionContactResponse):
    subscriptions: list[ContactSubscriptionResponse]
    deliveries: list[ContactDeliveryResponse]


class ContactConsentRequest(BaseModel):
    """Consent evidence supplied by an account API integration."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=64)
    captured_at: datetime
    ip: str | None = Field(default=None, max_length=64)
    user_agent: str | None = Field(default=None, max_length=1_024)
    text_version: str | None = Field(default=None, max_length=128)
    lawful_basis: Literal[
        "consent", "legitimate_interest", "contract", "unknown"
    ] | None = None
    consent_type: Literal["express", "implied", "unknown"] | None = None
    implied_consent_basis: Literal[
        "existing_business_relationship_purchase",
        "existing_business_relationship_inquiry",
        "conspicuous_publication",
        "business_card",
        "other",
    ] | None = None

    @field_validator("captured_at")
    @classmethod
    def captured_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("captured_at must include a timezone")
        return value


class ContactSubscriptionUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    first_name: str | None = Field(default=None, max_length=256)
    last_name: str | None = Field(default=None, max_length=256)
    attributes: dict[str, str] = Field(default_factory=dict, max_length=20)
    country_code: str | None = Field(default=None, max_length=2)
    region_code: str | None = Field(default=None, max_length=16)
    consent: ContactConsentRequest

    @field_validator("attributes")
    @classmethod
    def attribute_values_must_be_short(cls, value: dict[str, str]) -> dict[str, str]:
        if any(
            not key.strip() or len(key) > 128 or len(item) > 256
            for key, item in value.items()
        ):
            raise ValueError(
                "attributes must use non-empty keys and values up to 256 characters"
            )
        return value


class ContactSubscriptionBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ContactSubscriptionUpsertRequest] = Field(
        min_length=1,
        max_length=1_000,
    )
    require_confirmation: bool = True


class ContactSubscriptionDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    emails: list[EmailStr] = Field(min_length=1, max_length=1_000)


class ContactSubscriptionResultResponse(ContractResponseModel):
    email: str
    result: Literal[
        "subscribed",
        "pending",
        "unsubscribed",
        "duplicate",
        "previously_unsubscribed",
        "suppressed",
        "invalid",
    ]
    reason: str | None = None


class ContactSubscriptionBatchResponse(ContractResponseModel):
    results: list[ContactSubscriptionResultResponse]


class ContactImportResponse(ContractResponseModel):
    import_id: str
    list_id: str
    mode: Literal["subscribe", "unsubscribe"]
    status: Literal["queued", "processing", "completed", "failed", "cancelled"]
    counts: dict[str, int]


class ContactImportRowResponse(ContractResponseModel):
    row_number: int
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    result: str | None = None
    reason: str | None = None


class MeSubscriptionResponse(ContractResponseModel):
    list_id: str
    key: str
    name: str
    description: str | None = None
    kind: Literal["system", "custom"]
    category: Literal[
        "trading_activity", "strategy_alerts", "product", "marketing"
    ]
    subscribed: bool


class MeSubscriptionsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[SubscriptionPreferenceChangeRequest] = Field(
        min_length=1,
        max_length=100,
    )


class ContactExportResponse(ContractResponseModel):
    contact: SubscriptionContactResponse
    compliance: dict[str, Any] | None = None
    subscriptions: list[ContactSubscriptionResponse]
    events: list[dict[str, Any]
    ]
    deliveries: list[ContactDeliveryResponse]


class ServicePrincipalCreateRequest(BaseModel):
    """The narrowly scoped permissions for one notification service key."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    scopes: list[
        Literal[
            "notifications:send",
            "notifications:broadcast",
            "notifications:preview",
            "notifications:read",
            "notifications:cancel",
            "lists:read",
            "lists:write",
            "lists:import",
            "contacts:read",
            "contacts:write",
        ]
    ] = Field(min_length=1, max_length=5)
    allowed_list_ids: list[str] | None = Field(default=None, max_length=100)
    allowed_audience_types: list[
        Literal["subscribers", "user", "email", "contact", "contacts", "destination"]
    ] = Field(
        default_factory=lambda: ["user", "email", "contact", "contacts"],
        max_length=6,
    )
    allow_security: bool = False
    allow_raw_html: bool = False
    rate_limit_per_minute: int = Field(default=60, ge=1, le=10_000)
    daily_recipient_quota: int = Field(default=1_000, ge=1, le=1_000_000)
    per_recipient_hourly_cap: int = Field(default=5, ge=1, le=1_000)
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def expiry_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("expires_at must include a timezone")
        return value


class ServicePrincipalResponse(ContractResponseModel):
    id: str
    key_id: str
    platform_account_id: str
    name: str
    scopes: list[str]
    allowed_list_ids: list[str] | None
    allowed_audience_types: list[str]
    allow_security: bool
    allow_raw_html: bool
    rate_limit_per_minute: int
    daily_recipient_quota: int
    per_recipient_hourly_cap: int
    status: Literal["active", "paused", "revoked"]
    expires_at: datetime
    last_used_at: datetime | None
    created_at: datetime


class ServicePrincipalCreateResponse(ContractResponseModel):
    principal: ServicePrincipalResponse
    token: str


class HealthResponse(ContractResponseModel):
    service: str
    status: Literal["ok"]
    version: str


class ComponentHealthResponse(BaseModel):
    name: str
    status: Literal["ok", "warn", "fail"]
    message: str
    details: dict[str, str | list[str]]


class ReadinessResponse(ContractResponseModel):
    service: str
    status: Literal["ok", "degraded", "fail"]
    version: str
    checks: list[ComponentHealthResponse]


class MeResponse(ContractResponseModel):
    user_id: str
    email: EmailStr
    profile_type: Literal["admin", "regular_user"]
    active_platform_account_id: Optional[str]  # noqa: UP007
    accessible_platform_account_ids: list[str]


class ActiveAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_account_id: str = Field(min_length=1)


class PlatformAccountResponse(ContractResponseModel):
    id: str
    name: str
    status: Literal["active", "suspended", "archived", "disabled"]
    default_currency: str
    created_at: str
    allowed_asset_classes: list[str]
    feature_flags: list[str]
    risk_limits: dict[str, str]
    member_count: int
    kill_switch: Literal["inactive", "armed"]


class UserProfileResponse(ContractResponseModel):
    user_id: str
    email: EmailStr
    display_name: str
    profile_type: Literal["admin", "regular_user"]
    status: Literal["active", "invited", "disabled", "archived"]
    assigned_platform_account_id: str | None
    accessible_platform_account_ids: list[str]
    allowed_actions: list[str]
    restricted_actions: list[str]
    last_login_at: str
    active_platform_account_id: str | None = None


class ConnectedAccountResponse(ContractResponseModel):
    id: str
    platform_account_id: str
    provider: Literal["Alpaca", "Manual CSV", "Charles Schwab", "Robinhood Crypto"]
    nickname: str
    kind: Literal["paper", "live_read_only", "live_executable"]
    status: Literal["active", "inactive"] = "active"
    equity: float
    cash: float
    buying_power: float
    freshness: Literal["fresh", "stale", "incomplete", "missing"]
    reconciliation_status: Literal["reconciled", "unreconciled"]
    sync_status: Literal["synced", "needs_sync"]
    request_metadata: list[ProviderRequestMetadataResponse]
    provider_account_id: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    last_attempted_refresh_at: str | None = None
    last_successful_refresh_at: str | None = None
    sync_error: str | None = None


class CreateAlpacaBrokerCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["paper", "live"] = "paper"
    nickname: str = Field(default="Alpaca Paper", min_length=1, max_length=80)
    api_key: SecretStr = Field(min_length=1)
    api_secret: SecretStr = Field(min_length=1)
    is_default: bool = True


class UpdateBrokerCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_default: bool | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1)
    api_secret: SecretStr | None = Field(default=None, min_length=1)
    app_key: SecretStr | None = Field(default=None, min_length=1)
    app_secret: SecretStr | None = Field(default=None, min_length=1)
    refresh_token: SecretStr | None = Field(default=None, min_length=1)
    redirect_uri: str | None = Field(default=None, min_length=1, max_length=300)
    base64_private_key: SecretStr | None = Field(default=None, min_length=1)


class ValidateAlpacaBrokerCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["paper", "live"] = "paper"
    api_key: SecretStr = Field(min_length=1)
    api_secret: SecretStr = Field(min_length=1)


class CreateSchwabBrokerCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    nickname: str = Field(default="Charles Schwab", min_length=1, max_length=80)
    app_key: SecretStr = Field(min_length=1)
    app_secret: SecretStr = Field(min_length=1)
    refresh_token: SecretStr = Field(min_length=1)
    redirect_uri: str = Field(min_length=1, max_length=300)
    account_hash: str = Field(min_length=1, max_length=160)
    is_default: bool = True


class SchwabBrokerAccountSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_hash: str = Field(min_length=1, max_length=160)
    nickname: str | None = Field(default=None, min_length=1, max_length=80)


class CreateSchwabBrokerCredentialsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    nickname: str = Field(default="Charles Schwab", min_length=1, max_length=80)
    app_key: SecretStr = Field(min_length=1)
    app_secret: SecretStr = Field(min_length=1)
    refresh_token: SecretStr = Field(min_length=1)
    redirect_uri: str = Field(min_length=1, max_length=300)
    accounts: list[SchwabBrokerAccountSelectionRequest] = Field(
        min_length=1,
        max_length=25,
    )
    default_account_hash: str | None = Field(default=None, min_length=1, max_length=160)


class SchwabOAuthStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    app_key: str = Field(min_length=1, max_length=200)
    redirect_uri: str = Field(min_length=1, max_length=300)


class SchwabOAuthStartResponse(BaseModel):
    provider: Literal["schwab"]
    environment: Literal["live"]
    authorization_url: str
    state: str
    expires_at: str


class SchwabOAuthConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    nickname: str = Field(default="Charles Schwab", min_length=1, max_length=80)
    app_key: SecretStr = Field(min_length=1)
    app_secret: SecretStr = Field(min_length=1)
    code: SecretStr = Field(min_length=1)
    redirect_uri: str = Field(min_length=1, max_length=300)
    state: str = Field(min_length=1, max_length=4096)
    accounts: list[SchwabBrokerAccountSelectionRequest] = Field(
        min_length=1,
        max_length=25,
    )
    default_account_hash: str | None = Field(default=None, min_length=1, max_length=160)


class SchwabOAuthAccountDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    app_key: SecretStr = Field(min_length=1)
    app_secret: SecretStr = Field(min_length=1)
    code: SecretStr = Field(min_length=1)
    redirect_uri: str = Field(min_length=1, max_length=300)
    state: str = Field(min_length=1, max_length=4096)


class SchwabDiscoveredAccountResponse(BaseModel):
    account_hash: str
    account_number_last4: str | None
    display_name: str


class SchwabOAuthAccountDiscoveryResponse(BaseModel):
    provider: Literal["schwab"]
    environment: Literal["live"]
    oauth_exchange_token: str
    accounts: list[SchwabDiscoveredAccountResponse]
    expires_at: str


class SchwabOAuthConnectDiscoveredAccountsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    nickname: str = Field(default="Charles Schwab", min_length=1, max_length=80)
    oauth_exchange_token: SecretStr = Field(min_length=1)
    accounts: list[SchwabBrokerAccountSelectionRequest] = Field(
        min_length=1,
        max_length=25,
    )
    default_account_hash: str | None = Field(default=None, min_length=1, max_length=160)


class CreateRobinhoodBrokerCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    nickname: str = Field(default="Robinhood Crypto", min_length=1, max_length=80)
    api_key: SecretStr = Field(min_length=1)
    base64_private_key: SecretStr = Field(min_length=1)
    account_number: str = Field(min_length=1, max_length=80)
    api_version: Literal["v2"] = "v2"
    is_default: bool = True


class RobinhoodCryptoAccountSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_number: str = Field(min_length=1, max_length=80)
    nickname: str | None = Field(default=None, min_length=1, max_length=80)


class CreateRobinhoodBrokerCredentialsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    nickname: str = Field(default="Robinhood Crypto", min_length=1, max_length=80)
    api_key: SecretStr = Field(min_length=1)
    base64_private_key: SecretStr = Field(min_length=1)
    accounts: list[RobinhoodCryptoAccountSelectionRequest] = Field(
        min_length=1,
        max_length=25,
    )
    default_account_number: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
    )
    api_version: Literal["v2"] = "v2"


class RobinhoodCryptoAccountDiscoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["live"] = "live"
    api_key: SecretStr = Field(min_length=1)
    base64_private_key: SecretStr = Field(min_length=1)


class RobinhoodCryptoDiscoveredAccountResponse(BaseModel):
    account_number: str
    account_number_last4: str | None
    display_name: str
    status: str
    buying_power: str | None = None
    buying_power_currency: str | None = None
    fee_tier: str | None = None


class RobinhoodCryptoAccountDiscoveryResponse(BaseModel):
    provider: Literal["robinhood"]
    environment: Literal["live"]
    accounts: list[RobinhoodCryptoDiscoveredAccountResponse]
    request_metadata: list[ProviderRequestMetadataResponse]


class BrokerCredentialFieldResponse(BaseModel):
    key: str
    label: str
    required: bool
    secret: bool
    help_text: str


BrokerCapability = Literal[
    "credential_storage",
    "credential_validation",
    "account_discovery",
    "account_read",
    "portfolio_sync",
    "positions_read",
    "orders_read",
    "fills_read",
    "market_data",
    "order_preview",
    "order_submit",
    "order_modify",
    "order_cancel",
    "paper_trading",
    "live_trading",
]


PredictionMarketCapability = Literal[
    "market_discovery",
    "market_data",
    "orderbook_read",
    "watchlist",
    "simulated_trading",
    "strategy_ideas",
    "operations_readiness",
    "credential_storage",
    "credential_validation",
    "geoblock_check",
    "order_preview",
    "order_submit",
    "order_cancel",
    "position_sync",
    "resolution_sync",
    "redeem",
]


class PredictionMarketIntegrationSetupResponse(BaseModel):
    provider: Literal["polymarket"]
    label: str
    venue_type: Literal["prediction_market"]
    trading_scope: str
    supported_environments: list[Literal["public", "live"]]
    supported_collateral_currencies: list[str]
    supported_asset_classes: list[str]
    capabilities: list[PredictionMarketCapability]
    execution_status: Literal["read_only", "disabled", "enabled"]
    official_docs_url: str
    required_fields: list[BrokerCredentialFieldResponse]
    setup_steps: list[str]
    limitations: list[str]


PredictionMarketStatus = Literal["open", "closed", "resolved"]
PredictionMarketDataStatus = Literal["fresh", "stale", "incomplete", "missing"]
PredictionMarketResolutionStatus = Literal[
    "pending",
    "resolved",
    "disputed",
    "voided",
    "unknown",
]
PredictionMarketResearchConfidence = Literal["low", "medium", "high"]
PredictionMarketMetadataSyncGateStatus = Literal["blocked"]
PredictionMarketOrderbookSyncGateStatus = Literal["blocked"]
PredictionMarketSimulatedOrderSide = Literal["buy"]
PredictionMarketSimulatedOrderType = Literal["limit"]
PredictionMarketRealOrderPreviewStatus = Literal["blocked"]
PredictionMarketRealOrderSubmitStatus = Literal["blocked"]
PredictionMarketRealOrderCancelStatus = Literal["blocked"]
PredictionMarketRealOrderReconciliationGateStatus = Literal["blocked"]
PredictionMarketRedemptionStatus = Literal["blocked"]
PredictionMarketResolutionSyncGateStatus = Literal["blocked"]
PredictionMarketRiskPolicyStatus = Literal["static_default"]
PredictionMarketRiskEvaluationStatus = Literal["passed", "blocked"]
PredictionMarketStrategyStatus = Literal["draft"]
PredictionMarketStrategySignalStatus = Literal["eligible", "watch", "blocked"]
PredictionMarketOperationsReadinessStatus = Literal[
    "ready",
    "degraded",
    "blocked",
]
PredictionMarketOperationsCheckStatus = Literal["ok", "warn", "blocked"]
PredictionMarketOperationsRequiredFor = Literal[
    "read_only",
    "simulation",
    "real_execution",
    "worker_sync",
]
PredictionMarketRealOrderStatus = Literal[
    "pending",
    "open",
    "partially_filled",
    "filled",
    "canceled",
    "rejected",
    "failed",
    "settlement_pending",
]
PredictionMarketOrderReconciliationStatus = Literal[
    "not_started",
    "pending",
    "reconciled",
    "unavailable",
]
PredictionMarketPositionSyncGateStatus = Literal["blocked"]
PredictionMarketPositionSyncGateCheckStatus = Literal["blocked", "not_implemented"]
PredictionMarketPositionStatus = Literal[
    "open",
    "closed",
    "resolved",
    "redeemable",
]
PredictionMarketPositionResolutionStatus = Literal[
    "pending",
    "won",
    "lost",
    "voided",
    "redeemable",
    "unknown",
]
PredictionMarketPositionSyncStatus = Literal[
    "not_configured",
    "pending",
    "synced",
    "stale",
    "unavailable",
]
PredictionMarketCredentialReadinessStatus = Literal[
    "not_configured",
    "pending_validation",
    "ready",
    "invalid",
    "disabled",
]
PredictionMarketCredentialValidationStatus = Literal[
    "unavailable",
    "not_validated",
    "valid",
    "invalid",
]
PredictionMarketGeoblockStatus = Literal[
    "not_checked",
    "allowed",
    "blocked",
    "unknown",
    "failed",
]
PredictionMarketComplianceStatus = Literal[
    "not_reviewed",
    "approved",
    "blocked",
]
PredictionMarketComplianceCheckStatus = Literal[
    "not_checked",
    "passed",
    "blocked",
    "not_implemented",
]


class PredictionMarketOutcomeResponse(BaseModel):
    outcome_token_id: str
    label: str
    price: float | None


class PredictionMarketSearchResultResponse(BaseModel):
    provider: Literal["polymarket"]
    event_id: str
    event_slug: str
    event_title: str
    market_id: str
    market_slug: str
    market_question: str
    condition_id: str
    status: PredictionMarketStatus
    category: str
    tags: list[str]
    volume_usd: float
    liquidity_usd: float
    close_time: str | None
    resolution_status: PredictionMarketResolutionStatus
    resolution_source: str | None
    resolved_outcome_token_id: str | None
    resolved_outcome_label: str | None
    resolution_checked_at: str | None
    outcomes: list[PredictionMarketOutcomeResponse]
    data_status: PredictionMarketDataStatus
    last_synced_at: str


class PredictionMarketSearchResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    query: str
    status: PredictionMarketStatus | None
    source: Literal["static_sample", "unavailable"]
    raw_payload_stored: Literal[False]
    generated_at: str
    markets: list[PredictionMarketSearchResultResponse]


class PredictionMarketDetailResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    source: Literal["static_sample"]
    raw_payload_stored: Literal[False]
    generated_at: str
    market: PredictionMarketSearchResultResponse
    related_markets: list[PredictionMarketSearchResultResponse]


class PredictionMarketMetadataSyncGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    event_id: str
    market_id: str
    market_question: str
    sync_status: PredictionMarketMetadataSyncGateStatus
    sync_accepted: Literal[False]
    worker_job_queued: Literal[False]
    provider_request_attempted: Literal[False]
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    generated_at: str
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]


class PredictionMarketOrderbookLevelResponse(BaseModel):
    price: float
    size: float


class PredictionMarketPriceHistoryPointResponse(BaseModel):
    timestamp: str
    price: float
    volume_usd: float


class PredictionMarketOutcomeOrderbookResponse(BaseModel):
    outcome_token_id: str
    label: str
    data_status: PredictionMarketDataStatus
    bids: list[PredictionMarketOrderbookLevelResponse]
    asks: list[PredictionMarketOrderbookLevelResponse]
    best_bid: float | None
    best_ask: float | None
    midpoint: float | None
    spread: float | None
    last_trade_price: float | None
    depth_usd: float
    price_history: list[PredictionMarketPriceHistoryPointResponse]
    last_synced_at: str


class PredictionMarketOrderbookResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    market_id: str
    source: Literal["static_sample"]
    raw_payload_stored: Literal[False]
    generated_at: str
    outcomes: list[PredictionMarketOutcomeOrderbookResponse]


class PredictionMarketOrderbookSyncGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    market_id: str
    market_question: str
    sync_status: PredictionMarketOrderbookSyncGateStatus
    sync_accepted: Literal[False]
    worker_job_queued: Literal[False]
    provider_request_attempted: Literal[False]
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    generated_at: str
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]


class PredictionMarketSimulatedOrderPreviewResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    market_id: str
    market_question: str
    outcome_token_id: str
    outcome_label: str
    side: PredictionMarketSimulatedOrderSide
    order_type: PredictionMarketSimulatedOrderType
    size: float
    limit_price: float
    implied_probability: float
    estimated_fill_price: float | None
    estimated_filled_size: float
    remaining_size: float
    estimated_cost_usd: float
    max_loss_usd: float
    max_payout_usd: float
    scenario_if_win_usd: float
    scenario_if_lose_usd: float
    liquidity_available: float
    slippage: float | None
    data_status: PredictionMarketDataStatus
    source: Literal["static_orderbook_sample"]
    simulation_only: Literal[True]
    warnings: list[str]
    created_at: str
    expires_at: str


class PredictionMarketSimulatedOrderPreviewsResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    source: Literal["memory"]
    generated_at: str
    previews: list[PredictionMarketSimulatedOrderPreviewResponse]


class CreatePredictionMarketSimulatedOrderPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_id: str = Field(min_length=1)
    outcome_token_id: str = Field(min_length=1)
    side: PredictionMarketSimulatedOrderSide
    order_type: PredictionMarketSimulatedOrderType
    size: float = Field(gt=0)
    limit_price: float = Field(ge=0, le=1)


class PredictionMarketRealOrderPreviewGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    market_id: str
    market_question: str
    outcome_token_id: str
    outcome_label: str
    side: PredictionMarketSimulatedOrderSide
    order_type: PredictionMarketSimulatedOrderType
    size: float
    limit_price: float
    requested_cost_usd: float
    status: PredictionMarketRealOrderPreviewStatus
    submit_enabled: Literal[False]
    provider_request_attempted: Literal[False]
    provider_order_id: None
    raw_payload_stored: Literal[False]
    preview_expires_at: None
    source: Literal["static_policy_gate"]
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]
    created_at: str


class CreatePredictionMarketRealOrderPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_id: str = Field(min_length=1)
    outcome_token_id: str = Field(min_length=1)
    side: PredictionMarketSimulatedOrderSide
    order_type: PredictionMarketSimulatedOrderType
    size: float = Field(gt=0)
    limit_price: float = Field(ge=0, le=1)


class PredictionMarketRealOrderSubmitGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    preview_id: str
    idempotency_key: str
    status: PredictionMarketRealOrderSubmitStatus
    submit_accepted: Literal[False]
    provider_request_attempted: Literal[False]
    provider_order_id: None
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]
    created_at: str


class CreatePredictionMarketRealOrderSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preview_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)


class PredictionMarketRealOrderCancelGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    order_id: str
    status: PredictionMarketRealOrderCancelStatus
    cancel_accepted: Literal[False]
    provider_request_attempted: Literal[False]
    provider_order_id: None
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]
    created_at: str


class PredictionMarketRealOrderReconciliationGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    reconciliation_status: PredictionMarketRealOrderReconciliationGateStatus
    reconciliation_accepted: Literal[False]
    worker_job_queued: Literal[False]
    provider_request_attempted: Literal[False]
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]
    created_at: str


class PredictionMarketRealOrderResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    market_id: str
    market_question: str
    outcome_token_id: str
    outcome_label: str
    side: PredictionMarketSimulatedOrderSide
    order_type: PredictionMarketSimulatedOrderType
    size: float
    limit_price: float
    filled_size: float
    average_fill_price: float | None
    status: PredictionMarketRealOrderStatus
    provider_order_id: str | None
    provider_status: str | None
    submitted_at: str | None
    updated_at: str
    cancel_supported: Literal[False]
    reconciliation_status: PredictionMarketOrderReconciliationStatus
    raw_payload_stored: Literal[False]


class PredictionMarketRealOrderFiltersResponse(BaseModel):
    market_id: str | None
    status: PredictionMarketRealOrderStatus | None


class PredictionMarketRealOrdersResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    source: Literal["static_policy_gate"]
    raw_payload_stored: Literal[False]
    generated_at: str
    filters: PredictionMarketRealOrderFiltersResponse
    orders: list[PredictionMarketRealOrderResponse]


class PredictionMarketPositionResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    event_id: str
    event_title: str
    market_id: str
    market_question: str
    condition_id: str
    outcome_token_id: str
    outcome_label: str
    quantity: float
    average_entry_price: float | None
    current_price: float | None
    current_estimated_value_usd: float | None
    cost_basis_usd: float | None
    unrealized_pnl_usd: float | None
    realized_pnl_usd: float | None
    redeemable_usd: float | None
    status: PredictionMarketPositionStatus
    resolution_status: PredictionMarketPositionResolutionStatus
    data_status: PredictionMarketDataStatus
    last_synced_at: str | None
    raw_payload_stored: Literal[False]
    warnings: list[str]


class PredictionMarketPositionFiltersResponse(BaseModel):
    status: PredictionMarketPositionStatus | None


class PredictionMarketPositionsResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    source: Literal["static_policy_gate"]
    sync_status: PredictionMarketPositionSyncStatus
    raw_payload_stored: Literal[False]
    generated_at: str
    filters: PredictionMarketPositionFiltersResponse
    warnings: list[str]
    positions: list[PredictionMarketPositionResponse]


class PredictionMarketPositionSyncGateCheckResponse(BaseModel):
    id: str
    label: str
    status: PredictionMarketPositionSyncGateCheckStatus
    required_before_sync: bool


class PredictionMarketPositionSyncGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    sync_status: PredictionMarketPositionSyncGateStatus
    sync_accepted: Literal[False]
    worker_job_queued: Literal[False]
    provider_request_attempted: Literal[False]
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    generated_at: str
    checks: list[PredictionMarketPositionSyncGateCheckResponse]
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]


class PredictionMarketSecretRequirementResponse(BaseModel):
    id: str
    label: str
    storage: Literal["backend_vault_required"]
    status: Literal["required", "stored", "not_supported"]


class PredictionMarketCredentialReadinessResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    environment: Literal["live"]
    credential_status: PredictionMarketCredentialReadinessStatus
    validation_status: PredictionMarketCredentialValidationStatus
    wallet_address: str | None
    funder_address: str | None
    last_validated_at: str | None
    execution_enabled: Literal[False]
    source: Literal["metadata_only"]
    generated_at: str
    required_secrets: list[PredictionMarketSecretRequirementResponse]
    blocked_reasons: list[str]


class PredictionMarketComplianceCheckResponse(BaseModel):
    id: str
    label: str
    status: PredictionMarketComplianceCheckStatus
    required_before_execution: bool


class PredictionMarketComplianceGateResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    environment: Literal["live"]
    geoblock_status: PredictionMarketGeoblockStatus
    compliance_status: PredictionMarketComplianceStatus
    account_execution_status: Literal["disabled"]
    execution_enabled: Literal[False]
    requires_refresh_before_order: Literal[True]
    source: Literal["static_policy_gate"]
    checked_at: str | None
    generated_at: str
    checks: list[PredictionMarketComplianceCheckResponse]
    blocked_reasons: list[str]


class PredictionMarketRedemptionCheckResponse(BaseModel):
    id: str
    label: str
    status: PredictionMarketComplianceCheckStatus
    required_before_redemption: bool


class PredictionMarketRedemptionGateResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    environment: Literal["live"]
    redemption_status: PredictionMarketRedemptionStatus
    redeem_enabled: Literal[False]
    requires_refresh_before_redeem: Literal[True]
    provider_request_attempted: Literal[False]
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    checked_at: str | None
    generated_at: str
    checks: list[PredictionMarketRedemptionCheckResponse]
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]


class PredictionMarketResolutionSyncGateCheckResponse(BaseModel):
    id: str
    label: str
    status: PredictionMarketComplianceCheckStatus
    required_before_resolution_sync: bool


class PredictionMarketResolutionSyncGateResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    environment: Literal["live"]
    sync_status: PredictionMarketResolutionSyncGateStatus
    sync_accepted: Literal[False]
    worker_job_queued: Literal[False]
    provider_request_attempted: Literal[False]
    raw_payload_stored: Literal[False]
    source: Literal["static_policy_gate"]
    checked_at: str | None
    generated_at: str
    checks: list[PredictionMarketResolutionSyncGateCheckResponse]
    blocked_reason_codes: list[str]
    blocked_reasons: list[str]


class PredictionMarketRiskPolicyResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    policy_status: PredictionMarketRiskPolicyStatus
    enforcement_mode: Literal["metadata_only"]
    source: Literal["static_default_policy"]
    generated_at: str
    max_order_notional_usd: float
    max_market_exposure_usd: float
    max_event_exposure_usd: float
    max_category_exposure_usd: float
    min_liquidity_usd: float
    allowed_categories: list[str]
    blocked_categories: list[str]
    requires_risk_check_before_preview: Literal[True]
    requires_risk_check_before_submit: Literal[True]
    risk_evaluation_enabled: Literal[True]
    warnings: list[str]


class PredictionMarketRiskEvaluationCheckResponse(BaseModel):
    id: str
    label: str
    status: PredictionMarketRiskEvaluationStatus
    reason_codes: list[str]
    observed_value_usd: float | None
    limit_value_usd: float | None


class PredictionMarketRiskEvaluationResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    status: PredictionMarketRiskEvaluationStatus
    enforcement_mode: Literal["standalone_check"]
    enforcement_enabled: Literal[False]
    market_id: str
    market_question: str
    outcome_token_id: str
    outcome_label: str
    event_id: str
    category: str
    requested_notional_usd: float
    projected_market_exposure_usd: float
    projected_event_exposure_usd: float
    projected_category_exposure_usd: float
    source: Literal["static_policy_evaluation"]
    generated_at: str
    checks: list[PredictionMarketRiskEvaluationCheckResponse]
    warnings: list[str]


class CreatePredictionMarketRiskEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_id: str = Field(min_length=1)
    outcome_token_id: str = Field(min_length=1)
    side: PredictionMarketSimulatedOrderSide
    order_type: PredictionMarketSimulatedOrderType
    size: float = Field(gt=0)
    limit_price: float = Field(ge=0, le=1)


class PredictionMarketStrategySimulatedPreviewDraftResponse(BaseModel):
    market_id: str
    outcome_token_id: str
    side: PredictionMarketSimulatedOrderSide
    order_type: PredictionMarketSimulatedOrderType
    size: float
    limit_price: float
    simulation_only: Literal[True]
    real_execution_enabled: Literal[False]


class PredictionMarketStrategyCandidateResponse(BaseModel):
    market_id: str
    market_question: str
    event_id: str
    category: str
    outcome_token_id: str
    outcome_label: str
    current_probability: float | None
    target_probability_min: float
    target_probability_max: float
    suggested_limit_price: float | None
    liquidity_usd: float
    volume_usd: float
    signal_status: PredictionMarketStrategySignalStatus
    simulated_preview_eligible: bool
    simulated_preview_draft: (
        PredictionMarketStrategySimulatedPreviewDraftResponse | None
    )
    real_execution_enabled: Literal[False]
    reason_codes: list[str]


class PredictionMarketStrategyIdeaResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    venue: Literal["polymarket"]
    name: str
    description: str
    status: PredictionMarketStrategyStatus
    source: Literal["static_strategy_sample"]
    categories: list[str]
    min_liquidity_usd: float
    probability_min: float
    probability_max: float
    simulated_preview_enabled: Literal[True]
    real_execution_enabled: Literal[False]
    backtest_available: Literal[True]
    backtest_window_days: int
    backtest_sample_count: int
    backtest_win_rate: float
    backtest_average_return_usd: float
    backtest_max_drawdown_usd: float
    reason_codes: list[str]
    candidates: list[PredictionMarketStrategyCandidateResponse]
    warnings: list[str]
    created_at: str
    updated_at: str


class PredictionMarketStrategyIdeasResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    source: Literal["static_strategy_sample", "unavailable"]
    generated_at: str
    strategies: list[PredictionMarketStrategyIdeaResponse]


class PredictionMarketOperationsReadinessCheckResponse(BaseModel):
    id: str
    label: str
    status: PredictionMarketOperationsCheckStatus
    required_for: PredictionMarketOperationsRequiredFor
    message: str
    configured_env: list[str]
    missing_env: list[str]
    reason_codes: list[str]


class PredictionMarketOperationsReadinessResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    status: PredictionMarketOperationsReadinessStatus
    source: Literal["runtime_env_metadata"]
    generated_at: str
    provider_request_attempted: Literal[False]
    raw_payload_stored: Literal[False]
    checks: list[PredictionMarketOperationsReadinessCheckResponse]
    warnings: list[str]


class PredictionMarketWatchlistItemResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["polymarket"]
    market_id: str
    market: PredictionMarketSearchResultResponse
    note: str | None
    tags: list[str]
    thesis: str | None
    probability_estimate: float | None
    confidence: PredictionMarketResearchConfidence | None
    created_at: str
    updated_at: str


class PredictionMarketWatchlistResponse(BaseModel):
    platform_account_id: str
    provider: Literal["polymarket"]
    source: Literal["memory"]
    generated_at: str
    items: list[PredictionMarketWatchlistItemResponse]


class CreatePredictionMarketWatchlistItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    market_id: str = Field(min_length=1)
    note: str | None = Field(default=None, max_length=240)
    tags: list[str] = Field(default_factory=list, max_length=8)
    thesis: str | None = Field(default=None, max_length=1000)
    probability_estimate: float | None = Field(default=None, ge=0, le=1)
    confidence: PredictionMarketResearchConfidence | None = None


class UpdatePredictionMarketWatchlistItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=240)
    tags: list[str] | None = Field(default=None, max_length=8)
    thesis: str | None = Field(default=None, max_length=1000)
    probability_estimate: float | None = Field(default=None, ge=0, le=1)
    confidence: PredictionMarketResearchConfidence | None = None


class BrokerIntegrationSetupResponse(BaseModel):
    provider: Literal["alpaca", "schwab", "robinhood"]
    label: str
    trading_scope: str
    supported_environments: list[Literal["paper", "live"]]
    supported_asset_classes: list[str]
    capabilities: list[BrokerCapability]
    official_docs_url: str
    required_fields: list[BrokerCredentialFieldResponse]
    setup_steps: list[str]
    limitations: list[str]


class BrokerCredentialResponse(BaseModel):
    id: str
    connected_broker_account_id: str
    platform_account_id: str
    provider: Literal["alpaca", "schwab", "robinhood"]
    environment: Literal["paper", "live"]
    credential_source: Literal["user_supplied"]
    secret_last4: str
    provider_account_id: str | None
    status: Literal[
        "pending_validation",
        "active",
        "invalid",
        "revoked",
        "rotated",
    ]
    readiness_status: Literal[
        "stored",
        "validated",
        "invalid",
        "revoked",
        "rotated",
    ] = "stored"
    validation_status: Literal[
        "validated",
        "pending",
        "unavailable",
        "failed",
        "revoked",
        "rotated",
    ] = "unavailable"
    sync_status: Literal[
        "ready",
        "pending_validation",
        "unavailable",
        "disabled",
    ] = "unavailable"
    execution_status: Literal[
        "ready",
        "pending_validation",
        "unavailable",
        "disabled",
    ] = "unavailable"
    is_default: bool
    last_validated_at: str | None
    last_used_at: str | None
    created_at: str


class BrokerCredentialValidationResponse(BaseModel):
    id: str
    platform_account_id: str
    connected_broker_account_id: str | None
    broker_credential_id: str | None
    provider: Literal["alpaca", "schwab", "robinhood"]
    environment: Literal["paper", "live"]
    outcome: Literal["validated", "failed"]
    provider_account_id: str | None
    provider_status: str | None
    provider_status_code: int | None
    error_category: str | None
    request_metadata: ProviderRequestMetadataResponse
    created_at: str


class UpdateBrokerFallbackPolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["paper", "live"] = "paper"
    fallback_allowed: bool
    reason: str | None = Field(default=None, max_length=240)


class BrokerFallbackPolicyResponse(BaseModel):
    id: str | None
    platform_account_id: str
    provider: Literal["alpaca"]
    environment: Literal["paper", "live"]
    fallback_source: Literal["env_paper_fallback"]
    fallback_allowed: bool
    fallback_available: bool
    status: Literal["active", "disabled"]
    reason: str | None
    display_label: str
    raw_credentials_exposed: Literal[False]
    last_used_at: str | None
    updated_at: str | None


class BrokerCredentialResolutionResponse(BaseModel):
    platform_account_id: str
    provider: Literal["alpaca", "schwab", "robinhood"]
    environment: Literal["paper", "live"]
    credential_source: Literal["user_supplied", "env_paper_fallback", "none"]
    broker_credential_id: str | None
    connected_broker_account_id: str | None
    fallback_policy_id: str | None
    fallback_allowed: bool
    fallback_available: bool
    display_label: str
    reason_codes: list[str]
    credential_audit_event_id: str | None
    local_audit_event_id: str | None
    raw_credentials_exposed: Literal[False]


class BrokerCredentialResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["alpaca", "schwab", "robinhood"] = "alpaca"
    environment: Literal["paper", "live"] = "paper"
    connected_broker_account_id: str | None = Field(default=None, min_length=1)
    provider_account_id: str | None = Field(default=None, min_length=1, max_length=160)


class ConnectedAccountPositionResponse(BaseModel):
    connected_financial_account_id: str
    symbol: str
    quantity: float
    market_value: float
    average_entry_price: float | None
    data_status: Literal["fresh", "stale", "incomplete", "missing"]


class PortfolioOrderFillResponse(BaseModel):
    filled_quantity: float
    average_fill_price: float | None
    filled_at: str | None


class PortfolioOrderResponse(BaseModel):
    provider_order_id: str
    client_order_id: str | None
    symbol: str
    side: Literal["buy", "sell"]
    notional: float
    quantity: float | None
    status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    filled: PortfolioOrderFillResponse
    submitted_at: str
    data_status: Literal["fresh", "stale", "incomplete", "missing"] = "fresh"
    provider_status: str | None = None


class PortfolioHoldingResponse(BaseModel):
    holding_type: Literal["stock", "cash"]
    symbol: str
    quantity: float | None
    market_value: float
    allocation_pct: float
    average_entry_price: float | None = None
    data_status: Literal["fresh", "stale", "incomplete", "missing"]


class ProviderRequestMetadataResponse(BaseModel):
    provider: Literal["ALPACA", "SCHWAB", "ROBINHOOD", "POLYMARKET"]
    provider_environment: Literal["paper", "live", "real"]
    request_id: str
    endpoint: str
    requested_at: str
    raw_payload_stored: Literal[False]
    source: Literal["provider", "static_fixture"] = "provider"
    feed: str | None = None


class AlpacaRequestMetadataResponse(ProviderRequestMetadataResponse):
    provider: Literal["ALPACA"]
    provider_environment: Literal["paper", "real"]


class PriceHistoryBarResponse(BaseModel):
    symbol: str
    timestamp: str
    open: float
    high: float
    low: float
    close: float


class PriceHistoryResponse(BaseModel):
    platform_account_id: str
    symbol: str
    start_date: str
    end_date: str
    timeframe: Literal["1Day", "1Hour"]
    adjustment: Literal["raw", "split", "dividend", "all"]
    data_status: Literal["fresh", "stale", "incomplete", "missing"]
    bars: list[PriceHistoryBarResponse]
    request_metadata: AlpacaRequestMetadataResponse
    warnings: list[str]


class PortfolioPerformanceResponse(BaseModel):
    day_change: float | None = None
    day_change_pct: float | None = None
    day_period: str | None = None
    day_source: Literal["provider_account", "unavailable"] = "unavailable"
    period_change: float | None = None
    period_change_pct: float | None = None
    period_start: str | None = None
    period_end: str | None = None
    period_source: Literal["snapshot_history", "unavailable"] = "unavailable"
    cash_flows: float | None = None
    fees: float | None = None
    other_adjustments: float | None = None


class ProviderTransactionEvidenceResponse(BaseModel):
    source_id: str
    evidence_type: Literal["fill", "fee", "cash_flow", "other_adjustment"]
    provider_activity_type: str
    connected_financial_account_id: str
    source_timestamp: str
    provider_created_at: str | None = None
    evaluated_period_start: str | None = None
    evaluated_period_end: str | None = None
    data_status: Literal["fresh", "stale", "incomplete", "missing"] = "fresh"
    symbol: str | None = None
    side: Literal["buy", "sell"] | None = None
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None
    order_id: str | None = None
    limitations: list[str] = Field(default_factory=list)


class PerformanceSourceResponse(BaseModel):
    source_id: str
    source_type: Literal["portfolio_snapshot", "paper_order", "provider_transaction"]
    connected_financial_account_id: str | None = None
    recorded_at: str
    data_status: Literal["fresh", "stale", "incomplete", "missing"]
    evaluated_period_start: str | None = None
    evaluated_period_end: str | None = None
    limitations: list[str] = Field(default_factory=list)


class PerformanceAttributionRowResponse(BaseModel):
    attribution_type: Literal["account", "strategy", "position"]
    id: str
    label: str
    connected_financial_account_id: str | None = None
    connected_financial_account_ids: list[str] = Field(default_factory=list)
    strategy_id: str | None = None
    strategy_version_ids: list[str] = Field(default_factory=list)
    symbol: str | None = None
    quantity: float | None = None
    market_value: float | None = None
    allocation_pct: float | None = None
    activity_count: int = Field(default=0, ge=0)
    activity_notional: float = Field(default=0, ge=0)
    realized_pnl: float | None = None
    unrealized_pnl: float | None = None
    cash_flows: float | None = None
    fees: float | None = None
    other_adjustments: float | None = None
    net_pnl: float | None = None
    net_pnl_pct: float | None = None
    observed_equity_change: float | None = None
    observed_equity_change_pct: float | None = None
    data_status: Literal["fresh", "stale", "incomplete", "missing"]
    attribution_status: Literal["complete", "partial", "unavailable"]
    source_ids: list[str] = Field(default_factory=list)
    source_times: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class PerformanceAuditCoverageResponse(BaseModel):
    event_count: int = Field(ge=0)
    recommendation_count: int = Field(ge=0)
    approval_count: int = Field(ge=0)
    risk_decision_count: int = Field(ge=0)
    order_count: int = Field(ge=0)
    fill_count: int = Field(ge=0)
    override_count: int = Field(ge=0)
    operator_action_count: int = Field(ge=0)
    append_only: Literal[True] = True
    raw_payloads_stored: Literal[False] = False
    missing_event_types: list[str] = Field(default_factory=list)
    missing_object_ids: list[str] = Field(default_factory=list)


class PerformanceAttributionResponse(BaseModel):
    platform_account_id: str
    period_start: str | None = None
    period_end: str | None = None
    generated_at: str
    total_equity: float
    realized_pnl: float | None = None
    unrealized_pnl: float | None = None
    cash_flows: float | None = None
    fees: float | None = None
    other_adjustments: float | None = None
    net_pnl: float | None = None
    net_pnl_pct: float | None = None
    observed_equity_change: float | None = None
    observed_equity_change_pct: float | None = None
    freshness_status: Literal["fresh", "stale", "incomplete", "missing"]
    attribution_status: Literal["complete", "partial", "unavailable"]
    account_attributions: list[PerformanceAttributionRowResponse]
    strategy_attributions: list[PerformanceAttributionRowResponse]
    position_attributions: list[PerformanceAttributionRowResponse]
    source_data: list[PerformanceSourceResponse]
    audit_coverage: PerformanceAuditCoverageResponse
    audit_events: list[AuditEventResponse] = Field(default_factory=list)
    transaction_evidence_status: Literal["complete", "partial", "unavailable"] = (
        "unavailable"
    )
    transaction_evidence_limitations: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class PortfolioSnapshotResponse(ContractResponseModel):
    id: str
    platform_account_id: str
    connected_financial_account_id: str
    provider: Literal["Alpaca", "Manual CSV", "Charles Schwab", "Robinhood Crypto"]
    provider_environment: Literal["paper", "live_read_only", "manual"]
    currency: str
    total_equity: float
    stock_market_value: float
    cash_balance: float
    cash_allocation_pct: float
    holdings: list[PortfolioHoldingResponse]
    freshness_status: Literal["fresh", "stale", "incomplete", "missing"]
    reconciliation_status: Literal["reconciled", "unreconciled"]
    as_of: str
    provider_observation_id: str | None = None
    sync_started_at: str | None = None
    performance: PortfolioPerformanceResponse = Field(
        default_factory=PortfolioPerformanceResponse
    )
    source: Literal[
        "alpaca_account_sync",
        "schwab_account_sync",
        "robinhood_account_sync",
        "manual_import",
    ]
    request_metadata: list[ProviderRequestMetadataResponse]
    warnings: list[str]
    provider_account_id: str | None = None
    buying_power: float = 0
    broker_capabilities: list[str] = Field(default_factory=list)
    orders: list[PortfolioOrderResponse] = Field(default_factory=list)
    sync_status: Literal["succeeded", "partial", "failed"] = "succeeded"
    last_successful_refresh_at: str | None = None
    sync_errors: list[str] = Field(default_factory=list)
    transaction_evidence_status: Literal["complete", "partial", "unavailable"] = (
        "unavailable"
    )
    transaction_evidence: list[ProviderTransactionEvidenceResponse] = Field(
        default_factory=list
    )
    transaction_evidence_limitations: list[str] = Field(default_factory=list)
    transaction_evidence_watermark: str | None = None


class PortfolioSnapshotHistoryPageResponse(ContractResponseModel):
    items: list[PortfolioSnapshotResponse]
    next_cursor: str | None = None
    has_more: bool = False


class PortfolioSnapshotProjectionRebuildResponse(ContractResponseModel):
    platform_account_id: str
    connected_financial_account_id: str | None = None
    status: Literal["rebuilt"] = "rebuilt"


class PortfolioSnapshotMaintenanceResponse(ContractResponseModel):
    platform_account_id: str
    retention_days: int = Field(ge=1)
    pruned_rows: int = Field(ge=0)
    partitions_created: int = Field(ge=0)


StrategyLifecycleStatus = Literal[
    "draft",
    "review",
    "approved",
    "pilot",
    "active",
    "paused",
    "retired",
]


class StrategyPolicyFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thesis: str = Field(
        default="Strategy thesis pending.", min_length=1, max_length=2000
    )
    cadence: Literal["long_term", "daily", "weekly"] = "long_term"
    review_date: str | None = Field(default=None, max_length=32)
    target_unit: Literal["price", "portfolio_value"] = "price"
    target_value: float | None = Field(default=None, ge=0)
    target_range_min: float | None = Field(default=None, ge=0)
    target_range_max: float | None = Field(default=None, ge=0)
    sentiment_triggers: list[str] = Field(default_factory=list, max_length=12)
    condition_triggers: list[str] = Field(default_factory=list, max_length=12)
    position_size_pct: float | None = Field(default=None, gt=0, le=100)
    exit_plan: list[str] = Field(default_factory=list, max_length=12)
    owner_user_id: str | None = Field(default=None, min_length=1, max_length=160)


class CreateSingleStockStrategyRequest(StrategyPolicyFields):
    name: str = Field(min_length=1, max_length=120)
    symbol: str = Field(min_length=1, max_length=10)
    ai_generated: bool = False
    cash_buffer_pct: float = Field(ge=0, le=100)
    max_stock_allocation_pct: float = Field(gt=0, le=100)
    entry_moving_average_days: int = Field(default=50, ge=2, le=300)
    exit_moving_average_days: int = Field(default=50, ge=2, le=300)
    rebalance_drift_threshold_pct: float = Field(default=5, gt=0, le=50)


class CreateTwoStockStrategyRequest(StrategyPolicyFields):
    position_size_pct: None = None
    name: str = Field(min_length=1, max_length=120)
    symbols: list[str] = Field(min_length=2, max_length=2)
    ai_generated: bool = False
    cash_buffer_pct: float = Field(ge=0, le=100)
    target_stock_allocations_pct: list[float] = Field(min_length=2, max_length=2)
    target_cash_allocation_pct: float = Field(ge=0, le=100)
    relative_strength_lookback_days: int = Field(default=63, ge=2, le=300)
    cash_defense_moving_average_days: int = Field(default=100, ge=2, le=300)
    rebalance_drift_threshold_pct: float = Field(default=5, gt=0, le=50)


CreateStrategyRequest = CreateSingleStockStrategyRequest | CreateTwoStockStrategyRequest


class UpdateStrategyDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_policy_version: int = Field(ge=1)
    strategy: CreateStrategyRequest


class ValidateAlpacaAssetsRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=2)


class AssetValidationResponse(BaseModel):
    provider: Literal["ALPACA"]
    provider_asset_id: str | None
    symbol: str
    name: str | None
    asset_class: Literal["us_equity"]
    exchange: str | None
    status: Literal["validated", "unsupported"]
    active: bool
    tradable: bool
    fractional_tradable: bool
    marginable: bool
    shortable: bool
    easy_to_borrow: bool
    validated_at: str
    request_metadata: AlpacaRequestMetadataResponse
    warnings: list[str]


class StrategyRuleResponse(BaseModel):
    rule_type: Literal[
        "trend_following",
        "trend_following_exit",
        "relative_strength_switch",
        "cash_defense",
        "rebalance",
    ]
    condition: Literal[
        "price_above_moving_average",
        "price_below_moving_average",
        "primary_relative_strength_above_secondary",
        "cash_defense_price_below_moving_average",
        "allocation_drift_exceeds_threshold",
    ]
    moving_average_days: int | None = None
    lookback_days: int | None = None
    drift_threshold_pct: float | None = None


class StrategyExecutionRulesResponse(BaseModel):
    entry: StrategyRuleResponse | None = None
    exit: StrategyRuleResponse | None = None
    rebalance: StrategyRuleResponse
    switch: StrategyRuleResponse | None = None
    cash_defense: StrategyRuleResponse | None = None


class StrategyTargetResponse(BaseModel):
    unit: Literal["price", "portfolio_value"]
    value: float | None
    range_min: float | None
    range_max: float | None


class StrategyTriggersResponse(BaseModel):
    sentiment: list[str]
    conditions: list[str]


class StrategyLifecycleEventResponse(BaseModel):
    event_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    event_type: Literal["created", "lifecycle_changed", "policy_revised"]
    from_lifecycle: StrategyLifecycleStatus | None
    to_lifecycle: StrategyLifecycleStatus
    policy_version: int
    changed_fields: list[str]
    reason: str
    evidence: list[str]
    actor_user_id: str
    created_at: str


class StrategyPolicyResponse(BaseModel):
    strategy_id: str
    strategy_version_id: str
    execution_version_id: str
    platform_account_id: str
    name: str
    strategy_type: Literal[
        "single_stock_vs_cash",
        "two_stock_relative_strength_vs_cash",
    ]
    lifecycle: StrategyLifecycleStatus
    cadence: Literal["long_term", "daily", "weekly"]
    thesis: str
    symbols: list[str] = Field(min_length=1, max_length=2)
    target: StrategyTargetResponse
    execution_rules: StrategyExecutionRulesResponse
    review_date: str | None
    triggers: StrategyTriggersResponse
    position_size_pct: float | None
    position_size_by_symbol: dict[str, float]
    exit_plan: list[str]
    owner_user_id: str
    draft_request: CreateStrategyRequest | None = None
    policy_version: int
    approval_history: list[StrategyLifecycleEventResponse]
    version_immutable: bool
    updated_at: str


class StrategyPolicyRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_value: float | None = Field(default=None, ge=0)
    target_unit: Literal["price", "portfolio_value"] | None = None
    target_range_min: float | None = Field(default=None, ge=0)
    target_range_max: float | None = Field(default=None, ge=0)
    exit_moving_average_days: int | None = Field(default=None, ge=2, le=300)
    cash_defense_moving_average_days: int | None = Field(
        default=None, ge=2, le=300
    )
    exit_plan: list[str] | None = Field(default=None, max_length=12)
    reason: str = Field(min_length=1, max_length=500)


class StrategyLifecycleTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lifecycle: StrategyLifecycleStatus
    reason: str = Field(min_length=1, max_length=500)
    evidence: list[str] = Field(default_factory=list, max_length=12)


class ConfidenceEvidenceResponse(BaseModel):
    evidence_id: str
    evidence_type: Literal[
        "validation_run",
        "backtest",
        "robustness_check",
        "paper_observation",
        "manual_review",
    ]
    label: str
    reference_id: str | None = None
    created_at: str


class StrategyConfidenceAssessmentResponse(BaseModel):
    confidence_id: str = "UNKNOWN"
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    score: int
    label: Literal["LOW", "MEDIUM", "HIGH", "VERY_HIGH"]
    status: Literal[
        "draft",
        "validated",
        "backtested",
        "paper_observed",
        "degraded",
        "expired",
    ]
    source: Literal[
        "AI_INITIAL",
        "SYSTEM_VALIDATION",
        "BACKTEST",
        "ROBUSTNESS_TEST",
        "PAPER_TRADING",
        "MANUAL_REVIEW",
    ]
    reason_codes: list[str]
    limitations: list[str]
    evidence: list[ConfidenceEvidenceResponse]
    assessed_at: str


class StrategyEvidenceAssessmentResponse(BaseModel):
    confidence_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    score: None = None
    label: None = None
    status: Literal["backtested", "expired"]
    source: Literal["BACKTEST"]
    policy_version: str
    reason_codes: list[str]
    limitations: list[str]
    missing_inputs: list[str]
    evidence: list[ConfidenceEvidenceResponse]
    sample_size: int
    data_feed: str | None
    data_adjustment: str
    data_start_date: str
    data_end_date: str
    data_snapshot_hash: str
    fees_pct: float
    slippage_pct: float
    missing_data_flags: list[str]
    assessed_at: str


class SingleStockStrategyVersionResponse(BaseModel):
    strategy_id: str
    strategy_version_id: str
    platform_account_id: str
    name: str
    version: str
    strategy_type: Literal["single_stock_vs_cash"]
    lifecycle: StrategyLifecycleStatus | Literal["validated"]
    source: Literal["AI_GENERATED", "MANUAL"]
    universe_symbols: list[str]
    cash_buffer_pct: float
    max_stock_allocation_pct: float
    target_stock_allocation_pct: float
    target_cash_allocation_pct: float
    policy_exit_plan: list[str] = Field(default_factory=list)
    entry_rule: StrategyRuleResponse
    exit_rule: StrategyRuleResponse
    rebalance_rule: StrategyRuleResponse
    risk_rules: list[str]
    asset_validation: AssetValidationResponse
    latest_confidence: StrategyConfidenceAssessmentResponse | None = None
    version_immutable: bool
    created_at: str


class TwoStockStrategyVersionResponse(BaseModel):
    strategy_id: str
    strategy_version_id: str
    platform_account_id: str
    name: str
    version: str
    strategy_type: Literal["two_stock_relative_strength_vs_cash"]
    lifecycle: StrategyLifecycleStatus | Literal["validated"]
    source: Literal["AI_GENERATED", "MANUAL"]
    universe_symbols: list[str]
    cash_buffer_pct: float
    target_stock_allocations_pct: list[float]
    target_cash_allocation_pct: float
    policy_exit_plan: list[str] = Field(default_factory=list)
    switch_rule: StrategyRuleResponse
    cash_defense_rule: StrategyRuleResponse
    rebalance_rule: StrategyRuleResponse
    risk_rules: list[str]
    asset_validations: list[AssetValidationResponse]
    latest_confidence: StrategyConfidenceAssessmentResponse | None = None
    version_immutable: bool
    created_at: str


StrategyVersionResponse = (
    SingleStockStrategyVersionResponse | TwoStockStrategyVersionResponse
)


class DecisionAllocationResponse(BaseModel):
    symbol: str
    current_allocation_pct: float
    target_allocation_pct: float
    drift_pct: float


class SingleStockDecisionResponse(BaseModel):
    decision_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    strategy_type: Literal["single_stock_vs_cash"]
    action: Literal["BUY", "HOLD_STOCK", "SELL", "HOLD_CASH", "REBALANCE", "PAUSE"]
    current_stock_allocation_pct: float
    target_stock_allocation_pct: float
    current_cash_allocation_pct: float
    target_cash_allocation_pct: float
    drift_pct: float
    allocation_drift: list[DecisionAllocationResponse]
    data_freshness_status: Literal["fresh", "stale", "incomplete", "missing"]
    risk_check_status: Literal["passed", "blocked"]
    order_intent_allowed: bool
    reason_codes: list[str]
    risk_reason_codes: list[str]
    confidence_snapshot: StrategyConfidenceAssessmentResponse | None = None
    evaluated_at: str


class TwoStockDecisionResponse(BaseModel):
    decision_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    strategy_type: Literal["two_stock_relative_strength_vs_cash"]
    action: Literal["BUY", "HOLD_STOCK", "SELL", "HOLD_CASH", "REBALANCE", "PAUSE"]
    current_stock_allocation_pct: float
    target_stock_allocation_pct: float
    current_cash_allocation_pct: float
    target_cash_allocation_pct: float
    drift_pct: float
    primary_symbol: str
    primary_current_allocation_pct: float
    primary_target_allocation_pct: float
    primary_drift_pct: float
    secondary_symbol: str
    secondary_current_allocation_pct: float
    secondary_target_allocation_pct: float
    secondary_drift_pct: float
    allocation_drift: list[DecisionAllocationResponse]
    data_freshness_status: Literal["fresh", "stale", "incomplete", "missing"]
    risk_check_status: Literal["passed", "blocked"]
    order_intent_allowed: bool
    reason_codes: list[str]
    risk_reason_codes: list[str]
    confidence_snapshot: StrategyConfidenceAssessmentResponse | None = None
    evaluated_at: str


DecisionResponse = Annotated[
    SingleStockDecisionResponse | TwoStockDecisionResponse,
    Field(discriminator="strategy_type"),
]


class CreateTradeCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticker: str = Field(min_length=1, max_length=10)
    timeframe: Literal["swing"] = "swing"
    strategy_type: Literal["long_only"] = "long_only"
    minimum_rr: float = Field(default=DEFAULT_MINIMUM_RR, gt=0, le=10)
    risk_per_trade_pct: float = Field(default=DEFAULT_RISK_PER_TRADE_PCT, ge=0, le=10)
    avoid_earnings_window: bool = True
    max_spread_pct: float = Field(default=DEFAULT_MAX_SPREAD_PCT, gt=0, le=10)
    minimum_liquidity: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Deprecated share-volume threshold; converted to dollar volume at "
            "the latest close when minimum_dollar_volume is omitted."
        ),
        json_schema_extra={"deprecated": True},
    )
    minimum_dollar_volume: float | None = Field(
        default=None,
        ge=0,
        description=(
            "Minimum 20-session average dollar volume. Defaults per feed: "
            "sip 20,000,000; iex 500,000; static 0."
        ),
    )
    require_human_approval: bool = True


class TradeCallEntryZoneResponse(BaseModel):
    low: float
    high: float
    trigger_condition: str


class TradeCallTargetResponse(BaseModel):
    label: Literal["T1", "T2", "T3"]
    price: float
    basis: str
    expected_gain_pct: float


class TradeCallStopLossResponse(BaseModel):
    price: float
    basis: str
    max_loss_pct_from_entry: float


class TradeCallRiskRewardResponse(BaseModel):
    risk_per_share: float
    reward_to_t1: float
    reward_to_t2: float | None
    rr_to_t1: float
    rr_to_t2: float | None
    entry_price: float | None = None
    invalidation_price: float | None = None
    downside_pct: float | None = None
    upside_pct_to_t1: float | None = None
    upside_pct_to_t2: float | None = None


class TradeCallScoreBreakdownResponse(BaseModel):
    technical: int
    risk_reward: int
    source_quality: int
    total: int


class TradeCallVerificationItemResponse(BaseModel):
    field: str
    issue: str


class TradeCallVerificationResponse(BaseModel):
    status: Literal["PASS", "FAIL"]
    passes_completed: int
    failed_items: list[TradeCallVerificationItemResponse]
    blocked_reason_codes: list[str]
    data_freshness: Literal["PASS", "FAIL"]
    source_traceability: Literal["PASS", "FAIL"]
    calculation_reproducibility: Literal["PASS", "FAIL"]
    risk_rules: Literal["PASS", "FAIL"]


class TradeCallSourceResponse(BaseModel):
    field: str
    source: str
    timestamp: str
    url_or_feed_id: str
    provider: str | None = None
    feed: str | None = None
    provider_request_ids: list[str] = Field(default_factory=list)


class TradeCallAgentOutputResponse(BaseModel):
    role: Literal[
        "planner",
        "market_data",
        "technical",
        "risk",
        "synthesis",
        "verifier",
        "explanation",
    ]
    status: Literal["PASS", "FAIL", "NOT_CONFIGURED"]
    summary: str
    reason_codes: list[str]


TradeCallConfidenceLabel = Literal["lower", "medium", "higher"]
TradeCallRiskLabel = Literal["lower", "moderate", "higher"]
_LEGACY_ROLE_STATUS = {
    "PASS": "complete",
    "FAIL": "blocked",
    "NOT_CONFIGURED": "conditional",
}


class TradeCallActionAmountResponse(BaseModel):
    unit: Literal["shares", "value", "percent"]
    value: float


class TradeCallProposedActionResponse(BaseModel):
    id: str = Field(min_length=1)
    action: Literal["no-action", "buy", "sell", "trim", "exit", "raise-stop", "add"]
    account: str | None = None
    security: str = Field(min_length=1)
    amount: TradeCallActionAmountResponse | None = None
    depends_on: list[str] = Field(default_factory=list)


class TradeCallRoleRecordResponse(BaseModel):
    role: Literal[
        "planner",
        "market_data",
        "technical",
        "risk",
        "synthesis",
        "verifier",
        "explanation",
        "tax",
    ]
    status: Literal["complete", "conditional", "blocked"]
    confidence: TradeCallConfidenceLabel
    data_as_of: dict[str, str]
    proposed_actions: list[TradeCallProposedActionResponse]
    missing_inputs: list[str]
    open_questions: list[str]
    reason_codes: list[str]
    summary: str = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def upgrade_legacy_agent_output(cls, value: Any) -> Any:
        """Read fixed agent outputs stored before role records existed."""

        if not isinstance(value, dict) or value.get("status") not in (
            _LEGACY_ROLE_STATUS
        ):
            return value
        legacy = TradeCallAgentOutputResponse.model_validate(value)
        return {
            "role": legacy.role,
            "status": _LEGACY_ROLE_STATUS[legacy.status],
            "confidence": "lower",
            "data_as_of": {},
            "proposed_actions": [],
            "missing_inputs": ["data_as_of"],
            "open_questions": [],
            "reason_codes": [*legacy.reason_codes, "LEGACY_AGENT_OUTPUT"],
            "summary": legacy.summary,
        }


class TradeCallRankingColumnsResponse(BaseModel):
    setup_type: str | None
    relative_strength_percentile: float | None
    reward_risk_t1: float | None
    atr_pct: float | None
    dollar_volume: float | None
    distance_to_invalidation_pct: float | None
    distance_to_invalidation_basis: Literal["plan_invalidation", "swing_low"] | None = (
        None
    )
    event_flag: bool | None
    cohort_size: int | None = Field(default=None, ge=0)
    cohort_fingerprint: str | None = None


class TradeCallPromptActionResponse(BaseModel):
    action: Literal["create_paper_preview"]
    label: str
    enabled: bool
    reason_codes: list[str]


TradeSetupType = Literal["breakout_base", "pullback_trend", "reclaim"]
TradePlanState = Literal[
    "WAITING", "ARMED", "GAPPED_ABANDON", "EXPIRED", "INVALIDATED", "CONVERTED"
]


class TradeCallTriggerResponse(BaseModel):
    condition: str
    level: float
    observed_close: float
    session_date: str
    met: bool
    parameters_version: int
    evidence: dict[str, float | int | str | None] = Field(default_factory=dict)


class TradeCallInvalidationResponse(BaseModel):
    price: float
    basis: str


class TradeCallSizeCapResponse(BaseModel):
    name: Literal[
        "max_single_position_pct",
        "cash_buffer_pct",
        "strategy_allocation_limit_pct",
    ]
    status: Literal["EVALUATED", "UNAVAILABLE"]
    limit_pct: float | None
    max_shares: int | None
    applied: bool


class TradeCallSizeHintResponse(BaseModel):
    method: Literal["fixed_fractional_risk"]
    entry_price: float
    invalidation_price: float
    risk_per_share: float
    risk_pct_per_share: float | None
    risk_per_trade_pct: float
    account_equity: float | None
    risk_budget: float | None
    risk_based_shares: int | None
    caps: list[TradeCallSizeCapResponse]
    applied_caps: list[str]
    regime: str
    regime_size_multiplier: float
    shares: int | None
    position_value: float | None
    position_pct_of_equity: float | None
    reason_codes: list[str]


class TradeCallEventCheckResponse(BaseModel):
    status: Literal["PASS", "BLOCKED", "NOT_CONFIGURED"]
    avoid_earnings_window: bool
    source: str | None
    earnings_dates_in_window: list[str] = Field(default_factory=list)
    reason_codes: list[str]


class TradeCallConfidenceCapResponse(BaseModel):
    label: Literal["lower", "medium"]
    max_score: int | None = Field(
        default=None,
        ge=0,
        le=100,
        deprecated="Always null; the confidence label is the cap.",
    )
    reason_codes: list[str]


class TradePlanResponse(BaseModel):
    id: str
    platform_account_id: str
    decision_run_id: str
    scan_run_id: str | None
    symbol: str
    setup_type: TradeSetupType
    trigger: dict[str, Any]
    entry_low: float
    entry_high: float
    invalidation_price: float
    invalidation_basis: str
    targets: list[dict[str, Any]]
    size_hint: dict[str, Any]
    event_check: Literal["PASS", "BLOCKED", "NOT_CONFIGURED"]
    state: TradePlanState
    valid_until: str
    parameters_version: int
    created_at: str
    updated_at: str


class TradePlanEventResponse(BaseModel):
    id: str
    plan_id: str
    platform_account_id: str
    from_state: TradePlanState | None
    to_state: TradePlanState
    reason_code: str
    observed_price: float | None
    observed_at: str


class TradeCallResponse(BaseModel):
    run_id: str
    platform_account_id: str
    ticker: str
    timeframe: Literal["swing"]
    status: Literal["queued", "running", "completed", "failed"]
    final_call: Literal["BUY_CALL", "SELL_CALL", "NO_TRADE", "DATA_REJECTED"]
    direction: Literal["LONG", "CASH"] | None
    current_price: float | None
    entry_zone: TradeCallEntryZoneResponse | None
    targets: list[TradeCallTargetResponse]
    stop_loss: TradeCallStopLossResponse | None
    risk_reward: TradeCallRiskRewardResponse | None
    confidence_score: int | None = Field(
        default=None,
        ge=0,
        le=100,
        deprecated="Always null; use confidence_label.",
    )
    score_breakdown: TradeCallScoreBreakdownResponse | None = Field(
        default=None,
        deprecated="Always null; use ranking_columns.",
    )
    confidence_label: TradeCallConfidenceLabel | None = None
    risk_label: TradeCallRiskLabel | None = None
    ranking_columns: TradeCallRankingColumnsResponse | None = None
    verification: TradeCallVerificationResponse
    sources: list[TradeCallSourceResponse]
    trade_thesis: list[str]
    contrary_thesis: list[str]
    prompt_actions: list[TradeCallPromptActionResponse]
    agent_outputs: list[TradeCallRoleRecordResponse]
    as_of: str
    created_at: str
    setup_type: TradeSetupType | None = None
    plan_id: str | None = None
    trigger: TradeCallTriggerResponse | None = None
    invalidation: TradeCallInvalidationResponse | None = None
    size_hint: TradeCallSizeHintResponse | None = None
    event_check: TradeCallEventCheckResponse | None = None
    valid_until: str | None = None
    missing_inputs: list[str] = Field(default_factory=list)
    confidence_cap: TradeCallConfidenceCapResponse | None = None
    regime: str | None = None


class TradeCallQueuedResponse(BaseModel):
    run_id: str
    platform_account_id: str
    ticker: str
    timeframe: Literal["swing"]
    status: Literal["queued"]
    job_id: str
    queue_name: str
    request_key: str
    trace_id: str
    created_at: str


ScanExclusionCode = Literal[
    "STALE_DATA",
    "PRICE_BELOW_MIN",
    "LIQUIDITY_BELOW_MIN",
    "INSUFFICIENT_HISTORY",
    "VOLATILITY_OUT_OF_RANGE",
    "NO_SETUP",
    "EXTENDED",
    "REGIME_RISK_OFF",
]
ScanRegime = Literal["risk_on", "neutral", "risk_off", "not_configured"]
ScanRunStatus = Literal["queued", "running", "completed", "failed"]


class ScanFilterOverridesRequest(BaseModel):
    """Overrides may only tighten the default filters."""

    model_config = ConfigDict(extra="forbid")

    min_close: float | None = Field(default=None, ge=10, le=100_000)
    min_avg_dollar_volume_20: float | None = Field(default=None, ge=0, le=1e13)
    min_atr_pct: float | None = Field(default=None, ge=1, le=8)
    max_atr_pct: float | None = Field(default=None, ge=1, le=8)

    @model_validator(mode="after")
    def atr_range_must_be_ordered(self) -> ScanFilterOverridesRequest:
        if (
            self.min_atr_pct is not None
            and self.max_atr_pct is not None
            and self.min_atr_pct > self.max_atr_pct
        ):
            raise ValueError("min_atr_pct must not exceed max_atr_pct")
        return self


class CreateScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    universe_id: Literal["platform_default"] = "platform_default"
    max_finalists: int = Field(default=10, ge=1, le=25)
    filter_overrides: ScanFilterOverridesRequest | None = None


class ScanCandidateResponse(BaseModel):
    rank: int = Field(ge=1)
    symbol: str
    setup_present: bool
    setup_type: TradeSetupType
    rs_spy_60: float | None
    rs_spy_60_percentile: float | None
    reward_risk_to_t1: float | None
    atr_pct: float
    avg_dollar_volume_20: float
    event_flag: Literal["NONE", "NOT_CONFIGURED", "EARNINGS_IN_WINDOW"]
    close: float
    entry_low: float
    entry_high: float
    invalidation_price: float
    feed: str
    liquidity_basis: str


class ScanExclusionResponse(BaseModel):
    symbol: str
    reason_code: ScanExclusionCode
    detail: str | None = None
    value: float | str | None = None


class ScanFanOutResponse(BaseModel):
    symbol: str
    status: Literal["enqueued", "duplicate", "skipped"]
    reason_code: str | None = None
    run_id: str | None = None
    job_id: str | None = None
    request_key: str | None = None


class ScanRunResponse(BaseModel):
    scan_run_id: str
    platform_account_id: str
    session_date: str
    universe_id: str
    universe_size: int | None
    universe_sources: dict[str, Any]
    feed: str | None
    regime: ScanRegime | None
    regime_inputs_hash: str | None
    max_finalists: int
    filter_overrides: dict[str, float]
    filters: dict[str, Any]
    match_count: int | None
    exclusions: list[ScanExclusionResponse]
    candidates: list[ScanCandidateResponse]
    finalists: list[str]
    fan_out: list[ScanFanOutResponse]
    status: ScanRunStatus
    error_code: str | None
    started_at: str | None
    completed_at: str | None
    created_at: str


class ScanRunQueuedResponse(BaseModel):
    scan_run_id: str
    platform_account_id: str
    session_date: str
    universe_id: str
    max_finalists: int
    filter_overrides: dict[str, float]
    status: ScanRunStatus
    job_id: str
    queue_name: str
    request_key: str
    trace_id: str
    created_at: str


PlanOutcomeType = Literal["t1_hit", "t2_hit", "stopped", "expired", "abandoned"]
CalibrationSource = Literal["live", "backtest"]


class PlanOutcomeRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class PlanOutcomeRunQueuedResponse(BaseModel):
    run_id: str
    platform_account_id: str
    status: Literal["queued"]
    session_date: str | None
    job_id: str
    queue_name: str
    request_key: str
    trace_id: str
    created_at: str


class SetupCalibrationResponse(BaseModel):
    source: CalibrationSource
    setup_type: TradeSetupType
    regime_at_entry: str
    parameters_version: int
    n: int = Field(ge=1)
    entered_n: int = Field(ge=0)
    fill_rate: float = Field(ge=0, le=1)
    t1_before_stop_rate: float = Field(ge=0, le=1)
    stop_rate: float = Field(ge=0, le=1)
    expired_unfilled_rate: float = Field(ge=0, le=1)
    horizon_expiry_rate: float = Field(ge=0, le=1)
    abandoned_rate: float = Field(ge=0, le=1)
    median_mfe_pct: float | None
    median_mae_pct: float | None
    median_mfe_r: float | None
    median_mae_r: float | None
    outcome_counts: dict[PlanOutcomeType, int]
    window_days: int | None
    window_start: str | None
    window_end: str | None
    backtest_reference: dict[str, Any] | None
    computed_at: str
    meets_minimum_sample: bool
    display: str | None


class SetupCalibrationListResponse(BaseModel):
    platform_account_id: str
    minimum_sample: int
    backtest_prior: Literal["AVAILABLE", "NOT_CONFIGURED"]
    backtest_prior_reason: (
        Literal["BACKTEST_EXECUTOR_NOT_CONFIGURED", "BACKTEST_SAMPLE_BELOW_MINIMUM"]
        | None
    ) = None
    plans_skipped_by_reason: dict[str, int] = Field(default_factory=dict)
    rows: list[SetupCalibrationResponse]


class CreateBacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_version_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1, max_length=10)
    start_date: str
    end_date: str
    initial_capital: float = Field(gt=0)
    benchmark_symbol: str = Field(default="SPY", min_length=1, max_length=10)
    timeframe: Literal["1Day", "1Hour"] = "1Day"
    adjustment: Literal["raw", "split", "dividend", "all"] = "all"
    fees_pct: float = Field(default=0, ge=0, le=100)
    slippage_pct: float = Field(default=0, ge=0, le=100)


class BacktestDecisionCountsResponse(BaseModel):
    buy: int
    hold_stock: int
    sell: int
    hold_cash: int
    rebalance: int
    pause: int


class BacktestMarketDataBarResponse(BaseModel):
    symbol: str = Field(min_length=1)
    timestamp: str
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float
    volume: int = Field(default=0, ge=0)


class BacktestMarketDataSeriesResponse(BaseModel):
    symbol: str = Field(min_length=1)
    bars: list[BacktestMarketDataBarResponse]
    request_metadata: AlpacaRequestMetadataResponse


class BacktestMarketDataSnapshotResponse(BaseModel):
    snapshot_id: str = Field(min_length=1)
    provider: Literal["ALPACA"]
    provider_environment: Literal["paper", "real"]
    timeframe: Literal["1Day", "1Hour"]
    adjustment: Literal["raw", "split", "dividend", "all"]
    start_date: str
    end_date: str
    series: list[BacktestMarketDataSeriesResponse]
    content_hash: str = Field(min_length=64, max_length=64)
    captured_at: str
    retention_days: int = Field(ge=1)


class BacktestResultResponse(BaseModel):
    backtest_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    strategy_name: str
    strategy_type: Literal["single_stock_vs_cash"]
    symbol: str
    benchmark_symbol: str
    start_date: str
    end_date: str
    timeframe: Literal["1Day", "1Hour"]
    adjustment: Literal["raw", "split", "dividend", "all"]
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    input_hash: str
    initial_capital: float
    total_return_pct: float
    annualized_return_pct: float
    benchmark_return_pct: float | None = None
    benchmark_delta_pct: float | None = None
    max_drawdown_pct: float
    turnover_pct: float
    time_in_stock_pct: float
    time_in_cash_pct: float
    decision_counts: BacktestDecisionCountsResponse
    bar_count: int
    missing_data_flags: list[str]
    request_metadata: AlpacaRequestMetadataResponse
    market_data_snapshot: BacktestMarketDataSnapshotResponse | None = None
    warnings: list[str]
    started_at: str
    completed_at: str | None
    universe_symbols: list[str] = Field(default_factory=list)
    target_stock_allocation_pct: float = Field(default=95, ge=0, le=100)
    strategy_definition: dict[str, object] = Field(default_factory=dict)
    fees_pct: float = Field(default=0, ge=0, le=100)
    slippage_pct: float = Field(default=0, ge=0, le=100)
    volatility_pct: float = 0
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    failure_cases: list[str] = Field(default_factory=list)


class BacktestTradeResponse(BaseModel):
    trade_id: str
    backtest_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    symbol: str
    side: Literal["buy", "sell"]
    quantity: float
    price: float
    notional: float
    cash_balance_after: float
    stock_allocation_after_pct: float
    cash_allocation_after_pct: float
    decision_action: Literal[
        "BUY",
        "SELL",
        "HOLD_STOCK",
        "HOLD_CASH",
        "REBALANCE",
        "PAUSE",
    ]
    reason_codes: list[str]
    executed_at: str


class BacktestEquityCurvePointResponse(BaseModel):
    backtest_id: str
    platform_account_id: str
    timestamp: str
    equity: float
    stock_market_value: float
    cash_balance: float
    stock_allocation_pct: float
    cash_allocation_pct: float
    drawdown_pct: float


class EvaluationMetricSnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_return_pct: float
    annualized_return_pct: float
    max_drawdown_pct: float = Field(le=0)
    turnover_pct: float = Field(ge=0)
    time_in_stock_pct: float = Field(ge=0, le=100)
    time_in_cash_pct: float = Field(ge=0, le=100)
    bar_count: int = Field(ge=0)
    trade_count: int = Field(ge=0)
    benchmark_return_pct: float | None = None
    confidence_score: None = None
    missing_data_flags: list[str] = Field(default_factory=list)


class CreateEvaluationScorecardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backtest_run_id: str | None = Field(default=None, min_length=1)
    optimization_run_id: str | None = Field(default=None, min_length=1)
    metrics: EvaluationMetricSnapshotRequest
    reviewer_decision: Literal["approved", "needs_changes", "rejected"]
    reviewer_notes: str | None = Field(default=None, max_length=500)
    paper_mode_required: bool = True


class EvaluationGateResponse(BaseModel):
    section: Literal[
        "backtest_evidence",
        "backtest_quality",
        "risk_policy",
        "turnover_cost",
        "data_sufficiency",
        "trade_sufficiency",
        "benchmark_comparison",
        "ai_confidence",
        "human_review",
        "paper_mode",
    ]
    status: Literal["pass", "watch", "fail"]
    reason_codes: list[str]
    metric: str | None = None
    actual_value: float | int | bool | None = None
    threshold: str | None = None


class EvaluationReviewerDecisionResponse(BaseModel):
    decision: Literal["approved", "needs_changes", "rejected"]
    decided_by_user_id: str
    notes: str | None
    decided_at: str


class EvaluationScorecardResponse(BaseModel):
    evaluation_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    backtest_run_id: str | None
    optimization_run_id: str | None
    score: float
    verdict: Literal["pass", "watch", "fail"]
    gates: list[EvaluationGateResponse]
    reviewer_decision: EvaluationReviewerDecisionResponse
    scorecard: dict[str, Any]
    created_at: str


class StrategyComparisonItemResponse(BaseModel):
    rank: int
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    strategy_name: str
    backtest_id: str
    symbol: str
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    total_return_pct: float
    annualized_return_pct: float
    max_drawdown_pct: float
    turnover_pct: float
    time_in_cash_pct: float
    confidence_score: int | None = None
    confidence_label: Literal["LOW", "MEDIUM", "HIGH", "VERY_HIGH"] | None = None
    warnings: list[str]
    input_hash: str


class OrderPreviewGateResponse(BaseModel):
    gate: Literal[
        "decision",
        "confidence",
        "portfolio",
        "account",
        "cash",
        "asset",
        "risk",
    ]
    status: Literal["passed", "blocked", "skipped"]
    reason_codes: list[str]


class OrderPreviewAllocationResponse(BaseModel):
    symbol: str
    current_allocation_pct: float
    projected_allocation_pct: float
    target_allocation_pct: float


class PaperOrderPreviewResponse(BaseModel):
    preview_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    strategy_policy_version: int | None = None
    policy_target: StrategyTargetResponse | None = None
    policy_exit_plan: list[str] = Field(default_factory=list)
    decision_id: str
    confidence_id: str | None = None
    connected_financial_account_id: str
    symbol: str
    side: Literal["buy", "sell"] | None
    status: Literal["approved", "rejected"]
    estimated_notional: float
    estimated_cash_impact: float
    projected_cash_balance: float
    projected_cash_allocation_pct: float
    projected_allocation: OrderPreviewAllocationResponse
    gates: list[OrderPreviewGateResponse]
    rejection_reasons: list[str]
    policy_version: int | None = None
    policy_evaluated_inputs: dict[str, Any] | None = None
    policy_audit_evidence: list[dict[str, Any]] | None = None
    policy_evidence_fingerprint: str | None = None
    submitted: Literal[False]
    created_at: str


class AuditEventResponse(BaseModel):
    audit_event_id: str
    platform_account_id: str
    actor_type: Literal["user", "service", "system", "provider"]
    actor_id: str
    action: Literal[
        "account.context_switched",
        "strategy.created",
        "strategy.validation_completed",
        "strategy.lifecycle_changed",
        "strategy.policy_revised",
        "decision.evaluated",
        "backtest.completed",
        "confidence.changed",
        "paper_order.approved",
        "order_preview.created",
        "paper_order.submitted",
        "paper_order.reconciled",
        "paper_order.recovery_retried",
        "paper_order.recovery_confirmed",
        "paper_order.recovery_cancelled",
        "paper_order.recovery_resolved",
        "paper_order.cancelled",
        "paper_order.replaced",
        "execution.emergency_stop_armed",
        "execution.emergency_stop_released",
        "alpaca.request_recorded",
        "broker_fallback.used",
        "prediction_market.position_sync_blocked",
        "prediction_market.real_cancel_blocked",
        "prediction_market.real_preview_blocked",
        "prediction_market.real_reconciliation_blocked",
        "prediction_market.real_submit_blocked",
        "prediction_market.resolution_sync_blocked",
        "prediction_market.risk_evaluated",
        "prediction_market.simulated_preview_created",
        "prediction_market.watchlist_item_added",
        "prediction_market.watchlist_item_removed",
        "prediction_market.watchlist_research_updated",
        "risk.override_created",
        "release.gate_signed_off",
        "pilot.enrollment_activated",
        "pilot.enrollment_deactivated",
        "pilot.enrollment_expired",
        "pilot.enrollment_renewed",
        "notification.broadcast_queued",
        "notification.broadcast_cancelled",
        "subscription.confirmed",
        "subscription.unsubscribed",
        "subscription.resubscribed",
        "subscription_list.created",
        "subscription_list.updated",
        "subscription.batch_upserted",
        "subscription.batch_unsubscribed",
        "contact.erased",
        "contact_import.queued",
        "service_principal.created",
        "service_principal.rotated",
        "service_principal.paused",
        "service_principal.revoked",
        "trade_plan.created",
        "trade_plan.state_changed",
        "market_scan.requested",
        "market_scan.completed",
    ]
    object_type: Literal[
        "platform_account",
        "strategy",
        "validation",
        "decision",
        "backtest",
        "confidence",
        "order_preview",
        "paper_order",
        "execution_control",
        "alpaca_request",
        "broker_fallback_policy",
        "prediction_market_position_sync",
        "prediction_market_order_cancel",
        "prediction_market_order_preview",
        "prediction_market_order_reconciliation",
        "prediction_market_order_submit",
        "prediction_market_simulated_order_preview",
        "prediction_market_resolution_sync",
        "prediction_market_risk_evaluation",
        "prediction_market_watchlist_item",
        "risk_override",
        "release_gate",
        "pilot_enrollment",
        "notification_broadcast",
        "subscription",
        "subscription_list",
        "contact",
        "contact_import",
        "service_principal",
        "trade_plan",
        "scan_run",
    ]
    object_id: str
    outcome: Literal["succeeded", "blocked", "failed"]
    reason_codes: list[str]
    reason: str | None = None
    evidence_fingerprint: str | None = None
    policy_version: int | None = None
    policy_evaluated_inputs: dict[str, Any] | None = None
    policy_audit_evidence: list[dict[str, Any]] | None = None
    test_run_id: str | None = None
    request_metadata: ProviderRequestMetadataResponse | None
    idempotency_key: str
    occurred_at: str
    error: dict[str, Any] | None = None


PerformanceAttributionResponse.model_rebuild()


class PaperOrderApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preview_id: str = Field(min_length=1)
    approver_user_id: str = Field(min_length=1)
    approved_at: str = Field(pattern=ISO_DATETIME_PATTERN)


class PaperOrderApprovalResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_id: str
    approver_user_id: str
    approved_at: str = Field(pattern=ISO_DATETIME_PATTERN)


class PaperOrderFillResponse(BaseModel):
    filled_quantity: float
    average_fill_price: float | None
    filled_at: str | None


class PaperOrderActionRecord(BaseModel):
    action: Literal["cancel", "replace"]
    idempotency_key: str
    result_paper_order_id: str
    symbol: str | None = None
    side: Literal["buy", "sell"] | None = None
    notional: float | None = None
    reason: str | None = None
    phase: Literal["started", "completed"] = "completed"
    completed_at: str | None = None


class PaperOrderRecoveryActionRecord(BaseModel):
    action: Literal["retry", "confirm", "cancel", "resolve"]
    idempotency_key: str
    phase: Literal["started", "completed", "failed"] = "completed"
    reason: str | None = None
    reason_codes: list[str] = Field(default_factory=list)
    source_id: str | None = None
    source_timestamp: str | None = None
    occurred_at: str


class PaperOrderRecoveryResponse(BaseModel):
    recovery_id: str
    platform_account_id: str
    paper_order_id: str
    client_order_id: str
    provider_order_id: str | None
    submitted_at: str
    status: Literal["open", "confirmed", "cancelled", "resolved"]
    provider_status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    failure_reason: str
    source_id: str
    source_timestamp: str
    reason_codes: list[str] = Field(default_factory=list)
    action_history: list[PaperOrderRecoveryActionRecord] = Field(
        default_factory=list
    )
    created_at: str
    updated_at: str
    resolved_at: str | None = None
    resolved_by: str | None = None


class PaperOrderResponse(BaseModel):
    paper_order_id: str
    client_order_id: str
    provider_order_id: str | None
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    automation_deployment_id: str | None = None
    decision_id: str
    preview_id: str
    confidence_id: str
    connected_financial_account_id: str
    symbol: str
    side: Literal["buy", "sell"]
    notional: float
    fees: float | None = None
    status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    filled: PaperOrderFillResponse
    risk_check_status: Literal["passed"]
    gate_summary: list[OrderPreviewGateResponse]
    approval: PaperOrderApprovalResponse
    provider_request_metadata: list[ProviderRequestMetadataResponse]
    submitted_at: str
    reconciled_at: str | None
    order_source: Literal["strategy_deployment", "manual_action"] = (
        "strategy_deployment"
    )
    manual_action_id: str | None = None
    manual_reason: str | None = None
    action_history: list[PaperOrderActionRecord] = Field(default_factory=list)


class ManualPaperOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Literal["paper", "live"] = "paper"
    connected_financial_account_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1, max_length=12)
    side: Literal["buy", "sell"]
    notional: float = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)
    confirmed: Literal[True]
    idempotency_key: str = Field(min_length=1, max_length=128)


class PaperOrderActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=500)
    confirmed: Literal[True]
    idempotency_key: str = Field(min_length=1, max_length=128)


class PaperOrderReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=12)
    side: Literal["buy", "sell"]
    notional: float = Field(gt=0)
    reason: str = Field(min_length=1, max_length=500)
    confirmed: Literal[True]
    idempotency_key: str = Field(min_length=1, max_length=128)


class EmergencyStopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    armed: bool
    reason: str = Field(min_length=1, max_length=500)
    confirmed: Literal[True]
    test_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    test_evidence_confirmed: Literal[True] | None = None

    @model_validator(mode="after")
    def validate_test_evidence(self) -> EmergencyStopRequest:
        if (self.test_run_id is None) != (self.test_evidence_confirmed is None):
            raise ValueError(
                "test_run_id and test_evidence_confirmed must be provided together"
            )
        return self


class ExecutionReconciliationOrderResponse(BaseModel):
    paper_order_id: str
    client_order_id: str
    provider_order_id: str | None
    symbol: str
    side: Literal["buy", "sell"]
    notional: float
    status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    filled: PaperOrderFillResponse
    reconciliation_status: Literal[
        "reconciled", "missing", "stale", "rejected", "mismatched"
    ]
    reason_codes: list[str]


class ExecutionReconciliationPositionResponse(BaseModel):
    connected_financial_account_id: str
    symbol: str
    expected_quantity: float | None
    quantity: float | None
    market_value: float
    data_status: Literal["fresh", "stale", "incomplete", "missing"]
    reconciliation_status: Literal["reconciled", "missing", "stale", "mismatched"]
    reason_codes: list[str]


class ExecutionReconciliationResponse(BaseModel):
    status: Literal["reconciled", "blocked"]
    missing_order_count: int = Field(ge=0)
    stale_order_count: int = Field(ge=0)
    rejected_order_count: int = Field(ge=0)
    mismatched_order_count: int = Field(ge=0)
    missing_position_count: int = Field(ge=0)
    stale_position_count: int = Field(ge=0)
    mismatched_position_count: int = Field(ge=0)
    orders: list[ExecutionReconciliationOrderResponse]
    positions: list[ExecutionReconciliationPositionResponse]
    recoveries: list[PaperOrderRecoveryResponse] = Field(default_factory=list)
    reason_codes: list[str]
    generated_at: str


class ExecutionControlsResponse(BaseModel):
    platform_account_id: str
    selected_environment: Literal["paper"]
    live_execution_enabled: Literal[False]
    live_execution_label: Literal["Live execution disabled"]
    manual_actions_enabled: Literal[True]
    automated_orders_enabled: bool
    kill_switch: Literal["inactive", "armed"]
    reconciliation: ExecutionReconciliationResponse


class DeploymentPaperOrderResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_order_id: str
    symbol: str = "UNKNOWN"
    side: Literal["buy", "sell"]
    notional: str = Field(pattern=DECIMAL_STRING_PATTERN)
    status: Literal[
        "accepted",
        "filled",
        "partially_filled",
        "rejected",
        "cancelled",
    ]
    filled_quantity: str = Field(pattern=DECIMAL_STRING_PATTERN)
    average_fill_price: str | None = Field(
        pattern=DECIMAL_STRING_PATTERN,
        default=None,
    )
    approver_user_id: str
    submitted_at: str = Field(pattern=ISO_DATETIME_PATTERN)
    reconciled_at: str | None = Field(
        default=None,
        pattern=ISO_DATETIME_PATTERN,
    )
    paper_order_id: str = "UNKNOWN"
    strategy_id: str = "UNKNOWN"
    strategy_version_id: str = "UNKNOWN"
    automation_deployment_id: str | None = None
    decision_id: str = "UNKNOWN"
    preview_id: str = "UNKNOWN"
    confidence_id: str = "UNKNOWN"
    connected_financial_account_id: str = "UNKNOWN"
    provider_request_metadata: list[ProviderRequestMetadataResponse] = Field(
        default_factory=list
    )


class DeploymentCapsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_notional_per_order: float = Field(gt=0, allow_inf_nan=False)
    max_daily_notional: float = Field(gt=0, allow_inf_nan=False)
    max_daily_orders: int = Field(gt=0)


class AutomationCycleResponse(BaseModel):
    id: str
    platform_account_id: str
    automation_deployment_id: str
    strategy_version_id: str
    environment: Literal["paper", "live"]
    mode: Literal["supervised", "automatic"]
    schedule: str
    tick_window: str
    idempotency_key: str
    status: Literal["queued", "running", "completed", "failed", "skipped"]
    attempt: int = Field(ge=0)
    input_snapshot: dict[str, object] = Field(default_factory=dict)
    decision: dict[str, object] = Field(default_factory=dict)
    action: dict[str, object] = Field(default_factory=dict)
    result: dict[str, object] = Field(default_factory=dict)
    queued_at: str
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str


class AutomationCyclePageResponse(ContractResponseModel):
    items: list[AutomationCycleResponse]
    next_cursor: str | None = None
    has_more: bool = False


class DeploymentResponse(ContractResponseModel):
    id: str
    platform_account_id: str
    strategy_version_id: str
    strategy_policy_version: int | None = None
    strategy_name: str
    strategy_version: str
    connected_account_name: str
    connected_financial_account_id: str | None = None
    allocation: str
    environment: Literal["paper", "live"]
    mode: Literal["supervised", "automatic"]
    schedule: str
    status: Literal["running", "paused", "ready"]
    caps: DeploymentCapsResponse
    strategy_drawdown_pct: float | None = Field(default=None, ge=0, le=100)
    approved_by_user_id: str | None = None
    drift: str
    last_run: str
    next_run: str
    preview_status: Literal["approved", "rejected"]
    preview_side: Literal["buy", "sell", "none"]
    estimated_cash_impact: str
    projected_cash_allocation: str
    gate_summary: str
    rejection_reasons: list[str]
    paper_orders: list[DeploymentPaperOrderResponse]


class CreateDeploymentRequest(BaseModel):
    strategy_version_id: str
    strategy_policy_version: int | None = Field(default=None, ge=1)
    strategy_name: str
    strategy_version: str = "v1"
    connected_account_name: str = "Lab Alpaca Paper"
    connected_financial_account_id: str | None = None
    allocation: str = "$50,000"
    environment: Literal["paper", "live"] = "paper"
    mode: Literal["supervised", "automatic"] = "supervised"
    schedule: str = "manual"
    status: Literal["ready", "running", "paused"] = "ready"
    caps: DeploymentCapsResponse = Field(
        default_factory=lambda: DeploymentCapsResponse(
            max_notional_per_order=20_000,
            max_daily_notional=20_000,
            max_daily_orders=1,
        )
    )


class JobResponse(ContractResponseModel):
    id: str
    platform_account_id: str
    name: str
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    updated_at: str
    progress_pct: int = Field(default=0, ge=0, le=100)
    log_lines: list[str] = Field(default_factory=list)
    result_summary: dict[str, str] = Field(default_factory=dict)


class JobDetailResponse(JobResponse):
    result: dict[str, object] = Field(default_factory=dict)


class AlertResponse(BaseModel):
    id: str
    platform_account_id: str
    severity: Literal["info", "warning", "critical"]
    title: str
    reason_codes: list[str]
    created_at: str
    acknowledged: bool


class RiskPolicyResponse(BaseModel):
    platform_account_id: str
    no_margin: bool
    no_shorting: bool
    no_options: bool
    paper_only: bool
    cash_buffer_pct: float
    max_single_position_pct: float
    max_strategy_allocation_pct: float
    max_strategy_drawdown_pct: float = Field(default=30, ge=0, le=30)
    data_freshness_tolerance_minutes: int
    confidence_threshold: int


class RiskCheckResponse(BaseModel):
    id: str
    platform_account_id: str
    scope: Literal["account", "aggregate"]
    gate: Literal[
        "decision",
        "confidence",
        "portfolio",
        "account",
        "cash",
        "asset",
        "strategy_allocation",
        "strategy_drawdown",
    ]
    status: Literal["passed", "blocked"]
    object_type: str
    object_id: str
    reason_codes: list[str]
    evaluated_at: str
    strategy_id: str | None = None
    connected_financial_account_id: str | None = None
    current_value: float | None = None
    limit_value: float | None = None
    remaining_budget: float | None = None
    unit: Literal["percent", "currency"] | None = None
    override_id: str | None = None


class RiskOverrideResponse(BaseModel):
    id: str
    platform_account_id: str
    strategy_id: str
    connected_financial_account_id: str | None
    scope: Literal["allocation", "drawdown", "both"]
    actor_user_id: str
    reason: str
    expires_at: str
    created_at: str
    status: Literal["active", "expired"]


class CreateRiskOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(min_length=1)
    connected_financial_account_id: str | None = Field(default=None, min_length=1)
    scope: Literal["allocation", "drawdown", "both"] = "both"
    reason: str = Field(min_length=1, max_length=500)
    expires_at: str = Field(min_length=1)


class ProviderRequestResponse(BaseModel):
    id: str
    platform_account_id: str
    provider: Literal["ALPACA", "SCHWAB", "ROBINHOOD", "POLYMARKET"]
    provider_environment: Literal["paper", "live", "real"]
    endpoint_family: str
    request_type: str
    symbols: list[str]
    timeframe: str | None
    feed: str | None
    adjustment: str | None
    request_hash: str
    response_hash: str | None
    bar_count: int | None
    missing_data_flags: list[str]
    provider_request_id: str
    retrieved_at: str
    expires_at: str
    error: str | None
    raw_payload_stored: Literal[False]
    source: Literal["provider", "static_fixture"] = "provider"


class AccountSettingsResponse(BaseModel):
    platform_account_id: str
    decision_settings: dict[str, str]
    risk_settings: dict[str, str]
    alpaca_data_settings: dict[str, str]
    confidence_thresholds: dict[str, str]
    cache_ttls: dict[str, str]
    supported_strategy_symbols: list[str] = Field(default_factory=list)
    raw_debug_payloads_enabled: bool


class AccountSettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_settings: dict[str, str] | None = None
    risk_settings: dict[str, str] | None = None
    alpaca_data_settings: dict[str, str] | None = None
    confidence_thresholds: dict[str, str] | None = None
    cache_ttls: dict[str, str] | None = None
    supported_strategy_symbols: list[str] | None = None
    raw_debug_payloads_enabled: bool | None = None


class SupportedStrategySymbolsResponse(BaseModel):
    platform_account_id: str
    symbols: list[str]
    fallback_symbols: list[str]


class SupportedStrategySymbolsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: list[str] = Field(max_length=100)


class RetentionPolicyResponse(BaseModel):
    platform_account_id: str
    decision_runs_days: int
    backtest_results_days: int
    audit_events_days: int
    provider_request_metadata_days: int
    raw_debug_payload_days: int
    portfolio_snapshot_history_days: int = Field(default=730, ge=1)
    raw_debug_payloads_enabled: bool
    full_historical_ohlcv_persisted: bool


class RetentionPolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_runs_days: int | None = Field(default=None, ge=1)
    backtest_results_days: int | None = Field(default=None, ge=1)
    audit_events_days: int | None = Field(default=None, ge=1)
    provider_request_metadata_days: int | None = Field(default=None, ge=1)
    raw_debug_payload_days: int | None = Field(default=None, ge=1)
    portfolio_snapshot_history_days: int | None = Field(default=None, ge=1)
    raw_debug_payloads_enabled: bool | None = None
    full_historical_ohlcv_persisted: bool | None = None


ReleaseGateDecision = Literal["pass", "fail"]
ReleaseGateRequiredFor = Literal["pilot", "production"]
ReleaseGateReadinessStatus = Literal["ready", "blocked"]
ReleaseGateApprovalStatus = Literal["not_approved", "approved", "blocked"]
PilotEnrollmentStatus = Literal[
    "pending",
    "active",
    "expired",
    "withdrawn",
    "blocked",
]
PilotEnrollmentTransition = Literal[
    "activated",
    "deactivated",
    "expired",
    "renewed",
]


class ReleaseGateCapitalLimitResponse(BaseModel):
    connected_financial_account_id: str
    account_name: str
    equity_usd: float = Field(ge=0, allow_inf_nan=False)
    max_strategy_allocation_pct: float = Field(
        ge=0,
        le=10,
        allow_inf_nan=False,
    )
    max_capital_usd: float = Field(ge=0, allow_inf_nan=False)


class ReleaseGateScopeResponse(BaseModel):
    environment: Literal["live"]
    asset_class: Literal["US equities and ETFs"]
    account_ids: list[str]
    account_names: list[str]
    strategy_ids: list[str]
    strategy_names: list[str]
    duration_days: int = Field(gt=0)
    max_capital_usd: float = Field(ge=0, allow_inf_nan=False)
    max_strategy_allocation_pct: float = Field(
        ge=0,
        le=10,
        allow_inf_nan=False,
    )
    max_strategy_drawdown_pct: float = Field(
        ge=0,
        le=30,
        allow_inf_nan=False,
    )
    capital_limits: list[ReleaseGateCapitalLimitResponse]


class ReleaseGateCheckResponse(BaseModel):
    id: str
    label: str
    owner: str
    required_for: list[ReleaseGateRequiredFor]
    decision: ReleaseGateDecision
    message: str
    evidence: list[str]
    reason_codes: list[str]


class ReleaseGateApprovalResponse(BaseModel):
    status: ReleaseGateApprovalStatus
    actor_user_id: str | None = None
    reason: str | None = None
    approved_at: str | None = None
    audit_event_id: str | None = None
    evidence_fingerprint: str | None = None


class ReleaseGateReadinessResponse(BaseModel):
    platform_account_id: str
    generated_at: str
    status: ReleaseGateReadinessStatus
    scope: ReleaseGateScopeResponse
    checks: list[ReleaseGateCheckResponse]
    approval: ReleaseGateApprovalResponse
    warnings: list[str]


class PilotEnrollmentAccountLimitResponse(BaseModel):
    connected_financial_account_id: str
    max_capital_usd: float = Field(ge=0, allow_inf_nan=False)
    max_strategy_allocation_pct: float = Field(
        ge=0,
        le=10,
        allow_inf_nan=False,
    )
    max_drawdown_pct: float = Field(
        ge=0,
        le=30,
        allow_inf_nan=False,
    )


class ReleaseGateSignoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: Literal[True]
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def reason_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reason must contain non-whitespace characters")
        return value


class PilotEnrollmentResponse(BaseModel):
    id: str
    platform_account_id: str
    connected_financial_account_ids: list[str]
    strategy_version_ids: list[str]
    started_at: datetime
    expires_at: datetime
    capital_limit_usd: float = Field(gt=0, allow_inf_nan=False)
    max_strategy_allocation_pct: float = Field(
        ge=0,
        le=10,
        allow_inf_nan=False,
    )
    max_drawdown_pct: float = Field(
        ge=0,
        le=30,
        allow_inf_nan=False,
    )
    account_limits: list[PilotEnrollmentAccountLimitResponse] = Field(
        default_factory=list
    )
    release_gate_evidence: ReleaseGateReadinessResponse | None = None
    approval_fingerprint: str = Field(min_length=64, max_length=64)
    activated_by: str = Field(min_length=1)
    status: PilotEnrollmentStatus
    blocker_reason_codes: list[str] = Field(default_factory=list)
    idempotency_key: str = Field(min_length=1)
    last_transition: PilotEnrollmentTransition | None = None
    last_transition_idempotency_key: str | None = None
    created_at: datetime
    updated_at: datetime


class PilotEnrollmentActivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: Literal[True]
    connected_financial_account_ids: list[str] = Field(min_length=1, max_length=25)
    strategy_version_ids: list[str] = Field(min_length=1, max_length=25)
    expires_at: datetime
    capital_limit_usd: float = Field(gt=0, allow_inf_nan=False)
    max_strategy_allocation_pct: float = Field(
        ge=0,
        le=10,
        allow_inf_nan=False,
    )
    max_drawdown_pct: float = Field(
        ge=0,
        le=30,
        allow_inf_nan=False,
    )
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator(
        "connected_financial_account_ids",
        "strategy_version_ids",
        "idempotency_key",
    )
    @classmethod
    def values_must_not_be_blank(cls, value):
        if isinstance(value, list):
            if any(not item.strip() for item in value):
                raise ValueError("scope identifiers must not be blank")
            if len(set(value)) != len(value):
                raise ValueError("scope identifiers must be unique")
            return value
        if not value.strip():
            raise ValueError("idempotency_key must contain non-whitespace characters")
        return value

    @field_validator("expires_at")
    @classmethod
    def expiry_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must include a timezone")
        return value.astimezone(UTC)


class PilotEnrollmentDeactivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: Literal[True]
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator("idempotency_key")
    @classmethod
    def idempotency_key_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("idempotency_key must contain non-whitespace characters")
        return value


class PilotEnrollmentRenewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: Literal[True]
    expires_at: datetime
    capital_limit_usd: float = Field(gt=0, allow_inf_nan=False)
    max_strategy_allocation_pct: float = Field(
        ge=0,
        le=10,
        allow_inf_nan=False,
    )
    max_drawdown_pct: float = Field(
        ge=0,
        le=30,
        allow_inf_nan=False,
    )
    idempotency_key: str = Field(min_length=1, max_length=128)

    @field_validator("idempotency_key")
    @classmethod
    def idempotency_key_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("idempotency_key must contain non-whitespace characters")
        return value

    @field_validator("expires_at")
    @classmethod
    def expiry_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must include a timezone")
        return value.astimezone(UTC)


RepositionState = Literal["EXIT", "TRIM", "RAISE_STOP", "ADD", "HOLD"]


class RepositionProposedActionResponse(BaseModel):
    id: str
    role: Literal["holdings_review"]
    security: str
    action: Literal["buy", "sell", "none"]
    side: Literal["buy", "sell"] | None
    notional: float | None
    target_weight_pct: float | None
    basis: str
    reason_codes: list[str]
    requires_user_preview: Literal[True]
    quantity_estimate: float | None = None


class TaxGateLotResponse(BaseModel):
    source_id: str
    connected_financial_account_id: str
    quantity: float
    unit_cost: float | None
    cost_basis: float | None
    acquisition_date: str
    holding_period: Literal["short_term", "long_term"]
    long_term_date: str
    days_until_long_term: int
    estimated_gain_loss: float | None
    flags: list[str]


class TaxGateRealizedResponse(BaseModel):
    short_term: float
    long_term: float
    total: float


class TaxGateEstimateResponse(BaseModel):
    status: Literal["NOT_CONFIGURED"]
    amount: float | None
    reason_code: str


class WashSalePurchaseResponse(BaseModel):
    source_id: str
    connected_financial_account_id: str
    date: str
    quantity: float
    activity_type: Literal["fill", "dividend_reinvestment"]


class WashSaleWindowResponse(BaseModel):
    window_start: str
    window_end: str
    loss_possible: bool
    purchases: list[WashSalePurchaseResponse]


class TaxGateResponse(BaseModel):
    action_id: str
    status: Literal["complete", "conditional"]
    method: Literal["FIFO"]
    symbol: str
    connected_financial_account_id: str
    sale_date: str
    sale_quantity: float | None
    sale_price: float | None
    lots: list[TaxGateLotResponse]
    realized_gain_loss: TaxGateRealizedResponse | None
    tax_estimate: TaxGateEstimateResponse
    wash_sale: WashSaleWindowResponse
    reason_codes: list[str]
    missing_inputs: list[str]
    open_questions: list[str]


class RepositionProposalResponse(BaseModel):
    proposal_id: str
    platform_account_id: str
    connected_financial_account_id: str
    review_id: str
    session_date: str
    symbol: str
    state: RepositionState
    current_weight: float
    target_weight: float | None
    band_low: float | None
    band_high: float | None
    proposed_action: RepositionProposedActionResponse
    trailing_stop: float | None
    tax_gate: TaxGateResponse | None
    reason_codes: list[str]
    missing_inputs: list[str]
    status: Literal["open", "superseded", "converted"]
    last_preview_id: str | None = None
    created_at: str
    updated_at: str


class CreateHoldingsReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connected_financial_account_id: str = Field(min_length=1, max_length=160)
    session_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class HoldingsReviewQueuedResponse(BaseModel):
    platform_account_id: str
    connected_financial_account_id: str
    session_date: str | None
    status: Literal["queued"]
    job_id: str
    queue_name: str
    request_key: str
    trace_id: str
    created_at: str


class RepositionPaperPreviewResponse(BaseModel):
    proposal: RepositionProposalResponse
    preview: PaperOrderPreviewResponse
    tax_gate_status: Literal["complete", "conditional", "not_applicable"]
    warnings: list[str]
