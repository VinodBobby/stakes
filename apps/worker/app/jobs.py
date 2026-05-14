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
