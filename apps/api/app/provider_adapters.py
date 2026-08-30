"""Shared provider capability contracts, registry, and request policy.

Provider modules own provider-specific authentication and payload mapping.  This
module owns the boundary they expose to the rest of the API: explicit
capabilities, environment-scoped registration, and safe request execution
metadata.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from app.schemas import (
    BrokerCapability,
    PortfolioSnapshotResponse,
    ProviderRequestMetadataResponse,
)

if TYPE_CHECKING:
    from app.supabase_broker_credentials import BrokerCredentialSecretMaterial

ProviderName = Literal["alpaca", "schwab", "robinhood"]
ProviderEnvironment = Literal["paper", "live"]
ProviderCapability = Literal[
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
    "reconciliation",
]
ProviderOperation = Literal[
    "credential",
    "account_discovery",
    "portfolio_sync",
    "market_data",
    "orders",
    "reconciliation",
]

_RETRYABLE_STATUS_CODES = frozenset({408, 425, 429, 500, 502, 503, 504})
_SAFE_RETRY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_PROVIDER_LABELS: Mapping[ProviderName, Literal["ALPACA", "SCHWAB", "ROBINHOOD"]] = {
    "alpaca": "ALPACA",
    "schwab": "SCHWAB",
    "robinhood": "ROBINHOOD",
}
def provider_safe_detail(
    code: str,
    *,
    request_id: str | None = None,
    provider_status_code: int | None = None,
) -> dict[str, str | int]:
    """Build a redacted provider error detail with correlation evidence."""

    detail: dict[str, str | int] = {"code": code}
    if provider_status_code is not None:
        detail["provider_status_code"] = provider_status_code
    if request_id is not None:
        detail["request_id"] = request_id
    return detail


@dataclass(frozen=True)
class ProviderCredentialMaterial:
    """Opaque credential values passed to a provider capability adapter."""

    primary_key: str
    secondary_secret: str
    provider_account_id: str | None = None


class CredentialStorageCapabilityAdapter(Protocol):
    def load(
        self,
        *,
        profile: Any,
        platform_account_id: str,
        broker_credential_id: str,
    ) -> ProviderCredentialMaterial: ...


@dataclass(frozen=True)
class ProviderCredentialValidationResult:
    valid: bool
    provider_account_id: str | None
    request_metadata: ProviderRequestMetadataResponse | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class ProviderAccountDiscoveryResult:
    accounts: tuple[Mapping[str, Any], ...]
    request_metadata: tuple[ProviderRequestMetadataResponse, ...] = ()


class CredentialCapabilityAdapter(Protocol):
    def validate(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderCredentialValidationResult: ...


class AccountDiscoveryCapabilityAdapter(Protocol):
    def discover(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderAccountDiscoveryResult: ...


@runtime_checkable
class PortfolioSyncCapabilityAdapter(Protocol):
    def refresh(
        self,
        *,
        material: BrokerCredentialSecretMaterial,
        platform_account_id: str,
    ) -> PortfolioSnapshotResponse: ...


class MarketDataCapabilityAdapter(Protocol):
    def fetch(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> Any: ...


class OrderCapabilityAdapter(Protocol):
    def preview(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        order: Mapping[str, Any],
    ) -> Any: ...

    def submit(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        order: Mapping[str, Any],
    ) -> Any: ...

    def fetch(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
    ) -> Any: ...

    def cancel(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
    ) -> Any: ...

    def modify(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
        order: Mapping[str, Any],
    ) -> Any: ...


class ReconciliationCapabilityAdapter(Protocol):
    def reconcile(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        local_state: Mapping[str, Any],
        provider_state: Mapping[str, Any],
    ) -> Any: ...


@dataclass(frozen=True)
class ProviderRequestPolicy:
    """Provider request limits shared by all HTTP client implementations.

    Retries are opt-in and limited to idempotent methods.  The default is one
    attempt, which preserves the current provider behavior and prevents a
    network ambiguity from duplicating an order submission.
    """

    timeout_seconds: float
    max_attempts: int = 1
    backoff_seconds: float = 0.0
    retry_status_codes: frozenset[int] = field(
        default_factory=lambda: _RETRYABLE_STATUS_CODES
    )
    retry_methods: frozenset[str] = field(default_factory=lambda: _SAFE_RETRY_METHODS)

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if self.backoff_seconds < 0:
            raise ValueError("backoff_seconds cannot be negative")
        normalized_methods = frozenset(
            method.upper() for method in self.retry_methods
        )
        unsafe_methods = normalized_methods - _SAFE_RETRY_METHODS
        if unsafe_methods:
            raise ValueError(
                "retry_methods must contain only idempotent methods: "
                + ", ".join(sorted(unsafe_methods))
            )
        object.__setattr__(
            self,
            "retry_methods",
            normalized_methods,
        )


@dataclass(frozen=True)
class ProviderRequest:
    provider: ProviderName
    environment: ProviderEnvironment
    method: str
    endpoint: str
    timeout_seconds: float
    request_id: str
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderTransportResponse:
    status_code: int
    body: bytes = b""
    headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderTransportResult:
    response: ProviderTransportResponse
    request_metadata: ProviderRequestMetadataResponse
    attempts: int


class ProviderTransportError(Exception):
    """Safe, provider-neutral failure raised by :class:`ProviderTransport`."""

    def __init__(
        self,
        *,
        code: str,
        http_status: int,
        provider_status_code: int | None = None,
        retryable: bool = False,
        request_id: str | None = None,
        request_metadata: ProviderRequestMetadataResponse | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.http_status = http_status
        self.provider_status_code = provider_status_code
        self.retryable = retryable
        self.request_id = request_id
        self.request_metadata = request_metadata

    @property
    def safe_detail(self) -> dict[str, str | int]:
        return provider_safe_detail(
            self.code,
            request_id=self.request_id,
            provider_status_code=self.provider_status_code,
        )


def build_provider_request_metadata(
    *,
    provider: ProviderName,
    environment: ProviderEnvironment,
    method: str,
    endpoint: str,
    requested_at: datetime | str,
    request_id: str | None = None,
    source: Literal["provider", "static_fixture"] = "provider",
    feed: str | None = None,
    metadata_environment: Literal["paper", "live", "real"] | None = None,
) -> ProviderRequestMetadataResponse:
    """Build redacted, stable evidence metadata for one provider request."""

    timestamp = _timestamp(requested_at)
    normalized_method = method.upper()
    resolved_request_id = request_id or _request_id(
        provider=provider,
        environment=environment,
        method=normalized_method,
        endpoint=endpoint,
        requested_at=timestamp,
    )
    return ProviderRequestMetadataResponse(
        provider=_PROVIDER_LABELS[provider],
        provider_environment=metadata_environment or environment,
        request_id=resolved_request_id,
        endpoint=endpoint,
        requested_at=timestamp,
        raw_payload_stored=False,
        source=source,
        feed=feed,
    )


class ProviderTransport:
    """Apply timeout, safe retry, request ID, and error policy to one request."""

    def __init__(
        self,
        policy: ProviderRequestPolicy,
        *,
        sleep: Callable[[float], None] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.policy = policy
        self._sleep = sleep or (lambda _seconds: None)
        self._now = now or (lambda: datetime.now(UTC))

    def execute(
        self,
        *,
        provider: ProviderName,
        environment: ProviderEnvironment,
        method: str,
        endpoint: str,
        send: Callable[[ProviderRequest], ProviderTransportResponse],
        request_id: str | None = None,
        metadata_environment: Literal["paper", "live", "real"] | None = None,
        failed_code: str = "PROVIDER_REQUEST_FAILED",
        unavailable_code: str = "PROVIDER_REQUEST_UNAVAILABLE",
        invalid_response_code: str = "PROVIDER_RESPONSE_INVALID",
    ) -> ProviderTransportResult:
        normalized_method = method.upper()
        requested_at = self._now()
        metadata = build_provider_request_metadata(
            provider=provider,
            environment=environment,
            method=normalized_method,
            endpoint=endpoint,
            requested_at=requested_at,
            request_id=request_id,
            metadata_environment=metadata_environment,
        )
        resolved_request_id = metadata.request_id
        can_retry = normalized_method in self.policy.retry_methods

        for attempt in range(1, self.policy.max_attempts + 1):
            request = ProviderRequest(
                provider=provider,
                environment=environment,
                method=normalized_method,
                endpoint=endpoint,
                timeout_seconds=self.policy.timeout_seconds,
                request_id=resolved_request_id,
                headers={"X-Request-ID": resolved_request_id},
            )
            try:
                response = send(request)
            except Exception as error:
                if can_retry and attempt < self.policy.max_attempts:
                    self._sleep(self._retry_delay(attempt))
                    continue
                raise ProviderTransportError(
                    code=unavailable_code,
                    http_status=503,
                    retryable=can_retry,
                    request_id=resolved_request_id,
                    request_metadata=metadata,
                ) from error

            retryable = (
                normalized_method in self.policy.retry_methods
                and response.status_code in self.policy.retry_status_codes
            )
            if 200 <= response.status_code < 300:
                return ProviderTransportResult(
                    response=response,
                    request_metadata=metadata,
                    attempts=attempt,
                )
            if retryable and can_retry and attempt < self.policy.max_attempts:
                self._sleep(self._retry_delay(attempt))
                continue
            raise ProviderTransportError(
                code=failed_code,
                http_status=502,
                provider_status_code=response.status_code,
                retryable=retryable,
                request_id=resolved_request_id,
                request_metadata=metadata,
            )

        raise ProviderTransportError(
            code=invalid_response_code,
            http_status=502,
            request_id=resolved_request_id,
            request_metadata=metadata,
        )

    def _retry_delay(self, attempt: int) -> float:
        return self.policy.backoff_seconds * (2 ** (attempt - 1))


def decode_provider_json(
    response: ProviderTransportResponse,
    *,
    invalid_response_code: str,
    request_id: str | None = None,
) -> Any:
    if not response.body:
        return None
    try:
        return json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as error:
        raise ProviderTransportError(
            code=invalid_response_code,
            http_status=502,
            request_id=request_id,
        ) from error


def provider_http_detail(error: ProviderTransportError) -> dict[str, str | int]:
    """Return the only provider failure fields safe to expose to API clients."""

    return error.safe_detail


def _executable_adapter(adapter: Any, *methods: str) -> Any | None:
    if adapter is None or any(
        not callable(getattr(adapter, method, None)) for method in methods
    ):
        return None
    return adapter


def _typed_portfolio_sync_adapter(
    adapter: Any,
) -> PortfolioSyncCapabilityAdapter | None:
    if not isinstance(adapter, PortfolioSyncCapabilityAdapter) or not callable(
        getattr(adapter, "refresh", None)
    ):
        return None
    return adapter


@dataclass(frozen=True)
class ProviderRegistration:
    provider: ProviderName
    environment: ProviderEnvironment
    capabilities: frozenset[ProviderCapability]
    exposed_capabilities: tuple[BrokerCapability, ...]
    portfolio_capabilities: tuple[BrokerCapability, ...] = ()
    credential_storage_adapter: CredentialStorageCapabilityAdapter | None = None
    credential_adapter: CredentialCapabilityAdapter | None = None
    account_discovery_adapter: AccountDiscoveryCapabilityAdapter | None = None
    portfolio_sync_factory: Callable[..., PortfolioSyncCapabilityAdapter] | None = None
    market_data_adapter: MarketDataCapabilityAdapter | None = None
    order_adapter: OrderCapabilityAdapter | None = None
    reconciliation_adapter: ReconciliationCapabilityAdapter | None = None
    _portfolio_sync_factory_valid: bool = field(init=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_portfolio_sync_factory_valid",
            self._validate_portfolio_sync_factory(),
        )
        missing_adapters = sorted(
            capability
            for capability in self.capabilities
            if self._adapter_for(capability) is None
        )
        if missing_adapters:
            raise ValueError(
                "provider capabilities require typed adapters: "
                + ", ".join(missing_adapters)
            )
        declared_capabilities = set(self.capabilities)
        undeclared = sorted(
            {
                *self.exposed_capabilities,
                *self.portfolio_capabilities,
            }
            - declared_capabilities
        )
        if undeclared:
            raise ValueError(
                "exposed capabilities must be declared: "
                + ", ".join(undeclared)
            )

    def _validate_portfolio_sync_factory(self) -> bool:
        factory = self.portfolio_sync_factory
        if not callable(factory):
            return False
        try:
            adapter = factory()
        except TypeError:
            return False
        return _typed_portfolio_sync_adapter(adapter) is not None

    def supports(self, capability: ProviderCapability) -> bool:
        return (
            capability in self.capabilities
            and self._adapter_for(capability) is not None
        )

    def _adapter_for(self, capability: ProviderCapability) -> Any:
        if capability == "credential_storage":
            return _executable_adapter(self.credential_storage_adapter, "load")
        if capability == "credential_validation":
            return _executable_adapter(self.credential_adapter, "validate")
        if capability == "account_discovery":
            return _executable_adapter(self.account_discovery_adapter, "discover")
        if capability in {
            "account_read",
            "fills_read",
            "orders_read",
            "portfolio_sync",
            "positions_read",
        }:
            return (
                self.portfolio_sync_factory
                if self._portfolio_sync_factory_valid
                else None
            )
        if capability == "market_data":
            return _executable_adapter(self.market_data_adapter, "fetch")
        if capability == "order_preview":
            return _executable_adapter(self.order_adapter, "preview")
        if capability in {"order_submit", "paper_trading", "live_trading"}:
            return _executable_adapter(self.order_adapter, "submit")
        if capability == "order_modify":
            return _executable_adapter(self.order_adapter, "modify")
        if capability == "order_cancel":
            return _executable_adapter(self.order_adapter, "cancel")
        if capability == "reconciliation":
            return _executable_adapter(self.reconciliation_adapter, "reconcile")
        return None

    def build_portfolio_sync_adapter(
        self, **kwargs: Any
    ) -> PortfolioSyncCapabilityAdapter:
        factory = self.portfolio_sync_factory
        if not self.supports("portfolio_sync") or not callable(factory):
            raise UnsupportedProviderCapabilityError(
                provider=self.provider,
                environment=self.environment,
                capability="portfolio_sync",
            )
        adapter = _typed_portfolio_sync_adapter(factory(**kwargs))
        if adapter is None:
            raise UnsupportedProviderCapabilityError(
                provider=self.provider,
                environment=self.environment,
                capability="portfolio_sync",
            )
        return adapter


class UnsupportedProviderCapabilityError(ValueError):
    def __init__(
        self,
        *,
        provider: str,
        environment: str,
        capability: str,
    ) -> None:
        super().__init__(
            f"{provider}/{environment} does not support {capability}"
        )
        self.provider = provider
        self.environment = environment
        self.capability = capability
        self.code = "PROVIDER_CAPABILITY_NOT_SUPPORTED"

    @property
    def safe_detail(self) -> dict[str, str]:
        return {
            "code": self.code,
            "provider": self.provider,
            "environment": self.environment,
            "capability": self.capability,
        }


class ProviderAdapterRegistry:
    """Resolve only explicitly registered provider/environment combinations."""

    def __init__(self, registrations: Iterable[ProviderRegistration]) -> None:
        resolved: dict[
            tuple[ProviderName, ProviderEnvironment], ProviderRegistration
        ] = {}
        for registration in registrations:
            key = (registration.provider, registration.environment)
            if key in resolved:
                raise ValueError(f"duplicate provider registration: {key}")
            resolved[key] = registration
        self._registrations = resolved

    def resolve(self, provider: str, environment: str) -> ProviderRegistration:
        normalized_provider = canonical_provider_name(provider)
        normalized_environment = canonical_provider_environment(environment)
        registration = self._registrations.get(
            (normalized_provider, normalized_environment)
        )
        if registration is None:
            raise UnsupportedProviderCapabilityError(
                provider=normalized_provider,
                environment=normalized_environment,
                capability="provider_environment",
            )
        return registration

    def supports(
        self,
        provider: str,
        environment: str,
        capability: ProviderCapability,
    ) -> bool:
        try:
            return self.resolve(provider, environment).supports(capability)
        except UnsupportedProviderCapabilityError:
            return False

    def require(
        self,
        provider: str,
        environment: str,
        capability: ProviderCapability,
    ) -> ProviderRegistration:
        registration = self.resolve(provider, environment)
        if not registration.supports(capability):
            raise UnsupportedProviderCapabilityError(
                provider=registration.provider,
                environment=registration.environment,
                capability=capability,
            )
        return registration

    def capabilities(
        self,
        provider: str,
        environment: str,
    ) -> tuple[ProviderCapability, ...]:
        return tuple(
            sorted(self.resolve(provider, environment).capabilities)
        )  # type: ignore[return-value]

    def exposed_capabilities(self, provider: str) -> list[BrokerCapability]:
        normalized_provider = canonical_provider_name(provider)
        registrations = [
            registration
            for (registered_provider, _), registration in self._registrations.items()
            if registered_provider == normalized_provider
        ]
        if not registrations:
            raise UnsupportedProviderCapabilityError(
                provider=normalized_provider,
                environment="unknown",
                capability="provider",
            )
        capabilities: list[BrokerCapability] = []
        for registration in registrations:
            for capability in registration.exposed_capabilities:
                if capability not in capabilities:
                    capabilities.append(capability)
        return capabilities

    def portfolio_capabilities(
        self,
        provider: str,
        environment: str,
    ) -> list[BrokerCapability]:
        return list(self.resolve(provider, environment).portfolio_capabilities)


def canonical_provider_name(provider: str) -> ProviderName:
    normalized = provider.strip().lower()
    aliases: Mapping[str, ProviderName] = {
        "alpaca": "alpaca",
        "schwab": "schwab",
        "charles schwab": "schwab",
        "robinhood": "robinhood",
        "robinhood crypto": "robinhood",
    }
    try:
        return aliases[normalized]
    except KeyError as error:
        raise UnsupportedProviderCapabilityError(
            provider=normalized,
            environment="unknown",
            capability="provider",
        ) from error


def canonical_provider_environment(environment: str) -> ProviderEnvironment:
    normalized = environment.strip().lower()
    aliases: Mapping[str, ProviderEnvironment] = {
        "paper": "paper",
        "live": "live",
        "real": "live",
        "live_read_only": "live",
    }
    try:
        return aliases[normalized]
    except KeyError as error:
        raise UnsupportedProviderCapabilityError(
            provider="unknown",
            environment=normalized,
            capability="environment",
        ) from error


def default_provider_registry() -> ProviderAdapterRegistry:
    """Return the explicit provider/environment matrix used by API surfaces."""

    return ProviderAdapterRegistry(
        (
            ProviderRegistration(
                provider="alpaca",
                environment="paper",
                capabilities=frozenset(
                    {
                        "credential_storage",
                        "credential_validation",
                        "account_read",
                        "portfolio_sync",
                        "positions_read",
                        "orders_read",
                        "market_data",
                        "order_preview",
                        "order_submit",
                        "reconciliation",
                        "paper_trading",
                    }
                ),
                exposed_capabilities=(
                    "credential_storage",
                    "credential_validation",
                    "portfolio_sync",
                    "order_preview",
                    "order_submit",
                    "paper_trading",
                ),
                portfolio_capabilities=(
                    "credential_storage",
                    "credential_validation",
                    "account_read",
                    "portfolio_sync",
                    "positions_read",
                    "orders_read",
                    "order_submit",
                    "paper_trading",
                ),
                credential_storage_adapter=_default_credential_storage_adapter(),
                credential_adapter=_AlpacaCredentialValidationAdapter("paper"),
                portfolio_sync_factory=_alpaca_portfolio_sync_factory,
                market_data_adapter=_AlpacaMarketDataAdapter("paper"),
                order_adapter=_AlpacaOrderAdapter("paper"),
                reconciliation_adapter=_StateReconciliationAdapter(),
            ),
            ProviderRegistration(
                provider="alpaca",
                environment="live",
                capabilities=frozenset(
                    {
                        "credential_storage",
                        "credential_validation",
                    }
                ),
                exposed_capabilities=(
                    "credential_storage",
                    "credential_validation",
                ),
                portfolio_capabilities=(
                    "credential_storage",
                    "credential_validation",
                ),
                credential_storage_adapter=_default_credential_storage_adapter(),
                credential_adapter=_AlpacaCredentialValidationAdapter("live"),
            ),
            ProviderRegistration(
                provider="schwab",
                environment="live",
                capabilities=frozenset(
                    {
                        "credential_storage",
                        "account_discovery",
                        "account_read",
                        "portfolio_sync",
                        "positions_read",
                        "market_data",
                        "reconciliation",
                    }
                ),
                exposed_capabilities=(
                    "credential_storage",
                    "account_discovery",
                    "portfolio_sync",
                    "market_data",
                ),
                portfolio_capabilities=(
                    "credential_storage",
                    "account_read",
                    "portfolio_sync",
                    "positions_read",
                    "account_discovery",
                    "market_data",
                ),
                credential_storage_adapter=_default_credential_storage_adapter(),
                account_discovery_adapter=_SchwabAccountDiscoveryAdapter(),
                portfolio_sync_factory=_schwab_portfolio_sync_factory,
                market_data_adapter=_SchwabMarketDataAdapter(),
                reconciliation_adapter=_StateReconciliationAdapter(),
            ),
            ProviderRegistration(
                provider="robinhood",
                environment="live",
                capabilities=frozenset(
                    {
                        "credential_storage",
                        "credential_validation",
                        "account_discovery",
                    }
                ),
                exposed_capabilities=(
                    "credential_storage",
                    "credential_validation",
                    "account_discovery",
                ),
                portfolio_capabilities=(),
                credential_storage_adapter=_default_credential_storage_adapter(),
                credential_adapter=_RobinhoodCredentialValidationAdapter(),
                account_discovery_adapter=_RobinhoodAccountDiscoveryAdapter(),
            ),
        )
    )


class _SupabaseCredentialStorageAdapter:
    def load(
        self,
        *,
        profile: Any,
        platform_account_id: str,
        broker_credential_id: str,
    ) -> ProviderCredentialMaterial:
        from app.supabase_broker_credentials import (
            get_broker_credential_secret_material,
        )

        material = get_broker_credential_secret_material(
            profile,
            platform_account_id,
            broker_credential_id=broker_credential_id,
        )
        return ProviderCredentialMaterial(
            primary_key=material.primary_key,
            secondary_secret=material.secondary_secret,
            provider_account_id=material.provider_account_id,
        )


class _AlpacaCredentialValidationAdapter:
    def __init__(self, environment: ProviderEnvironment) -> None:
        self.environment = environment

    def validate(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderCredentialValidationResult:
        from app.alpaca import (
            AlpacaRequestError,
            validate_alpaca_account_credentials,
        )

        try:
            account, metadata = validate_alpaca_account_credentials(
                api_key=credentials.primary_key,
                api_secret=credentials.secondary_secret,
                environment=self.environment,
            )
        except AlpacaRequestError as error:
            return ProviderCredentialValidationResult(
                valid=False,
                provider_account_id=credentials.provider_account_id,
                request_metadata=(
                    error.request_metadata
                    or _provider_failure_metadata(
                        provider="alpaca",
                        environment=self.environment,
                        method="GET",
                        endpoint="/v2/account",
                        request_id=error.request_id,
                    )
                ),
                error_code=error.detail,
            )
        return ProviderCredentialValidationResult(
            valid=True,
            provider_account_id=account.account_id,
            request_metadata=metadata,
        )


class _RobinhoodCredentialValidationAdapter:
    def validate(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderCredentialValidationResult:
        from fastapi import HTTPException

        from app.robinhood_crypto import (
            RobinhoodCryptoCredentials,
            RobinhoodCryptoGateway,
        )

        try:
            discovery = RobinhoodCryptoGateway().fetch_accounts(
                credentials=RobinhoodCryptoCredentials(
                    api_key=credentials.primary_key,
                    base64_private_key=credentials.secondary_secret,
                )
            )
        except HTTPException as error:
            return ProviderCredentialValidationResult(
                valid=False,
                provider_account_id=credentials.provider_account_id,
                request_metadata=_provider_failure_metadata(
                    provider="robinhood",
                    environment="live",
                    method="GET",
                    endpoint="/api/v2/crypto/trading/accounts/?limit=100",
                    request_id=_http_exception_request_id(error),
                ),
                error_code=_http_exception_code(
                    error,
                    "ROBINHOOD_CREDENTIAL_VALIDATION_FAILED",
                ),
            )
        account = next(
            (
                account
                for account in discovery.accounts
                if credentials.provider_account_id is None
                or account.account_number == credentials.provider_account_id
            ),
            None,
        )
        if account is None or account.status.lower() != "active":
            return ProviderCredentialValidationResult(
                valid=False,
                provider_account_id=credentials.provider_account_id,
                request_metadata=(
                    discovery.request_metadata[-1]
                    if discovery.request_metadata
                    else None
                ),
                error_code="ROBINHOOD_ACCOUNT_NOT_VALID",
            )
        return ProviderCredentialValidationResult(
            valid=True,
            provider_account_id=account.account_number,
            request_metadata=(
                discovery.request_metadata[-1]
                if discovery.request_metadata
                else None
            ),
        )


class _SchwabAccountDiscoveryAdapter:
    def discover(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderAccountDiscoveryResult:
        from app.schwab import fetch_schwab_account_numbers_with_metadata

        accounts, metadata = fetch_schwab_account_numbers_with_metadata(
            access_token=credentials.primary_key
        )
        return ProviderAccountDiscoveryResult(
            accounts=tuple(_model_dump(account) for account in accounts),
            request_metadata=(metadata,),
        )


class _RobinhoodAccountDiscoveryAdapter:
    def discover(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderAccountDiscoveryResult:
        from app.robinhood_crypto import (
            RobinhoodCryptoCredentials,
            RobinhoodCryptoGateway,
        )

        discovery = RobinhoodCryptoGateway().fetch_accounts(
            credentials=RobinhoodCryptoCredentials(
                api_key=credentials.primary_key,
                base64_private_key=credentials.secondary_secret,
            )
        )
        return ProviderAccountDiscoveryResult(
            accounts=tuple(_model_dump(account) for account in discovery.accounts),
            request_metadata=tuple(discovery.request_metadata),
        )


class _SchwabMarketDataAdapter:
    def fetch(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> Any:
        from app.schwab import SchwabMarketDataGateway

        return SchwabMarketDataGateway().fetch_price_history(
            access_token=credentials.primary_key,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
        )


class _AlpacaMarketDataAdapter:
    def __init__(self, environment: ProviderEnvironment) -> None:
        self.environment = environment

    def fetch(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> Any:
        from app.alpaca import (
            ALPACA_MARKET_DATA_API_URL_DEFAULT,
            AlpacaCredentials,
            AlpacaPaperTradingGateway,
        )

        return AlpacaPaperTradingGateway(
            AlpacaCredentials(
                api_key=credentials.primary_key,
                api_secret=credentials.secondary_secret,
                api_url=ALPACA_MARKET_DATA_API_URL_DEFAULT,
            )
        ).fetch_bars(
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            mode="paper",
        )


class _AlpacaOrderAdapter:
    def __init__(self, environment: ProviderEnvironment) -> None:
        self.environment = environment

    def _gateway(self, credentials: ProviderCredentialMaterial) -> Any:
        from app.alpaca import (
            ALPACA_PAPER_API_URL_DEFAULT,
            ALPACA_REAL_API_URL_DEFAULT,
            AlpacaCredentials,
            AlpacaPaperTradingGateway,
        )

        if self.environment != "paper":
            raise UnsupportedProviderCapabilityError(
                provider="alpaca",
                environment=self.environment,
                capability="order_submit",
            )
        api_url = (
            ALPACA_PAPER_API_URL_DEFAULT
            if self.environment == "paper"
            else ALPACA_REAL_API_URL_DEFAULT
        )
        return AlpacaPaperTradingGateway(
            AlpacaCredentials(
                api_key=credentials.primary_key,
                api_secret=credentials.secondary_secret,
                api_url=api_url,
            )
        )

    def preview(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        order: Mapping[str, Any],
    ) -> dict[str, Any]:
        return {
            "provider": "alpaca",
            "environment": self.environment,
            "paper_only": self.environment == "paper",
            "order": dict(order),
        }

    def submit(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        order: Mapping[str, Any],
    ) -> Any:
        return self._gateway(credentials).submit_order(
            client_order_id=str(order["client_order_id"]),
            symbol=str(order["symbol"]),
            side=order["side"],
            notional=float(order["notional"]),
            mode="paper",
        )

    def fetch(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
    ) -> Any:
        return self._gateway(credentials).fetch_order(provider_order_id, mode="paper")

    def cancel(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
    ) -> Any:
        return self._gateway(credentials).cancel_order(provider_order_id, mode="paper")

    def modify(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
        order: Mapping[str, Any],
    ) -> Any:
        raise UnsupportedProviderCapabilityError(
            provider="alpaca",
            environment=self.environment,
            capability="order_modify",
        )


class _StateReconciliationAdapter:
    def reconcile(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        local_state: Mapping[str, Any],
        provider_state: Mapping[str, Any],
    ) -> bool:
        return dict(local_state) == dict(provider_state)


def _model_dump(value: Any) -> Mapping[str, Any]:
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return model_dump(mode="json")
    return dict(vars(value))


def _default_credential_storage_adapter() -> CredentialStorageCapabilityAdapter:
    return _SupabaseCredentialStorageAdapter()


def _provider_failure_metadata(
    *,
    provider: ProviderName,
    environment: ProviderEnvironment,
    method: str,
    endpoint: str,
    request_id: str | None,
) -> ProviderRequestMetadataResponse:
    metadata_environment: Literal["paper", "live", "real"] = environment
    if provider == "alpaca" and environment == "live":
        metadata_environment = "real"
    return build_provider_request_metadata(
        provider=provider,
        environment=environment,
        method=method,
        endpoint=endpoint,
        requested_at=datetime.now(UTC),
        request_id=request_id,
        metadata_environment=metadata_environment,
    )


def _http_exception_request_id(error: Any) -> str | None:
    detail = getattr(error, "detail", None)
    if isinstance(detail, Mapping):
        request_id = detail.get("request_id")
        if isinstance(request_id, str):
            return request_id
    return None


def _http_exception_code(error: Any, fallback: str) -> str:
    detail = getattr(error, "detail", None)
    if isinstance(detail, Mapping):
        code = detail.get("code")
        if isinstance(code, str):
            return code
    if isinstance(detail, str) and detail:
        return detail
    return fallback


def _alpaca_portfolio_sync_factory(
    **kwargs: Any,
) -> PortfolioSyncCapabilityAdapter:
    from app.portfolio import AlpacaBrokerPortfolioSyncAdapter

    return AlpacaBrokerPortfolioSyncAdapter(store=kwargs.get("store"))


def _schwab_portfolio_sync_factory(
    **kwargs: Any,
) -> PortfolioSyncCapabilityAdapter:
    from app.portfolio import SchwabBrokerPortfolioSyncAdapter

    return SchwabBrokerPortfolioSyncAdapter(
        gateway=kwargs.get("schwab_gateway"),
        store=kwargs.get("store"),
    )


def _request_id(
    *,
    provider: ProviderName,
    environment: ProviderEnvironment,
    method: str,
    endpoint: str,
    requested_at: str,
) -> str:
    digest = sha256(
        f"{provider}|{environment}|{method}|{endpoint}|{requested_at}".encode()
    ).hexdigest()[:16]
    return f"{provider}-{environment}-{method.lower()}-{digest}"


def _timestamp(value: datetime | str) -> str:
    if isinstance(value, str):
        return value
    normalized = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    return normalized.isoformat().replace("+00:00", "Z")
