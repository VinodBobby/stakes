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
