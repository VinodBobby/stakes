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
from typing import Any, Literal, Protocol

from app.schemas import BrokerCapability, ProviderRequestMetadataResponse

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


@dataclass(frozen=True)
class ProviderCredentialMaterial:
    """Opaque credential values passed to a provider capability adapter."""

    primary_key: str
    secondary_secret: str
    provider_account_id: str | None = None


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


class PortfolioSyncCapabilityAdapter(Protocol):
    def refresh(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        platform_account_id: str,
    ) -> Any: ...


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
        object.__setattr__(
            self,
            "retry_methods",
            frozenset(method.upper() for method in self.retry_methods),
        )


@dataclass(frozen=True)
class ProviderRequest:
    provider: ProviderName
    environment: ProviderEnvironment
    method: str
    endpoint: str
    timeout_seconds: float
    request_id: str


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
    ) -> None:
        super().__init__(code)
        self.code = code
        self.http_status = http_status
        self.provider_status_code = provider_status_code
        self.retryable = retryable

    @property
    def safe_detail(self) -> dict[str, str | int]:
        detail: dict[str, str | int] = {"code": self.code}
        if self.provider_status_code is not None:
            detail["provider_status_code"] = self.provider_status_code
        return detail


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
                ) from error

            retryable = response.status_code in self.policy.retry_status_codes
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
            )

        raise ProviderTransportError(
            code=invalid_response_code,
            http_status=502,
        )

    def _retry_delay(self, attempt: int) -> float:
        return self.policy.backoff_seconds * (2 ** (attempt - 1))


def decode_provider_json(
    response: ProviderTransportResponse,
    *,
    invalid_response_code: str,
) -> Any:
    if not response.body:
        return None
    try:
        return json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as error:
        raise ProviderTransportError(
            code=invalid_response_code,
            http_status=502,
        ) from error


def provider_http_detail(error: ProviderTransportError) -> dict[str, str | int]:
    """Return the only provider failure fields safe to expose to API clients."""

    return error.safe_detail


@dataclass(frozen=True)
class ProviderRegistration:
    provider: ProviderName
    environment: ProviderEnvironment
    capabilities: frozenset[ProviderCapability]
    exposed_capabilities: tuple[BrokerCapability, ...]
    portfolio_capabilities: tuple[BrokerCapability, ...] = ()
    credential_adapter: CredentialCapabilityAdapter | None = None
    account_discovery_adapter: AccountDiscoveryCapabilityAdapter | None = None
    portfolio_sync_factory: Callable[..., Any] | None = None
    market_data_adapter: MarketDataCapabilityAdapter | None = None
    order_adapter: OrderCapabilityAdapter | None = None
    reconciliation_adapter: ReconciliationCapabilityAdapter | None = None

    def supports(self, capability: ProviderCapability) -> bool:
        return capability in self.capabilities

    def build_portfolio_sync_adapter(self, **kwargs: Any) -> Any:
        if not self.supports("portfolio_sync") or self.portfolio_sync_factory is None:
            raise UnsupportedProviderCapabilityError(
                provider=self.provider,
                environment=self.environment,
                capability="portfolio_sync",
            )
        return self.portfolio_sync_factory(**kwargs)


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
                portfolio_sync_factory=_alpaca_portfolio_sync_factory,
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
                portfolio_sync_factory=_schwab_portfolio_sync_factory,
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
            ),
        )
    )


def _alpaca_portfolio_sync_factory(**kwargs: Any) -> Any:
    from app.portfolio import AlpacaBrokerPortfolioSyncAdapter

    return AlpacaBrokerPortfolioSyncAdapter(store=kwargs.get("store"))


def _schwab_portfolio_sync_factory(**kwargs: Any) -> Any:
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
