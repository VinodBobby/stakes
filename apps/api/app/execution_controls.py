from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException, status

from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaPaperOrdersGateway,
    default_alpaca_paper_orders_gateway,
    normalize_alpaca_symbol,
    validate_tradable_alpaca_asset,
)
from app.audit_events import record_audit_event
from app.identity import (
    get_platform_account,
    list_connected_accounts,
    set_platform_account_kill_switch,
)
from app.kill_switch import require_kill_switch_inactive
from app.operations import get_risk_policy
from app.paper_orders import (
    PaperOrderRepository,
    default_paper_order_store,
    list_paper_orders,
)
from app.portfolio import get_current_portfolio
from app.schemas import (
    EmergencyStopRequest,
    ExecutionControlsResponse,
    ExecutionReconciliationOrderResponse,
    ExecutionReconciliationPositionResponse,
    ExecutionReconciliationResponse,
    ManualPaperOrderRequest,
    OrderPreviewGateResponse,
    PaperOrderActionRequest,
    PaperOrderFillResponse,
    PaperOrderReplaceRequest,
    PaperOrderResponse,
)

PaperOrdersGateway = StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _manual_client_order_id(platform_account_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:16]
    return f"manual-{platform_account_id[:8]}-{digest}"


def _gates() -> list[OrderPreviewGateResponse]:
    return [
        OrderPreviewGateResponse(gate=gate, status="passed", reason_codes=[])
        for gate in [
            "decision",
            "confidence",
            "portfolio",
            "account",
            "cash",
            "asset",
            "risk",
        ]
    ]


def _reconciliation_for_account(
    platform_account_id: str,
) -> ExecutionReconciliationResponse:
    orders = list_paper_orders(platform_account_id)
    reconciliation_orders: list[ExecutionReconciliationOrderResponse] = []
    reason_codes: list[str] = []
    snapshots = {}
    missing_connected_account_ids: list[str] = []

    for connected_account in list_connected_accounts(platform_account_id):
        try:
            snapshots[connected_account.id] = get_current_portfolio(
                platform_account_id,
                connected_account.id,
            )
        except HTTPException:
            reason_codes.append("PORTFOLIO_SNAPSHOT_MISSING")
            missing_connected_account_ids.append(connected_account.id)

    for order in orders:
        order_status: Literal[
            "reconciled", "missing", "stale", "rejected", "mismatched"
        ] = "reconciled"
        order_reasons: list[str] = []
        if order.provider_order_id is None:
            order_status = "missing"
            order_reasons.append("PROVIDER_ORDER_ID_MISSING")
        elif order.status == "rejected":
            order_status = "rejected"
            order_reasons.append("PROVIDER_ORDER_REJECTED")
        elif order.reconciled_at is None:
            order_status = "stale"
            order_reasons.append("ORDER_RECONCILIATION_STALE")
        else:
            snapshot = snapshots.get(order.connected_financial_account_id)
            if snapshot is not None:
                provider_order_ids = {
                    portfolio_order.provider_order_id
                    for portfolio_order in snapshot.orders
                }
                if order.provider_order_id not in provider_order_ids:
                    order_status = "mismatched"
                    order_reasons.append("ORDER_NOT_PRESENT_IN_PORTFOLIO_SYNC")
        reason_codes.extend(order_reasons)
        reconciliation_orders.append(
            ExecutionReconciliationOrderResponse(
                paper_order_id=order.paper_order_id,
                client_order_id=order.client_order_id,
                provider_order_id=order.provider_order_id,
                symbol=order.symbol,
                status=order.status,
                reconciliation_status=order_status,
                reason_codes=order_reasons,
            )
        )

    reconciliation_positions: list[ExecutionReconciliationPositionResponse] = []
    reconciliation_positions.extend(
        ExecutionReconciliationPositionResponse(
            connected_financial_account_id=connected_account_id,
            symbol="UNKNOWN",
            quantity=None,
            market_value=0,
            data_status="missing",
            reconciliation_status="missing",
            reason_codes=["PORTFOLIO_SNAPSHOT_MISSING"],
        )
        for connected_account_id in missing_connected_account_ids
    )
    for connected_account_id, snapshot in snapshots.items():
        snapshot_mismatch = (
            snapshot.reconciliation_status != "reconciled"
            or snapshot.sync_status != "succeeded"
        )
        if snapshot_mismatch:
            reason_codes.append("PORTFOLIO_RECONCILIATION_MISMATCH")
        for holding in snapshot.holdings:
            if holding.holding_type == "cash":
                continue
            position_status: Literal[
                "reconciled", "missing", "stale", "mismatched"
            ] = "reconciled"
            position_reasons: list[str] = []
            if holding.data_status != "fresh":
                position_status = (
                    holding.data_status
                    if holding.data_status in {"missing", "stale"}
                    else "mismatched"
                )
                position_reasons.append(
                    f"POSITION_DATA_{holding.data_status.upper()}"
                )
            elif snapshot_mismatch:
                position_status = "mismatched"
                position_reasons.append("PORTFOLIO_RECONCILIATION_MISMATCH")
            reason_codes.extend(position_reasons)
            reconciliation_positions.append(
                ExecutionReconciliationPositionResponse(
                    connected_financial_account_id=connected_account_id,
                    symbol=holding.symbol,
                    quantity=holding.quantity,
                    market_value=holding.market_value,
                    data_status=holding.data_status,
                    reconciliation_status=position_status,
                    reason_codes=position_reasons,
                )
            )

    status_values = [
        item.reconciliation_status for item in reconciliation_orders
    ] + [item.reconciliation_status for item in reconciliation_positions]
    reason_codes = _unique(reason_codes)
    return ExecutionReconciliationResponse(
        status=(
            "reconciled"
            if not reason_codes
            and all(value == "reconciled" for value in status_values)
            else "blocked"
        ),
        missing_order_count=sum(
            item.reconciliation_status == "missing" for item in reconciliation_orders
        ),
        stale_order_count=sum(
            item.reconciliation_status == "stale" for item in reconciliation_orders
        ),
        rejected_order_count=sum(
            item.reconciliation_status == "rejected" for item in reconciliation_orders
        ),
        mismatched_order_count=sum(
            item.reconciliation_status == "mismatched" for item in reconciliation_orders
        ),
        orders=reconciliation_orders,
        positions=reconciliation_positions,
        reason_codes=reason_codes,
        generated_at=_timestamp(),
    )


def get_execution_controls(platform_account_id: str) -> ExecutionControlsResponse:
    account = get_platform_account(platform_account_id)
    reconciliation = _reconciliation_for_account(platform_account_id)
    return ExecutionControlsResponse(
        platform_account_id=platform_account_id,
        selected_environment="paper",
        live_execution_enabled=False,
        live_execution_label="Live execution disabled",
        manual_actions_enabled=True,
        automated_orders_enabled=account.kill_switch == "inactive",
        kill_switch=account.kill_switch,
        reconciliation=reconciliation,
    )


def _validate_manual_risk(
    request: ManualPaperOrderRequest | PaperOrderReplaceRequest,
    platform_account_id: str,
) -> str:
    snapshot = get_current_portfolio(
        platform_account_id,
        request.connected_financial_account_id
        if isinstance(request, ManualPaperOrderRequest)
        else None,
    )
    policy = get_risk_policy(platform_account_id)
    if (
        snapshot.freshness_status != "fresh"
        or snapshot.reconciliation_status != "reconciled"
        or snapshot.sync_status != "succeeded"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "PORTFOLIO_NOT_READY_FOR_MANUAL_ACTION",
                "reason_codes": [
                    "PORTFOLIO_STALE_OR_UNRECONCILED"
                ],
            },
        )

    symbol = normalize_alpaca_symbol(request.symbol)
    validate_tradable_alpaca_asset(symbol)
    position_value = next(
        (
            holding.market_value
            for holding in snapshot.holdings
            if holding.symbol == symbol and holding.holding_type == "stock"
        ),
        0,
    )
    if request.side == "sell" and request.notional > position_value:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "MANUAL_SELL_EXCEEDS_POSITION",
                "reason_codes": ["NO_SHORTING", "POSITION_VALUE_INSUFFICIENT"],
            },
        )
    if request.side == "buy":
        available_cash = snapshot.cash_balance - (
            snapshot.total_equity * policy.cash_buffer_pct / 100
        )
        projected_position = position_value + request.notional
        max_position = snapshot.total_equity * policy.max_single_position_pct / 100
        if request.notional > available_cash:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "MANUAL_BUY_EXCEEDS_CASH_BUFFER",
                    "reason_codes": ["CASH_BUFFER_LIMIT"],
                },
            )
        if projected_position > max_position:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "MANUAL_BUY_EXCEEDS_POSITION_LIMIT",
                    "reason_codes": ["MAX_SINGLE_POSITION_LIMIT"],
                },
            )
    return symbol


def create_manual_paper_order(
    platform_account_id: str,
    request: ManualPaperOrderRequest,
    *,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    gateway: PaperOrdersGateway | None = None,
) -> PaperOrderResponse:
    if request.environment == "live":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "LIVE_EXECUTION_DISABLED",
                "message": "Live execution is disabled. Submit a paper action instead.",
            },
        )
    require_kill_switch_inactive(
        platform_account_id,
        blocked_action="manual_paper_order.submit",
    )
    active_store = store or default_paper_order_store()
    client_order_id = _manual_client_order_id(
        platform_account_id,
        request.idempotency_key,
    )
    existing = active_store.get_by_client_order_id(client_order_id)
    if existing is not None:
        return existing

    symbol = _validate_manual_risk(request, platform_account_id)
    active_gateway = gateway or default_alpaca_paper_orders_gateway()
    record, metadata = active_gateway.submit_order(
        client_order_id=client_order_id,
        symbol=symbol,
        side=request.side,
        notional=request.notional,
        mode="paper",
    )
    submitted_at = record.submitted_at
    manual_action_id = f"manual-action-{client_order_id}"
    order = PaperOrderResponse(
        paper_order_id=f"po-{client_order_id}",
        client_order_id=client_order_id,
        provider_order_id=record.provider_order_id,
        platform_account_id=platform_account_id,
        strategy_id="manual-action",
        strategy_version_id="manual-action",
        decision_id=f"manual-decision-{client_order_id}",
        preview_id=f"manual-preview-{client_order_id}",
        confidence_id="manual-confirmation",
        connected_financial_account_id=request.connected_financial_account_id,
        symbol=symbol,
        side=request.side,
        notional=request.notional,
        status=record.status,
        filled=PaperOrderFillResponse(
            filled_quantity=record.filled_quantity,
            average_fill_price=record.filled_average_price,
            filled_at=record.filled_at,
        ),
        risk_check_status="passed",
        gate_summary=_gates(),
        approval={
            "approval_id": manual_action_id,
            "approver_user_id": actor_user_id,
            "approved_at": submitted_at,
        },
        provider_request_metadata=[metadata],
        submitted_at=submitted_at,
        reconciled_at=None,
        order_source="manual_action",
        manual_action_id=manual_action_id,
        manual_reason=request.reason,
    )
    active_store.upsert(order)
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="paper_order.submitted",
        object_type="paper_order",
        object_id=order.paper_order_id,
        reason_codes=["MANUAL_OVERRIDE_CONFIRMED", "PAPER_MODE"],
        reason=request.reason,
        occurred_at=submitted_at,
    )
    return order


def _get_account_order(
    platform_account_id: str,
    paper_order_id: str,
    store: PaperOrderRepository,
) -> PaperOrderResponse:
    order = store.get_by_paper_order_id(paper_order_id)
    if order is None or order.platform_account_id != platform_account_id:
        raise HTTPException(status_code=404, detail="PAPER_ORDER_NOT_FOUND")
    return order


def cancel_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    request: PaperOrderActionRequest,
    *,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    gateway: PaperOrdersGateway | None = None,
) -> PaperOrderResponse:
    active_store = store or default_paper_order_store()
    order = _get_account_order(platform_account_id, paper_order_id, active_store)
    if order.status not in {"accepted", "partially_filled"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "PAPER_ORDER_NOT_CANCELLABLE", "status": order.status},
        )
    active_gateway = gateway or default_alpaca_paper_orders_gateway()
    record, metadata = active_gateway.cancel_order(order.client_order_id, mode="paper")
    updated = order.model_copy(
        update={
            "status": record.status,
            "provider_request_metadata": [*order.provider_request_metadata, metadata],
            "reconciled_at": _timestamp(),
        }
    )
    active_store.upsert(updated)
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="paper_order.cancelled",
        object_type="paper_order",
        object_id=order.paper_order_id,
        reason_codes=["PAPER_CANCEL_CONFIRMED"],
        reason=request.reason,
    )
    return updated


def replace_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    request: PaperOrderReplaceRequest,
    *,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    gateway: PaperOrdersGateway | None = None,
) -> PaperOrderResponse:
    require_kill_switch_inactive(
        platform_account_id,
        blocked_action="paper_order.replace",
    )
    active_store = store or default_paper_order_store()
    order = _get_account_order(platform_account_id, paper_order_id, active_store)
    if order.status not in {"accepted", "partially_filled"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "PAPER_ORDER_NOT_REPLACEABLE", "status": order.status},
        )
    manual_request = ManualPaperOrderRequest(
        connected_financial_account_id=order.connected_financial_account_id,
        symbol=request.symbol,
        side=request.side,
        notional=request.notional,
        reason=request.reason,
        confirmed=True,
        idempotency_key=request.idempotency_key,
    )
    symbol = _validate_manual_risk(manual_request, platform_account_id)
    active_gateway = gateway or default_alpaca_paper_orders_gateway()
    replacement_client_order_id = _manual_client_order_id(
        platform_account_id,
        f"replace:{paper_order_id}:{request.idempotency_key}",
    )
    existing = active_store.get_by_client_order_id(replacement_client_order_id)
    if existing is not None:
        return existing
    cancelled, cancel_metadata = active_gateway.cancel_order(
        order.client_order_id,
        mode="paper",
    )
    active_store.upsert(
        order.model_copy(
            update={
                "status": cancelled.status,
                "provider_request_metadata": [
                    *order.provider_request_metadata,
                    cancel_metadata,
                ],
                "reconciled_at": _timestamp(),
            }
        )
    )
    record, submit_metadata = active_gateway.submit_order(
        client_order_id=replacement_client_order_id,
        symbol=symbol,
        side=request.side,
        notional=request.notional,
        mode="paper",
    )
    replacement = order.model_copy(
        update={
            "paper_order_id": f"po-{replacement_client_order_id}",
            "client_order_id": replacement_client_order_id,
            "provider_order_id": record.provider_order_id,
            "symbol": symbol,
            "side": request.side,
            "notional": request.notional,
            "status": record.status,
            "filled": PaperOrderFillResponse(
                filled_quantity=record.filled_quantity,
                average_fill_price=record.filled_average_price,
                filled_at=record.filled_at,
            ),
            "approval": {
                "approval_id": f"replace-{replacement_client_order_id}",
                "approver_user_id": actor_user_id,
                "approved_at": record.submitted_at,
            },
            "provider_request_metadata": [
                *order.provider_request_metadata,
                cancel_metadata,
                submit_metadata,
            ],
            "submitted_at": record.submitted_at,
            "reconciled_at": None,
            "manual_reason": request.reason,
        }
    )
    active_store.upsert(replacement)
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action="paper_order.replaced",
        object_type="paper_order",
        object_id=replacement.paper_order_id,
        reason_codes=["PAPER_CANCEL_CONFIRMED", "PAPER_REPLACEMENT_SUBMITTED"],
        reason=request.reason,
    )
    return replacement


def update_emergency_stop(
    platform_account_id: str,
    request: EmergencyStopRequest,
    *,
    actor_user_id: str,
) -> ExecutionControlsResponse:
    account = set_platform_account_kill_switch(
        platform_account_id,
        armed=request.armed,
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        actor_type="user",
        actor_id=actor_user_id,
        action=(
            "execution.emergency_stop_armed"
            if request.armed
            else "execution.emergency_stop_released"
        ),
        object_type="execution_control",
        object_id=f"kill-switch-{platform_account_id}",
        reason_codes=["EMERGENCY_STOP_UPDATED"],
        reason=request.reason,
    )
    return get_execution_controls(account.id)
