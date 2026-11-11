"""``ai_generation`` jobs: AI explanations for persisted trade calls.

The handler reads a persisted verified trade call, sends the verified payload
to the configured provider, validates the output, and writes the accepted
explanation onto the payload's thesis fields and explanation role record. Every
terminal outcome is stored as an AI artifact linked to the ``decision_runs``
row. The handler never changes a level, label, or call, and never touches
orders.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from stakes_market_signals.explanation import (
    CAVEAT_LINE_DROPPED,
    DILIGENCE_NOT_CONFIGURED,
    DILIGENCE_PROMPT_KIND,
    EXPLANATION_PROMPT_KIND,
    ExplanationValidation,
    ValidationResult,
    accepted_record,
    apply_explanation,
    caveat_collisions,
    diligence_gate,
    explanation_input,
    explanation_input_hash,
    explanation_job,
    explanation_skip_reason,
    not_configured_record,
    provider_unavailable_record,
    rejected_record,
    sha256_hex,
    validate_explanation_output,
)
from stakes_runtime.config import AiRuntimeSettings
from stakes_runtime.database import PostgresConnectionPool

from app.ai_provider import AiCompletionRequest, AiProvider, AiProviderError
from app.jobs import JobNotImplementedError, WorkerJobEnvelope, stream_queue_name
from app.market_data_ingestion import PUBLISH_ONCE_SCRIPT
from app.prompts import explanation_system_prompt, explanation_user_prompt

AI_ARTIFACT_KINDS = frozenset({EXPLANATION_PROMPT_KIND, DILIGENCE_PROMPT_KIND})
EXPLANATION_MARKER_TTL_SECONDS = 7 * 24 * 60 * 60
_RUN_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

logger = logging.getLogger(__name__)


class AiGenerationPayloadError(ValueError):
    """Non-retryable ``ai_generation`` request failure."""

    failure_category = "malformed"
    retryable = False

    def __init__(self, code: str) -> None:
        self.error_code = code
        self.public_message = code
        super().__init__(code)


class RetryableAiProviderError(RuntimeError):
    """A transient provider failure the consumer retries with backoff."""

    failure_category = "retryable"
    retryable = True

    def __init__(self, code: str) -> None:
        self.error_code = code
        super().__init__(f"AI provider call failed: {code}")


class AiArtifactStore(Protocol):
    def load_trade_call(
        self, platform_account_id: str, run_id: str
    ) -> dict[str, Any] | None: ...

    def record(
        self,
        artifact: dict[str, Any],
        update: Callable[[dict[str, Any]], dict[str, Any]] | None,
    ) -> ValidationResult: ...


class MemoryAiArtifactStore:
    """In-memory decision runs and artifacts with the Postgres store's rules."""

    def __init__(self, runs: dict[str, dict[str, Any]] | None = None) -> None:
        self.runs: dict[str, dict[str, Any]] = runs if runs is not None else {}
        self.artifacts: dict[str, dict[str, Any]] = {}

    def load_trade_call(
        self, platform_account_id: str, run_id: str
    ) -> dict[str, Any] | None:
        row = self.runs.get(run_id)
        if row is None or row["platform_account_id"] != platform_account_id:
            return None
        decision = row["decision_payload"]
        if decision.get("kind") != "verified_trade_call":
            return None
        return json.loads(json.dumps(decision["trade_call"]))

    def record(
        self,
        artifact: dict[str, Any],
        update: Callable[[dict[str, Any]], dict[str, Any]] | None,
    ) -> ValidationResult:
        if artifact["id"] in self.artifacts:
            return self.artifacts[artifact["id"]]["validation_result"]
        current = self.load_trade_call(
            artifact["platform_account_id"], artifact["decision_run_id"]
        )
        if current is None:
            return "superseded"
        artifact = _superseded(artifact, current)
        if update is not None and artifact["validation_result"] != "superseded":
            row = self.runs[artifact["decision_run_id"]]
            row["decision_payload"] = {
                **row["decision_payload"],
                "trade_call": update(current),
            }
        self.artifacts[artifact["id"]] = artifact
        return artifact["validation_result"]


class PostgresAiArtifactStore:
    """Write the artifact and the explained payload in one transaction."""

    def __init__(
        self,
        database_url: str,
        *,
        pool: PostgresConnectionPool | None = None,
    ) -> None:
        self.database_url = database_url
        self.pool = pool

    def load_trade_call(
        self, platform_account_id: str, run_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(_SELECT_TRADE_CALL_SQL, (platform_account_id, run_id))
                row = cursor.fetchone()
        return row["trade_call"] if row is not None else None

    def record(
        self,
        artifact: dict[str, Any],
        update: Callable[[dict[str, Any]], dict[str, Any]] | None,
    ) -> ValidationResult:
        with self._connect() as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    _SELECT_TRADE_CALL_SQL + " for update",
                    (artifact["platform_account_id"], artifact["decision_run_id"]),
                )
                row = cursor.fetchone()
                if row is None:
                    return "superseded"
                current = row["trade_call"]
                artifact = _superseded(artifact, current)
                cursor.execute(
                    """
                    insert into ai_artifacts (
                      id, platform_account_id, decision_run_id, kind, job_id,
                      request_key, requested_by_user_id, provider, model,
                      prompt_hash, prompt_source_sha, input_hash, output,
                      output_hash, validation_result, rejection_reason,
                      reason_codes, provider_request_id, attempts, started_at,
                      completed_at, duration_ms
                    )
                    values (
                      %(id)s, %(platform_account_id)s, %(decision_run_id)s,
                      %(kind)s, %(job_id)s, %(request_key)s,
                      %(requested_by_user_id)s, %(provider)s, %(model)s,
                      %(prompt_hash)s, %(prompt_source_sha)s, %(input_hash)s,
                      %(output)s, %(output_hash)s, %(validation_result)s,
                      %(rejection_reason)s, %(reason_codes)s,
                      %(provider_request_id)s, %(attempts)s, %(started_at)s,
                      %(completed_at)s, %(duration_ms)s
                    )
                    on conflict (id) do nothing
                    returning id
                    """,
                    {
                        **artifact,
                        "output": (
                            Jsonb(artifact["output"])
                            if artifact["output"] is not None
                            else None
                        ),
                        "reason_codes": Jsonb(artifact["reason_codes"]),
                        "started_at": _parse(artifact["started_at"]),
                        "completed_at": _parse(artifact["completed_at"]),
                    },
                )
                if cursor.fetchone() is None:
                    cursor.execute(
                        "select validation_result from ai_artifacts where id = %s",
                        (artifact["id"],),
                    )
                    existing = cursor.fetchone()
                    return existing["validation_result"] if existing else "skipped"
                if update is not None and artifact["validation_result"] != "superseded":
                    cursor.execute(
                        """
                        update decision_runs
                        set decision_payload = jsonb_set(
                          decision_payload, '{trade_call}', %s
                        )
                        where platform_account_id = %s and id = %s
                        """,
                        (
                            Jsonb(update(current)),
                            artifact["platform_account_id"],
                            artifact["decision_run_id"],
                        ),
                    )
        return artifact["validation_result"]

    def _connect(self):
        if self.pool is not None:
            return self.pool.connection()
        return psycopg.connect(self.database_url, connect_timeout=2)


_SELECT_TRADE_CALL_SQL = """
    select decision_payload->'trade_call' as trade_call
    from decision_runs
    where platform_account_id = %s
      and id = %s
      and decision_payload->>'kind' = 'verified_trade_call'
"""


@dataclass(frozen=True)
class _Attempt:
    envelope: WorkerJobEnvelope
    run_id: str
    started_at: datetime


class AiGenerationHandler:
    """Explain a persisted trade call; diligence stays gated on a filings source."""

    def __init__(
        self,
        *,
        store: AiArtifactStore,
        settings: AiRuntimeSettings,
        provider: AiProvider | None,
        max_attempts: int,
        filings_source: object | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.settings = settings
        self.provider = provider
        self.max_attempts = max_attempts
        self.filings_source = filings_source
        self.now = now or (lambda: datetime.now(UTC))

    def __call__(self, envelope: WorkerJobEnvelope) -> dict[str, Any]:
        if envelope.job_name != "ai_generation":
            raise AiGenerationPayloadError("AI_GENERATION_JOB_REQUIRED")
        prompt = envelope.payload.get("prompt")
        run_id = _run_id(envelope.payload.get("input"))
        if prompt == DILIGENCE_PROMPT_KIND:
            return self._diligence(run_id)
        if prompt != EXPLANATION_PROMPT_KIND:
            raise AiGenerationPayloadError("AI_GENERATION_PROMPT_UNSUPPORTED")
        return self._explain(_Attempt(envelope, run_id, self.now()))

    def _diligence(self, run_id: str) -> dict[str, Any]:
        """Diligence needs a filings or fundamentals adapter; none exists yet."""

        if diligence_gate(self.filings_source) == "NOT_CONFIGURED":
            return {
                "kind": DILIGENCE_PROMPT_KIND,
                "run_id": run_id,
                "status": "not_configured",
                "reason_code": DILIGENCE_NOT_CONFIGURED,
            }
        raise JobNotImplementedError(
            "ai_generation",
            detail="Finalist diligence generation is not implemented",
        )

    def _explain(self, attempt: _Attempt) -> dict[str, Any]:
        envelope = attempt.envelope
        payload = self.store.load_trade_call(
            envelope.platform_account_id, attempt.run_id
        )
        if payload is None:
            raise AiGenerationPayloadError("AI_EXPLANATION_RUN_NOT_FOUND")
        prompt = explanation_system_prompt()
        verified = explanation_input(payload)
        input_hash = explanation_input_hash(payload)
        base = {
            "attempt": attempt,
            "prompt_hash": prompt.prompt_hash,
            "prompt_source_sha": prompt.source_sha,
            "input_hash": input_hash,
        }

        skip = explanation_skip_reason(payload)
        if skip is not None:
            return self._finish(**base, result="skipped", reason=skip)
        if self.provider is None or not self.settings.provider_configured:
            if not self.settings.explanations_enabled:
                reason = "AI_EXPLANATIONS_DISABLED"
            elif not self.settings.openai_api_key:
                reason = "AI_PROVIDER_KEY_MISSING"
            elif not self.settings.model:
                reason = "AI_MODEL_NOT_CONFIGURED"
            else:
                reason = "AI_PROVIDER_NOT_CONFIGURED"
            record = not_configured_record(payload, reason_code=reason)
            return self._finish(
                **base,
                result="not_configured",
                reason=reason,
                update=lambda current: apply_explanation(current, record),
            )

        model = self.settings.model
        try:
            completion = self.provider.complete(
                AiCompletionRequest(
                    model=model,
                    system_prompt=prompt.text,
                    user_prompt=explanation_user_prompt(verified),
                    timeout_seconds=self.settings.request_timeout_seconds,
                )
            )
        except AiProviderError as error:
            return self._provider_failed(base, error.code, error.retryable, model)
        except Exception as error:
            logger.warning(
                "ai provider call failed run_id=%s error_type=%s",
                attempt.run_id,
                error.__class__.__name__,
            )
            return self._provider_failed(base, "AI_PROVIDER_ERROR", True, model)

        completed_at = self.now()
        validation = validate_explanation_output(completion.text, verified)
        output_hash = sha256_hex(completion.text)
        provider_fields = {
            "provider": self.provider.name,
            "model": completion.model,
            "provider_request_id": completion.request_id,
            "output": validation.parsed,
            "output_hash": output_hash,
            "completed_at": completed_at,
        }
        if validation.accepted:
            assert validation.output is not None
            record = accepted_record(
                payload,
                validation.output,
                model=completion.model,
                completed_at=_iso(completed_at),
                prompt_source_sha=prompt.source_sha,
            )
            output = validation.output
            return self._finish(
                **base,
                **provider_fields,
                result="accepted",
                reason=CAVEAT_LINE_DROPPED if caveat_collisions(output) else None,
                update=lambda current: apply_explanation(current, record, output),
            )
        record = rejected_record(
            payload,
            model=completion.model,
            completed_at=_iso(completed_at),
            reason_code=_rejection_code(validation),
        )
        logger.info(
            "ai explanation rejected run_id=%s reason=%s",
            attempt.run_id,
            validation.reason_code,
        )
        return self._finish(
            **base,
            **provider_fields,
            result="rejected",
            reason=_rejection_code(validation),
            update=lambda current: apply_explanation(current, record),
        )

    def _provider_failed(
        self,
        base: dict[str, Any],
        code: str,
        retryable: bool,
        model: str,
    ) -> dict[str, Any]:
        attempt: _Attempt = base["attempt"]
        final = attempt.envelope.attempts + 1 >= self.max_attempts
        if retryable and not final:
            raise RetryableAiProviderError(code)

        def update(current: dict[str, Any]) -> dict[str, Any]:
            return apply_explanation(
                current, provider_unavailable_record(current, error_code=code)
            )

        return self._finish(
            **base,
            provider=self.provider.name if self.provider else "none",
            model=model,
            result="provider_error",
            reason=code,
            update=update,
        )

    def _finish(
        self,
        *,
        attempt: _Attempt,
        prompt_hash: str,
        prompt_source_sha: str,
        input_hash: str,
        result: ValidationResult,
        reason: str | None,
        update: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        provider: str = "none",
        model: str | None = None,
        provider_request_id: str | None = None,
        output: dict[str, Any] | None = None,
        output_hash: str | None = None,
        completed_at: datetime | None = None,
    ) -> dict[str, Any]:
        envelope = attempt.envelope
        finished = completed_at or self.now()
        artifact = {
            "id": ai_artifact_id(envelope),
            "platform_account_id": envelope.platform_account_id,
            "decision_run_id": attempt.run_id,
            "kind": EXPLANATION_PROMPT_KIND,
            "job_id": envelope.job_id,
            "request_key": envelope.request_key,
            "requested_by_user_id": envelope.requested_by_user_id,
            "provider": provider,
            "model": model,
            "prompt_hash": prompt_hash,
            "prompt_source_sha": prompt_source_sha,
            "input_hash": input_hash,
            "output": output,
            "output_hash": output_hash,
            "validation_result": result,
            "rejection_reason": (
                reason if result in ("rejected", "superseded") else None
            ),
            "reason_codes": [reason] if reason else [],
            "provider_request_id": provider_request_id,
            "attempts": envelope.attempts + 1,
            "started_at": _iso(attempt.started_at),
            "completed_at": _iso(finished),
            "duration_ms": max(
                0, int((finished - attempt.started_at).total_seconds() * 1000)
            ),
        }
        stored = self.store.record(artifact, update)
        if stored == "superseded":
            reason = "AI_EXPLANATION_PAYLOAD_CHANGED"
        elif stored != result:
            reason = "AI_EXPLANATION_ALREADY_RECORDED"
        return {
            "kind": EXPLANATION_PROMPT_KIND,
            "run_id": attempt.run_id,
            "status": stored,
            "reason_code": reason,
            "artifact_id": artifact["id"],
            "model": model,
            "paper_execution": "disabled",
        }


def ai_artifact_id(envelope: WorkerJobEnvelope) -> str:
    key = f"{envelope.platform_account_id}|{envelope.idempotency_key}"
    return f"aia-{hashlib.sha256(key.encode()).hexdigest()[:24]}"


class ExplanationQueueClient(Protocol):
    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> Any: ...


class RedisExplanationEnqueuer:
    """Publish one explanation job per trade call, at most once."""

    def __init__(
        self,
        queue_client: ExplanationQueueClient,
        *,
        stream_maxlen: int = 10_000,
    ) -> None:
        self.queue_client = queue_client
        self.stream_maxlen = stream_maxlen

    def __call__(
        self,
        envelope: WorkerJobEnvelope,
        payload: dict[str, Any],
    ) -> bool:
        job = explanation_job(
            platform_account_id=envelope.platform_account_id,
            requested_by_user_id=envelope.requested_by_user_id,
            run_id=str(payload["run_id"]),
            trace_id=envelope.trace_id,
            correlation_id=envelope.effective_correlation_id,
            environment=envelope.environment,
        )
        published = self.queue_client.eval(
            PUBLISH_ONCE_SCRIPT,
            2,
            stream_queue_name(job["queue_name"]),
            f"stakes:ai-explanation:enqueued:{job['request_key']}",
            str(self.stream_maxlen),
            str(job["job_id"]),
            json.dumps(job, sort_keys=True),
            str(EXPLANATION_MARKER_TTL_SECONDS),
        )
        return int(published or 0) == 1


def _superseded(artifact: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """An explanation applies only to the payload it was validated against."""

    if artifact["validation_result"] == "skipped":
        return artifact
    if explanation_input_hash(current) == artifact["input_hash"]:
        return artifact
    return {
        **artifact,
        "validation_result": "superseded",
        "rejection_reason": "AI_EXPLANATION_PAYLOAD_CHANGED",
        "reason_codes": [
            *artifact["reason_codes"],
            "AI_EXPLANATION_PAYLOAD_CHANGED",
        ],
    }


def _rejection_code(validation: ExplanationValidation) -> str:
    return validation.reason_code or "AI_OUTPUT_REJECTED"


def _run_id(value: object) -> str:
    if not isinstance(value, dict) or set(value) != {"run_id"}:
        raise AiGenerationPayloadError("AI_GENERATION_INPUT_INVALID")
    run_id = value["run_id"]
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise AiGenerationPayloadError("AI_GENERATION_INPUT_INVALID")
    return run_id


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
