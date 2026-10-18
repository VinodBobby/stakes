# Notification system plan (email MVP, SMS/chat-ready)

Status: proposed. Owner: TBD. Target: email MVP with list subscriptions,
subscribe (opt-in) and unsubscribe workflows for both Stakes users and external
contacts, ~1,000 emails/day, near-zero added cost and server load.

## 1. Decision summary

| Decision | Choice |
| --- | --- |
| Recipient model | Every recipient is a **contact**, scoped to a platform account. A contact may be linked to a Stakes user (`user_id`) or be an external subscriber from an imported list, signup form, or API. |
| Subscription model | Account-owned **lists**. Every non-security email is sent on behalf of exactly one list, and the recipient must be subscribed to it. System lists (one per notification category) are default-on for Stakes users; custom lists are opt-in only. |
| Subscribe flows | Hosted/embeddable signup form with double opt-in, CSV import with consent attestation (reconfirmation on by default), bot/API batch upsert, admin add, and logged-in user self-service. |
| Unsubscribe flows | Clicking the unsubscribe link unsubscribes immediately (no confirm button) and shows an Undo option. Mail-client one-click (RFC 8058) hits the same endpoint. Each unsubscribe is recorded in an append-only event ledger and processed synchronously. Plus token-authenticated preference center, "unsubscribe from all" per account, global suppression for bounces/complaints, GDPR erase. Unsubscribed contacts can only come back through their own explicit opt-in. |
| EU / Canada tracking | Jurisdiction (EU/EEA/UK, Canada, US, other), GDPR lawful basis, CASL express/implied consent with expiry, and consent proof (IP, user agent, consent text version) are recorded for tracking only. Stored in separate tables (`contact_compliance`, `subscription_events` proof columns) so they can be purged without touching sending. Enforcement is off by default behind a flag. |
| Where sending runs | Existing worker `notifications` queue class (already defined, no handler yet). No new container for MVP. |
| Transport | Redis Streams (existing envelope, retry, dead-letter, idempotency). Jobs: `notification`, `notification_fanout`, `contact_import`. |
| Source of truth | App Postgres: contacts, lists, subscriptions, imports, broadcasts, notifications, deliveries, suppressions. Supabase is read only to link and sync Stakes users. |
| Email provider | Amazon SES through its SMTP interface, using stdlib `smtplib`. No new worker dependency. Any SMTP provider is a config swap. |
| Send API | `POST /accounts/{platform_account_id}/notifications/send` returns `202` with a `broadcast_id`. Audience: list subscribers, one user, one email/contact, or a list of contact ids. Fan-out runs in the worker. |
| Bot callers | Same endpoints. Account-bound, scoped service keys (`stk_svc_...`) with list/audience/template allowlists, rate limit, daily quota, per-recipient cap, pause/revoke. Denied on all other routes by default. |
| Rich content | Three content modes: registered `template`, caller-supplied `html` (sanitized with `nh3`), and channel-neutral `message` (Markdown, rendered per channel). Shared responsive layout; `multipart/alternative` with auto-derived text part. |
| Shared code | New Python package `packages/notifications/stakes_notifications` copied into API and worker images, same pattern as `stakes_execution_policy`. |
| Multi-channel | `channel` column everywhere; `ChannelSender` protocol with `email` in MVP, `sms`/`chat` later without schema rewrite. |

## 2. Why not a cold-start container

The request asked for a container that only starts when there is work. Measured
against the current setup, that costs more than it saves:

- The worker already runs a `notifications` consumer pool (`WORKER_PROFILE=lightweight`
  in production includes it) that blocks on Redis between messages. Adding
  handlers adds roughly zero idle CPU and a few MB of RAM.
- 1,000 emails/day is about 0.7/minute. One SMTP send is 200-500 ms of network
  wait. Total daily send time is under 10 minutes of a single blocked thread.
  The existing default `WORKER_NOTIFICATIONS_RATE_PER_MINUTE=60` already covers 86,400/day.
- A cold-start container needs a trigger. The two options on a single Docker host are:
  1. Give the API the Docker socket so it can `docker run` on demand. Rejected:
     the API is internet-facing; socket access equals root on the host.
  2. A host timer (`systemd` timer or cron) that runs `docker compose run --rm`
     every N minutes to drain the queue and exit. Each start pays Python
     interpreter + import + DB/Redis connect (~1-2 s CPU, ~60 MB). At a 1-minute
     interval that is 1,440 starts/day, which is more CPU than an idle blocked
     thread, and it adds up to N minutes of latency to every email.
- Serverless (Cloudflare Workers, Supabase Edge Functions, Vercel cron) rejected:
  the app Postgres sits on an `internal: true` Docker network. Reaching it would
  require exposing the DB or adding an authenticated relay endpoint, which splits
  the queue/idempotency model across two runtimes.

Fallback options, in order, if isolation is later required:

- **Option A2 (isolation, no cold start):** second long-running container from the
  same worker image with `WORKER_PROFILE=notifications`, limits `cpus: 0.25`,
  `memory: 128M`. Remove `notifications` from the main worker's profile.
- **Option B (true scale-to-zero):** `notifier` service under a Compose profile,
  command `python -m app.main --drain-and-exit --profile notifications`, invoked by a
  host `systemd` timer every 5 minutes. Requires a drain mode in
  `RedisQueueConsumer` (read with `BLOCK` omitted until the stream and pending
  list are empty, then exit 0). Keep this out of the MVP.

## 3. Blocking infrastructure finding

`infra/docker-compose.production.yml` attaches the worker only to the `backend`
network, which is declared `internal: true`. Docker internal networks have no
outbound internet route. In production the worker therefore cannot reach SES,
Supabase PostgREST, or Alpaca.

Required change (do this first and verify, because it may also explain any
production failures in existing Supabase kill-switch reads or Alpaca calls):

```yaml
# infra/docker-compose.production.yml
services:
  worker:
    networks:
      - backend
      - egress

networks:
  backend:
    internal: true
  edge:
  egress: {}
```

Do not attach the worker to `edge`; keep Caddy's network limited to Caddy and API.
Verify with `docker compose exec worker python -c "import socket; socket.create_connection(('email-smtp.us-east-1.amazonaws.com', 587), 5)"`.

## 4. Recipients, lists, and subscriptions

### 4.1 Concepts

| Concept | Meaning |
| --- | --- |
| **Contact** | One email address within one platform account. Fields: email, names, free-form `attributes` (for merge variables), optional `user_id` link to a Stakes user, account-level `status`. External subscribers and Stakes users are both contacts. |
| **List** | An account-owned audience with a purpose shown to recipients ("Weekly market notes", "Trade alerts"). `kind = system` or `custom`. |
| **System list** | One per non-security category: `system.trading_activity`, `system.strategy_alerts`, `system.product`. Created automatically per account. Stakes users who are account members are subscribed by default (opt-out). External contacts are never implicitly subscribed. |
| **Custom list** | Created by admins or bots for newsletters, imported lists, campaigns. Opt-in only: a contact receives mail only with an explicit `subscribed` row. |
| **Subscription** | `(list, contact)` row with status `pending` (awaiting double opt-in), `subscribed`, `unsubscribed`, or `cleaned` (removed for bounce/complaint), plus consent evidence. |
| **Suppression** | Address-level block across all accounts and lists for hard bounces, complaints, and SMS STOP. Stored as a hash so it survives contact erasure. |
| **Security notifications** | Not a list. Sent only to contacts linked to Stakes users, only for that user's own account events (login alert, credential change, kill switch). Cannot be unsubscribed. Never sent to external contacts. |

Why contacts are account-scoped: imported lists belong to the tenant that
imported them, and one tenant must never see or mail another tenant's contacts.
A Stakes user who belongs to two accounts has two contacts (one per account);
they unsubscribe per account, and a bounce or complaint suppresses the address
everywhere.

### 4.2 The single sending rule

> No email without a reason the recipient agreed to.

For each delivery, the worker allows the send only if one of these is true:

1. The notification is `security`, the contact is linked to an active Stakes user, and the event is about that user's account.
2. The notification is a subscription confirmation email for a `pending` subscription (transactional, rate-limited, see 4.3).
3. The notification names a list, the contact's account status is `active`, and the **effective subscription** is `subscribed`:
   - Row exists for `(list, contact)`: its status decides.
   - No row, list is a system list, contact is linked to an active member of the account: `subscribed` (default-on).
   - Otherwise: not subscribed.

And in every case: the address is not in `notification_suppressions`.

Everything else (audience type, bot permissions, single vs broadcast) only
decides *who is considered*; this rule decides *who actually gets mail*. It is
enforced in one function, `stakes_notifications.eligibility.check(...)`, used by
the fan-out job (to pre-filter and record skips) and again by the delivery
handler at send time (so an unsubscribe that lands mid-broadcast still wins).

### 4.3 Subscribe flows

All flows end in the same upsert function
`subscribe_contacts(conn, list_id, contacts, consent, require_confirmation)` in
the shared package, so the re-subscription rules below are enforced once.

**Re-subscription rules (apply to every flow):**

| Existing state | Import / bot API / admin add | Signup form or preference center (the person themselves) |
| --- | --- | --- |
| No contact | Create contact; subscription `pending` (confirmation sent) or `subscribed` if confirmation waived | Create; `pending`, send confirmation |
| `subscribed` | No-op, counted `duplicate` | No-op; no email (do not reveal state) |
| `pending` | No-op; does not resend confirmation | Resend confirmation (rate-limited) |
| `unsubscribed` on this list | **Skip, `previously_unsubscribed`** | `pending`, send confirmation (explicit re-opt-in) |
| Contact `unsubscribed_all` | **Skip, `previously_unsubscribed`** | `pending` on this list only; account-level status stays until they confirm, then becomes `active` |
| `cleaned` or address suppressed | **Skip, `suppressed`** | Accept silently, send nothing (bounced or complained addresses are not mailed) |
| Contact `erased` | Only `email_hash` remains; treat as `unsubscribed_all` | As above |

The key property: lists imported from other systems can never resubscribe someone who opted out here.

#### A. Public signup form with double opt-in

- Lists have `public_signup boolean` and a random `public_id` (not the list uuid).
- Hosted page on Vercel: `https://{WEB_HOST}/subscribe/{public_id}`. Admins can also embed a plain HTML form on another site that posts JSON to the API; allowed origins are configured per list (`signup_allowed_origins text[]`) and enforced in a CORS check for this path only.
- `POST /subscriptions/subscribe` (public path), body `{public_id, email, first_name?, country_code?, region_code?, consent_text_version, turnstile_token}`. The form shows an optional country selector; if left blank, country comes from Cloudflare's `CF-IPCountry` request header (free, already present because the API is proxied by Cloudflare) with `jurisdiction_source='ip_geo'`. See section 4.6.
  - Verify Cloudflare Turnstile (free) to block bot signups.
  - Validate and normalize email with `email-validator` (already in API requirements); store `email_normalized = lower(strip(email))`.
  - Apply the rules above. Always return `202 {"status":"check_your_inbox"}` regardless of outcome, so the form cannot be used to test which addresses are on a list.
  - Rate limits in Redis: 10 requests/minute per IP; at most 3 confirmation emails per address per 24 h, which stops someone using the form to flood a third party's inbox.
  - Record consent proof as a `subscribed` row in `subscription_events`: IP, user agent, page URL/origin, `consent_text_version`, hash of the consent wording, timestamp. Confirmation writes a `confirmed` event. Imports and API calls write the same events with their consent fields.
- Confirmation email: system template `subscription_confirm`, sent through the normal pipeline (delivery eligibility rule 2). Contains a signed confirm token `{v, kid, ct: contact_id, l: list_id, iat}` that expires after 7 days.
- `https://{WEB_HOST}/subscribe/confirm?token=...` page shows the list name and a confirm button that calls `POST /subscriptions/confirm?token=...`. GET never confirms (link scanners).
- Confirm sets `status='subscribed'`, `confirmed_at`, and if the contact was `unsubscribed_all`, sets it back to `active`.
- Pending subscriptions older than 7 days are deleted by the daily maintenance task.

#### B. CSV import (lists from other tools)

- `POST /accounts/{platform_account_id}/lists/{list_id}/imports` (account admin, or service scope `lists:import`), `multipart/form-data`:
  - `file`: CSV, UTF-8, max 10 MB / 50,000 rows. Required column `email`; optional `first_name`, `last_name`; optional compliance columns `country`, `region`, `lawful_basis`, `consent_type`, `implied_consent_basis`, `consent_date`, `consent_ip`, `consent_text` (section 4.6); any other columns go into `attributes` (max 20 keys, string values, 256 chars each).
  - `consent_basis` (required): `opted_in_elsewhere`, `existing_customer`, `event_registration`, `other`.
  - `consent_description` (required, free text: where and when these people opted in).
  - `require_confirmation` (default `true`): send a confirmation email and keep rows `pending` until confirmed. Setting `false` requires the admin role (bots cannot waive it unless the key has `allow_skip_confirmation`), and is recorded in the audit event as an attestation.
  - `mode`: `subscribe` (default) or `unsubscribe` (sync opt-outs from the other tool: marks matching contacts `unsubscribed` on this list; unknown emails are recorded as suppressed-for-list by creating the contact with `unsubscribed` status so a later import cannot add them).
- The API streams the file with the stdlib `csv` module, validates headers and each email, and writes rows into `contact_import_rows` in 1,000-row batches using psycopg `COPY`. Invalid rows are stored with `result='invalid'` and a reason. It returns `202 {import_id}` and publishes one `contact_import` job.
- Why not process inline: 50,000 upserts exceed the existing 5 s statement timeout and the request budget.
- Worker `contact_import` handler: processes 1,000 staged rows per transaction, applies `subscribe_contacts`, writes per-row `result` (`subscribed`, `pending`, `duplicate`, `previously_unsubscribed`, `suppressed`, `invalid`), advances a cursor, re-publishes itself on backpressure. Crash-safe for the same reasons as fan-out (cursor + idempotent upserts).
- Confirmation emails for imports are queued as normal deliveries, capped by `NOTIFICATIONS_CONFIRMATION_DAILY_CAP` (default 1,000) per account; the remainder waits for the next day. This keeps a large import within the "thousands per day" budget and protects SES reputation.
- `GET .../imports/{import_id}`: status, counts per result. `GET .../imports/{import_id}/rows?result=invalid`: downloadable rejected rows.
- Deliverability warning shown in the import UI: lists of unknown origin cause bounces and complaints; SES reviews accounts at roughly 5 % bounce or 0.1 % complaint rates, and its acceptable-use policy forbids purchased or rented lists. Reconfirmation is on by default for this reason.

#### C. Bot / API batch upsert

- `PUT /accounts/{platform_account_id}/lists/{list_id}/subscriptions`, body up to 1,000 items:
  `{email, first_name?, last_name?, attributes?, country_code?, region_code?, consent: {source, captured_at, ip?, user_agent?, text_version?, lawful_basis?, consent_type?, implied_consent_basis?}}` plus top-level `require_confirmation` (default `true`).
- Synchronous (1,000 upserts fit within timeouts with `executemany`). Returns per-item results using the same result vocabulary as imports.
- `DELETE /accounts/{platform_account_id}/lists/{list_id}/subscriptions` with `{emails: [...]}` (max 1,000): marks `unsubscribed`, `source='api'`.
- Service scopes: `lists:read`, `lists:write`, `lists:import`, `contacts:read`, `contacts:write`.

#### D. Admin console

- Lists CRUD (`/accounts/{id}/lists`), contacts search by email, per-contact view of subscriptions and delivery history, manual add (same rules, confirmation default on), manual unsubscribe, erase.

#### E. Stakes users (logged in)

- System lists: implicit default-on; nothing to do at signup.
- `GET /me/subscriptions?platform_account_id=...`: system lists (with effective state) plus the account's `public_signup` custom lists.
- `PUT /me/subscriptions`: `[{list_id, subscribed}]`. Subscribing to a custom list from here needs no confirmation email because the session already proves address ownership (consent source `user_settings`).
- Users' contacts are created lazily: on first send to them, on first preference change, or during system-list fan-out. Email and display name are refreshed from Supabase at those moments, so a changed login email is picked up.

### 4.4 Unsubscribe and preference center

Unsubscribe token (stateless, no lookup to verify, no email address inside):

```text
base64url(json{"v":1,"kid":"k1","ct":"<contact_id>","l":"<list_id>","d":"<delivery_id>","ch":"email","iat":<unix>}) + "." + base64url(HMAC-SHA256(secret[kid], payload))
```

- No expiry (CAN-SPAM requires at least 30 days of validity; non-expiring is simpler). Rotation via `kid`; `NOTIFICATIONS_UNSUBSCRIBE_SECRETS` holds `k1:<secret>,k2:<secret>`; sign with the first, verify with any.
- Because every non-security email names a list, every token names the exact list the email came from.
- `d` (delivery id) attributes the unsubscribe to the exact email and broadcast, giving per-broadcast unsubscribe rates.

Headers on every list email:

```text
List-Unsubscribe: <https://{API_HOSTNAME}/subscriptions/unsubscribe?token=...>
List-Unsubscribe-Post: List-Unsubscribe=One-Click
List-Id: <list-key.account-slug.notify.example.com>
```

Footer links: "Unsubscribe from {list name}" -> `https://{WEB_HOST}/unsubscribe?token=...`
and "Manage email preferences" -> `https://{WEB_HOST}/preferences?token=...`.

#### Click-to-unsubscribe flow

The person clicks the link once and is unsubscribed. No confirm button.

```mermaid
sequenceDiagram
  participant U as Recipient
  participant M as Mail client
  participant W as Vercel /unsubscribe page
  participant A as API /subscriptions/unsubscribe
  participant DB as Postgres
  alt Footer link click
    U->>W: GET /unsubscribe?token=...
    W->>A: POST (fetch on page load, source=link_click)
  else Mail client "Unsubscribe" button (Gmail, Yahoo, Apple)
    M->>A: POST List-Unsubscribe=One-Click (source=one_click)
  end
  A->>A: verify token signature
  A->>DB: one transaction: event row + subscription unsubscribed
  A-->>W: 200 {list_name, undo_token}
  W-->>U: "You're unsubscribed from {list}" + Undo + Manage preferences
```

Why the click goes through a page that POSTs on load instead of the API acting on
a plain `GET`: corporate mail security scanners (Microsoft Defender Safe Links,
Mimecast, Proofpoint, Barracuda) fetch every link in incoming mail with `GET`
to check it. If `GET` unsubscribed, those scanners would silently unsubscribe
whole companies. Most scanners do not run page JavaScript, so a page that sends
the `POST` when it loads unsubscribes real people on the first click and ignores
scanners. For the scanners that do run JavaScript, the Undo link and a
`suspected_automated` flag (below) cover the gap.

Page behavior (`apps/web/app/unsubscribe/page.tsx`):

- On load, immediately `POST` to the API with the token. Show a spinner for the ~100 ms it takes, then the result.
- Success: "You've been unsubscribed from **{list name}**." Buttons: **Undo** (resubscribe in one click, valid 30 days) and **Manage all email preferences**. Optional one-question reason picker (too frequent / not relevant / never signed up / other) that `POST`s to `/subscriptions/unsubscribe/reason`. The reason is optional and never required to unsubscribe.
- Already unsubscribed: same success screen (idempotent).
- Invalid or tampered token: "This link is invalid" plus a link to a page where the person can enter their email to receive a fresh preferences link (rate-limited, same anti-enumeration response as the signup form).
- `<noscript>`: a single "Unsubscribe" button that submits a form `POST` to the API, for browsers with JavaScript disabled.

#### Unsubscribe workflow (server side)

`POST /subscriptions/unsubscribe?token=` runs synchronously in one small
transaction (a few row writes, well under 50 ms), so the person sees the final
state immediately and no queue is involved:

1. Verify the HMAC and `kid`. Invalid -> `400` with no detail.
2. Insert a `subscription_events` row: `event='unsubscribed'`, `source` (`link_click` or `one_click`), `list_id`, `contact_id`, `delivery_id`, `broadcast_id`, IP, user agent, seconds since the email was sent, and `suspected_automated` (true when the request came within 10 seconds of delivery or from a known scanner user agent or IP range). The flag is for reporting only; the unsubscribe still happens, because wrongly continuing to mail someone is worse than a reversible false unsubscribe.
3. Upsert the `(list, contact)` subscription to `unsubscribed` with `unsubscribed_at`. For system lists this creates the row that overrides default-on.
4. Write an audit event (`subscription.unsubscribed`) through `app/audit_events.py`.
5. Return `{list_name, undo_token}`. `undo_token` is a signed token `{ct, l, exp: now + 30 days}`.

Effects that need no extra step:

- Queued and in-flight deliveries for that list stop: the delivery handler re-checks eligibility right before sending (section 5.2).
- Future fan-outs exclude the contact.
- Imports and bot API calls can never re-add the contact (re-subscription rules, section 4.3).
- No "you have been unsubscribed" email is sent; mailing someone right after they opt out drives complaints.

Undo: `POST /subscriptions/resubscribe?token=<undo_token>` sets the subscription back
to `subscribed`, writes a `resubscribed` event with `source='undo'`, and is only
accepted within the token's 30-day window.

Endpoints (all public; tokens in the query string so they match the exact-match
`PUBLIC_PATHS` set in `apps/api/app/auth.py`):

| Endpoint | Behavior |
| --- | --- |
| `POST /subscriptions/unsubscribe?token=` | Click-to-unsubscribe and mail-client one-click (form body `List-Unsubscribe=One-Click`). Runs the workflow above. Idempotent. Returns `200 {list_name, undo_token}` (the mail-client one-click ignores the body). |
| `POST /subscriptions/resubscribe?token=` | Undo within 30 days. |
| `POST /subscriptions/unsubscribe/reason?token=` | Optional reason after unsubscribing; stored on the event row. |
| `GET /subscriptions/unsubscribe/preview?token=` | `{list_name, list_description, currently_subscribed}` without changing anything; used by the preferences page and support tools. |
| `GET /subscriptions/preferences?token=` | All lists in this account the contact is subscribed to or eligible for (system lists only if user-linked; public custom lists), with state, plus masked email (`j***@example.com`). |
| `POST /subscriptions/preferences?token=` | `{changes: [{list_id, subscribed}], unsubscribe_all?: bool}`. Re-subscribing a list from here is allowed without a confirmation email: the token came from that inbox. `unsubscribe_all` sets the contact `unsubscribed_all`. |

Rules:

- API `GET` endpoints never change state (scanner prefetch, explained above). The single user-visible click still unsubscribes, through the page's automatic `POST`.
- Unsubscribes take effect immediately (CAN-SPAM allows 10 business days; immediate is simpler and safer). The delivery handler re-checks eligibility at send time, so queued mail for that list stops.
- `unsubscribe_all` is per platform account: the sender identity shown in the email is the account. Bounces and complaints are global through suppressions.
- Cloudflare WAF rate-limit rule on `/subscriptions/*` (free plan supports one rule; also covers the subscribe endpoint).
- Security emails carry no unsubscribe header or link; the footer explains they are account security notices.

Erasure (GDPR/CCPA request):

- `DELETE /accounts/{platform_account_id}/contacts/{contact_id}` (admin): clears email, names, attributes; deletes the `contact_compliance` row; nulls IP, user agent, and consent text on that contact's `subscription_events`; sets `status='erased'`; keeps `email_hash` and existing subscriptions as `unsubscribed`, so a future import of the same address is skipped as `previously_unsubscribed`. Deliveries keep only `address_hash`.
- `GET /accounts/{platform_account_id}/contacts/{contact_id}/export` (admin): JSON of the contact, compliance record, subscriptions, events, and delivery history, for GDPR access requests.

### 4.5 Bounce and complaint handling

- MVP: SES account-level suppression list (SES stops sending to bounced/complained addresses automatically). Our SMTP 5xx handling also inserts a local suppression and marks the account's subscriptions for that address `cleaned`.
- Phase 6: SES configuration set -> SNS -> `POST /notifications/webhooks/ses` (public path, verify SNS signature and topic ARN). Permanent bounce or complaint: insert `notification_suppressions`, mark subscriptions `cleaned` in every account holding that address, update the delivery status. Watch the complaint rate per list in the broadcast stats; a list driving complaints should be paused.

### 4.6 EU and Canada consent tracking

Purpose: record enough to answer "where is this person, on what basis are we
emailing them, and what proof do we have" for GDPR (EU/EEA/UK) and CASL
(Canada). **Tracking only in the MVP.** No send is blocked by these fields
unless `NOTIFICATIONS_ENFORCE_JURISDICTION_RULES=true` (default `false`).

#### What is recorded

Per contact, in `contact_compliance` (one row per contact, optional):

| Field | Values | Notes |
| --- | --- | --- |
| `country_code` | ISO 3166-1 alpha-2 (`DE`, `CA`, `US`) | |
| `region_code` | ISO 3166-2 subdivision (`CA-QC`, `US-CA`) | Optional. Quebec has its own law (Law 25); California has CCPA. |
| `jurisdiction` | `eu_eea_uk`, `ca`, `us`, `other`, `unknown` | Derived from `country_code` with a static country map in `stakes_notifications/compliance.py` (EU 27 + Iceland, Liechtenstein, Norway + UK -> `eu_eea_uk`). |
| `jurisdiction_source` | `declared`, `ip_geo`, `import`, `api`, `admin`, `user_profile` | How we know. `declared` (person chose it) beats `ip_geo`. |
| `gdpr_lawful_basis` | `consent`, `legitimate_interest`, `contract`, `unknown` | Meaningful for `eu_eea_uk`; marketing lists normally need `consent`. |
| `casl_consent_type` | `express`, `implied`, `unknown` | Meaningful for `ca`. |
| `casl_implied_basis` | `existing_business_relationship_purchase`, `existing_business_relationship_inquiry`, `conspicuous_publication`, `business_card`, `other` | Only when `implied`. |
| `casl_implied_consent_started_at` | timestamp | Date of the purchase/inquiry that created implied consent. |
| `casl_implied_consent_expires_at` | timestamp | Computed: purchase-based +2 years, inquiry-based +6 months. Upgraded to express when the person confirms a double opt-in. |
| `updated_at` | | |

Per subscription event, in `subscription_events` (append-only ledger, also used by
the unsubscribe workflow): `event` (`subscribed`, `confirmed`, `unsubscribed`,
`resubscribed`, `cleaned`, `erased`), `source`, `occurred_at`, and proof columns
`ip`, `user_agent`, `consent_text_version`, `consent_text_sha256` (hash of the
exact wording shown), `page_url`, `import_id`, `consent_basis`,
`consent_description`. Together these prove when and how each person opted in or
out. CASL expects consent proof to be kept, and GDPR Article 7 expects the
controller to be able to demonstrate consent.

Sender identification required by CASL (name, postal address, working
unsubscribe) is already in every list email's footer (section 7.3).

#### Where the values come from

| Flow | Country | Consent classification |
| --- | --- | --- |
| Signup form | Optional selector (`declared`), else `CF-IPCountry` header (`ip_geo`) | `gdpr_lawful_basis='consent'`, `casl_consent_type='express'` once double opt-in is confirmed; proof from the form request |
| CSV import | `country` / `region` columns (`import`) | `lawful_basis`, `consent_type`, `implied_consent_basis`, `consent_date`, `consent_ip`, `consent_text` columns; missing values stay `unknown`. Import confirmation upgrades to express/consent on confirm |
| Bot / API | `country_code`, `region_code` (`api`) | `consent.lawful_basis`, `consent.consent_type`, `consent.implied_consent_basis` |
| Admin | Edited on contact detail (`admin`) | Editable; every change writes an audit event |
| Stakes users | Not collected unless the profile later gains a country (`user_profile`) | System lists for users rely on the service relationship (`contract`) |

Validation: missing compliance values are stored as `unknown`. Malformed values
(unknown country code, invalid enum) reject the request with `422` for API
calls, and reject the row with an `invalid` reason for imports, so bad data is
visible instead of silently stored.

#### Reporting

- `GET /accounts/{platform_account_id}/compliance/summary`: counts per list by `jurisdiction` x `gdpr_lawful_basis` / `casl_consent_type`, contacts with `unknown` jurisdiction, CASL implied consents expiring in the next 30 days.
- Contact detail and export (section 4.4) include the compliance row and event ledger.
- Broadcast stats include recipient counts per jurisdiction.

#### Enforcement (off by default)

When `NOTIFICATIONS_ENFORCE_JURISDICTION_RULES=true`, `eligibility.check` adds,
for custom lists only (never security or system lists for users):

- `ca` with `casl_consent_type='implied'` and `casl_implied_consent_expires_at < now()` -> `skipped_consent_expired`.
- `ca` with `casl_consent_type='unknown'` -> `skipped_consent_unknown`.
- `eu_eea_uk` with `gdpr_lawful_basis='unknown'` on a list with `category='marketing'` -> `skipped_consent_unknown`.

The daily maintenance task can also email Canadian implied-consent contacts a
reconfirmation request 30 days before expiry (Phase 7, optional).

#### Purging the tracking data

The fields are isolated so they can be removed without touching sending:

- **Everything:** `infra/scripts/purge-compliance-tracking.sh` (requires `PURGE_CONFIRM=PURGE`, takes a Postgres backup first using the existing backup script) runs `truncate contact_compliance` and `update subscription_events set ip = null, user_agent = null, page_url = null, consent_text_version = null, consent_text_sha256 = null, consent_description = null`. Event rows themselves (subscribed/unsubscribed history) are kept because the unsubscribe guarantees depend on subscription state, not on these columns.
- **Rolling:** `NOTIFICATIONS_CONSENT_PROOF_RETENTION_DAYS` (default unset = keep). When set, the daily maintenance task nulls proof columns on events older than that.
- **Per person:** contact erase (section 4.4).
- **Drop the feature:** a follow-up migration drops `contact_compliance` and the proof columns; nothing in sending reads them while enforcement is off.

## 5. Sending

### 5.1 Architecture

```mermaid
flowchart LR
  Admin["Admin / bot"] -->|"POST .../notifications/send"| SendAPI["API send endpoint<br/>validate, sanitize, 202"]
  Admin -->|"imports, list API"| ListAPI["API lists/imports"]
  Public["Signup form / preference center"] -->|"public /subscriptions/*"| SubAPI["API subscriptions"]
  SendAPI --> PG[("Postgres<br/>contacts, lists, subscriptions<br/>broadcasts, notifications, deliveries")]
  ListAPI --> PG
  SubAPI --> PG
  SendAPI -->|"XADD"| R[("Redis streams<br/>notification, notification_fanout, contact_import")]
  ListAPI -->|"XADD contact_import"| R
  Producers["System producers<br/>(API/worker handlers)"] -->|"enqueue_notification() in domain txn"| PG
  Producers --> R
  Relay["Outbox relay<br/>(existing worker loop)"] --> R
  PG --> Relay
  R --> W["Worker notifications pool<br/>fan-out, import, delivery"]
  W -->|"eligibility, cursor, results"| PG
  W -->|"system-list members (paged RPC)"| SB["Supabase"]
  W -->|"SMTP 587 STARTTLS"| SES["Amazon SES"]
  SES --> Inbox["Inbox"]
  Inbox -->|"one-click POST"| SubAPI
  Inbox -->|"links"| Web["Vercel pages<br/>/unsubscribe /preferences /subscribe"]
  Web --> SubAPI
```

### 5.2 Delivery flow

1. Producer calls `enqueue_notification(conn, ...)` inside its existing DB
   transaction. It inserts one `notifications` row and one
   `notification_deliveries` row per channel. Duplicate
   `(platform_account_id, dedupe_key)` is a no-op returning the existing row.
2. After commit, producer publishes one job per delivery to
   `stakes:stream:notification` and sets `notification_deliveries.published_at`.
   Publishing failure is logged, not raised.
3. Outbox relay: next to the automation scheduler in `apps/worker/app/main.py`,
   `NotificationOutboxRelay.republish_unpublished(limit=200)` selects deliveries
   with `published_at is null and created_at < now() - interval '30 seconds'`,
   publishes, marks published. Guarded by a Redis `SET NX EX` lease
   (`stakes:notifications:relay:lease`); respects `WORKER_QUEUE_BACKPRESSURE_LIMIT`.
   The same loop runs the daily maintenance task (pending-subscription expiry, retention).
4. Worker `handle_notification(envelope)`:
   1. Load delivery, notification, contact by id; assert `platform_account_id`
      matches envelope context (`WorkerAccountContext.require_platform_account`).
   2. Terminal status (`sent`, `skipped_*`, `failed_permanent`): return stored
      result (idempotency fence). Parent broadcast `cancelled` or sending service
      principal paused/revoked: mark `skipped_cancelled`.
   3. `eligibility.check(...)` (section 4.2). Failures map to `skipped_unsubscribed`,
      `skipped_suppressed`, `skipped_no_recipient` (contact erased, user inactive).
   4. Service-originated: per-recipient hourly cap (section 5.4); over cap ->
      `skipped_rate_limited`.
   5. Conditional update `status='sending', attempts=attempts+1` where status in
      (`pending`, `failed_retryable`) or stale `sending` older than 10 minutes.
      Zero rows updated: another worker owns it; return.
   6. Render (section 7.3), build message with list headers, send to `contact.email`.
   7. Success: `sent`, `provider_message_id`, `sent_at`. SMTP 4xx/timeout:
      `failed_retryable` and raise retryable (existing consumer retry path).
      SMTP 5xx: `failed_permanent`, insert suppression `hard_bounce`, mark that
      address's subscriptions `cleaned`, raise non-retryable.

Delivery guarantee: at least once. A crash between SMTP `250 OK` and the DB
update can send one duplicate. SES SMTP has no idempotency key; accepted for MVP.

The delivery handler reads the address from `contacts.email`. It does not call
Supabase; user-linked contacts are refreshed at contact upsert time (section 4.3 E).

### 5.3 Send endpoint and audiences

The endpoint only validates, persists, and enqueues. It never loops over
recipients or talks to SMTP.

`POST /accounts/{platform_account_id}/notifications/send`, guarded by
`require_principal(roles={Role.ADMIN}, scopes={"notifications:send"})` (section 5.4).

```json
{
  "idempotency_key": "weekly-notes-2026-10-17",
  "list_key": "weekly-market-notes",
  "notification_type": "newsletter.weekly_notes",
  "channels": ["email"],
  "audience": { "type": "subscribers" },
  "content": {
    "mode": "html",
    "subject": "Weekly market notes, {{first_name}}",
    "preheader": "Three setups worth watching",
    "html": "<h1>Hi {{first_name}}</h1><p>...</p>",
    "text": null
  }
}
```

- `list_key` is required for every non-security send; the category comes from the list. For security sends, omit `list_key` and set `"category": "security"`.
- System producers that notify users about their own activity use the system list for the category (`system.trading_activity`, etc.).

`audience` variants:

| `type` | Fields | Who is considered |
| --- | --- | --- |
| `subscribers` | none | Every contact effectively subscribed to `list_key`. For system lists this includes default-on account members. This is "send to all subscribed users". |
| `user` | `user_id` (Supabase auth user id) | The contact linked to that user in this account (created if missing, after a membership check). |
| `email` | `email` | The contact with that normalized email in this account. External or user-linked. |
| `contact` | `contact_id` | That contact. |
| `contacts` | `contact_ids` (1-500) | Those contacts. |
| `destination` | `destination_id` | An account-owned Slack channel, webhook, or shared mailbox (section 5.4). |

For every audience type, the eligibility rule (section 4.2) still applies per
recipient. Targeting one person does not bypass their unsubscribe.

`content` variants:

| `mode` | Fields |
| --- | --- |
| `template` | `template_key`, `data` (validated against the template's declared variables) |
| `html` | `subject`, `html`, optional `preheader`, optional `text` (auto-derived when null) |
| `message` | `title`, `body_markdown`, optional `url`, `url_label`, `fields`; optional per-channel `overrides` (section 5.4) |

Validation at the API before anything is stored:

- `list_key` exists in this account and is `active`; `security` sends require `user` audience and are rejected for `subscribers`, `email`, `contact(s)` that are not user-linked.
- Merge variables must be in the allowlist (section 7.3); contact `attributes` keys are allowed as `{{attr.<key>}}`; unknown variables return `422`.
- `html` is sanitized and the rendered size with layout must be under 100 KB.
- `user` / `email` / `contact`: not found in this account returns `404` with one generic body.
- Same `(platform_account_id, idempotency_key)` returns the original `broadcast_id` with `200`.

Response: `202 { "broadcast_id": "...", "status": "queued", "audience_type": "subscribers" }`.

Supporting endpoints:

- `GET /accounts/{platform_account_id}/notifications/broadcasts/{id}`: status and counts by delivery status.
- `GET /accounts/{platform_account_id}/notifications/broadcasts?limit=&cursor=`: history.
- `POST /accounts/{platform_account_id}/notifications/broadcasts/{id}/cancel`.
- `POST /accounts/{platform_account_id}/notifications/preview`: same body minus `audience`; returns `{subject, html, text}` rendered for the caller. No side effects.
- "Send test to me": `audience: {"type": "user", "user_id": "<self>"}`; tests bypass list eligibility only when the target is the caller (`notification_type` suffixed `.test`).

#### Execution paths

Single recipient (`user`, `email`, `contact`, `destination`): one transaction
inserts the broadcast (status `dispatched`), the notification, and deliveries;
publish after commit.

Multiple recipients (`subscribers`, `contacts`):

1. Insert broadcast `queued` with sanitized content, audience, `list_id`.
2. Publish one `notification_fanout` job `{broadcast_id}`.
3. Fan-out handler:
   1. Exit if broadcast `cancelled` or `dispatched`.
   2. Next page of up to 500 candidates after `fanout_cursor`:
      - Custom list: `select c.* from list_subscriptions s join contacts c ... where s.list_id = %s and s.status = 'subscribed' and c.status = 'active' and c.id > %s order by c.id limit 500`.
      - System list: two phases stored in the cursor. Phase `members`: Supabase RPC `list_notification_audience(p_platform_account_id, p_after, p_limit)` returns active members `(supabase_user_id, email, display_name)`; upsert user-linked contacts. Phase `contacts`: external or extra contacts with an explicit `subscribed` row on the system list.
      - `contacts`: the id list, sorted, sliced after the cursor, filtered to this account.
   3. One transaction: run `eligibility.check` in bulk (one query each for subscriptions and suppressions of the page); insert notifications + deliveries with `dedupe_key = "{broadcast_id}:{contact_id}"` and `on conflict do nothing`; record ineligible candidates as `skipped_*` deliveries so counts explain themselves; advance cursor; bump `total_recipients`.
   4. Publish delivery jobs; on backpressure re-publish the fan-out job and return.
   5. Fewer than 500 candidates in the final phase: status `dispatched`.

Throughput: at `WORKER_NOTIFICATIONS_RATE_PER_MINUTE=60` a 1,000-recipient
broadcast drains in ~17 minutes; set `300` with `WORKER_NOTIFICATIONS_CONCURRENCY=2`
for ~4 minutes, staying under the SES send rate (14/s default in production, 1/s in sandbox).

### 5.4 Bot and service callers

Bots (internal agents, CI jobs, n8n/Zapier flows, trading bots) call the same
endpoints as humans, with explicit limits.

Why not existing credentials: Supabase user tokens expire hourly and represent
a person; the Supabase service-role key bypasses RLS on the identity store and
must never leave the server; OAuth2 client-credentials is the long-term answer
for third parties but too heavy for the MVP.

#### Service keys

Token `stk_svc_<key_id>_<secret>`: `key_id` 12 chars base32 (lookup id),
`secret` 32 random bytes base64url, shown once. Store `sha256(secret)` (a
256-bit random secret does not need bcrypt); compare with `hmac.compare_digest`.

```sql
create table service_principals (
  id uuid primary key default gen_random_uuid(),
  key_id text not null unique,
  secret_hash bytea not null,
  previous_secret_hash bytea,
  previous_secret_expires_at timestamptz,
  platform_account_id text not null,        -- one key, one account
  name text not null,
  scopes text[] not null,
  allowed_list_ids uuid[],                  -- null = any list in the account; empty = none
  allow_security boolean not null default false,
  allowed_audience_types text[] not null default '{user,email,contact,contacts}',
  allowed_template_keys text[],
  allow_raw_html boolean not null default false,
  allow_skip_confirmation boolean not null default false,
  allowed_destination_ids uuid[],
  rate_limit_per_minute int not null default 60,
  daily_recipient_quota int not null default 1000,
  per_recipient_hourly_cap int not null default 5,
  status text not null default 'active' check (status in ('active','paused','revoked')),
  expires_at timestamptz,                   -- default now() + 90 days
  created_by_user_id text not null,
  last_used_at timestamptz,
  created_at timestamptz not null default now(),
  revoked_at timestamptz
);
```

Scopes:

| Scope | Allows |
| --- | --- |
| `notifications:send` | send to `user`, `email`, `contact`, `contacts`, `destination` |
| `notifications:broadcast` | send to `subscribers` |
| `notifications:preview`, `notifications:read`, `notifications:cancel` | preview; read/cancel broadcasts this key created |
| `lists:read`, `lists:write` | list metadata; batch subscribe/unsubscribe |
| `lists:import` | CSV imports |
| `contacts:read`, `contacts:write` | contact lookup/update (no erase; erase is admin-only) |

#### Auth integration

1. `require_authenticated_request` (`apps/api/app/auth.py`) runs on every route. Branch on the token prefix: `stk_svc_` -> `verify_service_key(token)`; everything else keeps the Supabase path.
2. Extend `AuthContext` with `principal_type: Literal["user","service"] = "user"`, `service_principal_id`, `scopes`. For service keys `user_id = f"service:{id}"`, `email = ""`, `role = "service"`. Worker envelopes carry `requested_by_user_id = "service:<id>"`, which passes existing validation and keeps audit attribution.
3. **Deny by default:** service principals have no Supabase profile. Keep an allowlist of route path templates next to `PUBLIC_PATHS`; any other route returns `403 SERVICE_PRINCIPAL_NOT_ALLOWED`. Existing routes stay human-only without edits.
4. Cache key lookups 60 s in process; revocation applies within 60 s. Update `last_used_at` at most once per minute.

New `require_principal(*, roles, scopes)` in `apps/api/app/rbac.py`: users need
the account role (same as `require_account_role`); services need the scopes, a
matching `platform_account_id` (mismatch returns `404`), `active`, not expired.
`notifications:broadcast` is added when `audience.type == "subscribers"`.

#### Policy checks for service callers

| Check | Failure |
| --- | --- |
| `list_id` in `allowed_list_ids` (when set); `security` requires `allow_security` | `403 LIST_NOT_ALLOWED` |
| `audience.type` in `allowed_audience_types` | `403 AUDIENCE_NOT_ALLOWED` |
| `html` mode requires `allow_raw_html` | `403 RAW_HTML_NOT_ALLOWED` |
| `template_key` in `allowed_template_keys` (when set) | `403 TEMPLATE_NOT_ALLOWED` |
| `require_confirmation=false` requires `allow_skip_confirmation` | `403 CONFIRMATION_REQUIRED` |
| `destination_id` in `allowed_destination_ids` | `403 DESTINATION_NOT_ALLOWED` |
| `idempotency_key` present (required for bots) | `422` |
| Redis `INCR stakes:svc:rl:{key_id}:{minute}` | `429` + `Retry-After` |
| Redis `INCRBY stakes:svc:quota:{key_id}:{yyyymmdd} <recipients>` | `429 DAILY_QUOTA_EXCEEDED` |

`subscribers` quota is reserved per fan-out page; on exhaustion the broadcast
becomes `failed` (`quota_exhausted`) with partial counts. Per-recipient hourly
cap: count `sent` deliveries for `(service_principal_id, contact_id)` in the last
hour (indexed); over cap -> `skipped_rate_limited`. Pausing a key stops new
sends and skips its pending deliveries.

#### Channel-neutral `message` content

```json
{
  "content": {
    "mode": "message",
    "title": "AAPL trade call cleared validation",
    "body_markdown": "Entry **187.20**, stop 182.90, target 196.00.\nRisk/reward 2.1.",
    "url": "https://stakes.vinod.one/trade-calls/abc",
    "url_label": "Review trade call",
    "fields": [{ "label": "Ticker", "value": "AAPL" }, { "label": "R/R", "value": "2.1" }]
  },
  "overrides": {
    "email": { "mode": "html", "subject": "...", "html": "..." },
    "sms": { "text": "AAPL cleared validation. Review: https://..." },
    "chat": { "text": "..." }
  }
}
```

Rendered once at the API into `notification_broadcasts.channel_content`, so
the worker never parses Markdown:

- email: `markdown-it-py` (CommonMark, `html=False`) -> `nh3` -> base layout; `fields` as a two-column table, `url` as a button; subject defaults to `title`.
- chat: Slack Block Kit (chat phase). sms: `title` + `url`, 160 chars, unless overridden.

#### Destinations

`audience.type = "destination"` posts to an account-owned row in
`notification_destinations` (Slack incoming webhook, generic webhook, shared
mailbox). Admin-managed, can be disabled; no per-user subscription. Email to a
shared mailbox still carries an unsubscribe header that disables the destination.

#### Optional later: signed inbound hooks

`POST /hooks/notifications/{hook_id}` for no-code tools that cannot set headers:
bound to a service principal, list, audience, and template; body is template
`data`; authenticated with `X-Stakes-Signature: t=<unix>,v1=<HMAC-SHA256(secret, t + "." + body)>`
and a 5-minute replay window.

#### Key management

`POST/GET /accounts/{platform_account_id}/service-principals`, `POST .../{id}/rotate`
(24 h overlap via `previous_secret_hash`), `.../pause`, `.../revoke`. Audit events
for every key action and every service send. Python client
`stakes_notifications/client.py` (httpx, retries on `429`/`5xx` honoring
`Retry-After`, auto idempotency key).

```bash
curl -X POST "https://$API_HOSTNAME/accounts/$ACCOUNT_ID/notifications/send" \
  -H "Authorization: Bearer $STAKES_BOT_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "idempotency_key": "trade-call-abc-ready",
    "list_key": "system.strategy_alerts",
    "notification_type": "bot.trade_call_ready",
    "channels": ["email"],
    "audience": { "type": "subscribers" },
    "content": {
      "mode": "message",
      "title": "AAPL trade call cleared validation",
      "body_markdown": "Entry **187.20**, stop 182.90, target 196.00.",
      "url": "https://stakes.vinod.one/trade-calls/abc",
      "url_label": "Review trade call"
    }
  }'
```

## 6. Data model (Alembic, `apps/api/migrations`)

One migration, e.g. `2026101xxxxx_add_notifications.py`, plus a follow-up for
`service_principals` in Phase 3b. `text` + `check` constraints for enums, matching
existing migrations.

```sql
create table contacts (
  id uuid primary key default gen_random_uuid(),
  platform_account_id text not null,
  email text,                               -- null after erase
  email_normalized text,                    -- lower(trim(email)); null after erase
  email_hash text not null,                 -- sha256(email_normalized); kept after erase
  first_name text,
  last_name text,
  attributes jsonb not null default '{}'::jsonb,
  user_id text,                             -- Supabase auth user id when linked
  status text not null default 'active' check (status in ('active','unsubscribed_all','erased')),
  source text not null check (source in ('user_sync','signup_form','import','api','admin')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (platform_account_id, email_hash)
);
create unique index contacts_account_user_idx on contacts (platform_account_id, user_id) where user_id is not null;

create table subscription_lists (
  id uuid primary key default gen_random_uuid(),
  platform_account_id text not null,
  key text not null,                        -- 'system.trading_activity', 'weekly-market-notes'
  name text not null,
  description text,
  kind text not null check (kind in ('system','custom')),
  category text not null check (category in ('trading_activity','strategy_alerts','product','marketing')),
  public_signup boolean not null default false,
  public_id text unique,                    -- random, used by signup form
  signup_allowed_origins text[] not null default '{}',
  status text not null default 'active' check (status in ('active','archived')),
  created_at timestamptz not null default now(),
  unique (platform_account_id, key)
);

create table list_subscriptions (
  list_id uuid not null references subscription_lists(id) on delete cascade,
  contact_id uuid not null references contacts(id) on delete cascade,
  platform_account_id text not null,
  status text not null check (status in ('pending','subscribed','unsubscribed','cleaned')),
  last_source text not null check (last_source in (
    'signup_form','import','api','admin','user_settings','preference_center','link_click','one_click','undo','provider')),
  subscribed_at timestamptz,
  confirmed_at timestamptz,
  unsubscribed_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (list_id, contact_id)
);
create index list_subscriptions_active_idx on list_subscriptions (list_id, contact_id) where status = 'subscribed';

-- Append-only history and consent proof. Proof columns are purgeable (section 4.6).
create table subscription_events (
  id bigint generated always as identity primary key,
  platform_account_id text not null,
  contact_id uuid not null references contacts(id) on delete cascade,
  list_id uuid references subscription_lists(id) on delete cascade,  -- null for account-level events (unsubscribe_all, erased)
  event text not null check (event in ('subscribed','confirmed','unsubscribed','unsubscribed_all','resubscribed','cleaned','erased')),
  source text not null,                     -- same vocabulary as list_subscriptions.last_source, plus 'bounce','complaint'
  delivery_id uuid,
  broadcast_id uuid,
  seconds_since_send int,
  suspected_automated boolean not null default false,
  reason text,                              -- optional unsubscribe reason
  -- proof columns (purgeable)
  ip inet,
  user_agent text,
  page_url text,
  consent_text_version text,
  consent_text_sha256 text,
  consent_basis text,
  consent_description text,
  import_id uuid,
  occurred_at timestamptz not null default now()
);
create index subscription_events_contact_idx on subscription_events (contact_id, occurred_at desc);
create index subscription_events_broadcast_idx on subscription_events (broadcast_id, event) where broadcast_id is not null;

-- Jurisdiction and consent classification. Tracking only; whole table is purgeable (section 4.6).
create table contact_compliance (
  contact_id uuid primary key references contacts(id) on delete cascade,
  platform_account_id text not null,
  country_code char(2),
  region_code text,
  jurisdiction text not null default 'unknown' check (jurisdiction in ('eu_eea_uk','ca','us','other','unknown')),
  jurisdiction_source text check (jurisdiction_source in ('declared','ip_geo','import','api','admin','user_profile')),
  gdpr_lawful_basis text not null default 'unknown' check (gdpr_lawful_basis in ('consent','legitimate_interest','contract','unknown')),
  casl_consent_type text not null default 'unknown' check (casl_consent_type in ('express','implied','unknown')),
  casl_implied_basis text check (casl_implied_basis in (
    'existing_business_relationship_purchase','existing_business_relationship_inquiry',
    'conspicuous_publication','business_card','other')),
  casl_implied_consent_started_at timestamptz,
  casl_implied_consent_expires_at timestamptz,
  updated_at timestamptz not null default now()
);
create index contact_compliance_jurisdiction_idx on contact_compliance (platform_account_id, jurisdiction);
create index contact_compliance_casl_expiry_idx on contact_compliance (casl_implied_consent_expires_at)
  where casl_consent_type = 'implied';

create table contact_imports (
  id uuid primary key default gen_random_uuid(),
  platform_account_id text not null,
  list_id uuid not null references subscription_lists(id),
  mode text not null check (mode in ('subscribe','unsubscribe')),
  file_name text not null,
  consent_basis text not null,
  consent_description text not null,
  require_confirmation boolean not null,
  status text not null default 'queued' check (status in ('queued','processing','completed','failed','cancelled')),
  cursor bigint not null default 0,
  counts jsonb not null default '{}'::jsonb,
  requested_by_user_id text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table contact_import_rows (
  import_id uuid not null references contact_imports(id) on delete cascade,
  row_number bigint not null,
  email text,
  first_name text,
  last_name text,
  attributes jsonb not null default '{}'::jsonb,
  result text,                              -- null until processed
  reason text,
  primary key (import_id, row_number)
);

create table notification_broadcasts (
  id uuid primary key default gen_random_uuid(),
  platform_account_id text not null,
  requested_by_user_id text not null,
  service_principal_id uuid,
  idempotency_key text not null,
  list_id uuid references subscription_lists(id),  -- null only for security
  category text not null,
  notification_type text not null,
  channels text[] not null,
  audience jsonb not null,
  content_mode text not null check (content_mode in ('template','html','message')),
  template_key text,
  template_data jsonb,
  subject text,
  preheader text,
  html_body text,                           -- sanitized, pre-layout, size-capped
  text_body text,
  channel_content jsonb,
  status text not null default 'queued' check (status in ('queued','fanning_out','dispatched','cancelled','failed')),
  fanout_cursor text,
  total_recipients int not null default 0,
  correlation_id text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (platform_account_id, idempotency_key)
);

create table notifications (
  id uuid primary key default gen_random_uuid(),
  broadcast_id uuid references notification_broadcasts(id) on delete cascade,
  service_principal_id uuid,
  platform_account_id text not null,
  contact_id uuid references contacts(id) on delete set null,
  destination_id uuid,
  list_id uuid references subscription_lists(id),  -- null only for security and confirmation emails
  category text not null check (category in ('security','trading_activity','strategy_alerts','product','marketing','subscription')),
  notification_type text not null,
  template_key text,
  template_version int not null default 1,
  data jsonb not null default '{}'::jsonb,
  dedupe_key text not null,
  correlation_id text,
  created_at timestamptz not null default now(),
  unique (platform_account_id, dedupe_key)
);
create index notifications_contact_created_idx on notifications (contact_id, created_at desc);
create index notifications_broadcast_idx on notifications (broadcast_id) where broadcast_id is not null;
create index notifications_service_contact_idx
  on notifications (service_principal_id, contact_id, created_at desc)
  where service_principal_id is not null;

create table notification_deliveries (
  id uuid primary key default gen_random_uuid(),
  notification_id uuid not null references notifications(id) on delete cascade,
  platform_account_id text not null,
  channel text not null check (channel in ('email','sms','chat')),
  status text not null default 'pending' check (status in (
    'pending','sending','sent','failed_retryable','failed_permanent',
    'skipped_unsubscribed','skipped_suppressed','skipped_no_recipient',
    'skipped_cancelled','skipped_rate_limited','skipped_consent_expired','skipped_consent_unknown')),
  address_hash text,
  provider text,
  provider_message_id text,
  attempts int not null default 0,
  last_error_code text,
  published_at timestamptz,
  sent_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (notification_id, channel)
);
create index notification_deliveries_unpublished_idx
  on notification_deliveries (created_at) where published_at is null;

create table notification_suppressions (
  channel text not null,
  address_hash text not null,
  reason text not null check (reason in ('hard_bounce','complaint','manual','sms_stop')),
  provider text,
  created_at timestamptz not null default now(),
  primary key (channel, address_hash)
);
```

Notes:

- `notification_preferences` from the earlier draft is gone: a user turning off "strategy alerts" is an `unsubscribed` row on `system.strategy_alerts`. One mechanism serves users and external contacts.
- System lists are created per account by the migration (backfill for existing accounts) and lazily by `ensure_system_lists(conn, platform_account_id)` for new accounts.
- `list_subscriptions` holds current state only; `subscription_events` holds the history and proof. The earlier `consent_evidence` jsonb column is replaced by the ledger.
- `contacts.email` is personal data. Grant the app role access as usual, but never log it, never put it in Redis payloads, and mask it in bot-facing responses unless the key has `contacts:read`.
- Broadcast content is stored once per broadcast; per-recipient rows hold only merge data.
- Grant `select, insert, update, delete` on these tables to the app role following `infra/postgres/provision-production.sh`.
- Retention (daily maintenance task): delete `notifications` older than 180 days (cascade to deliveries), `contact_import_rows` older than 30 days, `pending` subscriptions older than 7 days. Contacts, lists, subscriptions, and suppressions are kept.

## 7. Code layout

```text
packages/notifications/stakes_notifications/
  categories.py        # categories, system list keys, defaults
  tokens.py            # unsubscribe and confirm tokens (sign/verify/rotate)
  eligibility.py       # the single sending rule (section 4.2), single and bulk forms
  subscriptions.py     # subscribe_contacts / unsubscribe_contacts with re-subscription rules; ensure_system_lists
  contacts.py          # normalize/hash email, upsert contact, link user, erase, export
  compliance.py        # country -> jurisdiction map, CASL expiry computation, enum validation, enforcement checks
  events.py            # record_subscription_event (single writer for the ledger)
  enqueue.py           # enqueue_notification; delivery, fan-out, import envelopes
  render.py            # merge variables, base_layout, html_to_text, size check
  client.py            # bot client

apps/worker/app/notifications/
  handler.py           # delivery
  fanout.py            # broadcast fan-out
  imports.py           # contact_import job
  relay.py             # outbox relay + daily maintenance
  audience.py          # SupabaseAudienceSource (system-list members RPC)
  senders/ base.py smtp_email.py console.py memory.py
  templates/           # system templates incl. subscription_confirm

apps/api/app/notifications.py          # send/preview/broadcasts, sanitize, render
apps/api/app/subscriptions.py          # lists, contacts, imports, public subscribe/confirm/unsubscribe/preferences
apps/api/app/service_principals.py     # keys, cache, policy checks, rate limit/quota
apps/api/app/routes/notifications.py
apps/api/app/routes/subscriptions.py
apps/api/app/routes/service_principals.py
supabase/migrations/<ts>_notification_audience_rpc.sql  # list_notification_audience (service_role only)
infra/scripts/purge-compliance-tracking.sh             # section 4.6
apps/web/app/subscribe/[publicId]/page.tsx
apps/web/app/subscribe/confirm/page.tsx
apps/web/app/unsubscribe/page.tsx
apps/web/app/preferences/page.tsx
apps/web/... admin: lists, contacts, imports, composer, bots & API keys
packages/contracts/src/index.ts
```

Dockerfiles: `COPY packages/notifications/stakes_notifications ./stakes_notifications`
in `apps/api/Dockerfile` and `apps/worker/Dockerfile`. Add the package to the
`Makefile` `PYTHONPATH` and `lint-python`, and to the CI `changes` filter.
API requirements gain `nh3` and `markdown-it-py`; the worker gains nothing.

### 7.1 Worker job contracts

`notification` currently requires `{notification_type, recipient_user_id, message}`
and has no handler, so no valid in-flight messages exist. Payloads carry IDs
only, so Redis and its RDB backups never hold email content or addresses:

```python
JobName = Literal[..., "contact_import", "notification", "notification_fanout", ...]
JOB_QUEUE_CLASSES.update({
    "notification": WorkerQueueClass.NOTIFICATIONS,
    "notification_fanout": WorkerQueueClass.NOTIFICATIONS,
    "contact_import": WorkerQueueClass.NOTIFICATIONS,
})
JOB_PAYLOAD_FIELDS.update({
    "notification": frozenset({"delivery_id", "notification_id", "channel", "notification_type"}),
    "notification_fanout": frozenset({"broadcast_id"}),
    "contact_import": frozenset({"import_id"}),
})
JOB_PAYLOAD_REQUIRED_FIELDS.update({
    "notification": frozenset({"delivery_id", "notification_id", "channel"}),
    "notification_fanout": frozenset({"broadcast_id"}),
    "contact_import": frozenset({"import_id"}),
})
```

Add the id fields to `JOB_PAYLOAD_STRING_FIELDS`. Mirror in `WorkerJobNameSchema`
and `WorkerJobPayloadSchemas` (`packages/contracts/src/index.ts`), update
`packages/contracts/index.test.mjs` and `apps/worker/tests/test_jobs.py`
(queue-name lists enumerate every stream). Request keys:
`{account}:{delivery_id}:notification`, `{account}:{broadcast_id}:notification_fanout`,
`{account}:{import_id}:contact_import`. Register all three in
`default_job_handlers` (`apps/worker/app/consumer.py`). When
`NOTIFICATIONS_EMAIL_ENABLED=false`, the email sender raises `JobDisabledError`;
deliveries stay `pending` and the relay skips republishing. Imports still run.

API contracts: send/preview/broadcast schemas, list/contact/subscription/import
schemas, public subscribe/confirm/unsubscribe/preferences schemas, and matching
Pydantic models in `apps/api/app/schemas.py`.

### 7.2 SMTP sender

- `smtplib.SMTP(host, 587, timeout=10)`, `starttls(context=ssl.create_default_context())`, `login`; one connection per worker thread, reconnect on `SMTPServerDisconnected`.
- Capture the SES message id from the `DATA` reply by calling `mail()`, `rcpt()`, `data()` directly.
- Headers: `Message-ID`, `Date`, `From`, `Reply-To`, `To`, `List-Unsubscribe`, `List-Unsubscribe-Post`, `List-Id`, `X-Stakes-Delivery-Id`.
- Errors: 4xx, timeout, disconnect -> retryable; 5xx -> permanent + suppression; `SMTPAuthenticationError` -> retryable + `logger.error` (config problem, never suppress the recipient).

### 7.3 Rich HTML rendering

Every email is `multipart/alternative`: `text/plain` first, `text/html` second.
Pipeline in `render.py`, shared by API preview and worker send:

1. **Body source:** template module output, sanitized broadcast `html_body`, or pre-rendered `channel_content.email`.
2. **Merge variables:** regex `\{\{\s*([a-z_.]+)\s*\}\}`. Allowlist: `first_name`, `last_name`, `display_name`, `account_name`, `list_name`, `unsubscribe_url`, `preferences_url`, `app_url`, `attr.<key>` (contact attributes), plus template-declared keys. HTML-escaped in HTML, raw in text/subject. Missing values render as empty strings; `first_name` falls back to "there". Substitution only, no logic.
3. **Layout:** table-based, 600 px, inline styles, hidden preheader, logo from HTTPS URL, `color-scheme` meta. Footer: "You're receiving this because you subscribed to {list_name}", unsubscribe link, preferences link, postal address (`NOTIFICATIONS_POSTAL_ADDRESS`, required by CAN-SPAM). Security emails: security-notice footer, no unsubscribe link. Confirmation emails: "If you didn't request this, ignore this email."
4. **Plain text:** caller `text`, else derived from HTML with a stdlib `HTMLParser` subclass (links as `text (url)`, block elements as line breaks).
5. **Size:** reject over 100 KB at the API (Gmail clips at ~102 KB and hides the footer).

Sanitizing caller HTML with `nh3` at the API on write:

- Tags: `a, b, blockquote, br, div, em, h1, h2, h3, h4, hr, i, img, li, ol, p, span, strong, table, tbody, td, th, thead, tr, u, ul`.
- Attributes: `a[href, title]`, `img[src, alt, width, height]`, `td/th[colspan, rowspan, align, valign, width]`, `table[width, align, cellpadding, cellspacing, border]`, `style` everywhere, filtered by `filter_style_properties` to `color, background-color, font-family, font-size, font-weight, font-style, line-height, text-align, text-decoration, padding*, margin*, border*, width, max-width, height, display`.
- Schemes `https`, `mailto` only; `link_rel="noopener noreferrer"`. Scripts, style blocks, iframes, forms, `on*` handlers removed.
- Return the sanitized HTML in the response so the caller sees exactly what will send.

Images: absolute HTTPS URLs only; no attachments or CID images in MVP. Composer
preview renders in `<iframe sandbox="" srcdoc={html}>`.

## 8. Configuration (Doppler + `stakes_runtime`)

Add to `packages/runtime-config/stakes_runtime/config.py`, `docs/secrets.md`,
`.env.example` (non-secret defaults only), and both compose files.

| Variable | Used by | Default | Notes |
| --- | --- | --- | --- |
| `NOTIFICATIONS_EMAIL_ENABLED` | worker | `false` | Kill switch for sending. |
| `NOTIFICATIONS_EMAIL_PROVIDER` | worker | `console` | `smtp` or `console`; startup validation fails if `smtp` settings are missing while enabled. |
| `NOTIFICATIONS_SMTP_HOST` / `_PORT` / `_USERNAME` / `_PASSWORD` | worker | `587` port | Username/password are secrets. |
| `NOTIFICATIONS_EMAIL_FROM` / `_REPLY_TO` | worker | | `Stakes <notes@notify.example.com>` |
| `NOTIFICATIONS_SES_SNS_TOPIC_ARN` | api | | Exact SNS topic ARN accepted by the signed SES feedback webhook. |
| `NOTIFICATIONS_UNSUBSCRIBE_SECRETS` | api, worker | | Secret. `kid:secret[,kid:secret]`; also signs confirm tokens. |
| `NOTIFICATIONS_PUBLIC_API_BASE_URL` | worker | | For one-click header. |
| `NOTIFICATIONS_WEB_BASE_URL` | api, worker | | Vercel origin for pages. |
| `NOTIFICATIONS_POSTAL_ADDRESS` | api, worker | | Required in production. |
| `NOTIFICATIONS_LOGO_URL` | api, worker | | |
| `NOTIFICATIONS_RELAY_INTERVAL_SECONDS` | worker | `30` | |
| `NOTIFICATIONS_FANOUT_PAGE_SIZE` | worker | `500` | |
| `NOTIFICATIONS_MAX_HTML_BYTES` | api | `100000` | |
| `NOTIFICATIONS_CONFIRMATION_DAILY_CAP` | worker | `1000` | Per account, confirmation emails/day. |
| `NOTIFICATIONS_IMPORT_MAX_ROWS` / `_MAX_BYTES` | api | `50000` / `10485760` | |
| `TURNSTILE_SECRET_KEY` | api | | Secret. Public site key goes to web as `NEXT_PUBLIC_TURNSTILE_SITE_KEY`. |
| `NOTIFICATIONS_ENFORCE_JURISDICTION_RULES` | worker | `false` | Section 4.6. Tracking only while `false`. |
| `NOTIFICATIONS_CONSENT_PROOF_RETENTION_DAYS` | worker | unset | Unset keeps proof columns; a number nulls them after that many days. |
| `NOTIFICATIONS_UNDO_WINDOW_DAYS` | api | `30` | Validity of the Undo token after unsubscribing. |
| `NOTIFICATIONS_SUSPECTED_AUTOMATED_SECONDS` | api | `10` | Unsubscribes faster than this after send are flagged (reporting only). |

Local dev: `mailpit` service (`axllent/mailpit`) under a `dev` profile in
`infra/docker-compose.yml` (SMTP 1025, UI 8025).

## 9. Provider setup (one-time, manual)

1. Sending subdomain, e.g. `notify.<domain>`, to isolate reputation.
2. SES domain identity with Easy DKIM; DKIM CNAMEs in Cloudflare DNS.
3. Custom MAIL FROM `bounce.notify.<domain>` (MX + SPF) for SPF alignment.
4. DMARC on `_dmarc.notify.<domain>`: `p=none` with reports, then `quarantine` after a clean week.
5. Request SES production access. Describe: opt-in lists with double opt-in, one-click unsubscribe, bounce/complaint handling, imported lists reconfirmed.
6. Enable the SES account-level suppression list for bounces and complaints.
7. SMTP credentials (IAM user limited to `ses:SendRawEmail`) in Doppler.
8. Optional: Supabase Auth custom SMTP with the same SES credentials.
9. Cloudflare Turnstile widget for the signup page (free).

Cost (verify current AWS pricing): SES about $0.10 per 1,000 emails, so ~30,000/month
is about $3/month. Free tiers from Resend (100/day) and Brevo (300/day) are below
1,000/day; their paid tiers are ~$15-20/month. Switching is a config change.

## 10. Phased delivery

Each phase is one PR behind `NOTIFICATIONS_EMAIL_ENABLED=false`.

**Phase 0: egress and config**
- `egress` network for the production worker (section 3), verified.
- Config fields, Doppler inventory, `.env.example`, mailpit.

**Phase 1: schema and shared package**
- Alembic migration (section 6) with system-list backfill and grants; Supabase audience RPC.
- `packages/notifications`: categories, tokens, contacts, subscriptions, eligibility, enqueue, render.
- Tests: country-to-jurisdiction map (EU 27, EEA, UK, CA, US, unknown); CASL expiry (+2 years purchase, +6 months inquiry, cleared on express); enforcement off by default and each skip reason when on; email normalization/hash; token sign/verify/rotate/tamper/expiry (confirm and undo tokens); every cell of the re-subscription table; eligibility for system default-on, explicit unsubscribe override, custom opt-in only, external contact never implicit, `unsubscribed_all`, erased, suppressed, security only to user-linked; merge variables incl. `attr.*` and escaping; layout footers per category; html-to-text; size limit.
- Dockerfile, Makefile, CI updates.

**Phase 2: worker delivery, fan-out, import**
- Job contracts (section 7.1); delivery, fan-out, import handlers; senders; `subscription_confirm` + one system template; relay + maintenance.
- Tests: delivery skips for each eligibility failure; duplicate job sends once; 4xx retry; 5xx suppression + `cleaned`; account mismatch rejected; list headers present, absent for security; multipart order. Fan-out: custom list paging, system list two-phase cursor with contact upsert, reclaimed page without duplicates, skips recorded, cancel, backpressure resume. Import: 1,000-row batches, cursor resume, per-row results, `previously_unsubscribed` never resubscribed, unsubscribe mode, confirmation daily cap.

**Phase 3: API**
- Send/preview/broadcasts; lists/contacts/imports admin endpoints; public `/subscriptions/subscribe`, `/subscriptions/confirm`, `/subscriptions/unsubscribe`, `/subscriptions/unsubscribe/preview`, `/subscriptions/preferences` (added to `PUBLIC_PATHS`); `/me/subscriptions`; erase; audit events.
- Tests: send validation (list required, security restrictions, 404 parity, idempotency, sanitizer, size); subscribe always returns identical 202, Turnstile failure, IP and per-address rate limits, origin allowlist; confirm GET does not mutate, POST confirms, expired token rejected; unsubscribe POST from the page and mail-client one-click form body both unsubscribe, write exactly one event with correct `source`, `delivery_id`, and `seconds_since_send`, and are idempotent on repeat; `suspected_automated` set for requests within the threshold or from scanner user agents, unsubscribe still applied; queued delivery for that list is skipped afterwards; undo within window resubscribes, after window rejected; reason endpoint stores reason; no API GET changes state; preview no mutation; preferences resubscribe and unsubscribe-all; compliance fields accepted on subscribe/API/import, malformed values rejected, `CF-IPCountry` used only when no declared country; export includes compliance and events; erase removes compliance row and nulls proof columns; purge script truncates/nulls only the tracking data and leaves subscription state intact; compliance summary counts; import validation (headers, size, invalid rows, consent fields required, waiver needs admin); erase keeps hash and blocks re-import.

**Phase 3b: bot access**
- `service_principals`, auth prefix branch, deny-by-default allowlist, `require_principal`, policy checks, rate limit/quota, hourly cap, `message` mode rendering, key management, client.
- Tests: non-allowlisted route 403; wrong account 404; missing scope 403; `subscribers` needs `notifications:broadcast`; list/template/raw-HTML/confirmation-waiver/destination allowlists; idempotency key required; 429 with `Retry-After`; quota exhaustion mid-fan-out; hourly cap; pause skips pending; revocation within cache TTL; rotation overlap; secret shown once; Markdown with `<script>` escaped.

**Phase 4: web**
- Public pages: subscribe (Turnstile, optional country selector), confirm, unsubscribe (POST on load, Undo, optional reason, `<noscript>` button), preferences.
- Admin: compliance summary, per-contact compliance fields and event history.
- User settings: subscriptions per account.
- Admin: lists (create, public signup toggle, embed snippet), contacts search/detail/erase, imports (upload, consent fields, progress, rejected rows download, deliverability warning), composer (list, audience, content, sandboxed preview, test send), broadcast history, bots & API keys.

**Phase 5: first producers**
- `paper_order.filled` / `rejected` -> `system.trading_activity`; `kill_switch.activated` and `broker_credential.validation_failed` -> security; `trade_call.ready` -> `system.strategy_alerts`. Producers call `enqueue_notification` in their existing transaction.

**Phase 6: provider feedback**
- SES -> SNS -> `/notifications/webhooks/ses`; suppressions, `cleaned`, per-list complaint rate in broadcast stats.

## 11. Extending to SMS and chat

- Contacts gain channel addresses through `notification_destinations (contact_id nullable, platform_account_id, channel, address_encrypted, address_hash, verified_at, consent_at)`; account-level destinations (Slack channel) have `contact_id null`.
- Subscriptions are per list; add `channels text[]` to `subscription_lists` and a `channel` column to `list_subscriptions` (primary key becomes `(list_id, contact_id, channel)`), migrating existing rows to `email`. SMS opt-in always needs explicit consent (TCPA); no default-on for SMS on system lists except `security`.
- Senders: SMS via Twilio or SNS (`httpx`), chat via Slack webhooks / Telegram Bot API.
- STOP replies via provider webhook -> `notification_suppressions(reason='sms_stop')`. Tokens already carry `ch`.
- Per-channel streams if provider limits diverge.

## 12. Load and cost summary

| Resource | Added load at 1,000/day |
| --- | --- |
| Worker | One already-running consumer pool; < 10 min/day of network wait for sends; imports are batched 1,000 rows per transaction. |
| Postgres | ~10k statements/day for sends; a 50k-row import is ~50 batched transactions. Contacts in the 100k range are trivial for Postgres. |
| Redis | ~1,000 stream entries/day plus small rate-limit counters with TTLs. |
| Supabase | One audience RPC per 500 system-list members per broadcast; no per-send calls. |
| API | Constant work per send request; imports stream to Postgres with `COPY`. |
| New containers | None. |
| Money | SES ~$3/month at 30k emails; Turnstile, Cloudflare WAF rule, Vercel pages within existing free usage. |

## 13. Open questions for the implementer

1. Confirm the production worker has no egress today (section 3) and whether existing Supabase/Alpaca worker calls are failing because of it.
2. Confirm `AuthContext.user_id` is the Supabase auth user id in all auth modes, so `contacts.user_id` maps to `app_user_profiles.supabase_user_id`.
3. Confirm the grants pattern in `infra/postgres/provision-production.sh`.
4. Choose the sending domain, SES region, and postal address.
5. Should `unsubscribe_all` be per account (planned) or global across Stakes? Global is simpler for recipients if all accounts send under the Stakes brand.
6. Do imported lists ever need to skip reconfirmation? If yes, who may attest (account admin only, or platform admin)?
7. When should `NOTIFICATIONS_ENFORCE_JURISDICTION_RULES` be turned on, and should the CASL reconfirmation email (section 4.6, optional Phase 7) be built?
8. Is cross-account (platform-wide) sending needed by any person or bot? The plan scopes everything to one account.
9. Are `destination` audiences in the MVP or the chat phase?
10. Do external third parties integrate (would need OAuth2 client credentials), and is `scheduled_at` (send later) needed?
