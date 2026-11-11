import json
import math
from dataclasses import dataclass
from typing import Any, Literal, cast, get_args

from stakes_runtime.config import (
    WORKER_QUEUE_CLASSES,
    WorkerProfile,
    WorkerQueueClass,
)
from stakes_runtime.errors import StakesError, legacy_error_payload

JobName = Literal[
    "account_sync",
    "ai_generation",
    "backtest",
    "contact_import",
    "connector_sandbox",
    "data_ingestion",
    "holdings_review",
    "market_scan",
    "notification",
    "notification_fanout",
    "optimization",
    "paper_execution",
    "plan_outcomes",
    "pre_open_check",
    "reconciliation",
    "strategy_validation",
]

SUPPORTED_JOB_NAMES = frozenset(get_args(JobName))
WORKER_JOB_SCHEMA_VERSION = 1
STREAM_QUEUE_PREFIX = "stakes:stream"
JOB_QUEUE_CLASSES: dict[JobName, WorkerQueueClass] = {
    "account_sync": WorkerQueueClass.SYNCHRONIZATION,
    "ai_generation": WorkerQueueClass.COMPUTE,
    "backtest": WorkerQueueClass.COMPUTE,
    "connector_sandbox": WorkerQueueClass.COMPUTE,
    "contact_import": WorkerQueueClass.NOTIFICATIONS,
    "data_ingestion": WorkerQueueClass.SYNCHRONIZATION,
    "holdings_review": WorkerQueueClass.COMPUTE,
    "market_scan": WorkerQueueClass.COMPUTE,
    "notification": WorkerQueueClass.NOTIFICATIONS,
    "notification_fanout": WorkerQueueClass.NOTIFICATIONS,
    "optimization": WorkerQueueClass.COMPUTE,
    "paper_execution": WorkerQueueClass.EXECUTION,
    "plan_outcomes": WorkerQueueClass.COMPUTE,
    "pre_open_check": WorkerQueueClass.COMPUTE,
    "reconciliation": WorkerQueueClass.EXECUTION,
    "strategy_validation": WorkerQueueClass.COMPUTE,
}
LEAN_COMPUTE_JOB_NAMES = frozenset({"backtest", "optimization"})

WORKER_ENVELOPE_FIELDS = frozenset(
    {
        "schema_version",
        "attempts",
        "id",
        "job_id",
        "job_name",
        "type",  # Legacy alias retained during rolling deployment.
        "queue_name",
        "platform_account_id",
        "requested_by_user_id",
        "trace_id",
        "correlation_id",
        "environment",
        "connected_financial_account_id",
        "context",
        "request_key",
        "payload",
    }
)
WORKER_CONTEXT_FIELDS = frozenset(
    {
        "platform_account_id",
        "requested_by_user_id",
        "trace_id",
        "correlation_id",
        "environment",
        "connected_financial_account_id",
    }
)
JOB_PAYLOAD_FIELDS: dict[str, frozenset[str]] = {
    "account_sync": frozenset(
        {"connected_financial_account_id", "provider", "provider_environment"}
    ),
    "ai_generation": frozenset({"prompt", "model", "input", "output"}),
    "backtest": frozenset(
        {
            "automation_cycle_id",
            "strategy_version_id",
            "symbol",
            "start_date",
            "end_date",
            "timeframe",
        }
    ),
    "connector_sandbox": frozenset({"connector", "operation", "input"}),
    "contact_import": frozenset({"import_id"}),
    "data_ingestion": frozenset(
        {
            "symbol",
            "symbols",
            "universe_id",
            "session_date",
            "start_date",
            "end_date",
            "timeframe",
        }
    ),
    "holdings_review": frozenset({"connected_financial_account_id", "session_date"}),
    "market_scan": frozenset(
        {"session_date", "universe_id", "max_finalists", "filter_overrides"}
    ),
    "notification": frozenset({"delivery_id", "notification_id", "channel"}),
    "notification_fanout": frozenset({"broadcast_id"}),
    "optimization": frozenset({"optimization_run_id", "strategy_version_id"}),
    "paper_execution": frozenset(
        {
            "automation_cycle_id",
            "automation_deployment_id",
            "strategy_version_id",
            "strategy_policy_version",
            "environment",
            "mode",
            "schedule",
            "tick_window",
            "trigger",
            "caps",
            "pilot_capital_limit_usd",
            "pilot_strategy_allocation_pct",
            "pilot_drawdown_pct",
        }
    ),
    "plan_outcomes": frozenset({"session_date"}),
    "pre_open_check": frozenset({"session_date"}),
    "reconciliation": frozenset({"paper_order_id", "client_order_id"}),
    "strategy_validation": frozenset({
        "kind", "run_id", "ticker", "timeframe", "strategy_type", "minimum_rr",
        "risk_per_trade_pct", "max_spread_pct", "minimum_liquidity",
        "require_human_approval", "retryable_verifier_fields",
        "minimum_dollar_volume", "account_inputs", "demo",
        "avoid_earnings_window",
        "scan_run_id",
    }),
}
JOB_PAYLOAD_REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    "account_sync": frozenset({"provider"}),
    "ai_generation": frozenset({"prompt"}),
    "backtest": frozenset({"strategy_version_id"}),
    "connector_sandbox": frozenset({"connector", "operation"}),
    "contact_import": frozenset({"import_id"}),
    "data_ingestion": frozenset(),
    "holdings_review": frozenset(),
    "market_scan": frozenset({"session_date", "universe_id"}),
    "notification": frozenset({"delivery_id", "notification_id", "channel"}),
    "notification_fanout": frozenset({"broadcast_id"}),
    "optimization": frozenset({"optimization_run_id"}),
    "paper_execution": frozenset({"automation_deployment_id", "strategy_version_id"}),
    "plan_outcomes": frozenset(),
    "pre_open_check": frozenset({"session_date"}),
    "reconciliation": frozenset({"paper_order_id"}),
    "strategy_validation": frozenset({"kind"}),
}

JOB_PAYLOAD_STRING_FIELDS = frozenset(
    {
        "connected_financial_account_id",
        "provider",
        "provider_environment",
        "prompt",
        "model",
        "strategy_version_id",
        "automation_cycle_id",
        "symbol",
        "universe_id",
        "session_date",
        "start_date",
        "end_date",
        "timeframe",
        "connector",
        "operation",
        "import_id",
        "delivery_id",
        "notification_id",
        "channel",
        "broadcast_id",
        "optimization_run_id",
        "automation_deployment_id",
        "environment",
        "mode",
        "schedule",
        "tick_window",
        "trigger",
        "paper_order_id",
        "client_order_id",
        "scan_run_id",
    }
)
JOB_PAYLOAD_STRING_LIST_FIELDS = frozenset({"symbols", "retryable_verifier_fields"})
DATA_INGESTION_SELECTOR_FIELDS = ("symbol", "symbols", "universe_id")
JOB_PAYLOAD_NUMBER_FIELDS = frozenset(
    {
        "pilot_capital_limit_usd",
        "pilot_strategy_allocation_pct",
        "pilot_drawdown_pct",
    }
)


class WorkerJobPayloadError(ValueError):
    """A job envelope cannot be safely dispatched."""

    error_code = "JOB_MALFORMED"
    failure_category = "malformed"
    retryable = False

    def __init__(self, message: str) -> None:
        self.public_message = message
        super().__init__(message)


class UnknownWorkerJobError(WorkerJobPayloadError):
    """The envelope names a job type outside the worker contract."""

    error_code = "JOB_UNKNOWN"
    failure_category = "unknown"


class JobNotImplementedError(RuntimeError):
    """The worker contract names a job without an implemented handler."""

    error_code = "JOB_NOT_IMPLEMENTED"
    failure_category = "unsupported"
    retryable = False

    def __init__(self, job_name: str, *, detail: str | None = None) -> None:
        message = detail or f"No handler is implemented for {job_name}"
        self.job_name = job_name
        self.public_message = f"{self.error_code}: {message}"
        super().__init__(self.public_message)


class JobDisabledError(RuntimeError):
    """The worker knows a job but its required execution capability is disabled."""

    error_code = "JOB_DISABLED"
    failure_category = "disabled"
    retryable = False

    def __init__(self, job_name: str, *, detail: str | None = None) -> None:
        message = detail or f"Execution for {job_name} is disabled"
        self.job_name = job_name
        self.public_message = f"{self.error_code}: {message}"
        super().__init__(self.public_message)


class WorkerAccountContextError(ValueError):
    """A worker job carries an unsafe or conflicting tenant identity."""


def worker_job_failure_details(
    error: Exception,
    *,
    retry_scheduled: bool,
) -> dict[str, Any]:
    """Return stable, UI-safe failure metadata for job stores and dead letters."""

    if isinstance(error, StakesError):
        payload = error.job_details(retry_scheduled=retry_scheduled)
        return {
            **payload,
            "error_code": error.error_code,
            "failure_category": error.failure_category,
            "error_category": error.failure_category,
            "error": error.public_message,
        }

    payload = legacy_error_payload(
        error,
        retry_scheduled=retry_scheduled,
    )
    error_code = payload["code"]
    legacy_category = str(
        getattr(
            error,
            "failure_category",
            "retryable" if retry_scheduled else "terminal",
        )
    )
    details: dict[str, Any] = {
        "error_code": error_code,
        "failure_category": legacy_category,
        "error_category": payload["category"],
        "category": payload["category"],
        "error_type": payload["details"]["error_type"],
        "error": payload["message"],
        "message": payload["message"],
        "details": payload["details"],
        "retry_scheduled": retry_scheduled,
    }
    if "execution_policy" in payload["details"]:
        details["execution_policy"] = payload["details"]["execution_policy"]
    return details


@dataclass(frozen=True)
class JobContext:
    job_name: JobName
    platform_account_id: str
    requested_by_user_id: str
    trace_id: str
    environment: str = "worker"
    connected_financial_account_id: str | None = None
    correlation_id: str | None = None

    def queue_name(self) -> str:
        return f"stakes:{self.job_name}"

    def account_context(self, job_id: str) -> "WorkerAccountContext":
        return WorkerAccountContext(
            job_id=job_id,
            platform_account_id=self.platform_account_id,
            requested_by_user_id=self.requested_by_user_id,
            environment=self.environment,
            connected_financial_account_id=self.connected_financial_account_id,
            correlation_id=self.correlation_id or self.trace_id,
        )


@dataclass(frozen=True)
class WorkerAccountContext:
    """Validated account scope carried by a worker envelope."""

    job_id: str
    platform_account_id: str
    requested_by_user_id: str
    environment: str
    connected_financial_account_id: str | None
    correlation_id: str

    def require_platform_account(self, platform_account_id: str) -> None:
        if platform_account_id != self.platform_account_id:
            raise WorkerAccountContextError(
                "Worker account context does not match the requested account"
            )

    def require_connected_financial_account(
        self,
        connected_financial_account_id: str,
    ) -> None:
        if self.connected_financial_account_id != connected_financial_account_id:
            raise WorkerAccountContextError(
                "Worker connected account context does not match the requested account"
            )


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
    schema_version: int = WORKER_JOB_SCHEMA_VERSION
    correlation_id: str | None = None
    environment: str = "worker"
    connected_financial_account_id: str | None = None

    @property
    def idempotency_key(self) -> str:
        return self.request_key or self.job_id

    @property
    def effective_correlation_id(self) -> str:
        return self.correlation_id or self.trace_id

    @property
    def account_context(self) -> WorkerAccountContext:
        return WorkerAccountContext(
            job_id=self.job_id,
            platform_account_id=self.platform_account_id,
            requested_by_user_id=self.requested_by_user_id,
            environment=self.environment,
            connected_financial_account_id=self.connected_financial_account_id,
            correlation_id=self.effective_correlation_id,
        )


def queue_classes_for_profile(
    profile: WorkerProfile | str,
) -> tuple[WorkerQueueClass, ...]:
    resolved_profile = WorkerProfile(profile)
    if resolved_profile == WorkerProfile.ALL:
        return WORKER_QUEUE_CLASSES
    if resolved_profile == WorkerProfile.LIGHTWEIGHT:
        return (
            WorkerQueueClass.EXECUTION,
            WorkerQueueClass.SYNCHRONIZATION,
            WorkerQueueClass.NOTIFICATIONS,
            WorkerQueueClass.COMPUTE,
        )
    if resolved_profile == WorkerProfile.LEAN_COMPUTE:
        return (WorkerQueueClass.COMPUTE,)
    return (WorkerQueueClass(resolved_profile.value),)


def job_queue_class(job_name: JobName | str) -> WorkerQueueClass:
    try:
        return JOB_QUEUE_CLASSES[cast(JobName, job_name)]
    except KeyError as error:
        raise ValueError(f"Unsupported worker job name: {job_name}") from error


def queue_class_for_queue_name(queue_name: str) -> WorkerQueueClass | None:
    job_name = queue_name.removeprefix(f"{STREAM_QUEUE_PREFIX}:")
    job_name = job_name.removeprefix("stakes:")
    return JOB_QUEUE_CLASSES.get(cast(JobName, job_name))


def _job_names_for_profile(profile: WorkerProfile) -> frozenset[str]:
    if profile == WorkerProfile.LEAN_COMPUTE:
        return LEAN_COMPUTE_JOB_NAMES
    if profile == WorkerProfile.LIGHTWEIGHT:
        return SUPPORTED_JOB_NAMES - LEAN_COMPUTE_JOB_NAMES
    return SUPPORTED_JOB_NAMES


def supported_queue_names(
    prefix: str = "stakes",
    *,
    profile: WorkerProfile | str = WorkerProfile.ALL,
    queue_class: WorkerQueueClass | str | None = None,
) -> list[str]:
    resolved_profile = WorkerProfile(profile)
    if queue_class is None:
        allowed_classes = set(queue_classes_for_profile(resolved_profile))
    else:
        allowed_classes = {WorkerQueueClass(queue_class)}
    allowed_job_names = _job_names_for_profile(resolved_profile)
    return [
        stream_queue_name(f"{prefix}:{job_name}")
        for job_name in sorted(allowed_job_names)
        if JOB_QUEUE_CLASSES[cast(JobName, job_name)] in allowed_classes
    ]


def legacy_queue_names(
    prefix: str = "stakes",
    *,
    profile: WorkerProfile | str = WorkerProfile.ALL,
    queue_class: WorkerQueueClass | str | None = None,
) -> list[str]:
    """Return pre-stream list keys that must be drained during cutover."""

    resolved_profile = WorkerProfile(profile)
    if queue_class is None:
        allowed_classes = set(queue_classes_for_profile(resolved_profile))
    else:
        allowed_classes = {WorkerQueueClass(queue_class)}
    allowed_job_names = _job_names_for_profile(resolved_profile)
    return [
        f"{prefix}:{job_name}"
        for job_name in sorted(allowed_job_names)
        if JOB_QUEUE_CLASSES[cast(JobName, job_name)] in allowed_classes
    ]


def stream_queue_name(queue_name: str) -> str:
    if queue_name.startswith(f"{STREAM_QUEUE_PREFIX}:"):
        return queue_name
    if queue_name.startswith("stakes:"):
        return f"{STREAM_QUEUE_PREFIX}:{queue_name.removeprefix('stakes:')}"
    return queue_name


def parse_worker_job(raw_payload: bytes | str) -> WorkerJobEnvelope:
    data = parse_worker_job_payload(raw_payload)
    context = _mapping_field(data, "context")
    payload = _mapping_field(data, "payload")
    job_name = data.get("job_name") or data.get("type")

    if not isinstance(job_name, str) or not job_name:
        raise WorkerJobPayloadError(
            "Worker job payload is missing job_name"
        )
    if job_name not in SUPPORTED_JOB_NAMES:
        raise UnknownWorkerJobError(
            "Worker job payload names an unsupported job type"
        )

    queue_name = data.get("queue_name")
    if queue_name is not None and not isinstance(queue_name, str):
        raise WorkerJobPayloadError(
            "Worker job payload queue_name must be a string"
        )
    request_key = data.get("request_key")
    if request_key is not None and not isinstance(request_key, str):
        raise WorkerJobPayloadError(
            "Worker job payload request_key must be a string"
        )

    platform_account_id = _validated_context_str(
        data,
        context,
        "platform_account_id",
    )
    requested_by_user_id = _validated_context_str(
        data,
        context,
        "requested_by_user_id",
    )
    trace_id = _validated_context_str(data, context, "trace_id")
    correlation_id = _validated_optional_context_str(
        data,
        context,
        "correlation_id",
    )
    environment = (
        _validated_optional_context_str(data, context, "environment") or "worker"
    )
    connected_financial_account_id = _validated_optional_context_str(
        data,
        context,
        "connected_financial_account_id",
    )
    _validate_payload_context(
        payload,
        platform_account_id=platform_account_id,
        requested_by_user_id=requested_by_user_id,
        trace_id=trace_id,
        correlation_id=correlation_id,
        environment=environment,
        connected_financial_account_id=connected_financial_account_id,
    )
    _validate_typed_job_payload(job_name, payload)

    return WorkerJobEnvelope(
        job_id=_required_str(data, "job_id", fallback_key="id"),
        job_name=job_name,
        queue_name=queue_name or f"stakes:{job_name}",
        platform_account_id=platform_account_id,
        requested_by_user_id=requested_by_user_id,
        trace_id=trace_id,
        request_key=_optional_str(request_key),
        payload=payload,
        attempts=_attempts(data),
        schema_version=_schema_version(data),
        correlation_id=_optional_str(correlation_id),
        environment=environment,
        connected_financial_account_id=connected_financial_account_id,
    )


def build_worker_job_envelope_for_failure(
    raw_payload: bytes | str,
    queue_name: str,
) -> WorkerJobEnvelope | None:
    """Extract only safe correlation fields for terminal failure persistence."""

    try:
        data = parse_worker_job_payload(raw_payload)
    except WorkerJobPayloadError:
        return None

    context = data.get("context") if isinstance(data.get("context"), dict) else {}
    job_name = data.get("job_name") or data.get("type")
    job_id = data.get("job_id") or data.get("id")
    try:
        platform_account_id = _validated_context_str(
            data,
            context,
            "platform_account_id",
        )
        requested_by_user_id = _validated_context_str(
            data,
            context,
            "requested_by_user_id",
        )
        trace_id = _validated_context_str(data, context, "trace_id")
        correlation_id = _validated_optional_context_str(
            data,
            context,
            "correlation_id",
        )
        environment = (
            _validated_optional_context_str(data, context, "environment")
            or "worker"
        )
        connected_financial_account_id = _validated_optional_context_str(
            data,
            context,
            "connected_financial_account_id",
        )
    except WorkerJobPayloadError:
        return None
    if not all(
        isinstance(value, str) and value
        for value in (
            job_name,
            job_id,
            platform_account_id,
            requested_by_user_id,
            trace_id,
        )
    ):
        return None

    declared_queue_name = data.get("queue_name")
    payload = data.get("payload")
    payload = payload if isinstance(payload, dict) else {}
    try:
        _validate_payload_context(
            payload,
            platform_account_id=platform_account_id,
            requested_by_user_id=requested_by_user_id,
            trace_id=trace_id,
            correlation_id=correlation_id,
            environment=environment,
            connected_financial_account_id=connected_financial_account_id,
        )
    except WorkerJobPayloadError:
        return None
    attempts = data.get("attempts", 0)
    return WorkerJobEnvelope(
        job_id=job_id,
        job_name=cast(JobName, job_name),
        queue_name=(
            declared_queue_name
            if isinstance(declared_queue_name, str) and declared_queue_name
            else queue_name
        ),
        platform_account_id=platform_account_id,
        requested_by_user_id=requested_by_user_id,
        trace_id=trace_id,
        request_key=(
            data.get("request_key")
            if isinstance(data.get("request_key"), str)
            and data.get("request_key")
            else None
        ),
        payload=payload,
        attempts=(
            attempts
            if isinstance(attempts, int)
            and not isinstance(attempts, bool)
            and attempts >= 0
            else 0
        ),
        schema_version=_safe_schema_version(data),
        correlation_id=_optional_str(correlation_id),
        environment=environment,
        connected_financial_account_id=connected_financial_account_id,
    )


def parse_worker_job_payload(raw_payload: bytes | str) -> dict[str, Any]:
    if isinstance(raw_payload, bytes):
        try:
            raw_payload = raw_payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise WorkerJobPayloadError(
                "Worker job payload must be valid UTF-8"
            ) from error

    try:
        data = json.loads(raw_payload)
    except (json.JSONDecodeError, TypeError) as error:
        raise WorkerJobPayloadError(
            "Worker job payload must be valid JSON"
        ) from error

    if not isinstance(data, dict):
        raise WorkerJobPayloadError(
            "Worker job payload must be a JSON object"
        )
    unknown_fields = sorted(set(data) - WORKER_ENVELOPE_FIELDS)
    if unknown_fields:
        raise WorkerJobPayloadError(
            "Worker job payload contains unknown envelope fields: "
            + ", ".join(unknown_fields)
        )
    _validate_aliases(data)
    context = data.get("context")
    if isinstance(context, dict):
        unknown_context_fields = sorted(set(context) - WORKER_CONTEXT_FIELDS)
        if unknown_context_fields:
            raise WorkerJobPayloadError(
                "Worker job payload context contains unknown fields: "
                + ", ".join(unknown_context_fields)
            )
    return data


def _validate_aliases(data: dict[str, Any]) -> None:
    for canonical, alias in (("job_id", "id"), ("job_name", "type")):
        if canonical in data and alias in data and data[canonical] != data[alias]:
            raise WorkerJobPayloadError(
                f"Worker job payload {canonical} conflicts with {alias}"
            )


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
        raise WorkerJobPayloadError(f"Worker job payload is missing {key}")
    return value


def _validated_context_str(
    data: dict[str, Any],
    context: dict[str, Any],
    key: str,
) -> str:
    value = _validated_optional_context_str(data, context, key)
    if not isinstance(value, str) or not value:
        raise WorkerJobPayloadError(f"Worker job payload is missing {key}")
    return value


def _validated_optional_context_str(
    data: dict[str, Any],
    context: dict[str, Any],
    key: str,
) -> str | None:
    top_level = data.get(key)
    nested = context.get(key)
    for value in (top_level, nested):
        if value is not None and (not isinstance(value, str) or not value):
            raise WorkerJobPayloadError(
                f"Worker job payload {key} must be a non-empty string"
            )
    if top_level is not None and nested is not None and top_level != nested:
        raise WorkerJobPayloadError(
            f"Worker job payload {key} conflicts between envelope and context"
        )
    return top_level if top_level is not None else nested


def _validate_payload_context(
    payload: dict[str, Any],
    *,
    platform_account_id: str,
    requested_by_user_id: str,
    trace_id: str,
    correlation_id: str | None,
    environment: str,
    connected_financial_account_id: str | None,
) -> None:
    expected_values = {
        "account_id": platform_account_id,
        "platform_account_id": platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": correlation_id,
        "environment": environment,
        "connected_financial_account_id": connected_financial_account_id,
    }
    for key, expected in expected_values.items():
        if key not in payload:
            continue
        value = payload[key]
        if value is None and expected is None:
            continue
        if not isinstance(value, str) or not value:
            raise WorkerJobPayloadError(
                f"Worker job payload {key} must match envelope context"
            )
        if value != expected:
            raise WorkerJobPayloadError(
                f"Worker job payload {key} conflicts with envelope context"
            )


def _validate_typed_job_payload(job_name: str, payload: dict[str, Any]) -> None:
    """Validate typed payloads before a consumer acquires an execution lock."""

    unknown_fields = sorted(set(payload) - JOB_PAYLOAD_FIELDS[job_name])
    if unknown_fields:
        if job_name == "strategy_validation":
            from app.trade_calls import VerifiedTradeCallPayloadError

            raise VerifiedTradeCallPayloadError(
                "Verified trade call payload contains unknown fields: "
                + ", ".join(unknown_fields)
            )
        raise WorkerJobPayloadError(
            f"Worker job payload contains unknown {job_name} fields: "
            + ", ".join(unknown_fields)
        )
    required_fields = JOB_PAYLOAD_REQUIRED_FIELDS[job_name]
    missing_fields = sorted(required_fields - set(payload))
    if missing_fields:
        raise WorkerJobPayloadError(
            f"Worker job payload is missing required {job_name} fields: "
            + ", ".join(missing_fields)
        )
    invalid_required_fields = sorted(
        field
        for field in required_fields
        if not isinstance(payload[field], str) or not payload[field]
    )
    if invalid_required_fields:
        raise WorkerJobPayloadError(
            f"Worker job payload has invalid required {job_name} fields: "
            + ", ".join(invalid_required_fields)
        )
    invalid_string_fields = sorted(
        field
        for field in JOB_PAYLOAD_STRING_FIELDS.intersection(payload)
        if not isinstance(payload[field], str) or not payload[field]
    )
    if invalid_string_fields:
        raise WorkerJobPayloadError(
            f"Worker job payload has invalid {job_name} string fields: "
            + ", ".join(invalid_string_fields)
        )
    invalid_string_list_fields = sorted(
        field
        for field in JOB_PAYLOAD_STRING_LIST_FIELDS.intersection(payload)
        if (
            not isinstance(payload[field], list)
            or any(not isinstance(item, str) or not item for item in payload[field])
        )
    )
    if invalid_string_list_fields:
        raise WorkerJobPayloadError(
            f"Worker job payload has invalid {job_name} string-list fields: "
            + ", ".join(invalid_string_list_fields)
        )
    invalid_number_fields = sorted(
        field
        for field in JOB_PAYLOAD_NUMBER_FIELDS.intersection(payload)
        if (
            isinstance(payload[field], bool)
            or not isinstance(payload[field], int | float)
            or not math.isfinite(payload[field])
            or payload[field] < 0
            or (
                field.endswith("_pct")
                and payload[field] > 100
            )
        )
    )
    if invalid_number_fields:
        raise WorkerJobPayloadError(
            f"Worker job payload has invalid {job_name} numeric fields: "
            + ", ".join(invalid_number_fields)
        )
    if "strategy_policy_version" in payload and (
        isinstance(payload["strategy_policy_version"], bool)
        or not isinstance(payload["strategy_policy_version"], int)
        or payload["strategy_policy_version"] < 1
    ):
        raise WorkerJobPayloadError(
            f"Worker job payload has invalid {job_name} strategy_policy_version"
        )
    if "caps" in payload:
        caps = payload["caps"]
        required_caps = {
            "max_notional_per_order",
            "max_daily_notional",
            "max_daily_orders",
        }
        if not isinstance(caps, dict) or set(caps) != required_caps:
            raise WorkerJobPayloadError(
                f"Worker job payload has invalid {job_name} caps"
            )
        if any(
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
            or value <= 0
            for value in caps.values()
        ) or (
            isinstance(caps["max_daily_orders"], bool)
            or not isinstance(caps["max_daily_orders"], int)
        ):
            raise WorkerJobPayloadError(
                f"Worker job payload has invalid {job_name} cap values"
            )
    if job_name == "data_ingestion":
        selectors = [
            field for field in DATA_INGESTION_SELECTOR_FIELDS if field in payload
        ]
        if len(selectors) != 1:
            raise WorkerJobPayloadError(
                "Worker job payload must name exactly one of data_ingestion "
                + ", ".join(DATA_INGESTION_SELECTOR_FIELDS)
            )
    if job_name == "market_scan":
        from app.market_scan import validate_market_scan_payload

        validate_market_scan_payload(payload)
    if job_name != "strategy_validation":
        return
    if payload.get("kind") != "verified_trade_call":
        raise WorkerJobPayloadError(
            "Worker job payload has an unsupported strategy validation kind"
        )
    from app.trade_calls import validate_verified_trade_call_payload

    validate_verified_trade_call_payload(payload)


def _mapping_field(data: dict[str, Any], key: str) -> dict[str, Any]:
    if key not in data:
        return {}
    value = data[key]
    if not isinstance(value, dict):
        raise WorkerJobPayloadError(
            f"Worker job payload {key} must be a JSON object"
        )
    return value


def _attempts(data: dict[str, Any]) -> int:
    if "attempts" not in data:
        return 0
    value = data["attempts"]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise WorkerJobPayloadError(
            "Worker job payload attempts must be a non-negative integer"
        )
    return value


def _schema_version(data: dict[str, Any]) -> int:
    value = data.get("schema_version", WORKER_JOB_SCHEMA_VERSION)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise WorkerJobPayloadError(
            "Worker job payload schema_version must be a positive integer"
        )
    return value


def _safe_schema_version(data: dict[str, Any]) -> int:
    try:
        return _schema_version(data)
    except WorkerJobPayloadError:
        return WORKER_JOB_SCHEMA_VERSION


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
