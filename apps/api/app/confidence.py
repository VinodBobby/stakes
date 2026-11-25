from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from fastapi import HTTPException

from app.schemas import (
    BacktestResultResponse,
    ConfidenceEvidenceResponse,
    StrategyEvidenceAssessmentResponse,
)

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


