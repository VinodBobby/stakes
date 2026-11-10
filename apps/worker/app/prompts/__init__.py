"""Prompt assets vendored from the skills repository and the prompts built on them.

Each asset carries a header naming its source path and the commit SHA of the
skills repository ``main`` branch it was copied from. The system prompt is the
fixed explanation rules, the vendored methodology, and the output schema; its
hash and the source SHA are stored with every AI artifact.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from stakes_market_signals.explanation import (
    EXPLANATION_OUTPUT_SCHEMA,
    PAYLOAD_PRECISION,
    canonical_json,
    sha256_hex,
)

PROMPTS_DIR = Path(__file__).resolve().parent
SKILLS_REPOSITORY = "https://github.com/VinodBobby/skills"
EXPLANATION_ASSETS = ("stock_scanner_analyst.md", "trade_plan_method.md")
DILIGENCE_ASSETS = ("equity_research.md",)
_HEADER = re.compile(r"\A<!--\n(?P<fields>.*?)\n-->\n", re.DOTALL)
_SHA = re.compile(r"[0-9a-f]{40}")


class PromptAssetError(RuntimeError):
    error_code = "AI_PROMPT_ASSET_INVALID"
    retryable = False


@dataclass(frozen=True)
class PromptAsset:
    name: str
    source_repository: str
    source_path: str
    source_sha: str
    body: str


@dataclass(frozen=True)
class SystemPrompt:
    text: str
    prompt_hash: str
    source_sha: str
    assets: tuple[str, ...]


def load_asset(name: str) -> PromptAsset:
    text = (PROMPTS_DIR / name).read_text(encoding="utf-8")
    header = _HEADER.match(text)
    if header is None:
        raise PromptAssetError(f"{name} has no source header")
    fields = dict(
        line.split(": ", 1)
        for line in header.group("fields").splitlines()
        if ": " in line
    )
    sha = fields.get("source_sha", "")
    if (
        fields.get("source_repository") != SKILLS_REPOSITORY
        or fields.get("source_ref") != "main"
        or not fields.get("source_path")
        or not _SHA.fullmatch(sha)
    ):
        raise PromptAssetError(f"{name} header must name the skills main commit")
    return PromptAsset(
        name=name,
        source_repository=fields["source_repository"],
        source_path=fields["source_path"],
        source_sha=sha,
        body=text[header.end() :].strip(),
    )


def _source_sha(assets: tuple[PromptAsset, ...]) -> str:
    shas = {asset.source_sha for asset in assets}
    if len(shas) != 1:
        raise PromptAssetError("Prompt assets come from different skills commits")
    return shas.pop()


EXPLANATION_RULES = f"""\
You write the explanation for a verified Stakes trade call. The deterministic
engine has already computed every level, label, and the final call, and a
verifier has checked them. You explain; you never decide.

Rules:
1. Use only the verified payload in the user message. Do not add prices, facts,
   events, news, or company information that the payload does not contain.
2. Never propose, change, or recompute the entry zone, stop, targets, size,
   reward/risk, labels, or the final call. Restate the final call and the
   confidence label exactly as the payload gives them, or do not mention them.
3. Every number you write must appear in the payload. Copy it as written, or
   rounded to {PAYLOAD_PRECISION} decimals. Do not compute new numbers, convert
   units, abbreviate (no "k", "m", or "bn"), or spell numbers as words. Write
   dates as YYYY-MM-DD exactly as the payload gives them.
4. Each statement lists in "sources" the payload names that support it: a
   source "field" or "source" from the payload's sources, a role name from
   agent_outputs, or a top-level payload key such as entry_zone or stop_loss.
   Do not mention any publisher, website, filing, analyst, or other source the
   payload does not carry.
5. The thesis says why the setup qualifies. The contrary thesis says what would
   prove it wrong. Risks name what could go wrong in execution or data: gaps,
   liquidity, data feed limits, missing checks, and event exposure. Use the
   payload's missing_inputs and role open_questions.
6. Stakes is long-only stock and cash. SELL_CALL means reduce or move to cash.
   Never suggest short selling, options, margin, or placing an order.
7. This is general research, not personalized advice. Do not promise returns or
   imply certainty.
8. The methodology below describes how an analyst works. Where it conflicts
   with these rules, these rules win.
9. Reply with one JSON object only, matching this JSON Schema:
"""


def explanation_system_prompt() -> SystemPrompt:
    return _system_prompt(EXPLANATION_ASSETS, EXPLANATION_RULES)


@cache
def _system_prompt(names: tuple[str, ...], rules: str) -> SystemPrompt:
    assets = tuple(load_asset(name) for name in names)
    sections = [
        rules + json.dumps(EXPLANATION_OUTPUT_SCHEMA, indent=2, sort_keys=True),
        *(
            f"## Methodology: {asset.source_path} @ {asset.source_sha}\n\n{asset.body}"
            for asset in assets
        ),
    ]
    text = "\n\n".join(sections) + "\n"
    return SystemPrompt(
        text=text,
        prompt_hash=sha256_hex(text),
        source_sha=_source_sha(assets),
        assets=tuple(asset.source_path for asset in assets),
    )


def explanation_user_prompt(verified_input: dict[str, object]) -> str:
    return "Verified trade-call payload (JSON):\n" + canonical_json(verified_input)
