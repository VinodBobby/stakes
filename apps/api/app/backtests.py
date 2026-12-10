from __future__ import annotations

import hashlib
import json
import math
from datetime import UTC, date, datetime, timedelta
from statistics import pstdev
from typing import Protocol

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.account_alpaca_gateways import resolve_account_historical_bars_gateway
from app.alpaca import (
    AlpacaBarRecord,
    AlpacaPaperTradingGateway,
    StaticAlpacaAssetGateway,
    StaticAlpacaHistoricalBarsGateway,
    is_static_alpaca_data_enabled,
    normalize_alpaca_symbol,
    validate_tradable_alpaca_asset,
)
from app.config import settings
from app.schemas import (
    AlpacaRequestMetadataResponse,
    BacktestDecisionCountsResponse,
    BacktestEquityCurvePointResponse,
    BacktestMarketDataBarResponse,
    BacktestMarketDataSeriesResponse,
    BacktestMarketDataSnapshotResponse,
    BacktestResultResponse,
    BacktestTradeResponse,
    CreateBacktestRequest,
    StrategyEvidenceAssessmentResponse,
)

SAMPLE_BACKTEST_STRATEGIES = {
    "strat-aapl-cash-v1": {
        "strategy_id": "strat-aapl-cash",
        "strategy_name": "AAPL vs Cash Momentum v1",
    },
    "strat-spy-cash-v2": {
        "strategy_id": "strat-spy-cash",
        "strategy_name": "SPY Cash Defense v2",
    },
}


class BacktestRepository(Protocol):
    def list(self, platform_account_id: str) -> list[BacktestResultResponse]: ...

    def get(
        self,
        platform_account_id: str,
        backtest_id: str,
    ) -> BacktestResultResponse | None: ...

    def save(self, result: BacktestResultResponse) -> BacktestResultResponse: ...

    def prune_expired(self, platform_account_id: str) -> None: ...

    def list_assessments(
        self, platform_account_id: str, strategy_id: str
    ) -> list[StrategyEvidenceAssessmentResponse]: ...


def _benchmark_evaluation_period_matches(
    primary_timestamps: list[str],
    benchmark_timestamps: list[str],
) -> bool:
    return bool(primary_timestamps and benchmark_timestamps) and (
        primary_timestamps[0] == benchmark_timestamps[0]
        and primary_timestamps[-1] == benchmark_timestamps[-1]
    )


def _stored_backtest_result(
    metrics: object,
    data_hash: str | None,
) -> BacktestResultResponse:
    result = BacktestResultResponse.model_validate(metrics)
    snapshot = result.market_data_snapshot
    if data_hash is not None and (
        snapshot is None or snapshot.content_hash != data_hash
    ):
        raise HTTPException(
            status_code=503,
            detail="BACKTEST_MARKET_DATA_STORAGE_INVALID",
        )
    if snapshot is not None and not market_data_snapshot_is_valid(
        result,
        check_expiry=False,
    ):
        raise HTTPException(
            status_code=503,
            detail="BACKTEST_MARKET_DATA_STORAGE_INVALID",
        )
    if result.benchmark_delta_pct is None:
        benchmark_delta_pct = _derive_benchmark_delta_pct(result)
        if benchmark_delta_pct is not None:
            result = result.model_copy(
                update={"benchmark_delta_pct": benchmark_delta_pct}
            )
    return result


class MemoryBacktestStore:
    """Immutable in-process backtest evidence for local auth and unit tests."""

    def __init__(self) -> None:
        self._results: dict[str, BacktestResultResponse] = {}
        self._assessments: dict[str, StrategyEvidenceAssessmentResponse] = {}

    def list(self, platform_account_id: str) -> list[BacktestResultResponse]:
        return [
            result
            for result in self._results.values()
            if result.platform_account_id == platform_account_id
        ]

    def get(
        self,
        platform_account_id: str,
        backtest_id: str,
    ) -> BacktestResultResponse | None:
        result = self._results.get(backtest_id)
        if result is None or result.platform_account_id != platform_account_id:
            return None
        return result

    def save(self, result: BacktestResultResponse) -> BacktestResultResponse:
        existing = self._results.get(result.backtest_id)
        if existing is not None:
            if existing.model_dump(mode="json") != result.model_dump(mode="json"):
                raise HTTPException(
                    status_code=409,
                    detail="BACKTEST_RESULT_IMMUTABLE_CONFLICT",
                )
            return existing
        from app.confidence import assess_backtest_evidence

        assessment = assess_backtest_evidence(result)
        self._results[result.backtest_id] = result
        if assessment is not None:
            self._assessments.setdefault(assessment.confidence_id, assessment)
        return result

    def list_assessments(
        self, platform_account_id: str, strategy_id: str
    ) -> list[StrategyEvidenceAssessmentResponse]:
        return sorted(
            (
                assessment
                for assessment in self._assessments.values()
                if assessment.platform_account_id == platform_account_id
                and assessment.strategy_id == strategy_id
            ),
            key=lambda assessment: (assessment.assessed_at, assessment.confidence_id),
        )

    def prune_expired(self, platform_account_id: str) -> None:
        retention_days = _backtest_retention_days(platform_account_id)
        self._results = {
            backtest_id: result
            for backtest_id, result in self._results.items()
            if result.platform_account_id != platform_account_id
            or not market_data_snapshot_is_expired(
                result,
                retention_days=retention_days,
            )
        }


class PostgresBacktestStore:
    """Postgres-backed immutable snapshots using the existing backtest_runs table."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def list(self, platform_account_id: str) -> list[BacktestResultResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select metrics, data_hash
                    from backtest_runs
                    where platform_account_id = %s
                    order by created_at, id
                    """,
                    (platform_account_id,),
                )
                rows = cursor.fetchall()
        return [_stored_backtest_result(row[0], row[1]) for row in rows]

    def get(
        self,
        platform_account_id: str,
        backtest_id: str,
    ) -> BacktestResultResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select metrics, data_hash
                    from backtest_runs
                    where id = %s and platform_account_id = %s
                    """,
                    (backtest_id, platform_account_id),
                )
                row = cursor.fetchone()
        return _stored_backtest_result(row[0], row[1]) if row else None

    def save(self, result: BacktestResultResponse) -> BacktestResultResponse:
        from app.confidence import assess_backtest_evidence

        assessment = assess_backtest_evidence(result)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into backtest_runs (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      connected_broker_account_id,
                      broker_credential_id,
                      credential_source,
                      strategy_version_id,
                      engine,
                      status,
                      started_at,
                      completed_at,
                      data_hash,
                      metrics,
                      error_message
                    )
                    values (
                      %(id)s,
                      %(platform_account_id)s,
                      null,
                      null,
                      null,
                      null,
                      'none',
                      %(strategy_version_id)s,
                      'static_alpaca',
                      %(status)s,
                      %(started_at)s,
                      %(completed_at)s,
                      %(data_hash)s,
                      %(metrics)s,
                      %(error_message)s
                    )
                    on conflict (id) do nothing
                    """,
                    _backtest_row(result),
                )
                if cursor.rowcount == 0:
                    cursor.execute(
                        "select metrics, data_hash from backtest_runs where id = %s",
                        (result.backtest_id,),
                    )
                    row = cursor.fetchone()
                    if row is None:
                        raise HTTPException(
                            status_code=409,
                            detail="BACKTEST_RESULT_IMMUTABLE_CONFLICT",
                        )
                    existing = _stored_backtest_result(row[0], row[1])
                    if existing.model_dump(mode="json") != result.model_dump(
                        mode="json"
                    ):
                        raise HTTPException(
                            status_code=409,
                            detail="BACKTEST_RESULT_IMMUTABLE_CONFLICT",
                        )
                if assessment is not None:
                    cursor.execute(
                        """
                        insert into strategy_confidence_assessments
                          (id, platform_account_id, strategy_id, strategy_version_id,
                           assessed_at, assessment)
                        values (%s, %s, %s, %s, %s, %s)
                        on conflict (id) do nothing
                        """,
                        (
                            assessment.confidence_id,
                            assessment.platform_account_id,
                            assessment.strategy_id,
                            assessment.strategy_version_id,
                            assessment.assessed_at,
                            Jsonb(assessment.model_dump(mode="json")),
                        ),
                    )
        return result

    def list_assessments(
        self, platform_account_id: str, strategy_id: str
    ) -> list[StrategyEvidenceAssessmentResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select assessment from strategy_confidence_assessments
                    where platform_account_id = %s and strategy_id = %s
                    order by assessed_at, id
                    """,
                    (platform_account_id, strategy_id),
                )
                rows = cursor.fetchall()
        return [
            StrategyEvidenceAssessmentResponse.model_validate(row[0]) for row in rows
        ]

    def prune_expired(self, platform_account_id: str) -> None:
        retention_days = _backtest_retention_days(platform_account_id)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select id, metrics
                    from backtest_runs
                    where platform_account_id = %s
                    """,
                    (platform_account_id,),
                )
                expired_ids = [
                    row[0]
                    for row in cursor.fetchall()
                    if market_data_snapshot_is_expired(
                        BacktestResultResponse.model_validate(row[1]),
                        retention_days=retention_days,
                    )
                ]
                for backtest_id in expired_ids:
                    cursor.execute(
                        """
                        delete from backtest_runs
                        where id = %s and platform_account_id = %s
                        """,
                        (backtest_id, platform_account_id),
                    )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_store = MemoryBacktestStore()
_postgres_store: PostgresBacktestStore | None = None


def default_backtest_store() -> BacktestRepository:
    if settings.backtest_store == "memory":
        return _memory_store
    if settings.backtest_store != "postgres":
        raise RuntimeError("STAKES_BACKTEST_STORE must be memory or postgres")

    global _postgres_store
    if _postgres_store is None:
        from app.database import database_pool

        _postgres_store = PostgresBacktestStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_store


def reset_backtest_store() -> None:
    _memory_store._results.clear()
    _memory_store._assessments.clear()


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise HTTPException(status_code=422, detail="BACKTEST_DATE_INVALID") from error


def _snapshot_captured_at(snapshot: BacktestMarketDataSnapshotResponse) -> datetime:
    try:
        captured_at = datetime.fromisoformat(
            snapshot.captured_at.replace("Z", "+00:00")
        )
    except ValueError as error:
        raise HTTPException(
            status_code=409,
            detail="BACKTEST_MARKET_DATA_SNAPSHOT_VERSION_MISMATCH",
        ) from error
    if captured_at.tzinfo is None:
        raise HTTPException(
            status_code=409,
            detail="BACKTEST_MARKET_DATA_SNAPSHOT_VERSION_MISMATCH",
        )
    return captured_at.astimezone(UTC)


def _backtest_retention_days(platform_account_id: str) -> int:
    from app.operations import get_retention_policy

    return get_retention_policy(platform_account_id).backtest_results_days


def market_data_snapshot_is_expired(
    result: BacktestResultResponse,
    *,
    now: datetime | None = None,
    retention_days: int | None = None,
) -> bool:
    snapshot = result.market_data_snapshot
    if snapshot is None:
        return False
    try:
        captured_at = _snapshot_captured_at(snapshot)
    except HTTPException:
        return False
    effective_retention_days = (
        retention_days
        if retention_days is not None
        else _backtest_retention_days(result.platform_account_id)
    )
    return captured_at + timedelta(days=effective_retention_days) <= (
        now or datetime.now(UTC)
    )


def _input_hash(
    platform_account_id: str,
    request: CreateBacktestRequest,
    *,
    market_data_hash: str,
) -> str:
    payload = {
        "platform_account_id": platform_account_id,
        "strategy_version_id": request.strategy_version_id,
        "symbol": request.symbol.strip().upper(),
        "benchmark_symbol": request.benchmark_symbol.strip().upper(),
        "start_date": request.start_date,
        "end_date": request.end_date,
        "initial_capital": request.initial_capital,
        "timeframe": request.timeframe,
        "adjustment": request.adjustment,
        "fees_pct": request.fees_pct,
        "slippage_pct": request.slippage_pct,
        "market_data_hash": market_data_hash,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _snapshot_bar(bar: AlpacaBarRecord) -> BacktestMarketDataBarResponse:
    return BacktestMarketDataBarResponse(
        symbol=bar.symbol,
        timestamp=bar.timestamp,
        open=bar.open,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=bar.volume,
    )


def _snapshot_content_payload(
    *,
    provider: str,
    provider_environment: str,
    timeframe: str,
    adjustment: str,
    start_date: str,
    end_date: str,
    series: list[BacktestMarketDataSeriesResponse],
) -> dict[str, object]:
    def bar_payload(bar: BacktestMarketDataBarResponse) -> dict[str, object]:
        payload = bar.model_dump(mode="json")
        if "volume" not in bar.model_fields_set:
            payload.pop("volume", None)
        return payload

    def request_metadata_payload(
        metadata: AlpacaRequestMetadataResponse,
    ) -> dict[str, object]:
        payload = metadata.model_dump(mode="json")
        if "source" not in metadata.model_fields_set:
            payload.pop("source", None)
        return payload

    return {
        "adjustment": adjustment,
        "end_date": end_date,
        "provider": provider,
        "provider_environment": provider_environment,
        "series": [
            {
                "bars": [
                    bar_payload(bar)
                    for bar in sorted(item.bars, key=lambda bar: bar.timestamp)
                ],
                "request_metadata": request_metadata_payload(item.request_metadata),
                "symbol": item.symbol,
            }
            for item in sorted(series, key=lambda item: item.symbol)
        ],
        "start_date": start_date,
        "timeframe": timeframe,
    }


def _market_data_snapshot(
    *,
    symbol: str,
    bars: list[AlpacaBarRecord],
    request_metadata: AlpacaRequestMetadataResponse,
    benchmark_symbol: str,
    benchmark_bars: list[AlpacaBarRecord],
    benchmark_metadata: AlpacaRequestMetadataResponse,
    start_date: str,
    end_date: str,
    timeframe: str,
    adjustment: str,
) -> BacktestMarketDataSnapshotResponse:
    series_by_symbol: dict[str, BacktestMarketDataSeriesResponse] = {}
    for current_symbol, current_bars, current_metadata in (
        (symbol, bars, request_metadata),
        (benchmark_symbol, benchmark_bars, benchmark_metadata),
    ):
        series_by_symbol[current_symbol] = BacktestMarketDataSeriesResponse(
            symbol=current_symbol,
            bars=[_snapshot_bar(bar) for bar in current_bars],
            request_metadata=current_metadata,
        )

    series = list(series_by_symbol.values())
    provider = series[0].request_metadata.provider
    provider_environment = series[0].request_metadata.provider_environment
    if any(
        item.request_metadata.provider != provider
        or item.request_metadata.provider_environment != provider_environment
        for item in series
    ):
        raise HTTPException(
            status_code=503,
            detail="BACKTEST_MARKET_DATA_METADATA_MISMATCH",
        )
    payload = _snapshot_content_payload(
        provider=provider,
        provider_environment=provider_environment,
        timeframe=timeframe,
        adjustment=adjustment,
        start_date=start_date,
        end_date=end_date,
        series=series,
    )
    content_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return BacktestMarketDataSnapshotResponse(
        snapshot_id=f"mds-{content_hash[:32]}",
        provider=provider,
        provider_environment=provider_environment,
        timeframe=timeframe,
        adjustment=adjustment,
        start_date=start_date,
        end_date=end_date,
        series=series,
        content_hash=content_hash,
        captured_at=_timestamp(),
        retention_days=180,
    )


def _validated_snapshot(
    result: BacktestResultResponse,
    *,
    check_expiry: bool = True,
) -> BacktestMarketDataSnapshotResponse:
    snapshot = result.market_data_snapshot
    if snapshot is None:
        raise HTTPException(
            status_code=409,
            detail="BACKTEST_MARKET_DATA_SNAPSHOT_MISSING",
        )
    series_symbols = [item.symbol for item in snapshot.series]
    required_symbols = {result.symbol, result.benchmark_symbol}
    if (
        snapshot.provider != result.request_metadata.provider
        or snapshot.provider_environment != result.request_metadata.provider_environment
        or snapshot.timeframe != result.timeframe
        or snapshot.adjustment != result.adjustment
        or snapshot.start_date != result.start_date
        or snapshot.end_date != result.end_date
        or len(series_symbols) != len(set(series_symbols))
        or not required_symbols.issubset(set(series_symbols))
        or any(
            not item.bars or any(bar.symbol != item.symbol for bar in item.bars)
            for item in snapshot.series
        )
    ):
        raise HTTPException(
            status_code=409,
            detail="BACKTEST_MARKET_DATA_SNAPSHOT_BINDING_MISMATCH",
        )
    payload = _snapshot_content_payload(
        provider=snapshot.provider,
        provider_environment=snapshot.provider_environment,
        timeframe=snapshot.timeframe,
        adjustment=snapshot.adjustment,
        start_date=snapshot.start_date,
        end_date=snapshot.end_date,
        series=snapshot.series,
    )
    content_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if (
        content_hash != snapshot.content_hash
        or snapshot.snapshot_id != f"mds-{content_hash[:32]}"
    ):
        raise HTTPException(
            status_code=409,
            detail="BACKTEST_MARKET_DATA_SNAPSHOT_VERSION_MISMATCH",
        )
    if check_expiry and market_data_snapshot_is_expired(result):
        raise HTTPException(
            status_code=410,
            detail="BACKTEST_MARKET_DATA_SNAPSHOT_EXPIRED",
        )
    return snapshot


def market_data_snapshot_is_valid(
    result: BacktestResultResponse,
    *,
    check_expiry: bool = True,
) -> bool:
    try:
        _validated_snapshot(result, check_expiry=check_expiry)
    except HTTPException:
        return False
    return True


def _derive_benchmark_delta_pct(result: BacktestResultResponse) -> float | None:
    if (
        result.status != "completed"
        or result.benchmark_return_pct is None
        or result.failure_cases
    ):
        return None
    snapshot = result.market_data_snapshot
    if snapshot is None:
        return None
    primary_series = next(
        (series for series in snapshot.series if series.symbol == result.symbol),
        None,
    )
    benchmark_series = next(
        (
            series
            for series in snapshot.series
            if series.symbol == result.benchmark_symbol
        ),
        None,
    )
    if primary_series is None or benchmark_series is None:
        return None
    if not _benchmark_evaluation_period_matches(
        [bar.timestamp for bar in primary_series.bars],
        [bar.timestamp for bar in benchmark_series.bars],
    ):
        return None
    if any(
        not math.isfinite(bar.close) or bar.close <= 0
        for bar in (*primary_series.bars, *benchmark_series.bars)
    ):
        return None
    return round(result.total_return_pct - result.benchmark_return_pct, 2)


def _prune_expired_backtest_results(
    platform_account_id: str,
    *,
    store: BacktestRepository | None = None,
) -> BacktestRepository:
    active_store = store or default_backtest_store()
    prune_expired = getattr(active_store, "prune_expired", None)
    if prune_expired is not None:
        prune_expired(platform_account_id)
    return active_store


def _strategy_metadata(strategy_version_id: str, symbol: str) -> dict[str, str]:
    return SAMPLE_BACKTEST_STRATEGIES.get(
        strategy_version_id,
        {
            "strategy_id": f"strat-{symbol.lower()}-cash",
            "strategy_name": f"{symbol} vs Cash",
        },
    )


def _backtest_id(platform_account_id: str, input_hash: str) -> str:
    return f"bt-{platform_account_id[:8]}-{input_hash[:32]}"


def _max_drawdown_pct(equity_values: list[float]) -> float:
    if not equity_values:
        return 0
    peak = equity_values[0]
    max_drawdown = 0.0
    for equity in equity_values:
        peak = max(peak, equity)
        drawdown = ((equity - peak) / peak) * 100
        max_drawdown = min(max_drawdown, drawdown)
    return round(max_drawdown, 2)


def _allocation_pct(value: float, total: float) -> float:
    if total <= 0:
        return 0
    return round((value / total) * 100, 2)


def _annualized_return_pct(
    total_return_pct: float,
    start_date: str,
    end_date: str,
) -> float:
    days = max((_parse_date(end_date) - _parse_date(start_date)).days, 1)
    years = days / 365.25
    if total_return_pct <= -100:
        return -100.0
    return round(((1 + total_return_pct / 100) ** (1 / years) - 1) * 100, 2)


def _volatility_pct(equity_values: list[float]) -> float:
    returns = [
        (current - previous) / previous
        for previous, current in zip(equity_values, equity_values[1:], strict=False)
        if previous > 0
    ]
    return round(pstdev(returns) * math.sqrt(252) * 100, 2) if returns else 0


def _portfolio_trade_notionals(
    *,
    initial_capital: float,
    bars: list[AlpacaBarRecord],
    stock_allocation_pct: float = 95,
    entry_index: int = 0,
    exit_index: int | None = None,
) -> tuple[float, float, float]:
    resolved_exit_index = len(bars) - 1 if exit_index is None else exit_index
    stock_notional = round(initial_capital * stock_allocation_pct / 100, 2)
    quantity = round(stock_notional / bars[entry_index].close, 6)
    exit_notional = round(quantity * bars[resolved_exit_index].close, 2)
    return stock_notional, quantity, exit_notional


def _primary_prices_are_invalid(bars: list[AlpacaBarRecord]) -> bool:
    return any(not math.isfinite(bar.close) or bar.close <= 0 for bar in bars)


def _turnover_pct(
    *,
    initial_capital: float,
    bars: list[AlpacaBarRecord],
    stock_allocation_pct: float = 95,
    entry_index: int = 0,
    exit_index: int | None = None,
) -> float:
    entry_notional, _quantity, exit_notional = _portfolio_trade_notionals(
        initial_capital=initial_capital,
        bars=bars,
        stock_allocation_pct=stock_allocation_pct,
        entry_index=entry_index,
        exit_index=exit_index,
    )
    return round((entry_notional + exit_notional) / initial_capital * 100, 2)


def _portfolio_equity_snapshots(
    *,
    initial_capital: float,
    bars: list[AlpacaBarRecord],
    fees_pct: float,
    slippage_pct: float,
    stock_allocation_pct: float = 95,
    entry_index: int = 0,
    exit_index: int | None = None,
) -> list[tuple[float, float, float]]:
    resolved_exit_index = len(bars) - 1 if exit_index is None else exit_index
    stock_notional, quantity, _exit_notional = _portfolio_trade_notionals(
        initial_capital=initial_capital,
        bars=bars,
        stock_allocation_pct=stock_allocation_pct,
        entry_index=entry_index,
        exit_index=resolved_exit_index,
    )
    cost_rate = (fees_pct + slippage_pct) / 100
    entry_cost = round(stock_notional * cost_rate, 2)
    cash_balance = round(initial_capital, 2)
    snapshots: list[tuple[float, float, float]] = []

    for index, bar in enumerate(bars):
        if index < entry_index:
            stock_market_value = 0
            cash_value = cash_balance
        elif index == entry_index:
            cash_balance = round(initial_capital - stock_notional - entry_cost, 2)
            stock_market_value = round(quantity * bar.close, 2)
            cash_value = cash_balance
        elif index < resolved_exit_index:
            stock_market_value = round(quantity * bar.close, 2)
            cash_value = cash_balance
        elif index == resolved_exit_index:
            stock_market_value = 0
            cash_balance = round(
                cash_balance + quantity * bar.close - quantity * bar.close * cost_rate,
                2,
            )
            cash_value = cash_balance
        else:
            stock_market_value = 0
            cash_value = cash_balance
        snapshots.append(
            (round(stock_market_value + cash_value, 2), stock_market_value, cash_value)
        )

    return snapshots


def _strategy_trade_indices(
    bars: list[AlpacaBarRecord],
    strategy_definition: dict[str, object],
) -> tuple[int, int]:
    if not strategy_definition:
        return 0, len(bars) - 1

    closes = [bar.close for bar in bars]

    def moving_average(index: int, days: int) -> float:
        window_start = max(0, index - max(days, 1) + 1)
        window = closes[window_start : index + 1]
        return sum(window) / len(window)

    entry_days = int(strategy_definition.get("entry_moving_average_days") or 1)
    exit_days = int(strategy_definition.get("exit_moving_average_days") or 1)
    entry_index = next(
        (
            index
            for index, bar in enumerate(bars)
            if bar.close >= moving_average(index, entry_days)
        ),
        0,
    )
    exit_index = next(
        (
            index
            for index in range(entry_index + 1, len(bars))
            if bars[index].close < moving_average(index, exit_days)
        ),
        len(bars) - 1,
    )
    resolved_exit_index = min(
        max(exit_index, entry_index + 1),
        len(bars) - 1,
    )
    return entry_index, resolved_exit_index


def _decision_counts(
    *,
    bars: list[AlpacaBarRecord],
    strategy_definition: dict[str, object],
) -> tuple[BacktestDecisionCountsResponse, int, int]:
    if not strategy_definition:
        return (
            BacktestDecisionCountsResponse(
                buy=1,
                hold_stock=max(len(bars) - 3, 0),
                sell=1,
                hold_cash=1,
                rebalance=0,
                pause=0,
            ),
            0,
            len(bars) - 1,
        )

    entry_index, exit_index = _strategy_trade_indices(bars, strategy_definition)
    hold_stock = max(exit_index - entry_index - 1, 0)
    hold_cash = max(len(bars) - hold_stock - 2, 0)
    return (
        BacktestDecisionCountsResponse(
            buy=1,
            hold_stock=hold_stock,
            sell=1,
            hold_cash=hold_cash,
            rebalance=0,
            pause=0,
        ),
        entry_index,
        exit_index,
    )


def _backtest_row(result: BacktestResultResponse) -> dict[str, object]:
    status = {
        "queued": "queued",
        "running": "running",
        "completed": "succeeded",
        "failed": "failed",
        "cancelled": "canceled",
    }[result.status]
    return {
        "id": result.backtest_id,
        "platform_account_id": result.platform_account_id,
        "strategy_version_id": result.strategy_version_id,
        "status": status,
        "started_at": datetime.fromisoformat(result.started_at.replace("Z", "+00:00")),
        "completed_at": (
            datetime.fromisoformat(result.completed_at.replace("Z", "+00:00"))
            if result.completed_at
            else None
        ),
        "data_hash": (
            result.market_data_snapshot.content_hash
            if result.market_data_snapshot is not None
            else None
        ),
        "metrics": Jsonb(result.model_dump(mode="json")),
        "error_message": ";".join(result.failure_cases) or None,
    }


def _bars_for_backtest(
    result: BacktestResultResponse,
    *,
    gateway: StaticAlpacaHistoricalBarsGateway | None = None,
) -> list[AlpacaBarRecord]:
    del gateway
    snapshot = _validated_snapshot(result)
    series = next(
        (item for item in snapshot.series if item.symbol == result.symbol),
        None,
    )
    if series is None:
        raise HTTPException(
            status_code=409,
            detail="BACKTEST_MARKET_DATA_SYMBOL_MISSING",
        )
    bars = [
        AlpacaBarRecord(
            symbol=bar.symbol,
            timestamp=bar.timestamp,
            close=bar.close,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            volume=bar.volume,
        )
        for bar in series.bars
    ]
    if len(bars) < 2:
        raise HTTPException(status_code=422, detail="BACKTEST_BARS_INSUFFICIENT")
    return bars


_BENCHMARK_DATA_FAILURES = frozenset(
    {
        "BENCHMARK_BARS_INSUFFICIENT",
        "BENCHMARK_MARKET_DATA_COVERAGE_INCOMPLETE",
        "BENCHMARK_PRICES_INVALID",
        "BENCHMARK_COVERAGE_INCOMPLETE",
        "BENCHMARK_EVALUATION_PERIOD_MISMATCH",
    }
)


def _assert_benchmark_data_usable(result: BacktestResultResponse) -> None:
    failures = [
        failure
        for failure in result.failure_cases
        if failure in _BENCHMARK_DATA_FAILURES
    ]
    if failures:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "BACKTEST_BENCHMARK_DATA_INVALID",
                "reasons": failures,
            },
        )


def build_backtest_trades(
    result: BacktestResultResponse,
    *,
    gateway: StaticAlpacaHistoricalBarsGateway | None = None,
) -> list[BacktestTradeResponse]:
    _assert_benchmark_data_usable(result)
    if "PRIMARY_PRICES_INVALID" in result.failure_cases:
        return []
    bars = _bars_for_backtest(result, gateway=gateway)
    entry_index, exit_index = _strategy_trade_indices(
        bars,
        result.strategy_definition,
    )
    first_bar = bars[entry_index]
    last_bar = bars[exit_index]
    stock_notional, quantity, exit_notional = _portfolio_trade_notionals(
        initial_capital=result.initial_capital,
        bars=bars,
        stock_allocation_pct=result.target_stock_allocation_pct,
        entry_index=entry_index,
        exit_index=exit_index,
    )
    cost_rate = (result.fees_pct + result.slippage_pct) / 100
    entry_cost = round(stock_notional * cost_rate, 2)
    starting_cash = round(result.initial_capital - stock_notional - entry_cost, 2)
    exit_cost = round(exit_notional * cost_rate, 2)
    ending_cash = round(starting_cash + exit_notional - exit_cost, 2)
    exit_reason = (
        "EXIT_SIGNAL_ACTIVE" if exit_index < len(bars) - 1 else "BACKTEST_PERIOD_CLOSED"
    )

    return [
        BacktestTradeResponse(
            trade_id=f"tr-{result.backtest_id}-buy",
            backtest_id=result.backtest_id,
            platform_account_id=result.platform_account_id,
            strategy_id=result.strategy_id,
            strategy_version_id=result.strategy_version_id,
            symbol=result.symbol,
            side="buy",
            quantity=quantity,
            price=first_bar.close,
            notional=stock_notional,
            cash_balance_after=starting_cash,
            stock_allocation_after_pct=result.target_stock_allocation_pct,
            cash_allocation_after_pct=round(
                100 - result.target_stock_allocation_pct,
                2,
            ),
            decision_action="BUY",
            reason_codes=["ENTRY_SIGNAL_ACTIVE", "TARGET_STOCK_ALLOCATION_SET"],
            executed_at=first_bar.timestamp,
        ),
        BacktestTradeResponse(
            trade_id=f"tr-{result.backtest_id}-sell",
            backtest_id=result.backtest_id,
            platform_account_id=result.platform_account_id,
            strategy_id=result.strategy_id,
            strategy_version_id=result.strategy_version_id,
            symbol=result.symbol,
            side="sell",
            quantity=quantity,
            price=last_bar.close,
            notional=exit_notional,
            cash_balance_after=ending_cash,
            stock_allocation_after_pct=0,
            cash_allocation_after_pct=100,
            decision_action="SELL",
            reason_codes=[exit_reason, "MOVE_STOCK_TO_CASH"],
            executed_at=last_bar.timestamp,
        ),
    ]


def build_backtest_equity_curve(
    result: BacktestResultResponse,
    *,
    gateway: StaticAlpacaHistoricalBarsGateway | None = None,
) -> list[BacktestEquityCurvePointResponse]:
    _assert_benchmark_data_usable(result)
    if "PRIMARY_PRICES_INVALID" in result.failure_cases:
        return []
    bars = _bars_for_backtest(result, gateway=gateway)
    entry_index, exit_index = _strategy_trade_indices(
        bars,
        result.strategy_definition,
    )
    snapshots = _portfolio_equity_snapshots(
        initial_capital=result.initial_capital,
        bars=bars,
        fees_pct=result.fees_pct,
        slippage_pct=result.slippage_pct,
        stock_allocation_pct=result.target_stock_allocation_pct,
        entry_index=entry_index,
        exit_index=exit_index,
    )
    peak_equity = result.initial_capital
    curve: list[BacktestEquityCurvePointResponse] = []

    for bar, (equity, stock_market_value, cash_value) in zip(
        bars, snapshots, strict=True
    ):
        peak_equity = max(peak_equity, equity)
        drawdown_pct = round(((equity - peak_equity) / peak_equity) * 100, 2)

        curve.append(
            BacktestEquityCurvePointResponse(
                backtest_id=result.backtest_id,
                platform_account_id=result.platform_account_id,
                timestamp=bar.timestamp,
                equity=equity,
                stock_market_value=stock_market_value,
                cash_balance=cash_value,
                stock_allocation_pct=_allocation_pct(stock_market_value, equity),
                cash_allocation_pct=_allocation_pct(cash_value, equity),
                drawdown_pct=drawdown_pct,
            )
        )

    return curve


def run_single_stock_backtest(
    platform_account_id: str,
    request: CreateBacktestRequest,
    *,
    asset_gateway: StaticAlpacaAssetGateway | AlpacaPaperTradingGateway | None = None,
    gateway: (
        StaticAlpacaHistoricalBarsGateway | AlpacaPaperTradingGateway | None
    ) = None,
    strategy_id: str | None = None,
    strategy_name: str | None = None,
    strategy_definition: dict[str, object] | None = None,
) -> BacktestResultResponse:
    started_at = _timestamp()
    start = _parse_date(request.start_date)
    end = _parse_date(request.end_date)
    if start >= end:
        raise HTTPException(status_code=422, detail="BACKTEST_DATE_RANGE_INVALID")

    symbol = (
        validate_tradable_alpaca_asset(request.symbol, gateway=asset_gateway).symbol
        if asset_gateway is not None
        else normalize_alpaca_symbol(request.symbol)
    )
    benchmark_symbol = (
        validate_tradable_alpaca_asset(
            request.benchmark_symbol,
            gateway=asset_gateway,
        ).symbol
        if asset_gateway is not None
        else normalize_alpaca_symbol(request.benchmark_symbol)
    )
    adapter = gateway or resolve_account_historical_bars_gateway(platform_account_id)
    bars, request_metadata = adapter.fetch_bars(
        symbol=symbol,
        start_date=request.start_date,
        end_date=request.end_date,
        timeframe=request.timeframe,
        adjustment=request.adjustment,
    )
    if len(bars) < 2:
        raise HTTPException(
            status_code=422,
            detail=(
                {"code": "BACKTEST_MARKET_DATA_COVERAGE_INCOMPLETE", "symbol": symbol}
                if request_metadata.source == "provider"
                else "BACKTEST_BARS_INSUFFICIENT"
            ),
        )
    primary_failure = (
        "PRIMARY_PRICES_INVALID" if _primary_prices_are_invalid(bars) else None
    )
    active_strategy_definition = strategy_definition or {}
    if active_strategy_definition and active_strategy_definition.get(
        "strategy_version_id"
    ) not in (None, request.strategy_version_id):
        raise HTTPException(
            status_code=422,
            detail="BACKTEST_STRATEGY_DEFINITION_MISMATCH",
        )
    target_stock_allocation_pct = float(
        active_strategy_definition.get("target_stock_allocation_pct", 95)
    )
    if not 0 <= target_stock_allocation_pct <= 100:
        raise HTTPException(
            status_code=422,
            detail="BACKTEST_STRATEGY_ALLOCATION_INVALID",
        )
    benchmark_bars, benchmark_metadata = adapter.fetch_bars(
        symbol=benchmark_symbol,
        start_date=request.start_date,
        end_date=request.end_date,
        timeframe=request.timeframe,
        adjustment=request.adjustment,
    )
    benchmark_failure: str | None = None
    if len(benchmark_bars) < 2:
        benchmark_failure = (
            "BENCHMARK_MARKET_DATA_COVERAGE_INCOMPLETE"
            if benchmark_metadata.source == "provider"
            else "BENCHMARK_BARS_INSUFFICIENT"
        )
    elif any(not math.isfinite(bar.close) or bar.close <= 0 for bar in benchmark_bars):
        benchmark_failure = "BENCHMARK_PRICES_INVALID"
    elif not _benchmark_evaluation_period_matches(
        [bar.timestamp for bar in bars],
        [bar.timestamp for bar in benchmark_bars],
    ):
        benchmark_failure = "BENCHMARK_EVALUATION_PERIOD_MISMATCH"
    elif {bar.timestamp for bar in bars} - {bar.timestamp for bar in benchmark_bars}:
        benchmark_failure = "BENCHMARK_COVERAGE_INCOMPLETE"
    benchmark_return_pct = (
        None
        if benchmark_failure
        else round(
            (
                (benchmark_bars[-1].close - benchmark_bars[0].close)
                / benchmark_bars[0].close
            )
            * 100,
            2,
        )
    )

    if primary_failure:
        decision_counts = BacktestDecisionCountsResponse(
            buy=0,
            hold_stock=0,
            sell=0,
            hold_cash=len(bars),
            rebalance=0,
            pause=0,
        )
        entry_index = 0
        exit_index = len(bars) - 1
        turnover_pct = 0.0
        portfolio_equity_values = [request.initial_capital]
        total_return_pct = 0.0
        non_positive_equity = False
        time_in_cash_pct = 100.0
        time_in_stock_pct = 0.0
    else:
        decision_counts, entry_index, exit_index = _decision_counts(
            bars=bars,
            strategy_definition=active_strategy_definition,
        )
        turnover_pct = _turnover_pct(
            initial_capital=request.initial_capital,
            bars=bars,
            stock_allocation_pct=target_stock_allocation_pct,
            entry_index=entry_index,
            exit_index=exit_index,
        )
        portfolio_snapshots = _portfolio_equity_snapshots(
            initial_capital=request.initial_capital,
            bars=bars,
            fees_pct=request.fees_pct,
            slippage_pct=request.slippage_pct,
            stock_allocation_pct=target_stock_allocation_pct,
            entry_index=entry_index,
            exit_index=exit_index,
        )
        portfolio_equity_values = [request.initial_capital]
        portfolio_equity_values.extend(
            equity for equity, _stock_value, _cash_value in portfolio_snapshots
        )
        total_return_pct = round(
            (
                (portfolio_equity_values[-1] - request.initial_capital)
                / request.initial_capital
            )
            * 100,
            2,
        )
        non_positive_equity = any(equity <= 0 for equity in portfolio_equity_values)
        time_in_cash_pct = round((decision_counts.hold_cash / len(bars)) * 100, 2)
        time_in_stock_pct = round(100 - time_in_cash_pct, 2)
    strategy_metadata = (
        {
            "strategy_id": strategy_id,
            "strategy_name": strategy_name or f"{symbol} vs Cash",
        }
        if strategy_id is not None
        else _strategy_metadata(request.strategy_version_id, symbol)
    )
    market_data_snapshot = _market_data_snapshot(
        symbol=symbol,
        bars=bars,
        request_metadata=request_metadata,
        benchmark_symbol=benchmark_symbol,
        benchmark_bars=benchmark_bars,
        benchmark_metadata=benchmark_metadata,
        start_date=request.start_date,
        end_date=request.end_date,
        timeframe=request.timeframe,
        adjustment=request.adjustment,
    )
    input_hash = _input_hash(
        platform_account_id,
        request,
        market_data_hash=market_data_snapshot.content_hash,
    )
    failure_cases = [
        failure for failure in (primary_failure, benchmark_failure) if failure
    ]
    if non_positive_equity:
        failure_cases.append("PORTFOLIO_EQUITY_NON_POSITIVE")
    missing_data_flags = [
        failure for failure in (primary_failure, benchmark_failure) if failure
    ]
    status = "failed" if failure_cases else "completed"
    benchmark_delta_pct = (
        round(total_return_pct - benchmark_return_pct, 2)
        if benchmark_return_pct is not None
        and not primary_failure
        and not non_positive_equity
        else None
    )
    entry_moving_average_days = active_strategy_definition.get(
        "entry_moving_average_days"
    )
    exit_moving_average_days = active_strategy_definition.get(
        "exit_moving_average_days"
    )

    return BacktestResultResponse(
        backtest_id=_backtest_id(platform_account_id, input_hash),
        platform_account_id=platform_account_id,
        strategy_id=strategy_metadata["strategy_id"],
        strategy_version_id=request.strategy_version_id,
        strategy_name=strategy_metadata["strategy_name"],
        strategy_type="single_stock_vs_cash",
        symbol=symbol,
        benchmark_symbol=benchmark_symbol,
        start_date=request.start_date,
        end_date=request.end_date,
        timeframe=request.timeframe,
        adjustment=request.adjustment,
        status=status,
        input_hash=input_hash,
        initial_capital=request.initial_capital,
        total_return_pct=total_return_pct,
        annualized_return_pct=(
            _annualized_return_pct(
                total_return_pct,
                request.start_date,
                request.end_date,
            )
            if not non_positive_equity
            else -100.0
        ),
        benchmark_return_pct=benchmark_return_pct,
        benchmark_delta_pct=benchmark_delta_pct,
        max_drawdown_pct=_max_drawdown_pct(portfolio_equity_values),
        turnover_pct=turnover_pct,
        time_in_stock_pct=time_in_stock_pct,
        time_in_cash_pct=time_in_cash_pct,
        decision_counts=decision_counts,
        bar_count=len(bars),
        missing_data_flags=missing_data_flags,
        request_metadata=request_metadata,
        market_data_snapshot=market_data_snapshot,
        warnings=[],
        started_at=started_at,
        completed_at=_timestamp() if status == "completed" else None,
        universe_symbols=[symbol, "CASH"],
        target_stock_allocation_pct=target_stock_allocation_pct,
        strategy_definition=active_strategy_definition,
        fees_pct=request.fees_pct,
        slippage_pct=request.slippage_pct,
        volatility_pct=_volatility_pct(portfolio_equity_values),
        assumptions=[
            "Long-only single-stock versus cash allocation",
            f"{target_stock_allocation_pct:g}% stock allocation and "
            f"{100 - target_stock_allocation_pct:g}% cash allocation",
            "No margin, shorting, or options",
            *(
                [
                    f"Entry moving average: {entry_moving_average_days} bars",
                    f"Exit moving average: {exit_moving_average_days} bars",
                ]
                if entry_moving_average_days and exit_moving_average_days
                else []
            ),
            f"Fees applied at {request.fees_pct:g}% per 100% turnover",
            f"Slippage applied at {request.slippage_pct:g}% per 100% turnover",
        ],
        limitations=(
            [
                "The static adapter uses deterministic fixture bars for local and "
                "test execution",
            ]
            if request_metadata.source == "static_fixture"
            else [
                "Provider bars are normalized before the backtest runtime consumes "
                "them",
            ]
        ),
        failure_cases=failure_cases,
    )


def sample_backtest_results(platform_account_id: str) -> list[BacktestResultResponse]:
    if not is_static_alpaca_data_enabled():
        return []
    asset_gateway = StaticAlpacaAssetGateway()
    historical_gateway = StaticAlpacaHistoricalBarsGateway()
    results = [
        run_single_stock_backtest(
            platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-aapl-cash-v1",
                symbol="AAPL",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            asset_gateway=asset_gateway,
            gateway=historical_gateway,
        ),
        run_single_stock_backtest(
            platform_account_id,
            CreateBacktestRequest(
                strategy_version_id="strat-spy-cash-v2",
                symbol="SPY",
                start_date="2021-01-01",
                end_date="2025-12-31",
                initial_capital=100000,
                benchmark_symbol="SPY",
            ),
            asset_gateway=asset_gateway,
            gateway=historical_gateway,
        ),
    ]
    return [
        result.model_copy(
            update={
                "backtest_id": (
                    f"bt-{result.strategy_version_id}-{result.symbol.lower()}"
                )
            }
        )
        for result in results
    ]


def persist_backtest_result(
    result: BacktestResultResponse,
    *,
    store: BacktestRepository | None = None,
) -> BacktestResultResponse:
    active_store = _prune_expired_backtest_results(
        result.platform_account_id,
        store=store,
    )
    if result.market_data_snapshot is not None:
        from app.operations import get_retention_policy

        retention_days = get_retention_policy(
            result.platform_account_id
        ).backtest_results_days
        result = result.model_copy(
            update={
                "market_data_snapshot": result.market_data_snapshot.model_copy(
                    update={"retention_days": retention_days}
                )
            }
        )
    return active_store.save(result)


def list_backtest_results(
    platform_account_id: str,
    *,
    store: BacktestRepository | None = None,
) -> list[BacktestResultResponse]:
    active_store = _prune_expired_backtest_results(
        platform_account_id,
        store=store,
    )
    results = {
        result.input_hash: result
        for result in sample_backtest_results(platform_account_id)
    }
    for result in active_store.list(platform_account_id):
        # A persisted result is the immutable source of truth for its input.
        # Keep non-overlapping read-only demo fixtures available for comparison
        # views, but never let one hide stored evidence.
        results[result.input_hash] = result
    return list(results.values())


def list_persisted_backtest_results(
    platform_account_id: str,
    *,
    store: BacktestRepository | None = None,
) -> list[BacktestResultResponse]:
    active_store = _prune_expired_backtest_results(
        platform_account_id,
        store=store,
    )
    return active_store.list(platform_account_id)


def get_backtest_result(
    platform_account_id: str,
    backtest_id: str,
) -> BacktestResultResponse:
    persisted = _get_persisted_backtest_result(platform_account_id, backtest_id)
    if persisted is not None:
        return persisted
    for result in sample_backtest_results(platform_account_id):
        if result.backtest_id == backtest_id:
            return result
    raise HTTPException(status_code=404, detail="BACKTEST_NOT_FOUND")


def get_persisted_backtest_result(
    platform_account_id: str,
    backtest_id: str,
) -> BacktestResultResponse:
    result = _get_persisted_backtest_result(platform_account_id, backtest_id)
    if result is None:
        raise HTTPException(status_code=404, detail="BACKTEST_NOT_FOUND")
    return result


def _get_persisted_backtest_result(
    platform_account_id: str,
    backtest_id: str,
) -> BacktestResultResponse | None:
    return default_backtest_store().get(platform_account_id, backtest_id)


def get_backtest_trades(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestTradeResponse]:
    return build_backtest_trades(get_backtest_result(platform_account_id, backtest_id))


def get_backtest_equity_curve(
    platform_account_id: str,
    backtest_id: str,
) -> list[BacktestEquityCurvePointResponse]:
    return build_backtest_equity_curve(
        get_backtest_result(platform_account_id, backtest_id)
    )
