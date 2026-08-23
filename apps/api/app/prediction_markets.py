from __future__ import annotations

import os

from app.audit_events import record_audit_event
from app.demo import is_demo_mode_enabled
from app.schemas import (
    CreatePredictionMarketRealOrderPreviewRequest,
    CreatePredictionMarketRealOrderSubmitRequest,
    CreatePredictionMarketRiskEvaluationRequest,
    CreatePredictionMarketSimulatedOrderPreviewRequest,
    CreatePredictionMarketWatchlistItemRequest,
    PredictionMarketComplianceCheckResponse,
    PredictionMarketComplianceGateResponse,
    PredictionMarketCredentialReadinessResponse,
    PredictionMarketDetailResponse,
    PredictionMarketMetadataSyncGateResponse,
    PredictionMarketOperationsCheckStatus,
    PredictionMarketOperationsReadinessCheckResponse,
    PredictionMarketOperationsReadinessResponse,
    PredictionMarketOperationsReadinessStatus,
    PredictionMarketOperationsRequiredFor,
    PredictionMarketOrderbookLevelResponse,
    PredictionMarketOrderbookResponse,
    PredictionMarketOrderbookSyncGateResponse,
    PredictionMarketOutcomeOrderbookResponse,
    PredictionMarketOutcomeResponse,
    PredictionMarketPositionFiltersResponse,
    PredictionMarketPositionResponse,
    PredictionMarketPositionsResponse,
    PredictionMarketPositionStatus,
    PredictionMarketPositionSyncGateCheckResponse,
    PredictionMarketPositionSyncGateResponse,
    PredictionMarketPriceHistoryPointResponse,
    PredictionMarketRealOrderCancelGateResponse,
    PredictionMarketRealOrderFiltersResponse,
    PredictionMarketRealOrderPreviewGateResponse,
    PredictionMarketRealOrderReconciliationGateResponse,
    PredictionMarketRealOrdersResponse,
    PredictionMarketRealOrderStatus,
    PredictionMarketRealOrderSubmitGateResponse,
    PredictionMarketRedemptionCheckResponse,
    PredictionMarketRedemptionGateResponse,
    PredictionMarketResolutionSyncGateCheckResponse,
    PredictionMarketResolutionSyncGateResponse,
    PredictionMarketRiskEvaluationCheckResponse,
    PredictionMarketRiskEvaluationResponse,
    PredictionMarketRiskPolicyResponse,
    PredictionMarketSearchResponse,
    PredictionMarketSearchResultResponse,
    PredictionMarketSecretRequirementResponse,
    PredictionMarketSimulatedOrderPreviewResponse,
    PredictionMarketSimulatedOrderPreviewsResponse,
    PredictionMarketStatus,
    PredictionMarketStrategyCandidateResponse,
    PredictionMarketStrategyIdeaResponse,
    PredictionMarketStrategyIdeasResponse,
    PredictionMarketStrategySimulatedPreviewDraftResponse,
    PredictionMarketWatchlistItemResponse,
    PredictionMarketWatchlistResponse,
    UpdatePredictionMarketWatchlistItemRequest,
)

SAMPLE_MARKET_SYNCED_AT = "2026-06-22T12:00:00Z"
SAMPLE_PREVIEW_EXPIRES_AT = "2026-06-22T12:05:00Z"
SAMPLE_STRATEGY_SIMULATION_SIZE = 100.0


_SAMPLE_MARKETS: list[PredictionMarketSearchResultResponse] = [
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-fed-september-2026",
        event_slug="fed-september-2026",
        event_title="Federal Reserve policy path",
        market_id="mkt-fed-cut-september-2026",
        market_slug="fed-cut-september-2026",
        market_question="Will the Fed cut rates by September 2026?",
        condition_id="cond-fed-cut-september-2026",
        status="open",
        category="Macro",
        tags=["rates", "federal-reserve", "macro"],
        volume_usd=2450000.0,
        liquidity_usd=185000.0,
        close_time="2026-09-16T20:00:00Z",
        resolution_status="pending",
        resolution_source="Federal Reserve target rate announcement",
        resolved_outcome_token_id=None,
        resolved_outcome_label=None,
        resolution_checked_at=SAMPLE_MARKET_SYNCED_AT,
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-fed-cut-september-2026",
                label="Yes",
                price=0.42,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-fed-cut-september-2026",
                label="No",
                price=0.58,
            ),
        ],
        data_status="fresh",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-fed-september-2026",
        event_slug="fed-september-2026",
        event_title="Federal Reserve policy path",
        market_id="mkt-fed-hold-september-2026",
        market_slug="fed-hold-september-2026",
        market_question="Will the Fed hold rates steady in September 2026?",
        condition_id="cond-fed-hold-september-2026",
        status="closed",
        category="Macro",
        tags=["fomc", "policy-path", "macro"],
        volume_usd=420000.0,
        liquidity_usd=12000.0,
        close_time="2026-08-15T20:00:00Z",
        resolution_status="pending",
        resolution_source="Federal Reserve target rate announcement",
        resolved_outcome_token_id=None,
        resolved_outcome_label=None,
        resolution_checked_at=SAMPLE_MARKET_SYNCED_AT,
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-fed-hold-september-2026",
                label="Yes",
                price=0.31,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-fed-hold-september-2026",
                label="No",
                price=0.69,
            ),
        ],
        data_status="stale",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-ai-chip-exports-2026",
        event_slug="ai-chip-exports-2026",
        event_title="AI chip export restrictions",
        market_id="mkt-new-ai-chip-export-rule-2026",
        market_slug="new-ai-chip-export-rule-2026",
        market_question="Will the US announce new AI chip export restrictions in 2026?",
        condition_id="cond-new-ai-chip-export-rule-2026",
        status="open",
        category="Technology",
        tags=["ai", "semiconductors", "policy"],
        volume_usd=980000.0,
        liquidity_usd=76000.0,
        close_time="2026-12-31T23:59:59Z",
        resolution_status="pending",
        resolution_source="Official US government publication",
        resolved_outcome_token_id=None,
        resolved_outcome_label=None,
        resolution_checked_at=SAMPLE_MARKET_SYNCED_AT,
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-ai-chip-export-rule-2026",
                label="Yes",
                price=0.36,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-ai-chip-export-rule-2026",
                label="No",
                price=0.64,
            ),
        ],
        data_status="fresh",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-eth-etf-flows-2026",
        event_slug="eth-etf-flows-2026",
        event_title="Ethereum ETF flows",
        market_id="mkt-eth-etf-10b-inflows-2026",
        market_slug="eth-etf-10b-inflows-2026",
        market_question="Will spot ETH ETFs see at least $10B net inflows in 2026?",
        condition_id="cond-eth-etf-10b-inflows-2026",
        status="open",
        category="Crypto",
        tags=["ethereum", "etf", "flows"],
        volume_usd=1320000.0,
        liquidity_usd=92000.0,
        close_time="2026-12-31T23:59:59Z",
        resolution_status="pending",
        resolution_source="Issuer and exchange-reported ETF flow data",
        resolved_outcome_token_id=None,
        resolved_outcome_label=None,
        resolution_checked_at=SAMPLE_MARKET_SYNCED_AT,
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-eth-etf-10b-inflows-2026",
                label="Yes",
                price=0.51,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-eth-etf-10b-inflows-2026",
                label="No",
                price=0.49,
            ),
        ],
        data_status="fresh",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
    PredictionMarketSearchResultResponse(
        provider="polymarket",
        event_id="evt-cpi-may-2026",
        event_slug="cpi-may-2026",
        event_title="US CPI inflation",
        market_id="mkt-may-2026-cpi-above-3",
        market_slug="may-2026-cpi-above-3",
        market_question=(
            "Will US headline CPI for May 2026 be above 3.0% year over year?"
        ),
        condition_id="cond-may-2026-cpi-above-3",
        status="resolved",
        category="Macro",
        tags=["inflation", "cpi", "macro"],
        volume_usd=710000.0,
        liquidity_usd=0.0,
        close_time="2026-06-10T12:30:00Z",
        resolution_status="resolved",
        resolution_source="Bureau of Labor Statistics CPI release",
        resolved_outcome_token_id="yes-may-2026-cpi-above-3",
        resolved_outcome_label="Yes",
        resolution_checked_at="2026-06-10T14:00:00Z",
        outcomes=[
            PredictionMarketOutcomeResponse(
                outcome_token_id="yes-may-2026-cpi-above-3",
                label="Yes",
                price=1.0,
            ),
            PredictionMarketOutcomeResponse(
                outcome_token_id="no-may-2026-cpi-above-3",
                label="No",
                price=0.0,
            ),
        ],
        data_status="stale",
        last_synced_at=SAMPLE_MARKET_SYNCED_AT,
    ),
]

_WATCHLISTS: dict[str, dict[str, PredictionMarketWatchlistItemResponse]] = {}
_SIMULATED_ORDER_PREVIEWS: dict[
    str,
    list[PredictionMarketSimulatedOrderPreviewResponse],
] = {}


def search_prediction_markets(
    platform_account_id: str,
    query: str = "",
    status: PredictionMarketStatus | None = None,
    limit: int = 10,
    category: str | None = None,
    tag: str | None = None,
    min_volume_usd: float | None = None,
    min_liquidity_usd: float | None = None,
    close_after: str | None = None,
    close_before: str | None = None,
) -> PredictionMarketSearchResponse:
    normalized_query = query.strip()
    markets = _filter_markets(
        query=normalized_query,
        status=status,
        category=category,
        tag=tag,
        min_volume_usd=min_volume_usd,
        min_liquidity_usd=min_liquidity_usd,
        close_after=close_after,
        close_before=close_before,
    )
    bounded_limit = max(1, min(limit, 25))
    return PredictionMarketSearchResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        query=normalized_query,
        status=status,
        source="static_sample" if is_demo_mode_enabled() else "unavailable",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        markets=markets[:bounded_limit],
    )


def get_prediction_market_detail(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketDetailResponse | None:
    market = _find_market(market_id)
    if market is None:
        return None
    return PredictionMarketDetailResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source="static_sample",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        market=market,
        related_markets=_related_markets(market),
    )


def create_prediction_market_metadata_sync_gate(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketMetadataSyncGateResponse | None:
    market = _find_market(market_id)
    if market is None:
        return None
    return PredictionMarketMetadataSyncGateResponse(
        id=f"metadata-sync-blocked-{platform_account_id[:8]}-{market.market_id}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        event_id=market.event_id,
        market_id=market.market_id,
        market_question=market.market_question,
        sync_status="blocked",
        sync_accepted=False,
        worker_job_queued=False,
        provider_request_attempted=False,
        raw_payload_stored=False,
        source="static_policy_gate",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        blocked_reason_codes=[
            "MARKET_METADATA_SYNC_WORKER_NOT_IMPLEMENTED",
            "MARKET_METADATA_CACHE_PERSISTENCE_NOT_IMPLEMENTED",
            "PROVIDER_REQUEST_RECORDING_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            (
                "Selective Polymarket market metadata sync worker support "
                "is not implemented."
            ),
            "Market and event metadata cache persistence is not implemented.",
            (
                "Provider request metadata recording is not implemented for "
                "market metadata sync."
            ),
        ],
    )


def get_prediction_market_orderbook(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketOrderbookResponse | None:
    market = _find_market(market_id)
    if market is None:
        return None
    return PredictionMarketOrderbookResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        market_id=market.market_id,
        source="static_sample",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        outcomes=[
            _build_outcome_orderbook(market, outcome)
            for outcome in market.outcomes
        ],
    )


def create_prediction_market_orderbook_sync_gate(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketOrderbookSyncGateResponse | None:
    market = _find_market(market_id)
    if market is None:
        return None
    return PredictionMarketOrderbookSyncGateResponse(
        id=f"orderbook-sync-blocked-{platform_account_id[:8]}-{market.market_id}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        market_id=market.market_id,
        market_question=market.market_question,
        sync_status="blocked",
        sync_accepted=False,
        worker_job_queued=False,
        provider_request_attempted=False,
        raw_payload_stored=False,
        source="static_policy_gate",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        blocked_reason_codes=[
            "ORDERBOOK_SYNC_WORKER_NOT_IMPLEMENTED",
            "ORDERBOOK_CACHE_PERSISTENCE_NOT_IMPLEMENTED",
            "PROVIDER_REQUEST_RECORDING_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "Selective Polymarket orderbook sync worker support is not implemented.",
            "Orderbook snapshot cache persistence is not implemented.",
            (
                "Provider request metadata recording is not implemented for "
                "orderbook sync."
            ),
        ],
    )


def get_prediction_market_credential_readiness(
    platform_account_id: str,
) -> PredictionMarketCredentialReadinessResponse:
    return PredictionMarketCredentialReadinessResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        environment="live",
        credential_status="not_configured",
        validation_status="unavailable",
        wallet_address=None,
        funder_address=None,
        last_validated_at=None,
        execution_enabled=False,
        source="metadata_only",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        required_secrets=[
            PredictionMarketSecretRequirementResponse(
                id="wallet_signer",
                label="Wallet or approved signer material",
                storage="backend_vault_required",
                status="required",
            ),
            PredictionMarketSecretRequirementResponse(
                id="clob_l2_credentials",
                label="CLOB L2 API key, secret, and passphrase",
                storage="backend_vault_required",
                status="required",
            ),
            PredictionMarketSecretRequirementResponse(
                id="builder_relayer_credentials",
                label="Builder or relayer credentials",
                storage="backend_vault_required",
                status="required",
            ),
        ],
        blocked_reasons=[
            "Vault-backed Polymarket credential storage is not implemented.",
            "Wallet custody model has not been approved.",
            "Real Polymarket execution is disabled by default.",
        ],
    )


def get_prediction_market_compliance_gate(
    platform_account_id: str,
) -> PredictionMarketComplianceGateResponse:
    return PredictionMarketComplianceGateResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        environment="live",
        geoblock_status="not_checked",
        compliance_status="not_reviewed",
        account_execution_status="disabled",
        execution_enabled=False,
        requires_refresh_before_order=True,
        source="static_policy_gate",
        checked_at=None,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        checks=[
            PredictionMarketComplianceCheckResponse(
                id="geoblock_check",
                label="Live provider geoblock check",
                status="not_implemented",
                required_before_execution=True,
            ),
            PredictionMarketComplianceCheckResponse(
                id="compliance_review",
                label="Compliance approval for real order placement",
                status="blocked",
                required_before_execution=True,
            ),
            PredictionMarketComplianceCheckResponse(
                id="account_execution_toggle",
                label="Platform account Polymarket execution setting",
                status="blocked",
                required_before_execution=True,
            ),
            PredictionMarketComplianceCheckResponse(
                id="real_order_preview",
                label="Real Polymarket order preview gate",
                status="not_implemented",
                required_before_execution=True,
            ),
        ],
        blocked_reasons=[
            "Live Polymarket geoblock checks are not implemented.",
            "Compliance review has not approved real Polymarket order placement.",
            "Platform account Polymarket execution is disabled.",
            "Real Polymarket order previews are not implemented.",
        ],
    )


def get_prediction_market_redemption_gate(
    platform_account_id: str,
) -> PredictionMarketRedemptionGateResponse:
    return PredictionMarketRedemptionGateResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        environment="live",
        redemption_status="blocked",
        redeem_enabled=False,
        requires_refresh_before_redeem=True,
        provider_request_attempted=False,
        raw_payload_stored=False,
        source="static_policy_gate",
        checked_at=None,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        checks=[
            PredictionMarketRedemptionCheckResponse(
                id="credential_readiness",
                label="Polymarket wallet credential readiness",
                status="blocked",
                required_before_redemption=True,
            ),
            PredictionMarketRedemptionCheckResponse(
                id="geoblock_check",
                label="Live provider geoblock check",
                status="not_implemented",
                required_before_redemption=True,
            ),
            PredictionMarketRedemptionCheckResponse(
                id="compliance_review",
                label="Compliance approval for wallet redemption",
                status="blocked",
                required_before_redemption=True,
            ),
            PredictionMarketRedemptionCheckResponse(
                id="redemption_adapter",
                label="CTF redemption adapter readiness",
                status="not_implemented",
                required_before_redemption=True,
            ),
        ],
        blocked_reason_codes=[
            "CREDENTIALS_NOT_READY",
            "GEOBLOCK_NOT_CHECKED",
            "COMPLIANCE_NOT_APPROVED",
            "REDEMPTION_ADAPTER_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "Polymarket wallet credentials are not ready for redemption.",
            "A live geoblock check has not run near redemption time.",
            "Compliance has not approved Polymarket wallet redemption.",
            "CTF redemption adapter support is not implemented.",
        ],
    )


def create_prediction_market_resolution_sync_gate(
    platform_account_id: str,
) -> PredictionMarketResolutionSyncGateResponse:
    response = PredictionMarketResolutionSyncGateResponse(
        id=f"resolution-sync-blocked-{platform_account_id[:8]}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        environment="live",
        sync_status="blocked",
        sync_accepted=False,
        worker_job_queued=False,
        provider_request_attempted=False,
        raw_payload_stored=False,
        source="static_policy_gate",
        checked_at=None,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        checks=[
            PredictionMarketResolutionSyncGateCheckResponse(
                id="credential_readiness",
                label="Polymarket credential readiness",
                status="blocked",
                required_before_resolution_sync=True,
            ),
            PredictionMarketResolutionSyncGateCheckResponse(
                id="geoblock_check",
                label="Live provider geoblock check",
                status="not_implemented",
                required_before_resolution_sync=True,
            ),
            PredictionMarketResolutionSyncGateCheckResponse(
                id="resolution_adapter",
                label="Resolution state adapter readiness",
                status="not_implemented",
                required_before_resolution_sync=True,
            ),
            PredictionMarketResolutionSyncGateCheckResponse(
                id="worker_job",
                label="Worker resolution sync job",
                status="not_implemented",
                required_before_resolution_sync=True,
            ),
        ],
        blocked_reason_codes=[
            "CREDENTIALS_NOT_READY",
            "GEOBLOCK_NOT_CHECKED",
            "RESOLUTION_SYNC_ADAPTER_NOT_IMPLEMENTED",
            "RESOLUTION_SYNC_WORKER_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "Polymarket credentials are not ready for resolution sync.",
            "A live geoblock check has not run near resolution sync time.",
            "Polymarket resolution state adapter support is not implemented.",
            "Polymarket resolution sync worker support is not implemented.",
        ],
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.resolution_sync_blocked",
        object_type="prediction_market_resolution_sync",
        object_id=response.id,
        outcome="blocked",
        reason_codes=response.blocked_reason_codes,
        occurred_at=response.generated_at,
    )
    return response


def get_prediction_market_risk_policy(
    platform_account_id: str,
) -> PredictionMarketRiskPolicyResponse:
    return PredictionMarketRiskPolicyResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        policy_status="static_default",
        enforcement_mode="metadata_only",
        source="static_default_policy",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        max_order_notional_usd=100.0,
        max_market_exposure_usd=250.0,
        max_event_exposure_usd=500.0,
        max_category_exposure_usd=750.0,
        min_liquidity_usd=25_000.0,
        allowed_categories=["Macro", "Technology", "Crypto"],
        blocked_categories=["Sports", "Elections"],
        requires_risk_check_before_preview=True,
        requires_risk_check_before_submit=True,
        risk_evaluation_enabled=True,
        warnings=[
            (
                "Prediction-market risk evaluation is available as a "
                "standalone check and is not yet enforced on preview or submit."
            ),
            (
                "Limits are intentionally separate from stock and cash "
                "portfolio guardrails."
            ),
        ],
    )


def _risk_limit_check(
    check_id: str,
    label: str,
    observed_value: float,
    limit_value: float,
    reason_code: str,
) -> PredictionMarketRiskEvaluationCheckResponse:
    passed = observed_value <= limit_value
    return PredictionMarketRiskEvaluationCheckResponse(
        id=check_id,
        label=label,
        status="passed" if passed else "blocked",
        reason_codes=[] if passed else [reason_code],
        observed_value_usd=round(observed_value, 2),
        limit_value_usd=round(limit_value, 2),
    )


def _risk_minimum_check(
    check_id: str,
    label: str,
    observed_value: float,
    minimum_value: float,
    reason_code: str,
) -> PredictionMarketRiskEvaluationCheckResponse:
    passed = observed_value >= minimum_value
    return PredictionMarketRiskEvaluationCheckResponse(
        id=check_id,
        label=label,
        status="passed" if passed else "blocked",
        reason_codes=[] if passed else [reason_code],
        observed_value_usd=round(observed_value, 2),
        limit_value_usd=round(minimum_value, 2),
    )


def _risk_boolean_check(
    check_id: str,
    label: str,
    passed: bool,
    reason_code: str,
) -> PredictionMarketRiskEvaluationCheckResponse:
    return PredictionMarketRiskEvaluationCheckResponse(
        id=check_id,
        label=label,
        status="passed" if passed else "blocked",
        reason_codes=[] if passed else [reason_code],
        observed_value_usd=None,
        limit_value_usd=None,
    )


def _position_exposure_usd(
    positions: list[PredictionMarketPositionResponse],
) -> float:
    return round(
        sum(
            position.current_estimated_value_usd
            if position.current_estimated_value_usd is not None
            else position.cost_basis_usd or 0.0
            for position in positions
        ),
        2,
    )


def _position_market_category(
    position: PredictionMarketPositionResponse,
) -> str | None:
    market = _find_market(position.market_id)
    return market.category if market is not None else None


def evaluate_prediction_market_risk(
    platform_account_id: str,
    request: CreatePredictionMarketRiskEvaluationRequest,
) -> PredictionMarketRiskEvaluationResponse | None:
    market = _find_market(request.market_id)
    if market is None:
        return None
    outcome = _find_outcome(market, request.outcome_token_id)
    if outcome is None:
        return None

    policy = get_prediction_market_risk_policy(platform_account_id)
    requested_notional = round(request.size * request.limit_price, 2)
    positions = _sample_prediction_market_positions(platform_account_id)
    market_exposure = _position_exposure_usd(
        [
            position
            for position in positions
            if position.status == "open" and position.market_id == market.market_id
        ]
    )
    event_exposure = _position_exposure_usd(
        [
            position
            for position in positions
            if position.status == "open" and position.event_id == market.event_id
        ]
    )
    category_exposure = _position_exposure_usd(
        [
            position
            for position in positions
            if position.status == "open"
            and _position_market_category(position) == market.category
        ]
    )
    projected_market_exposure = round(market_exposure + requested_notional, 2)
    projected_event_exposure = round(event_exposure + requested_notional, 2)
    projected_category_exposure = round(
        category_exposure + requested_notional,
        2,
    )
    checks = [
        _risk_limit_check(
            check_id="max_order_notional",
            label="Max order notional",
            observed_value=requested_notional,
            limit_value=policy.max_order_notional_usd,
            reason_code="MAX_ORDER_NOTIONAL_EXCEEDED",
        ),
        _risk_limit_check(
            check_id="max_market_exposure",
            label="Max market exposure",
            observed_value=projected_market_exposure,
            limit_value=policy.max_market_exposure_usd,
            reason_code="MAX_MARKET_EXPOSURE_EXCEEDED",
        ),
        _risk_limit_check(
            check_id="max_event_exposure",
            label="Max event exposure",
            observed_value=projected_event_exposure,
            limit_value=policy.max_event_exposure_usd,
            reason_code="MAX_EVENT_EXPOSURE_EXCEEDED",
        ),
        _risk_limit_check(
            check_id="max_category_exposure",
            label="Max category exposure",
            observed_value=projected_category_exposure,
            limit_value=policy.max_category_exposure_usd,
            reason_code="MAX_CATEGORY_EXPOSURE_EXCEEDED",
        ),
        _risk_boolean_check(
            check_id="category_allowed",
            label="Category allowed",
            passed=market.category in policy.allowed_categories,
            reason_code="CATEGORY_NOT_ALLOWED",
        ),
        _risk_boolean_check(
            check_id="category_blocked",
            label="Category not blocked",
            passed=market.category not in policy.blocked_categories,
            reason_code="CATEGORY_BLOCKED",
        ),
        _risk_minimum_check(
            check_id="minimum_liquidity",
            label="Minimum market liquidity",
            observed_value=market.liquidity_usd,
            minimum_value=policy.min_liquidity_usd,
            reason_code="MINIMUM_LIQUIDITY_NOT_MET",
        ),
    ]
    status = (
        "blocked"
        if any(check.status == "blocked" for check in checks)
        else "passed"
    )
    risk_reason_codes = [
        reason_code
        for check in checks
        for reason_code in check.reason_codes
    ]
    response = PredictionMarketRiskEvaluationResponse(
        id=f"risk-eval-{platform_account_id[:8]}-{market.market_id}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        status=status,
        enforcement_mode="standalone_check",
        enforcement_enabled=False,
        market_id=market.market_id,
        market_question=market.market_question,
        outcome_token_id=outcome.outcome_token_id,
        outcome_label=outcome.label,
        event_id=market.event_id,
        category=market.category,
        requested_notional_usd=requested_notional,
        projected_market_exposure_usd=projected_market_exposure,
        projected_event_exposure_usd=projected_event_exposure,
        projected_category_exposure_usd=projected_category_exposure,
        source="static_policy_evaluation",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        checks=checks,
        warnings=[
            "Static risk evaluation includes static open Polymarket positions.",
            "Risk results are not persisted with preview or submit records yet.",
        ],
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.risk_evaluated",
        object_type="prediction_market_risk_evaluation",
        object_id=response.id,
        outcome="blocked" if response.status == "blocked" else "succeeded",
        reason_codes=risk_reason_codes,
        occurred_at=response.generated_at,
    )
    return response


def list_prediction_market_strategy_ideas(
    platform_account_id: str,
) -> PredictionMarketStrategyIdeasResponse:
    strategies = [
        _build_prediction_market_strategy_idea(
            platform_account_id=platform_account_id,
            strategy_id="pm-strategy-macro-probability-band",
            name="Macro probability band watch",
            description=(
                "Monitor liquid macro markets where the Yes outcome trades "
                "inside a mid-probability band."
            ),
            categories=["Macro"],
            min_liquidity_usd=50_000.0,
            probability_min=0.35,
            probability_max=0.55,
            backtest_window_days=30,
            backtest_sample_count=12,
            backtest_win_rate=0.58,
            backtest_average_return_usd=6.4,
            backtest_max_drawdown_usd=-18.5,
        ),
        _build_prediction_market_strategy_idea(
            platform_account_id=platform_account_id,
            strategy_id="pm-strategy-technology-policy-watch",
            name="Technology policy watch",
            description=(
                "Track high-liquidity technology policy markets before "
                "creating any simulation-only preview."
            ),
            categories=["Technology"],
            min_liquidity_usd=50_000.0,
            probability_min=0.25,
            probability_max=0.50,
            backtest_window_days=30,
            backtest_sample_count=8,
            backtest_win_rate=0.5,
            backtest_average_return_usd=3.1,
            backtest_max_drawdown_usd=-12.0,
        ),
    ]
    return PredictionMarketStrategyIdeasResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source=(
            "static_strategy_sample" if is_demo_mode_enabled() else "unavailable"
        ),
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        strategies=strategies if is_demo_mode_enabled() else [],
    )


def get_prediction_market_operations_readiness(
    platform_account_id: str,
) -> PredictionMarketOperationsReadinessResponse:
    checks = [
        _operations_env_check(
            check_id="public_market_data_url",
            label="Public market data URL",
            required_for="read_only",
            env_names=["POLYMARKET_GAMMA_API_URL"],
            missing_status="warn",
            reason_code="POLYMARKET_PUBLIC_DATA_URL_MISSING",
            configured_message="Public market data URL is configured.",
            missing_message=(
                "Local demo market data remains available until the public "
                "market data URL is configured."
                if is_demo_mode_enabled()
                else "Public market data is unavailable until its URL is configured."
            ),
        ),
        _operations_env_check(
            check_id="clob_api_url",
            label="CLOB API URL",
            required_for="real_execution",
            env_names=["POLYMARKET_CLOB_API_URL"],
            missing_status="blocked",
            reason_code="POLYMARKET_CLOB_API_URL_MISSING",
            configured_message="CLOB API URL is configured.",
            missing_message="Real order workflows require a backend CLOB API URL.",
        ),
        _operations_env_check(
            check_id="geoblock_api_url",
            label="Geoblock API URL",
            required_for="real_execution",
            env_names=["POLYMARKET_GEOBLOCK_API_URL"],
            missing_status="blocked",
            reason_code="POLYMARKET_GEOBLOCK_API_URL_MISSING",
            configured_message="Geoblock API URL is configured.",
            missing_message=(
                "Real order workflows require a backend geoblock check URL."
            ),
        ),
        _operations_env_check(
            check_id="worker_sync_toggle",
            label="Worker sync toggle",
            required_for="worker_sync",
            env_names=["POLYMARKET_SYNC_ENABLED"],
            missing_status="warn",
            reason_code="POLYMARKET_SYNC_NOT_CONFIGURED",
            configured_message="Worker sync toggle is configured.",
            missing_message=(
                "Selective Polymarket worker sync is not configured yet."
            ),
        ),
        PredictionMarketOperationsReadinessCheckResponse(
            id="metadata_retention",
            label="Metadata retention",
            status="ok",
            required_for="read_only",
            message=(
                "Prediction-market operations expose metadata only; raw "
                "provider payload storage is disabled."
            ),
            configured_env=[],
            missing_env=[],
            reason_codes=[],
        ),
        PredictionMarketOperationsReadinessCheckResponse(
            id="provider_request_metadata",
            label="Provider request metadata",
            status="ok",
            required_for="read_only",
            message=(
                "Provider observability stores normalized metadata only; raw "
                "Polymarket payloads and signed requests are not retained."
            ),
            configured_env=[],
            missing_env=[],
            reason_codes=[],
        ),
        PredictionMarketOperationsReadinessCheckResponse(
            id="bounded_worker_retries",
            label="Bounded worker retries",
            status="ok",
            required_for="worker_sync",
            message=(
                "Future Polymarket worker jobs must use bounded, idempotent "
                "retry metadata before provider sync is enabled."
            ),
            configured_env=[],
            missing_env=[],
            reason_codes=[],
        ),
        PredictionMarketOperationsReadinessCheckResponse(
            id="audit_reconstruction",
            label="Audit reconstruction",
            status="ok",
            required_for="read_only",
            message=(
                "Sensitive prediction-market actions record audit events with "
                "object ids, outcomes, and reason codes."
            ),
            configured_env=[],
            missing_env=[],
            reason_codes=[],
        ),
    ]
    status = _operations_readiness_status(checks)
    return PredictionMarketOperationsReadinessResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        status=status,
        source="runtime_env_metadata",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        provider_request_attempted=False,
        raw_payload_stored=False,
        checks=checks,
        warnings=[
            (
                "Readiness uses environment-name presence only and does not "
                "validate provider connectivity."
            ),
            "Real Polymarket execution remains disabled by separate gates.",
        ],
    )


def create_prediction_market_real_order_preview_gate(
    platform_account_id: str,
    request: CreatePredictionMarketRealOrderPreviewRequest,
) -> PredictionMarketRealOrderPreviewGateResponse | None:
    market = _find_market(request.market_id)
    if market is None:
        return None
    outcome = _find_outcome(market, request.outcome_token_id)
    if outcome is None:
        return None

    response = PredictionMarketRealOrderPreviewGateResponse(
        id=(
            f"real-preview-blocked-{platform_account_id[:8]}-"
            f"{market.market_id}-{outcome.outcome_token_id}"
        ),
        platform_account_id=platform_account_id,
        provider="polymarket",
        market_id=market.market_id,
        market_question=market.market_question,
        outcome_token_id=outcome.outcome_token_id,
        outcome_label=outcome.label,
        side=request.side,
        order_type=request.order_type,
        size=request.size,
        limit_price=request.limit_price,
        requested_cost_usd=round(request.size * request.limit_price, 2),
        status="blocked",
        submit_enabled=False,
        provider_request_attempted=False,
        provider_order_id=None,
        raw_payload_stored=False,
        preview_expires_at=None,
        source="static_policy_gate",
        blocked_reason_codes=[
            "CREDENTIALS_NOT_READY",
            "GEOBLOCK_NOT_CHECKED",
            "COMPLIANCE_NOT_APPROVED",
            "ACCOUNT_EXECUTION_DISABLED",
            "REAL_PREVIEW_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "Polymarket credentials are not ready for live order preview.",
            "A live geoblock check has not run near order time.",
            "Compliance has not approved real Polymarket order placement.",
            "Platform account Polymarket execution is disabled.",
            "Real Polymarket order preview generation is not implemented.",
        ],
        created_at=SAMPLE_MARKET_SYNCED_AT,
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.real_preview_blocked",
        object_type="prediction_market_order_preview",
        object_id=response.id,
        outcome="blocked",
        reason_codes=response.blocked_reason_codes,
        occurred_at=response.created_at,
    )
    return response


def create_prediction_market_real_order_submit_gate(
    platform_account_id: str,
    request: CreatePredictionMarketRealOrderSubmitRequest,
) -> PredictionMarketRealOrderSubmitGateResponse:
    response = PredictionMarketRealOrderSubmitGateResponse(
        id=(
            f"real-submit-blocked-{platform_account_id[:8]}-"
            f"{request.idempotency_key}"
        ),
        platform_account_id=platform_account_id,
        provider="polymarket",
        preview_id=request.preview_id,
        idempotency_key=request.idempotency_key,
        status="blocked",
        submit_accepted=False,
        provider_request_attempted=False,
        provider_order_id=None,
        raw_payload_stored=False,
        source="static_policy_gate",
        blocked_reason_codes=[
            "PREVIEW_NOT_APPROVED",
            "PREVIEW_NOT_EXECUTABLE",
            "CREDENTIALS_NOT_READY",
            "GEOBLOCK_NOT_CHECKED",
            "COMPLIANCE_NOT_APPROVED",
            "ACCOUNT_EXECUTION_DISABLED",
            "REAL_SUBMIT_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "The real Polymarket preview has not been approved.",
            "The preview is blocked and cannot be submitted.",
            "Polymarket credentials are not ready for live order submission.",
            "A live geoblock check has not run near order time.",
            "Compliance has not approved real Polymarket order placement.",
            "Platform account Polymarket execution is disabled.",
            "Real Polymarket order submission is not implemented.",
        ],
        created_at=SAMPLE_MARKET_SYNCED_AT,
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.real_submit_blocked",
        object_type="prediction_market_order_submit",
        object_id=response.id,
        outcome="blocked",
        reason_codes=response.blocked_reason_codes,
        occurred_at=response.created_at,
    )
    return response


def create_prediction_market_real_order_cancel_gate(
    platform_account_id: str,
    order_id: str,
) -> PredictionMarketRealOrderCancelGateResponse:
    response = PredictionMarketRealOrderCancelGateResponse(
        id=f"real-cancel-blocked-{platform_account_id[:8]}-{order_id}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        order_id=order_id,
        status="blocked",
        cancel_accepted=False,
        provider_request_attempted=False,
        provider_order_id=None,
        raw_payload_stored=False,
        source="static_policy_gate",
        blocked_reason_codes=[
            "REAL_ORDER_NOT_RECONCILED",
            "CREDENTIALS_NOT_READY",
            "GEOBLOCK_NOT_CHECKED",
            "ORDER_CANCEL_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "No reconciled real Polymarket order is available to cancel.",
            "Polymarket credentials are not ready for order cancellation.",
            "A live geoblock check has not run near cancel time.",
            "Real Polymarket order cancellation is not implemented.",
        ],
        created_at=SAMPLE_MARKET_SYNCED_AT,
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.real_cancel_blocked",
        object_type="prediction_market_order_cancel",
        object_id=response.id,
        outcome="blocked",
        reason_codes=response.blocked_reason_codes,
        occurred_at=response.created_at,
    )
    return response


def create_prediction_market_real_order_reconciliation_gate(
    platform_account_id: str,
) -> PredictionMarketRealOrderReconciliationGateResponse:
    response = PredictionMarketRealOrderReconciliationGateResponse(
        id=f"real-reconcile-blocked-{platform_account_id[:8]}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        reconciliation_status="blocked",
        reconciliation_accepted=False,
        worker_job_queued=False,
        provider_request_attempted=False,
        raw_payload_stored=False,
        source="static_policy_gate",
        blocked_reason_codes=[
            "REAL_ORDERS_NOT_PERSISTED",
            "CREDENTIALS_NOT_READY",
            "ORDER_RECONCILIATION_ADAPTER_NOT_IMPLEMENTED",
            "ORDER_RECONCILIATION_WORKER_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "No persisted real Polymarket orders are available to reconcile.",
            "Polymarket credentials are not ready for order reconciliation.",
            "Real Polymarket order reconciliation adapter support is not implemented.",
            "Polymarket order reconciliation worker support is not implemented.",
        ],
        created_at=SAMPLE_MARKET_SYNCED_AT,
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.real_reconciliation_blocked",
        object_type="prediction_market_order_reconciliation",
        object_id=response.id,
        outcome="blocked",
        reason_codes=response.blocked_reason_codes,
        occurred_at=response.created_at,
    )
    return response


def list_prediction_market_real_orders(
    platform_account_id: str,
    market_id: str | None = None,
    status: PredictionMarketRealOrderStatus | None = None,
) -> PredictionMarketRealOrdersResponse:
    return PredictionMarketRealOrdersResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source="static_policy_gate",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        filters=PredictionMarketRealOrderFiltersResponse(
            market_id=market_id,
            status=status,
        ),
        orders=[],
    )


def list_prediction_market_positions(
    platform_account_id: str,
    status: PredictionMarketPositionStatus | None = None,
) -> PredictionMarketPositionsResponse:
    positions = _sample_prediction_market_positions(platform_account_id)
    if status is not None:
        positions = [
            position for position in positions if position.status == status
        ]
    return PredictionMarketPositionsResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source="static_policy_gate",
        sync_status="not_configured",
        raw_payload_stored=False,
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        filters=PredictionMarketPositionFiltersResponse(status=status),
        warnings=[
            "Live Polymarket position sync is not configured for this account.",
            (
                "Prediction market positions are intentionally separate from "
                "stock and cash portfolio snapshots."
            ),
        ],
        positions=positions,
    )


def create_prediction_market_position_sync_gate(
    platform_account_id: str,
) -> PredictionMarketPositionSyncGateResponse:
    response = PredictionMarketPositionSyncGateResponse(
        id=f"position-sync-blocked-{platform_account_id[:8]}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        sync_status="blocked",
        sync_accepted=False,
        worker_job_queued=False,
        provider_request_attempted=False,
        raw_payload_stored=False,
        source="static_policy_gate",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        checks=[
            PredictionMarketPositionSyncGateCheckResponse(
                id="credential_readiness",
                label="Polymarket credential readiness",
                status="blocked",
                required_before_sync=True,
            ),
            PredictionMarketPositionSyncGateCheckResponse(
                id="geoblock_check",
                label="Live provider geoblock check",
                status="not_implemented",
                required_before_sync=True,
            ),
            PredictionMarketPositionSyncGateCheckResponse(
                id="position_adapter",
                label="Position sync adapter readiness",
                status="not_implemented",
                required_before_sync=True,
            ),
            PredictionMarketPositionSyncGateCheckResponse(
                id="worker_job",
                label="Worker position sync job",
                status="not_implemented",
                required_before_sync=True,
            ),
        ],
        blocked_reason_codes=[
            "CREDENTIALS_NOT_READY",
            "GEOBLOCK_NOT_CHECKED",
            "POSITION_SYNC_ADAPTER_NOT_IMPLEMENTED",
            "POSITION_SYNC_WORKER_NOT_IMPLEMENTED",
        ],
        blocked_reasons=[
            "Polymarket credentials are not ready for position sync.",
            "A live geoblock check has not run near sync time.",
            "Read-only Polymarket position adapter support is not implemented.",
            "Polymarket position sync worker support is not implemented.",
        ],
    )
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.position_sync_blocked",
        object_type="prediction_market_position_sync",
        object_id=response.id,
        outcome="blocked",
        reason_codes=response.blocked_reason_codes,
        occurred_at=response.generated_at,
    )
    return response


def list_prediction_market_simulated_order_previews(
    platform_account_id: str,
) -> PredictionMarketSimulatedOrderPreviewsResponse:
    return _simulated_order_previews_response(platform_account_id)


def create_prediction_market_simulated_order_preview(
    platform_account_id: str,
    request: CreatePredictionMarketSimulatedOrderPreviewRequest,
) -> PredictionMarketSimulatedOrderPreviewsResponse | None:
    market = _find_market(request.market_id)
    if market is None:
        return None
    outcome = _find_outcome(market, request.outcome_token_id)
    if outcome is None:
        return None

    orderbook = _build_outcome_orderbook(market, outcome)
    account_previews = _SIMULATED_ORDER_PREVIEWS.setdefault(
        platform_account_id,
        [],
    )
    preview = _build_simulated_order_preview(
        platform_account_id=platform_account_id,
        preview_number=len(account_previews) + 1,
        market=market,
        outcome=outcome,
        orderbook=orderbook,
        request=request,
    )
    account_previews.insert(0, preview)
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.simulated_preview_created",
        object_type="prediction_market_simulated_order_preview",
        object_id=preview.id,
        reason_codes=[
            "SIMULATION_ONLY",
            "PREDICTION_MARKET_SIMULATED_PREVIEW_CREATED",
            "RAW_PROVIDER_PAYLOAD_NOT_STORED",
        ],
        occurred_at=preview.created_at,
    )
    return _simulated_order_previews_response(platform_account_id)


def list_prediction_market_watchlist(
    platform_account_id: str,
) -> PredictionMarketWatchlistResponse:
    return _watchlist_response(platform_account_id)


def add_prediction_market_watchlist_item(
    platform_account_id: str,
    request: CreatePredictionMarketWatchlistItemRequest,
) -> PredictionMarketWatchlistResponse | None:
    market = _find_market(request.market_id)
    if market is None:
        return None

    account_watchlist = _WATCHLISTS.setdefault(platform_account_id, {})
    existing_item = account_watchlist.get(market.market_id)
    watchlist_item = PredictionMarketWatchlistItemResponse(
        id=f"{platform_account_id}:{market.market_id}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        market_id=market.market_id,
        market=market,
        note=_blank_to_none(request.note),
        tags=_normalize_research_tags(request.tags),
        thesis=_blank_to_none(request.thesis),
        probability_estimate=request.probability_estimate,
        confidence=request.confidence,
        created_at=(
            existing_item.created_at
            if existing_item
            else SAMPLE_MARKET_SYNCED_AT
        ),
        updated_at=SAMPLE_MARKET_SYNCED_AT,
    )
    account_watchlist[market.market_id] = watchlist_item
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.watchlist_item_added",
        object_type="prediction_market_watchlist_item",
        object_id=watchlist_item.id,
        reason_codes=[
            "PREDICTION_MARKET_WATCHLIST_ITEM_ADDED",
            "WATCHLIST_METADATA_ONLY",
            "RAW_PROVIDER_PAYLOAD_NOT_STORED",
        ],
        occurred_at=watchlist_item.updated_at,
    )
    return _watchlist_response(platform_account_id)


def update_prediction_market_watchlist_item(
    platform_account_id: str,
    market_id: str,
    request: UpdatePredictionMarketWatchlistItemRequest,
) -> PredictionMarketWatchlistResponse | None:
    account_watchlist = _WATCHLISTS.get(platform_account_id)
    if account_watchlist is None or market_id not in account_watchlist:
        return None

    item = account_watchlist[market_id]
    updates: dict[str, object] = {"updated_at": SAMPLE_MARKET_SYNCED_AT}
    if "note" in request.model_fields_set:
        updates["note"] = _blank_to_none(request.note)
    if "tags" in request.model_fields_set:
        updates["tags"] = _normalize_research_tags(request.tags or [])
    if "thesis" in request.model_fields_set:
        updates["thesis"] = _blank_to_none(request.thesis)
    if "probability_estimate" in request.model_fields_set:
        updates["probability_estimate"] = request.probability_estimate
    if "confidence" in request.model_fields_set:
        updates["confidence"] = request.confidence

    updated_item = item.model_copy(update=updates)
    account_watchlist[market_id] = updated_item
    record_audit_event(
        platform_account_id=platform_account_id,
        action="prediction_market.watchlist_research_updated",
        object_type="prediction_market_watchlist_item",
        object_id=updated_item.id,
        reason_codes=[
            "PREDICTION_MARKET_WATCHLIST_RESEARCH_UPDATED",
            "RESEARCH_METADATA_ONLY",
            "RAW_PROVIDER_PAYLOAD_NOT_STORED",
        ],
        occurred_at=updated_item.updated_at,
    )
    return _watchlist_response(platform_account_id)


def remove_prediction_market_watchlist_item(
    platform_account_id: str,
    market_id: str,
) -> PredictionMarketWatchlistResponse:
    account_watchlist = _WATCHLISTS.get(platform_account_id)
    if account_watchlist is not None:
        removed_item = account_watchlist.pop(market_id, None)
        if removed_item is not None:
            record_audit_event(
                platform_account_id=platform_account_id,
                action="prediction_market.watchlist_item_removed",
                object_type="prediction_market_watchlist_item",
                object_id=removed_item.id,
                reason_codes=[
                    "PREDICTION_MARKET_WATCHLIST_ITEM_REMOVED",
                    "WATCHLIST_METADATA_ONLY",
                    "RAW_PROVIDER_PAYLOAD_NOT_STORED",
                ],
                occurred_at=SAMPLE_MARKET_SYNCED_AT,
            )
    return _watchlist_response(platform_account_id)


def _operations_env_check(
    *,
    check_id: str,
    label: str,
    required_for: PredictionMarketOperationsRequiredFor,
    env_names: list[str],
    missing_status: PredictionMarketOperationsCheckStatus,
    reason_code: str,
    configured_message: str,
    missing_message: str,
) -> PredictionMarketOperationsReadinessCheckResponse:
    configured_env = [name for name in env_names if os.getenv(name)]
    missing_env = [name for name in env_names if name not in configured_env]
    status: PredictionMarketOperationsCheckStatus = (
        "ok" if not missing_env else missing_status
    )
    return PredictionMarketOperationsReadinessCheckResponse(
        id=check_id,
        label=label,
        status=status,
        required_for=required_for,
        message=configured_message if status == "ok" else missing_message,
        configured_env=configured_env,
        missing_env=missing_env,
        reason_codes=[] if status == "ok" else [reason_code],
    )


def _operations_readiness_status(
    checks: list[PredictionMarketOperationsReadinessCheckResponse],
) -> PredictionMarketOperationsReadinessStatus:
    if any(check.status == "blocked" for check in checks):
        return "blocked"
    if any(check.status == "warn" for check in checks):
        return "degraded"
    return "ready"


def _build_prediction_market_strategy_idea(
    *,
    platform_account_id: str,
    strategy_id: str,
    name: str,
    description: str,
    categories: list[str],
    min_liquidity_usd: float,
    probability_min: float,
    probability_max: float,
    backtest_window_days: int,
    backtest_sample_count: int,
    backtest_win_rate: float,
    backtest_average_return_usd: float,
    backtest_max_drawdown_usd: float,
) -> PredictionMarketStrategyIdeaResponse:
    candidates = [
        _build_prediction_market_strategy_candidate(
            market=market,
            min_liquidity_usd=min_liquidity_usd,
            probability_min=probability_min,
            probability_max=probability_max,
        )
        for market in _SAMPLE_MARKETS
        if market.category in categories
    ]
    candidates.sort(
        key=lambda candidate: (
            candidate.signal_status != "eligible",
            -candidate.liquidity_usd,
        )
    )
    return PredictionMarketStrategyIdeaResponse(
        id=f"{platform_account_id}:{strategy_id}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        venue="polymarket",
        name=name,
        description=description,
        status="draft",
        source="static_strategy_sample",
        categories=categories,
        min_liquidity_usd=min_liquidity_usd,
        probability_min=probability_min,
        probability_max=probability_max,
        simulated_preview_enabled=True,
        real_execution_enabled=False,
        backtest_available=True,
        backtest_window_days=backtest_window_days,
        backtest_sample_count=backtest_sample_count,
        backtest_win_rate=backtest_win_rate,
        backtest_average_return_usd=backtest_average_return_usd,
        backtest_max_drawdown_usd=backtest_max_drawdown_usd,
        reason_codes=["DECISION_SUPPORT_ONLY", "REAL_EXECUTION_DISABLED"],
        candidates=candidates,
        warnings=[
            "Prediction-market strategy ideas are decision-support artifacts.",
            "Use the simulation preview flow before any real-order workflow.",
            "Backtest summary is static sample metadata, not persisted results.",
            "Live Polymarket execution remains disabled.",
        ],
        created_at=SAMPLE_MARKET_SYNCED_AT,
        updated_at=SAMPLE_MARKET_SYNCED_AT,
    )


def _build_prediction_market_strategy_candidate(
    *,
    market: PredictionMarketSearchResultResponse,
    min_liquidity_usd: float,
    probability_min: float,
    probability_max: float,
) -> PredictionMarketStrategyCandidateResponse:
    outcome = _primary_yes_outcome(market)
    reason_codes: list[str] = []
    if market.status != "open":
        reason_codes.append("MARKET_NOT_OPEN")
    if market.liquidity_usd < min_liquidity_usd:
        reason_codes.append("MIN_LIQUIDITY_NOT_MET")
    if outcome.price is None:
        reason_codes.append("PRICE_MISSING")
    elif not probability_min <= outcome.price <= probability_max:
        reason_codes.append("OUTSIDE_PROBABILITY_BAND")

    blocked = any(
        code in reason_codes
        for code in ["MARKET_NOT_OPEN", "MIN_LIQUIDITY_NOT_MET", "PRICE_MISSING"]
    )
    signal_status = (
        "blocked"
        if blocked
        else "watch"
        if reason_codes
        else "eligible"
    )
    suggested_limit_price = (
        None
        if outcome.price is None or blocked
        else round(min(0.99, outcome.price + 0.03), 2)
    )
    simulated_preview_draft = (
        PredictionMarketStrategySimulatedPreviewDraftResponse(
            market_id=market.market_id,
            outcome_token_id=outcome.outcome_token_id,
            side="buy",
            order_type="limit",
            size=SAMPLE_STRATEGY_SIMULATION_SIZE,
            limit_price=suggested_limit_price,
            simulation_only=True,
            real_execution_enabled=False,
        )
        if signal_status == "eligible" and suggested_limit_price is not None
        else None
    )
    return PredictionMarketStrategyCandidateResponse(
        market_id=market.market_id,
        market_question=market.market_question,
        event_id=market.event_id,
        category=market.category,
        outcome_token_id=outcome.outcome_token_id,
        outcome_label=outcome.label,
        current_probability=outcome.price,
        target_probability_min=probability_min,
        target_probability_max=probability_max,
        suggested_limit_price=suggested_limit_price,
        liquidity_usd=market.liquidity_usd,
        volume_usd=market.volume_usd,
        signal_status=signal_status,
        simulated_preview_eligible=signal_status == "eligible",
        simulated_preview_draft=simulated_preview_draft,
        real_execution_enabled=False,
        reason_codes=reason_codes,
    )


def _primary_yes_outcome(
    market: PredictionMarketSearchResultResponse,
) -> PredictionMarketOutcomeResponse:
    for outcome in market.outcomes:
        if outcome.label.lower() == "yes":
            return outcome
    return market.outcomes[0]


def _filter_markets(
    query: str,
    status: PredictionMarketStatus | None,
    category: str | None,
    tag: str | None,
    min_volume_usd: float | None,
    min_liquidity_usd: float | None,
    close_after: str | None,
    close_before: str | None,
) -> list[PredictionMarketSearchResultResponse]:
    query_key = query.lower()
    category_key = category.strip().lower() if category else None
    tag_key = tag.strip().lower() if tag else None
    close_after_key = close_after.strip() if close_after else None
    close_before_key = close_before.strip() if close_before else None
    results = _SAMPLE_MARKETS if is_demo_mode_enabled() else []
    if status:
        results = [market for market in results if market.status == status]
    if category_key:
        results = [
            market for market in results if market.category.lower() == category_key
        ]
    if tag_key:
        results = [
            market
            for market in results
            if tag_key in {market_tag.lower() for market_tag in market.tags}
        ]
    if min_volume_usd is not None:
        results = [
            market for market in results if market.volume_usd >= min_volume_usd
        ]
    if min_liquidity_usd is not None:
        results = [
            market
            for market in results
            if market.liquidity_usd >= min_liquidity_usd
        ]
    if close_after_key:
        results = [
            market
            for market in results
            if market.close_time is not None and market.close_time >= close_after_key
        ]
    if close_before_key:
        results = [
            market
            for market in results
            if market.close_time is not None and market.close_time <= close_before_key
        ]
    if query_key:
        results = [
            market
            for market in results
            if query_key in _market_search_text(market)
        ]
    return sorted(
        results,
        key=lambda market: (market.status != "open", -market.liquidity_usd),
    )


def _find_market(market_id: str) -> PredictionMarketSearchResultResponse | None:
    if not is_demo_mode_enabled():
        return None
    for market in _SAMPLE_MARKETS:
        if market.market_id == market_id:
            return market
    return None


def _related_markets(
    selected_market: PredictionMarketSearchResultResponse,
) -> list[PredictionMarketSearchResultResponse]:
    return [
        market
        for market in _SAMPLE_MARKETS
        if market.event_id == selected_market.event_id
        and market.market_id != selected_market.market_id
    ]


def _find_outcome(
    market: PredictionMarketSearchResultResponse,
    outcome_token_id: str,
) -> PredictionMarketOutcomeResponse | None:
    for outcome in market.outcomes:
        if outcome.outcome_token_id == outcome_token_id:
            return outcome
    return None


def _sample_prediction_market_positions(
    platform_account_id: str,
) -> list[PredictionMarketPositionResponse]:
    if not is_demo_mode_enabled():
        return []
    open_market = _find_market("mkt-fed-cut-september-2026")
    resolved_market = _find_market("mkt-may-2026-cpi-above-3")
    if open_market is None or resolved_market is None:
        return []
    open_outcome = _find_outcome(open_market, "yes-fed-cut-september-2026")
    resolved_outcome = _find_outcome(
        resolved_market,
        "yes-may-2026-cpi-above-3",
    )
    if open_outcome is None or resolved_outcome is None:
        return []

    open_quantity = 150.0
    open_average_entry_price = 0.37
    open_current_price = open_outcome.price
    open_cost_basis_usd = round(
        open_quantity * open_average_entry_price,
        2,
    )
    open_current_estimated_value_usd = (
        round(open_quantity * open_current_price, 2)
        if open_current_price is not None
        else None
    )
    open_unrealized_pnl_usd = (
        round(open_current_estimated_value_usd - open_cost_basis_usd, 2)
        if open_current_estimated_value_usd is not None
        else None
    )
    redeemable_quantity = 80.0
    redeemable_average_entry_price = 0.44
    redeemable_value_usd = round(redeemable_quantity, 2)
    redeemable_cost_basis_usd = round(
        redeemable_quantity * redeemable_average_entry_price,
        2,
    )

    return [
        PredictionMarketPositionResponse(
            id=(
                f"pm-position-{platform_account_id[:8]}-"
                f"{open_market.market_id}"
            ),
            platform_account_id=platform_account_id,
            provider="polymarket",
            event_id=open_market.event_id,
            event_title=open_market.event_title,
            market_id=open_market.market_id,
            market_question=open_market.market_question,
            condition_id=open_market.condition_id,
            outcome_token_id=open_outcome.outcome_token_id,
            outcome_label=open_outcome.label,
            quantity=open_quantity,
            average_entry_price=open_average_entry_price,
            current_price=open_current_price,
            current_estimated_value_usd=open_current_estimated_value_usd,
            cost_basis_usd=open_cost_basis_usd,
            unrealized_pnl_usd=open_unrealized_pnl_usd,
            realized_pnl_usd=0.0,
            redeemable_usd=None,
            status="open",
            resolution_status="pending",
            data_status=open_market.data_status,
            last_synced_at=open_market.last_synced_at,
            raw_payload_stored=False,
            warnings=[
                (
                    "Static position sample; live Polymarket position sync is "
                    "not configured."
                ),
            ],
        ),
        PredictionMarketPositionResponse(
            id=(
                f"pm-position-{platform_account_id[:8]}-"
                f"{resolved_market.market_id}"
            ),
            platform_account_id=platform_account_id,
            provider="polymarket",
            event_id=resolved_market.event_id,
            event_title=resolved_market.event_title,
            market_id=resolved_market.market_id,
            market_question=resolved_market.market_question,
            condition_id=resolved_market.condition_id,
            outcome_token_id=resolved_outcome.outcome_token_id,
            outcome_label=resolved_outcome.label,
            quantity=redeemable_quantity,
            average_entry_price=redeemable_average_entry_price,
            current_price=resolved_outcome.price,
            current_estimated_value_usd=redeemable_value_usd,
            cost_basis_usd=redeemable_cost_basis_usd,
            unrealized_pnl_usd=0.0,
            realized_pnl_usd=round(
                redeemable_value_usd - redeemable_cost_basis_usd,
                2,
            ),
            redeemable_usd=redeemable_value_usd,
            status="redeemable",
            resolution_status="redeemable",
            data_status=resolved_market.data_status,
            last_synced_at=resolved_market.resolution_checked_at,
            raw_payload_stored=False,
            warnings=[
                (
                    "Redeemable static sample; wallet redemption adapter is "
                    "not configured."
                ),
            ],
        ),
    ]


def _build_outcome_orderbook(
    market: PredictionMarketSearchResultResponse,
    outcome: PredictionMarketOutcomeResponse,
) -> PredictionMarketOutcomeOrderbookResponse:
    if market.status != "open" or outcome.price is None:
        return PredictionMarketOutcomeOrderbookResponse(
            outcome_token_id=outcome.outcome_token_id,
            label=outcome.label,
            data_status=market.data_status,
            bids=[],
            asks=[],
            best_bid=None,
            best_ask=None,
            midpoint=None,
            spread=None,
            last_trade_price=outcome.price,
            depth_usd=0.0,
            price_history=_price_history(outcome.price, market.volume_usd),
            last_synced_at=market.last_synced_at,
        )

    best_bid = round(max(0.01, outcome.price - 0.02), 2)
    best_ask = round(min(0.99, outcome.price + 0.02), 2)
    bids = _orderbook_levels(best_bid, -1)
    asks = _orderbook_levels(best_ask, 1)
    return PredictionMarketOutcomeOrderbookResponse(
        outcome_token_id=outcome.outcome_token_id,
        label=outcome.label,
        data_status=market.data_status,
        bids=bids,
        asks=asks,
        best_bid=best_bid,
        best_ask=best_ask,
        midpoint=round((best_bid + best_ask) / 2, 4),
        spread=round(best_ask - best_bid, 4),
        last_trade_price=outcome.price,
        depth_usd=_depth_usd([*bids, *asks]),
        price_history=_price_history(outcome.price, market.volume_usd),
        last_synced_at=market.last_synced_at,
    )


def _orderbook_levels(
    start_price: float,
    direction: int,
) -> list[PredictionMarketOrderbookLevelResponse]:
    sizes = [600.0, 1200.0, 2200.0]
    levels: list[PredictionMarketOrderbookLevelResponse] = []
    for index, size in enumerate(sizes):
        price = round(start_price + direction * 0.02 * index, 2)
        price = max(0.01, min(0.99, price))
        levels.append(
            PredictionMarketOrderbookLevelResponse(price=price, size=size)
        )
    return levels


def _depth_usd(levels: list[PredictionMarketOrderbookLevelResponse]) -> float:
    return round(sum(level.price * level.size for level in levels), 2)


def _price_history(
    price: float | None,
    volume_usd: float,
) -> list[PredictionMarketPriceHistoryPointResponse]:
    if price is None:
        return []
    return [
        PredictionMarketPriceHistoryPointResponse(
            timestamp="2026-06-20T12:00:00Z",
            price=round(max(0.01, min(0.99, price - 0.03)), 2),
            volume_usd=round(volume_usd * 0.08, 2),
        ),
        PredictionMarketPriceHistoryPointResponse(
            timestamp="2026-06-21T12:00:00Z",
            price=round(max(0.01, min(0.99, price - 0.01)), 2),
            volume_usd=round(volume_usd * 0.06, 2),
        ),
        PredictionMarketPriceHistoryPointResponse(
            timestamp=SAMPLE_MARKET_SYNCED_AT,
            price=price,
            volume_usd=round(volume_usd * 0.05, 2),
        ),
    ]


def _build_simulated_order_preview(
    *,
    platform_account_id: str,
    preview_number: int,
    market: PredictionMarketSearchResultResponse,
    outcome: PredictionMarketOutcomeResponse,
    orderbook: PredictionMarketOutcomeOrderbookResponse,
    request: CreatePredictionMarketSimulatedOrderPreviewRequest,
) -> PredictionMarketSimulatedOrderPreviewResponse:
    fillable_levels = [
        level for level in orderbook.asks if level.price <= request.limit_price
    ]
    liquidity_available = round(sum(level.size for level in fillable_levels), 4)
    remaining_to_fill = request.size
    estimated_cost = 0.0
    estimated_filled_size = 0.0
    for level in fillable_levels:
        if remaining_to_fill <= 0:
            break
        filled_size = min(remaining_to_fill, level.size)
        estimated_filled_size += filled_size
        estimated_cost += filled_size * level.price
        remaining_to_fill -= filled_size

    estimated_fill_price = (
        round(estimated_cost / estimated_filled_size, 4)
        if estimated_filled_size > 0
        else None
    )
    max_loss = round(request.limit_price * request.size, 2)
    max_payout = round(request.size, 2)
    warnings = _simulated_order_warnings(
        market=market,
        orderbook=orderbook,
        requested_size=request.size,
        estimated_filled_size=estimated_filled_size,
    )
    return PredictionMarketSimulatedOrderPreviewResponse(
        id=f"sim-{platform_account_id}-{preview_number}",
        platform_account_id=platform_account_id,
        provider="polymarket",
        market_id=market.market_id,
        market_question=market.market_question,
        outcome_token_id=outcome.outcome_token_id,
        outcome_label=outcome.label,
        side=request.side,
        order_type=request.order_type,
        size=request.size,
        limit_price=request.limit_price,
        implied_probability=request.limit_price,
        estimated_fill_price=estimated_fill_price,
        estimated_filled_size=round(estimated_filled_size, 4),
        remaining_size=round(max(0.0, request.size - estimated_filled_size), 4),
        estimated_cost_usd=round(estimated_cost, 2),
        max_loss_usd=max_loss,
        max_payout_usd=max_payout,
        scenario_if_win_usd=round(max_payout - max_loss, 2),
        scenario_if_lose_usd=round(-max_loss, 2),
        liquidity_available=liquidity_available,
        slippage=_simulated_order_slippage(
            estimated_fill_price,
            orderbook.midpoint,
        ),
        data_status=orderbook.data_status,
        source="static_orderbook_sample",
        simulation_only=True,
        warnings=warnings,
        created_at=SAMPLE_MARKET_SYNCED_AT,
        expires_at=SAMPLE_PREVIEW_EXPIRES_AT,
    )


def _simulated_order_slippage(
    estimated_fill_price: float | None,
    midpoint: float | None,
) -> float | None:
    if estimated_fill_price is None or midpoint is None:
        return None
    return round(estimated_fill_price - midpoint, 4)


def _simulated_order_warnings(
    *,
    market: PredictionMarketSearchResultResponse,
    orderbook: PredictionMarketOutcomeOrderbookResponse,
    requested_size: float,
    estimated_filled_size: float,
) -> list[str]:
    warnings: list[str] = []
    if market.status != "open":
        warnings.append("Market is not open; simulated fill size is zero.")
    if orderbook.data_status != "fresh":
        warnings.append("Orderbook data is not fresh.")
    if estimated_filled_size < requested_size:
        warnings.append("Static sample depth cannot fill the full requested size.")
    if estimated_filled_size == 0:
        warnings.append("Limit price is not marketable against sample asks.")
    return warnings


def _simulated_order_previews_response(
    platform_account_id: str,
) -> PredictionMarketSimulatedOrderPreviewsResponse:
    return PredictionMarketSimulatedOrderPreviewsResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source="memory",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        previews=_SIMULATED_ORDER_PREVIEWS.get(platform_account_id, []),
    )


def _watchlist_response(
    platform_account_id: str,
) -> PredictionMarketWatchlistResponse:
    items = list(_WATCHLISTS.get(platform_account_id, {}).values())
    return PredictionMarketWatchlistResponse(
        platform_account_id=platform_account_id,
        provider="polymarket",
        source="memory",
        generated_at=SAMPLE_MARKET_SYNCED_AT,
        items=items,
    )


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _normalize_research_tags(tags: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        cleaned = tag.strip().lower()[:32]
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        normalized.append(cleaned)
        if len(normalized) == 8:
            break
    return normalized


def _market_search_text(market: PredictionMarketSearchResultResponse) -> str:
    return " ".join(
        [
            market.event_title,
            market.market_question,
            market.category,
            *market.tags,
        ]
    ).lower()
