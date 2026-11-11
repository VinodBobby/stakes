from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class LeanBacktestParseContext:
    backtest_id: str
    platform_account_id: str
    strategy_id: str
    strategy_version_id: str
    strategy_name: str
    strategy_type: Literal["single_stock_vs_cash"]
    symbol: str
    benchmark_symbol: str
    start_date: str
    end_date: str
    timeframe: Literal["1Day", "1Hour"]
    adjustment: Literal["raw", "split", "dividend", "all"]
    input_hash: str
    initial_capital: float
    request_metadata: Mapping[str, Any]
    started_at: str
    completed_at: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedLeanBacktestRun:
    result: dict[str, Any]
    trades: tuple[dict[str, Any], ...]
    equity_curve: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...]


def parse_lean_backtest_result_file(
    result_path: Path,
    *,
    context: LeanBacktestParseContext,
) -> ParsedLeanBacktestRun:
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise ValueError("LEAN result file must contain a JSON object")

    order_events_path = result_path.with_name(f"{result_path.stem}-order-events.json")
    if (
        order_events_path.exists()
        and _field(payload, "OrderEvents", "orderEvents") is None
    ):
        order_events = json.loads(order_events_path.read_text(encoding="utf-8"))
        payload = {**payload, "OrderEvents": order_events}

    return parse_lean_backtest_result(payload, context=context)


def parse_lean_backtest_result(
    payload: Mapping[str, Any],
    *,
    context: LeanBacktestParseContext,
) -> ParsedLeanBacktestRun:
    result_payload = _result_payload(payload)
    warnings: list[str] = []

    equity_curve = _equity_curve(result_payload, context, warnings)
    trades = _trades(result_payload, context, warnings)
    statistics = _mapping(_field(result_payload, "Statistics", "statistics"))
    runtime_statistics = _mapping(
        _field(result_payload, "RuntimeStatistics", "runtimeStatistics")
    )
    stats = {**runtime_statistics, **statistics}
    decision_counts = _decision_counts(stats, trades, len(equity_curve))

    result = {
        "backtest_id": context.backtest_id,
        "platform_account_id": context.platform_account_id,
        "strategy_id": context.strategy_id,
        "strategy_version_id": context.strategy_version_id,
        "strategy_name": context.strategy_name,
        "strategy_type": context.strategy_type,
        "symbol": context.symbol,
        "benchmark_symbol": context.benchmark_symbol,
        "start_date": context.start_date,
        "end_date": context.end_date,
        "timeframe": context.timeframe,
        "adjustment": context.adjustment,
        "status": _status(result_payload),
        "input_hash": context.input_hash,
        "initial_capital": context.initial_capital,
        "total_return_pct": _total_return_pct(stats),
        "annualized_return_pct": _stat_pct(
            stats,
            ["Compounding Annual Return", "Annualized Return", "Annual Return"],
        ),
        "max_drawdown_pct": _drawdown_pct(stats),
        "turnover_pct": _stat_pct(stats, ["Portfolio Turnover", "Turnover"]),
        "time_in_stock_pct": _time_in_stock_pct(decision_counts),
        "time_in_cash_pct": _time_in_cash_pct(decision_counts),
        "decision_counts": decision_counts,
        "bar_count": len(equity_curve),
        "missing_data_flags": [],
        "request_metadata": dict(context.request_metadata),
        "warnings": warnings,
        "started_at": context.started_at,
        "completed_at": context.completed_at or _completed_at(result_payload),
    }
    return ParsedLeanBacktestRun(
        result=result,
        trades=tuple(trades),
        equity_curve=tuple(equity_curve),
        warnings=tuple(warnings),
    )


def lean_runtime_statistics(payload: Mapping[str, Any]) -> dict[str, str]:
    """Runtime statistics set by the algorithm with ``SetRuntimeStatistic``."""

    statistics = _mapping(
        _field(_result_payload(payload), "RuntimeStatistics", "runtimeStatistics")
    )
    return {str(key): str(value) for key, value in statistics.items()}


def _result_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    nested = _field(payload, "Result", "result")
    return nested if isinstance(nested, Mapping) else payload


def _status(payload: Mapping[str, Any]) -> str:
    state = _field(payload, "State", "state")
    if isinstance(state, Mapping):
        status = _field(state, "Status", "status")
        if isinstance(status, str):
            return _map_status(status)

    status = _field(payload, "Status", "status")
    if isinstance(status, str):
        return _map_status(status)
    if _field(payload, "Error", "error"):
        return "failed"
    return "completed"


def _map_status(value: str) -> str:
    normalized = value.strip().lower()
    if normalized in {"completed", "complete", "success", "succeeded"}:
        return "completed"
    if normalized in {"cancelled", "canceled"}:
        return "cancelled"
    if normalized == "running":
        return "running"
    if normalized == "queued":
        return "queued"
    if normalized in {"failed", "error"}:
        return "failed"
    return "completed"


def _equity_curve(
    payload: Mapping[str, Any],
    context: LeanBacktestParseContext,
    warnings: list[str],
) -> list[dict[str, Any]]:
    charts = _mapping(_field(payload, "Charts", "charts"))
    equity_points = _series_points(charts, "Strategy Equity", "Equity")
    if not equity_points:
        warnings.append("LEAN_EQUITY_CURVE_MISSING")
        return []

    stock_values = _series_map(
        charts,
        ("Strategy Equity", "Portfolio", "Stakes Portfolio"),
        ("Stock Market Value", "Holdings", "Holdings Value"),
    )
    cash_values = _series_map(
        charts,
        ("Strategy Equity", "Portfolio", "Stakes Portfolio"),
        ("Cash Balance", "Cash"),
    )
    if not stock_values or not cash_values:
        warnings.append("LEAN_ALLOCATION_DETAILS_MISSING")

    peak = 0.0
    curve: list[dict[str, Any]] = []
    for point in equity_points:
        timestamp = _timestamp(point["x"])
        equity = round(float(point["y"]), 2)
        peak = max(peak, equity)
        drawdown_pct = round(((equity - peak) / peak) * 100, 2) if peak else 0.0
        stock_value = round(float(stock_values.get(point["x"], 0.0)), 2)
        cash_value = round(float(cash_values.get(point["x"], equity - stock_value)), 2)

        curve.append(
            {
                "backtest_id": context.backtest_id,
                "platform_account_id": context.platform_account_id,
                "timestamp": timestamp,
                "equity": equity,
                "stock_market_value": stock_value,
                "cash_balance": cash_value,
                "stock_allocation_pct": _allocation_pct(stock_value, equity),
                "cash_allocation_pct": _allocation_pct(cash_value, equity),
                "drawdown_pct": drawdown_pct,
            }
        )
    return curve


def _trades(
    payload: Mapping[str, Any],
    context: LeanBacktestParseContext,
    warnings: list[str],
) -> list[dict[str, Any]]:
    order_events = _order_events(payload)
    if not order_events:
        warnings.append("LEAN_ORDER_EVENTS_MISSING")
        return []

    trades: list[dict[str, Any]] = []
    for index, event in enumerate(order_events, start=1):
        quantity = _filled_quantity(event)
        price = _float_field(event, "FillPrice", "fillPrice", "Price", "price")
        if quantity == 0 or price <= 0:
            continue

        side = "buy" if quantity > 0 else "sell"
        order_id = _field(event, "OrderId", "orderId", "Id", "id") or index
        symbol = _symbol(event) or context.symbol
        notional = round(abs(quantity) * price, 2)
        cash_balance_after = _float_field(
            event,
            "CashBalanceAfter",
            "cashBalanceAfter",
            "Cash",
            "cash",
        )

        trades.append(
            {
                "trade_id": f"tr-{context.backtest_id}-{order_id}",
                "backtest_id": context.backtest_id,
                "platform_account_id": context.platform_account_id,
                "strategy_id": context.strategy_id,
                "strategy_version_id": context.strategy_version_id,
                "symbol": str(symbol).upper(),
                "side": side,
                "quantity": abs(quantity),
                "price": round(price, 6),
                "notional": notional,
                "cash_balance_after": round(cash_balance_after, 2),
                "stock_allocation_after_pct": 100.0 if side == "buy" else 0.0,
                "cash_allocation_after_pct": 0.0 if side == "buy" else 100.0,
                "decision_action": "BUY" if side == "buy" else "SELL",
                "reason_codes": ["LEAN_ORDER_EVENT"],
                "executed_at": _timestamp(
                    _field(event, "UtcTime", "utcTime", "Time", "time")
                ),
            }
        )
    return trades


def _order_events(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    events = _field(payload, "OrderEvents", "orderEvents")
    if isinstance(events, Mapping):
        nested = _field(events, "OrderEvents", "orderEvents")
        if isinstance(nested, Sequence) and not isinstance(nested, str | bytes):
            return [event for event in nested if isinstance(event, Mapping)]
    if isinstance(events, Sequence) and not isinstance(events, str | bytes):
        return [event for event in events if isinstance(event, Mapping)]

    orders = _field(payload, "Orders", "orders")
    if isinstance(orders, Mapping):
        return [order for order in orders.values() if _filled_order(order)]
    if isinstance(orders, Sequence) and not isinstance(orders, str | bytes):
        return [order for order in orders if _filled_order(order)]
    return []


def _filled_order(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    status = str(_field(value, "Status", "status") or "").lower()
    return status in {"filled", "partiallyfilled", "partially_filled", ""}


def _filled_quantity(event: Mapping[str, Any]) -> float:
    quantity = _float_field(
        event,
        "FillQuantity",
        "fillQuantity",
        "Quantity",
        "quantity",
    )
    direction = str(_field(event, "Direction", "direction") or "").lower()
    if direction == "buy" and quantity < 0:
        return abs(quantity)
    if direction == "sell" and quantity > 0:
        return -quantity
    if quantity != 0:
        return quantity
    if direction == "buy":
        return abs(quantity)
    if direction == "sell":
        return -abs(quantity)
    return quantity


def _decision_counts(
    stats: Mapping[str, Any],
    trades: Sequence[Mapping[str, Any]],
    equity_count: int,
) -> dict[str, int]:
    buy_count = _int_stat(stats, ["Buy Decisions", "Buy"]) or sum(
        1 for trade in trades if trade["side"] == "buy"
    )
    sell_count = _int_stat(stats, ["Sell Decisions", "Sell"]) or sum(
        1 for trade in trades if trade["side"] == "sell"
    )
    hold_cash = _int_stat(stats, ["Hold Cash Decisions", "Hold Cash"]) or 0
    rebalance = _int_stat(stats, ["Rebalance Decisions", "Rebalance"]) or 0
    pause = _int_stat(stats, ["Pause Decisions", "Pause"]) or 0
    hold_stock = _int_stat(stats, ["Hold Stock Decisions", "Hold Stock"])
    if hold_stock is None:
        hold_stock = max(equity_count - buy_count - sell_count - hold_cash, 0)

    return {
        "buy": buy_count,
        "hold_stock": hold_stock,
        "sell": sell_count,
        "hold_cash": hold_cash,
        "rebalance": rebalance,
        "pause": pause,
    }


def _time_in_stock_pct(decision_counts: Mapping[str, int]) -> float:
    total = sum(decision_counts.values())
    if total <= 0:
        return 0.0
    stock = decision_counts["buy"] + decision_counts["hold_stock"]
    return round((stock / total) * 100, 2)


def _time_in_cash_pct(decision_counts: Mapping[str, int]) -> float:
    total = sum(decision_counts.values())
    if total <= 0:
        return 0.0
    cash = decision_counts["sell"] + decision_counts["hold_cash"]
    return round((cash / total) * 100, 2)


def _series_points(
    charts: Mapping[str, Any],
    chart_name: str,
    series_name: str,
) -> list[dict[str, Any]]:
    series = _series(charts, chart_name, series_name)
    values = _field(series, "Values", "values") if series else None
    if not isinstance(values, Sequence) or isinstance(values, str | bytes):
        return []

    points: list[dict[str, Any]] = []
    for value in values:
        point = _point(value)
        if point is not None:
            points.append(point)
    return points


def _series_map(
    charts: Mapping[str, Any],
    chart_names: Sequence[str],
    series_names: Sequence[str],
) -> dict[Any, float]:
    for chart_name in chart_names:
        for series_name in series_names:
            points = _series_points(charts, chart_name, series_name)
            if points:
                return {point["x"]: float(point["y"]) for point in points}
    return {}


def _series(
    charts: Mapping[str, Any],
    chart_name: str,
    series_name: str,
) -> Mapping[str, Any] | None:
    chart = _lookup_mapping(charts, chart_name)
    if chart is None:
        return None
    series_map = _mapping(_field(chart, "Series", "series"))
    return _lookup_mapping(series_map, series_name)


def _point(value: Any) -> dict[str, Any] | None:
    if isinstance(value, Mapping):
        x = _field(value, "x", "X", "time", "Time")
        y = _field(value, "y", "Y", "value", "Value")
    elif isinstance(value, Sequence) and not isinstance(value, str | bytes):
        if len(value) < 2:
            return None
        x, y = value[0], value[1]
    else:
        return None
    if x is None or y is None:
        return None
    return {"x": x, "y": float(y)}


def _symbol(event: Mapping[str, Any]) -> str | None:
    symbol = _field(event, "Symbol", "symbol")
    if isinstance(symbol, Mapping):
        value = _field(symbol, "Value", "value", "ID", "id")
        return str(value) if value is not None else None
    return str(symbol) if symbol is not None else None


def _total_return_pct(stats: Mapping[str, Any]) -> float:
    for key in ("Total Return", "Return"):
        value = _lookup(stats, key)
        if value is not None:
            return round(_percent(value), 2)

    net_profit = _lookup(stats, "Net Profit")
    if isinstance(net_profit, str) and "%" in net_profit:
        return round(_percent(net_profit), 2)
    return 0.0


def _stat_pct(stats: Mapping[str, Any], keys: Sequence[str]) -> float:
    for key in keys:
        value = _lookup(stats, key)
        if value is not None:
            return round(_percent(value), 2)
    return 0.0


def _drawdown_pct(stats: Mapping[str, Any]) -> float:
    value = _lookup(stats, "Drawdown", "Max Drawdown", "Maximum Drawdown")
    if value is None:
        return 0.0
    return round(-abs(_percent(value)), 2)


def _int_stat(stats: Mapping[str, Any], keys: Sequence[str]) -> int | None:
    for key in keys:
        value = _lookup(stats, key)
        if value is None:
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            cleaned = value.replace(",", "").strip()
            if cleaned.isdigit():
                return int(cleaned)
    return None


def _percent(value: Any) -> float:
    if isinstance(value, int | float):
        return float(value)
    if not isinstance(value, str):
        return 0.0
    cleaned = (
        value.replace("%", "")
        .replace("$", "")
        .replace(",", "")
        .replace("\u2212", "-")
        .strip()
    )
    if not cleaned:
        return 0.0
    return float(cleaned)


def _allocation_pct(value: float, total: float) -> float:
    if total <= 0:
        return 0.0
    return round((value / total) * 100, 2)


def _float_field(mapping: Mapping[str, Any], *keys: str) -> float:
    value = _field(mapping, *keys)
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str) and value.strip():
        return float(value.replace(",", ""))
    return 0.0


def _completed_at(payload: Mapping[str, Any]) -> str | None:
    value = _field(payload, "CompletedAt", "completedAt")
    return _timestamp(value) if value is not None else None


def _timestamp(value: Any) -> str:
    if isinstance(value, int | float):
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return stripped
        try:
            parsed = datetime.fromisoformat(stripped.replace("Z", "+00:00"))
        except ValueError:
            return stripped
        return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return ""


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _lookup_mapping(mapping: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    value = _lookup(mapping, key)
    return value if isinstance(value, Mapping) else None


def _lookup(mapping: Mapping[str, Any], *keys: str) -> Any:
    lowered = {str(key).lower(): value for key, value in mapping.items()}
    for key in keys:
        if key in mapping:
            return mapping[key]
        value = lowered.get(key.lower())
        if value is not None:
            return value
    return None


def _field(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return _lookup(mapping, *keys)
