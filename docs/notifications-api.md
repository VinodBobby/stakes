# Notifications API

The FastAPI application publishes the current API contract at `/docs` and
`/openapi.json`. This guide gives the notification endpoints, their access
rules, and the request shapes that callers need most often.

Use the API base URL for the environment. Locally, it is
`http://localhost:8000`.

## Authentication and headers

Public subscription lifecycle routes need no bearer token. All other routes
need this header:

```http
Authorization: Bearer <Supabase access token or service key>
```

Web and API clients should also send the supported contract version:

```http
X-Stakes-Contract-Version: 1
```

The response includes `X-Stakes-Contract-Version` and `X-Request-Id`. A
service key starts with `stk_svc_`. It works only on the notification and list
routes granted by its scopes.

## Public subscription lifecycle

These routes are public. Tokens in a confirmation, unsubscribe, or preferences
URL are signed and short-lived. Do not log or store them outside their intended
browser flow.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/subscriptions/subscribe` | Start a double-opt-in signup. |
| `POST` | `/subscriptions/confirm?token=…` | Confirm a pending subscription. |
| `GET` | `/subscriptions/unsubscribe/preview?token=…` | Read an unsubscribe link without changing state. |
| `POST` | `/subscriptions/unsubscribe?token=…` | Unsubscribe and receive an undo token. |
| `POST` | `/subscriptions/resubscribe?token=…` | Undo a recent unsubscribe. |
| `GET` | `/subscriptions/preferences?token=…` | Read a recipient's preferences. |
| `POST` | `/subscriptions/preferences?token=…` | Save recipient preferences. |
| `POST` | `/subscriptions/unsubscribe/reason?token=…` | Store an optional unsubscribe reason. |

Start a public signup with the `public_id` shown for a list with public signup
enabled. `turnstile_token` comes from the Cloudflare Turnstile browser widget.
The accepted response does not reveal whether the address or list exists.

```http
POST /subscriptions/subscribe
Content-Type: application/json

{
  "public_id": "weekly-notes-7d3f",
  "email": "reader@example.com",
  "first_name": "Maya",
  "country_code": "CA",
  "region_code": "CA-ON",
  "consent_text_version": "2026-10",
  "turnstile_token": "0.abc..."
}
```

```json
{ "status": "check_your_inbox" }
```

Use a JSON body to save preference changes. `unsubscribe_all` applies to the
entire account for that recipient.

```json
{
  "changes": [
    { "list_id": "list-123", "subscribed": true },
    { "list_id": "list-456", "subscribed": false }
  ],
  "unsubscribe_all": false
}
```

For email-client one-click unsubscribe, send a form body of
`List-Unsubscribe=One-Click` to the unsubscribe endpoint. The API records its
source as `one_click`.

## Signed-in user settings

Users can manage their account choices without administrator access.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/me/subscriptions?platform_account_id={account_id}` | List the current user's subscription settings. |
| `PUT` | `/me/subscriptions?platform_account_id={account_id}` | Apply one or more subscription changes. |

The update payload has the same `changes` shape as the public preferences
payload. The user must be a member of `platform_account_id`.

## Lists, contacts, and imports

These account routes require an administrator role. A service key may use the
matching `lists:*` or `contacts:*` scope.

| Method | Endpoint | Access |
| --- | --- | --- |
| `GET`, `POST` | `/accounts/{account_id}/lists` | `lists:read`, `lists:write` |
| `GET`, `PATCH` | `/accounts/{account_id}/lists/{list_id}` | `lists:read`, `lists:write` |
| `PUT`, `DELETE` | `/accounts/{account_id}/lists/{list_id}/subscriptions` | `lists:write` |
| `POST` | `/accounts/{account_id}/lists/{list_id}/imports` | `lists:import` |
| `GET` | `/accounts/{account_id}/lists/{list_id}/imports/{import_id}` | `lists:import` |
| `GET` | `/accounts/{account_id}/lists/{list_id}/imports/{import_id}/rows` | `lists:import` |
| `GET` | `/accounts/{account_id}/contacts?email={email}` | `contacts:read` |
| `GET` | `/accounts/{account_id}/contacts/{contact_id}` | `contacts:read` |
| `GET` | `/accounts/{account_id}/contacts/{contact_id}/export` | administrator |
| `DELETE` | `/accounts/{account_id}/contacts/{contact_id}` | administrator |

Create a custom list with a stable key. Public signup can only be enabled for
origins that the list owns.

```json
{
  "key": "weekly-notes",
  "name": "Weekly notes",
  "description": "A weekly market note.",
  "category": "marketing",
  "public_signup": true,
  "signup_allowed_origins": ["https://stakes.vinod.one"]
}
```

Add contacts in batches of up to 1,000. The consent record is required and its
timestamp must include a timezone.

```json
{
  "require_confirmation": true,
  "items": [
    {
      "email": "reader@example.com",
      "first_name": "Maya",
      "country_code": "CA",
      "region_code": "CA-ON",
      "attributes": { "source": "event" },
      "consent": {
        "source": "event_signup",
        "captured_at": "2026-10-18T18:00:00Z",
        "lawful_basis": "consent",
        "consent_type": "express",
        "text_version": "2026-10"
      }
    }
  ]
}
```

CSV imports use `multipart/form-data` with these fields: `file`,
`consent_basis`, `consent_description`, `require_confirmation` (defaults to
`true`), and `mode` (`subscribe` or `unsubscribe`). Query import rows with
`result=invalid` to download or display rejected rows.

## Broadcasts

| Method | Endpoint | Required scope |
| --- | --- | --- |
| `POST` | `/accounts/{account_id}/notifications/preview` | `notifications:preview` |
| `POST` | `/accounts/{account_id}/notifications/send` | `notifications:send` and `notifications:broadcast` |
| `GET` | `/accounts/{account_id}/notifications/broadcasts` | `notifications:read` |
| `GET` | `/accounts/{account_id}/notifications/broadcasts/{broadcast_id}` | `notifications:read` |
| `POST` | `/accounts/{account_id}/notifications/broadcasts/{broadcast_id}/cancel` | `notifications:cancel` |

Only the subscribed-list audience is currently supported. Sending requires a
unique `idempotency_key`; retrying it returns the original broadcast instead of
creating a second delivery.

Each broadcast response includes `total_recipients`, `sent_count`,
`complaint_count`, and `complaint_rate`. Review the complaint rate before
continuing a campaign. Administrators can pause a custom list with
`PATCH /accounts/{account_id}/lists/{list_id}` and `{ "status": "paused" }`;
pending deliveries for a paused list are skipped.

```json
{
  "idempotency_key": "weekly-notes-2026-10-18",
  "list_key": "weekly-notes",
  "notification_type": "newsletter.weekly_notes",
  "channels": ["email"],
  "audience": { "type": "subscribers" },
  "content": {
    "mode": "html",
    "subject": "This week's notes",
    "preheader": "A short market update.",
    "html": "<p>Hello {{first_name}},</p>",
    "text": "Hello {{first_name}},"
  }
}
```

Preview accepts the same `list_key` and `content` fields without `audience` or
`idempotency_key`. It renders and sanitizes content but has no delivery side
effects.

## SES provider feedback

`POST /notifications/webhooks/ses` is public only for Amazon SNS. Set
`NOTIFICATIONS_SES_SNS_TOPIC_ARN` to the exact configured topic ARN. The API
checks the SNS signature and topic before it confirms a subscription or uses a
bounce or complaint. Do not send application traffic to this endpoint.

## Service principals

Only account administrators can create or manage service principals.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/accounts/{account_id}/service-principals` | Create a key and return its token once. |
| `GET` | `/accounts/{account_id}/service-principals` | List keys and status. |
| `POST` | `/accounts/{account_id}/service-principals/{id}/rotate` | Rotate a key and return the new token once. |
| `POST` | `/accounts/{account_id}/service-principals/{id}/pause` | Pause delivery access. |
| `POST` | `/accounts/{account_id}/service-principals/{id}/revoke` | Permanently revoke a key. |

Keep scopes narrow. Valid scopes include `notifications:send`,
`notifications:broadcast`, `notifications:preview`, `notifications:read`,
`notifications:cancel`, `lists:read`, `lists:write`, `lists:import`,
`contacts:read`, and `contacts:write`.

```json
{
  "name": "weekly-notes-bot",
  "scopes": ["notifications:send", "notifications:broadcast"],
  "allowed_audience_types": ["subscribers"],
  "allow_raw_html": false,
  "rate_limit_per_minute": 30,
  "daily_recipient_quota": 5000,
  "per_recipient_hourly_cap": 2
}
```

The complete field constraints and response schemas are maintained by Swagger.
Use it as the source of truth when a field in this guide changes.
