from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from app.demo import is_demo_mode_enabled
from app.schemas import (
    ConfidenceEvidenceResponse,
    StrategyConfidenceAssessmentResponse,
)

AI_INITIAL_CONFIDENCE_CAP = 40


def _timestamp(minutes: int = 0) -> str:
    return (
        datetime(2026, 5, 13, 15, 0, tzinfo=UTC) + timedelta(minutes=minutes)
    ).isoformat().replace("+00:00", "Z")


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
