from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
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
    ProviderTransactionEvidenceResponse,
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


def _unique(values: Iterable[str]) -> list[str]:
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


@dataclass(frozen=True)
class _LedgerFill:
    filled_quantity: float
    average_fill_price: float | None
    filled_at: str | None


@dataclass(frozen=True)
class _LedgerOrder:
    connected_financial_account_id: str
    symbol: str
    side: str
    strategy_id: str
    strategy_version_id: str
    paper_order_id: str
    provider_order_id: str | None
    client_order_id: str | None
    status: str
    reconciled_at: str | None
    submitted_at: str
    filled: _LedgerFill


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
    provider_fill_limitations_by_account: dict[str, set[str]]
    provider_fill_limitations_by_symbol: dict[tuple[str, str], set[str]]
    provider_fill_limitations_by_strategy: dict[str, set[str]]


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


def _scoped_transaction_evidence(
    snapshot: PortfolioSnapshotResponse,
    account_id: str,
    *,
    period: tuple[str | None, str | None] | None = None,
    before_period_end: str | None = None,
) -> tuple[list[ProviderTransactionEvidenceResponse], list[str]]:
    evidence = [
        item
        for item in snapshot.transaction_evidence
        if item.connected_financial_account_id == account_id
    ]
    limitations = (
        ["PROVIDER_TRANSACTION_ACCOUNT_MISMATCH"]
        if len(evidence) != len(snapshot.transaction_evidence)
        else []
    )
    if before_period_end is not None:
        evidence = [
            item
            for item in evidence
            if _parse_timestamp(item.source_timestamp)
            <= _parse_timestamp(before_period_end)
        ]
    elif period is not None and all(value is not None for value in period):
        evidence = [
            item
            for item in evidence
            if _within_period(
                item.source_timestamp,
                period_start=period[0],
                period_end=period[1],
            )
        ]
    return evidence, limitations


def _provider_fill_order(
    entry: ProviderTransactionEvidenceResponse,
    local_order,
) -> _LedgerOrder:
    return _LedgerOrder(
        connected_financial_account_id=local_order.connected_financial_account_id,
        symbol=entry.symbol or local_order.symbol,
        side=entry.side or local_order.side,
        strategy_id=local_order.strategy_id,
        strategy_version_id=local_order.strategy_version_id,
        paper_order_id=entry.source_id,
        provider_order_id=entry.order_id,
        client_order_id=local_order.client_order_id,
        status="filled",
        reconciled_at=entry.source_timestamp,
        submitted_at=entry.source_timestamp,
        filled=_LedgerFill(
            filled_quantity=entry.quantity or 0,
            average_fill_price=entry.unit_price,
            filled_at=entry.source_timestamp,
        ),
    )


def _provider_fill_orders(
    snapshot: PortfolioSnapshotResponse,
    account_id: str,
    account_orders,
    period_end: str | None,
) -> tuple[
    list[_LedgerOrder],
    set[str],
    dict[str, set[str]],
    dict[tuple[str, str], set[str]],
    dict[str, set[str]],
]:
    evidence, scoping_limitations = _scoped_transaction_evidence(
        snapshot,
        account_id,
        before_period_end=period_end,
    )
    fill_entries = [entry for entry in evidence if entry.evidence_type == "fill"]
    if not fill_entries:
        return [], set(), {}, {}, {}

    order_by_identifier = {
        identifier: order
        for order in account_orders
        for identifier in (
            getattr(order, "paper_order_id", None),
            getattr(order, "provider_order_id", None),
            getattr(order, "client_order_id", None),
        )
        if identifier
    }
    provider_orders: list[_LedgerOrder] = []
    replaced_order_ids: set[str] = set()
    account_limitations: dict[str, set[str]] = defaultdict(set)
    symbol_limitations: dict[tuple[str, str], set[str]] = defaultdict(set)
    strategy_limitations: dict[str, set[str]] = defaultdict(set)

    def mark(limitation: str, order=None, symbol: str | None = None) -> None:
        account_limitations[account_id].add(limitation)
        resolved_symbol = symbol or getattr(order, "symbol", None)
        if resolved_symbol:
            symbol_limitations[(account_id, resolved_symbol.upper())].add(limitation)
        if order is not None:
            strategy_limitations[order.strategy_id].add(limitation)

    for limitation in scoping_limitations:
        mark(limitation)
    for entry in fill_entries:
        local_order = order_by_identifier.get(entry.order_id or "")
        if local_order is not None:
            replaced_order_ids.add(local_order.paper_order_id)
        if (
            snapshot.transaction_evidence_status != "complete"
            or entry.data_status != "fresh"
        ):
            mark("PROVIDER_FILL_EVIDENCE_INCOMPLETE", local_order, entry.symbol)
            continue
        if (
            entry.order_id is None
            or entry.symbol is None
            or entry.side is None
            or entry.quantity is None
            or entry.quantity <= 0
            or entry.unit_price is None
            or entry.unit_price <= 0
        ):
            mark("PROVIDER_FILL_DATA_INCOMPLETE", local_order, entry.symbol)
            continue
        if local_order is None:
            mark("PROVIDER_FILL_OWNERSHIP_UNAVAILABLE", symbol=entry.symbol)
            continue
        if (
            local_order.symbol.upper() != entry.symbol.upper()
            or local_order.side != entry.side
        ):
            mark("PROVIDER_FILL_CONFLICT", local_order, entry.symbol)
            continue
        provider_orders.append(_provider_fill_order(entry, local_order))

    return (
        provider_orders,
        replaced_order_ids,
        dict(account_limitations),
        dict(symbol_limitations),
        dict(strategy_limitations),
    )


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
    latest_by_account: dict[
        str, tuple[PortfolioSnapshotResponse, PortfolioSnapshotResponse | None]
    ] | None = None,
) -> _ComponentLedger:
    orders_by_account: dict[str, list] = defaultdict(list)
    for order in orders:
        orders_by_account[order.connected_financial_account_id].append(order)
    if latest_by_account is not None:
        for account_id in latest_by_account:
            orders_by_account.setdefault(account_id, [])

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
    provider_fill_limitations_by_account: dict[str, set[str]] = defaultdict(set)
    provider_fill_limitations_by_symbol: dict[
        tuple[str, str], set[str]
    ] = defaultdict(set)
    provider_fill_limitations_by_strategy: dict[str, set[str]] = defaultdict(set)

    for account_id, account_orders in orders_by_account.items():
        provider_orders: list[_LedgerOrder] = []
        replaced_order_ids: set[str] = set()
        if latest_by_account is not None and account_id in latest_by_account:
            (
                provider_orders,
                replaced_order_ids,
                account_limitations,
                symbol_limitations,
                strategy_limitations,
            ) = _provider_fill_orders(
                latest_by_account[account_id][0],
                account_id,
                account_orders,
                periods_by_account.get(account_id, (None, None))[1],
            )
            for limitation in account_limitations.get(account_id, set()):
                provider_fill_limitations_by_account[account_id].add(limitation)
            for key, values in symbol_limitations.items():
                provider_fill_limitations_by_symbol[key].update(values)
            for key, values in strategy_limitations.items():
                provider_fill_limitations_by_strategy[key].update(values)
            if account_limitations.get(account_id):
                realized_unknown_accounts.add(account_id)
            for key in symbol_limitations:
                realized_unknown_symbols.add(key)
            realized_unknown_strategies.update(strategy_limitations)
        account_orders = [
            order
            for order in account_orders
            if order.paper_order_id not in replaced_order_ids
        ] + provider_orders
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
        provider_fill_limitations_by_account=dict(provider_fill_limitations_by_account),
        provider_fill_limitations_by_symbol=dict(provider_fill_limitations_by_symbol),
        provider_fill_limitations_by_strategy=dict(provider_fill_limitations_by_strategy),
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


def _snapshot_component(
    snapshot: PortfolioSnapshotResponse,
    evidence_type: str,
    legacy_value: float | None,
    *,
    account_id: str | None = None,
    period: tuple[str | None, str | None] | None = None,
) -> tuple[float | None, list[str]]:
    scoping_limitations: list[str] = []
    if account_id is None:
        scoped_evidence = snapshot.transaction_evidence
    else:
        scoped_evidence, scoping_limitations = _scoped_transaction_evidence(
            snapshot,
            account_id,
            period=period,
        )
    evidence = [item for item in scoped_evidence if item.evidence_type == evidence_type]
    if scoping_limitations:
        return None, scoping_limitations
    if snapshot.transaction_evidence_status == "complete":
        if evidence:
            if any(item.amount is None for item in evidence):
                return None, ["PROVIDER_TRANSACTION_AMOUNT_UNAVAILABLE"]
            return round(sum(item.amount or 0 for item in evidence), 2), []
        return (legacy_value if legacy_value is not None else 0.0), []
    if snapshot.transaction_evidence_status == "partial":
        return None, ["PROVIDER_TRANSACTION_EVIDENCE_INCOMPLETE"]
    if legacy_value is not None:
        return legacy_value, []
    return None, ["PROVIDER_TRANSACTION_EVIDENCE_UNAVAILABLE"]


def _uses_provider_transaction_evidence(
    snapshot: PortfolioSnapshotResponse,
) -> bool:
    return bool(snapshot.transaction_evidence) or (
        snapshot.transaction_evidence_status == "complete"
        and all(
            value is None
            for value in (
                snapshot.performance.cash_flows,
                snapshot.performance.fees,
                snapshot.performance.other_adjustments,
            )
        )
    )


def _evidence_data_status(
    snapshot: PortfolioSnapshotResponse,
) -> str:
    return {
        "complete": "fresh",
        "partial": "incomplete",
        "unavailable": "missing",
    }[snapshot.transaction_evidence_status]


def _allocate_transaction_component(
    entries: list[ProviderTransactionEvidenceResponse],
    orders,
    *,
    symbols: set[str] | None = None,
) -> tuple[float | None, list[str]]:
    if not entries:
        return 0.0, []
    if any(entry.amount is None for entry in entries):
        return None, ["PROVIDER_TRANSACTION_AMOUNT_UNAVAILABLE"]

    order_ids = {
        identifier
        for order in orders
        for identifier in (
            getattr(order, "paper_order_id", None),
            getattr(order, "provider_order_id", None),
            getattr(order, "client_order_id", None),
        )
        if identifier
    }
    order_accounts = {
        order.connected_financial_account_id for order in orders
    }
    order_symbols = {
        order.symbol.upper() for order in orders if getattr(order, "symbol", None)
    }
    scope_symbols = symbols or order_symbols
    for entry in entries:
        owned_by_order = entry.order_id is not None and entry.order_id in order_ids
        owned_by_symbol = (
            entry.order_id is None
            and entry.symbol is not None
            and entry.symbol.upper() in scope_symbols
            and len(scope_symbols) == 1
            and len(order_accounts) == 1
        )
        if not owned_by_order and not owned_by_symbol:
            return None, ["TRANSACTION_OWNERSHIP_UNAVAILABLE"]
    return round(sum(entry.amount or 0 for entry in entries), 2), []


def _provider_transaction_sources(
    snapshot: PortfolioSnapshotResponse,
    *,
    account_id: str,
    period: tuple[str | None, str | None],
    evidence: list[ProviderTransactionEvidenceResponse] | None = None,
) -> list[PerformanceSourceResponse]:
    scoped_evidence = evidence
    if scoped_evidence is None:
        scoped_evidence, _ = _scoped_transaction_evidence(snapshot, account_id)
    return [
        _source(
            source_id=entry.source_id,
            source_type="provider_transaction",
            account_id=account_id,
            recorded_at=entry.source_timestamp,
            data_status=entry.data_status,
            period=(
                entry.evaluated_period_start or period[0],
                entry.evaluated_period_end or period[1],
            ),
            limitations=list(entry.limitations),
        )
        for entry in scoped_evidence
    ]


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


def _equity_change_reconciles(
    observed_equity_change: float | None,
    net_pnl: float | None,
    cash_flows: float | None,
) -> bool:
    if observed_equity_change is None or net_pnl is None or cash_flows is None:
        return True
    expected_equity_change = round(net_pnl + cash_flows, 2)
    tolerance = max(
        0.01,
        round(max(abs(observed_equity_change), abs(expected_equity_change)) * 0.001, 2),
    )
    return abs(observed_equity_change - expected_equity_change) <= tolerance


def _source(
    *,
    source_id: str,
    source_type: str,
    account_id: str | None,
    recorded_at: str,
    data_status: str,
    period: tuple[str | None, str | None],
    limitations: list[str] | None = None,
) -> PerformanceSourceResponse:
    return PerformanceSourceResponse(
        source_id=source_id,
        source_type=source_type,  # type: ignore[arg-type]
        connected_financial_account_id=account_id,
        recorded_at=recorded_at,
        data_status=data_status,  # type: ignore[arg-type]
        evaluated_period_start=period[0],
        evaluated_period_end=period[1],
        limitations=limitations or [],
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
        account_evidence, evidence_scope_limitations = _scoped_transaction_evidence(
            snapshot,
            account_id,
            period=(period_start, period_end),
        )
        account_cash_flows, cash_flow_limitations = _snapshot_component(
            snapshot,
            "cash_flow",
            snapshot.performance.cash_flows,
            account_id=account_id,
            period=(period_start, period_end),
        )
        account_fees, fee_limitations = _snapshot_component(
            snapshot,
            "fee",
            snapshot.performance.fees,
            account_id=account_id,
            period=(period_start, period_end),
        )
        account_other_adjustments, other_adjustment_limitations = _snapshot_component(
            snapshot,
            "other_adjustment",
            snapshot.performance.other_adjustments,
            account_id=account_id,
            period=(period_start, period_end),
        )
        account_limitations.extend(cash_flow_limitations)
        account_limitations.extend(fee_limitations)
        account_limitations.extend(other_adjustment_limitations)
        account_limitations.extend(evidence_scope_limitations)
        account_limitations.extend(snapshot.transaction_evidence_limitations)
        account_limitations.extend(
            ledger.provider_fill_limitations_by_account.get(account_id, set())
        )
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
        for evidence in account_evidence:
            account_source_ids.append(evidence.source_id)
            account_source_times.append(evidence.source_timestamp)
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
        sources.extend(
            _provider_transaction_sources(
                snapshot,
                account_id=account_id,
                period=(period_start, period_end),
                evidence=account_evidence,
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
            position_limitations.extend(evidence_scope_limitations)
            position_limitations.extend(
                ledger.provider_fill_limitations_by_symbol.get(
                    (account_id, symbol), set()
                )
            )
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

            position_cash_flows = account_cash_flows
            if position_cash_flows is None:
                position_limitations.append("CASH_FLOW_LEDGER_NOT_AVAILABLE")
            elif position_cash_flows != 0:
                position_cash_flows = None
                position_limitations.append("CASH_FLOW_ALLOCATION_UNAVAILABLE")
            if snapshot.transaction_evidence_status == "partial":
                fees, fee_limitations = _snapshot_component(
                    snapshot,
                    "fee",
                    snapshot.performance.fees,
                    account_id=account_id,
                )
            elif _uses_provider_transaction_evidence(snapshot):
                fees, fee_limitations = _allocate_transaction_component(
                    [
                        entry
                        for entry in account_evidence
                        if entry.evidence_type == "fee"
                    ],
                    position_orders,
                    symbols={symbol},
                )
            elif snapshot.performance.fees is not None:
                fees, fee_limitations = _fees_for_orders(position_orders, snapshot)
            else:
                fees, fee_limitations = _snapshot_component(
                    snapshot,
                    "fee",
                    snapshot.performance.fees,
                    account_id=account_id,
                )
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
            if snapshot.transaction_evidence_status == "partial":
                other_adjustments, other_adjustment_limitations = _snapshot_component(
                    snapshot,
                    "other_adjustment",
                    snapshot.performance.other_adjustments,
                    account_id=account_id,
                )
            elif _uses_provider_transaction_evidence(snapshot):
                other_adjustments, other_adjustment_limitations = (
                    _allocate_transaction_component(
                        [
                            entry
                            for entry in account_evidence
                            if entry.evidence_type == "other_adjustment"
                        ],
                        position_orders,
                        symbols={symbol},
                    )
                )
            else:
                other_adjustments = None
                other_adjustment_limitations = [
                    "OTHER_ADJUSTMENTS_ALLOCATION_UNAVAILABLE"
                ]
            position_limitations.extend(other_adjustment_limitations)
            position_net, position_net_pct = _net_pnl(
                realized=realized,
                unrealized=unrealized_pnl,
                cash_flows=position_cash_flows,
                fees=fees,
                other_adjustments=other_adjustments,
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
                    cash_flows=position_cash_flows,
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
            position_limitations.extend(evidence_scope_limitations)
            position_limitations.extend(
                ledger.provider_fill_limitations_by_symbol.get(
                    (account_id, symbol), set()
                )
            )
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
            position_cash_flows = 0.0 if account_cash_flows == 0 else None
            if position_cash_flows is None:
                position_limitations.append("CASH_FLOW_ALLOCATION_UNAVAILABLE")
            if snapshot.transaction_evidence_status == "partial":
                fees, fee_limitations = _snapshot_component(
                    snapshot,
                    "fee",
                    snapshot.performance.fees,
                    account_id=account_id,
                )
            elif _uses_provider_transaction_evidence(snapshot):
                fees, fee_limitations = _allocate_transaction_component(
                    [
                        entry
                        for entry in account_evidence
                        if entry.evidence_type == "fee"
                    ],
                    position_orders,
                    symbols={symbol},
                )
            elif snapshot.performance.fees is not None:
                fees, fee_limitations = _fees_for_orders(position_orders, snapshot)
            else:
                fees, fee_limitations = _snapshot_component(
                    snapshot,
                    "fee",
                    snapshot.performance.fees,
                    account_id=account_id,
                )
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
            if snapshot.transaction_evidence_status == "partial":
                other_adjustments, other_adjustment_limitations = _snapshot_component(
                    snapshot,
                    "other_adjustment",
                    snapshot.performance.other_adjustments,
                    account_id=account_id,
                )
            elif _uses_provider_transaction_evidence(snapshot):
                other_adjustments, other_adjustment_limitations = (
                    _allocate_transaction_component(
                        [
                            entry
                            for entry in account_evidence
                            if entry.evidence_type == "other_adjustment"
                        ],
                        position_orders,
                        symbols={symbol},
                    )
                )
            else:
                other_adjustments = None
                other_adjustment_limitations = [
                    "OTHER_ADJUSTMENTS_ALLOCATION_UNAVAILABLE"
                ]
            position_limitations.extend(other_adjustment_limitations)
            open_lots = ledger.open_lots.get((account_id, symbol), [])
            unrealized = 0.0
            if open_lots:
                unrealized = None
                position_limitations.append("POSITION_MARKET_VALUE_UNAVAILABLE")
            position_net, position_net_pct = _net_pnl(
                realized=realized,
                unrealized=unrealized,
                cash_flows=position_cash_flows,
                fees=fees,
                other_adjustments=other_adjustments,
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
                    cash_flows=position_cash_flows,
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
        net_pnl, net_pnl_pct = _net_pnl(
            realized=realized,
            unrealized=account_unrealized,
            cash_flows=account_cash_flows,
            fees=account_fees,
            other_adjustments=account_other_adjustments,
            baseline_equity=baseline_equity,
        )
        if not _equity_change_reconciles(
            observed_equity_change, net_pnl, account_cash_flows
        ):
            net_pnl = None
            net_pnl_pct = None
            account_limitations.append("PROVIDER_EQUITY_RECONCILIATION_MISMATCH")
        if net_pnl is None:
            account_limitations.append("NET_PNL_REQUIRES_COMPONENT_LEDGERS")
        account_status = _worse_status(
            snapshot.freshness_status,
            _evidence_data_status(snapshot),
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
                cash_flows=account_cash_flows,
                fees=account_fees,
                other_adjustments=account_other_adjustments,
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
        strategy_limitations.extend(
            ledger.provider_fill_limitations_by_strategy.get(strategy_id, set())
        )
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
        strategy_snapshots = [
            latest_by_account[account_id][0]
            for account_id in account_ids
            if account_id in latest_by_account
        ]
        strategy_evidence: list[ProviderTransactionEvidenceResponse] = []
        for account_id in account_ids:
            if account_id not in latest_by_account:
                continue
            snapshot = latest_by_account[account_id][0]
            scoped_evidence, scope_limitations = _scoped_transaction_evidence(
                snapshot,
                account_id,
                period=periods_by_account.get(account_id),
            )
            strategy_evidence.extend(scoped_evidence)
            strategy_limitations.extend(scope_limitations)
        provider_evidence_mode = any(
            snapshot.transaction_evidence_status == "partial"
            or _uses_provider_transaction_evidence(snapshot)
            for snapshot in strategy_snapshots
        )
        provider_evidence_complete = bool(strategy_snapshots) and all(
            snapshot.transaction_evidence_status == "complete"
            for snapshot in strategy_snapshots
        )
        for snapshot in strategy_snapshots:
            strategy_limitations.extend(snapshot.transaction_evidence_limitations)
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

        missing_snapshot_accounts = {
            account_id
            for account_id in account_ids
            if account_id not in latest_by_account
        }
        if provider_evidence_mode:
            if not provider_evidence_complete:
                fees = None
                strategy_limitations.append("PROVIDER_TRANSACTION_EVIDENCE_INCOMPLETE")
                other_adjustments = None
                strategy_limitations.append(
                    "PROVIDER_TRANSACTION_EVIDENCE_INCOMPLETE"
                )
            else:
                fee_entries = [
                    entry
                    for entry in strategy_evidence
                    if entry.evidence_type == "fee"
                ]
                fees, fee_limitations = _allocate_transaction_component(
                    fee_entries,
                    source_orders,
                )
                strategy_limitations.extend(fee_limitations)
                other_entries = [
                    entry
                    for entry in strategy_evidence
                    if entry.evidence_type == "other_adjustment"
                ]
                other_adjustments, other_adjustment_limitations = (
                    _allocate_transaction_component(other_entries, source_orders)
                )
                strategy_limitations.extend(other_adjustment_limitations)

            account_cash_flows = [
                _snapshot_component(
                    snapshot,
                    "cash_flow",
                    snapshot.performance.cash_flows,
                    account_id=account_id,
                    period=periods_by_account.get(account_id),
                )[0]
                for account_id, snapshot in (
                    (account_id, latest_by_account[account_id][0])
                    for account_id in account_ids
                    if account_id in latest_by_account
                )
            ]
            if missing_snapshot_accounts:
                cash_flows = None
                strategy_limitations.append("PORTFOLIO_SNAPSHOT_UNAVAILABLE")
            elif all(value is not None for value in account_cash_flows):
                if all(value == 0 for value in account_cash_flows):
                    cash_flows = 0.0
                else:
                    cash_flows = None
                    strategy_limitations.append("CASH_FLOW_ALLOCATION_UNAVAILABLE")
            else:
                cash_flows = None
                strategy_limitations.append("PROVIDER_TRANSACTION_EVIDENCE_INCOMPLETE")
        else:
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
                fees = round(
                    sum(order.fees or 0 for order in filled_strategy_orders),
                    2,
                )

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
                    cash_flows = 0.0
                else:
                    cash_flows = None
                    strategy_limitations.append("CASH_FLOW_ALLOCATION_UNAVAILABLE")
            else:
                cash_flows = None
                strategy_limitations.append("CASH_FLOW_LEDGER_NOT_AVAILABLE")
            other_adjustments = None
            strategy_limitations.append("OTHER_ADJUSTMENTS_ALLOCATION_UNAVAILABLE")
        if not strategy_period_aligned:
            cash_flows = None
            if "PERIOD_ALIGNMENT_UNAVAILABLE" not in strategy_limitations:
                strategy_limitations.append("PERIOD_ALIGNMENT_UNAVAILABLE")
        snapshot_statuses = [
            latest_by_account[account_id][0].freshness_status
            for account_id in account_ids
            if account_id in latest_by_account
        ]
        snapshot_statuses.extend(
            _evidence_data_status(snapshot) for snapshot in strategy_snapshots
        )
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
        transaction_sources = [
            entry.source_id
            for entry in strategy_evidence
        ]
        source_ids = _unique(
            snapshot_sources
            + [order.paper_order_id for order in source_orders]
            + transaction_sources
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
            + [
                entry.source_timestamp
                for entry in strategy_evidence
            ]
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

    ledger = _build_component_ledger(
        orders,
        evaluation_periods,
        latest_by_account,
    )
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
    if not _equity_change_reconciles(observed_equity_change, net_pnl, cash_flows):
        net_pnl = None
        limitations.append("PROVIDER_EQUITY_RECONCILIATION_MISMATCH")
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
    snapshot_evidence_statuses = [
        snapshot.transaction_evidence_status
        for snapshot, _ in latest_by_account.values()
    ]
    if not snapshot_evidence_statuses:
        transaction_evidence_status = "unavailable"
    elif all(status == "complete" for status in snapshot_evidence_statuses):
        transaction_evidence_status = "complete"
    else:
        transaction_evidence_status = "partial"
    transaction_evidence_limitations = _unique(
        limitation
        for snapshot, _ in latest_by_account.values()
        for limitation in snapshot.transaction_evidence_limitations
    )
    if transaction_evidence_status == "partial":
        limitations.extend(transaction_evidence_limitations)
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
        transaction_evidence_status=transaction_evidence_status,  # type: ignore[arg-type]
        transaction_evidence_limitations=transaction_evidence_limitations,
        limitations=limitations,
    )
