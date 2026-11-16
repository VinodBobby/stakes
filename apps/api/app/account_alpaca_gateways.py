from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaHistoricalBarsGateway,
    StaticAlpacaPaperOrdersGateway,
    default_alpaca_historical_bars_gateway,
    default_alpaca_paper_orders_gateway,
    is_static_alpaca_data_enabled,
    load_alpaca_settings,
)
from app.config import settings
from app.demo import is_demo_mode_enabled


class AccountPaperOrdersGateway:
    """Alpaca paper orders gateway bound to a platform account's broker route.

    Orders must reach the same Alpaca paper account that portfolio sync and
    reconciliation read, so the account's validated user-supplied credential is
    used. The platform's env paper credentials are used only when the account's
    fallback policy selects them. Resolution is deferred to the first provider
    call so idempotent replays never touch the credential store.
    """

    def __init__(
        self,
        platform_account_id: str,
        connected_financial_account_id: str | None = None,
    ) -> None:
        self.platform_account_id = platform_account_id
        self.connected_financial_account_id = connected_financial_account_id
        self._gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None
        self._gateway = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.resolve(), name)

    def resolve(self) -> StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway:
        if self._gateway is None:
            self._gateway = resolve_account_paper_orders_gateway(
                self.platform_account_id,
                self.connected_financial_account_id,
            )
        return self._gateway


def resolve_account_paper_orders_gateway(
    platform_account_id: str,
    connected_financial_account_id: str | None = None,
) -> StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway:
    if is_demo_mode_enabled() or settings.auth_mode != "supabase":
        return default_alpaca_paper_orders_gateway()

    from app.identity import current_user_profile
    from app.portfolio import build_alpaca_portfolio_gateway
    from app.schemas import BrokerCredentialResolutionRequest
    from app.supabase_broker_credentials import (
        get_broker_credential_secret_material,
    )
    from app.supabase_fallback_policies import resolve_broker_credential_source

    profile = current_user_profile()
    resolution = resolve_broker_credential_source(
        profile,
        platform_account_id,
        BrokerCredentialResolutionRequest(
            provider="alpaca",
            environment="paper",
            connected_broker_account_id=connected_financial_account_id,
        ),
    )
    if (
        resolution.credential_source == "user_supplied"
        and resolution.broker_credential_id is not None
    ):
        material = get_broker_credential_secret_material(
            profile,
            platform_account_id,
            broker_credential_id=resolution.broker_credential_id,
        )
        return build_alpaca_portfolio_gateway(material)
    if resolution.credential_source == "env_paper_fallback":
        return default_alpaca_paper_orders_gateway()
    raise HTTPException(
        status_code=409,
        detail={
            "code": "ALPACA_PAPER_ROUTE_REQUIRED",
            "category": "validation",
            "message": (
                "No validated Alpaca paper route is available for this account. "
                "Add and validate an Alpaca paper route before placing paper "
                "orders."
            ),
            "reason_codes": resolution.reason_codes,
        },
    )


def resolve_account_historical_bars_gateway(
    platform_account_id: str,
) -> StaticAlpacaHistoricalBarsGateway | AlpacaPaperTradingGateway:
    """Historical bars for backtests and charts.

    Platform market-data keys are preferred. Without them, the account's Alpaca
    paper route is used: Alpaca paper keys are accepted by the market data API,
    so backtests keep working for accounts that brought their own keys.
    """

    if is_static_alpaca_data_enabled():
        return default_alpaca_historical_bars_gateway()
    alpaca_settings = load_alpaca_settings()
    if alpaca_settings.market_data.is_configured():
        return default_alpaca_historical_bars_gateway()

    if settings.auth_mode == "supabase":
        from app.identity import current_user_profile
        from app.portfolio import build_alpaca_portfolio_gateway
        from app.supabase_broker_credentials import (
            get_broker_credential_secret_material,
        )

        try:
            material = get_broker_credential_secret_material(
                current_user_profile(),
                platform_account_id,
                provider="alpaca",
                environment="paper",
            )
        except HTTPException as error:
            if error.status_code != 404:
                raise
        else:
            return build_alpaca_portfolio_gateway(material)

    paper_credentials = alpaca_settings.credentials_for("paper")
    if paper_credentials.is_configured():
        return AlpacaPaperTradingGateway(paper_credentials)
    return default_alpaca_historical_bars_gateway()
