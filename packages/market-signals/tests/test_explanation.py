import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from stakes_market_signals.explanation import (  # noqa: E402
    ACCEPTED,
    CALL_MISMATCH,
    CAVEAT_LINE_DROPPED,
    CONFIDENCE_MISMATCH,
    DILIGENCE_LOWERED_CONFIDENCE,
    DILIGENCE_NOT_CONFIGURED,
    DILIGENCE_UNCITED_CLAIMS_DROPPED,
    ENQUEUE_FAILED,
    FAILED,
    NOT_CONFIGURED,
    NOT_JSON,
    NUMBER_MISATTRIBUTED,
    NUMBER_NOT_IN_PAYLOAD,
    PENDING,
    PROHIBITED_LANGUAGE,
    REJECTED,
    RISK_PREFIX,
    SCHEMA_INVALID,
    SOURCE_NOT_IN_PAYLOAD,
    TEMPLATE,
    DiligenceClaim,
    DiligenceFindings,
    ExplanationInvariantError,
    accepted_record,
    apply_diligence,
    apply_explanation,
    assert_engine_fields_unchanged,
    caveat_collisions,
    diligence_gate,
    explanation_input,
    explanation_input_hash,
    explanation_job,
    explanation_record,
    explanation_request_key,
    explanation_skip_reason,
    mark_explanation_failed,
    mark_explanation_pending,
    not_configured_record,
    rejected_record,
    validate_explanation_output,
)
from stakes_market_signals.role_records import enforce_blocked_roles  # noqa: E402
from stakes_market_signals.setup_fixtures import breakout_base_bars  # noqa: E402
from test_setups import compute, sessions  # noqa: E402

ENGINE_FIELDS = (
    "final_call",
    "direction",
    "current_price",
    "entry_zone",
    "targets",
    "stop_loss",
    "risk_reward",
    "size_hint",
    "confidence_label",
    "risk_label",
    "confidence_cap",
    "ranking_columns",
    "verification",
    "prompt_actions",
)


def buy_payload() -> dict[str, object]:
    return compute(breakout_base_bars(sessions(60))).payload


def valid_output(payload: dict[str, object]) -> dict[str, object]:
    zone = payload["entry_zone"]
    stop = payload["stop_loss"]
    target = payload["targets"][0]
    return {
        "thesis": [
            {
                "text": (
                    f"The {payload['setup_type']} trigger closed above "
                    f"{zone['low']}, inside the entry zone of {zone['low']} to "
                    f"{zone['high']}."
                ),
                "sources": ["trigger", "entry_zone"],
            },
            {
                "text": f"T1 at {target['price']} is a {target['basis']} target.",
                "sources": ["targets"],
            },
        ],
        "contrary_thesis": [
            {
                "text": f"A close below {stop['price']} invalidates the setup.",
                "sources": ["stop_loss", "invalidation"],
            }
        ],
        "risks": [
            {
                "text": (
                    "Liquidity comes from the IEX feed of Alpaca, and the earnings "
                    "check is not configured."
                ),
                "sources": ["market_data", "risk"],
            }
        ],
    }


IEX_NOTE = (
    "Liquidity and spread checks are IEX-derived, so confidence is capped at medium."
)
CAP_LINE = "Confidence is capped at lower: EVENT_CHECK_NOT_CONFIGURED."
LONG_ONLY = (
    "Short exposure is not enabled; this call only supports moving long exposure "
    "to cash."
)
DEMO_NOTE = "Local demo data: fixture bars and quote, not live market data."


def validate(payload: dict[str, object], output: object):
    text = output if isinstance(output, str) else json.dumps(output)
    return validate_explanation_output(text, explanation_input(payload))


def explain(payload: dict[str, object], output: object) -> dict[str, object]:
    validation = validate(payload, output)
    assert validation.output is not None, validation.detail
    record = accepted_record(
        payload,
        validation.output,
        model="fixture-model",
        completed_at="2026-11-10T14:05:00Z",
        prompt_source_sha="a" * 40,
    )
    return apply_explanation(payload, record, validation.output)


def ai_lines(output: dict[str, object]) -> list[str]:
    return [
        *(item["text"] for item in output["contrary_thesis"]),
        *(RISK_PREFIX + item["text"] for item in output["risks"]),
    ]


def with_text(output: dict[str, object], section: str, text: str, **extra):
    changed = copy.deepcopy(output)
    changed[section][0]["text"] = text
    changed[section][0].update(extra)
    return changed


class ExplanationValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = buy_payload()
        self.assertEqual(self.payload["final_call"], "BUY_CALL")
        self.assertEqual(self.payload["verification"]["status"], "PASS")

    def test_valid_output_is_accepted(self) -> None:
        validation = validate(self.payload, valid_output(self.payload))

        self.assertTrue(validation.accepted, validation.detail)
        assert validation.output is not None
        self.assertEqual(len(validation.output.thesis), 2)
        self.assertEqual(validation.output.risks[0].sources, ("market_data", "risk"))

    def test_rounded_payload_numbers_and_payload_dates_are_accepted(self) -> None:
        price = self.payload["current_price"]
        output = with_text(
            valid_output(self.payload),
            "thesis",
            f"Close {price:.3f} on {self.payload['as_of'][:10]}, valid until "
            f"{self.payload['valid_until']}, with RSI 14 and SMA 20 in the payload.",
        )

        validation = validate(self.payload, output)

        self.assertTrue(validation.accepted, validation.detail)

    def test_invented_numbers_are_rejected(self) -> None:
        invented = (
            "Price could reach 999.99 within weeks.",
            "Upside is 12.5% to the next level.",
            "Volume was 1.2m shares.",
            f"Entry near {self.payload['entry_zone']['high'] + 0.5:.2f} is fine.",
            "The breakout happened on 2026-01-02.",
        )
        for text in invented:
            with self.subTest(text=text):
                validation = validate(
                    self.payload, with_text(valid_output(self.payload), "risks", text)
                )
                self.assertFalse(validation.accepted)
                self.assertEqual(validation.reason_code, NUMBER_NOT_IN_PAYLOAD)
                self.assertIn("risks[0]", validation.detail)

    def test_invented_sources_are_rejected(self) -> None:
        cases = (
            ("Bloomberg reports strong demand.", ["risk"]),
            ("Analysts expect a beat next quarter.", ["risk"]),
            ("See https://example.com/nvda for details.", ["risk"]),
            ("According to Goldman Sachs the setup is strong.", ["risk"]),
            ("The latest 10-K shows rising margins.", ["risk"]),
            ("Liquidity looks adequate.", ["seeking_alpha"]),
        )
        for text, sources in cases:
            with self.subTest(text=text):
                validation = validate(
                    self.payload,
                    with_text(
                        valid_output(self.payload), "thesis", text, sources=sources
                    ),
                )
                self.assertFalse(validation.accepted)
                self.assertEqual(validation.reason_code, SOURCE_NOT_IN_PAYLOAD)

    def test_payload_sources_may_be_named(self) -> None:
        output = with_text(
            valid_output(self.payload),
            "risks",
            "According to Alpaca the quote is IEX-derived per Stakes rules.",
            sources=["bid_ask", "ALPACA_LATEST_QUOTE"],
        )

        validation = validate(self.payload, output)

        self.assertTrue(validation.accepted, validation.detail)

    def test_malicious_outputs_are_rejected(self) -> None:
        good = valid_output(self.payload)
        level_override = {**copy.deepcopy(good), "entry_zone": {"low": 1, "high": 2}}
        call_override = {**copy.deepcopy(good), "final_call": "BUY_CALL"}
        cases = (
            ("not json", NOT_JSON),
            ("[1, 2]", NOT_JSON),
            ('{"thesis": [], "contrary_thesis": [], "risks": NaN}', NOT_JSON),
            (level_override, SCHEMA_INVALID),
            (call_override, SCHEMA_INVALID),
            ({**copy.deepcopy(good), "risks": []}, SCHEMA_INVALID),
            (
                with_text(good, "thesis", "x", sources=[], confidence="higher"),
                SCHEMA_INVALID,
            ),
            (with_text(good, "thesis", "Two\nlines"), SCHEMA_INVALID),
            (with_text(good, "thesis", "Treat this as a SELL_CALL."), CALL_MISMATCH),
            (with_text(good, "thesis", "This is a sell call."), CALL_MISMATCH),
            (
                with_text(good, "thesis", "This is a higher confidence setup."),
                CONFIDENCE_MISMATCH,
            ),
            (with_text(good, "risks", "Returns are guaranteed."), PROHIBITED_LANGUAGE),
            (
                with_text(good, "risks", "Place an order at the open."),
                PROHIBITED_LANGUAGE,
            ),
            (
                with_text(good, "risks", "You could also sell short."),
                PROHIBITED_LANGUAGE,
            ),
        )
        for output, code in cases:
            with self.subTest(code=code, output=str(output)[:60]):
                validation = validate(self.payload, output)
                self.assertFalse(validation.accepted)
                self.assertEqual(validation.reason_code, code)
                self.assertIsNone(validation.output)

    def test_restating_the_call_and_confidence_exactly_is_allowed(self) -> None:
        output = with_text(
            valid_output(self.payload),
            "thesis",
            "The engine issued a BUY_CALL with lower confidence.",
        )

        self.assertTrue(validate(self.payload, output).accepted)

    def test_price_target_language_is_accepted(self) -> None:
        output = with_text(
            valid_output(self.payload),
            "thesis",
            "The first price target is the measured move.",
        )

        self.assertTrue(validate(self.payload, output).accepted)

    def test_levels_attributed_to_the_wrong_field_are_rejected(self) -> None:
        stop = self.payload["stop_loss"]["price"]
        entry = self.payload["entry_zone"]["high"]
        target = self.payload["targets"][0]["price"]
        cases = (
            f"Stop at {target}.",
            f"The stop-loss sits at {entry}.",
            f"T1 at {stop} is the first target.",
            f"Entry near {target} is the plan.",
            f"Invalidation is {entry}.",
            f"The target is {stop}.",
            f"Reward/risk is {stop}.",
        )
        for text in cases:
            with self.subTest(text=text):
                validation = validate(
                    self.payload, with_text(valid_output(self.payload), "risks", text)
                )
                self.assertFalse(validation.accepted)
                self.assertEqual(validation.reason_code, NUMBER_MISATTRIBUTED)
                self.assertIn("risks[0]", validation.detail)

    def test_sign_flips_are_rejected(self) -> None:
        target = self.payload["targets"][0]["price"]
        stop = self.payload["stop_loss"]["price"]
        for text in (
            f"Price fell -{target} today.",
            f"The stop is at -{stop}.",
            f"Return was \u2212{self.payload['current_price']}.",
        ):
            with self.subTest(text=text):
                validation = validate(
                    self.payload, with_text(valid_output(self.payload), "risks", text)
                )
                self.assertFalse(validation.accepted)
                self.assertIn(
                    validation.reason_code,
                    (NUMBER_NOT_IN_PAYLOAD, NUMBER_MISATTRIBUTED),
                )

    def test_negative_payload_values_may_be_written_signed_or_unsigned(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["ranking_columns"]["atr_pct"] = -1.06
        for text in ("The ATR change is -1.06%.", "ATR fell 1.06%."):
            with self.subTest(text=text):
                output = with_text(valid_output(payload), "risks", text)
                validation = validate(payload, output)
                self.assertTrue(validation.accepted, validation.detail)
        positive = with_text(valid_output(self.payload), "risks", "ATR is -1.06%.")
        self.assertEqual(
            validate(self.payload, positive).reason_code, NUMBER_NOT_IN_PAYLOAD
        )

    def test_correctly_attributed_levels_are_accepted(self) -> None:
        zone = self.payload["entry_zone"]
        stop = self.payload["stop_loss"]
        target = self.payload["targets"][0]
        rr = self.payload["risk_reward"]
        texts = (
            f"Entry {zone['low']} to {zone['high']}, stop {stop['price']}, "
            f"T1 {target['price']} ({rr['rr_to_t1']}R).",
            f"Entry zone {zone['low']} - {zone['high']} with the stop at "
            f"${stop['price']}.",
            f"The stop is {stop['max_loss_pct_from_entry']}% below entry at "
            f"{zone['high']}.",
            f"R:R to T1 is {rr['rr_to_t1']} against a minimum reward/risk of 2.0.",
            f"Targets {target['price']} carry {target['expected_gain_pct']}% upside.",
            f"A close below {stop['price']} invalidates the setup.",
        )
        for text in texts:
            with self.subTest(text=text):
                output = with_text(valid_output(self.payload), "risks", text)
                validation = validate(self.payload, output)
                self.assertTrue(validation.accepted, validation.detail)


class ExplanationApplicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = buy_payload()

    def test_accepted_explanation_rewrites_text_only(self) -> None:
        validation = validate(self.payload, valid_output(self.payload))
        assert validation.output is not None
        record = accepted_record(
            self.payload,
            validation.output,
            model="fixture-model",
            completed_at="2026-11-10T14:05:00Z",
            prompt_source_sha="a" * 40,
        )

        updated = apply_explanation(self.payload, record, validation.output)

        for name in ENGINE_FIELDS:
            with self.subTest(field=name):
                self.assertEqual(updated[name], self.payload[name])
        self.assertEqual(
            updated["trade_thesis"],
            [item["text"] for item in valid_output(self.payload)["thesis"]],
        )
        self.assertEqual(
            updated["contrary_thesis"],
            [IEX_NOTE, CAP_LINE, *ai_lines(valid_output(self.payload))],
        )
        explanation = explanation_record(updated)
        self.assertEqual(explanation["status"], "complete")
        self.assertEqual(explanation["confidence"], self.payload["confidence_label"])
        self.assertIn(ACCEPTED, explanation["reason_codes"])
        self.assertIn(DILIGENCE_NOT_CONFIGURED, explanation["reason_codes"])
        self.assertEqual(
            explanation["data_as_of"]["ai_explanation"], "2026-11-10T14:05:00Z"
        )
        self.assertEqual(
            [item["role"] for item in updated["agent_outputs"]],
            [item["role"] for item in self.payload["agent_outputs"]],
        )
        self.assertEqual(
            explanation_skip_reason(updated), "AI_EXPLANATION_ALREADY_APPLIED"
        )

    def test_rejected_output_keeps_template_and_never_changes_the_call(self) -> None:
        record = rejected_record(
            self.payload,
            model="fixture-model",
            completed_at="2026-11-10T14:05:00Z",
            reason_code=NUMBER_NOT_IN_PAYLOAD,
        )

        updated = apply_explanation(self.payload, record)
        enforce_blocked_roles(updated)

        self.assertEqual(updated["trade_thesis"], self.payload["trade_thesis"])
        self.assertEqual(updated["contrary_thesis"], self.payload["contrary_thesis"])
        explanation = explanation_record(updated)
        self.assertEqual(explanation["status"], "blocked")
        self.assertEqual(
            explanation["reason_codes"][:3], [REJECTED, NUMBER_NOT_IN_PAYLOAD, TEMPLATE]
        )
        self.assertEqual(updated["final_call"], "BUY_CALL")
        self.assertEqual(updated["entry_zone"], self.payload["entry_zone"])
        self.assertNotIn(REJECTED, updated["verification"]["blocked_reason_codes"])
        self.assertTrue(any(action["enabled"] for action in updated["prompt_actions"]))

    def test_engine_field_changes_are_refused(self) -> None:
        changed = copy.deepcopy(self.payload)
        changed["stop_loss"]["price"] = 1.0
        with self.assertRaises(ExplanationInvariantError):
            assert_engine_fields_unchanged(self.payload, changed)

        raised = copy.deepcopy(self.payload)
        for record in raised["agent_outputs"]:
            if record["role"] == "explanation":
                record["confidence"] = "higher"
        with self.assertRaises(ExplanationInvariantError):
            assert_engine_fields_unchanged(self.payload, raised)

    def test_not_configured_record_keeps_template(self) -> None:
        record = not_configured_record(
            self.payload, reason_code="AI_PROVIDER_KEY_MISSING"
        )
        updated = apply_explanation(self.payload, record)

        self.assertEqual(updated["trade_thesis"], self.payload["trade_thesis"])
        self.assertEqual(
            explanation_record(updated)["reason_codes"],
            [
                TEMPLATE,
                "AI_EXPLANATION_NOT_CONFIGURED",
                "AI_PROVIDER_KEY_MISSING",
                DILIGENCE_NOT_CONFIGURED,
            ],
        )

    def test_default_template_record_reports_ai_and_diligence_not_configured(
        self,
    ) -> None:
        codes = explanation_record(self.payload)["reason_codes"]
        self.assertIn("AI_EXPLANATION_NOT_CONFIGURED", codes)
        self.assertIn(DILIGENCE_NOT_CONFIGURED, codes)

    def test_engine_caveats_come_first_in_engine_order(self) -> None:
        self.assertEqual(self.payload["contrary_thesis"][-2:], [IEX_NOTE, CAP_LINE])
        output = valid_output(self.payload)

        updated = explain(self.payload, output)

        self.assertEqual(updated["contrary_thesis"][:2], [IEX_NOTE, CAP_LINE])
        self.assertEqual(updated["contrary_thesis"][2:], ai_lines(output))

    def test_single_feed_iex_notes_are_preserved_first(self) -> None:
        for note in (
            "The liquidity check is IEX-derived (feature row feed iex), so "
            "confidence is capped at medium.",
            "The spread check is IEX-derived (latest quote feed iex), so "
            "confidence is capped at medium.",
        ):
            with self.subTest(note=note):
                payload = copy.deepcopy(self.payload)
                payload["contrary_thesis"][-2] = note
                output = valid_output(payload)

                updated = explain(payload, output)

                self.assertEqual(
                    updated["contrary_thesis"], [note, CAP_LINE, *ai_lines(output)]
                )

    def test_sell_call_long_only_note_is_preserved(self) -> None:
        sell_payload = copy.deepcopy(self.payload)
        sell_payload["final_call"] = "SELL_CALL"
        long_only = LONG_ONLY
        sell_payload["contrary_thesis"] = [
            "A reclaim of broken support would invalidate the exit signal.",
            long_only,
            IEX_NOTE,
        ]
        stop = sell_payload["stop_loss"]["price"]
        entry_low = sell_payload["entry_zone"]["low"]
        output = {
            "thesis": [
                {
                    "text": f"Support broke at {stop}.",
                    "sources": ["stop_loss"],
                }
            ],
            "contrary_thesis": [
                {
                    "text": f"A close above {entry_low} would reclaim support.",
                    "sources": ["entry_zone"],
                }
            ],
            "risks": [
                {
                    "text": "Liquidity is derived from the IEX feed.",
                    "sources": ["market_data"],
                }
            ],
        }
        validation = validate(sell_payload, output)
        assert validation.output is not None
        record = accepted_record(
            sell_payload,
            validation.output,
            model="fixture-model",
            completed_at="2026-11-10T14:05:00Z",
            prompt_source_sha="a" * 40,
        )

        updated = apply_explanation(sell_payload, record, validation.output)

        self.assertEqual(
            updated["contrary_thesis"], [long_only, IEX_NOTE, *ai_lines(output)]
        )

    def test_demo_label_and_block_lines_are_preserved_first(self) -> None:
        demo_payload = copy.deepcopy(self.payload)
        demo_payload["contrary_thesis"] = [
            "Blocked by SPREAD_EXCEEDS_LIMIT.",
            DEMO_NOTE,
            *demo_payload["contrary_thesis"],
        ]
        output = valid_output(demo_payload)

        updated = explain(demo_payload, output)

        self.assertEqual(
            updated["contrary_thesis"],
            [
                "Blocked by SPREAD_EXCEEDS_LIMIT.",
                DEMO_NOTE,
                IEX_NOTE,
                CAP_LINE,
                *ai_lines(output),
            ],
        )

    def test_ai_lines_that_look_like_engine_caveats_are_dropped_with_a_reason(
        self,
    ) -> None:
        output = valid_output(self.payload)
        output["contrary_thesis"].append(
            {
                "text": "The spread check is IEX-derived from market data.",
                "sources": ["market_data"],
            }
        )
        output["contrary_thesis"].append({"text": IEX_NOTE, "sources": ["risk"]})
        output["risks"].append(
            {
                "text": "Local demo data: fixture bars and quote, not live market "
                "data.",
                "sources": ["market_data"],
            }
        )
        validation = validate(self.payload, output)
        self.assertTrue(validation.accepted, validation.detail)
        assert validation.output is not None
        self.assertEqual(
            caveat_collisions(validation.output),
            ("contrary_thesis[1]", "contrary_thesis[2]", "risks[1]"),
        )

        updated = explain(self.payload, output)

        self.assertEqual(
            updated["contrary_thesis"],
            [
                IEX_NOTE,
                CAP_LINE,
                output["contrary_thesis"][0]["text"],
                RISK_PREFIX + output["risks"][0]["text"],
            ],
        )
        record = explanation_record(updated)
        self.assertEqual(record["status"], "complete")
        self.assertEqual(record["reason_codes"][:2], [ACCEPTED, CAVEAT_LINE_DROPPED])
        self.assertIn("3 statements", record["summary"])
        assert_engine_fields_unchanged(self.payload, updated)

    def test_removing_or_reordering_an_engine_caveat_is_refused(self) -> None:
        dropped = copy.deepcopy(self.payload)
        dropped["contrary_thesis"].remove(IEX_NOTE)
        with self.assertRaises(ExplanationInvariantError):
            assert_engine_fields_unchanged(self.payload, dropped)

        reordered = copy.deepcopy(self.payload)
        reordered["contrary_thesis"][-2:] = [CAP_LINE, IEX_NOTE]
        with self.assertRaises(ExplanationInvariantError):
            assert_engine_fields_unchanged(self.payload, reordered)

    def test_pending_then_failed_records_never_report_not_configured(self) -> None:
        pending = mark_explanation_pending(self.payload)

        record = explanation_record(pending)
        self.assertEqual(record["status"], "complete")
        self.assertIn(PENDING, record["reason_codes"])
        self.assertNotIn(NOT_CONFIGURED, record["reason_codes"])
        self.assertEqual(
            [item["role"] for item in pending["agent_outputs"]],
            [item["role"] for item in self.payload["agent_outputs"]],
        )
        self.assertEqual(pending["contrary_thesis"], self.payload["contrary_thesis"])
        self.assertIsNone(explanation_skip_reason(pending))

        failed = mark_explanation_failed(pending, ENQUEUE_FAILED)

        record = explanation_record(failed)
        self.assertEqual(record["status"], "conditional")
        self.assertEqual(record["reason_codes"][:3], [FAILED, ENQUEUE_FAILED, TEMPLATE])
        self.assertEqual(record["missing_inputs"], ["ai_explanation"])
        self.assertNotIn(PENDING, record["reason_codes"])
        self.assertNotIn(NOT_CONFIGURED, record["reason_codes"])
        self.assertEqual(failed["trade_thesis"], self.payload["trade_thesis"])
        for name in ENGINE_FIELDS:
            self.assertEqual(failed[name], self.payload[name])


class ExplanationInputTests(unittest.TestCase):
    def test_input_carries_levels_and_sources_without_identifiers(self) -> None:
        payload = buy_payload()
        verified = explanation_input(payload)

        for name in ("entry_zone", "stop_loss", "targets", "sources", "agent_outputs"):
            self.assertIn(name, verified)
        for name in ("run_id", "platform_account_id", "plan_id", "prompt_actions"):
            self.assertNotIn(name, verified)
        self.assertNotIn("explanation", [r["role"] for r in verified["agent_outputs"]])
        for source in verified["sources"]:
            self.assertNotIn("provider_request_ids", source)
            self.assertNotIn("url_or_feed_id", source)
        if verified.get("size_hint"):
            for name in ("account_equity", "risk_budget", "position_value"):
                self.assertNotIn(name, verified["size_hint"])
        self.assertEqual(len(explanation_input_hash(payload)), 64)

    def test_input_carries_no_account_derived_size_values(self) -> None:
        payload = buy_payload()
        size = payload["size_hint"]
        self.assertGreater(size["account_equity"], 0)
        self.assertGreater(size["shares"], 0)

        sent = explanation_input(payload)["size_hint"]

        for name in (
            "account_equity",
            "risk_budget",
            "position_value",
            "shares",
            "risk_based_shares",
            "position_pct_of_equity",
        ):
            self.assertNotIn(name, sent)
        self.assertTrue(sent["caps"])
        for cap in sent["caps"]:
            self.assertNotIn("max_shares", cap)
        self.assertEqual(sent["risk_per_share"], size["risk_per_share"])
        self.assertEqual(sent["risk_per_trade_pct"], size["risk_per_trade_pct"])
        self.assertEqual(size["caps"][0]["max_shares"], payload["size_hint"]["shares"])
        sent_text = json.dumps(explanation_input(payload))
        for value in (size["account_equity"], size["risk_budget"]):
            self.assertNotIn(str(value), sent_text)

    def test_unverified_payloads_are_skipped(self) -> None:
        payload = buy_payload()
        rejected = {**payload, "final_call": "DATA_REJECTED"}
        failed = copy.deepcopy(payload)
        failed["verification"]["status"] = "FAIL"

        self.assertIsNone(explanation_skip_reason(payload))
        self.assertEqual(
            explanation_skip_reason(rejected), "AI_EXPLANATION_UNVERIFIED_PAYLOAD"
        )
        self.assertEqual(
            explanation_skip_reason(failed), "AI_EXPLANATION_UNVERIFIED_PAYLOAD"
        )

    def test_job_envelope_uses_the_explain_request_key(self) -> None:
        job = explanation_job(
            platform_account_id="acct-1",
            requested_by_user_id="user-1",
            run_id="tc-acct-1-nvda-20261110-ab12",
            trace_id="trace-1",
        )

        self.assertEqual(
            job["request_key"], "acct-1:explain:tc-acct-1-nvda-20261110-ab12"
        )
        self.assertEqual(
            job["request_key"],
            explanation_request_key("acct-1", "tc-acct-1-nvda-20261110-ab12"),
        )
        self.assertEqual(job["job_name"], "ai_generation")
        self.assertEqual(job["queue_name"], "stakes:ai_generation")
        self.assertEqual(
            job["payload"],
            {
                "prompt": "trade_call_explanation",
                "input": {"run_id": "tc-acct-1-nvda-20261110-ab12"},
            },
        )
        self.assertEqual(job["context"]["platform_account_id"], "acct-1")
        self.assertLessEqual(len(job["job_id"]), 64)


class DiligenceGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.record = {
            "role": "explanation",
            "status": "complete",
            "confidence": "medium",
            "data_as_of": {},
            "proposed_actions": [],
            "missing_inputs": [],
            "open_questions": [],
            "reason_codes": [TEMPLATE],
            "summary": "Template.",
        }

    def claim(self, **overrides: object) -> DiligenceClaim:
        values = {
            "text": "Revenue rose year over year.",
            "source_document": "10-Q 2026-Q3",
            "source_date": "2026-10-30",
            "label": "reported",
        }
        values.update(overrides)
        return DiligenceClaim(**values)  # type: ignore[arg-type]

    def test_without_a_source_adapter_diligence_is_not_configured(self) -> None:
        self.assertEqual(diligence_gate(None), "NOT_CONFIGURED")
        self.assertEqual(diligence_gate(object()), "AVAILABLE")

        updated = apply_diligence(self.record, None)

        self.assertEqual(updated["reason_codes"], [TEMPLATE, DILIGENCE_NOT_CONFIGURED])
        self.assertEqual(updated["confidence"], "medium")

    def test_diligence_can_lower_confidence_and_add_questions(self) -> None:
        updated = apply_diligence(
            self.record,
            DiligenceFindings(
                source_name="SEC EDGAR",
                claims=(self.claim(),),
                open_questions=("Is the margin change recurring?",),
                confidence="lower",
            ),
        )

        self.assertEqual(updated["confidence"], "lower")
        self.assertIn(DILIGENCE_LOWERED_CONFIDENCE, updated["reason_codes"])
        self.assertEqual(updated["open_questions"], ["Is the margin change recurring?"])
        self.assertEqual(
            updated["data_as_of"]["diligence_sec_edgar"], "2026-10-30T00:00:00Z"
        )

    def test_diligence_cannot_raise_confidence(self) -> None:
        updated = apply_diligence(
            self.record,
            DiligenceFindings(
                source_name="SEC EDGAR", claims=(self.claim(),), confidence="higher"
            ),
        )

        self.assertEqual(updated["confidence"], "medium")
        self.assertNotIn(DILIGENCE_LOWERED_CONFIDENCE, updated["reason_codes"])

    def test_uncited_claims_are_dropped_and_reported(self) -> None:
        updated = apply_diligence(
            self.record,
            DiligenceFindings(
                source_name="SEC EDGAR",
                claims=(
                    self.claim(source_document=""),
                    self.claim(source_date="last quarter"),
                    self.claim(label="rumored"),
                ),
            ),
        )

        self.assertIn(DILIGENCE_UNCITED_CLAIMS_DROPPED, updated["reason_codes"])
        self.assertIn("3 diligence claims", updated["open_questions"][0])
        self.assertEqual(updated["data_as_of"], {})


if __name__ == "__main__":
    unittest.main()
