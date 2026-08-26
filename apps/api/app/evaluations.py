from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal, Protocol

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from stakes_runtime.database import PostgresConnectionPool

from app.config import settings
from app.schemas import (
    BacktestResultResponse,
    CreateEvaluationScorecardRequest,
    EvaluationGateResponse,
    EvaluationMetricSnapshotRequest,
    EvaluationReviewerDecisionResponse,
    EvaluationScorecardResponse,
    UserProfileResponse,
)

MAX_DRAWDOWN_PCT = -20.0
MAX_TURNOVER_PCT = 100.0
MIN_BAR_COUNT = 2
MIN_TRADE_COUNT = 2
MIN_CONFIDENCE_SCORE = 55
EvaluationSection = Literal[
    "backtest_evidence",
    "backtest_quality",
    "risk_policy",
    "turnover_cost",
    "data_sufficiency",
    "trade_sufficiency",
    "benchmark_comparison",
    "ai_confidence",
    "human_review",
    "paper_mode",
]
EvaluationStatus = Literal["pass", "watch", "fail"]


def _timestamp() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class EvaluationScorecardRepository(Protocol):
    def get(
        self,
        platform_account_id: str,
        evaluation_id: str,
    ) -> EvaluationScorecardResponse | None: ...

    def list(
        self,
        platform_account_id: str,
        strategy_version_id: str,
    ) -> list[EvaluationScorecardResponse]: ...

    def upsert(self, scorecard: EvaluationScorecardResponse) -> None: ...


class EvaluationScorecardStore:
    """In-process scorecard store for unit tests and local auth mode."""

    def __init__(self) -> None:
        self._scorecards: dict[str, EvaluationScorecardResponse] = {}

    def get(
        self,
        platform_account_id: str,
        evaluation_id: str,
    ) -> EvaluationScorecardResponse | None:
        scorecard = self._scorecards.get(evaluation_id)
        if scorecard is None or scorecard.platform_account_id != platform_account_id:
            return None
        return scorecard

    def upsert(self, scorecard: EvaluationScorecardResponse) -> None:
        existing = self._scorecards.get(scorecard.evaluation_id)
        if existing is not None:
            if existing.model_dump(mode="json") != scorecard.model_dump(mode="json"):
                raise HTTPException(
                    status_code=409,
                    detail="EVALUATION_SCORECARD_IMMUTABLE_CONFLICT",
                )
            return
        self._scorecards[scorecard.evaluation_id] = scorecard

    def list(
        self,
        platform_account_id: str,
        strategy_version_id: str,
    ) -> list[EvaluationScorecardResponse]:
        return [
            scorecard
            for scorecard in self._scorecards.values()
            if scorecard.platform_account_id == platform_account_id
            and scorecard.strategy_version_id == strategy_version_id
        ]


class PostgresEvaluationScorecardStore:
    """Postgres-backed evaluation scorecard store keyed by evaluation id."""

    def __init__(
        self, database_url: str, *, pool: PostgresConnectionPool | None = None
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def get(
        self,
        platform_account_id: str,
        evaluation_id: str,
    ) -> EvaluationScorecardResponse | None:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select scorecard
                    from evaluation_scorecards
                    where id = %s and platform_account_id = %s
                    """,
                    (evaluation_id, platform_account_id),
                )
                row = cursor.fetchone()
        if row is None:
            return None
        return EvaluationScorecardResponse.model_validate(row[0])

    def list(
        self,
        platform_account_id: str,
        strategy_version_id: str,
    ) -> list[EvaluationScorecardResponse]:
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    select scorecard
                    from evaluation_scorecards
                    where platform_account_id = %s
                      and strategy_version_id = %s
                    order by created_at desc, id desc
                    """,
                    (platform_account_id, strategy_version_id),
                )
                rows = cursor.fetchall()
        return [EvaluationScorecardResponse.model_validate(row[0]) for row in rows]

    def upsert(self, scorecard: EvaluationScorecardResponse) -> None:
        row = _scorecard_row(scorecard)
        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    insert into evaluation_scorecards (
                      id,
                      platform_account_id,
                      supabase_user_id,
                      supabase_profile_id,
                      strategy_version_id,
                      backtest_run_id,
                      optimization_run_id,
                      score,
                      verdict,
                      scorecard,
                      created_by_user_id,
                      created_at
                    )
                    values (
                      %(id)s,
                      %(platform_account_id)s,
                      %(supabase_user_id)s,
                      %(supabase_profile_id)s,
                      %(strategy_version_id)s,
                      %(backtest_run_id)s,
                      %(optimization_run_id)s,
                      %(score)s,
                      %(verdict)s,
                      %(scorecard)s,
                      %(created_by_user_id)s,
                      %(created_at)s
                    )
                    on conflict (id) do nothing
                    """,
                    row,
                )
                if cursor.rowcount == 0:
                    cursor.execute(
                        "select scorecard from evaluation_scorecards where id = %s",
                        (scorecard.evaluation_id,),
                    )
                    existing_row = cursor.fetchone()
                    if existing_row is None:
                        raise HTTPException(
                            status_code=409,
                            detail="EVALUATION_SCORECARD_IMMUTABLE_CONFLICT",
                        )
                    existing = EvaluationScorecardResponse.model_validate(
                        existing_row[0]
                    )
                    if existing.model_dump(mode="json") != scorecard.model_dump(
                        mode="json"
                    ):
                        raise HTTPException(
                            status_code=409,
                            detail="EVALUATION_SCORECARD_IMMUTABLE_CONFLICT",
                        )

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_memory_store = EvaluationScorecardStore()
_postgres_store: PostgresEvaluationScorecardStore | None = None


def default_evaluation_scorecard_store() -> EvaluationScorecardRepository:
    if settings.evaluation_scorecard_store == "memory":
        return _memory_store
    if settings.evaluation_scorecard_store != "postgres":
        raise RuntimeError(
            "STAKES_EVALUATION_SCORECARD_STORE must be memory or postgres"
        )

    global _postgres_store
    if _postgres_store is None:
        from app.database import database_pool

        _postgres_store = PostgresEvaluationScorecardStore(
            settings.database_url, pool=database_pool
        )
    return _postgres_store


def create_evaluation_scorecard(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    request: CreateEvaluationScorecardRequest,
    reviewer: UserProfileResponse,
    store: EvaluationScorecardRepository | None = None,
) -> EvaluationScorecardResponse:
    scorecard = build_evaluation_scorecard(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        request=request,
        reviewer=reviewer,
    )
    (store or default_evaluation_scorecard_store()).upsert(scorecard)
    return scorecard


def get_evaluation_scorecard(
    platform_account_id: str,
    evaluation_id: str,
    *,
    store: EvaluationScorecardRepository | None = None,
) -> EvaluationScorecardResponse:
    scorecard = (store or default_evaluation_scorecard_store()).get(
        platform_account_id,
        evaluation_id,
    )
    if scorecard is None:
        raise HTTPException(status_code=404, detail="EVALUATION_SCORECARD_NOT_FOUND")
    return scorecard


def build_evaluation_scorecard(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    request: CreateEvaluationScorecardRequest,
    reviewer: UserProfileResponse,
) -> EvaluationScorecardResponse:
    evaluation_request = request.model_copy(
        update={
            "metrics": _metrics_from_persisted_backtest(
                platform_account_id=platform_account_id,
                strategy_version_id=strategy_version_id,
                request=request,
            )
        }
    )
    gates = _evaluation_gates(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        request=evaluation_request,
    )
    score = _score(gates)
    verdict = _verdict(gates)
    reviewer_decision = EvaluationReviewerDecisionResponse(
        decision=evaluation_request.reviewer_decision,
        decided_by_user_id=reviewer.user_id,
        notes=evaluation_request.reviewer_notes,
        decided_at=_timestamp(),
    )
    evaluation_id = _evaluation_id(
        platform_account_id=platform_account_id,
        strategy_version_id=strategy_version_id,
        backtest_run_id=evaluation_request.backtest_run_id,
        optimization_run_id=evaluation_request.optimization_run_id,
    )
    response = EvaluationScorecardResponse(
        evaluation_id=evaluation_id,
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        backtest_run_id=evaluation_request.backtest_run_id,
        optimization_run_id=evaluation_request.optimization_run_id,
        score=score,
        verdict=verdict,
        gates=gates,
        reviewer_decision=reviewer_decision,
        scorecard={},
        created_at=reviewer_decision.decided_at,
    )
    return response.model_copy(
        update={"scorecard": _scorecard_payload(response, evaluation_request)}
    )


def _metrics_from_persisted_backtest(
    *,
    platform_account_id: str,
    strategy_version_id: str,
    request: CreateEvaluationScorecardRequest,
) -> EvaluationMetricSnapshotRequest:
    if not request.backtest_run_id:
        return request.metrics

    from app.backtests import get_persisted_backtest_result

    try:
        result = get_persisted_backtest_result(
            platform_account_id,
            request.backtest_run_id,
        )
    except HTTPException:
        return request.metrics
    if result.strategy_version_id != strategy_version_id:
        return request.metrics

    return request.metrics.model_copy(
        update={
            "total_return_pct": result.total_return_pct,
            "annualized_return_pct": result.annualized_return_pct,
            "max_drawdown_pct": result.max_drawdown_pct,
            "turnover_pct": result.turnover_pct,
            "time_in_stock_pct": result.time_in_stock_pct,
            "time_in_cash_pct": result.time_in_cash_pct,
            "bar_count": result.bar_count,
            "trade_count": result.decision_counts.buy
            + result.decision_counts.sell,
            "benchmark_return_pct": result.benchmark_return_pct,
            "missing_data_flags": result.missing_data_flags,
        }
    )


def _evaluation_gates(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    request: CreateEvaluationScorecardRequest,
) -> list[EvaluationGateResponse]:
    metrics = request.metrics
    gates = [
        _backtest_evidence_gate(
            platform_account_id=platform_account_id,
            strategy_id=strategy_id,
            strategy_version_id=strategy_version_id,
            request=request,
        ),
        _gate(
            "backtest_quality",
            "pass"
            if metrics.total_return_pct >= 0 and metrics.annualized_return_pct >= 0
            else "fail",
            []
            if metrics.total_return_pct >= 0 and metrics.annualized_return_pct >= 0
            else ["BACKTEST_RETURN_NEGATIVE"],
            metric="total_return_pct",
            actual_value=metrics.total_return_pct,
            threshold="total_return_pct >= 0 and annualized_return_pct >= 0",
        ),
        _gate(
            "risk_policy",
            "pass" if metrics.max_drawdown_pct >= MAX_DRAWDOWN_PCT else "fail",
            []
            if metrics.max_drawdown_pct >= MAX_DRAWDOWN_PCT
            else ["MAX_DRAWDOWN_LIMIT_EXCEEDED"],
            metric="max_drawdown_pct",
            actual_value=metrics.max_drawdown_pct,
            threshold=f"max_drawdown_pct >= {MAX_DRAWDOWN_PCT:g}",
        ),
        _gate(
            "turnover_cost",
            "pass" if metrics.turnover_pct <= MAX_TURNOVER_PCT else "fail",
            []
            if metrics.turnover_pct <= MAX_TURNOVER_PCT
            else ["TURNOVER_LIMIT_EXCEEDED"],
            metric="turnover_pct",
            actual_value=metrics.turnover_pct,
            threshold=f"turnover_pct <= {MAX_TURNOVER_PCT:g}",
        ),
        _data_sufficiency_gate(request),
        _trade_sufficiency_gate(request),
        _benchmark_gate(request),
        _confidence_gate(request),
        _review_gate(request),
        _paper_mode_gate(request),
    ]
    return gates


def _backtest_evidence_gate(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    request: CreateEvaluationScorecardRequest,
) -> EvaluationGateResponse:
    if not request.backtest_run_id:
        return _gate(
            "backtest_evidence",
            "fail",
            ["BACKTEST_EVIDENCE_REQUIRED"],
            metric="backtest_run_id",
            threshold=(
                "backtest_run_id references a completed backtest for this "
                "strategy version"
            ),
        )

    from app.backtests import (
        get_persisted_backtest_result,
        market_data_snapshot_is_expired,
        market_data_snapshot_is_valid,
    )

    try:
        result = get_persisted_backtest_result(
            platform_account_id,
            request.backtest_run_id,
        )
    except HTTPException:
        return _gate(
            "backtest_evidence",
            "fail",
            ["BACKTEST_EVIDENCE_NOT_FOUND"],
            metric="backtest_run_id",
            threshold=(
                "backtest_run_id references a completed backtest for this "
                "strategy version"
            ),
        )

    reason_codes: list[str] = []
    if result.strategy_version_id != strategy_version_id:
        reason_codes.append("BACKTEST_STRATEGY_VERSION_MISMATCH")
    for reason_code in _backtest_policy_mismatch_codes(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        result=result,
    ):
        if reason_code not in reason_codes:
            reason_codes.append(reason_code)
    if result.status != "completed" or result.completed_at is None:
        reason_codes.append("BACKTEST_NOT_COMPLETED")
    if result.missing_data_flags:
        reason_codes.append("BACKTEST_DATA_MISSING")
    if result.failure_cases:
        reason_codes.append("BACKTEST_FAILURE_CASES_PRESENT")
    if result.market_data_snapshot is None:
        reason_codes.append("BACKTEST_MARKET_DATA_SNAPSHOT_MISSING")
    elif market_data_snapshot_is_expired(result):
        reason_codes.append("BACKTEST_MARKET_DATA_SNAPSHOT_EXPIRED")
    elif not market_data_snapshot_is_valid(result):
        reason_codes.append("BACKTEST_MARKET_DATA_SNAPSHOT_INVALID")

    return _gate(
        "backtest_evidence",
        "fail" if reason_codes else "pass",
        reason_codes,
        metric="backtest_run_id",
        threshold="completed backtest with no missing data or failure cases",
    )


def _backtest_policy_mismatch_codes(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    result: BacktestResultResponse,
) -> list[str]:
    from app.strategy_lifecycle import (
        backtest_strategy_definition,
        get_strategy_policy,
    )

    try:
        policy = get_strategy_policy(platform_account_id, strategy_id)
    except HTTPException:
        return ["BACKTEST_STRATEGY_POLICY_NOT_FOUND"]

    reason_codes: list[str] = []
    if policy.execution_version_id != strategy_version_id:
        reason_codes.append("BACKTEST_STRATEGY_VERSION_MISMATCH")
    if result.strategy_id != policy.strategy_id:
        reason_codes.append("BACKTEST_STRATEGY_ID_MISMATCH")
    if result.strategy_type != policy.strategy_type:
        reason_codes.append("BACKTEST_STRATEGY_TYPE_MISMATCH")
    if policy.symbols != [result.symbol]:
        reason_codes.append("BACKTEST_SYMBOL_MISMATCH")
    if result.universe_symbols != [*policy.symbols, "CASH"]:
        reason_codes.append("BACKTEST_UNIVERSE_MISMATCH")
    if result.strategy_definition != backtest_strategy_definition(policy):
        reason_codes.append("BACKTEST_STRATEGY_DEFINITION_MISMATCH")
    return reason_codes


def _data_sufficiency_gate(
    request: CreateEvaluationScorecardRequest,
) -> EvaluationGateResponse:
    metrics = request.metrics
    reason_codes = []
    if metrics.bar_count < MIN_BAR_COUNT:
        reason_codes.append("BACKTEST_DATA_INSUFFICIENT")
    if metrics.missing_data_flags:
        reason_codes.append("BACKTEST_DATA_MISSING")
    return _gate(
        "data_sufficiency",
        "fail" if reason_codes else "pass",
        reason_codes,
        metric="bar_count",
        actual_value=metrics.bar_count,
        threshold=f"bar_count >= {MIN_BAR_COUNT} and no missing_data_flags",
    )


def _trade_sufficiency_gate(
    request: CreateEvaluationScorecardRequest,
) -> EvaluationGateResponse:
    trade_count = request.metrics.trade_count
    return _gate(
        "trade_sufficiency",
        "pass" if trade_count >= MIN_TRADE_COUNT else "watch",
        [] if trade_count >= MIN_TRADE_COUNT else ["TRADE_COUNT_LOW"],
        metric="trade_count",
        actual_value=trade_count,
        threshold=f"trade_count >= {MIN_TRADE_COUNT}",
    )


def _benchmark_gate(
    request: CreateEvaluationScorecardRequest,
) -> EvaluationGateResponse:
    metrics = request.metrics
    benchmark_return_pct = metrics.benchmark_return_pct
    if benchmark_return_pct is None:
        return _gate(
            "benchmark_comparison",
            "watch",
            ["BENCHMARK_RETURN_MISSING"],
            metric="benchmark_return_pct",
            threshold="benchmark_return_pct provided",
        )
    passed = metrics.total_return_pct >= benchmark_return_pct
    return _gate(
        "benchmark_comparison",
        "pass" if passed else "watch",
        [] if passed else ["BENCHMARK_UNDERPERFORMED"],
        metric="benchmark_return_pct",
        actual_value=benchmark_return_pct,
        threshold="total_return_pct >= benchmark_return_pct",
    )


def _confidence_gate(
    request: CreateEvaluationScorecardRequest,
) -> EvaluationGateResponse:
    confidence_score = request.metrics.confidence_score
    return _gate(
        "ai_confidence",
        "pass" if confidence_score >= MIN_CONFIDENCE_SCORE else "watch",
        []
        if confidence_score >= MIN_CONFIDENCE_SCORE
        else ["CONFIDENCE_SCORE_BELOW_EVALUATION_THRESHOLD"],
        metric="confidence_score",
        actual_value=confidence_score,
        threshold=f"confidence_score >= {MIN_CONFIDENCE_SCORE}",
    )


def _review_gate(
    request: CreateEvaluationScorecardRequest,
) -> EvaluationGateResponse:
    decision = request.reviewer_decision
    statuses = {
        "approved": "pass",
        "needs_changes": "watch",
        "rejected": "fail",
    }
    reason_codes = {
        "approved": [],
        "needs_changes": ["REVIEWER_REQUESTED_CHANGES"],
        "rejected": ["REVIEWER_REJECTED_STRATEGY"],
    }
    return _gate(
        "human_review",
        statuses[decision],
        reason_codes[decision],
        metric="reviewer_decision",
        threshold="reviewer_decision == approved",
    )


def _paper_mode_gate(
    request: CreateEvaluationScorecardRequest,
) -> EvaluationGateResponse:
    return _gate(
        "paper_mode",
        "pass" if request.paper_mode_required else "fail",
        [] if request.paper_mode_required else ["PAPER_MODE_REQUIRED_FOR_MVP"],
        metric="paper_mode_required",
        actual_value=request.paper_mode_required,
        threshold="paper_mode_required == true",
    )


def _gate(
    section: EvaluationSection,
    status: EvaluationStatus,
    reason_codes: list[str],
    *,
    metric: str | None = None,
    actual_value: float | int | bool | None = None,
    threshold: str | None = None,
) -> EvaluationGateResponse:
    return EvaluationGateResponse(
        section=section,
        status=status,
        reason_codes=reason_codes,
        metric=metric,
        actual_value=actual_value,
        threshold=threshold,
    )


def _verdict(gates: list[EvaluationGateResponse]) -> str:
    if any(gate.status == "fail" for gate in gates):
        return "fail"
    if any(gate.status == "watch" for gate in gates):
        return "watch"
    return "pass"


def _score(gates: list[EvaluationGateResponse]) -> float:
    if not gates:
        return 0
    earned = sum(
        1.0 if gate.status == "pass" else 0.5 if gate.status == "watch" else 0.0
        for gate in gates
    )
    return round((earned / len(gates)) * 100, 4)


def _scorecard_payload(
    scorecard: EvaluationScorecardResponse,
    request: CreateEvaluationScorecardRequest,
) -> dict[str, object]:
    return {
        "metrics": request.metrics.model_dump(mode="json"),
        "gates": [gate.model_dump(mode="json") for gate in scorecard.gates],
        "reviewer_decision": scorecard.reviewer_decision.model_dump(mode="json"),
        "thresholds": {
            "max_drawdown_pct": MAX_DRAWDOWN_PCT,
            "max_turnover_pct": MAX_TURNOVER_PCT,
            "min_bar_count": MIN_BAR_COUNT,
            "min_trade_count": MIN_TRADE_COUNT,
            "min_confidence_score": MIN_CONFIDENCE_SCORE,
        },
        "paper_mode_required": request.paper_mode_required,
    }


def _scorecard_row(scorecard: EvaluationScorecardResponse) -> dict[str, object]:
    payload = scorecard.model_dump(mode="json")
    return {
        "id": scorecard.evaluation_id,
        "platform_account_id": scorecard.platform_account_id,
        "supabase_user_id": scorecard.reviewer_decision.decided_by_user_id,
        "supabase_profile_id": None,
        "strategy_version_id": scorecard.strategy_version_id,
        "backtest_run_id": scorecard.backtest_run_id,
        "optimization_run_id": scorecard.optimization_run_id,
        "score": scorecard.score,
        "verdict": scorecard.verdict,
        "scorecard": Jsonb(payload),
        "created_by_user_id": scorecard.reviewer_decision.decided_by_user_id,
        "created_at": scorecard.created_at,
    }


def _evaluation_id(
    *,
    platform_account_id: str,
    strategy_version_id: str,
    backtest_run_id: str | None,
    optimization_run_id: str | None,
) -> str:
    digest = hashlib.sha256(
        json.dumps(
            {
                "backtest_run_id": backtest_run_id,
                "optimization_run_id": optimization_run_id,
                "platform_account_id": platform_account_id,
                "strategy_version_id": strategy_version_id,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()[:16]
    return f"eval-{digest}"
