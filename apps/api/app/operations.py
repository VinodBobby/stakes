from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException

from app.audit_events import list_audit_events
from app.backtests import sample_backtest_results
from app.identity import get_platform_account
from app.paper_orders import list_paper_orders
from app.portfolio import sample_current_portfolio
from app.schemas import (
    AccountSettingsResponse,
    AlertResponse,
    ConnectedAccountPositionResponse,
    DeploymentPaperOrderResponse,
    DeploymentResponse,
    JobResponse,
    ProviderRequestResponse,
    RetentionPolicyResponse,
    RiskCheckResponse,
    RiskPolicyResponse,
)


def _timestamp() -> str:
    return datetime(2026, 5, 13, 15, 45, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )


def _expires_at(minutes: int = 15) -> str:
    return (
        datetime(2026, 5, 13, 15, 45, tzinfo=UTC) + timedelta(minutes=minutes)
    ).isoformat().replace("+00:00", "Z")


def _pct_value(percent: str, fallback: float) -> float:
    try:
        return float(percent.replace("%", ""))
    except ValueError:
        return fallback


def list_jobs(platform_account_id: str) -> list[JobResponse]:
    get_platform_account(platform_account_id)
    return [
        JobResponse(
            id=f"job-sync-{platform_account_id[:8]}",
            platform_account_id=platform_account_id,
            name="Alpaca account sync",
            status="completed",
            updated_at="2026-05-13T15:20:00Z",
        ),
        JobResponse(
            id=f"job-backtest-{platform_account_id[:8]}",
            platform_account_id=platform_account_id,
            name="Backtest summary refresh",
            status="completed",
            updated_at="2026-05-13T15:25:00Z",
        ),
        JobResponse(
            id=f"job-confidence-{platform_account_id[:8]}",
            platform_account_id=platform_account_id,
            name="Confidence assessment refresh",
            status="running",
            updated_at="2026-05-13T15:30:00Z",
        ),
    ]


def list_alerts(platform_account_id: str) -> list[AlertResponse]:
    account = get_platform_account(platform_account_id)
    alerts: list[AlertResponse] = []
    if account.kill_switch == "armed":
        alerts.append(
            AlertResponse(
                id=f"alert-kill-switch-{platform_account_id[:8]}",
                platform_account_id=platform_account_id,
                severity="critical",
                title="Kill switch armed",
                reason_codes=["KILL_SWITCH_ACTIVE"],
                created_at=_timestamp(),
                acknowledged=False,
            )
        )
    return alerts


def list_connected_account_positions(
    platform_account_id: str,
    connected_financial_account_id: str,
) -> list[ConnectedAccountPositionResponse]:
    snapshot = sample_current_portfolio(platform_account_id)
    if snapshot.connected_financial_account_id != connected_financial_account_id:
        raise HTTPException(status_code=404, detail="CONNECTED_ACCOUNT_NOT_FOUND")

    return [
        ConnectedAccountPositionResponse(
            connected_financial_account_id=connected_financial_account_id,
            symbol=holding.symbol,
            quantity=holding.quantity or 0,
            market_value=holding.market_value,
            average_entry_price=holding.average_entry_price,
            data_status=holding.data_status,
        )
        for holding in snapshot.holdings
        if holding.holding_type == "stock"
    ]


def list_deployments(platform_account_id: str) -> list[DeploymentResponse]:
    get_platform_account(platform_account_id)
    orders = list_paper_orders(platform_account_id)
    return [
        DeploymentResponse(
            id=f"dep-paper-{platform_account_id[:8]}",
            platform_account_id=platform_account_id,
            strategy_name="AAPL vs Cash Momentum",
            strategy_version="v1",
            connected_account_name="Lab Alpaca Paper",
            allocation="$50,000",
            status="ready" if not orders else "running",
            drift="n/a" if not orders else "1.8%",
            last_run="2026-05-13T15:05:00Z",
            next_run="manual",
            preview_status="rejected",
            preview_side="buy",
            estimated_cash_impact="$236,189",
            projected_cash_allocation="0.0%",
            gate_summary="5 passed, 1 blocked",
            rejection_reasons=["INSUFFICIENT_CASH_AFTER_BUFFER"],
            paper_orders=[
                DeploymentPaperOrderResponse(
                    client_order_id=order.client_order_id,
                    side=order.side,
                    notional=f"${order.notional:,.0f}",
                    status=order.status,
                    filled_quantity=f"{order.filled.filled_quantity:g}",
                    average_fill_price=(
                        f"${order.filled.average_fill_price:,.2f}"
                        if order.filled.average_fill_price
                        else "pending"
                    ),
                    approver_user_id=order.approval.approver_user_id,
                    submitted_at=order.submitted_at,
                    reconciled_at=order.reconciled_at,
                )
                for order in orders
            ],
        )
    ]


def get_risk_policy(platform_account_id: str) -> RiskPolicyResponse:
    account = get_platform_account(platform_account_id)
    return RiskPolicyResponse(
        platform_account_id=platform_account_id,
        no_margin=True,
        no_shorting=True,
        no_options=True,
        paper_only=True,
        cash_buffer_pct=_pct_value(account.risk_limits.get("minCashBuffer", ""), 5),
        max_single_position_pct=_pct_value(
            account.risk_limits.get("maxSinglePosition", ""),
            10,
        ),
        max_strategy_allocation_pct=_pct_value(
            account.risk_limits.get("maxStrategyAllocation", ""),
            25,
        ),
        data_freshness_tolerance_minutes=15,
        confidence_threshold=40,
    )


def list_risk_checks(platform_account_id: str) -> list[RiskCheckResponse]:
    get_platform_account(platform_account_id)
    return [
        RiskCheckResponse(
            id=f"risk-portfolio-{platform_account_id[:8]}",
            platform_account_id=platform_account_id,
            gate="portfolio",
            status="passed",
            object_type="portfolio_snapshot",
            object_id=sample_current_portfolio(platform_account_id).id,
            reason_codes=[],
            evaluated_at=_timestamp(),
        ),
        RiskCheckResponse(
            id=f"risk-cash-{platform_account_id[:8]}",
            platform_account_id=platform_account_id,
            gate="cash",
            status="blocked",
            object_type="order_preview",
            object_id="op-dec-strat-aapl-cash-v1",
            reason_codes=["INSUFFICIENT_CASH_AFTER_BUFFER"],
            evaluated_at=_timestamp(),
        ),
    ]


def list_provider_requests(platform_account_id: str) -> list[ProviderRequestResponse]:
    get_platform_account(platform_account_id)
    snapshot = sample_current_portfolio(platform_account_id)
    backtests = sample_backtest_results(platform_account_id)
    audits = list_audit_events(platform_account_id)
    requests: list[ProviderRequestResponse] = []

    for metadata in snapshot.request_metadata:
        requests.append(
            ProviderRequestResponse(
                id=metadata.request_id,
                platform_account_id=platform_account_id,
                provider=metadata.provider,
                provider_environment=metadata.provider_environment,
                endpoint_family="portfolio",
                request_type=metadata.endpoint,
                symbols=[holding.symbol for holding in snapshot.holdings],
                timeframe=None,
                feed=None,
                adjustment=None,
                request_hash=f"hash-{metadata.request_id}",
                response_hash=f"response-{metadata.request_id}",
                bar_count=None,
                missing_data_flags=snapshot.warnings,
                provider_request_id=metadata.request_id,
                retrieved_at=metadata.requested_at,
                expires_at=_expires_at(),
                error=None,
                raw_payload_stored=False,
            )
        )

    for backtest in backtests:
        metadata = backtest.request_metadata
        requests.append(
            ProviderRequestResponse(
                id=metadata.request_id,
                platform_account_id=platform_account_id,
                provider=metadata.provider,
                provider_environment=metadata.provider_environment,
                endpoint_family="market_data",
                request_type=metadata.endpoint,
                symbols=[backtest.symbol, backtest.benchmark_symbol],
                timeframe="1Day",
                feed="iex",
                adjustment="all",
                request_hash=backtest.input_hash,
                response_hash=f"response-{backtest.input_hash[:12]}",
                bar_count=backtest.bar_count,
                missing_data_flags=backtest.missing_data_flags,
                provider_request_id=metadata.request_id,
                retrieved_at=metadata.requested_at,
                expires_at=_expires_at(60),
                error=None if backtest.status != "failed" else "BACKTEST_FAILED",
                raw_payload_stored=False,
            )
        )

    for event in audits:
        if event.request_metadata is None:
            continue
        metadata = event.request_metadata
        requests.append(
            ProviderRequestResponse(
                id=f"audit-{metadata.request_id}",
                platform_account_id=platform_account_id,
                provider=metadata.provider,
                provider_environment=metadata.provider_environment,
                endpoint_family="audit",
                request_type=metadata.endpoint,
                symbols=[],
                timeframe=None,
                feed=None,
                adjustment=None,
                request_hash=event.idempotency_key,
                response_hash=None,
                bar_count=None,
                missing_data_flags=[],
                provider_request_id=metadata.request_id,
                retrieved_at=metadata.requested_at,
                expires_at=_expires_at(1440),
                error=None,
                raw_payload_stored=False,
            )
        )

    return requests


def get_account_settings(platform_account_id: str) -> AccountSettingsResponse:
    policy = get_risk_policy(platform_account_id)
    return AccountSettingsResponse(
        platform_account_id=platform_account_id,
        decision_settings={
            "freshnessTolerance": f"{policy.data_freshness_tolerance_minutes} minutes",
            "reconciliationRequired": "yes",
            "paperOnly": "yes",
        },
        risk_settings={
            "maxStrategyAllocation": f"{policy.max_strategy_allocation_pct:g}%",
            "maxSinglePosition": f"{policy.max_single_position_pct:g}%",
            "minCashBuffer": f"{policy.cash_buffer_pct:g}%",
        },
        alpaca_data_settings={
            "historicalFeed": "iex",
            "adjustment": "all",
            "directBrowserCalls": "disabled",
        },
        confidence_thresholds={
            "paperPreview": str(policy.confidence_threshold),
            "paperReady": "70",
        },
        cache_ttls={
            "marketData": "5 minutes",
            "portfolioSnapshot": "15 minutes",
            "assetValidation": "24 hours",
        },
        raw_debug_payloads_enabled=False,
    )


def get_retention_policy(platform_account_id: str) -> RetentionPolicyResponse:
    get_platform_account(platform_account_id)
    return RetentionPolicyResponse(
        platform_account_id=platform_account_id,
        decision_runs_days=90,
        backtest_results_days=180,
        audit_events_days=365,
        provider_request_metadata_days=365,
        raw_debug_payload_days=7,
        raw_debug_payloads_enabled=False,
        full_historical_ohlcv_persisted=False,
    )
