from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import httpx
from fastapi import HTTPException

from app.schwab import (
    SchwabMarketDataGateway,
    SchwabPortfolioGateway,
    fetch_schwab_account_numbers,
)

SchwabCapabilityStatus = Literal["supported", "partial", "unsupported"]
SchwabPilotDecision = Literal["go", "no_go"]
SchwabSmokeStatus = Literal["passed", "failed"]


@dataclass(frozen=True)
class SchwabCapabilityFinding:
    operation: str
    status: SchwabCapabilityStatus
    evidence: tuple[str, ...]
    risks: tuple[str, ...] = ()


@dataclass(frozen=True)
class SchwabCapabilityReport:
    provider: Literal["schwab"]
    environment: Literal["live"]
    pilot_decision: SchwabPilotDecision
    findings: tuple[SchwabCapabilityFinding, ...]
    limitations: tuple[str, ...]
    operational_risks: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "environment": self.environment,
            "pilot_decision": self.pilot_decision,
            "findings": [
                {
                    "operation": finding.operation,
                    "status": finding.status,
                    "evidence": list(finding.evidence),
                    "risks": list(finding.risks),
                }
                for finding in self.findings
            ],
            "limitations": list(self.limitations),
            "operational_risks": list(self.operational_risks),
        }


@dataclass(frozen=True)
class SchwabReadOnlySmokeResult:
    status: SchwabSmokeStatus
    discovered_account_count: int
    account_route_verified: bool
    equity: float | None
    cash: float | None
    position_count: int
    price_history_bar_count: int
    warnings: tuple[str, ...]
    error_code: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "discovered_account_count": self.discovered_account_count,
            "account_route_verified": self.account_route_verified,
            "equity": self.equity,
            "cash": self.cash,
            "position_count": self.position_count,
            "price_history_bar_count": self.price_history_bar_count,
            "warnings": list(self.warnings),
            "error_code": self.error_code,
        }


def run_schwab_read_only_smoke_test(
    *,
    access_token: str,
    account_hash: str,
    symbol: str,
    start_date: str,
    end_date: str,
) -> SchwabReadOnlySmokeResult:
    """Run safe target-environment checks without placing or changing orders.

    The target mode is intentionally limited to account discovery, portfolio
    reads, and price history. Order submission, status, fills, cancel, and
    replace remain explicit product limitations until live safety gates pass.
    """

    discovered_account_count = 0
    account_route_verified = False
    equity = None
    cash = None
    position_count = 0
    warnings: list[str] = []

    try:
        discovered_accounts = fetch_schwab_account_numbers(
            access_token=access_token
        )
        discovered_account_count = len(discovered_accounts)
        route_verified = any(
            account.account_hash == account_hash for account in discovered_accounts
        )
        if not route_verified:
            return SchwabReadOnlySmokeResult(
                status="failed",
                discovered_account_count=discovered_account_count,
                account_route_verified=False,
                equity=None,
                cash=None,
                position_count=0,
                price_history_bar_count=0,
                warnings=(),
                error_code="SCHWAB_ACCOUNT_ROUTE_NOT_DISCOVERED",
            )

        account_route_verified = True
        account, positions, _, warnings = (
            SchwabPortfolioGateway().fetch_account_positions(
                access_token=access_token,
                account_hash=account_hash,
            )
        )
        equity = account.equity
        cash = account.cash
        position_count = len(positions)
        bars, _ = SchwabMarketDataGateway().fetch_price_history(
            access_token=access_token,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
        )
        return SchwabReadOnlySmokeResult(
            status="passed",
            discovered_account_count=discovered_account_count,
            account_route_verified=account_route_verified,
            equity=equity,
            cash=cash,
            position_count=position_count,
            price_history_bar_count=len(bars),
            warnings=tuple(warnings),
        )
    except HTTPException as error:
        return SchwabReadOnlySmokeResult(
            status="failed",
            discovered_account_count=discovered_account_count,
            account_route_verified=account_route_verified,
            equity=equity,
            cash=cash,
            position_count=position_count,
            price_history_bar_count=0,
            warnings=tuple(warnings),
            error_code=_provider_error_code(error.detail),
        )
    except httpx.TimeoutException:
        return SchwabReadOnlySmokeResult(
            status="failed",
            discovered_account_count=discovered_account_count,
            account_route_verified=account_route_verified,
            equity=equity,
            cash=cash,
            position_count=position_count,
            price_history_bar_count=0,
            warnings=tuple(warnings),
            error_code="SCHWAB_SMOKE_TIMEOUT",
        )
    except Exception:
        return SchwabReadOnlySmokeResult(
            status="failed",
            discovered_account_count=discovered_account_count,
            account_route_verified=account_route_verified,
            equity=equity,
            cash=cash,
            position_count=position_count,
            price_history_bar_count=0,
            warnings=tuple(warnings),
            error_code="SCHWAB_SMOKE_UNEXPECTED_ERROR",
        )


def build_schwab_capability_report() -> SchwabCapabilityReport:
    """Return the current, code-backed Schwab pilot capability assessment.

    This report is deliberately deterministic and does not contact Schwab. The
    provider smoke tests use mocked HTTP responses, while this report records
    which adapter behaviors are and are not exposed as product capabilities.
    """

    return SchwabCapabilityReport(
        provider="schwab",
        environment="live",
        pilot_decision="no_go",
        findings=(
            SchwabCapabilityFinding(
                operation="oauth connection and account discovery",
                status="supported",
                evidence=(
                    "apps/api/app/schwab.py: OAuth state, code exchange, and "
                    "accountNumbers parsing",
                    "apps/api/tests/test_schwab.py: OAuth start, discovery, "
                    "and connect route tests",
                ),
            ),
            SchwabCapabilityFinding(
                operation="balances and positions",
                status="supported",
                evidence=(
                    "apps/api/app/schwab.py: "
                    "SchwabPortfolioGateway.fetch_account_positions",
                    "apps/api/tests/test_schwab.py: account balance and equity "
                    "position normalization",
                ),
                risks=(
                    "Unsupported non-equity positions are reported as warnings "
                    "and are not included in the stock portfolio model.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="quotes and market data",
                status="partial",
                evidence=(
                    "apps/api/app/schwab.py: "
                    "SchwabMarketDataGateway.fetch_price_history",
                    "apps/api/tests/test_schwab.py: price-history normalization "
                    "and provider-error coverage",
                ),
                risks=(
                    "A real-time quote endpoint is not registered as a product "
                    "capability; only price history is covered.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="real-time quotes",
                status="unsupported",
                evidence=(
                    "apps/api/app/broker_integrations.py: Schwab capabilities "
                    "do not include real-time quotes",
                    "apps/api/app/schwab_validation.py: target smoke test uses "
                    "price history only",
                ),
                risks=(
                    "The first stock slice cannot claim current quote support "
                    "from the price-history adapter.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="paper trading",
                status="unsupported",
                evidence=(
                    "apps/api/app/broker_integrations.py: Schwab limitations "
                    "state that no paper environment is available",
                ),
                risks=(
                    "Target validation must remain read-only because Schwab "
                    "production access is live-only.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="order submission",
                status="unsupported",
                evidence=(
                    "apps/api/app/schwab.py: SchwabTradingGateway.submit_order "
                    "payload construction",
                    "apps/api/tests/test_schwab.py: mocked order submission "
                    "and provider-error coverage",
                ),
                risks=(
                    "Live order submission is not exposed to the UI or strategy "
                    "execution flow.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="order status and fills",
                status="unsupported",
                evidence=(
                    "apps/api/app/schwab.py: SchwabTradingGateway.fetch_order "
                    "normalization",
                    "apps/api/tests/test_schwab.py: mocked filled-order normalization",
                ),
                risks=(
                    "Provider status and fill data are not persisted or reconciled "
                    "as a live order workflow.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="cancel and replace",
                status="unsupported",
                evidence=(
                    "apps/api/app/schwab.py: SchwabTradingGateway.replace_order "
                    "and cancel_order",
                    "apps/api/tests/test_schwab.py: mocked cancel and replace requests",
                ),
                risks=(
                    "Cancel and replace are adapter primitives only and are not "
                    "exposed as live product actions.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="provider error mapping",
                status="supported",
                evidence=(
                    "apps/api/app/schwab.py: non-success provider responses map to "
                    "safe error codes and status codes",
                    "apps/api/tests/test_schwab.py: OAuth, market-data, portfolio, "
                    "and order failure tests",
                ),
                risks=(
                    "Provider status and response bodies are reduced to safe "
                    "application error codes.",
                ),
            ),
            SchwabCapabilityFinding(
                operation="rate-limit handling",
                status="unsupported",
                evidence=(
                    "apps/api/tests/test_schwab.py: 429 responses are mapped to "
                    "safe errors without retry",
                ),
                risks=(
                    "No provider-specific retry, backoff, Retry-After handling, "
                    "telemetry, or circuit breaker is implemented.",
                ),
            ),
        ),
        limitations=(
            "Schwab provides no paper-trading environment through this integration.",
            "Live execution is disabled at the product layer.",
            "Live preview mapping, reconciliation, audit persistence, "
            "rotated-token persistence, and safety gates are not complete.",
        ),
        operational_risks=(
            "A real account is required for provider validation, so live verification "
            "must remain read-only until all safety gates pass.",
            "Provider credentials and OAuth tokens must remain server-side and must "
            "never appear in logs or reports.",
        ),
    )


def _provider_error_code(detail: object) -> str:
    if isinstance(detail, dict) and isinstance(detail.get("code"), str):
        return str(detail["code"])
    if isinstance(detail, str) and detail.startswith("SCHWAB_"):
        return detail
    return "SCHWAB_SMOKE_PROVIDER_ERROR"
