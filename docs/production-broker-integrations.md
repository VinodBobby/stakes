# Production Broker Integrations

Stakes keeps broker secrets server-side and stores user-supplied credentials in
Supabase Vault through API-owned RPC calls. The browser only receives credential
metadata such as provider, environment, account identifier, status, and last four
characters.

`GET /broker-integrations` is the capability source of truth for the browser.
Provider actions must be shown or hidden from the returned `capabilities` list,
not inferred from provider names or whether credentials have been stored. Today:

- Alpaca advertises credential storage, credential validation, paper portfolio
  sync, paper order preview, paper order submit, and paper trading.
- Schwab advertises credential storage, OAuth account discovery, portfolio sync,
  and market data. Live trading remains disabled at the product layer.
- Robinhood Crypto advertises credential storage, signed credential validation,
  and account discovery. Crypto holdings and crypto execution adapters remain
  disabled until their provider adapters are implemented.

Stored broker credential responses include derived readiness fields so UI and
execution surfaces do not need to interpret raw storage status values:

- `readiness_status` summarizes whether the credential is stored, validated, or
  no longer usable.
- `validation_status` distinguishes validated Alpaca and Robinhood Crypto
  credentials from providers where validation is not implemented yet.
- `sync_status` reports whether that specific route can currently be synced.
- `execution_status` reports whether that specific route can currently be used
  for order execution.

Saved broker routes that advertise credential validation can be validated from
the browser without re-entering secrets. The UI calls
`POST /accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/validate`;
the API resolves stored secret material server-side, records provider request
metadata only, and updates the route to active after a successful provider
check. Schwab remains unsupported for this validation route because OAuth account
discovery and token refresh are separate flows.

## Charles Schwab

Official docs: <https://developer.schwab.com/products/trader-api--individual/details/documentation/Retail%20Trader%20API%20Production>

Required setup details:

1. Create an Individual Trader API app in the Schwab Developer Portal.
2. Enable Accounts and Trading Production.
3. Register the callback URL used for OAuth.
4. Start the OAuth authorization-code flow through the Stakes API so the `state`
   value is signed server-side.
5. Exchange the returned code through the Stakes API. The browser must not
   receive access or refresh tokens in the response.
6. Discover eligible account hashes through the accountNumbers endpoint.
7. Select the account routes to store and explicitly choose one default route.
8. Store the app key, app secret, server-held refresh token, callback URL, and
   selected account hashes.

One Schwab OAuth grant is treated as an authorization for the eligible accounts
returned by the Trader API accountNumbers call. If that grant returns multiple
account hashes, store each tradable hash as its own route under the same platform
user/account. The browser must reject duplicate account hashes and must not
silently choose a default account when multiple hashes are returned. Manual hash
entry is an advanced fallback; the default UI path is OAuth discovery and
selection. Run a separate OAuth flow when the user needs to authorize a different
Schwab login, consent scope, or account set.

Current API endpoints:

- `POST /accounts/{platform_account_id}/connected-accounts/schwab/oauth/start`
  returns a Schwab authorization URL and signed `state`.
- `POST /accounts/{platform_account_id}/connected-accounts/schwab/oauth/discover`
  verifies `state`, exchanges the returned authorization code server-side, calls
  Schwab `accountNumbers`, and returns account hash choices plus masked account
  number metadata. The response includes a short-lived opaque exchange token,
  not Schwab access or refresh tokens.
- `POST /accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect-discovered`
  consumes the opaque exchange token and stores credentials for the selected
  account hashes.
- `POST /accounts/{platform_account_id}/connected-accounts/schwab/oauth/connect`
  remains available for direct server-side connect flows that already know the
  selected account hashes.
- `POST /accounts/{platform_account_id}/broker-credentials/{broker_credential_id}/sync`
  resolves a stored broker credential server-side, refreshes the Schwab access
  token, fetches `/accounts/{hash}?fields=positions`, and returns a normalized
  portfolio snapshot for the selected Schwab account route.

Schwab production access is live-only for this integration. The backend has
adapter primitives for token refresh, market data, account balance/position
normalization, and account-hash-scoped order submit, replace, cancel, and fetch
calls. Stored credential retrieval is wired for read-only portfolio sync through
the provider-neutral broker credential route. Automated strategy routing must
remain disabled until preview mapping, reconciliation, audit persistence,
rotated-token persistence, and live-trading safety gates are wired end to end.

Market data is handled server-side through the Schwab market data API base URL
configured by `SCHWAB_MARKET_DATA_API_URL`. The adapter refreshes an access
token from the stored OAuth app and refresh token, calls price history, and
normalizes bars plus request metadata without storing raw provider payloads.

Schwab order placement is quantity-based and uses the selected account hash. The
adapter builds a single-leg equity market order payload for `/accounts/{hash}/orders`
and normalizes returned order status metadata, but it is not exposed to the UI or
strategy execution flow yet.

## Robinhood stock boundary

Robinhood is not a supported stock provider for the first Stakes trading desk.
The official Robinhood Crypto Trading API is crypto-only. Robinhood also documents
a Trading MCP for a dedicated Agentic account, but that product is not a general,
Stakes-owned stock broker API and does not provide the required paper, complete
order-lifecycle, and reconciliation contract.

See [Robinhood stock API boundary](robinhood-stock-api-boundary.md) for the
capability matrix, evidence, limitations, and re-entry requirements. Do not add
stock credentials, private endpoints, or stock execution capabilities under the
existing Robinhood Crypto integration.

## Robinhood Crypto

Official docs: <https://docs.robinhood.com/crypto/trading/>

Required setup details:

1. Generate an Ed25519 public/private key pair.
2. Create a Robinhood Crypto API credential with the public key.
3. Enable only the Robinhood Crypto API actions needed for the workflow.
4. Store the API key, base64 private key, and crypto account number.
5. Sign authenticated requests with x-api-key, x-signature, and x-timestamp.

Use the Robinhood Crypto Get Accounts endpoint to discover account numbers and
route v2 orders with the selected account_number. Multiple crypto account
numbers can be stored as separate routes for the same platform user when the API
credential can access them.

Architecture support:

- The provider-neutral broker credential tables, default-route handling, and
  service-role secret material RPC already support `provider = robinhood`.
- A Robinhood Crypto route is keyed by the API key plus one selected crypto
  `account_number`, stored as `provider_account_id`; additional crypto account
  numbers can be added as separate credential/account routes for the same user.
- The backend has a Robinhood Crypto signing gateway that creates Ed25519
  signatures for `api_key + timestamp + path + method + body`, sends
  `x-api-key`, `x-signature`, and `x-timestamp`, and records provider request
  metadata without storing raw payloads.
- Robinhood account discovery calls `GET /api/v2/crypto/trading/accounts/`,
  follows paginated `next` links, returns selectable account numbers with
  display-safe last-four labels, and never returns API key or private key
  material.
- Robinhood batch connection stores each selected discovered `account_number` as
  a separate broker credential route with an optional per-account nickname and
  one selected default route.
- Stored Robinhood routes can be validated through the generic broker credential
  validation endpoint; validation reuses the signed account discovery call and
  marks the route active only when the selected `account_number` is returned
  with active provider status.
- Stored Robinhood Crypto credentials should resolve through the generic broker
  credential resolver without any paper fallback.

Compliance and product constraints:

- The Robinhood Crypto Trading API is available to Robinhood Crypto customers in
  the United States only.
- API credentials are action-scoped in Robinhood. Use read-only actions for
  discovery/sync and enable order placement/cancellation only after Stakes has a
  Robinhood Crypto execution adapter with audit events and kill-switch controls.
- Robinhood Crypto v2 order endpoints are account-scoped and require
  `account_number`; fee-tier order behavior depends on Robinhood eligibility.
- Cryptocurrency held through Robinhood Crypto is not FDIC insured or SIPC
  protected.

Robinhood's official automated trading API is for crypto trading only. Do not
model Robinhood equities or options as officially supported automated execution
routes.

## Balance sync

Stored broker credentials can be used for on-demand balance sync through the
broker credential sync route when a provider/environment adapter is registered.
The backend resolves the explicit credential, dispatches by `(provider,
environment)`, and returns only normalized balance metadata to the browser. Raw
secrets remain in Supabase Vault.

The registered Schwab adapter decrypts the Vault-backed app key, app secret, and
refresh token through a service-role RPC, refreshes a Schwab access token, fetches
`/accounts/{hash}?fields=positions`, normalizes cash, equity, buying power, and
equity positions into the shared portfolio snapshot shape, and warns when
non-equity positions cannot fit the current stock/cash portfolio model.
Persisted snapshot writes and scheduled sync jobs are still separate wiring
steps.

Robinhood Crypto balance sync is not enabled yet. The official API exposes crypto
accounts, holdings, orders, trading pairs, and market data, but the current
portfolio snapshot contract only models stock/cash holdings. Enabling Robinhood
sync requires registering a Robinhood Crypto sync adapter after adding a
crypto-aware holding model.
