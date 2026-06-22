import json
from dataclasses import dataclass
from typing import Any, Literal, get_args

JobName = Literal[
    "account_sync",
    "ai_generation",
    "backtest",
    "connector_sandbox",
    "data_ingestion",
    "notification",
    "optimization",
    "paper_execution",
    "reconciliation",
    "strategy_validation",
]

SUPPORTED_JOB_NAMES = frozenset(get_args(JobName))


@dataclass(frozen=True)
class JobContext:
    job_name: JobName
    platform_account_id: str
    requested_by_user_id: str
    trace_id: str

    def queue_name(self) -> str:
        return f"stakes:{self.job_name}"


@dataclass(frozen=True)
class WorkerJobEnvelope:
    job_id: str
    job_name: JobName
    queue_name: str
    platform_account_id: str
    requested_by_user_id: str
    trace_id: str
    request_key: str | None
    payload: dict[str, Any]
    attempts: int = 0

    @property
    def idempotency_key(self) -> str:
        return self.request_key or self.job_id


def supported_queue_names(prefix: str = "stakes") -> list[str]:
    return [f"{prefix}:{job_name}" for job_name in sorted(SUPPORTED_JOB_NAMES)]


def parse_worker_job(raw_payload: bytes | str) -> WorkerJobEnvelope:
    data = parse_worker_job_payload(raw_payload)
    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    job_name = data.get("job_name") or data.get("type")

    if job_name not in SUPPORTED_JOB_NAMES:
        raise ValueError("Worker job payload has an unsupported job_name")

    return WorkerJobEnvelope(
        job_id=_required_str(data, "job_id", fallback_key="id"),
        job_name=job_name,
        queue_name=str(data.get("queue_name") or f"stakes:{job_name}"),
        platform_account_id=_required_context_str(
            data,
            context,
            "platform_account_id",
        ),
        requested_by_user_id=_required_context_str(
            data,
            context,
            "requested_by_user_id",
        ),
        trace_id=_required_context_str(data, context, "trace_id"),
        request_key=_optional_str(data.get("request_key")),
        payload=payload,
        attempts=int(data.get("attempts") or 0),
    )


def parse_worker_job_payload(raw_payload: bytes | str) -> dict[str, Any]:
    if isinstance(raw_payload, bytes):
        raw_payload = raw_payload.decode("utf-8")

    try:
        data = json.loads(raw_payload)
    except json.JSONDecodeError as error:
        raise ValueError("Worker job payload must be valid JSON") from error

    if not isinstance(data, dict):
        raise ValueError("Worker job payload must be a JSON object")
    return data


def worker_job_retry_payload(raw_payload: bytes | str, attempts: int) -> str:
    data = parse_worker_job_payload(raw_payload)
    data["attempts"] = attempts
    return json.dumps(data, sort_keys=True)


def _required_str(
    data: dict[str, Any],
    key: str,
    *,
    fallback_key: str | None = None,
) -> str:
    value = data.get(key)
    if value is None and fallback_key is not None:
        value = data.get(fallback_key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Worker job payload is missing {key}")
    return value


def _required_context_str(
    data: dict[str, Any],
    context: dict[str, Any],
    key: str,
) -> str:
    value = data.get(key) or context.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Worker job payload is missing {key}")
    return value


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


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
class OptimizationJob:
    context: JobContext
    optimization_run_id: str
    strategy_version_id: str

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.optimization_run_id}:optimization"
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


@dataclass(frozen=True)
class VerifiedTradeCallJob:
    context: JobContext
    run_id: str
    ticker: str
    timeframe: Literal["swing"] = "swing"
    strategy_type: Literal["long_only"] = "long_only"
    minimum_rr: float = 2.0
    risk_per_trade_pct: float = 0.5
    max_spread_pct: float = 0.5
    minimum_liquidity: int = 1_000_000
    require_human_approval: bool = True
    retryable_verifier_fields: tuple[str, ...] = ()

    def request_key(self) -> str:
        return (
            f"{self.context.platform_account_id}:"
            f"{self.run_id}:verified_trade_call"
        )

    def payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": "verified_trade_call",
            "run_id": self.run_id,
            "ticker": self.ticker.upper(),
            "timeframe": self.timeframe,
            "strategy_type": self.strategy_type,
            "minimum_rr": self.minimum_rr,
            "risk_per_trade_pct": self.risk_per_trade_pct,
            "max_spread_pct": self.max_spread_pct,
            "minimum_liquidity": self.minimum_liquidity,
            "require_human_approval": self.require_human_approval,
        }
        if self.retryable_verifier_fields:
            payload["retryable_verifier_fields"] = list(
                self.retryable_verifier_fields
            )
        return payload
