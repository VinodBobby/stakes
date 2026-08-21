from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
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
    if order.reconciled_at is None:
        return "incomplete"
    if (
        order.status in {"filled", "partially_filled"}
        and order.filled.filled_at is None
    ):
        return "incomplete"
    return "fresh"


def _order_timestamp(order) -> str:
    return order.submitted_at


def _fill_timestamp(order) -> str | None:
    return order.filled.filled_at


def _event_timestamp(order) -> str:
    return _fill_timestamp(order) or _order_timestamp(order)


def _filled_quantity(order) -> float:
    quantity = order.filled.filled_quantity
    return quantity if quantity > 0 else 0.0


def _fill_price(order) -> float | None:
    price = order.filled.average_fill_price
    return price if price is not None and price > 0 else None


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


@dataclass
class _Lot:
    quantity: float
    price: float
    strategy_id: str
    strategy_version_id: str
    source_id: str


@dataclass
class _ComponentLedger:
    realized_by_account: dict[str, float]
    realized_by_symbol: dict[tuple[str, str], float]
    realized_by_strategy: dict[str, float]
    realized_unknown_accounts: set[str]
    realized_unknown_symbols: set[tuple[str, str]]
    realized_unknown_strategies: set[str]
    incomplete_accounts: set[str]
    incomplete_symbols: set[tuple[str, str]]
    incomplete_strategies: set[str]
    open_lots: dict[tuple[str, str], list[_Lot]]


def _is_reconciled_fill(order) -> bool:
    return (
        order.reconciled_at is not None
        and order.filled.filled_at is not None
        and _filled_quantity(order) > 0
        and _fill_price(order) is not None
        and order.status in {"filled", "partially_filled"}
    )


def _evaluation_timestamp(order) -> str:
    """Use the fill time for financial attribution, or submission time otherwise."""
    return _event_timestamp(order)


def _order_is_before_period_end(
    order,
    periods_by_account: dict[str, tuple[str | None, str | None]],
) -> bool:
    period_start, period_end = periods_by_account.get(
        order.connected_financial_account_id,
        (None, None),
    )
    return (
        period_start is not None
        and period_end is not None
        and _parse_timestamp(
        _evaluation_timestamp(order)
        ) <= _parse_timestamp(period_end)
    )


def _build_component_ledger(
    orders,
    periods_by_account: dict[str, tuple[str | None, str | None]],
) -> _ComponentLedger:
    orders_by_account: dict[str, list] = defaultdict(list)
    for order in orders:
        orders_by_account[order.connected_financial_account_id].append(order)

    realized_by_account: dict[str, float] = defaultdict(float)
    realized_by_symbol: dict[tuple[str, str], float] = defaultdict(float)
    realized_by_strategy: dict[str, float] = defaultdict(float)
    realized_unknown_accounts: set[str] = set()
    realized_unknown_symbols: set[tuple[str, str]] = set()
    realized_unknown_strategies: set[str] = set()
    incomplete_accounts: set[str] = set()
    incomplete_symbols: set[tuple[str, str]] = set()
    incomplete_strategies: set[str] = set()
    open_lots: dict[tuple[str, str], list[_Lot]] = {}

    for account_id, account_orders in orders_by_account.items():
        period_start, period_end = periods_by_account.get(account_id, (None, None))
        ordered = sorted(
            account_orders,
            key=lambda order: _parse_timestamp(_event_timestamp(order)),
        )
        lots_by_symbol: dict[str, list[_Lot]] = defaultdict(list)
        for order in ordered:
            fill_time = _parse_timestamp(_event_timestamp(order))
            if period_end is not None and fill_time > _parse_timestamp(period_end):
                continue
            if (
                order.reconciled_at is not None
                and order.status in {"filled", "partially_filled"}
                and order.filled.filled_at is None
            ):
                incomplete_accounts.add(account_id)
                incomplete_symbols.add((account_id, order.symbol.upper()))
                incomplete_strategies.add(order.strategy_id)
                continue
            if not _is_reconciled_fill(order):
                if (
                    order.status in {"filled", "partially_filled"}
                    and _within_period(
                        _evaluation_timestamp(order),
                        period_start=period_start,
                        period_end=period_end,
                    )
                ):
                    realized_unknown_accounts.add(account_id)
                    realized_unknown_symbols.add(
                        (account_id, order.symbol.upper())
                    )
                    realized_unknown_strategies.add(order.strategy_id)
                continue

            quantity = _filled_quantity(order)
            price = _fill_price(order)
            if price is None:
                continue
            symbol = order.symbol.upper()
            if order.side == "buy":
                lots_by_symbol[symbol].append(
                    _Lot(
                        quantity=quantity,
                        price=price,
                        strategy_id=order.strategy_id,
                        strategy_version_id=order.strategy_version_id,
                        source_id=order.paper_order_id,
                    )
                )
                continue

            remaining = quantity
            sell_in_period = _within_period(
                _evaluation_timestamp(order),
                period_start=period_start,
                period_end=period_end,
            )
            while remaining > 0 and lots_by_symbol[symbol]:
                lot = lots_by_symbol[symbol][0]
                matched = min(remaining, lot.quantity)
                if sell_in_period:
                    realized = round((price - lot.price) * matched, 2)
                    realized_by_account[account_id] += realized
                    realized_by_symbol[(account_id, symbol)] += realized
                    # Realized P&L follows the originating FIFO lot strategy.
                    realized_by_strategy[lot.strategy_id] += realized
                remaining = round(remaining - matched, 10)
                lot.quantity = round(lot.quantity - matched, 10)
                if lot.quantity <= 0:
                    lots_by_symbol[symbol].pop(0)
            if remaining > 0 and sell_in_period:
                realized_unknown_accounts.add(account_id)
                realized_unknown_symbols.add((account_id, symbol))
                realized_unknown_strategies.add(order.strategy_id)

        for symbol, lots in lots_by_symbol.items():
            remaining_lots = [lot for lot in lots if lot.quantity > 0]
            if remaining_lots:
                open_lots[(account_id, symbol)] = remaining_lots

    return _ComponentLedger(
        realized_by_account=dict(realized_by_account),
        realized_by_symbol=dict(realized_by_symbol),
        realized_by_strategy=dict(realized_by_strategy),
        realized_unknown_accounts=realized_unknown_accounts,
        realized_unknown_symbols=realized_unknown_symbols,
        realized_unknown_strategies=realized_unknown_strategies,
        incomplete_accounts=incomplete_accounts,
        incomplete_symbols=incomplete_symbols,
        incomplete_strategies=incomplete_strategies,
        open_lots=open_lots,
    )


def _fees_for_orders(orders, snapshot) -> tuple[float | None, list[str]]:
    if snapshot.performance.fees is not None:
        return round(snapshot.performance.fees, 2), []
    filled_orders = [order for order in orders if _is_reconciled_fill(order)]
    if not filled_orders:
        return None, ["FEES_NOT_REPORTED"]
    if any(order.fees is None for order in filled_orders):
        return None, ["FEES_NOT_REPORTED"]
    return round(sum(order.fees or 0 for order in filled_orders), 2), []


def _net_pnl(
    *,
    realized: float | None,
    unrealized: float | None,
    cash_flows: float | None,
    fees: float | None,
    other_adjustments: float | None,
    baseline_equity: float | None,
) -> tuple[float | None, float | None]:
    if any(
        value is None
        for value in (
            realized,
            unrealized,
            cash_flows,
            fees,
            other_adjustments,
        )
    ):
        return None, None
    # Cash flows are signed external account movements. Deposits increase
    # equity but are excluded from investment return; withdrawals are negative.
    net = round(
        realized + unrealized - cash_flows - fees + other_adjustments,
        2,
    )
    return net, round(net / baseline_equity * 100, 2) if baseline_equity else None


def _source(
    *,
    source_id: str,
    source_type: str,
    account_id: str | None,
    recorded_at: str,
    data_status: str,
    period: tuple[str | None, str | None],
) -> PerformanceSourceResponse:
    return PerformanceSourceResponse(
        source_id=source_id,
        source_type=source_type,  # type: ignore[arg-type]
        connected_financial_account_id=account_id,
        recorded_at=recorded_at,
        data_status=data_status,  # type: ignore[arg-type]
        evaluated_period_start=period[0],
        evaluated_period_end=period[1],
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
    ledger: _ComponentLedger,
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
    source_orders_by_account: dict[str, list] = defaultdict(list)
    for order in orders:
        account_id = order.connected_financial_account_id
        period_start, period_end = periods_by_account.get(account_id, (None, None))
        if _within_period(
            _evaluation_timestamp(order),
            period_start=period_start,
            period_end=period_end,
        ):
            orders_by_account[account_id].append(order)
        if _order_is_before_period_end(order, periods_by_account):
            source_orders_by_account[account_id].append(order)

    for account_id, (snapshot, previous) in latest_by_account.items():
        account_orders = orders_by_account.get(account_id, [])
        source_orders = source_orders_by_account.get(account_id, [])
        period_start, period_end = periods_by_account[account_id]
        account_limitations: list[str] = []
        if period_start is None or period_end is None:
            account_limitations.append("PERFORMANCE_PERIOD_UNAVAILABLE")
            account_limitations.append("ORDER_PERIOD_FILTER_UNAVAILABLE")
        if account_id in ledger.incomplete_accounts:
            account_limitations.append("ORDER_FILL_TIME_UNAVAILABLE")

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

        account_source_ids = [snapshot.id]
        account_source_times = [snapshot.as_of]
        if previous is not None:
            account_source_ids.insert(0, previous.id)
            account_source_times.insert(0, previous.as_of)
            sources.append(
                _source(
                    source_id=previous.id,
                    source_type="portfolio_snapshot",
                    account_id=account_id,
                    recorded_at=previous.as_of,
                    data_status=previous.freshness_status,
                    period=(period_start, period_end),
                )
            )
        for order in source_orders:
            account_source_ids.append(order.paper_order_id)
            account_source_times.append(_evaluation_timestamp(order))
        sources.append(
            _source(
                source_id=snapshot.id,
                source_type="portfolio_snapshot",
                account_id=account_id,
                recorded_at=snapshot.as_of,
                data_status=snapshot.freshness_status,
                period=(period_start, period_end),
            )
        )
        for order in source_orders:
            sources.append(
                _source(
                    source_id=order.paper_order_id,
                    source_type="paper_order",
                    account_id=account_id,
                    recorded_at=_evaluation_timestamp(order),
                    data_status=_order_status(order),
                    period=(period_start, period_end),
                )
            )

        holdings_by_symbol = {
            holding.symbol.upper(): holding
            for holding in snapshot.holdings
            if holding.holding_type == "stock"
        }
        orders_by_symbol: dict[str, list] = defaultdict(list)
        for order in account_orders:
            orders_by_symbol[order.symbol.upper()].append(order)
        position_symbols = set(holdings_by_symbol) | set(orders_by_symbol)

        account_unrealized_values: list[float] = []
        account_unrealized_known = True
        for symbol, holding in holdings_by_symbol.items():
            unrealized_pnl, unrealized_pnl_pct = _position_unrealized_pnl(
                quantity=holding.quantity,
                average_entry_price=holding.average_entry_price,
                market_value=holding.market_value,
            )
            position_orders = orders_by_symbol.get(symbol, [])
            position_source_orders = [
                order for order in source_orders if order.symbol.upper() == symbol
            ]
            position_limitations: list[str] = []
            if unrealized_pnl is None:
                account_unrealized_known = False
                position_limitations.append("POSITION_COST_BASIS_UNAVAILABLE")
            else:
                account_unrealized_values.append(unrealized_pnl)

            realized = (
                ledger.realized_by_symbol.get((account_id, symbol), 0.0)
                if period_start is not None and period_end is not None
                else None
            )
            if (account_id, symbol) in ledger.realized_unknown_symbols:
                realized = None
                position_limitations.append("REALIZED_PNL_REQUIRES_LOT_HISTORY")
            if (account_id, symbol) in ledger.incomplete_symbols:
                realized = None
                position_limitations.append("ORDER_FILL_TIME_UNAVAILABLE")

            cash_flows = snapshot.performance.cash_flows
            if cash_flows is None:
                position_limitations.append("CASH_FLOW_LEDGER_NOT_AVAILABLE")
            elif cash_flows != 0:
                cash_flows = None
                position_limitations.append("CASH_FLOW_ALLOCATION_UNAVAILABLE")
            fees, fee_limitations = _fees_for_orders(position_orders, snapshot)
            if (
                snapshot.performance.fees is not None
                and (
                    len(position_symbols) != 1
                    or position_orders != account_orders
                    or not account_orders
                )
            ):
                fees = None
                fee_limitations = ["FEES_ALLOCATION_UNAVAILABLE"]
            position_limitations.extend(fee_limitations)
            position_limitations.append("OTHER_ADJUSTMENTS_ALLOCATION_UNAVAILABLE")
            position_net, position_net_pct = _net_pnl(
                realized=realized,
                unrealized=unrealized_pnl,
                cash_flows=cash_flows,
                fees=fees,
                other_adjustments=None,
                baseline_equity=(
                    holding.market_value - unrealized_pnl
                    if unrealized_pnl is not None
                    else None
                ),
            )
            position_status = _worse_status(
                snapshot.freshness_status,
                holding.data_status,
                *(_order_status(order) for order in position_source_orders),
            )
            position_lots = ledger.open_lots.get((account_id, symbol), [])
            position_strategy_ids = sorted({lot.strategy_id for lot in position_lots})
            position_strategy_versions = sorted(
                {lot.strategy_version_id for lot in position_lots}
            )
            position_rows.append(
                PerformanceAttributionRowResponse(
                    attribution_type="position",
                    id=f"position:{account_id}:{symbol}",
                    label=f"{symbol} · {account_id}",
                    connected_financial_account_id=account_id,
                    strategy_id=(
                        position_strategy_ids[0]
                        if len(position_strategy_ids) == 1
                        else None
                    ),
                    strategy_version_ids=position_strategy_versions,
                    symbol=symbol,
                    quantity=holding.quantity,
                    market_value=holding.market_value,
                    allocation_pct=holding.allocation_pct,
                    activity_count=len(position_orders),
                    activity_notional=round(
                        sum(order.notional for order in position_orders), 2
                    ),
                    realized_pnl=realized,
                    unrealized_pnl=unrealized_pnl,
                    cash_flows=cash_flows,
                    fees=fees,
                    net_pnl=position_net,
                    net_pnl_pct=position_net_pct,
                    data_status=position_status,
                    attribution_status=_row_status(
                        position_status,
                        limitations=position_limitations,
                    ),
                    source_ids=[snapshot.id]
                    + [order.paper_order_id for order in position_source_orders],
                    source_times=[snapshot.as_of]
                    + [
                        _evaluation_timestamp(order)
                        for order in position_source_orders
                    ],
                    limitations=_unique(position_limitations),
                )
            )

        for symbol in sorted(set(orders_by_symbol) - set(holdings_by_symbol)):
            position_orders = orders_by_symbol[symbol]
            position_source_orders = [
                order for order in source_orders if order.symbol.upper() == symbol
            ]
            position_limitations: list[str] = []
            realized = (
                ledger.realized_by_symbol.get((account_id, symbol), 0.0)
                if period_start is not None and period_end is not None
                else None
            )
            if (account_id, symbol) in ledger.realized_unknown_symbols:
                realized = None
                position_limitations.append("REALIZED_PNL_REQUIRES_LOT_HISTORY")
            if (account_id, symbol) in ledger.incomplete_symbols:
                realized = None
                position_limitations.append("ORDER_FILL_TIME_UNAVAILABLE")
            cash_flows = 0.0 if snapshot.performance.cash_flows == 0 else None
            if cash_flows is None:
                position_limitations.append("CASH_FLOW_ALLOCATION_UNAVAILABLE")
            fees, fee_limitations = _fees_for_orders(position_orders, snapshot)
            if (
                snapshot.performance.fees is not None
                and (
                    len(position_symbols) != 1
                    or position_orders != account_orders
                    or not account_orders
                )
            ):
                fees = None
                fee_limitations = ["FEES_ALLOCATION_UNAVAILABLE"]
            position_limitations.extend(fee_limitations)
            position_limitations.append("OTHER_ADJUSTMENTS_ALLOCATION_UNAVAILABLE")
            open_lots = ledger.open_lots.get((account_id, symbol), [])
            unrealized = 0.0
            if open_lots:
                unrealized = None
                position_limitations.append("POSITION_MARKET_VALUE_UNAVAILABLE")
            position_net, position_net_pct = _net_pnl(
                realized=realized,
                unrealized=unrealized,
                cash_flows=cash_flows,
                fees=fees,
                other_adjustments=None,
                baseline_equity=None,
            )
            position_status = _worse_status(
                snapshot.freshness_status,
                *(_order_status(order) for order in position_source_orders),
            )
            position_market_value = None if open_lots else 0
            position_allocation_pct = None if open_lots else 0
            position_rows.append(
                PerformanceAttributionRowResponse(
                    attribution_type="position",
                    id=f"position:{account_id}:{symbol}",
                    label=f"{symbol} · {account_id}",
                    connected_financial_account_id=account_id,
                    symbol=symbol,
                    market_value=position_market_value,
                    allocation_pct=position_allocation_pct,
                    activity_count=len(position_orders),
                    activity_notional=round(
                        sum(order.notional for order in position_orders), 2
                    ),
                    realized_pnl=realized,
                    unrealized_pnl=unrealized,
                    cash_flows=cash_flows,
                    fees=fees,
                    net_pnl=position_net,
                    net_pnl_pct=position_net_pct,
                    data_status=position_status,
                    attribution_status=_row_status(
                        position_status,
                        limitations=position_limitations,
                    ),
                    source_ids=[
                        order.paper_order_id for order in position_source_orders
                    ],
                    source_times=[
                        _evaluation_timestamp(order)
                        for order in position_source_orders
                    ],
                    limitations=_unique(position_limitations),
                )
            )

        missing_open_lot_symbols = {
            symbol
            for (open_account_id, symbol), lots in ledger.open_lots.items()
            if open_account_id == account_id and lots
        } - set(holdings_by_symbol)
        if missing_open_lot_symbols:
            account_unrealized_known = False
            account_unrealized_values = []
            account_limitations.append("POSITION_MARKET_VALUE_UNAVAILABLE")
        account_unrealized = (
            round(sum(account_unrealized_values), 2)
            if account_unrealized_known
            else None
        )
        if not account_unrealized_known and not missing_open_lot_symbols:
            account_limitations.append("POSITION_COST_BASIS_UNAVAILABLE")
        realized = (
            round(ledger.realized_by_account.get(account_id, 0.0), 2)
            if period_start is not None
            and period_end is not None
            and account_id not in ledger.realized_unknown_accounts
            and account_id not in ledger.incomplete_accounts
            else None
        )
        if realized is None:
            account_limitations.append("REALIZED_PNL_REQUIRES_LOT_HISTORY")
        cash_flows = snapshot.performance.cash_flows
        if cash_flows is None:
            account_limitations.append("CASH_FLOW_LEDGER_NOT_AVAILABLE")
        other_adjustments = snapshot.performance.other_adjustments
        if other_adjustments is None:
            account_limitations.append("OTHER_ADJUSTMENTS_NOT_REPORTED")
        fees, fee_limitations = _fees_for_orders(account_orders, snapshot)
        account_limitations.extend(fee_limitations)
        net_pnl, net_pnl_pct = _net_pnl(
            realized=realized,
            unrealized=account_unrealized,
            cash_flows=cash_flows,
            fees=fees,
            other_adjustments=other_adjustments,
            baseline_equity=baseline_equity,
        )
        if net_pnl is None:
            account_limitations.append("NET_PNL_REQUIRES_COMPONENT_LEDGERS")
        account_status = _worse_status(
            snapshot.freshness_status,
            *(_order_status(order) for order in source_orders),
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
                realized_pnl=realized,
                unrealized_pnl=account_unrealized,
                cash_flows=cash_flows,
                fees=fees,
                other_adjustments=other_adjustments,
                net_pnl=net_pnl,
                net_pnl_pct=net_pnl_pct,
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
                limitations=_unique(account_limitations),
            )
        )
        limitations.extend(account_limitations)

    return account_rows, position_rows, sources, limitations


def _strategy_rows(
    period_orders,
    all_orders,
    latest_by_account: dict[
        str, tuple[PortfolioSnapshotResponse, PortfolioSnapshotResponse | None]
    ],
    periods_by_account: dict[str, tuple[str | None, str | None]],
    ledger: _ComponentLedger,
) -> tuple[list[PerformanceAttributionRowResponse], list[str]]:
    period_grouped: dict[str, list] = defaultdict(list)
    for order in period_orders:
        period_grouped[order.strategy_id].append(order)
    source_grouped: dict[str, list] = defaultdict(list)
    for order in all_orders:
        if _order_is_before_period_end(order, periods_by_account):
            source_grouped[order.strategy_id].append(order)
    carried_strategy_ids = {
        lot.strategy_id for lots in ledger.open_lots.values() for lot in lots
    }
    strategy_ids = sorted(
        set(period_grouped) | set(source_grouped) | carried_strategy_ids
    )
    rows: list[PerformanceAttributionRowResponse] = []
    limitations: list[str] = []
    for strategy_id in strategy_ids:
        strategy_orders = period_grouped.get(strategy_id, [])
        source_orders = source_grouped.get(strategy_id, [])
        strategy_lot_keys = [
            (account_id, symbol, lots)
            for (account_id, symbol), lots in ledger.open_lots.items()
            if any(lot.strategy_id == strategy_id for lot in lots)
        ]
        account_ids = sorted(
            {
                order.connected_financial_account_id for order in source_orders
            }
            | {account_id for account_id, _, _ in strategy_lot_keys}
        )
        strategy_versions = sorted(
            {order.strategy_version_id for order in source_orders}
            | {
                lot.strategy_version_id
                for _, _, lots in strategy_lot_keys
                for lot in lots
                if lot.strategy_id == strategy_id
            }
        )
        strategy_limitations: list[str] = []
        strategy_periods = [
            periods_by_account.get(account_id, (None, None))
            for account_id in account_ids
        ]
        period_available = bool(strategy_periods) and all(
            start is not None and end is not None
            for start, end in strategy_periods
        )
        strategy_period_aligned = period_available and len(set(strategy_periods)) == 1
        if not period_available:
            strategy_limitations.append("PERFORMANCE_PERIOD_UNAVAILABLE")
        elif not strategy_period_aligned:
            strategy_limitations.append("PERIOD_ALIGNMENT_UNAVAILABLE")
        if strategy_id in ledger.incomplete_strategies:
            strategy_limitations.append("ORDER_FILL_TIME_UNAVAILABLE")
        strategy_limitations.append("OTHER_ADJUSTMENTS_ALLOCATION_UNAVAILABLE")
        realized = (
            round(ledger.realized_by_strategy.get(strategy_id, 0.0), 2)
            if period_available
            and strategy_id not in ledger.realized_unknown_strategies
            and strategy_id not in ledger.incomplete_strategies
            else None
        )
        if realized is None:
            strategy_limitations.append("REALIZED_PNL_REQUIRES_LOT_HISTORY")

        market_value = 0.0
        unrealized = 0.0
        mapping_known = True
        for account_id, symbol, lots in strategy_lot_keys:
            snapshot_pair = latest_by_account.get(account_id)
            if snapshot_pair is None:
                mapping_known = False
                continue
            snapshot = snapshot_pair[0]
            holding = next(
                (
                    holding
                    for holding in snapshot.holdings
                    if holding.holding_type == "stock"
                    and holding.symbol.upper() == symbol
                ),
                None,
            )
            all_symbol_lots = ledger.open_lots.get((account_id, symbol), [])
            total_lot_quantity = sum(lot.quantity for lot in all_symbol_lots)
            if (
                holding is None
                or holding.quantity is None
                or abs(total_lot_quantity - holding.quantity) > 0.01
            ):
                mapping_known = False
                continue
            holding_cost_basis = (
                holding.quantity * holding.average_entry_price
                if holding.average_entry_price is not None
                and holding.average_entry_price > 0
                else None
            )
            lot_cost_basis = sum(
                lot.quantity * lot.price for lot in all_symbol_lots
            )
            if (
                holding_cost_basis is None
                or abs(lot_cost_basis - holding_cost_basis) > 0.01
            ):
                mapping_known = False
                strategy_limitations.append("STRATEGY_COST_BASIS_MISMATCH")
                continue
            current_price = (
                holding.market_value / holding.quantity
                if holding.quantity
                else 0
            )
            for lot in lots:
                if lot.strategy_id != strategy_id:
                    continue
                market_value += round(current_price * lot.quantity, 2)
                unrealized += round((current_price - lot.price) * lot.quantity, 2)
        if not mapping_known:
            strategy_limitations.append("STRATEGY_POSITION_MAPPING_UNAVAILABLE")
            unrealized_value: float | None = None
            market_value_value: float | None = None
        else:
            unrealized_value = round(unrealized, 2)
            market_value_value = round(market_value, 2)

        filled_strategy_orders = [
            order for order in strategy_orders if _is_reconciled_fill(order)
        ]
        has_account_snapshot_fees = any(
            latest_by_account[account_id][0].performance.fees is not None
            for account_id in account_ids
            if account_id in latest_by_account
        )
        if has_account_snapshot_fees:
            fees = None
            strategy_limitations.append("FEES_ALLOCATION_UNAVAILABLE")
        elif not filled_strategy_orders or any(
            order.fees is None for order in filled_strategy_orders
        ):
            fees = None
            strategy_limitations.append("FEES_NOT_REPORTED")
        else:
            fees = round(sum(order.fees or 0 for order in filled_strategy_orders), 2)

        missing_snapshot_accounts = {
            account_id
            for account_id in account_ids
            if account_id not in latest_by_account
        }
        account_cash_flows = [
            latest_by_account[account_id][0].performance.cash_flows
            for account_id in account_ids
            if account_id in latest_by_account
        ]
        if missing_snapshot_accounts:
            cash_flows = None
            strategy_limitations.append("PORTFOLIO_SNAPSHOT_UNAVAILABLE")
        elif all(value is not None for value in account_cash_flows):
            if all(value == 0 for value in account_cash_flows):
                cash_flows: float | None = 0.0
            else:
                cash_flows = None
                strategy_limitations.append("CASH_FLOW_ALLOCATION_UNAVAILABLE")
        else:
            cash_flows = None
            strategy_limitations.append("CASH_FLOW_LEDGER_NOT_AVAILABLE")
        other_adjustments = None
        if not strategy_period_aligned:
            cash_flows = None
            if "PERIOD_ALIGNMENT_UNAVAILABLE" not in strategy_limitations:
                strategy_limitations.append("PERIOD_ALIGNMENT_UNAVAILABLE")
        snapshot_statuses = [
            latest_by_account[account_id][0].freshness_status
            for account_id in account_ids
            if account_id in latest_by_account
        ]
        order_statuses = [_order_status(order) for order in source_orders]
        data_status = (
            _worse_status(*(snapshot_statuses + order_statuses))
            if snapshot_statuses or order_statuses
            else "missing"
        )
        strategy_net, strategy_net_pct = _net_pnl(
            realized=realized,
            unrealized=(unrealized_value if strategy_period_aligned else None),
            cash_flows=cash_flows,
            fees=(fees if strategy_period_aligned else None),
            other_adjustments=other_adjustments,
            baseline_equity=None,
        )
        if strategy_net is None:
            strategy_limitations.append("NET_PNL_REQUIRES_COMPONENT_LEDGERS")
        snapshot_sources = [
            source_id
            for account_id in account_ids
            if account_id in latest_by_account
            for source_id in (
                [latest_by_account[account_id][0].id]
                + ([latest_by_account[account_id][1].id]
                   if latest_by_account[account_id][1] is not None
                   else [])
            )
        ]
        source_ids = _unique(
            snapshot_sources + [order.paper_order_id for order in source_orders]
        )
        source_times = _unique(
            [
                timestamp
                for account_id in account_ids
                if account_id in latest_by_account
                for timestamp in (
                    [latest_by_account[account_id][0].as_of]
                    + ([latest_by_account[account_id][1].as_of]
                       if latest_by_account[account_id][1] is not None
                       else [])
                )
            ]
            + [_evaluation_timestamp(order) for order in source_orders]
        )
        rows.append(
            PerformanceAttributionRowResponse(
                attribution_type="strategy",
                id=f"strategy:{strategy_id}",
                label=strategy_id,
                connected_financial_account_ids=account_ids,
                strategy_id=strategy_id,
                strategy_version_ids=strategy_versions,
                market_value=market_value_value,
                activity_count=len(strategy_orders),
                activity_notional=round(
                    sum(order.notional for order in strategy_orders), 2
                ),
                realized_pnl=realized,
                unrealized_pnl=unrealized_value,
                cash_flows=cash_flows,
                fees=fees,
                other_adjustments=other_adjustments,
                net_pnl=strategy_net,
                net_pnl_pct=strategy_net_pct,
                data_status=data_status,
                attribution_status=_row_status(
                    data_status,
                    limitations=strategy_limitations,
                ),
                source_ids=source_ids,
                source_times=source_times,
                limitations=_unique(strategy_limitations),
            )
        )
        limitations.extend(strategy_limitations)
    if not rows:
        limitations.append("STRATEGY_ATTRIBUTION_UNAVAILABLE")
    return rows, limitations


def _sum_component(
    rows: list[PerformanceAttributionRowResponse],
    field: str,
) -> float | None:
    values = [getattr(row, field) for row in rows]
    if not values or any(value is None for value in values):
        return None
    return round(sum(values), 2)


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

    account_periods = {
        account_id: _period_for_account(snapshot, previous)
        for account_id, (snapshot, previous) in latest_by_account.items()
    }
    bounded_periods = [
        period
        for period in account_periods.values()
        if period[0] is not None and period[1] is not None
    ]
    all_periods_bounded = bool(account_periods) and len(bounded_periods) == len(
        account_periods
    )
    period_aligned = (
        all_periods_bounded
        and bool(bounded_periods)
        and len(set(bounded_periods)) == 1
    )
    period_start = (
        max(period[0] for period in bounded_periods)
        if all_periods_bounded
        else None
    )
    period_end = (
        min(period[1] for period in bounded_periods)
        if all_periods_bounded
        else None
    )
    limitations: list[str] = []
    if latest_by_account and not period_aligned:
        limitations.append("PERIOD_ALIGNMENT_UNAVAILABLE")
    if (
        period_start is not None
        and period_end is not None
        and _parse_timestamp(period_start) >= _parse_timestamp(period_end)
    ):
        period_start = None
        period_end = None
        period_aligned = False
        limitations.append("PERIOD_ALIGNMENT_UNAVAILABLE")

    period_aligned = (
        period_aligned
        and period_start is not None
        and period_end is not None
    )
    evaluation_periods = account_periods
    if period_aligned and all_periods_bounded:
        period_start = bounded_periods[0][0]
        period_end = bounded_periods[0][1]

    ledger = _build_component_ledger(orders, evaluation_periods)
    account_rows, position_rows, sources, account_limitations = _account_rows(
        latest_by_account,
        orders,
        evaluation_periods,
        ledger,
    )
    limitations.extend(account_limitations)
    period_orders = [
        order
        for order in orders
        if _within_period(
            _evaluation_timestamp(order),
            period_start=evaluation_periods.get(
                order.connected_financial_account_id,
                (None, None),
            )[0],
            period_end=evaluation_periods.get(
                order.connected_financial_account_id,
                (None, None),
            )[1],
        )
    ]
    strategy_rows, strategy_limitations = _strategy_rows(
        period_orders,
        orders,
        latest_by_account,
        evaluation_periods,
        ledger,
    )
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

    total_equity = round(sum(row.market_value or 0 for row in account_rows), 2)
    observed_changes = [row.observed_equity_change for row in account_rows]
    observed_equity_change = (
        round(sum(value for value in observed_changes if value is not None), 2)
        if period_aligned
        and observed_changes
        and all(value is not None for value in observed_changes)
        else None
    )
    if not account_rows:
        limitations.append("PORTFOLIO_SNAPSHOT_UNAVAILABLE")
    if observed_equity_change is None and account_rows:
        limitations.append("OBSERVED_EQUITY_CHANGE_UNAVAILABLE")

    realized_pnl = (
        _sum_component(account_rows, "realized_pnl")
        if period_aligned
        else None
    )
    unrealized_pnl = (
        _sum_component(account_rows, "unrealized_pnl")
        if period_aligned
        else None
    )
    cash_flows = (
        _sum_component(account_rows, "cash_flows")
        if period_aligned
        else None
    )
    fees = (
        _sum_component(account_rows, "fees")
        if period_aligned
        else None
    )
    net_pnl = (
        _sum_component(account_rows, "net_pnl")
        if period_aligned
        else None
    )
    other_adjustments = (
        _sum_component(account_rows, "other_adjustments")
        if period_aligned
        else None
    )
    if net_pnl is None and account_rows:
        limitations.append("NET_PNL_REQUIRES_COMPONENT_LEDGERS")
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
    coverage = _audit_coverage(audits, period_orders)
    limitations.extend(
        f"AUDIT_{event_type.upper().replace(' ', '_')}_NOT_RECORDED"
        for event_type in coverage.missing_event_types
    )
    limitations = _unique(limitations)
    return PerformanceAttributionResponse(
        platform_account_id=platform_account_id,
        period_start=period_start,
        period_end=period_end,
        generated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        total_equity=total_equity,
        realized_pnl=realized_pnl,
        unrealized_pnl=unrealized_pnl,
        cash_flows=cash_flows,
        fees=fees,
        other_adjustments=other_adjustments,
        net_pnl=net_pnl,
        net_pnl_pct=(
            round(net_pnl / baseline_equity * 100, 2)
            if net_pnl is not None and baseline_equity
            else None
        ),
        observed_equity_change=observed_equity_change,
        observed_equity_change_pct=(
            round(observed_equity_change / baseline_equity * 100, 2)
            if observed_equity_change is not None and baseline_equity
            else None
        ),
        freshness_status=freshness_status,  # type: ignore[arg-type]
        attribution_status=("complete" if not limitations else "partial"),  # type: ignore[arg-type]
        account_attributions=account_rows,
        strategy_attributions=strategy_rows,
        position_attributions=position_rows,
        source_data=sources,
        audit_coverage=coverage,
        audit_events=audits,
        limitations=limitations,
    )
