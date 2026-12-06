from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import UTC, datetime
from math import isclose
from typing import Literal

from fastapi import HTTPException, status
from stakes_execution_policy import (
    ExecutionPolicyContext,
    ExecutionPolicyDecision,
    evaluate_execution_policy,
)

from app.account_alpaca_gateways import AccountPaperOrdersGateway
from app.alpaca import (
    AlpacaPaperTradingGateway,
    StaticAlpacaPaperOrdersGateway,
    normalize_alpaca_symbol,
    validate_tradable_alpaca_asset,
)
from app.audit_events import record_audit_event
from app.demo import is_demo_mode_enabled
from app.identity import (
    current_user_profile,
    get_platform_account,
    list_connected_accounts,
    set_platform_account_kill_switch,
)
from app.notification_producers import (
    SystemNotificationProducer,
    emit_user_system_notification,
)
from app.operations import get_risk_policy
from app.paper_orders import (
    PaperOrderRecoveryRepository,
    PaperOrderRepository,
    create_paper_order_recovery,
    default_paper_order_recovery_store,
    default_paper_order_store,
    list_paper_order_recoveries,
    list_paper_orders,
)
from app.portfolio import (
    build_alpaca_portfolio_gateway,
    default_alpaca_portfolio_gateway,
    default_portfolio_snapshot_store,
    get_current_portfolio,
    refresh_alpaca_portfolio,
)
from app.schemas import (
    EmergencyStopRequest,
    ExecutionControlsResponse,
    ExecutionReconciliationOrderResponse,
    ExecutionReconciliationPositionResponse,
    ExecutionReconciliationResponse,
    ManualPaperOrderRequest,
    OrderPreviewGateResponse,
    PaperOrderActionRecord,
    PaperOrderActionRequest,
    PaperOrderFillResponse,
    PaperOrderReplaceRequest,
    PaperOrderResponse,
)
from app.supabase_broker_credentials import get_broker_credential_secret_material

PaperOrdersGateway = StaticAlpacaPaperOrdersGateway | AlpacaPaperTradingGateway


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _manual_client_order_id(platform_account_id: str, idempotency_key: str) -> str:
    digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:16]
    return f"manual-{platform_account_id[:8]}-{digest}"


def _enforce_manual_kill_switch(
    platform_account_id: str,
    *,
    idempotency_key: str,
) -> None:
    decision = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="manual_order",
            platform_account_id=platform_account_id,
            kill_switch=_manual_kill_switch(platform_account_id),
            permission_granted=True,
            environment="paper",
            risk_allowed=True,
            require_strategy_lifecycle=False,
            require_freshness=False,
            require_execution_mode=False,
        )
    )
    if decision.allowed:
        return
    _record_manual_policy_audit(
        platform_account_id=platform_account_id,
        object_id=f"manual-action-{idempotency_key}",
        decision=decision,
    )
    raise HTTPException(
        status_code=(
            423
            if decision.reason_code
            in {"KILL_SWITCH_ACTIVE", "KILL_SWITCH_STATE_INVALID"}
            else status.HTTP_409_CONFLICT
        ),
        detail={
            "code": decision.reason_code,
            "reason_codes": list(decision.reason_codes),
            "policy_version": decision.policy_version,
            "evaluated_inputs": dict(decision.evaluated_inputs),
            "audit_evidence": [dict(item) for item in decision.audit_evidence],
            "audit_evidence_fingerprint": decision.audit_evidence_fingerprint,
        },
    )


def _manual_kill_switch(platform_account_id: str) -> str | None:
    try:
        return get_platform_account(platform_account_id).kill_switch
    except HTTPException:
        return "unknown"


def _record_manual_policy_audit(
    *,
    platform_account_id: str,
    object_id: str,
    decision: ExecutionPolicyDecision,
) -> None:
    try:
        record_audit_event(
            platform_account_id=platform_account_id,
            action="paper_order.submitted",
            object_type="paper_order",
            object_id=object_id,
            outcome="blocked",
            reason_codes=list(decision.reason_codes),
            evidence_fingerprint=decision.audit_evidence_fingerprint,
            policy_version=decision.policy_version,
            policy_evaluated_inputs=decision.evaluated_inputs,
            policy_audit_evidence=decision.audit_evidence,
        )
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "AUDIT_PERSISTENCE_FAILED",
                "policy_reason_code": decision.reason_code,
                "reason_codes": [
                    *decision.reason_codes,
                    "AUDIT_PERSISTENCE_FAILED",
                ],
                "policy_version": decision.policy_version,
                "evaluated_inputs": dict(decision.evaluated_inputs),
                "audit_evidence": [
                    dict(item) for item in decision.audit_evidence
                ],
                "audit_evidence_fingerprint": decision.audit_evidence_fingerprint,
            },
        ) from error


def _raise_manual_policy_block(
    platform_account_id: str,
    *,
    idempotency_key: str,
    legacy_code: str,
    policy_reason_code: str = "EXECUTION_POLICY_PRECONDITION_BLOCKED",
    status_code: int,
    environment: str | None,
    available_capabilities: tuple[str, ...] | None = None,
    permission_granted: bool | None = None,
    message: str | None = None,
    audit_context: Mapping[str, object] | None = None,
) -> None:
    decision = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="manual_order",
            platform_account_id=platform_account_id,
            kill_switch=_manual_kill_switch(platform_account_id),
            available_capabilities=available_capabilities,
            required_capabilities=(
                ("order_submit", "paper_trading")
                if available_capabilities is not None
                else ()
            ),
            permission_granted=permission_granted,
            environment=environment,
            risk_allowed=True,
            require_freshness=False,
            require_strategy_lifecycle=False,
            require_execution_mode=False,
            precondition_reason_codes=(policy_reason_code,),
            audit_context={
                "source": "manual_order",
                "legacy_code": legacy_code,
                "legacy_reason_codes": [legacy_code],
                **(dict(audit_context) if audit_context else {}),
            },
        )
    )
    try:
        _record_manual_policy_audit(
            platform_account_id=platform_account_id,
            object_id=f"manual-action-{idempotency_key}",
            decision=decision,
        )
    except HTTPException as error:
        if isinstance(error.detail, dict):
            error.detail.setdefault("legacy_code", legacy_code)
            error.detail.setdefault("legacy_reason_codes", [legacy_code])
        raise
    detail: dict[str, object] = {
        "code": decision.reason_code,
        "reason_codes": list(decision.reason_codes),
        "legacy_code": legacy_code,
        "legacy_reason_codes": [legacy_code],
        "policy_version": decision.policy_version,
        "evaluated_inputs": dict(decision.evaluated_inputs),
        "audit_evidence": [dict(item) for item in decision.audit_evidence],
        "audit_evidence_fingerprint": decision.audit_evidence_fingerprint,
    }
    if message is not None:
        detail["message"] = message
    raise HTTPException(
        status_code=(
            status.HTTP_423_LOCKED
            if decision.reason_code
            in {"KILL_SWITCH_ACTIVE", "KILL_SWITCH_STATE_INVALID"}
            else status_code
        ),
        detail=detail,
    )


def _gates() -> list[OrderPreviewGateResponse]:
    return [
        OrderPreviewGateResponse(
            gate=gate,
            status="skipped" if gate in {"decision", "confidence"} else "passed",
            reason_codes=(
                ["MANUAL_ACTION_NO_STRATEGY_GATE"]
                if gate in {"decision", "confidence"}
                else []
            ),
        )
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


def _paper_connected_account(
    platform_account_id: str,
    connected_financial_account_id: str,
    *,
    idempotency_key: str | None = None,
) -> object:
    connected_account = next(
        (
            account
            for account in list_connected_accounts(platform_account_id)
            if account.id == connected_financial_account_id
        ),
        None,
    )
    if connected_account is None:
        if idempotency_key is not None:
            _raise_manual_policy_block(
                platform_account_id,
                idempotency_key=idempotency_key,
                legacy_code="CONNECTED_ACCOUNT_NOT_FOUND",
                status_code=status.HTTP_404_NOT_FOUND,
                environment="paper",
                permission_granted=False,
                audit_context={
                    "connected_financial_account_id": connected_financial_account_id,
                },
            )
        raise HTTPException(status_code=404, detail="CONNECTED_ACCOUNT_NOT_FOUND")
    if (
        connected_account.platform_account_id != platform_account_id
        or connected_account.provider != "Alpaca"
        or connected_account.kind != "paper"
        or not {"order_submit", "paper_trading"}.issubset(
            set(connected_account.capabilities)
        )
    ):
        if idempotency_key is not None:
            _raise_manual_policy_block(
                platform_account_id,
                idempotency_key=idempotency_key,
                legacy_code="PAPER_CONNECTED_ACCOUNT_REQUIRED",
                status_code=status.HTTP_409_CONFLICT,
                environment="paper",
                available_capabilities=tuple(connected_account.capabilities),
                permission_granted=False,
                audit_context={
                    "connected_financial_account_id": connected_financial_account_id,
                },
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "PAPER_CONNECTED_ACCOUNT_REQUIRED",
                "connected_financial_account_id": connected_financial_account_id,
            },
        )
    return connected_account


def _account_lock(store: PaperOrderRepository, platform_account_id: str):
    if hasattr(store, "account_lock"):
        return store.account_lock(platform_account_id)
    return nullcontext()


def _action_result(
    order: PaperOrderResponse,
    *,
    platform_account_id: str,
    action: Literal["cancel", "replace"],
    idempotency_key: str,
    store: PaperOrderRepository,
) -> PaperOrderResponse | None:
    action_record = _action_record(
        order,
        action=action,
        idempotency_key=idempotency_key,
    )
    if action_record is None or action_record.phase != "completed":
        return None
    result = store.get_by_paper_order_id(
        platform_account_id,
        action_record.result_paper_order_id,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "PAPER_ORDER_ACTION_INCOMPLETE",
                "action": action,
                "idempotency_key": idempotency_key,
            },
        )
    return result


def _action_record(
    order: PaperOrderResponse,
    *,
    action: Literal["cancel", "replace"],
    idempotency_key: str,
) -> PaperOrderActionRecord | None:
    return next(
        (
            record
            for record in order.action_history
            if record.action == action and record.idempotency_key == idempotency_key
        ),
        None,
    )


def _with_action_record(
    order: PaperOrderResponse,
    action_record: PaperOrderActionRecord,
) -> PaperOrderResponse:
    return order.model_copy(
        update={
            "action_history": [
                *[
                    record
                    for record in order.action_history
                    if not (
                        record.action == action_record.action
                        and record.idempotency_key == action_record.idempotency_key
                    )
                ],
                action_record,
            ]
        }
    )


def _expected_position_quantities(
    orders: list[PaperOrderResponse],
) -> dict[tuple[str, str], float]:
    expected: dict[tuple[str, str], float] = defaultdict(float)
    for order in orders:
        if order.status not in {"filled", "partially_filled"}:
            continue
        quantity = order.filled.filled_quantity
        if quantity <= 0:
            continue
        signed_quantity = quantity if order.side == "buy" else -quantity
        expected[(order.connected_financial_account_id, order.symbol)] += (
            signed_quantity
        )
    return {
        key: quantity
        for key, quantity in expected.items()
        if not isclose(quantity, 0, rel_tol=0, abs_tol=0.000001)
    }


def _order_mismatch_reasons(
    order: PaperOrderResponse,
    provider_order: object,
) -> list[str]:
    reasons: list[str] = []
    if provider_order.symbol != order.symbol:
        reasons.append("ORDER_SYMBOL_MISMATCHED")
    if provider_order.side != order.side:
        reasons.append("ORDER_SIDE_MISMATCHED")
    if not isclose(provider_order.notional, order.notional, rel_tol=0, abs_tol=0.01):
        reasons.append("ORDER_NOTIONAL_MISMATCHED")
    if provider_order.status != order.status:
        reasons.append("ORDER_STATUS_MISMATCHED")
    if not isclose(
        provider_order.filled.filled_quantity,
        order.filled.filled_quantity,
        rel_tol=0,
        abs_tol=0.000001,
    ):
        reasons.append("ORDER_FILLED_QUANTITY_MISMATCHED")
    provider_price = provider_order.filled.average_fill_price
    expected_price = order.filled.average_fill_price
    if (provider_price is None) != (expected_price is None) or (
        provider_price is not None
        and expected_price is not None
        and not isclose(
            provider_price,
            expected_price,
            rel_tol=0,
            abs_tol=0.01,
        )
    ):
        reasons.append("ORDER_FILL_PRICE_MISMATCHED")
    if (
        provider_order.client_order_id is not None
        and provider_order.client_order_id != order.client_order_id
    ):
        reasons.append("ORDER_CLIENT_ID_MISMATCHED")
    return reasons


def _refresh_reconciliation_snapshot(
    platform_account_id: str,
    connected_account: object,
):
    connected_account_id = connected_account.id
    snapshot_store = default_portfolio_snapshot_store()
    existing = snapshot_store.get_snapshot(
        platform_account_id,
        connected_account_id,
    )
    if existing is not None and (
        existing.freshness_status != "fresh"
        or existing.reconciliation_status != "reconciled"
        or existing.sync_status != "succeeded"
    ):
        return existing
    if is_demo_mode_enabled():
        return refresh_alpaca_portfolio(
            platform_account_id,
            connected_account_id,
            gateway=default_alpaca_portfolio_gateway(),
            store=snapshot_store,
        )
    material = get_broker_credential_secret_material(
        current_user_profile(),
        platform_account_id,
        connected_broker_account_id=connected_account_id,
        provider="alpaca",
        environment="paper",
    )
    return refresh_alpaca_portfolio(
        platform_account_id,
        connected_account_id,
        gateway=build_alpaca_portfolio_gateway(material),
        store=snapshot_store,
        expected_provider_account_id=material.provider_account_id,
    )


def _reconciliation_for_account(
    platform_account_id: str,
    *,
    refresh_paper_portfolios: bool = True,
) -> ExecutionReconciliationResponse:
    orders = list_paper_orders(platform_account_id)
    recoveries = list_paper_order_recoveries(platform_account_id)
    reconciliation_orders: list[ExecutionReconciliationOrderResponse] = []
    reason_codes: list[str] = []
    reconciliation_policy = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="reconciliation",
            platform_account_id=platform_account_id,
            kill_switch=get_platform_account(platform_account_id).kill_switch,
            permission_granted=True,
            environment="paper",
            risk_allowed=True,
            require_kill_switch_inactive=False,
            require_freshness=False,
            audit_context={"order_count": len(orders)},
        )
    )
    if not reconciliation_policy.allowed:
        reason_codes.extend(reconciliation_policy.reason_codes)
    if any(recovery.status == "open" for recovery in recoveries):
        reason_codes.append("PAPER_ORDER_RECOVERY_UNRESOLVED")
    snapshots = {}
    missing_connected_account_ids: list[str] = []

    for connected_account in list_connected_accounts(platform_account_id):
        refresh_paper_portfolio = (
            refresh_paper_portfolios
            and getattr(connected_account, "provider", None) == "Alpaca"
            and getattr(connected_account, "kind", None) == "paper"
        )
        try:
            if refresh_paper_portfolio:
                snapshot = _refresh_reconciliation_snapshot(
                    platform_account_id,
                    connected_account,
                )
            else:
                snapshot = get_current_portfolio(
                    platform_account_id,
                    connected_account.id,
                )
            snapshots[connected_account.id] = snapshot
            reason_codes.extend(snapshot.sync_errors)
            if snapshot.freshness_status != "fresh":
                reason_codes.append("PORTFOLIO_SNAPSHOT_STALE")
        except HTTPException:
            try:
                snapshots[connected_account.id] = get_current_portfolio(
                    platform_account_id,
                    connected_account.id,
                )
                if refresh_paper_portfolio:
                    reason_codes.append("PORTFOLIO_REFRESH_FAILED")
            except HTTPException:
                reason_codes.append("PORTFOLIO_SNAPSHOT_MISSING")
                missing_connected_account_ids.append(connected_account.id)

    expected_positions = _expected_position_quantities(orders)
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
        else:
            snapshot = snapshots.get(order.connected_financial_account_id)
            if snapshot is None:
                order_status = "stale"
                order_reasons.append("PORTFOLIO_SNAPSHOT_MISSING")
            elif snapshot.freshness_status != "fresh":
                order_status = "stale"
                order_reasons.append("PORTFOLIO_SNAPSHOT_STALE")
            else:
                provider_order = next(
                    (
                        portfolio_order
                        for portfolio_order in snapshot.orders
                        if portfolio_order.provider_order_id == order.provider_order_id
                    ),
                    None,
                )
                if provider_order is None:
                    order_status = (
                        "stale" if order.reconciled_at is None else "mismatched"
                    )
                    order_reasons.append(
                        "ORDER_RECONCILIATION_STALE"
                        if order.reconciled_at is None
                        else "ORDER_NOT_PRESENT_IN_PORTFOLIO_SYNC"
                    )
                else:
                    if provider_order.data_status != "fresh":
                        order_status = "stale"
                        order_reasons.append(
                            f"PROVIDER_ORDER_DATA_{provider_order.data_status.upper()}"
                        )
                    order_reasons.extend(_order_mismatch_reasons(order, provider_order))
                    if order_reasons:
                        order_status = (
                            "stale" if order_status == "stale" else "mismatched"
                        )
        reason_codes.extend(order_reasons)
        reconciliation_orders.append(
            ExecutionReconciliationOrderResponse(
                paper_order_id=order.paper_order_id,
                client_order_id=order.client_order_id,
                provider_order_id=order.provider_order_id,
                symbol=order.symbol,
                side=order.side,
                notional=order.notional,
                status=order.status,
                filled=order.filled,
                reconciliation_status=order_status,
                reason_codes=order_reasons,
            )
        )

    reconciliation_positions: list[ExecutionReconciliationPositionResponse] = []
    reconciliation_positions.extend(
        ExecutionReconciliationPositionResponse(
            connected_financial_account_id=connected_account_id,
            symbol="UNKNOWN",
            expected_quantity=None,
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
        expected_symbols = {
            symbol
            for account_id, symbol in expected_positions
            if account_id == connected_account_id
        }
        holdings_by_symbol = {
            holding.symbol: holding
            for holding in snapshot.holdings
            if holding.holding_type == "stock"
        }
        for symbol in sorted(expected_symbols):
            holding = holdings_by_symbol.get(symbol)
            expected_quantity = expected_positions[(connected_account_id, symbol)]
            if holding is None:
                position_status: Literal[
                    "reconciled", "missing", "stale", "mismatched"
                ] = "missing"
                position_reasons = ["POSITION_NOT_PRESENT_IN_PORTFOLIO_SYNC"]
                quantity = None
                market_value = 0
                data_status: Literal[
                    "fresh", "stale", "incomplete", "missing"
                ] = "missing"
            else:
                position_status = "reconciled"
                position_reasons = []
                quantity = holding.quantity
                market_value = holding.market_value
                data_status = holding.data_status
                if holding.data_status != "fresh":
                    position_status = (
                        holding.data_status
                        if holding.data_status in {"stale", "missing"}
                        else "mismatched"
                    )
                    position_reasons.append(
                        f"POSITION_DATA_{holding.data_status.upper()}"
                    )
                elif quantity is None or not isclose(
                    quantity,
                    expected_quantity,
                    rel_tol=0,
                    abs_tol=0.000001,
                ):
                    position_status = "mismatched"
                    position_reasons.append("POSITION_QUANTITY_MISMATCHED")
                elif snapshot_mismatch:
                    position_status = "mismatched"
                    position_reasons.append("PORTFOLIO_RECONCILIATION_MISMATCH")
            reason_codes.extend(position_reasons)
            reconciliation_positions.append(
                ExecutionReconciliationPositionResponse(
                    connected_financial_account_id=connected_account_id,
                    symbol=symbol,
                    expected_quantity=expected_quantity,
                    quantity=quantity,
                    market_value=market_value,
                    data_status=data_status,
                    reconciliation_status=position_status,
                    reason_codes=position_reasons,
                )
            )

        for holding in snapshot.holdings:
            if holding.holding_type == "cash":
                continue
            if holding.symbol in expected_symbols:
                continue
            position_status: Literal[
                "reconciled", "missing", "stale", "mismatched"
            ] = "mismatched"
            position_reasons: list[str] = ["UNEXPECTED_PROVIDER_POSITION"]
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
                    expected_quantity=None,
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
        missing_position_count=sum(
            item.reconciliation_status == "missing" for item in reconciliation_positions
        ),
        stale_position_count=sum(
            item.reconciliation_status == "stale" for item in reconciliation_positions
        ),
        mismatched_position_count=sum(
            item.reconciliation_status == "mismatched"
            for item in reconciliation_positions
        ),
        orders=reconciliation_orders,
        positions=reconciliation_positions,
        recoveries=recoveries,
        reason_codes=reason_codes,
        generated_at=_timestamp(),
    )


def get_execution_controls(
    platform_account_id: str,
    *,
    refresh_paper_portfolios: bool = True,
) -> ExecutionControlsResponse:
    account = get_platform_account(platform_account_id)
    reconciliation = _reconciliation_for_account(
        platform_account_id,
        refresh_paper_portfolios=refresh_paper_portfolios,
    )
    return ExecutionControlsResponse(
        platform_account_id=platform_account_id,
        selected_environment="paper",
        live_execution_enabled=False,
        live_execution_label="Live execution disabled",
        manual_actions_enabled=True,
        automated_orders_enabled=(
            account.kill_switch == "inactive"
            and reconciliation.status == "reconciled"
        ),
        kill_switch=account.kill_switch,
        reconciliation=reconciliation,
    )


def _validate_manual_risk(
    request: ManualPaperOrderRequest | PaperOrderReplaceRequest,
    platform_account_id: str,
    *,
    connected_financial_account_id: str,
    store: PaperOrderRepository,
    exclude_paper_order_id: str | None = None,
) -> tuple[str, ExecutionPolicyDecision]:
    try:
        connected_account = _paper_connected_account(
            platform_account_id,
            connected_financial_account_id,
        )
    except HTTPException as error:
        legacy_code = (
            error.detail
            if isinstance(error.detail, str)
            else (
                error.detail.get("code")
                if isinstance(error.detail, Mapping)
                else None
            )
        )
        _raise_manual_policy_block(
            platform_account_id,
            idempotency_key=request.idempotency_key,
            legacy_code=(
                legacy_code
                if isinstance(legacy_code, str)
                else "PAPER_CONNECTED_ACCOUNT_REQUIRED"
            ),
            status_code=error.status_code,
            environment="paper",
            permission_granted=False,
            audit_context={
                "connected_financial_account_id": connected_financial_account_id,
            },
        )
    snapshot = get_current_portfolio(
        platform_account_id,
        connected_financial_account_id,
    )
    policy = get_risk_policy(platform_account_id)
    freshness_blocked = (
        snapshot.freshness_status != "fresh"
        or snapshot.reconciliation_status != "reconciled"
        or snapshot.sync_status != "succeeded"
    )
    account_safety_warnings = [
        warning
        for warning in snapshot.warnings
        if warning
        in {
            "ALPACA_ACCOUNT_NOT_ACTIVE",
            "ALPACA_TRADING_BLOCKED",
            "ALPACA_ACCOUNT_BLOCKED",
        }
    ]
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
    pending_orders = [
        order
        for order in store.list_for_account(platform_account_id)
        if order.paper_order_id != exclude_paper_order_id
        and order.status in {"accepted", "partially_filled"}
        and order.connected_financial_account_id == connected_financial_account_id
    ]
    pending_buy_notional = sum(
        order.notional for order in pending_orders if order.side == "buy"
    )
    symbol_pending_orders = [
        order for order in pending_orders if order.symbol == symbol
    ]
    pending_sell_notional_for_symbol = sum(
        order.notional for order in symbol_pending_orders if order.side == "sell"
    )
    pending_buy_notional_for_symbol = sum(
        order.notional for order in symbol_pending_orders if order.side == "buy"
    )
    available_position = max(0, position_value - pending_sell_notional_for_symbol)
    risk_reason_codes: list[str] = []
    legacy_failure_code: str | None = None
    legacy_reason_codes: list[str] | None = None
    if freshness_blocked:
        legacy_failure_code = "PORTFOLIO_NOT_READY_FOR_MANUAL_ACTION"
        legacy_reason_codes = ["PORTFOLIO_STALE_OR_UNRECONCILED"]
    elif account_safety_warnings:
        legacy_failure_code = "PAPER_ACCOUNT_NOT_READY_FOR_MANUAL_ACTION"
        legacy_reason_codes = account_safety_warnings
    if request.side == "sell" and request.notional > available_position:
        legacy_failure_code = "MANUAL_SELL_EXCEEDS_POSITION"
        legacy_reason_codes = ["NO_SHORTING", "POSITION_VALUE_INSUFFICIENT"]
        risk_reason_codes.extend(legacy_reason_codes)
    if request.side == "buy":
        available_cash = snapshot.cash_balance - pending_buy_notional - (
            snapshot.total_equity * policy.cash_buffer_pct / 100
        )
        projected_position = (
            position_value
            - pending_sell_notional_for_symbol
            + pending_buy_notional_for_symbol
            + request.notional
        )
        max_position = snapshot.total_equity * policy.max_single_position_pct / 100
        if request.notional > available_cash:
            legacy_failure_code = "MANUAL_BUY_EXCEEDS_CASH_BUFFER"
            legacy_reason_codes = ["CASH_BUFFER_LIMIT"]
            risk_reason_codes.extend(legacy_reason_codes)
        if projected_position > max_position:
            legacy_failure_code = "MANUAL_BUY_EXCEEDS_POSITION_LIMIT"
            legacy_reason_codes = ["MAX_SINGLE_POSITION_LIMIT"]
            risk_reason_codes.extend(legacy_reason_codes)
    policy_decision = evaluate_execution_policy(
        ExecutionPolicyContext(
            action="manual_order",
            platform_account_id=platform_account_id,
            kill_switch=get_platform_account(platform_account_id).kill_switch,
            available_capabilities=tuple(connected_account.capabilities),
            required_capabilities=("order_submit", "paper_trading"),
            freshness_status=snapshot.freshness_status,
            reconciliation_status=snapshot.reconciliation_status,
            sync_status=snapshot.sync_status,
            permission_granted=not account_safety_warnings,
            environment="paper",
            risk_allowed=not risk_reason_codes,
            risk_reason_codes=tuple(risk_reason_codes),
            audit_context={
                "connected_financial_account_id": connected_financial_account_id,
                "symbol": symbol,
                "side": request.side,
            },
        )
    )
    if not policy_decision.allowed:
        _record_manual_policy_audit(
            platform_account_id=platform_account_id,
            object_id=f"manual-action-{request.idempotency_key}",
            decision=policy_decision,
        )
        raise HTTPException(
            status_code=(
                422
                if legacy_failure_code
                in {
                    "MANUAL_SELL_EXCEEDS_POSITION",
                    "MANUAL_BUY_EXCEEDS_CASH_BUFFER",
                    "MANUAL_BUY_EXCEEDS_POSITION_LIMIT",
                }
                else status.HTTP_409_CONFLICT
            ),
            detail={
                "code": policy_decision.reason_code,
                "reason_codes": list(policy_decision.reason_codes),
                "legacy_code": legacy_failure_code,
                "legacy_reason_codes": legacy_reason_codes or [],
                "policy_version": policy_decision.policy_version,
                "evaluated_inputs": dict(policy_decision.evaluated_inputs),
                "audit_evidence": [
                    dict(item) for item in policy_decision.audit_evidence
                ],
                "audit_evidence_fingerprint": (
                    policy_decision.audit_evidence_fingerprint
                ),
            },
        )
    return symbol, policy_decision


def create_manual_paper_order(
    platform_account_id: str,
    request: ManualPaperOrderRequest,
    *,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    gateway: PaperOrdersGateway | None = None,
) -> PaperOrderResponse:
    if request.environment == "live":
        _raise_manual_policy_block(
            platform_account_id,
            idempotency_key=request.idempotency_key,
            legacy_code="LIVE_EXECUTION_DISABLED",
            status_code=status.HTTP_409_CONFLICT,
            environment="live",
            permission_granted=True,
            message="Live execution is disabled. Submit a paper action instead.",
        )
    active_store = store or default_paper_order_store()
    active_recovery_store = recovery_store or default_paper_order_recovery_store()
    with _account_lock(active_store, platform_account_id):
        _enforce_manual_kill_switch(
            platform_account_id,
            idempotency_key=request.idempotency_key,
        )
        client_order_id = _manual_client_order_id(
            platform_account_id,
            request.idempotency_key,
        )
        existing = active_store.get_by_client_order_id(
            platform_account_id,
            client_order_id,
        )
        if existing is not None:
            return existing

        symbol, policy_decision = _validate_manual_risk(
            request,
            platform_account_id,
            connected_financial_account_id=request.connected_financial_account_id,
            store=active_store,
        )
        active_gateway = gateway or AccountPaperOrdersGateway(
            platform_account_id,
            request.connected_financial_account_id,
        )
        _enforce_manual_kill_switch(
            platform_account_id,
            idempotency_key=request.idempotency_key,
        )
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
        try:
            record_audit_event(
                platform_account_id=platform_account_id,
                actor_type="user",
                actor_id=actor_user_id,
                action="paper_order.submitted",
                object_type="paper_order",
                object_id=order.paper_order_id,
                reason_codes=["MANUAL_OVERRIDE_CONFIRMED", "PAPER_MODE"],
                reason=request.reason,
                evidence_fingerprint=policy_decision.audit_evidence_fingerprint,
                policy_version=policy_decision.policy_version,
                policy_evaluated_inputs=policy_decision.evaluated_inputs,
                policy_audit_evidence=policy_decision.audit_evidence,
                occurred_at=submitted_at,
            )
        except Exception:
            try:
                cancelled_record, cancel_metadata = active_gateway.cancel_order(
                    order.client_order_id,
                    mode="paper",
                )
                active_store.upsert(
                    order.model_copy(
                        update={
                            "status": cancelled_record.status,
                            "filled": PaperOrderFillResponse(
                                filled_quantity=cancelled_record.filled_quantity,
                                average_fill_price=cancelled_record.filled_average_price,
                                filled_at=cancelled_record.filled_at,
                            ),
                            "provider_request_metadata": [
                                *order.provider_request_metadata,
                                cancel_metadata,
                            ],
                            "reconciled_at": _timestamp(),
                        }
                    )
                )
            except Exception as cancel_error:
                create_paper_order_recovery(
                    order,
                    failure_reason=(
                        "AUDIT_PERSISTENCE_FAILED_AND_PROVIDER_CANCELLATION_FAILED"
                    ),
                    reason_codes=[
                        "AUDIT_PERSISTENCE_FAILED",
                        "PAPER_ORDER_CANCELLATION_FAILED",
                    ],
                    source_id=metadata.request_id,
                    source_timestamp=metadata.requested_at,
                    recovery_store=active_recovery_store,
                )
                raise RuntimeError(
                    "paper order audit failed and provider cancellation failed"
                ) from cancel_error
            raise
        return order


def _get_account_order(
    platform_account_id: str,
    paper_order_id: str,
    store: PaperOrderRepository,
) -> PaperOrderResponse:
    order = store.get_by_paper_order_id(platform_account_id, paper_order_id)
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
    with _account_lock(active_store, platform_account_id):
        order = _get_account_order(platform_account_id, paper_order_id, active_store)
        _paper_connected_account(
            platform_account_id,
            order.connected_financial_account_id,
            idempotency_key=request.idempotency_key,
        )
        existing = _action_result(
            order,
            platform_account_id=platform_account_id,
            action="cancel",
            idempotency_key=request.idempotency_key,
            store=active_store,
        )
        if existing is not None:
            return existing
        if order.status not in {"accepted", "partially_filled"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "PAPER_ORDER_NOT_CANCELLABLE", "status": order.status},
            )
        active_gateway = gateway or AccountPaperOrdersGateway(
            platform_account_id,
            order.connected_financial_account_id,
        )
        action_record = _action_record(
            order,
            action="cancel",
            idempotency_key=request.idempotency_key,
        )
        if action_record is None:
            action_record = PaperOrderActionRecord(
                action="cancel",
                idempotency_key=request.idempotency_key,
                result_paper_order_id=order.paper_order_id,
                phase="started",
            )
            active_store.upsert(_with_action_record(order, action_record))
            active_store.checkpoint()
        record, metadata = active_gateway.fetch_order(
            order.client_order_id,
            mode="paper",
        )
        metadata_items = [metadata]
        if record.status != "cancelled":
            _enforce_manual_kill_switch(
                platform_account_id,
                idempotency_key=request.idempotency_key,
            )
            record, cancel_metadata = active_gateway.cancel_order(
                order.client_order_id,
                mode="paper",
            )
            metadata_items.append(cancel_metadata)
        completed_at = _timestamp()
        updated = order.model_copy(
            update={
                "status": record.status,
                "provider_request_metadata": [
                    *order.provider_request_metadata,
                    *metadata_items,
                ],
                "reconciled_at": completed_at,
            }
        )
        updated = _with_action_record(
            updated,
            action_record.model_copy(
                update={"phase": "completed", "completed_at": completed_at}
            ),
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


def _replacement_order_from_provider(
    source_order: PaperOrderResponse,
    provider_order: object,
    *,
    replacement_client_order_id: str,
    symbol: str,
    side: Literal["buy", "sell"],
    notional: float,
    actor_user_id: str,
    reason: str,
    provider_metadata: list[object],
) -> PaperOrderResponse:
    return source_order.model_copy(
        update={
            "paper_order_id": f"po-{replacement_client_order_id}",
            "client_order_id": replacement_client_order_id,
            "provider_order_id": provider_order.provider_order_id,
            "symbol": symbol,
            "side": side,
            "notional": notional,
            "status": provider_order.status,
            "filled": PaperOrderFillResponse(
                filled_quantity=provider_order.filled_quantity,
                average_fill_price=provider_order.filled_average_price,
                filled_at=provider_order.filled_at,
            ),
            "approval": {
                "approval_id": f"replace-{replacement_client_order_id}",
                "approver_user_id": actor_user_id,
                "approved_at": provider_order.submitted_at,
            },
            "provider_request_metadata": [
                *source_order.provider_request_metadata,
                *provider_metadata,
            ],
            "submitted_at": provider_order.submitted_at,
            "reconciled_at": None,
            "manual_reason": reason,
            "action_history": [],
        }
    )


def replace_paper_order(
    platform_account_id: str,
    paper_order_id: str,
    request: PaperOrderReplaceRequest,
    *,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    recovery_store: PaperOrderRecoveryRepository | None = None,
    gateway: PaperOrdersGateway | None = None,
) -> PaperOrderResponse:
    active_store = store or default_paper_order_store()
    active_recovery_store = recovery_store or default_paper_order_recovery_store()
    replacement_client_order_id = _manual_client_order_id(
        platform_account_id,
        f"replace:{paper_order_id}:{request.idempotency_key}",
    )
    with _account_lock(active_store, platform_account_id):
        order = _get_account_order(platform_account_id, paper_order_id, active_store)
        _paper_connected_account(
            platform_account_id,
            order.connected_financial_account_id,
            idempotency_key=request.idempotency_key,
        )
        existing = _action_result(
            order,
            platform_account_id=platform_account_id,
            action="replace",
            idempotency_key=request.idempotency_key,
            store=active_store,
        )
        if existing is not None:
            return existing
        action_record = _action_record(
            order,
            action="replace",
            idempotency_key=request.idempotency_key,
        )
        if action_record is None:
            if order.status not in {"accepted", "partially_filled"}:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={
                        "code": "PAPER_ORDER_NOT_REPLACEABLE",
                        "status": order.status,
                    },
                )
            _enforce_manual_kill_switch(
                platform_account_id,
                idempotency_key=request.idempotency_key,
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
            symbol, _ = _validate_manual_risk(
                manual_request,
                platform_account_id,
                connected_financial_account_id=order.connected_financial_account_id,
                store=active_store,
                exclude_paper_order_id=order.paper_order_id,
            )
            action_record = PaperOrderActionRecord(
                action="replace",
                idempotency_key=request.idempotency_key,
                result_paper_order_id=f"po-{replacement_client_order_id}",
                symbol=symbol,
                side=request.side,
                notional=request.notional,
                reason=request.reason,
                phase="started",
            )
            active_store.upsert(_with_action_record(order, action_record))
            active_store.checkpoint()
        elif action_record.phase != "started":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "PAPER_ORDER_ACTION_NOT_DURABLE"},
            )
        else:
            normalized_request_symbol = normalize_alpaca_symbol(request.symbol)
            if (
                action_record.symbol != normalized_request_symbol
                or action_record.side != request.side
                or action_record.notional != request.notional
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "PAPER_ORDER_ACTION_IDEMPOTENCY_CONFLICT"},
                )
        if (
            action_record.symbol is None
            or action_record.side is None
            or action_record.notional is None
            or action_record.reason is None
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "PAPER_ORDER_ACTION_CONTEXT_MISSING"},
            )
        active_gateway = gateway or AccountPaperOrdersGateway(
            platform_account_id,
            order.connected_financial_account_id,
        )
        source_record, source_fetch_metadata = active_gateway.fetch_order(
            order.client_order_id,
            mode="paper",
        )
        metadata_items = [source_fetch_metadata]
        replacement_record = None
        try:
            replacement_record, replacement_fetch_metadata = active_gateway.fetch_order(
                replacement_client_order_id,
                mode="paper",
            )
            metadata_items.append(replacement_fetch_metadata)
            if source_record.status != "cancelled":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "PAPER_REPLACEMENT_RECOVERY_CONFLICT"},
                )
        except HTTPException as error:
            if error.status_code != 404:
                raise
        replacement_submission_metadata = None
        if replacement_record is None:
            _enforce_manual_kill_switch(
                platform_account_id,
                idempotency_key=action_record.idempotency_key,
            )
            manual_request = ManualPaperOrderRequest(
                connected_financial_account_id=order.connected_financial_account_id,
                symbol=action_record.symbol,
                side=action_record.side,
                notional=action_record.notional,
                reason=action_record.reason,
                confirmed=True,
                idempotency_key=action_record.idempotency_key,
            )
            _, _ = _validate_manual_risk(
                manual_request,
                platform_account_id,
                connected_financial_account_id=order.connected_financial_account_id,
                store=active_store,
                exclude_paper_order_id=order.paper_order_id,
            )
            if source_record.status != "cancelled":
                _enforce_manual_kill_switch(
                    platform_account_id,
                    idempotency_key=action_record.idempotency_key,
                )
                source_record, cancel_metadata = active_gateway.cancel_order(
                    order.client_order_id,
                    mode="paper",
                )
                metadata_items.append(cancel_metadata)
            _enforce_manual_kill_switch(
                platform_account_id,
                idempotency_key=action_record.idempotency_key,
            )
            record, submit_metadata = active_gateway.submit_order(
                client_order_id=replacement_client_order_id,
                symbol=action_record.symbol,
                side=action_record.side,
                notional=action_record.notional,
                mode="paper",
            )
            metadata_items.append(submit_metadata)
            replacement_submission_metadata = submit_metadata
        else:
            record = replacement_record
        completed_at = _timestamp()
        replacement = _replacement_order_from_provider(
            order,
            record,
            replacement_client_order_id=replacement_client_order_id,
            symbol=action_record.symbol,
            side=action_record.side,
            notional=action_record.notional,
            actor_user_id=actor_user_id,
            reason=action_record.reason,
            provider_metadata=metadata_items,
        )
        updated_source = order.model_copy(
            update={
                "status": source_record.status,
                "provider_request_metadata": [
                    *order.provider_request_metadata,
                    *metadata_items,
                ],
                "reconciled_at": completed_at,
            }
        )
        updated_source = _with_action_record(
            updated_source,
            action_record.model_copy(
                update={"phase": "completed", "completed_at": completed_at}
            ),
        )
        active_store.upsert(updated_source)
        active_store.upsert(replacement)
        try:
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
        except Exception:
            try:
                cancelled_record, cancel_metadata = active_gateway.cancel_order(
                    replacement.client_order_id,
                    mode="paper",
                )
                active_store.upsert(
                    replacement.model_copy(
                        update={
                            "status": cancelled_record.status,
                            "filled": PaperOrderFillResponse(
                                filled_quantity=cancelled_record.filled_quantity,
                                average_fill_price=cancelled_record.filled_average_price,
                                filled_at=cancelled_record.filled_at,
                            ),
                            "provider_request_metadata": [
                                *replacement.provider_request_metadata,
                                cancel_metadata,
                            ],
                            "reconciled_at": _timestamp(),
                        }
                    )
                )
            except Exception as cancel_error:
                recovery_metadata = (
                    replacement_submission_metadata or metadata_items[-1]
                )
                create_paper_order_recovery(
                    replacement,
                    failure_reason=(
                        "AUDIT_PERSISTENCE_FAILED_AND_PROVIDER_CANCELLATION_FAILED"
                    ),
                    reason_codes=[
                        "AUDIT_PERSISTENCE_FAILED",
                        "PAPER_ORDER_CANCELLATION_FAILED",
                    ],
                    source_id=recovery_metadata.request_id,
                    source_timestamp=recovery_metadata.requested_at,
                    recovery_store=active_recovery_store,
                )
                raise RuntimeError(
                    "paper order audit failed and provider cancellation failed"
                ) from cancel_error
            raise
        return replacement


def update_emergency_stop(
    platform_account_id: str,
    request: EmergencyStopRequest,
    *,
    actor_user_id: str,
    store: PaperOrderRepository | None = None,
    notification_producer: SystemNotificationProducer | None = None,
) -> ExecutionControlsResponse:
    active_store = store or default_paper_order_store()
    with _account_lock(active_store, platform_account_id):
        account = set_platform_account_kill_switch(
            platform_account_id,
            armed=request.armed,
        )
    reason_codes = ["EMERGENCY_STOP_UPDATED"]
    if request.test_run_id is not None:
        reason_codes.extend(
            [
                "EMERGENCY_STOP_TEST_PASSED",
                "ROLLBACK_TEST_PASSED",
                "INCIDENT_RESPONSE_TESTED",
            ]
        )
    occurred_at = _timestamp()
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
        reason_codes=reason_codes,
        reason=request.reason,
        test_run_id=request.test_run_id,
        occurred_at=occurred_at,
    )
    if request.armed:
        emit_user_system_notification(
            platform_account_id=platform_account_id,
            recipient_user_id=actor_user_id,
            category="security",
            notification_type="kill_switch.activated",
            dedupe_key=f"kill-switch:{platform_account_id}:{occurred_at}",
            title="Emergency stop activated",
            body=request.reason,
            producer=notification_producer,
        )
    return get_execution_controls(account.id)
