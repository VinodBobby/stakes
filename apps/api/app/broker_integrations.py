from __future__ import annotations

from app.schemas import (
    BrokerCredentialFieldResponse,
    BrokerIntegrationSetupResponse,
)


def list_broker_integration_setups() -> list[BrokerIntegrationSetupResponse]:
    return [
        BrokerIntegrationSetupResponse(
            provider="alpaca",
            label="Alpaca",
            trading_scope=(
                "Paper US equities through Alpaca Trading API; live credentials "
                "may be stored and validated, but live execution remains disabled."
            ),
            supported_environments=["paper", "live"],
            supported_asset_classes=["us_equity"],
            capabilities=[
                "credential_storage",
                "credential_validation",
                "portfolio_sync",
                "order_preview",
                "order_submit",
                "paper_trading",
            ],
            official_docs_url="https://docs.alpaca.markets/docs/trading-api",
            required_fields=[
                BrokerCredentialFieldResponse(
                    key="apiKey",
                    label="API key",
                    required=True,
                    secret=True,
                    help_text="Used as APCA-API-KEY-ID for account and order requests.",
                ),
                BrokerCredentialFieldResponse(
                    key="apiSecret",
                    label="API secret",
                    required=True,
                    secret=True,
                    help_text=(
                        "Used as APCA-API-SECRET-KEY; stored only in "
                        "Supabase Vault."
                    ),
                ),
            ],
            setup_steps=[
                "Create paper or live API keys in the Alpaca dashboard.",
                "Choose the matching environment before saving credentials.",
                "Validate the account before using it for execution workflows.",
            ],
            limitations=[
                (
                    "Live order submission, status and fills, cancel, and replace "
                    "are not enabled in Stakes."
                ),
                "Paper validation is not approval for a live pilot.",
            ],
        ),
        BrokerIntegrationSetupResponse(
            provider="schwab",
            label="Charles Schwab",
            trading_scope=(
                "Live brokerage trading through Schwab Trader API Individual "
                "after OAuth consent."
            ),
            supported_environments=["live"],
            supported_asset_classes=["us_equity", "option"],
            capabilities=[
                "credential_storage",
                "account_discovery",
                "portfolio_sync",
                "market_data",
            ],
            official_docs_url=(
                "https://developer.schwab.com/products/"
                "trader-api--individual/details/documentation/"
                "Retail%20Trader%20API%20Production"
            ),
            required_fields=[
                BrokerCredentialFieldResponse(
                    key="appKey",
                    label="App key",
                    required=True,
                    secret=True,
                    help_text="Schwab Developer Portal app key / OAuth client id.",
                ),
                BrokerCredentialFieldResponse(
                    key="appSecret",
                    label="App secret",
                    required=True,
                    secret=True,
                    help_text="Schwab Developer Portal secret / OAuth client secret.",
                ),
                BrokerCredentialFieldResponse(
                    key="redirectUri",
                    label="Callback URL",
                    required=True,
                    secret=False,
                    help_text="Must match the callback URL registered for the app.",
                ),
                BrokerCredentialFieldResponse(
                    key="authorizationCode",
                    label="Authorization code",
                    required=True,
                    secret=True,
                    help_text=(
                        "Returned by Schwab OAuth and exchanged server-side."
                    ),
                ),
                BrokerCredentialFieldResponse(
                    key="state",
                    label="Returned state",
                    required=True,
                    secret=False,
                    help_text=(
                        "Returned by Schwab OAuth and verified before account "
                        "discovery."
                    ),
                ),
                BrokerCredentialFieldResponse(
                    key="accountHash",
                    label="Discovered account hash",
                    required=False,
                    secret=False,
                    help_text=(
                        "Encrypted account identifier returned by account discovery; "
                        "manual entry is an advanced fallback only."
                    ),
                ),
            ],
            setup_steps=[
                "Create an Individual Trader API app in the Schwab Developer Portal.",
                "Enable Accounts and Trading Production and register the callback URL.",
                "Complete Schwab OAuth consent for the brokerage account.",
                "Exchange the authorization code for access and refresh tokens.",
                "Call the accountNumbers endpoint and save the selected account hash.",
                (
                    "If multiple eligible account hashes are returned, save each "
                    "tradable hash as a separate account route."
                ),
            ],
            limitations=[
                "Schwab does not provide a paper trading environment through this API.",
                (
                    "Automated trading should remain blocked until OAuth refresh "
                    "and order routing are implemented server-side."
                ),
            ],
        ),
        BrokerIntegrationSetupResponse(
            provider="robinhood",
            label="Robinhood Crypto",
            trading_scope=(
                "Live crypto trading through the official Robinhood Crypto "
                "Trading API."
            ),
            supported_environments=["live"],
            supported_asset_classes=["crypto"],
            capabilities=[
                "credential_storage",
                "credential_validation",
                "account_discovery",
            ],
            official_docs_url="https://docs.robinhood.com/crypto/trading/",
            required_fields=[
                BrokerCredentialFieldResponse(
                    key="apiKey",
                    label="API key",
                    required=True,
                    secret=True,
                    help_text=(
                        "Sent as x-api-key for authenticated crypto API "
                        "requests."
                    ),
                ),
                BrokerCredentialFieldResponse(
                    key="base64PrivateKey",
                    label="Base64 private key",
                    required=True,
                    secret=True,
                    help_text=(
                        "Used to sign x-signature; stored only in Supabase "
                        "Vault."
                    ),
                ),
                BrokerCredentialFieldResponse(
                    key="accountNumber",
                    label="Crypto account number",
                    required=True,
                    secret=False,
                    help_text=(
                        "Required for v2 account-scoped holdings and order "
                        "endpoints."
                    ),
                ),
            ],
            setup_steps=[
                "Generate a public/private Ed25519 key pair.",
                "Create a Robinhood Crypto API credential with the public key.",
                (
                    "Enable only the Robinhood Crypto API actions needed for "
                    "the workflow."
                ),
                "Store the API key, base64 private key, and crypto account number.",
                (
                    "Use the Get Accounts endpoint to confirm each crypto account "
                    "number you want to route through."
                ),
                "Use signed requests with x-api-key, x-signature, and x-timestamp.",
            ],
            limitations=[
                (
                    "The Robinhood Crypto Trading API is available to Robinhood "
                    "Crypto customers in the United States only."
                ),
                "The official Robinhood API supports crypto trading only.",
                (
                    "Equity and option automation are not supported by "
                    "Robinhood's official API."
                ),
                (
                    "Robinhood Crypto order placement and cancellation must remain "
                    "disabled in Stakes until a server-side crypto execution adapter, "
                    "audit trail, and kill-switch controls are implemented."
                ),
                (
                    "Cryptocurrency held through Robinhood Crypto is not FDIC "
                    "insured or SIPC protected."
                ),
            ],
        ),
    ]
