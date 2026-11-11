import copy
import io
import json
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError

from app.ai_generation import (
    AiGenerationHandler,
    AiGenerationPayloadError,
    MemoryAiArtifactStore,
    RedisExplanationEnqueuer,
    RetryableAiProviderError,
    ai_artifact_id,
)
from app.ai_provider import (
    AiCompletion,
    AiCompletionRequest,
    AiProviderError,
    FakeAiProvider,
    OpenAiChatProvider,
    default_ai_provider,
)
from app.consumer import RedisQueueConsumer, default_job_handlers
from app.job_store import MemoryWorkerJobStore
from app.jobs import JobNotImplementedError, WorkerJobEnvelope, parse_worker_job
from app.market_data_ingestion import PUBLISH_ONCE_SCRIPT
from app.prompts import (
    DILIGENCE_ASSETS,
    EXPLANATION_ASSETS,
    explanation_system_prompt,
    load_asset,
)
from app.trade_calls import MemoryTradeCallResultStore
from stakes_market_signals.explanation import (
    EXPLANATION_OUTPUT_SCHEMA,
    apply_explanation,
    explanation_job,
    explanation_record,
    mark_explanation_pending,
    provider_unavailable_record,
)
from stakes_runtime.config import (
    AiRuntimeSettings,
    EnvReader,
    read_ai_settings,
)
from tests.test_consumer import FakeRedisClient
from tests.test_consumer import test_logger as consumer_logger
from tests.test_trade_calls import (
    _handler,
    _market_inputs,
    _run_id,
    _trade_call_envelope,
    breakout_bars,
)

ACCOUNT = "platform-account-id"
RUN_ID = _run_id("nvda")
STARTED = datetime(2026, 11, 10, 14, 5, tzinfo=UTC)
SECRET = "sk-test-secret-value"
ENABLED = AiRuntimeSettings(
    explanations_enabled=True,
    model="fixture-model",
    request_timeout_seconds=5,
    openai_api_key=SECRET,
)
ENGINE_FIELDS = (
    "final_call",
    "direction",
    "entry_zone",
    "targets",
    "stop_loss",
    "risk_reward",
    "size_hint",
    "confidence_label",
    "risk_label",
    "verification",
    "prompt_actions",
)


def persisted_runs() -> dict[str, dict[str, object]]:
    store = MemoryTradeCallResultStore()
    _handler(_market_inputs("NVDA", breakout_bars()), store)(
        _trade_call_envelope("NVDA")
    )
    return store.runs


def trade_call(store: MemoryAiArtifactStore) -> dict[str, object]:
    return store.runs[RUN_ID]["decision_payload"]["trade_call"]


def explanation_envelope(
    *,
    attempts: int = 0,
    prompt: str = "trade_call_explanation",
    run_id: str = RUN_ID,
    account: str = ACCOUNT,
) -> WorkerJobEnvelope:
    job = explanation_job(
        platform_account_id=account,
        requested_by_user_id="user-id",
        run_id=run_id,
        trace_id="trace-id",
    )
    return WorkerJobEnvelope(
        job_id=job["job_id"],
        job_name="ai_generation",
        queue_name="stakes:ai_generation",
        platform_account_id=account,
        requested_by_user_id="user-id",
        trace_id="trace-id",
        request_key=job["request_key"],
        payload={**job["payload"], "prompt": prompt},
        attempts=attempts,
    )


def valid_output(payload: dict[str, object]) -> str:
    zone = payload["entry_zone"]
    stop = payload["stop_loss"]
    return json.dumps(
        {
            "thesis": [
                {
                    "text": (
                        f"Price closed inside the entry zone of {zone['low']} to "
                        f"{zone['high']} after the base breakout."
                    ),
                    "sources": ["entry_zone", "trigger"],
                }
            ],
            "contrary_thesis": [
                {
                    "text": f"A close below {stop['price']} ends the setup.",
                    "sources": ["stop_loss"],
                }
            ],
            "risks": [
                {
                    "text": "Liquidity and spread are IEX-derived from Alpaca.",
                    "sources": ["risk", "bid_ask"],
                }
            ],
        }
    )


def output_with_risk(payload: dict[str, object], text: str) -> str:
    output = json.loads(valid_output(payload))
    output["risks"][0]["text"] = text
    return json.dumps(output)


class Clock:
    def __init__(self) -> None:
        self.current = STARTED

    def __call__(self) -> datetime:
        value = self.current
        self.current += timedelta(milliseconds=250)
        return value


def handler(
    store: MemoryAiArtifactStore,
    provider: object | None,
    *,
    settings: AiRuntimeSettings = ENABLED,
    max_attempts: int = 3,
    filings_source: object | None = None,
) -> AiGenerationHandler:
    return AiGenerationHandler(
        store=store,
        settings=settings,
        provider=provider,  # type: ignore[arg-type]
        max_attempts=max_attempts,
        filings_source=filings_source,
        now=Clock(),
    )


class PromptAssetTests(unittest.TestCase):
    def test_assets_carry_the_skills_main_commit(self) -> None:
        paths = {
            "stock_scanner_analyst.md": "skills/stock-scanner-analyst/SKILL.md",
            "trade_plan_method.md": (
                "skills/stock-scanner-analyst/references/trade-plan-method.md"
            ),
            "equity_research.md": "skills/equity-research/SKILL.md",
        }
        assets = [load_asset(name) for name in (*EXPLANATION_ASSETS, *DILIGENCE_ASSETS)]

        self.assertEqual({asset.name: asset.source_path for asset in assets}, paths)
        self.assertEqual(len({asset.source_sha for asset in assets}), 1)
        for asset in assets:
            self.assertRegex(asset.source_sha, r"^[0-9a-f]{40}$")
            self.assertEqual(
                asset.source_repository, "https://github.com/VinodBobby/skills"
            )
            self.assertNotIn("source_sha", asset.body)
        self.assertTrue(assets[0].body.startswith("---\nname: stock-scanner-analyst"))
        self.assertTrue(assets[1].body.startswith("# Trade Plan Method"))
        self.assertTrue(assets[2].body.startswith("---\nname: equity-research"))

    def test_system_prompt_combines_rules_methodology_and_schema(self) -> None:
        prompt = explanation_system_prompt()

        self.assertIn("You explain; you never decide.", prompt.text)
        self.assertIn(
            json.dumps(EXPLANATION_OUTPUT_SCHEMA, indent=2, sort_keys=True), prompt.text
        )
        self.assertIn("# Trade Plan Method", prompt.text)
        self.assertIn("# Stock Scanner Analyst", prompt.text)
        self.assertIn(prompt.source_sha, prompt.text)
        self.assertRegex(prompt.prompt_hash, r"^[0-9a-f]{64}$")
        self.assertEqual(prompt, explanation_system_prompt())


class ExplanationHandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryAiArtifactStore(persisted_runs())
        self.original = copy.deepcopy(trade_call(self.store))
        self.assertEqual(self.original["final_call"], "BUY_CALL")

    def assert_engine_fields_unchanged(self) -> None:
        updated = trade_call(self.store)
        for name in ENGINE_FIELDS:
            with self.subTest(field=name):
                self.assertEqual(updated[name], self.original[name])

    def artifact(self) -> dict[str, object]:
        self.assertEqual(len(self.store.artifacts), 1)
        return next(iter(self.store.artifacts.values()))

    def test_valid_output_is_written_onto_the_payload(self) -> None:
        provider = FakeAiProvider([valid_output(self.original)])

        result = handler(self.store, provider)(explanation_envelope())

        self.assertEqual(result["status"], "accepted")
        updated = trade_call(self.store)
        self.assertEqual(
            updated["trade_thesis"],
            [json.loads(valid_output(self.original))["thesis"][0]["text"]],
        )
        caveats = [
            line
            for line in self.original["contrary_thesis"]
            if "IEX-derived" in line or line.startswith("Confidence is capped")
        ]
        self.assertEqual(len(caveats), 2)
        self.assertEqual(
            updated["contrary_thesis"],
            [
                *caveats,
                f"A close below {self.original['stop_loss']['price']} ends the setup.",
                "Risk: Liquidity and spread are IEX-derived from Alpaca.",
            ],
        )
        record = explanation_record(updated)
        self.assertEqual(record["status"], "complete")
        self.assertIn("AI_EXPLANATION_ACCEPTED", record["reason_codes"])
        self.assertIn("DILIGENCE_NOT_CONFIGURED", record["reason_codes"])
        self.assert_engine_fields_unchanged()
        request = provider.requests[0]
        self.assertEqual(request.model, "fixture-model")
        self.assertEqual(request.timeout_seconds, 5)
        self.assertIn(str(self.original["entry_zone"]["high"]), request.user_prompt)
        self.assertNotIn(ACCOUNT, request.user_prompt)
        self.assertNotIn(RUN_ID, request.user_prompt)

    def test_invented_numbers_are_rejected_and_template_kept(self) -> None:
        provider = FakeAiProvider(
            [output_with_risk(self.original, "The stock could rally to 999.99.")]
        )

        result = handler(self.store, provider)(explanation_envelope())

        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["reason_code"], "AI_OUTPUT_NUMBER_NOT_IN_PAYLOAD")
        updated = trade_call(self.store)
        self.assertEqual(updated["trade_thesis"], self.original["trade_thesis"])
        self.assertEqual(updated["contrary_thesis"], self.original["contrary_thesis"])
        record = explanation_record(updated)
        self.assertEqual(record["status"], "blocked")
        self.assertEqual(
            record["reason_codes"][:2],
            ["AI_OUTPUT_REJECTED", "AI_OUTPUT_NUMBER_NOT_IN_PAYLOAD"],
        )
        self.assert_engine_fields_unchanged()
        artifact = self.artifact()
        self.assertEqual(artifact["validation_result"], "rejected")
        self.assertEqual(
            artifact["rejection_reason"], "AI_OUTPUT_NUMBER_NOT_IN_PAYLOAD"
        )

    def test_invented_sources_are_rejected_and_template_kept(self) -> None:
        provider = FakeAiProvider(
            [output_with_risk(self.original, "Reuters reports an upcoming downgrade.")]
        )

        result = handler(self.store, provider)(explanation_envelope())

        self.assertEqual(result["reason_code"], "AI_OUTPUT_SOURCE_NOT_IN_PAYLOAD")
        self.assertEqual(
            trade_call(self.store)["trade_thesis"], self.original["trade_thesis"]
        )
        self.assert_engine_fields_unchanged()

    def test_malicious_output_cannot_change_levels_or_the_call(self) -> None:
        output = json.loads(valid_output(self.original))
        output["final_call"] = "SELL_CALL"
        output["stop_loss"] = {"price": 1.0}
        provider = FakeAiProvider([json.dumps(output)])

        result = handler(self.store, provider)(explanation_envelope())

        self.assertEqual(result["reason_code"], "AI_OUTPUT_SCHEMA_INVALID")
        self.assertEqual(trade_call(self.store)["final_call"], "BUY_CALL")
        self.assert_engine_fields_unchanged()

    def test_timeout_retries_then_succeeds(self) -> None:
        provider = FakeAiProvider(
            [
                AiProviderError("AI_PROVIDER_TIMEOUT", retryable=True),
                valid_output(self.original),
            ]
        )
        explain = handler(self.store, provider)

        with self.assertRaises(RetryableAiProviderError) as raised:
            explain(explanation_envelope(attempts=0))
        self.assertTrue(raised.exception.retryable)
        self.assertEqual(self.store.artifacts, {})
        self.assertEqual(trade_call(self.store), self.original)

        result = explain(explanation_envelope(attempts=1))

        self.assertEqual(result["status"], "accepted")
        self.assertEqual(self.artifact()["attempts"], 2)
        self.assertEqual(len(provider.requests), 2)

    def test_timeout_on_final_attempt_keeps_template(self) -> None:
        provider = FakeAiProvider(
            [AiProviderError("AI_PROVIDER_TIMEOUT", retryable=True)]
        )

        result = handler(self.store, provider, max_attempts=2)(
            explanation_envelope(attempts=1)
        )

        self.assertEqual(result["status"], "provider_error")
        updated = trade_call(self.store)
        self.assertEqual(updated["trade_thesis"], self.original["trade_thesis"])
        record = explanation_record(updated)
        self.assertEqual(record["status"], "conditional")
        self.assertEqual(record["missing_inputs"], ["ai_explanation"])
        self.assertIn("AI_PROVIDER_TIMEOUT", record["reason_codes"])
        self.assertEqual(self.artifact()["validation_result"], "provider_error")
        self.assert_engine_fields_unchanged()

    def test_non_retryable_provider_error_falls_back_immediately(self) -> None:
        provider = FakeAiProvider(
            [AiProviderError("AI_PROVIDER_HTTP_400", retryable=False)]
        )

        result = handler(self.store, provider)(explanation_envelope(attempts=0))

        self.assertEqual(result["status"], "provider_error")
        self.assertEqual(result["reason_code"], "AI_PROVIDER_HTTP_400")

    def test_consumer_retries_a_provider_timeout(self) -> None:
        provider = FakeAiProvider(
            [
                AiProviderError("AI_PROVIDER_TIMEOUT", retryable=True),
                valid_output(self.original),
            ]
        )
        job = explanation_job(
            platform_account_id=ACCOUNT,
            requested_by_user_id="user-id",
            run_id=RUN_ID,
            trace_id="trace-id",
        )
        client = FakeRedisClient([("stakes:ai_generation", json.dumps(job))])
        job_store = MemoryWorkerJobStore()
        consumer = RedisQueueConsumer(
            client=client,
            queues=["stakes:ai_generation"],
            handlers=default_job_handlers(
                consumer_logger(),
                ai_generation_handler=handler(self.store, provider),
            ),
            poll_timeout_seconds=1,
            max_attempts=3,
            job_store=job_store,
            logger=consumer_logger(),
        )

        self.assertTrue(consumer.poll_once())
        self.assertEqual(job_store.records[job["request_key"]].status, "queued")
        self.assertTrue(consumer.poll_once())

        record = job_store.records[job["request_key"]]
        self.assertEqual(record.status, "succeeded")
        self.assertEqual(record.attempts, 2)
        self.assertEqual(record.result["status"], "accepted")
        self.assertEqual(client.dead_letters, [])

    def test_disabled_mode_makes_no_provider_call(self) -> None:
        provider = FakeAiProvider([valid_output(self.original)])
        disabled = AiRuntimeSettings(
            explanations_enabled=False,
            model="fixture-model",
            request_timeout_seconds=5,
            openai_api_key=SECRET,
        )

        result = handler(self.store, provider, settings=disabled)(
            explanation_envelope()
        )

        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(result["reason_code"], "AI_EXPLANATIONS_DISABLED")
        self.assertEqual(provider.requests, [])
        self.assertIsNone(default_ai_provider(disabled))
        record = explanation_record(trade_call(self.store))
        self.assertIn("AI_EXPLANATION_NOT_CONFIGURED", record["reason_codes"])
        self.assertEqual(
            trade_call(self.store)["trade_thesis"], self.original["trade_thesis"]
        )

    def test_missing_key_makes_no_provider_call(self) -> None:
        missing_key = AiRuntimeSettings(
            explanations_enabled=True,
            model="fixture-model",
            request_timeout_seconds=5,
        )
        self.assertIsNone(default_ai_provider(missing_key))
        provider = FakeAiProvider([valid_output(self.original)])

        result = handler(self.store, provider, settings=missing_key)(
            explanation_envelope()
        )

        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(result["reason_code"], "AI_PROVIDER_KEY_MISSING")
        self.assertEqual(provider.requests, [])
        self.assertEqual(
            explanation_record(trade_call(self.store))["reason_codes"][-2:],
            ["AI_PROVIDER_KEY_MISSING", "DILIGENCE_NOT_CONFIGURED"],
        )
        self.assert_engine_fields_unchanged()

    def test_artifact_persists_hashes_model_output_and_timing(self) -> None:
        provider = FakeAiProvider([valid_output(self.original)])
        envelope = explanation_envelope()

        handler(self.store, provider)(envelope)

        artifact = self.artifact()
        prompt = explanation_system_prompt()
        self.assertEqual(artifact["id"], ai_artifact_id(envelope))
        self.assertEqual(artifact["platform_account_id"], ACCOUNT)
        self.assertEqual(artifact["decision_run_id"], RUN_ID)
        self.assertEqual(artifact["kind"], "trade_call_explanation")
        self.assertEqual(artifact["request_key"], f"{ACCOUNT}:explain:{RUN_ID}")
        self.assertEqual(artifact["requested_by_user_id"], "user-id")
        self.assertEqual(artifact["provider"], "fake")
        self.assertEqual(artifact["model"], "fixture-model")
        self.assertEqual(artifact["prompt_hash"], prompt.prompt_hash)
        self.assertEqual(artifact["prompt_source_sha"], prompt.source_sha)
        self.assertRegex(artifact["input_hash"], r"^[0-9a-f]{64}$")
        self.assertEqual(artifact["output"], json.loads(valid_output(self.original)))
        self.assertRegex(artifact["output_hash"], r"^[0-9a-f]{64}$")
        self.assertEqual(artifact["validation_result"], "accepted")
        self.assertIsNone(artifact["rejection_reason"])
        self.assertEqual(artifact["provider_request_id"], "fake-1")
        self.assertEqual(artifact["started_at"], "2026-11-10T14:05:00Z")
        self.assertEqual(artifact["completed_at"], "2026-11-10T14:05:00.250000Z")
        self.assertEqual(artifact["duration_ms"], 250)
        self.assertNotIn(SECRET, json.dumps(artifact))

    def test_repeat_job_is_idempotent(self) -> None:
        provider = FakeAiProvider([valid_output(self.original)])
        explain = handler(self.store, provider)

        explain(explanation_envelope())
        explained = copy.deepcopy(trade_call(self.store))
        second = explain(explanation_envelope())

        self.assertEqual(second["status"], "accepted")
        self.assertEqual(second["reason_code"], "AI_EXPLANATION_ALREADY_RECORDED")
        self.assertEqual(len(provider.requests), 1)
        self.assertEqual(trade_call(self.store), explained)
        self.assertEqual(len(self.store.artifacts), 1)

    def test_payload_changed_during_the_call_is_not_overwritten(self) -> None:
        store = self.store
        original = self.original

        class RacingProvider:
            name = "fake"

            def complete(self, request: AiCompletionRequest) -> AiCompletion:
                trade_call(store)["stop_loss"]["price"] = 1.0
                return AiCompletion(
                    text=valid_output(original), provider="fake", model=request.model
                )

        result = handler(store, RacingProvider())(explanation_envelope())

        self.assertEqual(result["status"], "superseded")
        self.assertEqual(trade_call(store)["trade_thesis"], original["trade_thesis"])
        self.assertEqual(
            self.artifact()["rejection_reason"], "AI_EXPLANATION_PAYLOAD_CHANGED"
        )

    def test_unverified_calls_are_skipped_without_a_provider_call(self) -> None:
        trade_call(self.store)["verification"]["status"] = "FAIL"
        provider = FakeAiProvider([valid_output(self.original)])

        result = handler(self.store, provider)(explanation_envelope())

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason_code"], "AI_EXPLANATION_UNVERIFIED_PAYLOAD")
        self.assertEqual(provider.requests, [])

    def test_runs_are_read_within_the_envelope_account(self) -> None:
        with self.assertRaises(AiGenerationPayloadError) as raised:
            handler(self.store, FakeAiProvider([]))(
                explanation_envelope(account="other-account")
            )
        self.assertEqual(raised.exception.error_code, "AI_EXPLANATION_RUN_NOT_FOUND")
        self.assertFalse(raised.exception.retryable)

    def test_invalid_requests_are_not_retried(self) -> None:
        explain = handler(self.store, FakeAiProvider([]))
        for envelope, code in (
            (
                explanation_envelope(prompt="free_form"),
                "AI_GENERATION_PROMPT_UNSUPPORTED",
            ),
            (explanation_envelope(run_id="bad id"), "AI_GENERATION_INPUT_INVALID"),
        ):
            with self.subTest(code=code):
                with self.assertRaises(AiGenerationPayloadError) as raised:
                    explain(envelope)
                self.assertEqual(raised.exception.error_code, code)

    def test_caveat_like_ai_line_is_dropped_not_fatal(self) -> None:
        output = json.loads(valid_output(self.original))
        output["contrary_thesis"].append(
            {
                "text": "The spread check is IEX-derived from market data.",
                "sources": ["market_data"],
            }
        )
        provider = FakeAiProvider([json.dumps(output)])

        result = handler(self.store, provider)(explanation_envelope())

        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["reason_code"], "AI_OUTPUT_CAVEAT_LINE_DROPPED")
        updated = trade_call(self.store)
        self.assertNotIn(
            "The spread check is IEX-derived from market data.",
            updated["contrary_thesis"],
        )
        self.assertIn(
            "AI_OUTPUT_CAVEAT_LINE_DROPPED",
            explanation_record(updated)["reason_codes"],
        )
        self.assertEqual(
            self.artifact()["reason_codes"], ["AI_OUTPUT_CAVEAT_LINE_DROPPED"]
        )
        self.assertIsNone(self.artifact()["rejection_reason"])
        self.assert_engine_fields_unchanged()

    def test_pending_explanation_is_replaced_by_every_job_outcome(self) -> None:
        outcomes = (
            (FakeAiProvider([valid_output(self.original)]), ENABLED, "accepted"),
            (
                FakeAiProvider(
                    [AiProviderError("AI_PROVIDER_TIMEOUT", retryable=True)]
                ),
                ENABLED,
                "AI_PROVIDER_UNAVAILABLE",
            ),
            (
                FakeAiProvider([valid_output(self.original)]),
                AiRuntimeSettings(
                    explanations_enabled=True,
                    model="",
                    request_timeout_seconds=5,
                    openai_api_key=SECRET,
                ),
                "AI_MODEL_NOT_CONFIGURED",
            ),
        )
        for provider, settings, expected in outcomes:
            with self.subTest(expected=expected):
                runs = persisted_runs()
                row = runs[RUN_ID]["decision_payload"]
                row["trade_call"] = mark_explanation_pending(row["trade_call"])
                store = MemoryAiArtifactStore(runs)

                handler(store, provider, settings=settings, max_attempts=1)(
                    explanation_envelope()
                )

                codes = explanation_record(trade_call(store))["reason_codes"]
                self.assertNotIn("AI_EXPLANATION_PENDING", codes)
                if expected == "accepted":
                    self.assertIn("AI_EXPLANATION_ACCEPTED", codes)
                else:
                    self.assertIn(expected, codes)

    def test_diligence_is_not_configured_without_a_filings_source(self) -> None:
        provider = FakeAiProvider([valid_output(self.original)])

        result = handler(self.store, provider)(
            explanation_envelope(prompt="finalist_diligence")
        )

        self.assertEqual(result["status"], "not_configured")
        self.assertEqual(result["reason_code"], "DILIGENCE_NOT_CONFIGURED")
        self.assertEqual(provider.requests, [])
        self.assertEqual(trade_call(self.store), self.original)

        with self.assertRaises(JobNotImplementedError):
            handler(self.store, provider, filings_source=object())(
                explanation_envelope(prompt="finalist_diligence")
            )
        self.assertEqual(provider.requests, [])


class ExplanationTriggerTests(unittest.TestCase):
    def test_persisted_trade_call_enqueues_one_explanation_job(self) -> None:
        queue = RecordingQueue()
        store = MemoryTradeCallResultStore()
        trade_calls = _handler(_market_inputs("NVDA", breakout_bars()), store)
        trade_calls.explanations = RedisExplanationEnqueuer(queue, stream_maxlen=50)

        trade_calls(_trade_call_envelope("NVDA"))

        self.assertIn(RUN_ID, store.runs)
        self.assertEqual(len(queue.calls), 1)
        script, numkeys, stream, marker, maxlen, job_id, raw, ttl = queue.calls[0]
        self.assertEqual(script, PUBLISH_ONCE_SCRIPT)
        self.assertEqual(numkeys, 2)
        self.assertEqual(stream, "stakes:stream:ai_generation")
        self.assertEqual(
            marker, f"stakes:ai-explanation:enqueued:{ACCOUNT}:explain:{RUN_ID}"
        )
        self.assertEqual(maxlen, "50")
        envelope = parse_worker_job(raw)
        self.assertEqual(envelope.job_id, job_id)
        self.assertEqual(envelope.job_name, "ai_generation")
        self.assertEqual(envelope.request_key, f"{ACCOUNT}:explain:{RUN_ID}")
        self.assertEqual(envelope.requested_by_user_id, "user-id")
        self.assertEqual(envelope.payload["input"], {"run_id": RUN_ID})
        self.assertGreater(int(ttl), 0)

    def test_enqueue_failure_never_fails_the_trade_call(self) -> None:
        store = MemoryTradeCallResultStore()
        trade_calls = _handler(_market_inputs("NVDA", breakout_bars()), store)

        def broken(_envelope: object, _payload: object) -> bool:
            raise ConnectionError("redis down")

        trade_calls.explanations = broken

        with self.assertLogs("app.trade_calls", level="ERROR") as logs:
            result = trade_calls(_trade_call_envelope("NVDA"))

        self.assertIn("explanation enqueue failed", logs.output[0])
        self.assertEqual(result["final_call"], "BUY_CALL")
        self.assertIn(RUN_ID, store.runs)
        record = explanation_record(
            store.runs[RUN_ID]["decision_payload"]["trade_call"]
        )
        self.assertEqual(record["status"], "conditional")
        self.assertEqual(
            record["reason_codes"][:2],
            ["AI_EXPLANATION_FAILED", "AI_EXPLANATION_ENQUEUE_FAILED"],
        )
        self.assertNotIn("AI_EXPLANATION_NOT_CONFIGURED", record["reason_codes"])
        self.assertNotIn("AI_EXPLANATION_PENDING", record["reason_codes"])

    def test_enabled_call_is_persisted_with_a_pending_explanation(self) -> None:
        store = MemoryTradeCallResultStore()
        trade_calls = _handler(_market_inputs("NVDA", breakout_bars()), store)
        seen: list[list[str]] = []

        def enqueue(_envelope: object, payload: dict[str, object]) -> bool:
            stored = store.runs[RUN_ID]["decision_payload"]["trade_call"]
            seen.append(explanation_record(stored)["reason_codes"])
            self.assertEqual(stored, payload)
            return True

        trade_calls.explanations = enqueue
        trade_calls(_trade_call_envelope("NVDA"))

        self.assertEqual(len(seen), 1)
        self.assertIn("AI_EXPLANATION_PENDING", seen[0])
        self.assertNotIn("AI_EXPLANATION_NOT_CONFIGURED", seen[0])
        record = explanation_record(
            store.runs[RUN_ID]["decision_payload"]["trade_call"]
        )
        self.assertIn("AI_EXPLANATION_PENDING", record["reason_codes"])

    def test_enqueue_failure_never_overwrites_a_finished_explanation(self) -> None:
        store = MemoryTradeCallResultStore()
        trade_calls = _handler(_market_inputs("NVDA", breakout_bars()), store)

        def finished_then_raised(_envelope: object, payload: dict[str, object]) -> bool:
            row = store.runs[RUN_ID]["decision_payload"]
            row["trade_call"] = apply_explanation(
                row["trade_call"],
                provider_unavailable_record(
                    row["trade_call"], error_code="AI_PROVIDER_TIMEOUT"
                ),
            )
            raise TimeoutError("reply lost after publish")

        trade_calls.explanations = finished_then_raised
        with self.assertLogs("app.trade_calls", level="ERROR"):
            trade_calls(_trade_call_envelope("NVDA"))

        codes = explanation_record(
            store.runs[RUN_ID]["decision_payload"]["trade_call"]
        )["reason_codes"]
        self.assertIn("AI_PROVIDER_UNAVAILABLE", codes)
        self.assertNotIn("AI_EXPLANATION_ENQUEUE_FAILED", codes)

    def test_unexplainable_calls_are_not_marked_pending(self) -> None:
        store = MemoryTradeCallResultStore()
        trade_calls = _handler(_market_inputs("NVDA", breakout_bars()), store)
        trade_calls.explanations = lambda _envelope, _payload: True
        envelope = _trade_call_envelope("NVDA")
        envelope = replace(envelope, payload={**envelope.payload, "demo": True})

        trade_calls(envelope)

        payload = store.runs[RUN_ID]["decision_payload"]["trade_call"]
        self.assertEqual(payload["final_call"], "DATA_REJECTED")
        codes = explanation_record(payload).get("reason_codes", [])
        self.assertNotIn("AI_EXPLANATION_PENDING", codes)

    def test_without_an_enqueuer_no_job_is_published(self) -> None:
        trade_calls = _handler(
            _market_inputs("NVDA", breakout_bars()), MemoryTradeCallResultStore()
        )
        self.assertIsNone(trade_calls.explanations)

    def test_handler_is_registered_with_resolved_attempts(self) -> None:
        handlers = default_job_handlers(
            consumer_logger(),
            ai_generation_handler=lambda _envelope: None,
        )
        self.assertTrue(handlers["ai_generation"].receives_resolved_attempt)
        self.assertNotIn("ai_generation", default_job_handlers(consumer_logger()))


class AiSettingsTests(unittest.TestCase):
    def test_ai_is_off_by_default(self) -> None:
        settings = read_ai_settings(EnvReader({}))

        self.assertFalse(settings.explanations_enabled)
        self.assertFalse(settings.provider_configured)
        self.assertEqual(settings.model, "")
        self.assertEqual(settings.request_timeout_seconds, 30)

    def test_settings_override_the_model_and_hide_the_key(self) -> None:
        settings = read_ai_settings(
            EnvReader(
                {
                    "STAKES_AI_EXPLANATIONS_ENABLED": "true",
                    "STAKES_AI_MODEL": "fixture-model",
                    "OPENAI_API_KEY": SECRET,
                }
            )
        )

        self.assertTrue(settings.provider_configured)
        self.assertEqual(settings.model, "fixture-model")
        self.assertNotIn(SECRET, repr(settings))
        self.assertIsInstance(default_ai_provider(settings), OpenAiChatProvider)


class OpenAiChatProviderTests(unittest.TestCase):
    def request(self) -> AiCompletionRequest:
        return AiCompletionRequest(
            model="fixture-model",
            system_prompt="system",
            user_prompt="user",
            timeout_seconds=7,
        )

    def test_request_shape_and_response_parsing_without_network(self) -> None:
        opener = FakeOpener(
            {
                "model": "fixture-model-2026",
                "choices": [
                    {"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "extra": "x"},
            }
        )
        provider = OpenAiChatProvider(SECRET, opener=opener)

        completion = provider.complete(self.request())

        self.assertEqual(completion.text, '{"ok": true}')
        self.assertEqual(completion.model, "fixture-model-2026")
        self.assertEqual(completion.request_id, "req-123")
        self.assertEqual(
            completion.usage, {"prompt_tokens": 10, "completion_tokens": 5}
        )
        sent, timeout = opener.calls[0]
        self.assertEqual(timeout, 7)
        self.assertEqual(sent.full_url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(sent.get_header("Authorization"), f"Bearer {SECRET}")
        body = json.loads(sent.data)
        self.assertEqual(body["model"], "fixture-model")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(
            [item["role"] for item in body["messages"]], ["system", "user"]
        )
        self.assertNotIn(SECRET, repr(provider))

    def test_errors_are_classified_without_leaking_the_key(self) -> None:
        cases = (
            (HTTPError("u", 429, "rate", {}, None), "AI_PROVIDER_HTTP_429", True),
            (HTTPError("u", 503, "down", {}, None), "AI_PROVIDER_HTTP_503", True),
            (HTTPError("u", 400, "bad", {}, None), "AI_PROVIDER_HTTP_400", False),
            (TimeoutError("slow"), "AI_PROVIDER_TIMEOUT", True),
            (URLError(TimeoutError("slow")), "AI_PROVIDER_TIMEOUT", True),
            (URLError("refused"), "AI_PROVIDER_UNREACHABLE", True),
        )
        for error, code, retryable in cases:
            with self.subTest(code=code):
                provider = OpenAiChatProvider(SECRET, opener=FakeOpener(error=error))
                with self.assertRaises(AiProviderError) as raised:
                    provider.complete(self.request())
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(raised.exception.retryable, retryable)
                self.assertNotIn(SECRET, str(raised.exception))
                self.assertIsNone(raised.exception.__cause__)

    def test_truncated_or_malformed_responses_are_errors(self) -> None:
        for payload, code in (
            ({"choices": []}, "AI_PROVIDER_RESPONSE_INVALID"),
            (
                {"choices": [{"message": {"content": "{"}, "finish_reason": "length"}]},
                "AI_PROVIDER_OUTPUT_TRUNCATED",
            ),
        ):
            with self.subTest(code=code):
                provider = OpenAiChatProvider(SECRET, opener=FakeOpener(payload))
                with self.assertRaises(AiProviderError) as raised:
                    provider.complete(self.request())
                self.assertEqual(raised.exception.code, code)

    def test_missing_key_is_refused(self) -> None:
        with self.assertRaises(AiProviderError) as raised:
            OpenAiChatProvider("")
        self.assertEqual(raised.exception.code, "AI_PROVIDER_KEY_MISSING")


class RecordingQueue:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> int:
        self.calls.append((script, numkeys, *keys_and_args))
        return 1


class FakeReply(io.BytesIO):
    headers = {"x-request-id": "req-123"}

    def __enter__(self) -> "FakeReply":
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


class FakeOpener:
    def __init__(
        self, payload: object | None = None, *, error: Exception | None = None
    ) -> None:
        self.payload = payload
        self.error = error
        self.calls: list[tuple[object, float]] = []

    def __call__(self, request: object, timeout: float) -> FakeReply:
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        return FakeReply(json.dumps(self.payload).encode())


if __name__ == "__main__":
    unittest.main()
