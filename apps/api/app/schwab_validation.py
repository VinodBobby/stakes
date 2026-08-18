from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SchwabCapabilityStatus = Literal["supported", "partial", "unsupported"]
SchwabPilotDecision = Literal["go", "no_go"]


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
                operation="order submission",
                status="partial",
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
                status="partial",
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
                status="partial",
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
                operation="rate and error behavior",
                status="partial",
                evidence=(
                    "apps/api/app/schwab.py: non-success provider responses map to "
                    "safe error codes and status codes",
                    "apps/api/tests/test_schwab.py: OAuth, market-data, portfolio, "
                    "and order failure tests",
                ),
                risks=(
                    "No provider-specific retry, backoff, rate-limit telemetry, "
                    "or circuit breaker is implemented.",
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
