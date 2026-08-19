from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from fastapi import HTTPException

from app.alpaca import (
    AlpacaAccountRecord,
    AlpacaMode,
    AlpacaOrderRecord,
    AlpacaPaperTradingGateway,
    AlpacaPositionRecord,
    AlpacaQuoteRecord,
)
from app.schemas import AlpacaRequestMetadataResponse, AssetValidationResponse

AlpacaCapabilityStatus = Literal["supported", "partial", "unsupported"]
AlpacaPilotDecision = Literal["go", "no_go"]
AlpacaSmokeStatus = Literal["passed", "failed"]
DEFAULT_PAPER_FILL_POLL_ATTEMPTS = 5
DEFAULT_PAPER_FILL_POLL_INTERVAL_SECONDS = 1.0


class AlpacaPaperSmokeGateway(Protocol):
    def fetch_account(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaAccountRecord, AlpacaRequestMetadataResponse]: ...

    def fetch_positions(
        self,
        connected_financial_account_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[AlpacaPositionRecord], AlpacaRequestMetadataResponse]: ...

    def validate_symbol(
        self,
        symbol: str,
        mode: AlpacaMode = "paper",
    ) -> AssetValidationResponse: ...

    def fetch_latest_quote(
        self,
        symbol: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaQuoteRecord, AlpacaRequestMetadataResponse]: ...

    def fetch_bars(
        self,
        *,
        symbol: str,
        start_date: str,
        end_date: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[list[object], AlpacaRequestMetadataResponse]: ...

    def submit_order(
        self,
        *,
        client_order_id: str,
        symbol: str,
        side: Literal["buy", "sell"],
        notional: float,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]: ...

    def fetch_order(
        self,
        client_order_id: str,
        mode: AlpacaMode = "paper",
    ) -> tuple[AlpacaOrderRecord, AlpacaRequestMetadataResponse]: ...


@dataclass(frozen=True)
class AlpacaCapabilityFinding:
    operation: str
    status: AlpacaCapabilityStatus
    evidence: tuple[str, ...]
    risks: tuple[str, ...] = ()


@dataclass(frozen=True)
class AlpacaCapabilityReport:
    provider: Literal["alpaca"]
    environment: Literal["paper", "live"]
    pilot_decision: AlpacaPilotDecision
    findings: tuple[AlpacaCapabilityFinding, ...]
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
class AlpacaPaperSmokeResult:
    status: AlpacaSmokeStatus
    environment: Literal["paper"]
    account_connected: bool
    balances_verified: bool
    positions_verified: bool
    symbol_verified: bool
    latest_quote_verified: bool
    price_history_bar_count: int
    paper_order_submitted: bool
    paper_order_status_verified: bool
    paper_fill_data_verified: bool
    idempotency_verified: bool
    warnings: tuple[str, ...]
    error_code: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "environment": self.environment,
            "account_connected": self.account_connected,
            "balances_verified": self.balances_verified,
            "positions_verified": self.positions_verified,
            "symbol_verified": self.symbol_verified,
            "latest_quote_verified": self.latest_quote_verified,
            "price_history_bar_count": self.price_history_bar_count,
            "paper_order_submitted": self.paper_order_submitted,
            "paper_order_status_verified": self.paper_order_status_verified,
            "paper_fill_data_verified": self.paper_fill_data_verified,
            "idempotency_verified": self.idempotency_verified,
            "warnings": list(self.warnings),
            "error_code": self.error_code,
        }


def run_alpaca_paper_smoke_test(
    *,
    connected_financial_account_id: str,
    symbol: str,
    start_date: str,
    end_date: str,
    include_paper_order: bool = False,
    client_order_id: str = "stakes-alpaca-paper-smoke-aapl",
    fill_poll_attempts: int = DEFAULT_PAPER_FILL_POLL_ATTEMPTS,
    fill_poll_interval_seconds: float = DEFAULT_PAPER_FILL_POLL_INTERVAL_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
    gateway: AlpacaPaperSmokeGateway | None = None,
) -> AlpacaPaperSmokeResult:
    """Run repeatable paper checks without ever selecting the real gateway mode.

    The order portion is opt-in because it submits a small paper order. Live
    order submission is not part of this smoke test.
    """

    adapter = gateway or AlpacaPaperTradingGateway()
    account_connected = False
    balances_verified = False
    positions_verified = False
    symbol_verified = False
    latest_quote_verified = False
    price_history_bar_count = 0
    paper_order_submitted = False
    paper_order_status_verified = False
    paper_fill_data_verified = False
    idempotency_verified = False

    if fill_poll_attempts < 1 or fill_poll_interval_seconds < 0:
        return _failed_result(
            account_connected=account_connected,
            balances_verified=balances_verified,
            positions_verified=positions_verified,
            symbol_verified=symbol_verified,
            latest_quote_verified=latest_quote_verified,
            price_history_bar_count=price_history_bar_count,
            error_code="ALPACA_SMOKE_FILL_POLL_CONFIG_INVALID",
        )

    try:
        account, _ = adapter.fetch_account(
            connected_financial_account_id,
            mode="paper",
        )
        account_connected = (
            bool(account.account_id)
            and account.status.upper() == "ACTIVE"
            and not account.trading_blocked
            and not account.transfers_blocked
            and not account.account_blocked
        )
        balances_verified = (
            account.currency == "USD"
            and account.equity >= 0
            and account.cash >= 0
            and account.buying_power >= 0
        )

        positions, _ = adapter.fetch_positions(
            connected_financial_account_id,
            mode="paper",
        )
        positions_verified = all(
            position.symbol and position.quantity >= 0 for position in positions
        )
        if not account_connected or not balances_verified:
            return _failed_result(
                account_connected=account_connected,
                balances_verified=balances_verified,
                positions_verified=positions_verified,
                symbol_verified=symbol_verified,
                latest_quote_verified=latest_quote_verified,
                price_history_bar_count=price_history_bar_count,
                error_code="ALPACA_SMOKE_ACCOUNT_NOT_VERIFIED",
            )
        if not positions_verified:
            return _failed_result(
                account_connected=account_connected,
                balances_verified=balances_verified,
                positions_verified=positions_verified,
                symbol_verified=symbol_verified,
                latest_quote_verified=latest_quote_verified,
                price_history_bar_count=price_history_bar_count,
                error_code="ALPACA_SMOKE_POSITIONS_NOT_VERIFIED",
            )

        validation = adapter.validate_symbol(symbol, mode="paper")
        symbol_verified = validation.status == "validated"
        if not symbol_verified:
            return _failed_result(
                account_connected=account_connected,
                balances_verified=balances_verified,
                positions_verified=positions_verified,
                symbol_verified=False,
                latest_quote_verified=latest_quote_verified,
                price_history_bar_count=price_history_bar_count,
                error_code="ALPACA_SMOKE_SYMBOL_NOT_VALIDATED",
            )

        latest_quote, _ = adapter.fetch_latest_quote(symbol, mode="paper")
        latest_quote_verified = (
            latest_quote.symbol == symbol.upper()
            and latest_quote.bid_price > 0
            and latest_quote.ask_price > 0
            and latest_quote.ask_price >= latest_quote.bid_price
        )
        if not latest_quote_verified:
            return _failed_result(
                account_connected=account_connected,
                balances_verified=balances_verified,
                positions_verified=positions_verified,
                symbol_verified=symbol_verified,
                latest_quote_verified=latest_quote_verified,
                price_history_bar_count=price_history_bar_count,
                error_code="ALPACA_SMOKE_QUOTE_NOT_VERIFIED",
            )

        bars, _ = adapter.fetch_bars(
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            mode="paper",
        )
        price_history_bar_count = len(bars)
        if price_history_bar_count == 0:
            return _failed_result(
                account_connected=account_connected,
                balances_verified=balances_verified,
                positions_verified=positions_verified,
                symbol_verified=symbol_verified,
                latest_quote_verified=latest_quote_verified,
                price_history_bar_count=price_history_bar_count,
                error_code="ALPACA_SMOKE_PRICE_HISTORY_EMPTY",
            )

        if include_paper_order:
            submitted, _ = adapter.submit_order(
                client_order_id=client_order_id,
                symbol=symbol,
                side="buy",
                notional=1,
                mode="paper",
            )
            repeated, _ = adapter.submit_order(
                client_order_id=client_order_id,
                symbol=symbol,
                side="buy",
                notional=1,
                mode="paper",
            )
            paper_order_submitted = bool(submitted.provider_order_id)
            idempotency_verified = (
                submitted.provider_order_id == repeated.provider_order_id
                and submitted.client_order_id == client_order_id
            )
            for attempt in range(fill_poll_attempts):
                fetched, _ = adapter.fetch_order(client_order_id, mode="paper")
                paper_order_status_verified = (
                    fetched.provider_order_id == submitted.provider_order_id
                    and fetched.status
                    in {
                        "accepted",
                        "filled",
                        "partially_filled",
                        "rejected",
                        "cancelled",
                    }
                )
                paper_fill_data_verified = fetched.filled_quantity >= 0 and (
                    fetched.status == "filled"
                    and fetched.filled_quantity > 0
                    and fetched.filled_average_price is not None
                )
                if paper_fill_data_verified or fetched.status in {
                    "filled",
                    "rejected",
                    "cancelled",
                }:
                    break
                if attempt + 1 < fill_poll_attempts and fill_poll_interval_seconds:
                    sleep_fn(fill_poll_interval_seconds)
            if not (
                paper_order_submitted
                and idempotency_verified
                and paper_order_status_verified
                and paper_fill_data_verified
            ):
                return _failed_result(
                    account_connected=account_connected,
                    balances_verified=balances_verified,
                    positions_verified=positions_verified,
                    symbol_verified=symbol_verified,
                    latest_quote_verified=latest_quote_verified,
                    price_history_bar_count=price_history_bar_count,
                    paper_order_submitted=paper_order_submitted,
                    paper_order_status_verified=paper_order_status_verified,
                    paper_fill_data_verified=paper_fill_data_verified,
                    idempotency_verified=idempotency_verified,
                    error_code="ALPACA_SMOKE_FILL_NOT_VERIFIED",
                )

        return AlpacaPaperSmokeResult(
            status="passed",
            environment="paper",
            account_connected=account_connected,
            balances_verified=balances_verified,
            positions_verified=positions_verified,
            symbol_verified=symbol_verified,
            latest_quote_verified=latest_quote_verified,
            price_history_bar_count=price_history_bar_count,
            paper_order_submitted=paper_order_submitted,
            paper_order_status_verified=paper_order_status_verified,
            paper_fill_data_verified=paper_fill_data_verified,
            idempotency_verified=idempotency_verified,
            warnings=(
                ("PAPER_ORDER_CHECK_SKIPPED",) if not include_paper_order else ()
            ),
        )
    except HTTPException as error:
        return _failed_result(
            account_connected=account_connected,
            balances_verified=balances_verified,
            positions_verified=positions_verified,
            symbol_verified=symbol_verified,
            latest_quote_verified=latest_quote_verified,
            price_history_bar_count=price_history_bar_count,
            paper_order_submitted=paper_order_submitted,
            paper_order_status_verified=paper_order_status_verified,
            paper_fill_data_verified=paper_fill_data_verified,
            idempotency_verified=idempotency_verified,
            error_code=_provider_error_code(error.detail),
        )
    except Exception:
        return _failed_result(
            account_connected=account_connected,
            balances_verified=balances_verified,
            positions_verified=positions_verified,
            symbol_verified=symbol_verified,
            latest_quote_verified=latest_quote_verified,
            price_history_bar_count=price_history_bar_count,
            paper_order_submitted=paper_order_submitted,
            paper_order_status_verified=paper_order_status_verified,
            paper_fill_data_verified=paper_fill_data_verified,
            idempotency_verified=idempotency_verified,
            error_code="ALPACA_SMOKE_UNEXPECTED_ERROR",
        )


def build_alpaca_capability_report() -> AlpacaCapabilityReport:
    """Return the current code-backed Alpaca fallback assessment.

    The report is deterministic and does not contact Alpaca. Target checks are
    limited to the paper environment and must not be used as live approval.
    """

    return AlpacaCapabilityReport(
        provider="alpaca",
        environment="live",
        pilot_decision="no_go",
        findings=(
            AlpacaCapabilityFinding(
                operation="account connection and balances",
                status="supported",
                evidence=(
                    "apps/api/app/alpaca.py: AlpacaPaperTradingGateway.fetch_account",
                    "apps/api/tests/test_alpaca.py: paper account normalization",
                ),
                risks=(
                    "The smoke runner validates configured paper credentials only; "
                    "it does not approve live credentials.",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="positions",
                status="supported",
                evidence=(
                    "apps/api/app/alpaca.py: AlpacaPaperTradingGateway.fetch_positions",
                    "apps/api/tests/test_alpaca.py: paper position normalization",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="quotes and market data",
                status="supported",
                evidence=(
                    "apps/api/app/alpaca.py: fetch_latest_quote uses "
                    "/v2/stocks/quotes/latest",
                    "apps/api/tests/test_alpaca.py: latest quote and bar "
                    "normalization",
                ),
                risks=(
                    "Quote availability and freshness depend on the configured "
                    "IEX feed entitlement and provider response.",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="order submission",
                status="partial",
                evidence=(
                    "apps/api/app/alpaca.py: submit_order uses the paper endpoint",
                    "apps/api/tests/test_alpaca.py: paper notional order request",
                ),
                risks=(
                    "Stakes exposes paper order submission only; live execution is "
                    "not wired into the gateway or product flow.",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="order status and fills",
                status="partial",
                evidence=(
                    "apps/api/app/alpaca.py: fetch_order normalizes paper order state",
                    "apps/api/app/paper_orders.py: reconciliation remains paper-only",
                ),
                risks=(
                    "Paper status and fills do not establish live execution readiness "
                    "or reconciliation completeness.",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="cancel and replace",
                status="unsupported",
                evidence=(
                    "apps/api/app/alpaca.py: no cancel_order or replace_order gateway "
                    "operation is exposed",
                    "apps/api/tests/test_alpaca.py: no product cancel/replace path",
                ),
                risks=(
                    "The fallback cannot claim a complete order lifecycle until "
                    "paper-safe cancel/replace and reconciliation are implemented.",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="idempotency",
                status="supported",
                evidence=(
                    "apps/api/app/alpaca.py: submit_order checks client_order_id "
                    "before POST /v2/orders",
                    "apps/api/tests/test_paper_orders.py: duplicate client order "
                    "requests are deduplicated",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="paper and live separation",
                status="supported",
                evidence=(
                    "apps/api/app/alpaca.py: separate paper and real credentials "
                    "and URLs",
                    "apps/api/app/alpaca.py: AlpacaPaperTradingGateway "
                    "rejects real mode",
                ),
                risks=(
                    "Live credentials may be stored for validation, but no live order "
                    "path may be inferred from that configuration.",
                ),
            ),
            AlpacaCapabilityFinding(
                operation="rate-limit handling",
                status="partial",
                evidence=(
                    "apps/api/app/alpaca.py: provider HTTP failures preserve the "
                    "provider status code, including 429",
                ),
                risks=(
                    "No Retry-After handling, backoff, circuit breaker, or provider "
                    "rate telemetry is implemented.",
                ),
            ),
        ),
        limitations=(
            "The target smoke runner uses paper credentials and cannot approve "
            "live execution.",
            "The latest quote check uses the IEX feed and does not establish live "
            "market-data readiness.",
            "Cancel and replace are not exposed by the Alpaca gateway.",
            "The existing paper order flow does not establish live order "
            "reconciliation.",
            "Provider rate limits are surfaced as safe errors without retry or "
            "backoff.",
        ),
        operational_risks=(
            "Paper fills and paper buying power can differ from live behavior.",
            "Market-data feed entitlements and delayed data can change quote "
            "freshness.",
            "Provider order updates are asynchronous; status polling alone is "
            "not a complete audit trail.",
            "Credentials and raw provider payloads must remain server-side and "
            "out of smoke reports.",
        ),
    )


def _failed_result(
    *,
    account_connected: bool,
    balances_verified: bool,
    positions_verified: bool,
    symbol_verified: bool,
    latest_quote_verified: bool,
    price_history_bar_count: int,
    error_code: str,
    paper_order_submitted: bool = False,
    paper_order_status_verified: bool = False,
    paper_fill_data_verified: bool = False,
    idempotency_verified: bool = False,
) -> AlpacaPaperSmokeResult:
    return AlpacaPaperSmokeResult(
        status="failed",
        environment="paper",
        account_connected=account_connected,
        balances_verified=balances_verified,
        positions_verified=positions_verified,
        symbol_verified=symbol_verified,
        latest_quote_verified=latest_quote_verified,
        price_history_bar_count=price_history_bar_count,
        paper_order_submitted=paper_order_submitted,
        paper_order_status_verified=paper_order_status_verified,
        paper_fill_data_verified=paper_fill_data_verified,
        idempotency_verified=idempotency_verified,
        warnings=(),
        error_code=error_code,
    )


def _provider_error_code(detail: object) -> str:
    if isinstance(detail, dict) and isinstance(detail.get("code"), str):
        return str(detail["code"])
    if isinstance(detail, str):
        return detail
    return "ALPACA_SMOKE_PROVIDER_ERROR"
