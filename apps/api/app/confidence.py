from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from app.demo import is_demo_mode_enabled
from app.schemas import (
    BacktestResultResponse,
    ConfidenceEvidenceResponse,
    StrategyConfidenceAssessmentResponse,
    StrategyEvidenceAssessmentResponse,
)

AI_INITIAL_CONFIDENCE_CAP = 40


def assess_backtest_evidence(
    result: BacktestResultResponse,
) -> StrategyEvidenceAssessmentResponse | None:
    """Record usable backtest evidence without inventing an investment score."""
    from app.backtests import market_data_snapshot_is_valid

    snapshot = result.market_data_snapshot
    if (
        result.status != "completed"
        or result.completed_at is None
        or result.request_metadata.source != "provider"
        or snapshot is None
        or any(item.request_metadata.source != "provider" for item in snapshot.series)
        or not market_data_snapshot_is_valid(result)
    ):
        return None
    policy_version = "backtest-evidence-v1"
    identity = f"{result.platform_account_id}:{result.backtest_id}:{policy_version}"
    confidence_id = f"conf-{hashlib.sha256(identity.encode()).hexdigest()}"
    assessed_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    return StrategyEvidenceAssessmentResponse(
        confidence_id=confidence_id,
        platform_account_id=result.platform_account_id,
        strategy_id=result.strategy_id,
        strategy_version_id=result.strategy_version_id,
        status="backtested",
        source="BACKTEST",
        policy_version=policy_version,
        reason_codes=["BACKTEST_COMPLETED", "INVESTMENT_SCORE_UNAVAILABLE"],
        limitations=list(
            dict.fromkeys(
                [
                    "Backtest results are hypothetical",
                    *result.warnings,
                    *result.limitations,
                ]
            )
        ),
        missing_inputs=[
            "ROBUSTNESS_EVIDENCE",
            "PAPER_OBSERVATIONS",
            "CALIBRATED_SCORE",
        ],
        evidence=[
            ConfidenceEvidenceResponse(
                evidence_id=f"ev-{result.backtest_id}",
                evidence_type="backtest",
                label="Completed backtest",
                reference_id=result.backtest_id,
                created_at=result.completed_at,
            )
        ],
        sample_size=result.bar_count,
        data_feed=result.request_metadata.feed,
        data_adjustment=result.adjustment,
        data_start_date=result.start_date,
        data_end_date=result.end_date,
        data_snapshot_hash=snapshot.content_hash,
        fees_pct=result.fees_pct,
        slippage_pct=result.slippage_pct,
        missing_data_flags=result.missing_data_flags,
        assessed_at=assessed_at,
    )


def strategy_evidence_history(
    platform_account_id: str, strategy_id: str
) -> list[StrategyEvidenceAssessmentResponse]:
    from app.backtests import default_backtest_store, market_data_snapshot_is_valid
    from app.strategy_lifecycle import get_strategy_policy

    get_strategy_policy(platform_account_id, strategy_id)
    store = default_backtest_store()
    history = store.list_assessments(platform_account_id, strategy_id)
    results = []
    for assessment in history:
        reference_id = (
            assessment.evidence[0].reference_id if assessment.evidence else None
        )
        result = store.get(platform_account_id, reference_id) if reference_id else None
        if result is None or not market_data_snapshot_is_valid(result):
            assessment = assessment.model_copy(
                update={
                    "status": "expired",
                    "reason_codes": [*assessment.reason_codes, "EVIDENCE_UNAVAILABLE"],
                    "limitations": [
                        *assessment.limitations,
                        "Backtest evidence is unavailable or no longer reproducible",
                    ],
                }
            )
        results.append(assessment)
    return results


def _timestamp(minutes: int = 0) -> str:
    return (
        (datetime(2026, 5, 13, 15, 0, tzinfo=UTC) + timedelta(minutes=minutes))
        .isoformat()
        .replace("+00:00", "Z")
    )


def confidence_label(score: int) -> str:
    if score >= 85:
        return "VERY_HIGH"
    if score >= 70:
        return "HIGH"
    if score >= 40:
        return "MEDIUM"
    return "LOW"


def cap_ai_initial_confidence(score: int) -> int:
    return min(score, AI_INITIAL_CONFIDENCE_CAP)


def build_ai_initial_confidence(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    proposed_score: int = 72,
) -> StrategyConfidenceAssessmentResponse:
    score = cap_ai_initial_confidence(proposed_score)
    return StrategyConfidenceAssessmentResponse(
        confidence_id=f"conf-{strategy_version_id}-ai-initial",
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        score=score,
        label=confidence_label(score),  # type: ignore[arg-type]
        status="draft",
        source="AI_INITIAL",
        reason_codes=["AI_INITIAL_ESTIMATE", "VALIDATION_EVIDENCE_PENDING"],
        limitations=[
            "No completed validation run",
            "No backtest evidence attached",
            "No paper-trading observation",
        ],
        evidence=[],
        assessed_at=_timestamp(),
    )


def build_system_validation_confidence(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    source: str,
) -> StrategyConfidenceAssessmentResponse:
    score = 55 if source == "AI_GENERATED" else 60
    return StrategyConfidenceAssessmentResponse(
        confidence_id=f"conf-{strategy_version_id}-system-validation",
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        score=score,
        label=confidence_label(score),  # type: ignore[arg-type]
        status="validated",
        source="SYSTEM_VALIDATION",
        reason_codes=[
            "RULE_SCHEMA_VALIDATED",
            "ASSET_VALIDATION_PASSED",
            "CASH_BUFFER_POLICY_PASSED",
        ],
        limitations=[
            "Backtest evidence pending",
            "Robustness evidence pending",
            "Paper-trading evidence pending",
        ],
        evidence=[
            ConfidenceEvidenceResponse(
                evidence_id=f"ev-{strategy_version_id}-validation",
                evidence_type="validation_run",
                label="Strategy validation completed",
                reference_id=f"val-{strategy_version_id}",
                created_at=_timestamp(1),
            )
        ],
        assessed_at=_timestamp(1),
    )


def append_confidence_assessment(
    history: list[StrategyConfidenceAssessmentResponse],
    assessment: StrategyConfidenceAssessmentResponse,
) -> list[StrategyConfidenceAssessmentResponse]:
    return [*history, assessment]


def build_strategy_confidence_history(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    source: str,
) -> list[StrategyConfidenceAssessmentResponse]:
    history: list[StrategyConfidenceAssessmentResponse] = []
    if source == "AI_GENERATED":
        history = append_confidence_assessment(
            history,
            build_ai_initial_confidence(
                platform_account_id=platform_account_id,
                strategy_id=strategy_id,
                strategy_version_id=strategy_version_id,
            ),
        )

    return append_confidence_assessment(
        history,
        build_system_validation_confidence(
            platform_account_id=platform_account_id,
            strategy_id=strategy_id,
            strategy_version_id=strategy_version_id,
            source=source,
        ),
    )


def latest_strategy_confidence(
    *,
    platform_account_id: str,
    strategy_id: str,
    strategy_version_id: str,
    source: str,
) -> StrategyConfidenceAssessmentResponse:
    return build_strategy_confidence_history(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        source=source,
    )[-1]


def sample_strategy_confidence_history(
    platform_account_id: str,
    strategy_id: str,
) -> list[StrategyConfidenceAssessmentResponse]:
    if not is_demo_mode_enabled():
        raise HTTPException(status_code=404, detail="STRATEGY_NOT_FOUND")
    sample_sources = {
        "strat-aapl-cash": ("strat-aapl-cash-v1", "AI_GENERATED"),
        "strat-aapl-msft-cash": ("strat-aapl-msft-cash-v1", "MANUAL"),
        "strat-spy-cash": ("strat-spy-cash-v2", "MANUAL"),
    }
    sample = sample_sources.get(strategy_id)
    if sample is None:
        raise HTTPException(status_code=404, detail="STRATEGY_NOT_FOUND")

    strategy_version_id, source = sample
    return build_strategy_confidence_history(
        platform_account_id=platform_account_id,
        strategy_id=strategy_id,
        strategy_version_id=strategy_version_id,
        source=source,
    )
