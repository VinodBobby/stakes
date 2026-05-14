from dataclasses import dataclass
from typing import Literal

JobName = Literal[
    "account_sync",
    "ai_generation",
    "backtest",
    "connector_sandbox",
    "data_ingestion",
    "notification",
    "paper_execution",
    "reconciliation",
    "strategy_validation",
]


@dataclass(frozen=True)
class JobContext:
    job_name: JobName
    platform_account_id: str
    requested_by_user_id: str
    trace_id: str

    def queue_name(self) -> str:
        return f"stakes:{self.job_name}"


@dataclass(frozen=True)
class AccountSyncJob:
    context: JobContext
    connected_financial_account_id: str
    provider: Literal["Alpaca"]
    provider_environment: Literal["paper"]

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.connected_financial_account_id}:account_sync"
        )


@dataclass(frozen=True)
class BacktestJob:
    context: JobContext
    strategy_version_id: str
    symbol: str
    start_date: str
    end_date: str
    timeframe: Literal["1Day", "1Hour"] = "1Day"

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.strategy_version_id}:"
            f"{self.symbol.upper()}:{self.timeframe}:backtest"
        )


@dataclass(frozen=True)
class OrderPreviewJob:
    context: JobContext
    strategy_id: str
    strategy_version_id: str
    decision_id: str
    connected_financial_account_id: str

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.strategy_version_id}:"
            f"{self.decision_id}:order_preview"
        )


@dataclass(frozen=True)
class PaperOrderSubmitJob:
    context: JobContext
    strategy_id: str
    strategy_version_id: str
    decision_id: str
    preview_id: str
    connected_financial_account_id: str

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.preview_id}:paper_order_submit"
        )


@dataclass(frozen=True)
class PaperOrderReconcileJob:
    context: JobContext
    paper_order_id: str
    client_order_id: str

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.client_order_id}:paper_order_reconcile"
        )
