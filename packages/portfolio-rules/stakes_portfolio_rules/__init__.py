"""Pure portfolio rules shared by the API and worker.

Tolerance bands, holding states, trailing stops, and the tax gate. Every
function is deterministic over its inputs. Inputs that are not available are
reported in ``missing_inputs`` rather than assumed, and nothing here places,
stages, or sizes an order beyond returning a proposal.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

MARKET_TIMEZONE = ZoneInfo("America/New_York")
MAX_FEATURE_AGE_DAYS = 5
MIN_BAND_HALF_WIDTH_PCT = 5.0
RELATIVE_BAND_HALF_WIDTH = 0.25
EXTENSION_ATR_MULTIPLE = 3.0
TRAILING_STOP_ATR_MULTIPLE = 3.0
EXIT_RS_PERCENTILE_MAX = 40.0
MIN_RS_PEERS = 5
LONG_TERM_WARNING_DAYS = 30
WASH_SALE_WINDOW_DAYS = 30
LOT_METHOD = "FIFO"
MIN_TRADE_NOTIONAL = 0.01
QUANTITY_TOLERANCE = 1e-6
_WEIGHT_TOLERANCE = 1e-9

HOLDING_STATE_PRECEDENCE = ("EXIT", "TRIM", "RAISE_STOP", "ADD", "HOLD")
DIVIDEND_REINVESTMENT_ACTIVITY_TYPES = frozenset({"DIVREINV", "REINVEST", "DRIP"})


def _finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


# Tolerance bands -----------------------------------------------------------


@dataclass(frozen=True)
class ToleranceBand:
    target_pct: float
    half_width_pct: float
    low_pct: float
    high_pct: float

    def position(self, weight_pct: float) -> str:
        """Return ``below``, ``within``, or ``above``; band edges are inside."""

        if weight_pct < self.low_pct - _WEIGHT_TOLERANCE:
            return "below"
        if weight_pct > self.high_pct + _WEIGHT_TOLERANCE:
            return "above"
        return "within"

    def as_dict(self) -> dict[str, float]:
        return {
            "target_pct": self.target_pct,
            "half_width_pct": self.half_width_pct,
            "low_pct": self.low_pct,
            "high_pct": self.high_pct,
        }


def tolerance_band(
    target_pct: float,
    *,
    drift_threshold_pct: float | None = None,
) -> ToleranceBand:
    """Target plus or minus max(5 points, 25% of target, policy threshold)."""

    if not _finite(target_pct) or not 0 <= target_pct <= 100:
        raise ValueError("target_pct must be between 0 and 100")
    if drift_threshold_pct is not None and (
        not _finite(drift_threshold_pct) or drift_threshold_pct < 0
    ):
        raise ValueError("drift_threshold_pct must be non-negative")
    half_width = max(
        MIN_BAND_HALF_WIDTH_PCT,
        RELATIVE_BAND_HALF_WIDTH * target_pct,
        drift_threshold_pct or 0.0,
    )
    return ToleranceBand(
        target_pct=round(target_pct, 4),
        half_width_pct=round(half_width, 4),
        low_pct=round(max(0.0, target_pct - half_width), 4),
        high_pct=round(min(100.0, target_pct + half_width), 4),
    )


@dataclass(frozen=True)
class BandPosition:
    symbol: str
    current_value: float
    target_pct: float


@dataclass(frozen=True)
class BandEvaluation:
    symbol: str
    current_value: float
    current_weight_pct: float
    band: ToleranceBand
    position: str
    edge_value: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "current_value": self.current_value,
            "current_weight_pct": self.current_weight_pct,
            "band": self.band.as_dict(),
            "position": self.position,
            "edge_value": self.edge_value,
        }


@dataclass(frozen=True)
class BandTrade:
    symbol: str
    side: str
    notional: float
    funded_by_cash: float
    funded_by_sales: float
    reason_codes: tuple[str, ...]


@dataclass(frozen=True)
class BandRebalancePlan:
    evaluations: tuple[BandEvaluation, ...]
    trades: tuple[BandTrade, ...]
    cash_available: float
    cash_applied: float
    sale_proceeds_applied: float
    reason_codes: tuple[str, ...]


def plan_band_rebalance(
    positions: Sequence[BandPosition],
    *,
    total_equity: float,
    available_cash: float,
    drift_threshold_pct: float | None = None,
) -> BandRebalancePlan:
    """Propose trades back to the band edge, funding buys with cash first.

    Bands govern existing positions: holdings inside their band produce no
    trade, holdings above it are sold down to the upper edge, and holdings
    below it are bought up to the lower edge. A position that does not exist
    yet (zero value, positive target) is opened to the full target. Buys use
    available cash before any sale proceeds; a buy is never funded by selling
    a holding that is inside its band.
    """

    if not _finite(total_equity) or total_equity <= 0:
        raise ValueError("total_equity must be positive")
    cash = max(0.0, available_cash) if _finite(available_cash) else 0.0
    evaluations: list[BandEvaluation] = []
    sells: list[tuple[str, float]] = []
    buys: list[tuple[str, float, float]] = []
    for item in sorted(positions, key=lambda entry: entry.symbol):
        weight = item.current_value / total_equity * 100
        band = tolerance_band(item.target_pct, drift_threshold_pct=drift_threshold_pct)
        position = band.position(weight)
        edge_value: float | None = None
        if item.current_value <= 0 < item.target_pct:
            position = "unopened"
            edge_value = total_equity * item.target_pct / 100
            buys.append((item.symbol, edge_value, item.target_pct))
        elif position == "above":
            edge_value = total_equity * band.high_pct / 100
            sells.append((item.symbol, item.current_value - edge_value))
        elif position == "below":
            edge_value = total_equity * band.low_pct / 100
            buys.append(
                (item.symbol, edge_value - item.current_value, band.low_pct - weight)
            )
        evaluations.append(
            BandEvaluation(
                symbol=item.symbol,
                current_value=round(item.current_value, 2),
                current_weight_pct=round(weight, 4),
                band=band,
                position=position,
                edge_value=round(edge_value, 2) if edge_value is not None else None,
            )
        )

    trades: dict[str, BandTrade] = {}
    proceeds = 0.0
    for symbol, amount in sells:
        notional = round(amount, 2)
        if notional < MIN_TRADE_NOTIONAL:
            continue
        proceeds += notional
        trades[symbol] = BandTrade(
            symbol=symbol,
            side="sell",
            notional=notional,
            funded_by_cash=0.0,
            funded_by_sales=0.0,
            reason_codes=("WEIGHT_ABOVE_BAND", "TRADE_TO_BAND_EDGE"),
        )

    unopened = {
        evaluation.symbol
        for evaluation in evaluations
        if evaluation.position == "unopened"
    }
    plan_reasons: list[str] = []
    remaining_cash = cash
    remaining_proceeds = proceeds
    for symbol, need, _gap in sorted(buys, key=lambda entry: (-entry[2], entry[0])):
        from_cash = min(need, remaining_cash)
        remaining_cash -= from_cash
        from_sales = min(need - from_cash, remaining_proceeds)
        remaining_proceeds -= from_sales
        notional = round(from_cash + from_sales, 2)
        if notional < MIN_TRADE_NOTIONAL:
            plan_reasons.append(f"INSUFFICIENT_CASH_FOR_BAND_BUY:{symbol}")
            continue
        reasons = (
            ["POSITION_NOT_OPEN", "OPEN_TO_TARGET"]
            if symbol in unopened
            else ["WEIGHT_BELOW_BAND", "TRADE_TO_BAND_EDGE"]
        )
        if from_cash > 0:
            reasons.append("FUNDED_BY_AVAILABLE_CASH")
        if from_sales > 0:
            reasons.append("FUNDED_BY_SALE_PROCEEDS")
        if notional + 0.005 < round(need, 2):
            reasons.append("BUY_LIMITED_BY_AVAILABLE_CASH")
        trades[symbol] = BandTrade(
            symbol=symbol,
            side="buy",
            notional=notional,
            funded_by_cash=round(from_cash, 2),
            funded_by_sales=round(from_sales, 2),
            reason_codes=tuple(reasons),
        )

    return BandRebalancePlan(
        evaluations=tuple(evaluations),
        trades=tuple(trades[symbol] for symbol in sorted(trades)),
        cash_available=round(cash, 2),
        cash_applied=round(cash - remaining_cash, 2),
        sale_proceeds_applied=round(proceeds - remaining_proceeds, 2),
        reason_codes=tuple(plan_reasons),
    )


# Holding states -------------------------------------------------------------


@dataclass(frozen=True)
class HoldingMarketData:
    session_date: str | None
    close: float | None
    sma_20: float | None
    sma_50: float | None
    atr_14: float | None
    relative_strength_percentile: float | None
    data_status: str | None


@dataclass(frozen=True)
class HoldingPlan:
    """Trade-plan levels for a held symbol when a plan exists."""

    invalidation_level: float | None = None
    targets: tuple[float, ...] = ()
    pullback_trend_valid: bool | None = None


@dataclass(frozen=True)
class TrailingStop:
    highest_close: float
    stop: float | None
    previous_stop: float | None
    raised: bool
    initialized: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "highest_close": self.highest_close,
            "stop": self.stop,
            "previous_stop": self.previous_stop,
            "raised": self.raised,
            "initialized": self.initialized,
            "atr_multiple": TRAILING_STOP_ATR_MULTIPLE,
        }


def update_trailing_stop(
    *,
    close: float | None,
    atr_14: float | None,
    previous_highest_close: float | None,
    previous_stop: float | None,
    price_history_complete: bool = True,
) -> tuple[TrailingStop | None, tuple[str, ...]]:
    """Highest close since entry minus 3 ATR 14; the stop never decreases.

    ``previous_highest_close`` is the highest close since entry known so far.
    When the closes since entry are not fully covered, the stop is still never
    lowered, but a rise is not reported and ``price_history_since_entry`` is
    listed as missing.
    """

    missing: list[str] = []
    if not price_history_complete:
        missing.append("price_history_since_entry")
    if not _finite(close):
        if previous_stop is None or previous_highest_close is None:
            return None, ("close",)
        return (
            TrailingStop(
                highest_close=previous_highest_close,
                stop=previous_stop,
                previous_stop=previous_stop,
                raised=False,
                initialized=False,
            ),
            ("close",),
        )
    assert close is not None
    highest = max(close, previous_highest_close or close)
    candidate: float | None = None
    if _finite(atr_14):
        assert atr_14 is not None
        value = highest - TRAILING_STOP_ATR_MULTIPLE * atr_14
        candidate = value if value > 0 else None
    else:
        missing.append("atr_14")
    known = [value for value in (previous_stop, candidate) if value is not None]
    stop = round(max(known), 6) if known else None
    return (
        TrailingStop(
            highest_close=round(highest, 6),
            stop=stop,
            previous_stop=previous_stop,
            raised=(
                price_history_complete
                and previous_stop is not None
                and stop is not None
                and stop > previous_stop + 1e-9
            ),
            initialized=previous_stop is None and stop is not None,
        ),
        tuple(missing),
    )


@dataclass(frozen=True)
class HoldingStateResult:
    state: str
    triggered_states: tuple[str, ...]
    reason_codes: tuple[str, ...]
    missing_inputs: tuple[str, ...]


def classify_holding(
    *,
    market: HoldingMarketData | None,
    weight_pct: float,
    band: ToleranceBand | None,
    plan: HoldingPlan | None = None,
    trailing_stop: TrailingStop | None = None,
    regime: str | None = None,
) -> HoldingStateResult:
    """Assign one state with precedence EXIT > TRIM > RAISE_STOP > ADD > HOLD."""

    triggered: list[str] = []
    reasons: list[str] = []
    missing: list[str] = []

    fresh = market is not None and market.data_status == "fresh"
    if market is None:
        missing.append("market_daily_features")
        reasons.append("MARKET_DATA_UNAVAILABLE")
    elif not fresh:
        missing.append("market_daily_features")
        reasons.append("MARKET_DATA_NOT_FRESH")
    close = market.close if fresh and market is not None else None
    sma_20 = market.sma_20 if fresh and market is not None else None
    sma_50 = market.sma_50 if fresh and market is not None else None
    atr_14 = market.atr_14 if fresh and market is not None else None
    rs_percentile = (
        market.relative_strength_percentile if fresh and market is not None else None
    )

    if fresh:
        if plan is not None and plan.invalidation_level is not None:
            if _finite(close) and close < plan.invalidation_level:  # type: ignore[operator]
                triggered.append("EXIT")
                reasons.append("CLOSE_BELOW_PLAN_INVALIDATION")
        else:
            for name, value in (
                ("close", close),
                ("sma_50", sma_50),
                ("relative_strength_percentile", rs_percentile),
            ):
                if not _finite(value):
                    missing.append(name)
            if (
                _finite(close)
                and _finite(sma_50)
                and _finite(rs_percentile)
                and close < sma_50  # type: ignore[operator]
                and rs_percentile < EXIT_RS_PERCENTILE_MAX  # type: ignore[operator]
            ):
                triggered.append("EXIT")
                reasons.append("CLOSE_BELOW_SMA_50_WEAK_RELATIVE_STRENGTH")

    trim_reasons: list[str] = []
    if fresh and plan is not None and plan.targets and _finite(close):
        if any(close >= target for target in plan.targets):  # type: ignore[operator]
            trim_reasons.append("PLAN_TARGET_HIT")
    if band is not None and band.position(weight_pct) == "above":
        trim_reasons.append("WEIGHT_ABOVE_BAND")
    if fresh:
        if _finite(close) and _finite(sma_20) and _finite(atr_14):
            if close - sma_20 > EXTENSION_ATR_MULTIPLE * atr_14:  # type: ignore[operator]
                trim_reasons.append("EXTENDED_ABOVE_SMA_20")
        else:
            missing.extend(
                name
                for name, value in (("sma_20", sma_20), ("atr_14", atr_14))
                if not _finite(value)
            )
    if trim_reasons:
        triggered.append("TRIM")
        reasons.extend(trim_reasons)

    if trailing_stop is not None:
        if trailing_stop.raised:
            triggered.append("RAISE_STOP")
            reasons.append("TRAILING_STOP_RAISED")
        elif trailing_stop.initialized:
            reasons.append("TRAILING_STOP_INITIALIZED")

    if band is None:
        reasons.append("NO_POLICY_TARGET")
        missing.append("target_weight")
    elif band.position(weight_pct) == "below":
        if plan is None or plan.pullback_trend_valid is None:
            missing.append("pullback_trend_setup")
            reasons.append("WEIGHT_BELOW_BAND_NO_SETUP")
        elif not plan.pullback_trend_valid:
            reasons.append("WEIGHT_BELOW_BAND_NO_SETUP")
        elif regime is None:
            missing.append("market_regime")
            reasons.append("ADD_BLOCKED_REGIME_UNKNOWN")
        elif regime == "risk_off":
            reasons.append("ADD_BLOCKED_RISK_OFF")
        else:
            triggered.append("ADD")
            reasons.append("PULLBACK_TREND_SETUP_BELOW_BAND")
    elif band.position(weight_pct) == "within":
        reasons.append("WITHIN_TOLERANCE_BAND")

    state = next(
        (name for name in HOLDING_STATE_PRECEDENCE if name in triggered),
        "HOLD",
    )
    return HoldingStateResult(
        state=state,
        triggered_states=tuple(
            name for name in HOLDING_STATE_PRECEDENCE if name in triggered
        ),
        reason_codes=tuple(dict.fromkeys(reasons)),
        missing_inputs=tuple(dict.fromkeys(missing)),
    )


def relative_strength_percentile(
    value: float | None,
    peers: Iterable[float | None],
) -> float | None:
    """Cross-sectional percentile of ``value`` among same-session peers."""

    values = [peer for peer in peers if _finite(peer)]
    if not _finite(value) or len(values) < MIN_RS_PEERS:
        return None
    below = sum(1 for peer in values if peer < value)  # type: ignore[operator]
    equal = sum(1 for peer in values if peer == value)
    return round((below + 0.5 * equal) / len(values) * 100, 2)


def reposition_trade(
    *,
    state: str,
    current_value: float,
    total_equity: float,
    band: ToleranceBand | None,
    available_cash: float | None,
) -> dict[str, Any]:
    """Size the proposal for one holding; returns a proposal, never an order."""

    weight = current_value / total_equity * 100 if total_equity > 0 else 0.0
    if state == "EXIT":
        return _trade("sell", round(current_value, 2), 0.0, "full_exit", [])
    if state == "TRIM":
        if band is None or total_equity <= 0:
            return _trade(
                "sell", None, None, "size_unavailable", ["TRIM_SIZE_UNAVAILABLE"]
            )
        if weight > band.high_pct + _WEIGHT_TOLERANCE:
            trim_to, basis = band.high_pct, "band_edge"
        elif weight > band.target_pct + _WEIGHT_TOLERANCE:
            trim_to, basis = band.target_pct, "target_weight"
        elif weight > band.low_pct + _WEIGHT_TOLERANCE:
            trim_to, basis = band.low_pct, "band_edge"
        else:
            return _trade("none", None, None, "no_room_above_band", ["TRIM_NO_ROOM"])
        notional = round(current_value - total_equity * trim_to / 100, 2)
        return _trade("sell", notional, trim_to, basis, [])
    if state == "ADD" and band is not None and total_equity > 0:
        need = round(total_equity * band.low_pct / 100 - current_value, 2)
        if available_cash is None:
            return _trade(
                "buy", None, band.low_pct, "band_edge", ["CASH_BALANCE_UNAVAILABLE"]
            )
        notional = round(min(need, max(0.0, available_cash)), 2)
        reasons = ["FUNDED_BY_AVAILABLE_CASH"]
        if notional + 0.005 < need:
            reasons.append("BUY_LIMITED_BY_AVAILABLE_CASH")
        if notional < MIN_TRADE_NOTIONAL:
            return _trade(
                "none", None, band.low_pct, "band_edge", ["INSUFFICIENT_CASH_FOR_ADD"]
            )
        target = round((current_value + notional) / total_equity * 100, 4)
        return _trade("buy", notional, target, "band_edge", reasons)
    return _trade("none", None, None, "no_trade", [])


def _trade(
    action: str,
    notional: float | None,
    target_weight_pct: float | None,
    basis: str,
    reason_codes: list[str],
) -> dict[str, Any]:
    return {
        "action": action,
        "side": action if action in {"buy", "sell"} else None,
        "notional": notional,
        "target_weight_pct": target_weight_pct,
        "basis": basis,
        "reason_codes": reason_codes,
    }


# Tax gate --------------------------------------------------------------------


@dataclass(frozen=True)
class LotActivity:
    source_id: str
    connected_financial_account_id: str
    symbol: str
    side: str
    quantity: float
    unit_price: float | None
    occurred_at: str
    activity_type: str = "fill"

    @property
    def occurred_on(self) -> date:
        """Trade date in the US equity market timezone."""

        timestamp = datetime.fromisoformat(self.occurred_at.replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return timestamp.date()
        return timestamp.astimezone(MARKET_TIMEZONE).date()


@dataclass(frozen=True)
class TaxLot:
    source_id: str
    connected_financial_account_id: str
    symbol: str
    quantity: float
    unit_cost: float | None
    acquisition_date: date


def reconstruct_fifo_lots(
    activities: Iterable[LotActivity],
    *,
    symbol: str,
    connected_financial_account_id: str,
) -> tuple[list[TaxLot], list[str]]:
    """Open lots after replaying buys and sells first-in, first-out."""

    issues: list[str] = []
    open_lots: list[TaxLot] = []
    relevant = sorted(
        (
            activity
            for activity in activities
            if activity.symbol == symbol
            and activity.connected_financial_account_id
            == connected_financial_account_id
        ),
        key=lambda activity: (activity.occurred_at, activity.source_id),
    )
    for activity in relevant:
        if activity.side == "buy":
            if activity.unit_price is None:
                issues.append("LOT_COST_BASIS_MISSING")
            open_lots.append(
                TaxLot(
                    source_id=activity.source_id,
                    connected_financial_account_id=activity.connected_financial_account_id,
                    symbol=symbol,
                    quantity=activity.quantity,
                    unit_cost=activity.unit_price,
                    acquisition_date=activity.occurred_on,
                )
            )
            continue
        remaining = activity.quantity
        while remaining > QUANTITY_TOLERANCE and open_lots:
            lot = open_lots[0]
            if lot.quantity <= remaining + QUANTITY_TOLERANCE:
                remaining -= lot.quantity
                open_lots.pop(0)
            else:
                open_lots[0] = TaxLot(
                    source_id=lot.source_id,
                    connected_financial_account_id=lot.connected_financial_account_id,
                    symbol=lot.symbol,
                    quantity=lot.quantity - remaining,
                    unit_cost=lot.unit_cost,
                    acquisition_date=lot.acquisition_date,
                )
                remaining = 0
        if remaining > QUANTITY_TOLERANCE:
            issues.append("SELL_EXCEEDS_RECONSTRUCTED_LOTS")
    return open_lots, list(dict.fromkeys(issues))


def position_opened_on(
    activities: Iterable[LotActivity],
    *,
    symbol: str,
    connected_financial_account_id: str,
) -> date | None:
    """Date the position last went from zero to a positive quantity.

    Partial sales do not move this date; only closing the position and
    buying again does. Returns ``None`` when no open position is replayed.
    """

    quantity = 0.0
    opened_on: date | None = None
    for activity in sorted(
        (
            activity
            for activity in activities
            if activity.symbol == symbol
            and activity.connected_financial_account_id
            == connected_financial_account_id
        ),
        key=lambda activity: (activity.occurred_at, activity.source_id),
    ):
        if activity.side == "buy":
            if quantity <= QUANTITY_TOLERANCE:
                opened_on = activity.occurred_on
            quantity += activity.quantity
        else:
            quantity = max(0.0, quantity - activity.quantity)
            if quantity <= QUANTITY_TOLERANCE:
                opened_on = None
    return opened_on if quantity > QUANTITY_TOLERANCE else None


def feature_is_stale(
    session_date: date,
    *,
    reference_session: date | None,
    review_date: date,
) -> bool:
    """Older than the latest completed session or the maximum feature age."""

    if reference_session is not None and session_date < reference_session:
        return True
    return session_date < review_date - timedelta(days=MAX_FEATURE_AGE_DAYS)


def long_term_date(acquisition_date: date) -> date:
    """First sale date that is more than one year after acquisition."""

    try:
        anniversary = acquisition_date.replace(year=acquisition_date.year + 1)
    except ValueError:
        anniversary = date(acquisition_date.year + 1, 3, 1) - timedelta(days=1)
    return anniversary + timedelta(days=1)


def evaluate_tax_gate(
    *,
    action_id: str,
    symbol: str,
    connected_financial_account_id: str,
    sale_date: date,
    sale_quantity: float | None,
    sale_price: float | None,
    position_quantity: float | None,
    activities: Sequence[LotActivity],
    activity_coverage: Mapping[str, str],
) -> dict[str, Any]:
    """Report lots, holding periods, and wash-sale exposure for a sale.

    ``activity_coverage`` maps every household connected account to the
    completeness of its stored activity history (``complete``, ``partial``,
    or ``unavailable``). Anything short of complete makes the gate
    ``conditional``; the gate never reports a sale as clear without data.
    """

    missing: list[str] = []
    reasons: list[str] = []
    open_questions: list[str] = []
    if activity_coverage.get(connected_financial_account_id) != "complete":
        missing.extend(["activity_history", "tax_lots"])
    if any(
        status != "complete"
        for account_id, status in activity_coverage.items()
        if account_id != connected_financial_account_id
    ):
        missing.append("household_activity_history")
    if not _finite(sale_price) or (sale_price is not None and sale_price <= 0):
        missing.append("sale_price")
    if not _finite(sale_quantity) or (sale_quantity is not None and sale_quantity <= 0):
        missing.append("sale_quantity")
    if not _finite(position_quantity):
        missing.append("position_quantity")

    lots, issues = reconstruct_fifo_lots(
        activities,
        symbol=symbol,
        connected_financial_account_id=connected_financial_account_id,
    )
    reasons.extend(issues)
    if issues:
        missing.append("tax_lots")
    if _finite(position_quantity):
        lot_quantity = sum(lot.quantity for lot in lots)
        if abs(lot_quantity - position_quantity) > QUANTITY_TOLERANCE:  # type: ignore[operator]
            reasons.append("LOT_QUANTITY_MISMATCH")
            missing.append("tax_lots")

    proposed_lots: list[dict[str, Any]] = []
    consumed_source_ids: set[str] = set()
    realized: dict[str, float] | None = None
    if "tax_lots" not in missing and "sale_quantity" not in missing:
        remaining = float(sale_quantity)  # type: ignore[arg-type]
        short_term = 0.0
        long_term = 0.0
        cost_known = True
        for lot in lots:
            if remaining <= QUANTITY_TOLERANCE:
                break
            quantity = min(lot.quantity, remaining)
            remaining -= quantity
            if quantity >= lot.quantity - QUANTITY_TOLERANCE:
                consumed_source_ids.add(lot.source_id)
            becomes_long_term = long_term_date(lot.acquisition_date)
            term = "long_term" if sale_date >= becomes_long_term else "short_term"
            days_until_long_term = (
                (becomes_long_term - sale_date).days if term == "short_term" else 0
            )
            flags: list[str] = []
            if term == "short_term" and days_until_long_term <= LONG_TERM_WARNING_DAYS:
                flags.append("LONG_TERM_WITHIN_30_DAYS")
            cost_basis = (
                round(quantity * lot.unit_cost, 2)
                if lot.unit_cost is not None
                else None
            )
            gain_loss: float | None = None
            if cost_basis is not None and _finite(sale_price):
                gain_loss = round(quantity * sale_price - cost_basis, 2)  # type: ignore[operator]
                if term == "long_term":
                    long_term += gain_loss
                else:
                    short_term += gain_loss
            else:
                cost_known = False
            proposed_lots.append(
                {
                    "source_id": lot.source_id,
                    "connected_financial_account_id": connected_financial_account_id,
                    "quantity": round(quantity, 6),
                    "unit_cost": lot.unit_cost,
                    "cost_basis": cost_basis,
                    "acquisition_date": lot.acquisition_date.isoformat(),
                    "holding_period": term,
                    "long_term_date": becomes_long_term.isoformat(),
                    "days_until_long_term": days_until_long_term,
                    "estimated_gain_loss": gain_loss,
                    "flags": flags,
                }
            )
        if remaining > QUANTITY_TOLERANCE:
            reasons.append("SALE_EXCEEDS_OPEN_LOTS")
            missing.append("tax_lots")
        if not cost_known:
            missing.append("cost_basis")
        if cost_known and "sale_price" not in missing:
            realized = {
                "short_term": round(short_term, 2),
                "long_term": round(long_term, 2),
                "total": round(short_term + long_term, 2),
            }
    if "tax_lots" in missing:
        proposed_lots = []
        realized = None
    if any("LONG_TERM_WITHIN_30_DAYS" in lot["flags"] for lot in proposed_lots):
        reasons.append("LONG_TERM_WITHIN_30_DAYS")

    window_start = sale_date - timedelta(days=WASH_SALE_WINDOW_DAYS)
    window_end = sale_date + timedelta(days=WASH_SALE_WINDOW_DAYS)
    purchases = [
        {
            "source_id": activity.source_id,
            "connected_financial_account_id": activity.connected_financial_account_id,
            "date": activity.occurred_on.isoformat(),
            "quantity": activity.quantity,
            "activity_type": activity.activity_type,
        }
        for activity in sorted(
            activities, key=lambda entry: (entry.occurred_at, entry.source_id)
        )
        if activity.symbol == symbol
        and activity.side == "buy"
        and window_start <= activity.occurred_on <= window_end
        and activity.source_id not in consumed_source_ids
    ]
    loss_possible = realized is None or any(
        lot["estimated_gain_loss"] is not None and lot["estimated_gain_loss"] < 0
        for lot in proposed_lots
    )
    if purchases and loss_possible:
        reasons.append("WASH_SALE_RISK")
    if loss_possible:
        open_questions.append(
            f"Purchases of {symbol} in any household account through "
            f"{window_end.isoformat()} would also fall in the wash-sale window."
        )

    missing_inputs = list(dict.fromkeys(missing))
    return {
        "action_id": action_id,
        "status": "conditional" if missing_inputs else "complete",
        "method": LOT_METHOD,
        "symbol": symbol,
        "connected_financial_account_id": connected_financial_account_id,
        "sale_date": sale_date.isoformat(),
        "sale_quantity": (
            round(sale_quantity, 6) if _finite(sale_quantity) else None  # type: ignore[arg-type]
        ),
        "sale_price": sale_price if _finite(sale_price) else None,
        "lots": proposed_lots,
        "realized_gain_loss": realized,
        "tax_estimate": {
            "status": "NOT_CONFIGURED",
            "amount": None,
            "reason_code": "TAX_RATES_NOT_SUPPLIED",
        },
        "wash_sale": {
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "loss_possible": loss_possible,
            "purchases": purchases,
        },
        "reason_codes": list(dict.fromkeys(reasons)),
        "missing_inputs": missing_inputs,
        "open_questions": open_questions,
    }


def lot_activities_from_transaction_evidence(
    evidence: Iterable[Mapping[str, Any]],
) -> list[LotActivity]:
    """Normalize stored provider transaction evidence into lot activities."""

    activities: list[LotActivity] = []
    for item in evidence:
        symbol = item.get("symbol")
        quantity = item.get("quantity")
        source_id = item.get("source_id")
        account_id = item.get("connected_financial_account_id")
        timestamp = item.get("source_timestamp")
        if not (
            isinstance(symbol, str)
            and symbol
            and isinstance(source_id, str)
            and isinstance(account_id, str)
            and isinstance(timestamp, str)
            and isinstance(quantity, int | float)
            and not isinstance(quantity, bool)
            and quantity > 0
        ):
            continue
        unit_price = item.get("unit_price")
        price = (
            float(unit_price)
            if isinstance(unit_price, int | float) and not isinstance(unit_price, bool)
            else None
        )
        if item.get("evidence_type") == "fill" and item.get("side") in {"buy", "sell"}:
            activities.append(
                LotActivity(
                    source_id=source_id,
                    connected_financial_account_id=account_id,
                    symbol=symbol.upper(),
                    side=str(item["side"]),
                    quantity=float(quantity),
                    unit_price=price,
                    occurred_at=timestamp,
                )
            )
        elif (
            str(item.get("provider_activity_type", "")).upper()
            in DIVIDEND_REINVESTMENT_ACTIVITY_TYPES
        ):
            amount = item.get("amount")
            if price is None and isinstance(amount, int | float):
                price = abs(float(amount)) / float(quantity)
            activities.append(
                LotActivity(
                    source_id=source_id,
                    connected_financial_account_id=account_id,
                    symbol=symbol.upper(),
                    side="buy",
                    quantity=float(quantity),
                    unit_price=price,
                    occurred_at=timestamp,
                    activity_type="dividend_reinvestment",
                )
            )
    return activities
