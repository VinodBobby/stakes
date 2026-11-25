from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal, Protocol

import psycopg
from fastapi import HTTPException
from stakes_portfolio_rules import MAX_FEATURE_AGE_DAYS
from stakes_runtime.database import PostgresConnectionPool

from app.config import settings
from app.demo import is_demo_mode_enabled
from app.portfolio import get_current_portfolio, paper_trading_connected_account_id
from app.schemas import (
    DecisionAllocationResponse,
    DecisionResponse,
    PortfolioSnapshotResponse,
    SingleStockDecisionResponse,
    SingleStockStrategyVersionResponse,
    StrategyConfidenceAssessmentResponse,
    TwoStockDecisionResponse,
    TwoStockStrategyVersionResponse,
)

MAX_DECISION_FEATURE_AGE_DAYS = MAX_FEATURE_AGE_DAYS


@dataclass(frozen=True)
class SingleStockDecisionSignal:
    price_above_entry_moving_average: bool
    price_below_exit_moving_average: bool
    risk_checks_passed: bool
    risk_reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class TwoStockDecisionSignal:
    primary_relative_strength_above_secondary: bool
    cash_defense_active: bool
    risk_checks_passed: bool
    risk_reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class DecisionFeatureRow:
    symbol: str
    session_date: date
    close: float
    sma_20: float | None
    sma_50: float | None
    sma_200: float | None
    rs_spy_20: float | None
    rs_spy_60: float | None
    data_status: str


class DecisionFeatureReader(Protocol):
    def latest(self, symbols: Sequence[str]) -> dict[str, DecisionFeatureRow]: ...


class PostgresDecisionFeatureReader:
    """Latest shared daily indicator row per symbol from market_daily_features."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def latest(self, symbols: Sequence[str]) -> dict[str, DecisionFeatureRow]:
        if not symbols:
            return {}
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select distinct on (symbol)
                      symbol, session_date, close, sma_20, sma_50, sma_200,
                      rs_spy_20, rs_spy_60, data_status
                    from market_daily_features
                    where platform_account_id is null
                      and symbol = any(%s)
                    order by symbol, session_date desc, computed_at desc
                    """,
                    ([symbol.upper() for symbol in symbols],),
                )
                rows = cursor.fetchall()
        return {
            row[0]: DecisionFeatureRow(
                symbol=row[0],
                session_date=row[1],
                close=float(row[2]),
                sma_20=_optional_float(row[3]),
                sma_50=_optional_float(row[4]),
                sma_200=_optional_float(row[5]),
                rs_spy_20=_optional_float(row[6]),
                rs_spy_60=_optional_float(row[7]),
                data_status=row[8],
            )
            for row in rows
        }

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_postgres_decision_feature_reader: PostgresDecisionFeatureReader | None = None


def default_decision_feature_reader() -> DecisionFeatureReader:
    global _postgres_decision_feature_reader
    if _postgres_decision_feature_reader is None:
        from app.database import database_pool

        _postgres_decision_feature_reader = PostgresDecisionFeatureReader(
            settings.database_url, pool=database_pool
        )
    return _postgres_decision_feature_reader


def _optional_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float | Decimal) else None


def _moving_average(feature: DecisionFeatureRow, days: int | None) -> float | None:
    return {20: feature.sma_20, 50: feature.sma_50, 200: feature.sma_200}.get(
        days or 0
    )


def _relative_strength(feature: DecisionFeatureRow, days: int | None) -> float | None:
    return {20: feature.rs_spy_20, 60: feature.rs_spy_60}.get(days or 0)


def _feature_reason_codes(
    feature: DecisionFeatureRow | None,
    *,
    today: date,
) -> list[str]:
    if feature is None:
        return ["MARKET_SIGNAL_UNAVAILABLE"]
    if feature.data_status != "fresh" or feature.session_date < today - timedelta(
        days=MAX_DECISION_FEATURE_AGE_DAYS
    ):
        return ["MARKET_SIGNAL_NOT_FRESH"]
    return []


def single_stock_signal_from_features(
    strategy: SingleStockStrategyVersionResponse,
    features: dict[str, DecisionFeatureRow],
    *,
    today: date,
) -> SingleStockDecisionSignal:
    """Derive entry and exit signals from stored daily indicator rows."""

    symbol = strategy.universe_symbols[0].upper()
    feature = features.get(symbol)
    reasons = _feature_reason_codes(feature, today=today)
    entry_average = exit_average = None
    if feature is not None and not reasons:
        entry_average = _moving_average(
            feature, strategy.entry_rule.moving_average_days
        )
        exit_average = _moving_average(feature, strategy.exit_rule.moving_average_days)
        if entry_average is None or exit_average is None:
            reasons.append("MARKET_SIGNAL_WINDOW_UNAVAILABLE")
    if reasons or feature is None or entry_average is None or exit_average is None:
        return SingleStockDecisionSignal(
            price_above_entry_moving_average=False,
            price_below_exit_moving_average=False,
            risk_checks_passed=False,
            risk_reason_codes=tuple(reasons),
        )
    return SingleStockDecisionSignal(
        price_above_entry_moving_average=feature.close > entry_average,
        price_below_exit_moving_average=feature.close < exit_average,
        risk_checks_passed=True,
    )


def two_stock_signal_from_features(
    strategy: TwoStockStrategyVersionResponse,
    features: dict[str, DecisionFeatureRow],
    *,
    today: date,
) -> TwoStockDecisionSignal:
    """Relative strength switch and cash defense from stored indicator rows.

    Cash defense applies to the symbol the switch selects: it is active when
    that symbol closes below its cash-defense moving average.
    """

    primary_symbol, secondary_symbol = (
        symbol.upper() for symbol in strategy.universe_symbols[:2]
    )
    primary = features.get(primary_symbol)
    secondary = features.get(secondary_symbol)
    reasons = list(
        dict.fromkeys(
            [
                *_feature_reason_codes(primary, today=today),
                *_feature_reason_codes(secondary, today=today),
            ]
        )
    )
    if primary is not None and secondary is not None and not reasons:
        primary_strength = _relative_strength(
            primary, strategy.switch_rule.lookback_days
        )
        secondary_strength = _relative_strength(
            secondary, strategy.switch_rule.lookback_days
        )
        if primary_strength is not None and secondary_strength is not None:
            primary_selected = primary_strength > secondary_strength
            selected = primary if primary_selected else secondary
            defense_average = _moving_average(
                selected, strategy.cash_defense_rule.moving_average_days
            )
            if defense_average is not None:
                return TwoStockDecisionSignal(
                    primary_relative_strength_above_secondary=primary_selected,
                    cash_defense_active=selected.close < defense_average,
                    risk_checks_passed=True,
                )
        reasons.append("MARKET_SIGNAL_WINDOW_UNAVAILABLE")
    return TwoStockDecisionSignal(
        primary_relative_strength_above_secondary=False,
        cash_defense_active=True,
        risk_checks_passed=False,
        risk_reason_codes=tuple(reasons),
    )


def demo_single_stock_signal() -> SingleStockDecisionSignal:
    """Labeled static signal used only when explicit demo mode is enabled."""

    return SingleStockDecisionSignal(
        price_above_entry_moving_average=True,
        price_below_exit_moving_average=False,
        risk_checks_passed=True,
    )


def demo_two_stock_signal() -> TwoStockDecisionSignal:
    """Labeled static signal used only when explicit demo mode is enabled."""

    return TwoStockDecisionSignal(
        primary_relative_strength_above_secondary=True,
        cash_defense_active=False,
        risk_checks_passed=True,
    )


def _latest_features(
    symbols: Sequence[str],
    reader: DecisionFeatureReader | None,
) -> dict[str, DecisionFeatureRow]:
    try:
        return (reader or default_decision_feature_reader()).latest(symbols)
    except psycopg.Error:
        return {}


def single_stock_decision_signal(
    strategy: SingleStockStrategyVersionResponse,
    *,
    reader: DecisionFeatureReader | None = None,
    today: date | None = None,
) -> SingleStockDecisionSignal:
    """Explicit signal: the demo fixture in demo mode, else stored features."""

    if reader is None and is_demo_mode_enabled():
        return demo_single_stock_signal()
    return single_stock_signal_from_features(
        strategy,
        _latest_features(strategy.universe_symbols, reader),
        today=today or datetime.now(UTC).date(),
    )


def two_stock_decision_signal(
    strategy: TwoStockStrategyVersionResponse,
    *,
    reader: DecisionFeatureReader | None = None,
    today: date | None = None,
) -> TwoStockDecisionSignal:
    """Explicit signal: the demo fixture in demo mode, else stored features."""

    if reader is None and is_demo_mode_enabled():
        return demo_two_stock_signal()
    return two_stock_signal_from_features(
        strategy,
        _latest_features(strategy.universe_symbols, reader),
        today=today or datetime.now(UTC).date(),
    )


def _policy_exit_signal_enabled(
    policy_exit_plan: list[str],
    *,
    two_stock: bool,
) -> bool:
    if not policy_exit_plan:
        return True
    expected = (
        "cash_defense_price_below_moving_average"
        if two_stock
        else "price_below_moving_average"
    )
    return policy_exit_plan == [expected]


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 5, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _holding_allocation_pct(
    portfolio: PortfolioSnapshotResponse,
    symbol: str,
) -> float:
    for holding in portfolio.holdings:
        if holding.symbol == symbol:
            return holding.allocation_pct
    return 0


def _risk_reason_codes(
    portfolio: PortfolioSnapshotResponse,
    signal: SingleStockDecisionSignal | TwoStockDecisionSignal,
) -> list[str]:
    reason_codes: list[str] = []
    if portfolio.freshness_status != "fresh":
        reason_codes.append("PORTFOLIO_DATA_NOT_FRESH")
    if portfolio.reconciliation_status != "reconciled":
        reason_codes.append("PORTFOLIO_UNRECONCILED")
    if portfolio.sync_status != "succeeded":
        reason_codes.append("PORTFOLIO_SYNC_NOT_COMPLETE")
    if any(holding.data_status != "fresh" for holding in portfolio.holdings):
        reason_codes.append("HOLDING_DATA_NOT_FRESH")
    if not signal.risk_checks_passed:
        reason_codes.extend(signal.risk_reason_codes or ("RISK_CHECK_FAILED",))
    return reason_codes


def build_single_stock_decision(
    *,
    platform_account_id: str,
    strategy: SingleStockStrategyVersionResponse,
    portfolio: PortfolioSnapshotResponse,
    signal: SingleStockDecisionSignal,
) -> SingleStockDecisionResponse:
    symbol = strategy.universe_symbols[0]
    current_stock_allocation_pct = _holding_allocation_pct(portfolio, symbol)
    current_cash_allocation_pct = portfolio.cash_allocation_pct
    target_stock_allocation_pct = strategy.target_stock_allocation_pct
    target_cash_allocation_pct = strategy.target_cash_allocation_pct
    drift_pct = round(target_stock_allocation_pct - current_stock_allocation_pct, 2)
    cash_drift_pct = round(target_cash_allocation_pct - current_cash_allocation_pct, 2)
    risk_reason_codes = _risk_reason_codes(portfolio, signal)
    risk_check_status = "blocked" if risk_reason_codes else "passed"
    exit_signal_enabled = _policy_exit_signal_enabled(
        strategy.policy_exit_plan,
        two_stock=False,
    )

    if risk_reason_codes:
        action = "PAUSE"
        reason_codes = ["DECISION_BLOCKED", *risk_reason_codes]
        order_intent_allowed = False
    elif current_stock_allocation_pct <= 0:
        order_intent_allowed = signal.price_above_entry_moving_average
        if order_intent_allowed:
            action = "BUY"
            reason_codes = [
                "NO_CURRENT_STOCK_POSITION",
                "ENTRY_SIGNAL_ACTIVE",
                "TARGET_STOCK_ALLOCATION_ABOVE_CURRENT",
            ]
        else:
            action = "HOLD_CASH"
            reason_codes = ["NO_CURRENT_STOCK_POSITION", "ENTRY_SIGNAL_INACTIVE"]
    elif signal.price_below_exit_moving_average and exit_signal_enabled:
        action = "SELL"
        order_intent_allowed = True
        reason_codes = ["EXIT_SIGNAL_ACTIVE", "MOVE_STOCK_TO_CASH"]
    elif abs(drift_pct) >= (strategy.rebalance_rule.drift_threshold_pct or 5):
        action = "REBALANCE"
        order_intent_allowed = True
        reason_codes = ["ALLOCATION_DRIFT_EXCEEDS_THRESHOLD"]
    else:
        action = "HOLD_STOCK"
        order_intent_allowed = False
        reason_codes = [
            "POSITION_HELD",
            "POLICY_EXIT_PLAN_NOT_ACTIVE"
            if signal.price_below_exit_moving_average
            and not exit_signal_enabled
            else "NO_EXIT_SIGNAL",
            "DRIFT_WITHIN_THRESHOLD",
        ]

    if order_intent_allowed and strategy.latest_confidence is None:
        order_intent_allowed = False
        reason_codes.append("INVESTMENT_CONFIDENCE_UNAVAILABLE")

    return SingleStockDecisionResponse(
        decision_id=f"dec-{strategy.strategy_version_id}",
        platform_account_id=platform_account_id,
        strategy_id=strategy.strategy_id,
        strategy_version_id=strategy.strategy_version_id,
        strategy_type="single_stock_vs_cash",
        action=action,  # type: ignore[arg-type]
        current_stock_allocation_pct=current_stock_allocation_pct,
        target_stock_allocation_pct=target_stock_allocation_pct,
        current_cash_allocation_pct=current_cash_allocation_pct,
        target_cash_allocation_pct=target_cash_allocation_pct,
        drift_pct=drift_pct,
        allocation_drift=[
            DecisionAllocationResponse(
                symbol=symbol,
                current_allocation_pct=current_stock_allocation_pct,
                target_allocation_pct=target_stock_allocation_pct,
                drift_pct=drift_pct,
            ),
            DecisionAllocationResponse(
                symbol="CASH",
                current_allocation_pct=current_cash_allocation_pct,
                target_allocation_pct=target_cash_allocation_pct,
                drift_pct=cash_drift_pct,
            ),
        ],
        data_freshness_status=portfolio.freshness_status,
        risk_check_status=risk_check_status,  # type: ignore[arg-type]
        order_intent_allowed=order_intent_allowed,
        reason_codes=reason_codes,
        risk_reason_codes=risk_reason_codes,
        confidence_snapshot=strategy.latest_confidence,
        evaluated_at=_timestamp(),
    )


def build_two_stock_decision(
    *,
    platform_account_id: str,
    strategy: TwoStockStrategyVersionResponse,
    portfolio: PortfolioSnapshotResponse,
    signal: TwoStockDecisionSignal,
) -> TwoStockDecisionResponse:
    primary_symbol, secondary_symbol = strategy.universe_symbols[:2]
    primary_target_allocation_pct, secondary_target_allocation_pct = (
        strategy.target_stock_allocations_pct
    )
    current_primary_allocation_pct = _holding_allocation_pct(
        portfolio,
        primary_symbol,
    )
    current_secondary_allocation_pct = _holding_allocation_pct(
        portfolio,
        secondary_symbol,
    )
    current_cash_allocation_pct = portfolio.cash_allocation_pct
    target_stock_allocation_pct = round(
        primary_target_allocation_pct + secondary_target_allocation_pct,
        2,
    )
    current_stock_allocation_pct = round(
        current_primary_allocation_pct + current_secondary_allocation_pct,
        2,
    )
    primary_drift_pct = round(
        primary_target_allocation_pct - current_primary_allocation_pct,
        2,
    )
    secondary_drift_pct = round(
        secondary_target_allocation_pct - current_secondary_allocation_pct,
        2,
    )
    drift_pct = round(target_stock_allocation_pct - current_stock_allocation_pct, 2)
    cash_drift_pct = round(
        strategy.target_cash_allocation_pct - current_cash_allocation_pct,
        2,
    )
    risk_reason_codes = _risk_reason_codes(portfolio, signal)
    risk_check_status = "blocked" if risk_reason_codes else "passed"
    cash_defense_signal_enabled = _policy_exit_signal_enabled(
        strategy.policy_exit_plan,
        two_stock=True,
    )

    if risk_reason_codes:
        action = "PAUSE"
        reason_codes = ["DECISION_BLOCKED", *risk_reason_codes]
    elif signal.cash_defense_active and cash_defense_signal_enabled:
        action = "HOLD_CASH"
        reason_codes = ["CASH_DEFENSE_ACTIVE"]
    elif (
        abs(primary_drift_pct) >= (strategy.rebalance_rule.drift_threshold_pct or 5)
        or abs(secondary_drift_pct)
        >= (strategy.rebalance_rule.drift_threshold_pct or 5)
    ):
        action = "REBALANCE"
        reason_codes = [
            "ALLOCATION_DRIFT_EXCEEDS_THRESHOLD",
            "MULTI_STOCK_ORDER_PREVIEW_REQUIRED",
        ]
    else:
        action = "HOLD_STOCK"
        reason_codes = [
            "POLICY_EXIT_PLAN_NOT_ACTIVE"
            if signal.cash_defense_active and not cash_defense_signal_enabled
            else (
                "RELATIVE_STRENGTH_SIGNAL_ACTIVE"
                if signal.primary_relative_strength_above_secondary
                else "SECONDARY_RELATIVE_STRENGTH_ACTIVE"
            ),
            "DRIFT_WITHIN_THRESHOLD",
        ]

    return TwoStockDecisionResponse(
        decision_id=f"dec-{strategy.strategy_version_id}",
        platform_account_id=platform_account_id,
        strategy_id=strategy.strategy_id,
        strategy_version_id=strategy.strategy_version_id,
        strategy_type="two_stock_relative_strength_vs_cash",
        action=action,  # type: ignore[arg-type]
        current_stock_allocation_pct=current_stock_allocation_pct,
        target_stock_allocation_pct=target_stock_allocation_pct,
        current_cash_allocation_pct=current_cash_allocation_pct,
        target_cash_allocation_pct=strategy.target_cash_allocation_pct,
        drift_pct=drift_pct,
        primary_symbol=primary_symbol,
        primary_current_allocation_pct=current_primary_allocation_pct,
        primary_target_allocation_pct=primary_target_allocation_pct,
        primary_drift_pct=primary_drift_pct,
        secondary_symbol=secondary_symbol,
        secondary_current_allocation_pct=current_secondary_allocation_pct,
        secondary_target_allocation_pct=secondary_target_allocation_pct,
        secondary_drift_pct=secondary_drift_pct,
        allocation_drift=[
            DecisionAllocationResponse(
                symbol=primary_symbol,
                current_allocation_pct=current_primary_allocation_pct,
                target_allocation_pct=primary_target_allocation_pct,
                drift_pct=primary_drift_pct,
            ),
            DecisionAllocationResponse(
                symbol=secondary_symbol,
                current_allocation_pct=current_secondary_allocation_pct,
                target_allocation_pct=secondary_target_allocation_pct,
                drift_pct=secondary_drift_pct,
            ),
            DecisionAllocationResponse(
                symbol="CASH",
                current_allocation_pct=current_cash_allocation_pct,
                target_allocation_pct=strategy.target_cash_allocation_pct,
                drift_pct=cash_drift_pct,
            ),
        ],
        data_freshness_status=portfolio.freshness_status,
        risk_check_status=risk_check_status,  # type: ignore[arg-type]
        order_intent_allowed=False,
        reason_codes=reason_codes,
        risk_reason_codes=risk_reason_codes,
        confidence_snapshot=strategy.latest_confidence,
        evaluated_at=_timestamp(),
    )


def sample_single_stock_decision(
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: str | None = None,
) -> SingleStockDecisionResponse:
    from app.strategy_lifecycle import (
        ensure_current_strategy_can_execute,
        strategy_for_execution,
    )

    policy = ensure_current_strategy_can_execute(platform_account_id, strategy_id)
    strategy = strategy_for_execution(policy)
    if strategy.strategy_type != "single_stock_vs_cash":
        raise HTTPException(status_code=422, detail="SINGLE_STOCK_STRATEGY_REQUIRED")

    return build_single_stock_decision(
        platform_account_id=platform_account_id,
        strategy=strategy,
        portfolio=get_current_portfolio(
            platform_account_id,
            paper_trading_connected_account_id(
                platform_account_id,
                connected_financial_account_id,
            ),
        ),
        signal=single_stock_decision_signal(strategy),
    )


def sample_strategy_decision(
    platform_account_id: str,
    strategy_id: str,
    connected_financial_account_id: str | None = None,
) -> DecisionResponse:
    from app.strategy_lifecycle import (
        ensure_current_strategy_can_execute,
        strategy_for_execution,
    )

    strategy = strategy_for_execution(
        ensure_current_strategy_can_execute(platform_account_id, strategy_id)
    )

    portfolio = get_current_portfolio(
        platform_account_id,
        paper_trading_connected_account_id(
            platform_account_id,
            connected_financial_account_id,
        ),
    )
    if strategy.strategy_type == "single_stock_vs_cash":
        return build_single_stock_decision(
            platform_account_id=platform_account_id,
            strategy=strategy,
            portfolio=portfolio,
            signal=single_stock_decision_signal(strategy),
        )
    return build_two_stock_decision(
        platform_account_id=platform_account_id,
        strategy=strategy,
        portfolio=portfolio,
        signal=two_stock_decision_signal(strategy),
    )


def build_reposition_decision(
    *,
    platform_account_id: str,
    proposal_id: str,
    strategy: SingleStockStrategyVersionResponse,
    portfolio: PortfolioSnapshotResponse,
    proposed_action: Literal["buy", "sell"],
    full_exit: bool,
    confidence: StrategyConfidenceAssessmentResponse | None,
) -> SingleStockDecisionResponse:
    """Decision for converting a reposition proposal into a paper preview.

    The target allocation on ``strategy`` is the proposal's band edge (zero for
    an exit). Portfolio freshness and sync checks still block the decision.
    """

    symbol = strategy.universe_symbols[0]
    current_stock_allocation_pct = _holding_allocation_pct(portfolio, symbol)
    target_stock_allocation_pct = strategy.target_stock_allocation_pct
    drift_pct = round(target_stock_allocation_pct - current_stock_allocation_pct, 2)
    cash_drift_pct = round(
        strategy.target_cash_allocation_pct - portfolio.cash_allocation_pct, 2
    )
    risk_reason_codes = _risk_reason_codes(
        portfolio,
        SingleStockDecisionSignal(
            price_above_entry_moving_average=proposed_action == "buy",
            price_below_exit_moving_average=full_exit,
            risk_checks_passed=True,
        ),
    )
    if risk_reason_codes:
        action = "PAUSE"
        reason_codes = ["DECISION_BLOCKED", *risk_reason_codes]
    elif full_exit:
        action = "SELL"
        reason_codes = ["REPOSITION_PROPOSAL_EXIT", "MOVE_STOCK_TO_CASH"]
    else:
        action = "REBALANCE"
        reason_codes = ["REPOSITION_PROPOSAL_TO_BAND_EDGE"]
    order_intent_allowed = not risk_reason_codes and confidence is not None
    if not risk_reason_codes and confidence is None:
        reason_codes.append("INVESTMENT_CONFIDENCE_UNAVAILABLE")
    return SingleStockDecisionResponse(
        decision_id=f"dec-{proposal_id}",
        platform_account_id=platform_account_id,
        strategy_id=strategy.strategy_id,
        strategy_version_id=strategy.strategy_version_id,
        strategy_type="single_stock_vs_cash",
        action=action,  # type: ignore[arg-type]
        current_stock_allocation_pct=current_stock_allocation_pct,
        target_stock_allocation_pct=target_stock_allocation_pct,
        current_cash_allocation_pct=portfolio.cash_allocation_pct,
        target_cash_allocation_pct=strategy.target_cash_allocation_pct,
        drift_pct=drift_pct,
        allocation_drift=[
            DecisionAllocationResponse(
                symbol=symbol,
                current_allocation_pct=current_stock_allocation_pct,
                target_allocation_pct=target_stock_allocation_pct,
                drift_pct=drift_pct,
            ),
            DecisionAllocationResponse(
                symbol="CASH",
                current_allocation_pct=portfolio.cash_allocation_pct,
                target_allocation_pct=strategy.target_cash_allocation_pct,
                drift_pct=cash_drift_pct,
            ),
        ],
        data_freshness_status=portfolio.freshness_status,
        risk_check_status="blocked" if risk_reason_codes else "passed",
        order_intent_allowed=order_intent_allowed,
        reason_codes=reason_codes,
        risk_reason_codes=risk_reason_codes,
        confidence_snapshot=confidence,
        evaluated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    )
