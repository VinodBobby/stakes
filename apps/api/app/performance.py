from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime

from app.audit_events import AuditEventRepository, list_audit_events
from app.identity import get_platform_account
from app.paper_orders import PaperOrderRepository, list_paper_orders
from app.portfolio import PortfolioSnapshotRepository, list_portfolio_snapshots
from app.schemas import (
    AuditEventResponse,
    PerformanceAttributionResponse,
    PerformanceAttributionRowResponse,
    PerformanceAuditCoverageResponse,
    PerformanceSourceResponse,
    PortfolioSnapshotResponse,
)

_FRESHNESS_RANK = {
    "fresh": 0,
    "stale": 1,
    "incomplete": 2,
    "missing": 3,
}


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _snapshot_timestamp(snapshot: PortfolioSnapshotResponse) -> str:
    return snapshot.sync_started_at or snapshot.as_of


def _worse_status(*statuses: str) -> str:
    return max(statuses, key=lambda status: _FRESHNESS_RANK[status])


def _row_status(status: str, *, limitations: list[str]) -> str:
    if status == "missing":
        return "unavailable"
    return "complete" if not limitations else "partial"


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _position_unrealized_pnl(
    *,
    quantity: float | None,
    average_entry_price: float | None,
    market_value: float,
) -> tuple[float | None, float | None]:
    if (
        quantity is None
        or quantity <= 0
        or average_entry_price is None
        or average_entry_price <= 0
    ):
        return None, None
    cost_basis = quantity * average_entry_price
    pnl = round(market_value - cost_basis, 2)
    return pnl, round(pnl / cost_basis * 100, 2)


def _order_status(order) -> str:
    if order.reconciled_at is not None:
        return "fresh"
    return "incomplete"


def _order_timestamp(order) -> str:
    return order.submitted_at


def _within_period(
    value: str,
    *,
    period_start: str | None,
    period_end: str | None,
) -> bool:
    if period_start is None or period_end is None:
        return False
    timestamp = _parse_timestamp(value)
    return _parse_timestamp(period_start) <= timestamp <= _parse_timestamp(period_end)


def _period_for_account(
    snapshot: PortfolioSnapshotResponse,
    previous: PortfolioSnapshotResponse | None,
) -> tuple[str | None, str | None]:
    return (
        snapshot.performance.period_start or (previous.as_of if previous else None),
        snapshot.performance.period_end or snapshot.as_of,
    )


def _audit_coverage(
    events: list[AuditEventResponse],
    orders,
) -> PerformanceAuditCoverageResponse:
    recommendation_actions = {"decision.evaluated", "order_preview.created"}
    approval_actions = {"paper_order.approved"}
    risk_actions = {
        "decision.evaluated",
        "risk.override_created",
        "prediction_market.risk_evaluated",
    }
    aggregate_order_actions = {
        "paper_order.submitted",
        "paper_order.cancelled",
        "paper_order.replaced",
    }
    fill_actions = {"paper_order.reconciled"}
    operator_actions = {
        "paper_order.cancelled",
        "paper_order.replaced",
        "execution.emergency_stop_armed",
        "execution.emergency_stop_released",
    }
    missing_event_types: list[str] = []
    missing_object_ids: list[str] = []
    checks = (
        ("recommendation", recommendation_actions),
        ("approval", approval_actions),
        ("risk decision", risk_actions),
        ("order", aggregate_order_actions),
        ("fill", fill_actions),
        ("override", {"risk.override_created"}),
        ("operator action", operator_actions),
    )
    for label, actions in checks:
        if not any(event.action in actions for event in events):
            missing_event_types.append(label)
    for order in orders:
        observed_actions = {
            event.action
            for event in events
            if event.object_type == "paper_order"
            and event.object_id == order.paper_order_id
        }
        required_actions = {"paper_order.approved", "paper_order.submitted"}
        if order.reconciled_at is not None:
            required_actions.add("paper_order.reconciled")
        missing_object_ids.extend(
            f"{order.paper_order_id}:{action}"
            for action in sorted(required_actions - observed_actions)
        )

    return PerformanceAuditCoverageResponse(
        event_count=len(events),
        recommendation_count=sum(
            event.action in recommendation_actions for event in events
        ),
        approval_count=sum(event.action in approval_actions for event in events),
        risk_decision_count=sum(event.action in risk_actions for event in events),
        order_count=sum(
            event.action in aggregate_order_actions for event in events
        ),
        fill_count=sum(event.action in fill_actions for event in events),
        override_count=sum(
            event.action == "risk.override_created" for event in events
        ),
        operator_action_count=sum(
            event.action in operator_actions for event in events
        ),
        missing_event_types=missing_event_types,
        missing_object_ids=missing_object_ids,
    )


def _account_rows(
    latest_by_account: dict[
        str, tuple[PortfolioSnapshotResponse, PortfolioSnapshotResponse | None]
    ],
    orders,
    periods_by_account: dict[str, tuple[str | None, str | None]],
) -> tuple[
    list[PerformanceAttributionRowResponse],
    list[PerformanceAttributionRowResponse],
    list[PerformanceSourceResponse],
    list[str],
]:
    account_rows: list[PerformanceAttributionRowResponse] = []
    position_rows: list[PerformanceAttributionRowResponse] = []
    sources: list[PerformanceSourceResponse] = []
    limitations: list[str] = []
    orders_by_account: dict[str, list] = defaultdict(list)
    for order in orders:
        account_id = order.connected_financial_account_id
        period_start, period_end = periods_by_account.get(account_id, (None, None))
        if _within_period(
            _order_timestamp(order),
            period_start=period_start,
            period_end=period_end or None,
        ):
            orders_by_account[account_id].append(order)

    for account_id, (snapshot, previous) in latest_by_account.items():
        account_orders = orders_by_account.get(account_id, [])
        account_limitations = [
            "REALIZED_PNL_REQUIRES_LOT_HISTORY",
            "CASH_FLOW_LEDGER_NOT_AVAILABLE",
            "FEES_NOT_REPORTED",
        ]
        period_start, period_end = periods_by_account[account_id]
        if period_start is None or period_end is None:
            account_limitations.append("ORDER_PERIOD_FILTER_UNAVAILABLE")
        baseline_equity: float | None = None
        observed_equity_change = snapshot.performance.period_change
        if observed_equity_change is not None:
            baseline_equity = snapshot.total_equity - observed_equity_change
        elif previous is not None:
            baseline_equity = previous.total_equity
            observed_equity_change = round(
                snapshot.total_equity - previous.total_equity, 2
            )
        if baseline_equity is None:
            account_limitations.append("PERFORMANCE_BASELINE_UNAVAILABLE")

        account_unrealized_values: list[float] = []
        account_unrealized_known = True
        account_source_ids = [snapshot.id]
        account_source_times = [snapshot.as_of]
        if previous is not None:
            account_source_ids.insert(0, previous.id)
            account_source_times.insert(0, previous.as_of)
            sources.append(
                PerformanceSourceResponse(
                    source_id=previous.id,
                    source_type="portfolio_snapshot",
                    connected_financial_account_id=account_id,
                    recorded_at=previous.as_of,
                    data_status=previous.freshness_status,
                )
            )
        for order in account_orders:
            account_source_ids.append(order.paper_order_id)
            account_source_times.append(_order_timestamp(order))
        sources.append(
            PerformanceSourceResponse(
                source_id=snapshot.id,
                source_type="portfolio_snapshot",
                connected_financial_account_id=account_id,
                recorded_at=snapshot.as_of,
                data_status=snapshot.freshness_status,
            )
        )
        for order in account_orders:
            sources.append(
                PerformanceSourceResponse(
                    source_id=order.paper_order_id,
                    source_type="paper_order",
                    connected_financial_account_id=account_id,
                    recorded_at=_order_timestamp(order),
                    data_status=_order_status(order),
                )
            )

        for holding in snapshot.holdings:
            if holding.holding_type != "stock":
                continue
            unrealized_pnl, unrealized_pnl_pct = _position_unrealized_pnl(
                quantity=holding.quantity,
                average_entry_price=holding.average_entry_price,
                market_value=holding.market_value,
            )
            position_limitations = [
                "REALIZED_PNL_REQUIRES_LOT_HISTORY",
                "CASH_FLOW_LEDGER_NOT_AVAILABLE",
                "FEES_NOT_REPORTED",
            ]
            if unrealized_pnl is None:
                position_limitations.append("POSITION_COST_BASIS_UNAVAILABLE")
                account_unrealized_known = False
            else:
                account_unrealized_values.append(unrealized_pnl)
            position_rows.append(
                PerformanceAttributionRowResponse(
                    attribution_type="position",
                    id=f"position:{account_id}:{holding.symbol}",
                    label=f"{holding.symbol} · {account_id}",
                    connected_financial_account_id=account_id,
                    symbol=holding.symbol,
                    quantity=holding.quantity,
                    market_value=holding.market_value,
                    allocation_pct=holding.allocation_pct,
                    unrealized_pnl=unrealized_pnl,
                    net_pnl=None,
                    net_pnl_pct=unrealized_pnl_pct,
                    data_status=_worse_status(
                        snapshot.freshness_status, holding.data_status
                    ),
                    attribution_status=_row_status(
                        _worse_status(snapshot.freshness_status, holding.data_status),
                        limitations=position_limitations,
                    ),
                    source_ids=[snapshot.id],
                    source_times=[snapshot.as_of],
                    limitations=position_limitations,
                )
            )

        if not account_unrealized_known:
            account_limitations.append("POSITION_COST_BASIS_UNAVAILABLE")
        account_unrealized = (
            round(sum(account_unrealized_values), 2)
            if account_unrealized_known
            else None
        )
        account_status = _worse_status(
            snapshot.freshness_status,
            *(_order_status(order) for order in account_orders),
        )
        account_rows.append(
            PerformanceAttributionRowResponse(
                attribution_type="account",
                id=f"account:{account_id}",
                label=account_id,
                connected_financial_account_id=account_id,
                market_value=snapshot.total_equity,
                allocation_pct=100,
                activity_count=len(account_orders),
                activity_notional=round(
                    sum(order.notional for order in account_orders), 2
                ),
                unrealized_pnl=account_unrealized,
                net_pnl=None,
                net_pnl_pct=(
                    None
                ),
                observed_equity_change=observed_equity_change,
                observed_equity_change_pct=(
                    round(observed_equity_change / baseline_equity * 100, 2)
                    if observed_equity_change is not None and baseline_equity
                    else None
                ),
                data_status=account_status,
                attribution_status=_row_status(
                    account_status,
                    limitations=account_limitations,
                ),
                source_ids=account_source_ids,
                source_times=account_source_times,
                limitations=account_limitations,
            )
        )
        limitations.extend(account_limitations)

    return account_rows, position_rows, sources, limitations


def _strategy_rows(orders) -> tuple[list[PerformanceAttributionRowResponse], list[str]]:
    grouped: dict[str, list] = defaultdict(list)
    for order in orders:
        grouped[order.strategy_id].append(order)
    rows: list[PerformanceAttributionRowResponse] = []
    limitations: list[str] = []
    for strategy_id, strategy_orders in sorted(grouped.items()):
        account_ids = sorted(
            {order.connected_financial_account_id for order in strategy_orders}
        )
        strategy_versions = sorted(
            {order.strategy_version_id for order in strategy_orders}
        )
        data_status = _worse_status(
            *(_order_status(order) for order in strategy_orders)
        )
        row_limitations = [
            "STRATEGY_POSITION_MAPPING_UNAVAILABLE",
            "REALIZED_PNL_REQUIRES_LOT_HISTORY",
            "CASH_FLOW_LEDGER_NOT_AVAILABLE",
            "FEES_NOT_REPORTED",
            "NET_PNL_REQUIRES_COMPONENT_LEDGERS",
        ]
        rows.append(
            PerformanceAttributionRowResponse(
                attribution_type="strategy",
                id=f"strategy:{strategy_id}",
                label=strategy_id,
                connected_financial_account_ids=account_ids,
                strategy_id=strategy_id,
                strategy_version_ids=strategy_versions,
                activity_count=len(strategy_orders),
                activity_notional=round(
                    sum(order.notional for order in strategy_orders), 2
                ),
                data_status=data_status,
                attribution_status="partial",
                source_ids=[order.paper_order_id for order in strategy_orders],
                source_times=[_order_timestamp(order) for order in strategy_orders],
                limitations=row_limitations,
            )
        )
        limitations.extend(row_limitations)
    if not rows:
        limitations.append("STRATEGY_ATTRIBUTION_UNAVAILABLE")
    return rows, limitations


def get_performance_attribution(
    platform_account_id: str,
    *,
    snapshot_store: PortfolioSnapshotRepository | None = None,
    order_store: PaperOrderRepository | None = None,
    audit_store: AuditEventRepository | None = None,
) -> PerformanceAttributionResponse:
    get_platform_account(platform_account_id)
    snapshots = list_portfolio_snapshots(
        platform_account_id,
        store=snapshot_store,
        include_sample=snapshot_store is None,
    )
    orders = list_paper_orders(platform_account_id, store=order_store)

    grouped_snapshots: dict[str, list[PortfolioSnapshotResponse]] = defaultdict(list)
    for snapshot in snapshots:
        grouped_snapshots[snapshot.connected_financial_account_id].append(snapshot)
    latest_by_account: dict[
        str, tuple[PortfolioSnapshotResponse, PortfolioSnapshotResponse | None]
    ] = {}
    for account_id, account_snapshots in grouped_snapshots.items():
        ordered = sorted(
            account_snapshots,
            key=lambda snapshot: _parse_timestamp(_snapshot_timestamp(snapshot)),
            reverse=True,
        )
        latest_by_account[account_id] = (
            ordered[0],
            ordered[1] if len(ordered) > 1 else None,
        )

    account_periods_by_account = {
        account_id: _period_for_account(snapshot, previous)
        for account_id, (snapshot, previous) in latest_by_account.items()
    }
    period_pairs = [
        period
        for period in account_periods_by_account.values()
        if period[0] is not None and period[1] is not None
    ]
    all_periods_bounded = (
        bool(account_periods_by_account)
        and len(period_pairs) == len(account_periods_by_account)
    )
    period_aligned = (
        all_periods_bounded
        and bool(period_pairs)
        and len(set(period_pairs)) == 1
    )
    period_start = (
        max(period[0] for period in period_pairs)
        if all_periods_bounded
        else None
    )
    period_end = (
        min(period[1] for period in period_pairs)
        if all_periods_bounded
        else None
    )
    limitations: list[str] = []
    if latest_by_account and not period_aligned:
        limitations.append("PERIOD_ALIGNMENT_UNAVAILABLE")
    if period_start is not None and period_end is not None:
        if _parse_timestamp(period_start) >= _parse_timestamp(period_end):
            period_start = None
            period_end = None
            period_aligned = False
            limitations.append("PERIOD_ALIGNMENT_UNAVAILABLE")

    periods_by_account = {
        account_id: (period_start, period_end)
        for account_id in account_periods_by_account
    }
    account_rows, position_rows, sources, account_limitations = _account_rows(
        latest_by_account, orders, periods_by_account
    )
    limitations.extend(account_limitations)
    period_orders = [
        order
        for order in orders
        if order.connected_financial_account_id in periods_by_account
        and _within_period(
            _order_timestamp(order),
            period_start=period_start,
            period_end=period_end,
        )
    ]
    strategy_rows, strategy_limitations = _strategy_rows(period_orders)
    limitations.extend(strategy_limitations)

    audits = list_audit_events(platform_account_id, store=audit_store)
    if period_start is not None and period_end is not None:
        audits = [
            event
            for event in audits
            if _within_period(
                event.occurred_at,
                period_start=period_start,
                period_end=period_end,
            )
        ]
    elif latest_by_account:
        limitations.append("AUDIT_PERIOD_FILTER_UNAVAILABLE")

    observed_changes = [row.observed_equity_change for row in account_rows]
    account_unrealized = [row.unrealized_pnl for row in account_rows]
    total_equity = round(sum(row.market_value or 0 for row in account_rows), 2)
    observed_equity_change = (
        round(sum(value for value in observed_changes if value is not None), 2)
        if period_aligned
        and observed_changes
        and all(value is not None for value in observed_changes)
        else None
    )
    unrealized_pnl = (
        round(sum(value for value in account_unrealized if value is not None), 2)
        if account_unrealized
        and all(value is not None for value in account_unrealized)
        else None
    )
    baseline_equity = (
        total_equity - observed_equity_change
        if observed_equity_change is not None
        else None
    )
    freshness_status = (
        _worse_status(*(row.data_status for row in account_rows))
        if account_rows
        else "missing"
    )
    if not account_rows:
        limitations.append("PORTFOLIO_SNAPSHOT_UNAVAILABLE")
    if observed_equity_change is None and account_rows:
        limitations.append("OBSERVED_EQUITY_CHANGE_UNAVAILABLE")
    limitations.append("NET_PNL_REQUIRES_COMPONENT_LEDGERS")
    coverage = _audit_coverage(audits, period_orders)
    limitations.extend(
        f"AUDIT_{event_type.upper().replace(' ', '_')}_NOT_RECORDED"
        for event_type in coverage.missing_event_types
    )
    limitations = _unique(limitations)
    attribution_status = "complete" if not limitations else "partial"
    return PerformanceAttributionResponse(
        platform_account_id=platform_account_id,
        period_start=period_start,
        period_end=period_end,
        generated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        total_equity=total_equity,
        realized_pnl=None,
        unrealized_pnl=unrealized_pnl,
        cash_flows=None,
        fees=None,
        net_pnl=None,
        net_pnl_pct=(
            None
        ),
        observed_equity_change=observed_equity_change,
        observed_equity_change_pct=(
            round(observed_equity_change / baseline_equity * 100, 2)
            if observed_equity_change is not None and baseline_equity
            else None
        ),
        freshness_status=freshness_status,  # type: ignore[arg-type]
        attribution_status=attribution_status,  # type: ignore[arg-type]
        account_attributions=account_rows,
        strategy_attributions=strategy_rows,
        position_attributions=position_rows,
        source_data=sources,
        audit_coverage=coverage,
        audit_events=audits,
        limitations=limitations,
    )
