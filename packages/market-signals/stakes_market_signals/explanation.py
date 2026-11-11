"""AI explanation contract for verified trade calls.

The engine computes every level, label, and call. An AI provider may only
rewrite the thesis, contrary thesis, and risk notes of a verified payload. Its
output is accepted only when it parses against the output schema, every number
it writes appears in the payload's numeric set at the payload's precision, every
source it names or cites is one the payload carries, and it restates the call
and confidence label exactly. Anything else keeps the deterministic template
text and records why.

Finalist diligence is gated on a filings or fundamentals source. Without one it
is ``NOT_CONFIGURED``; with one it may add open questions and lower confidence,
never raise it.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from stakes_market_signals.role_records import (
    ConfidenceLabel,
    RoleStatus,
    explanation_role_record,
)

EXPLANATION_PROMPT_KIND = "trade_call_explanation"
DILIGENCE_PROMPT_KIND = "finalist_diligence"
AI_GENERATION_JOB_NAME = "ai_generation"
AI_GENERATION_QUEUE = "stakes:ai_generation"
EXPLANATION_ROLE = "explanation"

# Levels, sizes, and percentages in the payload are rounded to cents.
PAYLOAD_PRECISION = 2
OUTPUT_SECTIONS = ("thesis", "contrary_thesis", "risks")
MAX_STATEMENTS = 5
MAX_STATEMENT_CHARS = 400
MAX_CITATIONS = 8
MAX_OUTPUT_CHARS = 20_000
RISK_PREFIX = "Risk: "
# Engine caveat lines in ``contrary_thesis`` (role_records.py): an explanation
# keeps them first, in engine order, and adds its own text after them.
PRESERVED_CONTRARY_PREFIXES = (
    "Confidence is capped at lower:",
    "Blocked by ",
    "Liquidity and spread checks are IEX-derived",
    "The liquidity check is IEX-derived",
    "The spread check is IEX-derived",
    "Short exposure is not enabled",
)
# Ending of the demo label line, ``f"{demo_label}: fixture bars ..."``.
DEMO_LABEL_PATTERN_END = ": fixture bars and quote, not live market data."

ACCEPTED = "AI_EXPLANATION_ACCEPTED"
REJECTED = "AI_OUTPUT_REJECTED"
NOT_JSON = "AI_OUTPUT_NOT_JSON"
SCHEMA_INVALID = "AI_OUTPUT_SCHEMA_INVALID"
NUMBER_NOT_IN_PAYLOAD = "AI_OUTPUT_NUMBER_NOT_IN_PAYLOAD"
NUMBER_MISATTRIBUTED = "AI_OUTPUT_NUMBER_MISATTRIBUTED"
CAVEAT_LINE_DROPPED = "AI_OUTPUT_CAVEAT_LINE_DROPPED"
SOURCE_NOT_IN_PAYLOAD = "AI_OUTPUT_SOURCE_NOT_IN_PAYLOAD"
CALL_MISMATCH = "AI_OUTPUT_CALL_MISMATCH"
CONFIDENCE_MISMATCH = "AI_OUTPUT_CONFIDENCE_MISMATCH"
PROHIBITED_LANGUAGE = "AI_OUTPUT_PROHIBITED_LANGUAGE"
TEMPLATE = "EXPLANATION_DETERMINISTIC_TEMPLATE"
NOT_CONFIGURED = "AI_EXPLANATION_NOT_CONFIGURED"
PENDING = "AI_EXPLANATION_PENDING"
FAILED = "AI_EXPLANATION_FAILED"
ENQUEUE_FAILED = "AI_EXPLANATION_ENQUEUE_FAILED"
PROVIDER_UNAVAILABLE = "AI_PROVIDER_UNAVAILABLE"
MODEL_NOT_CONFIGURED = "AI_MODEL_NOT_CONFIGURED"
DILIGENCE_NOT_CONFIGURED = "DILIGENCE_NOT_CONFIGURED"
DILIGENCE_APPLIED = "DILIGENCE_APPLIED"
DILIGENCE_UNCITED_CLAIMS_DROPPED = "DILIGENCE_UNCITED_CLAIMS_DROPPED"
DILIGENCE_LOWERED_CONFIDENCE = "DILIGENCE_LOWERED_CONFIDENCE"

ValidationResult = Literal[
    "accepted",
    "rejected",
    "not_configured",
    "provider_error",
    "skipped",
    "superseded",
]
DiligenceGate = Literal["NOT_CONFIGURED", "AVAILABLE"]
ClaimLabel = Literal["reported", "estimated", "calculated"]

_STATEMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["text", "sources"],
    "properties": {
        "text": {"type": "string", "minLength": 1, "maxLength": MAX_STATEMENT_CHARS},
        "sources": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_CITATIONS,
            "items": {"type": "string", "minLength": 1},
        },
    },
}
_MIN_STATEMENTS = {"thesis": 0, "contrary_thesis": 1, "risks": 1}
EXPLANATION_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": list(OUTPUT_SECTIONS),
    "properties": {
        section: {
            "type": "array",
            "minItems": _MIN_STATEMENTS[section],
            "maxItems": MAX_STATEMENTS,
            "items": _STATEMENT_SCHEMA,
        }
        for section in OUTPUT_SECTIONS
    },
}

# Top-level payload fields the provider sees. Identifiers and prompt actions are
# left out, and ``size_hint`` keeps only per-share and percentage risk inputs.
_INPUT_FIELDS = (
    "ticker",
    "timeframe",
    "final_call",
    "direction",
    "current_price",
    "entry_zone",
    "targets",
    "stop_loss",
    "risk_reward",
    "confidence_label",
    "risk_label",
    "confidence_cap",
    "ranking_columns",
    "verification",
    "sources",
    "trade_thesis",
    "contrary_thesis",
    "agent_outputs",
    "setup_type",
    "trigger",
    "invalidation",
    "size_hint",
    "event_check",
    "valid_until",
    "missing_inputs",
    "regime",
    "as_of",
)
_SOURCE_FIELDS = ("field", "source", "timestamp", "provider", "feed")
# Size values from which account equity or the risk budget can be recovered,
# for example ``shares * entry_price / position_pct_of_equity``.
_PRIVATE_SIZE_FIELDS = frozenset(
    {
        "account_equity",
        "risk_budget",
        "position_value",
        "shares",
        "risk_based_shares",
        "position_pct_of_equity",
    }
)
_PRIVATE_CAP_FIELDS = frozenset({"max_shares"})
_CALL_LABELS = ("BUY_CALL", "SELL_CALL", "NO_TRADE", "DATA_REJECTED")
_LABEL_ORDER: Mapping[str, int] = {"lower": 0, "medium": 1, "higher": 2}
_CONFIDENCE_WORDS: Mapping[str, str] = {
    "low": "lower",
    "lower": "lower",
    "medium": "medium",
    "moderate": "medium",
    "high": "higher",
    "higher": "higher",
}

_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(?![\d:])")
_NUMBER = re.compile(
    r"(?P<sign>(?<![\w.)\]%])[-+\u2212](?=\.?\d))?"
    r"(?P<value>(?<![A-Za-z_\d.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"|(?<![A-Za-z_\d])\.\d+)"
)
_WINDOW = re.compile(r"(?<=[a-z]_)\d+(?![\d.])")
# Words that tie the number after them to payload fields; see ``level_values``.
_LEVEL_KEYWORD = re.compile(
    r"\b(?:(?P<label>T\d+)"
    r"|(?P<rr>R:R|R/R|reward[- /](?:to[- /])?risk|risk[- /](?:to[- /])?reward)"
    r"|(?P<stop>stop(?:[- ]loss)?(?:es|s)?|invalidat\w*)"
    r"|(?P<entry>entr(?:y|ies))"
    r"|(?P<target>(?:price )?targets?))\b",
    re.IGNORECASE,
)
_MAX_BINDING_WORDS = 3
_RANGE_JOIN = re.compile(r"\s*(?:-|\u2013|\u2014|to|and|through)\s*\$?", re.IGNORECASE)
_SHARES_UNIT = re.compile(r"\s*shares?\b", re.IGNORECASE)
_OTHER_UNIT = re.compile(
    r"\s*(?:%|percent\b|[Rx]\b"
    r"|-?\s?(?:sessions?|days?|bars?|weeks?|months?|years?)\b)",
    re.IGNORECASE,
)
_URL = re.compile(
    r"https?://[^\s)\]]+|www\.[^\s)\]]+"
    r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|gov|edu|co|ai|news)\b",
    re.IGNORECASE,
)
_ATTRIBUTION = re.compile(
    r"\b(?i:according to|reported by|citing|per|source:)\s+(?i:the\s+)?"
    r"([A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*)*)"
)
EXTERNAL_SOURCE_TERMS = (
    "bloomberg",
    "reuters",
    "cnbc",
    "wall street journal",
    "wsj",
    "financial times",
    "barron",
    "marketwatch",
    "yahoo",
    "morningstar",
    "factset",
    "refinitiv",
    "s&p global",
    "zacks",
    "seeking alpha",
    "motley fool",
    "benzinga",
    "edgar",
    "sec filing",
    "10-k",
    "10-q",
    "8-k",
    "13f",
    "press release",
    "twitter",
    "reddit",
    "news report",
    "newsletter",
)
# Attribution patterns that cite external analysts without generic collisions.
# Matches forms like "analysts expect", "analyst rating", "consensus", etc.
_ANALYST_ATTRIBUTION = re.compile(
    r"\banalysts?\s+(?:expect|estimate|rating|upgrade|downgrade|project|forecast)\b"
    r"|\bconsensus\b",
    re.IGNORECASE,
)
_CALL_MENTION = re.compile(
    r"\b(BUY_CALL|SELL_CALL|NO_TRADE|DATA_REJECTED)\b|\b(buy|sell)[ _-]call\b",
    re.IGNORECASE,
)
_CONFIDENCE_WORD = r"(low|lower|medium|moderate|high|higher)"
_CONFIDENCE_MENTION = re.compile(
    rf"\b{_CONFIDENCE_WORD}[- ]confidence\b"
    rf"|\bconfidence(?: label)?(?: is| of| at|:)?\s+{_CONFIDENCE_WORD}\b",
    re.IGNORECASE,
)
_PROHIBITED = re.compile(
    r"\bguarantee(?:s|d)?\b|\brisk[- ]free\b|\bcan(?:no|')t lose\b|\bsure thing\b"
    r"|\bno[- ]brainer\b|\bcertain(?:ly)? to\b"
    r"|\b(?:place|submit|send|stage)\s+(?:an?\s+|the\s+)?orders?\b"
    r"|\bbuy now\b|\b(?:sell|go) short\b|\bshort (?:the|this) stock\b",
    re.IGNORECASE,
)


class ExplanationInvariantError(RuntimeError):
    """An explanation tried to change a field the engine owns."""

    error_code = "AI_EXPLANATION_INVARIANT_VIOLATED"
    retryable = False


# --- Job contract -----------------------------------------------------------


def explanation_request_key(platform_account_id: str, run_id: str) -> str:
    return f"{platform_account_id}:explain:{run_id}"


def explanation_job(
    *,
    platform_account_id: str,
    requested_by_user_id: str,
    run_id: str,
    trace_id: str,
    correlation_id: str | None = None,
    environment: str = "worker",
) -> dict[str, Any]:
    """Worker envelope for one explanation; the request key deduplicates it."""

    request_key = explanation_request_key(platform_account_id, run_id)
    job_id = f"job-explain-{hashlib.sha256(request_key.encode()).hexdigest()[:16]}"
    context = {
        "platform_account_id": platform_account_id,
        "requested_by_user_id": requested_by_user_id,
        "trace_id": trace_id,
        "correlation_id": correlation_id or trace_id,
        "environment": environment,
    }
    return {
        "schema_version": 1,
        "attempts": 0,
        "id": job_id,
        "job_id": job_id,
        "job_name": AI_GENERATION_JOB_NAME,
        "queue_name": AI_GENERATION_QUEUE,
        **context,
        "context": context,
        "request_key": request_key,
        "payload": {
            "prompt": EXPLANATION_PROMPT_KIND,
            "input": {"run_id": run_id},
        },
    }


# --- Verified input ---------------------------------------------------------


def explanation_input(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The verified payload the provider sees: levels, labels, roles, sources."""

    selected: dict[str, Any] = {}
    for name in _INPUT_FIELDS:
        if name not in payload:
            continue
        value = copy.deepcopy(payload[name])
        if name == "sources":
            value = [
                {key: source.get(key) for key in _SOURCE_FIELDS}
                for source in value or ()
                if isinstance(source, Mapping)
            ]
        elif name == "agent_outputs":
            value = [
                record
                for record in value or ()
                if isinstance(record, Mapping)
                and record.get("role") != EXPLANATION_ROLE
            ]
        elif name == "size_hint" and isinstance(value, dict):
            for key in _PRIVATE_SIZE_FIELDS:
                value.pop(key, None)
            for cap in value.get("caps") or ():
                if isinstance(cap, dict):
                    for key in _PRIVATE_CAP_FIELDS:
                        cap.pop(key, None)
        selected[name] = value
    return selected


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def explanation_input_hash(payload: Mapping[str, Any]) -> str:
    return sha256_hex(canonical_json(explanation_input(payload)))


def explanation_skip_reason(payload: Mapping[str, Any]) -> str | None:
    """Why a payload gets no explanation, or ``None`` when it can have one."""

    verification = payload.get("verification")
    if not isinstance(verification, Mapping) or verification.get("status") != "PASS":
        return "AI_EXPLANATION_UNVERIFIED_PAYLOAD"
    if payload.get("final_call") == "DATA_REJECTED":
        return "AI_EXPLANATION_UNVERIFIED_PAYLOAD"
    if ACCEPTED in explanation_record(payload).get("reason_codes", ()):
        return "AI_EXPLANATION_ALREADY_APPLIED"
    return None


def explanation_record(payload: Mapping[str, Any]) -> dict[str, Any]:
    for record in payload.get("agent_outputs") or ():
        if isinstance(record, Mapping) and record.get("role") == EXPLANATION_ROLE:
            return dict(record)
    return {}


# --- Output validation ------------------------------------------------------


@dataclass(frozen=True)
class ExplanationStatement:
    text: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class ExplanationOutput:
    thesis: tuple[ExplanationStatement, ...]
    contrary_thesis: tuple[ExplanationStatement, ...]
    risks: tuple[ExplanationStatement, ...]

    def statement_count(self) -> int:
        return len(self.thesis) + len(self.contrary_thesis) + len(self.risks)


@dataclass(frozen=True)
class ExplanationValidation:
    accepted: bool
    output: ExplanationOutput | None
    parsed: dict[str, Any] | None
    reason_code: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class _Tokens:
    dates: frozenset[str]
    times: frozenset[str]
    numbers: frozenset[Decimal]

    @property
    def magnitudes(self) -> frozenset[Decimal]:
        return frozenset(abs(number) for number in self.numbers)


@dataclass(frozen=True)
class _Number:
    """A number in text; ``signed`` when written with an explicit sign."""

    value: Decimal
    signed: bool
    start: int
    end: int
    text: str


def validate_explanation_output(
    text: str, verified_input: Mapping[str, Any]
) -> ExplanationValidation:
    """Accept provider text only when every check passes against the input."""

    parsed = _parse(text)
    if parsed is None:
        return ExplanationValidation(False, None, None, NOT_JSON, "output is not JSON")
    output, problem = _schema(parsed)
    if output is None:
        return ExplanationValidation(False, None, parsed, SCHEMA_INVALID, problem)

    allowed = payload_tokens(verified_input)
    levels = level_values(verified_input)
    vocabulary = source_vocabulary(verified_input)
    citations = allowed_citations(verified_input)
    final_call = str(verified_input.get("final_call") or "")
    confidence = verified_input.get("confidence_label")
    for location, statement in _statements(output):
        checks = (
            (NUMBER_NOT_IN_PAYLOAD, _unknown_numbers(statement.text, allowed)),
            (NUMBER_MISATTRIBUTED, _misattributed_numbers(statement.text, levels)),
            (
                SOURCE_NOT_IN_PAYLOAD,
                _unknown_sources(statement, vocabulary, citations),
            ),
            (CALL_MISMATCH, _call_mismatch(statement.text, final_call)),
            (CONFIDENCE_MISMATCH, _confidence_mismatch(statement.text, confidence)),
            (PROHIBITED_LANGUAGE, _prohibited(statement.text)),
        )
        for code, found in checks:
            if found:
                return ExplanationValidation(
                    False, None, parsed, code, f"{location}: {found}"
                )
    return ExplanationValidation(True, output, parsed)


def payload_tokens(value: Any) -> _Tokens:
    """Dates, times, and numbers anywhere in the verified input."""

    dates: set[str] = set()
    times: set[str] = set()
    numbers: set[Decimal] = set()
    for item in _leaves(value):
        if isinstance(item, bool) or item is None:
            continue
        if isinstance(item, int | float):
            number = _quantize(str(item))
            if number is not None:
                numbers.add(number)
        elif isinstance(item, str):
            found = text_tokens(item)
            dates.update(found.dates)
            times.update(found.times)
            numbers.update(found.numbers)
            # Indicator windows named in identifiers, such as ``sma_20``.
            numbers.update(
                number
                for number in map(_quantize, _WINDOW.findall(item))
                if number is not None
            )
    return _Tokens(frozenset(dates), frozenset(times), frozenset(numbers))


def text_tokens(text: str) -> _Tokens:
    dates, times, remaining = _mask_dates_and_times(text)
    numbers = {number.value for number in _numbers(remaining)}
    return _Tokens(frozenset(dates), frozenset(times), frozenset(numbers))


def level_values(verified_input: Mapping[str, Any]) -> dict[str, frozenset[Decimal]]:
    """Numbers a statement may tie to each level word, from the payload fields.

    Keys are ``entry``, ``stop`` (also invalidation), ``target``, each target
    label such as ``T1``, ``rr`` (reward/risk), and ``shares``. Numbers the
    payload's own text ties to a level word count for that level too.
    """

    groups: dict[str, set[Decimal]] = {}

    def add(group: str, value: Any) -> None:
        groups.setdefault(group, set()).update(_numeric_leaves(value))

    add("entry", verified_input.get("entry_zone"))
    trigger = verified_input.get("trigger")
    if isinstance(trigger, Mapping):
        add("entry", trigger.get("level"))
    add("stop", verified_input.get("stop_loss"))
    add("stop", verified_input.get("invalidation"))
    for name in ("risk_reward", "size_hint"):
        section = verified_input.get(name)
        if not isinstance(section, Mapping):
            continue
        for key, value in section.items():
            target = re.search(r"_t(\d+)$", str(key))
            if key == "entry_price":
                add("entry", value)
            elif key in (
                "invalidation_price",
                "risk_per_share",
                "risk_pct_per_share",
                "downside_pct",
            ):
                add("stop", value)
            elif target:
                add("target", value)
                add(f"T{target.group(1)}", value)
            if str(key).startswith("rr_"):
                add("rr", value)
            if key in ("shares", "risk_based_shares"):
                add("shares", value)
    for index, target in enumerate(verified_input.get("targets") or ()):
        if not isinstance(target, Mapping):
            continue
        label = str(target.get("label") or f"T{index + 1}").upper()
        add("target", target)
        add(label, target)
        for key, value in target.items():
            if "r_multiple" in str(key):
                add("rr", value)
    columns = verified_input.get("ranking_columns")
    if isinstance(columns, Mapping):
        add("rr", columns.get("reward_risk_t1"))
    for item in _leaves(verified_input):
        if isinstance(item, str):
            for group, number in _bound_numbers(item):
                groups.setdefault(group, set()).add(number.value)
    return {group: frozenset(values) for group, values in groups.items()}


def _mask_dates_and_times(text: str) -> tuple[set[str], set[str], str]:
    """Dates and times in ``text``, and the text with them blanked in place."""

    dates: set[str] = set()
    times: set[str] = set()

    def take_date(match: re.Match[str]) -> str:
        dates.add(match.group(0))
        return " " * len(match.group(0))

    def take_time(match: re.Match[str]) -> str:
        times.add(f"{int(match.group(1)):02d}:{match.group(2)}")
        return " " * len(match.group(0))

    return dates, times, _TIME.sub(take_time, _DATE.sub(take_date, text))


def _numbers(text: str) -> list[_Number]:
    found: list[_Number] = []
    for match in _NUMBER.finditer(text):
        value = _quantize(match.group("value").replace(",", ""))
        if value is None:
            continue
        sign = match.group("sign")
        start = match.start()
        if sign and text[:start].rstrip()[-1:].isdigit():
            # A spaced range such as "151.76 - 152.57", not a negative number.
            sign, start = None, match.start("value")
        if sign in ("-", "\u2212"):
            value = -value
        found.append(_Number(value, sign is not None, start, match.end(), match[0]))
    return found


def _bound_numbers(text: str) -> list[tuple[str, _Number]]:
    """Numbers tied to a level word, such as ``Stop at 150.15`` or ``65 shares``.

    A level word binds the first number after it, within a few words and the
    same clause, then any number joined to that one as a range.
    """

    remaining = _mask_dates_and_times(text)[2]
    numbers = _numbers(remaining)
    keywords = list(_LEVEL_KEYWORD.finditer(remaining))
    bound: list[tuple[str, _Number]] = []
    for index, keyword in enumerate(keywords):
        group = _level_group(keyword)
        limit = (
            keywords[index + 1].start() if index + 1 < len(keywords) else len(remaining)
        )
        previous: _Number | None = None
        for number in numbers:
            if number.start < keyword.end():
                continue
            if number.start >= limit:
                break
            if previous is None:
                gap = remaining[keyword.end() : number.start]
                if not _binds(gap):
                    break
            elif not _RANGE_JOIN.fullmatch(remaining[previous.end : number.start]):
                break
            if _SHARES_UNIT.match(remaining, number.end) or _OTHER_UNIT.match(
                remaining, number.end
            ):
                break
            bound.append((group, number))
            previous = number
    bound.extend(
        ("shares", number)
        for number in numbers
        if _SHARES_UNIT.match(remaining, number.end)
    )
    return bound


def _level_group(keyword: re.Match[str]) -> str:
    if keyword.group("label"):
        return keyword.group("label").upper()
    return next(
        name
        for name in ("rr", "stop", "entry", "target")
        if keyword.group(name) is not None
    )


def _binds(gap: str) -> bool:
    cleaned = gap.replace("$", " ")
    if re.search(r"[,;.!?]", cleaned):
        return False
    return len(re.findall(r"[A-Za-z]+", cleaned)) <= _MAX_BINDING_WORDS


def _numeric_leaves(value: Any) -> set[Decimal]:
    numbers: set[Decimal] = set()
    for item in _leaves(value):
        if isinstance(item, int | float) and not isinstance(item, bool):
            number = _quantize(str(item))
            if number is not None:
                numbers.add(number)
    return numbers


def source_vocabulary(verified_input: Mapping[str, Any]) -> frozenset[str]:
    """Normalized source names the payload carries."""

    names: set[str] = set()
    for source in verified_input.get("sources") or ():
        if isinstance(source, Mapping):
            for key in ("field", "source", "provider", "feed"):
                if isinstance(source.get(key), str):
                    names.add(_normalize(source[key]))
    for record in verified_input.get("agent_outputs") or ():
        if isinstance(record, Mapping):
            names.add(_normalize(str(record.get("role", ""))))
            for key in record.get("data_as_of") or {}:
                names.update(_normalize(part) for part in str(key).split("_"))
                names.add(_normalize(str(key)))
    event = verified_input.get("event_check")
    if isinstance(event, Mapping) and isinstance(event.get("source"), str):
        names.add(_normalize(event["source"]))
    names.update(_normalize(name) for name in _owned_source_names(names))
    names.discard("")
    return frozenset(names)


def allowed_citations(verified_input: Mapping[str, Any]) -> frozenset[str]:
    """Names a statement may cite: source fields and names, roles, payload keys."""

    names = {_normalize(key) for key in verified_input}
    for source in verified_input.get("sources") or ():
        if isinstance(source, Mapping):
            for key in ("field", "source", "provider"):
                if isinstance(source.get(key), str):
                    names.add(_normalize(source[key]))
    for record in verified_input.get("agent_outputs") or ():
        if isinstance(record, Mapping):
            names.add(_normalize(str(record.get("role", ""))))
    names.discard("")
    return frozenset(names)


def _parse(text: str) -> dict[str, Any] | None:
    if not isinstance(text, str) or len(text) > MAX_OUTPUT_CHARS:
        return None
    body = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", body, re.DOTALL)
    if fenced:
        body = fenced.group(1)
    try:
        value = json.loads(body, parse_constant=_reject_constant)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _reject_constant(name: str) -> None:
    raise ValueError(f"non-finite constant {name}")


def _schema(parsed: Mapping[str, Any]) -> tuple[ExplanationOutput | None, str]:
    keys = set(parsed)
    if keys != set(OUTPUT_SECTIONS):
        extra = sorted(keys - set(OUTPUT_SECTIONS))
        missing = sorted(set(OUTPUT_SECTIONS) - keys)
        return (
            None,
            f"keys must be {list(OUTPUT_SECTIONS)}; extra {extra}, missing {missing}",
        )
    sections: dict[str, tuple[ExplanationStatement, ...]] = {}
    for section in OUTPUT_SECTIONS:
        items = parsed[section]
        if not isinstance(items, list):
            return None, f"{section} must be a list"
        minimum = _MIN_STATEMENTS[section]
        if not minimum <= len(items) <= MAX_STATEMENTS:
            return None, f"{section} must have {minimum} to {MAX_STATEMENTS} items"
        statements: list[ExplanationStatement] = []
        for index, item in enumerate(items):
            where = f"{section}[{index}]"
            if not isinstance(item, dict) or set(item) != {"text", "sources"}:
                return None, f"{where} must have exactly text and sources"
            text, sources = item["text"], item["sources"]
            if (
                not isinstance(text, str)
                or not text.strip()
                or len(text) > MAX_STATEMENT_CHARS
                or "\n" in text
            ):
                return None, f"{where}.text must be one line within the length limit"
            if (
                not isinstance(sources, list)
                or not 1 <= len(sources) <= MAX_CITATIONS
                or any(
                    not isinstance(name, str) or not name.strip() for name in sources
                )
            ):
                return None, f"{where}.sources must list 1 to {MAX_CITATIONS} names"
            statements.append(
                ExplanationStatement(
                    text.strip(), tuple(name.strip() for name in sources)
                )
            )
        sections[section] = tuple(statements)
    return ExplanationOutput(**sections), ""


def _statements(
    output: ExplanationOutput,
) -> Iterable[tuple[str, ExplanationStatement]]:
    for section in OUTPUT_SECTIONS:
        for index, statement in enumerate(getattr(output, section)):
            yield f"{section}[{index}]", statement


def _unknown_numbers(text: str, allowed: _Tokens) -> str | None:
    dates, times, remaining = _mask_dates_and_times(text)
    for kind, extra in (
        ("date", dates - allowed.dates),
        ("time", times - allowed.times),
    ):
        if extra:
            return f"{kind} {sorted(extra)[0]}"
    magnitudes = allowed.magnitudes
    for number in _numbers(remaining):
        known = allowed.numbers if number.signed else magnitudes
        if number.value not in known:
            return f"number {number.text.strip()}"
    return None


def _misattributed_numbers(
    text: str, levels: Mapping[str, frozenset[Decimal]]
) -> str | None:
    for group, number in _bound_numbers(text):
        values = levels.get(group, frozenset())
        known = values if number.signed else {abs(value) for value in values}
        if number.value not in known:
            return f"number {number.text.strip()} is not a payload {group} value"
    return None


def _unknown_sources(
    statement: ExplanationStatement,
    vocabulary: frozenset[str],
    citations: frozenset[str],
) -> str | None:
    for name in statement.sources:
        if _normalize(name) not in citations:
            return f"cited source {name!r}"
    text = statement.text
    lowered = text.lower()
    link = _URL.search(text)
    if link:
        return f"link {link.group(0)!r}"
    for term in EXTERNAL_SOURCE_TERMS:
        pattern = rf"(?<![\w-]){re.escape(term)}s?(?![\w-])"
        if re.search(pattern, lowered) and _normalize(term) not in vocabulary:
            return f"source {term!r}"
    # Check for analyst attribution patterns separately.
    if _ANALYST_ATTRIBUTION.search(text) and _normalize("analyst") not in vocabulary:
        return "source 'analyst'"
    for match in _ATTRIBUTION.finditer(text):
        name = _normalize(match.group(1))
        if name not in vocabulary and not set(name.split("_")) <= vocabulary:
            return f"attribution {match.group(1)!r}"
    return None


def _call_mismatch(text: str, final_call: str) -> str | None:
    for match in _CALL_MENTION.finditer(text):
        label = (
            match.group(1).upper()
            if match.group(1)
            else f"{match.group(2).upper()}_CALL"
        )
        if label != final_call:
            return f"call {match.group(0)!r} while the call is {final_call}"
    return None


def _confidence_mismatch(text: str, confidence: object) -> str | None:
    for match in _CONFIDENCE_MENTION.finditer(text):
        word = (match.group(1) or match.group(2)).lower()
        if _CONFIDENCE_WORDS[word] != confidence:
            return f"confidence {match.group(0)!r} while the label is {confidence}"
    return None


def _prohibited(text: str) -> str | None:
    match = _PROHIBITED.search(text)
    return f"phrase {match.group(0)!r}" if match else None


def _quantize(value: str) -> Decimal | None:
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    return number.quantize(Decimal(1).scaleb(-PAYLOAD_PRECISION), ROUND_HALF_UP)


def _leaves(value: Any) -> Iterable[Any]:
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from _leaves(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _leaves(item)
    else:
        yield value


def _normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9&]+", "_", name.lower()).strip("_")


def _owned_source_names(names: set[str]) -> tuple[str, ...]:
    """Spoken forms of the payload's source names, such as ``Alpaca`` and ``IEX``."""

    spoken: list[str] = []
    for name in names:
        spoken.extend(part for part in name.split("_") if len(part) > 2)
    return tuple(spoken)


# --- Applying a result ------------------------------------------------------


def apply_explanation(
    payload: Mapping[str, Any],
    record: Mapping[str, Any],
    output: ExplanationOutput | None = None,
) -> dict[str, Any]:
    """Return a copy with the explanation record and, when accepted, its text.

    Only ``trade_thesis``, ``contrary_thesis``, and the explanation role record
    change. A thesis is written only where the template had one. The engine's
    caveat lines open the contrary thesis in engine order, and the AI text
    follows; AI lines that read as an engine caveat are dropped.
    """

    updated = copy.deepcopy(dict(payload))
    if output is not None:
        if updated.get("trade_thesis"):
            updated["trade_thesis"] = [
                statement.text for statement in output.thesis
            ] or list(updated["trade_thesis"])
        updated["contrary_thesis"] = [
            *engine_caveats(updated),
            *(line for _, line in _contrary_lines(output) if not _is_caveat(line)),
        ]
    records = [
        dict(item)
        for item in updated.get("agent_outputs") or ()
        if item.get("role") != EXPLANATION_ROLE
    ]
    records.append(dict(record))
    updated["agent_outputs"] = _ordered(records, payload)
    assert_engine_fields_unchanged(payload, updated)
    return updated


def engine_caveats(payload: Mapping[str, Any]) -> list[str]:
    """The engine's caveat lines in a template ``contrary_thesis``, in order."""

    return [line for line in payload.get("contrary_thesis") or () if _is_caveat(line)]


def caveat_collisions(output: ExplanationOutput) -> tuple[str, ...]:
    """Locations of AI statements that would read as an engine caveat line."""

    return tuple(
        location for location, line in _contrary_lines(output) if _is_caveat(line)
    )


def _contrary_lines(output: ExplanationOutput) -> list[tuple[str, str]]:
    return [
        *(
            (f"contrary_thesis[{index}]", statement.text)
            for index, statement in enumerate(output.contrary_thesis)
        ),
        *(
            (f"risks[{index}]", f"{RISK_PREFIX}{statement.text}")
            for index, statement in enumerate(output.risks)
        ),
    ]


def _is_caveat(line: object) -> bool:
    return isinstance(line, str) and (
        line.startswith(PRESERVED_CONTRARY_PREFIXES)
        or line.endswith(DEMO_LABEL_PATTERN_END)
    )


def assert_engine_fields_unchanged(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> None:
    """Raise unless only explanation text and the explanation record differ.

    The engine's caveat lines are compared by identity against ``before``: they
    must all still be in ``after``'s contrary thesis, in the same order.
    """

    if _engine_view(before) != _engine_view(after):
        raise ExplanationInvariantError(
            "AI explanation changed an engine-owned trade-call field"
        )
    remaining = iter(after.get("contrary_thesis") or ())
    if not all(
        any(line == kept for kept in remaining) for line in engine_caveats(before)
    ):
        raise ExplanationInvariantError(
            "AI explanation removed or reordered an engine caveat line"
        )
    record = explanation_record(after)
    if record and _LABEL_ORDER.get(str(record.get("confidence")), 0) > _LABEL_ORDER.get(
        str(after.get("confidence_label") or "lower"), 0
    ):
        raise ExplanationInvariantError(
            "AI explanation raised confidence above the call's label"
        )


def _engine_view(payload: Mapping[str, Any]) -> dict[str, Any]:
    view = {
        key: value
        for key, value in payload.items()
        if key not in {"trade_thesis", "contrary_thesis", "agent_outputs"}
    }
    view["agent_outputs"] = [
        record
        for record in payload.get("agent_outputs") or ()
        if record.get("role") != EXPLANATION_ROLE
    ]
    view["has_thesis"] = bool(payload.get("trade_thesis"))
    return copy.deepcopy(view)


def _ordered(
    records: list[dict[str, Any]], payload: Mapping[str, Any]
) -> list[dict[str, Any]]:
    order = [item.get("role") for item in payload.get("agent_outputs") or ()]
    if EXPLANATION_ROLE not in order:
        return records
    position = {role: index for index, role in enumerate(order)}
    return sorted(records, key=lambda item: position.get(item["role"], len(order)))


# --- Explanation role records -----------------------------------------------


def accepted_record(
    payload: Mapping[str, Any],
    output: ExplanationOutput,
    *,
    model: str,
    completed_at: str,
    prompt_source_sha: str,
) -> dict[str, Any]:
    dropped = len(caveat_collisions(output))
    return _explanation_record(
        payload,
        "complete",
        (
            f"AI explanation from {model} (prompt sources {prompt_source_sha[:12]}) "
            f"passed schema, number, and source checks against the verified payload: "
            f"{len(output.thesis)} thesis, {len(output.contrary_thesis)} "
            f"contrary-thesis, and {len(output.risks)} risk statements. Levels, "
            "labels, and the call are unchanged."
            + (
                f" {dropped} statement{' was' if dropped == 1 else 's were'} "
                "dropped for repeating engine caveat wording."
                if dropped
                else ""
            )
        ),
        [ACCEPTED, *([CAVEAT_LINE_DROPPED] if dropped else [])],
        ai_as_of=completed_at,
    )


def rejected_record(
    payload: Mapping[str, Any],
    *,
    model: str,
    completed_at: str,
    reason_code: str,
) -> dict[str, Any]:
    return _explanation_record(
        payload,
        "blocked",
        (
            f"AI output from {model} was rejected ({reason_code}); the "
            "deterministic template text is kept."
        ),
        [REJECTED, reason_code, TEMPLATE],
        ai_as_of=completed_at,
    )


def provider_unavailable_record(
    payload: Mapping[str, Any],
    *,
    error_code: str,
) -> dict[str, Any]:
    return _explanation_record(
        payload,
        "conditional",
        (
            f"The AI provider was unavailable ({error_code}); the deterministic "
            "template text is kept."
        ),
        [PROVIDER_UNAVAILABLE, error_code, TEMPLATE],
        missing_inputs=["ai_explanation"],
    )


def not_configured_record(
    payload: Mapping[str, Any],
    *,
    reason_code: str | None = None,
) -> dict[str, Any]:
    thesis = len(payload.get("trade_thesis") or ())
    contrary = len(payload.get("contrary_thesis") or ())
    return _explanation_record(
        payload,
        "complete",
        (
            f"Rendered {thesis} thesis and {contrary} contrary-thesis statements "
            "from deterministic engine outputs; AI explanation is not configured."
        ),
        [TEMPLATE, NOT_CONFIGURED, *([reason_code] if reason_code else [])],
    )


def pending_record(payload: Mapping[str, Any]) -> dict[str, Any]:
    thesis = len(payload.get("trade_thesis") or ())
    contrary = len(payload.get("contrary_thesis") or ())
    return _explanation_record(
        payload,
        "complete",
        (
            f"Rendered {thesis} thesis and {contrary} contrary-thesis statements "
            "from deterministic engine outputs; an AI explanation job is queued."
        ),
        [TEMPLATE, PENDING],
    )


def failed_record(payload: Mapping[str, Any], *, reason_code: str) -> dict[str, Any]:
    return _explanation_record(
        payload,
        "conditional",
        (
            f"The AI explanation was not produced ({reason_code}); the "
            "deterministic template text is kept."
        ),
        [FAILED, reason_code, TEMPLATE],
        missing_inputs=["ai_explanation"],
    )


def mark_explanation_pending(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Mark a call whose explanation job will be queued, before it is persisted.

    Apply only when AI explanations are enabled and the payload can be explained
    (``explanation_skip_reason`` is ``None``); the job's outcome replaces it.
    """

    return apply_explanation(payload, pending_record(payload))


def mark_explanation_failed(
    payload: Mapping[str, Any], reason_code: str
) -> dict[str, Any]:
    """Report an explanation that will not be produced, such as a failed enqueue."""

    return apply_explanation(payload, failed_record(payload, reason_code=reason_code))


def _explanation_record(
    payload: Mapping[str, Any],
    status: RoleStatus,
    summary: str,
    reason_codes: Sequence[str],
    *,
    ai_as_of: str | None = None,
    missing_inputs: Sequence[str] = (),
) -> dict[str, Any]:
    current = explanation_record(payload)
    data_as_of = {
        key: value
        for key, value in (current.get("data_as_of") or {}).items()
        if key != "ai_explanation"
    }
    if ai_as_of is not None:
        data_as_of["ai_explanation"] = ai_as_of
    record = explanation_role_record(
        status=status,
        confidence=_explanation_confidence(payload, current),
        data_as_of=data_as_of,
        summary=summary,
        missing_inputs=missing_inputs,
        reason_codes=reason_codes,
    )
    return apply_diligence(record, None)


def _explanation_confidence(
    payload: Mapping[str, Any], current: Mapping[str, Any]
) -> ConfidenceLabel:
    labels = [
        label
        for label in (current.get("confidence"), payload.get("confidence_label"))
        if label in _LABEL_ORDER
    ]
    if not labels:
        return "lower"
    return min(labels, key=lambda item: _LABEL_ORDER[item])  # type: ignore[return-value]


# --- Finalist diligence -----------------------------------------------------


@dataclass(frozen=True)
class DiligenceClaim:
    text: str
    source_document: str
    source_date: str
    label: ClaimLabel


@dataclass(frozen=True)
class DiligenceFindings:
    """Sourced company research from a filings or fundamentals adapter."""

    source_name: str
    claims: tuple[DiligenceClaim, ...]
    open_questions: tuple[str, ...] = ()
    confidence: ConfidenceLabel | None = None


def diligence_gate(filings_source: object | None) -> DiligenceGate:
    """Diligence runs only when a filings or fundamentals source is connected."""

    return "NOT_CONFIGURED" if filings_source is None else "AVAILABLE"


def apply_diligence(
    record: Mapping[str, Any],
    findings: DiligenceFindings | None,
) -> dict[str, Any]:
    """Fold diligence into a role record; it can only lower confidence.

    Without findings the record carries ``DILIGENCE_NOT_CONFIGURED``. Claims
    without a source document, an ISO date, and a reported, estimated, or
    calculated label are dropped and reported as an open question.
    """

    updated = copy.deepcopy(dict(record))
    codes = [
        code
        for code in updated.get("reason_codes") or ()
        if not code.startswith("DILIGENCE_")
    ]
    if findings is None:
        updated["reason_codes"] = [*codes, DILIGENCE_NOT_CONFIGURED]
        return updated

    cited = [claim for claim in findings.claims if _claim_cited(claim)]
    dropped = len(findings.claims) - len(cited)
    questions = list(updated.get("open_questions") or ())
    questions.extend(question for question in findings.open_questions if question)
    if dropped:
        questions.append(
            f"{dropped} diligence claim{'' if dropped == 1 else 's'} from "
            f"{findings.source_name} lacked a dated source document and were dropped."
        )
        codes.append(DILIGENCE_UNCITED_CLAIMS_DROPPED)
    current = updated.get("confidence")
    if (
        findings.confidence in _LABEL_ORDER
        and current in _LABEL_ORDER
        and _LABEL_ORDER[findings.confidence] < _LABEL_ORDER[current]
    ):
        updated["confidence"] = findings.confidence
        codes.append(DILIGENCE_LOWERED_CONFIDENCE)
    for claim in cited:
        updated.setdefault("data_as_of", {})
        key = f"diligence_{_normalize(findings.source_name)}"
        previous = updated["data_as_of"].get(key)
        if previous is None or claim.source_date > previous[:10]:
            updated["data_as_of"][key] = f"{claim.source_date}T00:00:00Z"
    updated["open_questions"] = questions
    updated["reason_codes"] = [*codes, DILIGENCE_APPLIED]
    return updated


def _claim_cited(claim: DiligenceClaim) -> bool:
    if not claim.text.strip() or not claim.source_document.strip():
        return False
    if claim.label not in ("reported", "estimated", "calculated"):
        return False
    try:
        date.fromisoformat(claim.source_date)
    except (TypeError, ValueError):
        return False
    return True
