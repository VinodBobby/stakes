from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import HTTPException

from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaPaperOrdersGateway,
    default_alpaca_paper_orders_gateway,
)
from app.decisions import sample_single_stock_decision
from app.order_previews import sample_paper_order_preview
from app.schemas import (
    PaperOrderApprovalRequest,
    PaperOrderApprovalResponse,
    PaperOrderFillResponse,
    PaperOrderPreviewResponse,
    PaperOrderResponse,
)

PreviewBuilder = Callable[[str, str], PaperOrderPreviewResponse]


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 35, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


class PaperOrderStore:
    """In-process store for paper orders, keyed by client_order_id."""

    def __init__(self) -> None:
        self._orders: dict[str, PaperOrderResponse] = {}

    def get_by_client_order_id(self, client_order_id: str) -> PaperOrderResponse | None:
        return self._orders.get(client_order_id)

    def get_by_paper_order_id(self, paper_order_id: str) -> PaperOrderResponse | None:
        return next(
            (
                order
                for order in self._orders.values()
                if order.paper_order_id == paper_order_id
            ),
            None,
        )

    def upsert(self, order: PaperOrderResponse) -> None:
        self._orders[order.client_order_id] = order

    def list_for_account(self, platform_account_id: str) -> list[PaperOrderResponse]:
        return sorted(
            (
                order
                for order in self._orders.values()
                if order.platform_account_id == platform_account_id
            ),
            key=lambda order: order.submitted_at,
        )


_default_store = PaperOrderStore()
_default_gateway = default_alpaca_paper_orders_gateway()


def submit_paper_order(
    *,
    platform_account_id: str,
    strategy_id: str,
    request: PaperOrderApprovalRequest,
    preview_builder: PreviewBuilder | None = None,
    store: PaperOrderStore | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
) -> PaperOrderResponse:
    builder = preview_builder or sample_paper_order_preview
    active_store = store or _default_store
    active_gateway = gateway or _default_gateway

    preview = builder(platform_account_id, strategy_id)

    if preview.preview_id != request.preview_id:
        raise HTTPException(
            status_code=409,
            detail={"code": "PREVIEW_STALE_OR_MISMATCHED"},
        )

    if preview.status != "approved" or preview.side is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "PREVIEW_NOT_APPROVED",
                "rejection_reasons": preview.rejection_reasons,
            },
        )

    client_order_id = f"co-{preview.preview_id}"
    existing = active_store.get_by_client_order_id(client_order_id)
    if existing is not None:
        return existing

    record, metadata = active_gateway.submit_order(
        client_order_id=client_order_id,
        symbol=preview.symbol,
        side=preview.side,
        notional=preview.estimated_notional,
    )

    decision = sample_single_stock_decision(platform_account_id, strategy_id)

    order = PaperOrderResponse(
        paper_order_id=f"po-{preview.preview_id}",
        client_order_id=client_order_id,
        provider_order_id=record.provider_order_id,
        platform_account_id=platform_account_id,
        strategy_id=preview.strategy_id,
        strategy_version_id=preview.strategy_version_id,
        decision_id=preview.decision_id,
        preview_id=preview.preview_id,
        confidence_id=decision.confidence_snapshot.confidence_id,
        connected_financial_account_id=preview.connected_financial_account_id,
        symbol=preview.symbol,
        side=preview.side,
        notional=preview.estimated_notional,
        status=record.status,
        filled=PaperOrderFillResponse(
            filled_quantity=record.filled_quantity,
            average_fill_price=record.filled_average_price,
            filled_at=record.filled_at,
        ),
        risk_check_status="passed",
        gate_summary=preview.gates,
        approval=PaperOrderApprovalResponse(
            approval_id=f"appr-{preview.preview_id}",
            approver_user_id=request.approver_user_id,
            approved_at=request.approved_at,
        ),
        provider_request_metadata=[metadata],
        submitted_at=record.submitted_at,
        reconciled_at=None,
    )
    active_store.upsert(order)
    return order


def reconcile_paper_order(
    *,
    platform_account_id: str,
    paper_order_id: str,
    store: PaperOrderStore | None = None,
    gateway: StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway | None = None,
) -> PaperOrderResponse:
    active_store = store or _default_store
    active_gateway = gateway or _default_gateway

    order = active_store.get_by_paper_order_id(paper_order_id)
    if order is None or order.platform_account_id != platform_account_id:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_NOT_FOUND")

    record, metadata = active_gateway.fetch_order(order.client_order_id)
    updated = order.model_copy(
        update={
            "status": record.status,
            "filled": PaperOrderFillResponse(
                filled_quantity=record.filled_quantity,
                average_fill_price=record.filled_average_price,
                filled_at=record.filled_at,
            ),
            "provider_request_metadata": [*order.provider_request_metadata, metadata],
            "reconciled_at": _timestamp(),
        }
    )
    active_store.upsert(updated)
    return updated


def list_paper_orders(
    platform_account_id: str,
    *,
    store: PaperOrderStore | None = None,
) -> list[PaperOrderResponse]:
    active_store = store or _default_store
    return active_store.list_for_account(platform_account_id)


def get_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    *,
    store: PaperOrderStore | None = None,
) -> PaperOrderResponse:
    active_store = store or _default_store
    order = active_store.get_by_paper_order_id(paper_order_id)
    if order is None or order.platform_account_id != platform_account_id:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_NOT_FOUND")
    return order
