# Paper Order Submit and Reconcile — Design

Slice: `PAPER-ORDER-SUBMIT-RECONCILE` (Priority 8 in `docs/agent-feature-work-queue.md`).

Branch: `codex/paper-order-submit-reconcile`.

## Goal

Convert an approved paper order preview into a submitted Alpaca paper order, track its lifecycle, and reconcile its status and fill summary back into the platform. Every submitted order must link to the originating decision, strategy version, confidence snapshot, risk-gate result, and explicit user approval, and use a deterministic `client_order_id`.

This slice keeps the existing static-gateway scaffolding pattern: no authenticated Alpaca calls, no persistent database. State lives in a process-singleton store so reconciliation can transition order status across requests.

## Non-Goals

- Authenticated Alpaca submission. Live HTTP calls remain explicitly deferred, consistent with `StaticAlpacaPortfolioGateway`, `StaticAlpacaAssetGateway`, and `StaticAlpacaHistoricalBarsGateway`.
- Live-money order submission. Adapter rejects any non-`paper` mode at the gateway boundary.
- Audit-event persistence. That belongs to `AUDIT-EVENTS-FOUNDATION` (slice 10).
- Deployment pause/resume/stop, confidence recalculation from paper observations (PAPER-008/009/010).

## Architecture

### Request flow

```
POST /accounts/{platform_account_id}/strategies/{strategy_id}/paper-orders
  body: { preview_id, approver_user_id, approved_at }
    │
    ▼
paper_orders.submit_paper_order(...)
  1. Re-build preview server-side via sample_paper_order_preview(...)
  2. If body.preview_id != rebuilt preview.preview_id → 409 PREVIEW_STALE_OR_MISMATCHED
  3. If rebuilt preview.status != "approved" or preview.side is None
       → 422 PREVIEW_NOT_APPROVED (rejection_reasons echoed)
  4. client_order_id = f"co-{preview.preview_id}"
  5. PaperOrderStore.submit(...) — idempotent on client_order_id
  6. Return PaperOrderResponse

GET  /accounts/{platform_account_id}/paper-orders                  → list
GET  /accounts/{platform_account_id}/paper-orders/{paper_order_id} → detail
POST /accounts/{platform_account_id}/paper-orders/{paper_order_id}/reconcile
       → fetch latest status from gateway, update store, return refreshed record
```

### Components

All API code lives under `apps/api/app/`.

| Component | File | Responsibility |
| --- | --- | --- |
| `PaperOrderStore`, `submit_paper_order`, `reconcile_paper_order`, `list_paper_orders`, `get_paper_order` | `paper_orders.py` (new) | Submission orchestration, idempotency, in-memory persistence, reconciliation. |
| `StaticAlpacaPaperOrdersGateway`, `AlpacaOrderRecord`, `_orders_request_metadata`, `SAMPLE_ALPACA_ORDER_RECONCILIATION` | `alpaca.py` (extended) | Static adapter for `submit_order` / `fetch_order`. Mirrors existing gateway shape. |
| `PaperOrderApprovalRequest`, `PaperOrderResponse`, `PaperOrderFillResponse`, `PaperOrderStatus` literal | `schemas.py` (extended) | Request/response models. |
| Three new routes | `main.py` (extended) | FastAPI endpoint registration. |
| `PaperOrderSubmitJob`, `PaperOrderReconcileJob` | `apps/worker/app/jobs.py` (extended) | Queue metadata only, like `OrderPreviewJob`. |
| Zod equivalents | `packages/contracts/src/index.ts` (extended) | Mirror of new Pydantic models. |
| Paper Orders subsection | `apps/web/app/page.tsx` (extended) | Sample rows in `PaperDeploymentsScreen`. |

The `PaperOrderStore` is a module-level singleton instantiated like the existing static gateways. `submit_paper_order` and `reconcile_paper_order` accept an optional `store` and `gateway` for tests.

## Data Shapes

### Pydantic models (`apps/api/app/schemas.py`)

```python
class PaperOrderApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_id: str = Field(min_length=1)
    approver_user_id: str = Field(min_length=1)
    approved_at: str  # ISO-8601 string


class PaperOrderFillResponse(BaseModel):
    filled_quantity: float
    average_fill_price: float | None
    filled_at: str | None


class PaperOrderApprovalResponse(BaseModel):
    approval_id: str       # f"appr-{preview_id}"
    approver_user_id: str
    approved_at: str


class PaperOrderResponse(BaseModel):
    paper_order_id: str           # f"po-{preview_id}"
    client_order_id: str          # f"co-{preview_id}"
    provider_order_id: str | None
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    decision_id: str
    preview_id: str
    confidence_id: str
    connected_financial_account_id: str
    symbol: str
    side: Literal["buy", "sell"]
    notional: float
    status: Literal[
        "accepted", "filled", "partially_filled", "rejected", "cancelled"
    ]
    filled: PaperOrderFillResponse
    risk_check_status: Literal["passed"]
    gate_summary: list[OrderPreviewGateResponse]
    approval: PaperOrderApprovalResponse
    provider_request_metadata: list[AlpacaRequestMetadataResponse]
    submitted_at: str
    reconciled_at: str | None
```

### Alpaca dataclass (`apps/api/app/alpaca.py`)

```python
@dataclass(frozen=True)
class AlpacaOrderRecord:
    provider_order_id: str
    client_order_id: str
    symbol: str
    side: Literal["buy", "sell"]
    notional: float
    quantity: float | None
    filled_quantity: float
    filled_average_price: float | None
    status: Literal[
        "accepted", "filled", "partially_filled", "rejected", "cancelled"
    ]
    submitted_at: str
    filled_at: str | None
```

### Reason codes (new)

- `PREVIEW_STALE_OR_MISMATCHED` — body `preview_id` does not match the freshly rebuilt preview.
- `PREVIEW_NOT_APPROVED` — current preview status is `rejected` or has no side.
- `PAPER_ORDER_NOT_FOUND` — store lookup miss.
- `PROVIDER_ORDER_NOT_FOUND` — gateway lookup miss during reconcile.
- `ALPACA_PAPER_REQUIRED` — re-used existing code; raised if non-`paper` mode reaches the gateway.

### Worker jobs (`apps/worker/app/jobs.py`)

```python
@dataclass(frozen=True)
class PaperOrderSubmitJob:
    context: JobContext
    strategy_id: str
    strategy_version_id: str
    decision_id: str
    preview_id: str
    connected_financial_account_id: str

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.preview_id}:paper_order_submit"
        )


@dataclass(frozen=True)
class PaperOrderReconcileJob:
    context: JobContext
    paper_order_id: str
    client_order_id: str

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.client_order_id}:paper_order_reconcile"
        )
```

Both jobs use the existing `paper_execution` `JobName` value.

## Static Gateway Behavior

`StaticAlpacaPaperOrdersGateway` holds two dicts keyed by `client_order_id`:

- `submitted_orders: dict[str, AlpacaOrderRecord]` — current state.
- `reconciliation_steps: dict[str, list[AlpacaOrderRecord]]` — deterministic state progression for `fetch_order`.

### `submit_order(client_order_id, *, symbol, side, notional, mode="paper")`

1. If `mode != "paper"` → raise `HTTPException(422, "ALPACA_PAPER_REQUIRED")`.
2. If `client_order_id in submitted_orders` → return that record plus fresh request metadata. Idempotent. The broker is the source of truth here; same `client_order_id` resolves to the same order.
3. Otherwise build a new `AlpacaOrderRecord` with `provider_order_id = f"alpaca-{client_order_id}"`, `status = "accepted"`, `filled_quantity = 0`, `filled_average_price = None`, `filled_at = None`, deterministic `submitted_at` from `_timestamp()`.
4. Insert and return `(record, metadata)`. `request_id = f"alpaca-orders-submit-{mode}-{client_order_id}"`. Endpoint = `/v2/orders`.

### `fetch_order(client_order_id, mode="paper")`

1. If `mode != "paper"` → raise `HTTPException(422, "ALPACA_PAPER_REQUIRED")`.
2. If `client_order_id not in submitted_orders` → raise `HTTPException(404, "PROVIDER_ORDER_NOT_FOUND")`.
3. If `reconciliation_steps[client_order_id]` is non-empty, pop the next step and replace `submitted_orders[client_order_id]` with it.
4. Return `(submitted_orders[client_order_id], metadata)`. `request_id = f"alpaca-orders-fetch-{mode}-{client_order_id}"`. Endpoint = `/v2/orders/by_client_order_id/{client_order_id}`.

### `SAMPLE_ALPACA_ORDER_RECONCILIATION`

Maps `client_order_id` strings used by `sample_paper_order_preview` to a single deterministic transition: `accepted` → `filled` with `filled_quantity = quantity`, `filled_average_price = derived from notional / quantity` (or a fixed sample price), `filled_at` from `_timestamp()`.

## Submission and Reconciliation Logic

### `submit_paper_order(platform_account_id, strategy_id, request)`

1. `preview = sample_paper_order_preview(platform_account_id, strategy_id)` (re-uses existing module).
2. If `preview.preview_id != request.preview_id` → `HTTPException(409, "PREVIEW_STALE_OR_MISMATCHED")`.
3. If `preview.status != "approved"` or `preview.side is None`:

   ```
   raise HTTPException(
       status_code=422,
       detail={"code": "PREVIEW_NOT_APPROVED",
               "rejection_reasons": preview.rejection_reasons}
   )
   ```

4. `client_order_id = f"co-{preview.preview_id}"`.
5. If `client_order_id` already in store → return the stored `PaperOrderResponse` unchanged. (Idempotency.)
6. Call `gateway.submit_order(...)`. Build `PaperOrderResponse` snapshotting:
   - `decision_id` and `confidence_id` from `preview.decision_id` and the decision's `confidence_snapshot.confidence_id` (resolved by re-fetching the decision via `sample_single_stock_decision`).
   - `gate_summary = preview.gates`.
   - `risk_check_status = "passed"` (decision gate passed implies risk passed, since preview was `approved`).
   - `approval = PaperOrderApprovalResponse(approval_id=f"appr-{preview.preview_id}", ...)`.
   - `provider_request_metadata = [submit_metadata]`.
7. Persist; return.

### `reconcile_paper_order(platform_account_id, paper_order_id)`

1. Look up `paper_order` in store by `paper_order_id`. If missing → `HTTPException(404, "PAPER_ORDER_NOT_FOUND")`.
2. Verify `paper_order.platform_account_id == platform_account_id` (else 404).
3. Call `gateway.fetch_order(paper_order.client_order_id)`.
4. Update fields:
   - `status` from record.
   - `filled.filled_quantity`, `filled.average_fill_price`, `filled.filled_at`.
   - Append the new request metadata to `provider_request_metadata`.
   - Set `reconciled_at = _timestamp()`.
5. Persist; return.

### `list_paper_orders(platform_account_id)`

Filter the store by `platform_account_id`. Order by `submitted_at` ascending for deterministic output.

## API Routes (`apps/api/app/main.py`)

```python
@app.post(
    "/accounts/{platform_account_id}/strategies/{strategy_id}/paper-orders",
    response_model=PaperOrderResponse,
    status_code=201,
)
def submit_strategy_paper_order(
    platform_account_id: str,
    strategy_id: str,
    request: PaperOrderApprovalRequest,
) -> PaperOrderResponse: ...

@app.get(
    "/accounts/{platform_account_id}/paper-orders",
    response_model=list[PaperOrderResponse],
)
def list_account_paper_orders(platform_account_id: str) -> list[PaperOrderResponse]: ...

@app.get(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}",
    response_model=PaperOrderResponse,
)
def paper_order_detail(
    platform_account_id: str, paper_order_id: str
) -> PaperOrderResponse: ...

@app.post(
    "/accounts/{platform_account_id}/paper-orders/{paper_order_id}/reconcile",
    response_model=PaperOrderResponse,
)
def reconcile_account_paper_order(
    platform_account_id: str, paper_order_id: str
) -> PaperOrderResponse: ...
```

## UI Changes

`apps/web/app/page.tsx`:

- Extend `Deployment` type with optional `paperOrders: PaperOrderRow[]`.
- Add `PaperOrderRow` type mirroring the response shape (camelCase): `clientOrderId`, `side`, `notional`, `status`, `filledQuantity`, `averageFillPrice`, `approverUserId`, `submittedAt`, `reconciledAt`.
- Inside `PaperDeploymentsScreen`, add a "Paper Orders" `<section>` rendering a table with columns: Client Order ID, Side, Notional, Status (`StatusChip`), Filled Qty, Avg Fill Price, Approver. `StatusChip` tone: `good` for `filled`, `warn` for `rejected` / `cancelled`, default otherwise.
- Append the three new endpoints to the `paper-deployments` `screenTemplate.api[]` and add `paper order`, `client order ID`, `fill summary`, `approval evidence` to its `data[]`.
- Seed one sample `PaperOrderRow` matching the existing `dep-001` deployment so the section is non-empty for the demo.

`apps/web/app/globals.css`: add a CSS rule only if a status chip variant or column layout requires it. Otherwise no change.

## Contracts (`packages/contracts/src/index.ts`)

Add Zod schemas mirroring the Pydantic models, with `camelCase` field names per existing convention:

- `PaperOrderApprovalRequestSchema`
- `PaperOrderFillSchema`
- `PaperOrderApprovalSchema`
- `PaperOrderStatusSchema = z.enum([...])`
- `PaperOrderSideSchema = z.enum(["buy", "sell"])`
- `PaperOrderSchema` (the response) — references existing `OrderPreviewGateSchema` and `AlpacaRequestMetadataSchema`.

Each schema gets an inferred TypeScript type export, matching the file's pattern.

## Tests

### API tests (`apps/api/tests/test_paper_orders.py`)

1. `test_submits_paper_order_with_deterministic_client_order_id` — given a preview that resolves to `approved`, POST returns `client_order_id == f"co-{preview_id}"`, status `accepted`, links `decision_id`, `strategy_version_id`, `confidence_id`, and `approval.approval_id`.
2. `test_submit_is_idempotent_for_same_preview` — second POST with the same body returns the same `paper_order_id`; gateway only created one record.
3. `test_rejects_submit_when_preview_id_mismatches_current_state` — body uses a stale or wrong `preview_id` → 409 with detail code `PREVIEW_STALE_OR_MISMATCHED`.
4. `test_rejects_submit_when_current_preview_is_rejected` — strategy whose preview is `rejected` (the existing sample with `INSUFFICIENT_CASH_AFTER_BUFFER`) → 422 with detail code `PREVIEW_NOT_APPROVED` and rejection reasons echoed.
5. `test_reconcile_transitions_accepted_to_filled` — POST `/reconcile` returns status `filled`, non-null `average_fill_price`, two entries in `provider_request_metadata`, and a non-null `reconciled_at`.
6. `test_list_and_get_paper_orders_return_submitted_records`.
7. `test_submit_blocks_non_paper_mode` (gateway-level unit test) — calling `StaticAlpacaPaperOrdersGateway.submit_order(..., mode="real")` raises 422 `ALPACA_PAPER_REQUIRED`.

Each test resets the singleton store via dependency injection or a `pytest` fixture so tests do not leak state.

### Worker tests (extend `apps/worker/tests/test_jobs.py`)

8. `test_paper_order_submit_job_request_key` — verifies `request_key()` and `paper_execution` queue name.
9. `test_paper_order_reconcile_job_request_key`.

### Contracts test

If `packages/contracts` has a Vitest suite (verify before adding), add one round-trip parse test per new schema.

## Validation

Per the queue's checklist for TS + Python + UI changes:

```
pnpm -r lint
make lint-python
pnpm -r test
make test-python
pnpm build
git diff --check
# Browser validation on http://localhost:3000 — Paper Deployment screen renders Paper Orders section
```

## Acceptance Criteria Mapping

From the slice row in `docs/agent-feature-work-queue.md`:

| Criterion | Where it is satisfied |
| --- | --- |
| Submits paper orders only after explicit approval | `PaperOrderApprovalRequest` is required; `submit_paper_order` re-validates preview server-side and refuses if not `approved`. |
| Uses deterministic client order IDs | `client_order_id = f"co-{preview_id}"`. Re-submit returns the same record. |
| Reconciles status and fills | `POST .../reconcile` calls `fetch_order`; updates status, fill, and `reconciled_at`. |
| Links every order to decision, confidence, risk gate, and user approval evidence | `PaperOrderResponse` carries `decision_id`, `confidence_id`, `gate_summary`, `risk_check_status`, `approval`, `strategy_version_id`. |

## Open Risks and Follow-ups

- Preview re-build is non-trivially coupled to `sample_paper_order_preview`. If a future slice changes preview ID derivation, this slice's mismatch detection still works because both sides flow through the same builder.
- The in-process store does not survive API restarts. That is acceptable for this scaffolding stage; persistence is a later slice.
- Audit-event emission is intentionally omitted; `AUDIT-EVENTS-FOUNDATION` (slice 10) will hook into these endpoints later.
