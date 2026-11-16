import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.account_alpaca_gateways import (
    AccountPaperOrdersGateway,
    resolve_account_historical_bars_gateway,
    resolve_account_paper_orders_gateway,
)
from app.alpaca import (
    AlpacaCredentials,
    AlpacaPaperTradingGateway,
    AlpacaSettings,
)
from app.config import settings
from app.portfolio import paper_trading_connected_account_id
from app.schemas import ConnectedAccountResponse
from app.supabase_broker_credentials import BrokerCredentialSecretMaterial
from fastapi import HTTPException

ACCOUNT_ID = "6c3d1f7b-0528-4f2c-9518-4c9389a4c9f1"
CONNECTED_ACCOUNT_ID = "22222222-2222-2222-2222-222222222222"
PROFILE = SimpleNamespace(user_id="00000000-0000-0000-0000-000000000001")
MATERIAL = BrokerCredentialSecretMaterial(
    broker_credential_id="11111111-1111-1111-1111-111111111111",
    connected_broker_account_id=CONNECTED_ACCOUNT_ID,
    provider="alpaca",
    environment="paper",
    provider_account_id="PA3QRPBUCL4A",
    status="active",
    is_default=True,
    primary_key="PK-USER",
    secondary_secret="user-secret",
)


def _resolution(source: str, credential_id: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        credential_source=source,
        broker_credential_id=credential_id,
        reason_codes=[] if source != "none" else ["FALLBACK_NOT_ALLOWED"],
    )


def _alpaca_settings(*, market_data: bool, paper: bool) -> AlpacaSettings:
    def credentials(configured: bool, prefix: str, url: str) -> AlpacaCredentials:
        return AlpacaCredentials(
            api_key=f"{prefix}-KEY" if configured else "",
            api_secret=f"{prefix}-SECRET" if configured else "",
            api_url=url,
        )

    return AlpacaSettings(
        paper=credentials(paper, "PLATFORM-PAPER", "https://paper-api.alpaca.markets"),
        real=credentials(False, "REAL", "https://api.alpaca.markets"),
        market_data=credentials(
            market_data,
            "PLATFORM-DATA",
            "https://data.alpaca.markets",
        ),
    )


class AccountAlpacaGatewayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_auth_mode = settings.auth_mode
        settings.auth_mode = "supabase"
        patches = [
            patch(
                "app.account_alpaca_gateways.is_demo_mode_enabled", return_value=False
            ),
            patch(
                "app.account_alpaca_gateways.is_static_alpaca_data_enabled",
                return_value=False,
            ),
            patch("app.identity.current_user_profile", return_value=PROFILE),
            patch(
                "app.portfolio.load_alpaca_settings",
                return_value=_alpaca_settings(market_data=False, paper=True),
            ),
        ]
        for active_patch in patches:
            active_patch.start()
            self.addCleanup(active_patch.stop)

    def tearDown(self) -> None:
        settings.auth_mode = self.original_auth_mode

    def test_paper_orders_use_the_accounts_validated_route(self) -> None:
        with (
            patch(
                "app.supabase_fallback_policies.resolve_broker_credential_source",
                return_value=_resolution(
                    "user_supplied", MATERIAL.broker_credential_id
                ),
            ) as resolve,
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
                return_value=MATERIAL,
            ) as material,
        ):
            gateway = resolve_account_paper_orders_gateway(
                ACCOUNT_ID,
                CONNECTED_ACCOUNT_ID,
            )

        self.assertIsInstance(gateway, AlpacaPaperTradingGateway)
        self.assertEqual(gateway.credentials.api_key, "PK-USER")
        self.assertEqual(gateway.credentials.api_secret, "user-secret")
        request = resolve.call_args.args[2]
        self.assertEqual(request.connected_broker_account_id, CONNECTED_ACCOUNT_ID)
        self.assertEqual(request.environment, "paper")
        self.assertEqual(
            material.call_args.kwargs["broker_credential_id"],
            MATERIAL.broker_credential_id,
        )

    def test_paper_orders_use_platform_keys_only_when_fallback_is_selected(
        self,
    ) -> None:
        platform_gateway = object()
        with (
            patch(
                "app.supabase_fallback_policies.resolve_broker_credential_source",
                return_value=_resolution("env_paper_fallback"),
            ),
            patch(
                "app.account_alpaca_gateways.default_alpaca_paper_orders_gateway",
                return_value=platform_gateway,
            ),
        ):
            gateway = resolve_account_paper_orders_gateway(ACCOUNT_ID)

        self.assertIs(gateway, platform_gateway)

    def test_paper_orders_require_a_route_when_no_source_is_available(self) -> None:
        with patch(
            "app.supabase_fallback_policies.resolve_broker_credential_source",
            return_value=_resolution("none"),
        ):
            with self.assertRaises(HTTPException) as raised:
                resolve_account_paper_orders_gateway(ACCOUNT_ID)

        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail["code"], "ALPACA_PAPER_ROUTE_REQUIRED")
        self.assertEqual(
            raised.exception.detail["reason_codes"],
            ["FALLBACK_NOT_ALLOWED"],
        )

    def test_account_gateway_resolves_on_first_provider_call(self) -> None:
        provider_gateway = SimpleNamespace(fetch_order=lambda *_args, **_kw: "order")
        with patch(
            "app.account_alpaca_gateways.resolve_account_paper_orders_gateway",
            return_value=provider_gateway,
        ) as resolve:
            gateway = AccountPaperOrdersGateway(ACCOUNT_ID, CONNECTED_ACCOUNT_ID)
            resolve.assert_not_called()

            self.assertEqual(gateway.fetch_order("client-order-1"), "order")
            self.assertEqual(gateway.fetch_order("client-order-2"), "order")

        resolve.assert_called_once_with(ACCOUNT_ID, CONNECTED_ACCOUNT_ID)

    def test_backtest_bars_prefer_platform_market_data_keys(self) -> None:
        platform_gateway = object()
        with (
            patch(
                "app.account_alpaca_gateways.load_alpaca_settings",
                return_value=_alpaca_settings(market_data=True, paper=True),
            ),
            patch(
                "app.account_alpaca_gateways.default_alpaca_historical_bars_gateway",
                return_value=platform_gateway,
            ),
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
            ) as material,
        ):
            gateway = resolve_account_historical_bars_gateway(ACCOUNT_ID)

        self.assertIs(gateway, platform_gateway)
        material.assert_not_called()

    def test_backtest_bars_use_the_accounts_paper_route_without_platform_keys(
        self,
    ) -> None:
        with (
            patch(
                "app.account_alpaca_gateways.load_alpaca_settings",
                return_value=_alpaca_settings(market_data=False, paper=True),
            ),
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
                return_value=MATERIAL,
            ),
        ):
            gateway = resolve_account_historical_bars_gateway(ACCOUNT_ID)

        self.assertIsInstance(gateway, AlpacaPaperTradingGateway)
        self.assertEqual(gateway.credentials.api_key, "PK-USER")

    def test_backtest_bars_fall_back_to_platform_paper_keys(self) -> None:
        with (
            patch(
                "app.account_alpaca_gateways.load_alpaca_settings",
                return_value=_alpaca_settings(market_data=False, paper=True),
            ),
            patch(
                "app.supabase_broker_credentials.get_broker_credential_secret_material",
                side_effect=HTTPException(
                    status_code=404,
                    detail="BROKER_CREDENTIAL_NOT_FOUND",
                ),
            ),
        ):
            gateway = resolve_account_historical_bars_gateway(ACCOUNT_ID)

        self.assertIsInstance(gateway, AlpacaPaperTradingGateway)
        self.assertEqual(gateway.credentials.api_key, "PLATFORM-PAPER-KEY")


def _connected_account(
    account_id: str,
    provider: str,
    kind: str,
) -> ConnectedAccountResponse:
    return ConnectedAccountResponse(
        id=account_id,
        platform_account_id=ACCOUNT_ID,
        provider=provider,
        nickname=account_id,
        kind=kind,
        equity=0,
        cash=0,
        buying_power=0,
        freshness="fresh",
        reconciliation_status="reconciled",
        sync_status="synced",
        request_metadata=[],
    )


class PaperTradingConnectedAccountTests(unittest.TestCase):
    def test_paper_flows_skip_read_only_brokers(self) -> None:
        accounts = [
            _connected_account("schwab-1", "Charles Schwab", "live_read_only"),
            _connected_account("alpaca-1", "Alpaca", "paper"),
        ]
        with patch(
            "app.portfolio.list_connected_account_summaries",
            return_value=accounts,
        ):
            self.assertEqual(
                paper_trading_connected_account_id(ACCOUNT_ID),
                "alpaca-1",
            )
            self.assertEqual(
                paper_trading_connected_account_id(ACCOUNT_ID, "schwab-1"),
                "schwab-1",
            )

    def test_no_alpaca_paper_account_leaves_the_choice_open(self) -> None:
        with patch(
            "app.portfolio.list_connected_account_summaries",
            return_value=[
                _connected_account("schwab-1", "Charles Schwab", "live_read_only")
            ],
        ):
            self.assertIsNone(paper_trading_connected_account_id(ACCOUNT_ID))


if __name__ == "__main__":
    unittest.main()
