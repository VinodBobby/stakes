import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from app.provider_adapters import (
    ProviderAccountDiscoveryResult,
    ProviderAdapterRegistry,
    ProviderCredentialMaterial,
    ProviderCredentialValidationResult,
    ProviderRegistration,
    ProviderRequestPolicy,
    ProviderTransport,
    ProviderTransportError,
    ProviderTransportResponse,
    ReconciliationCapabilityAdapter,
    UnsupportedProviderCapabilityError,
    _AlpacaCredentialValidationAdapter,
    _RobinhoodCredentialValidationAdapter,
    _SchwabAccountDiscoveryAdapter,
    decode_provider_json,
    default_provider_registry,
)
from app.schemas import ProviderRequestMetadataResponse
from app.supabase_broker_credentials import BrokerCredentialSecretMaterial
from fastapi import HTTPException


class StaticCredentialAdapter:
    def validate(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderCredentialValidationResult:
        return ProviderCredentialValidationResult(
            valid=bool(credentials.primary_key and credentials.secondary_secret),
            provider_account_id=credentials.provider_account_id,
        )


class StaticAccountDiscoveryAdapter:
    def discover(
        self,
        *,
        credentials: ProviderCredentialMaterial,
    ) -> ProviderAccountDiscoveryResult:
        return ProviderAccountDiscoveryResult(
            accounts=({"id": credentials.provider_account_id or "static-account"},)
        )


class StaticPortfolioSyncAdapter:
    def refresh(
        self,
        *,
        material: BrokerCredentialSecretMaterial,
        platform_account_id: str,
    ) -> dict[str, str | None]:
        return {
            "platform_account_id": platform_account_id,
            "provider_account_id": material.provider_account_id,
        }


class StaticReconciliationAdapter:
    def reconcile(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        local_state: dict[str, int],
        provider_state: dict[str, int],
    ) -> bool:
        return local_state == provider_state and bool(credentials.primary_key)


class StaticMarketDataAdapter:
    def fetch(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> dict[str, str]:
        return {
            "account": credentials.provider_account_id or "unknown",
            "symbol": symbol,
            "range": f"{start_date}:{end_date}",
        }


class StaticOrderAdapter:
    def submit(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        order: dict[str, object],
    ) -> dict[str, object]:
        return {"account": credentials.provider_account_id, **order}

    def fetch(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
    ) -> dict[str, str | None]:
        return {
            "account": credentials.provider_account_id,
            "order_id": provider_order_id,
        }

    def cancel(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
    ) -> dict[str, str | None]:
        return {
            "account": credentials.provider_account_id,
            "order_id": provider_order_id,
        }

    def preview(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        order: dict[str, object],
    ) -> dict[str, object]:
        return {"account": credentials.provider_account_id, **order}

    def modify(
        self,
        *,
        credentials: ProviderCredentialMaterial,
        provider_order_id: str,
        order: dict[str, object],
    ) -> dict[str, object]:
        return {
            "account": credentials.provider_account_id,
            "order_id": provider_order_id,
            **order,
        }


class ProviderAdapterContractTests(unittest.TestCase):
    def test_default_registry_is_explicit_about_provider_environments(self) -> None:
        registry = default_provider_registry()

        self.assertTrue(registry.supports("alpaca", "paper", "paper_trading"))
        self.assertTrue(registry.supports("alpaca", "paper", "reconciliation"))
        self.assertFalse(registry.supports("alpaca", "live", "order_submit"))
        self.assertTrue(registry.supports("schwab", "live_read_only", "market_data"))
        self.assertFalse(registry.supports("schwab", "live", "order_submit"))
        self.assertFalse(registry.supports("robinhood", "live", "portfolio_sync"))
        self.assertIsNotNone(
            registry.resolve("alpaca", "paper").credential_storage_adapter
        )
        self.assertIsNotNone(registry.resolve("alpaca", "paper").order_adapter)
        self.assertIsNotNone(
            registry.resolve("schwab", "live").account_discovery_adapter
        )

        with self.assertRaises(UnsupportedProviderCapabilityError) as error:
            registry.resolve("schwab", "paper")

        self.assertEqual(error.exception.code, "PROVIDER_CAPABILITY_NOT_SUPPORTED")
        self.assertNotIn("secret", str(error.exception).lower())

    def test_default_registry_portfolio_adapter_uses_material_contract(self) -> None:
        adapter = (
            default_provider_registry()
            .resolve("alpaca", "paper")
            .build_portfolio_sync_adapter()
        )
        material = BrokerCredentialSecretMaterial(
            broker_credential_id="credential-1",
            connected_broker_account_id="connected-1",
            provider="alpaca",
            environment="paper",
            provider_account_id=None,
            status="pending_validation",
            is_default=True,
            primary_key="paper-key",
            secondary_secret="paper-secret",
        )

        with self.assertRaises(HTTPException) as error:
            adapter.refresh(
                material=material,
                platform_account_id="platform-1",
            )

        self.assertEqual(error.exception.detail, "ALPACA_CREDENTIAL_NOT_READY")

    def test_registry_rejects_capabilities_without_executable_adapters(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "provider capabilities require typed adapters: order_modify",
        ):
            ProviderRegistration(
                provider="alpaca",
                environment="paper",
                capabilities=frozenset({"order_modify"}),
                exposed_capabilities=(),
            )

        registry = default_provider_registry()
        self.assertFalse(registry.supports("alpaca", "paper", "order_modify"))

        with self.assertRaisesRegex(
            ValueError,
            "provider capabilities require typed adapters: credential_validation",
        ):
            ProviderRegistration(
                provider="alpaca",
                environment="paper",
                capabilities=frozenset({"credential_validation"}),
                exposed_capabilities=(),
                credential_adapter=SimpleNamespace(validate="not-callable"),
            )

        with self.assertRaisesRegex(
            ValueError,
            "provider capabilities require typed adapters: order_submit",
        ):
            ProviderRegistration(
                provider="alpaca",
                environment="paper",
                capabilities=frozenset({"order_submit"}),
                exposed_capabilities=(),
                order_adapter=SimpleNamespace(
                    preview=lambda **_kwargs: None,
                ),
            )

        with self.assertRaisesRegex(
            ValueError,
            "provider capabilities require typed adapters: portfolio_sync",
        ):
            ProviderRegistration(
                provider="alpaca",
                environment="paper",
                capabilities=frozenset({"portfolio_sync"}),
                exposed_capabilities=(),
                portfolio_sync_factory=lambda **_kwargs: SimpleNamespace(),
            )

    def test_retry_policy_rejects_non_idempotent_methods(self) -> None:
        with self.assertRaisesRegex(ValueError, "idempotent"):
            ProviderRequestPolicy(
                timeout_seconds=2,
                max_attempts=2,
                retry_methods=frozenset({"GET", "POST"}),
            )

    def test_typed_adapters_preserve_request_metadata_on_failures_and_discovery(
        self,
    ) -> None:
        credentials = ProviderCredentialMaterial(
            primary_key="primary-key",
            secondary_secret="secondary-secret",
            provider_account_id="account-1",
        )
        alpaca_metadata = ProviderRequestMetadataResponse(
            provider="ALPACA",
            provider_environment="paper",
            request_id="alpaca-validation-request",
            endpoint="/v2/account",
            requested_at="2026-08-29T23:00:00Z",
            raw_payload_stored=False,
        )
        from app.alpaca import AlpacaRequestError

        with patch(
            "app.alpaca.validate_alpaca_account_credentials",
            side_effect=AlpacaRequestError(
                status_code=502,
                detail="ALPACA_REQUEST_FAILED",
                request_id=alpaca_metadata.request_id,
                request_metadata=alpaca_metadata,
            ),
        ):
            alpaca_result = _AlpacaCredentialValidationAdapter("paper").validate(
                credentials=credentials
            )

        self.assertEqual(
            alpaca_result.request_metadata.request_id,
            alpaca_metadata.request_id,
        )

        from fastapi import HTTPException

        robinhood_request_id = "robinhood-validation-request"
        with patch(
            "app.robinhood_crypto.RobinhoodCryptoGateway.fetch_accounts",
            side_effect=HTTPException(
                status_code=502,
                detail={
                    "code": "ROBINHOOD_CRYPTO_REQUEST_FAILED",
                    "request_id": robinhood_request_id,
                },
            ),
        ):
            robinhood_result = _RobinhoodCredentialValidationAdapter().validate(
                credentials=credentials
            )

        self.assertEqual(
            robinhood_result.request_metadata.request_id,
            robinhood_request_id,
        )

        schwab_metadata = ProviderRequestMetadataResponse(
            provider="SCHWAB",
            provider_environment="live",
            request_id="schwab-discovery-request",
            endpoint="/accounts/accountNumbers",
            requested_at="2026-08-29T23:00:00Z",
            raw_payload_stored=False,
        )
        with patch(
            "app.schwab.fetch_schwab_account_numbers_with_metadata",
            return_value=([SimpleNamespace(account_hash="hash-1")], schwab_metadata),
        ):
            schwab_result = _SchwabAccountDiscoveryAdapter().discover(
                credentials=credentials
            )

        self.assertEqual(
            schwab_result.request_metadata[0].request_id,
            schwab_metadata.request_id,
        )

    def test_static_doubles_cover_registered_capability_contracts(self) -> None:
        credentials = ProviderCredentialMaterial(
            primary_key="static-key",
            secondary_secret="static-secret",
            provider_account_id="account-1",
        )
        portfolio_material = BrokerCredentialSecretMaterial(
            broker_credential_id="credential-1",
            connected_broker_account_id="connected-1",
            provider="alpaca",
            environment="paper",
            provider_account_id="account-1",
            status="active",
            is_default=True,
            primary_key="static-key",
            secondary_secret="static-secret",
        )
        credential_adapter = StaticCredentialAdapter()
        account_adapter = StaticAccountDiscoveryAdapter()
        portfolio_adapter = StaticPortfolioSyncAdapter()
        market_data_adapter = StaticMarketDataAdapter()
        order_adapter = StaticOrderAdapter()
        reconciliation_adapter: ReconciliationCapabilityAdapter = (
            StaticReconciliationAdapter()
        )
        registration = ProviderRegistration(
            provider="alpaca",
            environment="paper",
            capabilities=frozenset(
                {
                    "credential_validation",
                    "account_discovery",
                    "portfolio_sync",
                    "market_data",
                    "orders_read",
                    "reconciliation",
                }
            ),
            exposed_capabilities=("credential_validation", "portfolio_sync"),
            credential_adapter=credential_adapter,
            account_discovery_adapter=account_adapter,
            portfolio_sync_factory=lambda **_kwargs: portfolio_adapter,
            market_data_adapter=market_data_adapter,
            order_adapter=order_adapter,
            reconciliation_adapter=reconciliation_adapter,
        )
        registry = ProviderAdapterRegistry([registration])
        resolved = registry.resolve("alpaca", "paper")

        self.assertTrue(resolved.supports("reconciliation"))
        self.assertTrue(credential_adapter.validate(credentials=credentials).valid)
        self.assertEqual(
            account_adapter.discover(credentials=credentials).accounts,
            ({"id": "account-1"},),
        )
        self.assertEqual(
            portfolio_adapter.refresh(
                material=portfolio_material,
                platform_account_id="platform-1",
            )["platform_account_id"],
            "platform-1",
        )
        self.assertEqual(
            market_data_adapter.fetch(
                credentials=credentials,
                symbol="AAPL",
                start_date="2026-01-01",
                end_date="2026-01-02",
            )["symbol"],
            "AAPL",
        )
        self.assertEqual(
            order_adapter.fetch(
                credentials=credentials,
                provider_order_id="order-1",
            )["order_id"],
            "order-1",
        )
        self.assertEqual(
            order_adapter.cancel(
                credentials=credentials,
                provider_order_id="order-1",
            )["order_id"],
            "order-1",
        )
        self.assertEqual(
            order_adapter.submit(
                credentials=credentials,
                order={"symbol": "AAPL"},
            )["symbol"],
            "AAPL",
        )
        self.assertTrue(
            reconciliation_adapter.reconcile(
                credentials=credentials,
                local_state={"equity": 10},
                provider_state={"equity": 10},
            )
        )

    def test_transport_retries_idempotent_requests_and_reuses_request_id(self) -> None:
        responses = [
            ProviderTransportResponse(status_code=429),
            ProviderTransportResponse(status_code=200, body=b'{"ok":true}'),
        ]
        requests = []
        delays = []
        transport = ProviderTransport(
            ProviderRequestPolicy(
                timeout_seconds=2,
                max_attempts=2,
                backoff_seconds=0.25,
            ),
            sleep=delays.append,
            now=lambda: datetime(2026, 8, 29, 23, 0, tzinfo=UTC),
        )

        result = transport.execute(
            provider="alpaca",
            environment="paper",
            method="GET",
            endpoint="/v2/account",
            send=lambda request: (requests.append(request) or responses.pop(0)),
        )

        self.assertEqual(result.attempts, 2)
        self.assertEqual([request.timeout_seconds for request in requests], [2, 2])
        self.assertEqual(requests[0].request_id, requests[1].request_id)
        self.assertEqual(
            requests[0].headers["X-Request-ID"],
            requests[0].request_id,
        )
        self.assertEqual(delays, [0.25])
        self.assertEqual(result.request_metadata.provider, "ALPACA")
        self.assertFalse(result.request_metadata.raw_payload_stored)
        self.assertEqual(
            decode_provider_json(result.response, invalid_response_code="x"),
            {"ok": True},
        )

    def test_transport_never_retries_order_submission(self) -> None:
        requests = []
        transport = ProviderTransport(
            ProviderRequestPolicy(timeout_seconds=2, max_attempts=3),
        )

        with self.assertRaises(ProviderTransportError) as error:
            transport.execute(
                provider="alpaca",
                environment="paper",
                method="POST",
                endpoint="/v2/orders",
                send=lambda request: (
                    requests.append(request)
                    or ProviderTransportResponse(status_code=429)
                ),
                failed_code="ALPACA_REQUEST_FAILED",
            )

        self.assertEqual(len(requests), 1)
        self.assertEqual(error.exception.provider_status_code, 429)
        self.assertFalse(error.exception.retryable)
        self.assertEqual(
            error.exception.safe_detail,
            {
                "code": "ALPACA_REQUEST_FAILED",
                "provider_status_code": 429,
                "request_id": requests[0].request_id,
            },
        )

    def test_transport_marks_network_errors_without_leaking_exception_text(
        self,
    ) -> None:
        transport = ProviderTransport(ProviderRequestPolicy(timeout_seconds=2))

        with self.assertRaises(ProviderTransportError) as error:
            transport.execute(
                provider="robinhood",
                environment="live",
                method="GET",
                endpoint="/api/v1/accounts/",
                send=lambda _request: (_ for _ in ()).throw(
                    RuntimeError("private-token-is-not-safe-to-return")
                ),
                unavailable_code="ROBINHOOD_CRYPTO_REQUEST_UNAVAILABLE",
            )

        self.assertEqual(error.exception.http_status, 503)
        self.assertEqual(
            error.exception.safe_detail["code"],
            "ROBINHOOD_CRYPTO_REQUEST_UNAVAILABLE",
        )
        self.assertEqual(
            error.exception.safe_detail["request_id"],
            error.exception.request_id,
        )
        self.assertEqual(
            error.exception.request_metadata.request_id,
            error.exception.request_id,
        )
        self.assertNotIn("private-token", str(error.exception))

    def test_invalid_provider_json_is_safe(self) -> None:
        with self.assertRaises(ProviderTransportError) as error:
            decode_provider_json(
                ProviderTransportResponse(status_code=200, body=b"not-json"),
                invalid_response_code="SCHWAB_RESPONSE_INVALID",
                request_id="request-json-invalid",
            )

        self.assertEqual(
            error.exception.safe_detail,
            {
                "code": "SCHWAB_RESPONSE_INVALID",
                "request_id": "request-json-invalid",
            },
        )


if __name__ == "__main__":
    unittest.main()
