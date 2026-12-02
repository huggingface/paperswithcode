"""Synchronize Cognition's living FrontierCode 2.0 leaderboard."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from math import isfinite
from typing import Any

import httpx

from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    fetch_text,
)

FRONTIERCODE_SOURCE_URL = "https://cognition.com/frontiercode"
TASK_SLUG = "coding-agents"
DATASET_SLUG = "frontiercode-2-0"
SCORE = "Score"
PASS_RATE = "Pass Rate"
MIN_EXPECTED_MODELS = 20
MAX_EXPECTED_MODELS = 60
MIN_SELECTED_MODELS = 15
EXPECTED_SUBSET_SIZES = {"main": 132}
USER_AGENT = "paperswithcode-frontiercode-sync/1.0"

HARNESS_NAMES = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "grok-build": "Grok Build",
    "chisel": "Chisel",
    "mini-swe-agent": "MiniSWE-Agent",
    "cursor-cli": "Cursor CLI",
}


MODEL_PAPER_IDENTITIES: dict[str, ModelIdentity] = {
    "Claude Haiku 5.5": ModelIdentity(
        "Claude Haiku 5.5", source_url="https://www.anthropic.com/claude-haiku-5-5"
    ),
    "Claude Opus 5.5": ModelIdentity(
        "Claude Opus 5.5", source_url="https://www.anthropic.com/claude-opus-5-5"
    ),
    "Claude Sonnet 5.5": ModelIdentity(
        "Claude Sonnet 5.5", source_url="https://www.anthropic.com/claude-sonnet-5-5"
    ),
    "GPT-6 Sol": ModelIdentity(
        "GPT-6 Sol",
        source_url="https://openai.com/index/introducing-gpt-6-sol-and-luna/",
    ),
    "GPT-6 Luna": ModelIdentity(
        "GPT-6 Luna",
        source_url="https://openai.com/index/introducing-gpt-6-sol-and-luna/",
    ),
    "GPT-6.1 Sol": ModelIdentity(
        "GPT-6.1 Sol", source_url="https://openai.com/index/introducing-gpt-6-1-sol/"
    ),
    "Grok 4.7": ModelIdentity("Grok 4.7", source_url="https://x.ai/news/grok-4-7"),
    "Claude Fable 5.1": ModelIdentity(
        "Claude Fable 5.1",
        source_url="https://www.anthropic.com/claude-fable-and-mythos-5-1",
    ),
    "DeepSeek V4 Pro 0813": ModelIdentity(
        "DeepSeek V4 Pro 0813", arxiv_id="2606.19348", is_open=True
    ),
    "GLM 5.3": ModelIdentity(
        "GLM-5.3", source_url="https://z.ai/blog/glm-5.3", is_open=True
    ),
    "GLM 5.3 Flash": ModelIdentity(
        "GLM-5.3-Flash", source_url="https://z.ai/blog/glm-5.3-flash", is_open=True
    ),
    "GPT-6 Astra": ModelIdentity(
        "GPT-6 Astra", source_url="https://openai.com/index/gpt-6-astra/"
    ),
    "Gemini 3.8 Flash": ModelIdentity(
        "Gemini 3.8 Flash",
        source_url="https://blog.google/innovation-and-ai/models-and-research/gemini-models/3-8-flash-and-3-8-flash-cyber/",
    ),
    "Nemotron 3 Ultra": ModelIdentity(
        "Nemotron 3 Ultra", arxiv_id="2606.15007", is_open=True
    ),
    "Claude Fable 5": ModelIdentity(
        "Claude Fable 5",
        source_url="https://www.anthropic.com/news/claude-fable-5-mythos-5",
    ),
    "GPT-5.6 Sol": ModelIdentity(
        "GPT-5.6 Sol", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "Claude Opus 4.8": ModelIdentity(
        "Claude Opus 4.8", source_url="https://www.anthropic.com/news/claude-opus-4-8"
    ),
    "GPT-5.5": ModelIdentity(
        "GPT-5.5", source_url="https://openai.com/index/introducing-gpt-5-5/"
    ),
    "Grok 4.5": ModelIdentity("Grok 4.5", source_url="https://x.ai/news/grok-4-5"),
    "Grok 4.6": ModelIdentity("Grok 4.6", source_url="https://x.ai/news/grok-4-6"),
    "Claude Sonnet 5": ModelIdentity(
        "Claude Sonnet 5", source_url="https://www.anthropic.com/news/claude-sonnet-5"
    ),
    "GPT-5.6 Terra": ModelIdentity(
        "GPT-5.6 Terra", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "GPT-5.6 Luna": ModelIdentity(
        "GPT-5.6 Luna", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "SWE-2": ModelIdentity("SWE-2", source_url="https://cognition.com/blog/swe-2"),
    "SWE-1.7": ModelIdentity(
        "SWE-1.7", source_url="https://cognition.com/blog/swe-1-7"
    ),
    "Claude Opus 4.7": ModelIdentity(
        "Claude Opus 4.7", source_url="https://www.anthropic.com/news/claude-opus-4-7"
    ),
    "Kimi K2.7": ModelIdentity(
        "Kimi K2.7",
        source_url="https://huggingface.co/moonshotai/Kimi-K2.7-Code",
        is_open=True,
    ),
    "Composer 2.5": ModelIdentity("Composer 2.5", arxiv_id="2603.24477"),
    "GLM 5.2": ModelIdentity(
        "GLM-5.2", source_url="https://z.ai/blog/glm-5.2", is_open=True
    ),
    "DeepSeek V4 Pro": ModelIdentity(
        "DeepSeek V4 Pro", arxiv_id="2606.19348", is_open=True
    ),
    "MiniMax M3": ModelIdentity(
        "MiniMax M3", source_url="https://www.minimax.io/blog/minimax-m3", is_open=True
    ),
    "Inkling": ModelIdentity(
        "Inkling",
        source_url="https://thinkingmachines.ai/news/introducing-inkling/",
        is_open=True,
    ),
    "Qwen 3.7 Plus": ModelIdentity(
        "Qwen 3.7 Plus", source_url="https://www.qwencloud.com/models/qwen3.7-plus"
    ),
    "Claude Opus 5": ModelIdentity(
        "Claude Opus 5", source_url="https://www.anthropic.com/news/claude-opus-5"
    ),
    "SWE-1.6": ModelIdentity(
        "SWE-1.6", source_url="https://cognition.com/blog/swe-1-6"
    ),
    "Kimi K3": ModelIdentity("Kimi K3", arxiv_id="2607.24653", is_open=True),
    "Gemini 3.6 Flash": ModelIdentity(
        "Gemini 3.6 Flash",
        source_url="https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/",
    ),
    "Gemini 3.7 Flash": ModelIdentity(
        "Gemini 3.7 Flash",
        source_url="https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-3-7-flash/",
    ),
    "GPT-5.4-mini": ModelIdentity(
        "GPT-5.4-mini",
        source_url="https://openai.com/index/introducing-gpt-5-4-mini-and-nano/",
    ),
    "Claude Opus 4.6": ModelIdentity(
        "Claude Opus 4.6", source_url="https://www.anthropic.com/news/claude-opus-4-6"
    ),
    "Claude Sonnet 4.6": ModelIdentity(
        "Claude Sonnet 4.6",
        source_url="https://www.anthropic.com/news/claude-sonnet-4-6",
    ),
    "DeepSeek V4 Flash 0731": ModelIdentity(
        "DeepSeek-V4-Flash-0731", arxiv_id="2606.19348", is_open=True
    ),
    "Mistral 3.5 Medium": ModelIdentity(
        "Mistral 3.5 Medium",
        source_url="https://docs.mistral.ai/models/mistral-medium-3-5-26-04",
        is_open=True,
    ),
    "DeepSeek V4.1 Flash": ModelIdentity(
        "DeepSeek-V4.1-Flash", arxiv_id="2609.19969", is_open=True
    ),
    "Gemini 4 Argon": ModelIdentity(
        "Gemini 4 Argon",
        source_url="https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-4-argon/",
    ),
    "DeepSeek V4.1 Flash 1017": ModelIdentity(
        "DeepSeek-V4.1-Flash-1017", arxiv_id="2609.19969", is_open=True
    ),
    "Muse Wonder 1.0": ModelIdentity(
        "Muse Wonder 1.0", source_url="https://research.meta.ai/blog/muse-wonder"
    ),
}


@dataclass(frozen=True)
class FrontierCodeEntry:
    model: str
    effort: str
    harness: str
    subset: str
    score: float
    pass_rate: float
    lab: str = ""


@dataclass(frozen=True)
class FrontierCodeLeaderboard:
    entries: list[FrontierCodeEntry]


def _finite_rate(value: Any, *, field_name: str, model: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"FrontierCode {field_name} is invalid for {model}")
    parsed = float(value)
    if not isfinite(parsed):
        raise ValueError(f"FrontierCode {field_name} is not finite for {model}")
    if not 0 <= parsed <= 1:
        raise ValueError(f"FrontierCode {field_name} is outside 0-1 for {model}")
    return parsed


_FLIGHT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_PAYLOAD_KEY = '"payload":{"models":'


def leaderboard_payload(html: str) -> dict[str, Any]:
    """Read the leaderboard data the Next.js page streams in its flight chunks."""
    if not isinstance(html, str) or not html.strip():
        raise TypeError("FrontierCode response must be non-empty HTML")
    flight = "".join(json.loads(chunk) for chunk in _FLIGHT_CHUNK.findall(html))
    if flight.count(_PAYLOAD_KEY) != 1:
        raise ValueError(
            f"FrontierCode page has {flight.count(_PAYLOAD_KEY)} leaderboard payloads"
        )
    start = flight.index(_PAYLOAD_KEY) + len('"payload":')
    payload, _ = json.JSONDecoder().raw_decode(flight, start)
    return payload


def parse_frontiercode_leaderboard(revision: Any) -> FrontierCodeLeaderboard:
    if not isinstance(revision, dict):
        raise TypeError("FrontierCode leaderboard payload must be an object")
    models = revision.get("models")
    efforts = revision.get("efforts")
    subsets = revision.get("subsets")
    harnesses = revision.get("harness")
    data = revision.get("data")
    if not all(
        isinstance(value, dict) for value in (efforts, subsets, harnesses, data)
    ):
        raise TypeError("FrontierCode leaderboard metadata is malformed")
    if (
        not isinstance(models, list)
        or not MIN_EXPECTED_MODELS <= len(models) <= MAX_EXPECTED_MODELS
    ):
        count = len(models) if isinstance(models, list) else "invalid"
        raise ValueError(f"FrontierCode returned {count} models")
    if subsets != EXPECTED_SUBSET_SIZES:
        raise ValueError(f"FrontierCode subset sizes changed: {subsets!r}")
    if len(set(models)) != len(models):
        raise ValueError("FrontierCode response contains duplicate models")
    colors = revision.get("colors")
    lab_colors = revision.get("lab_colors")
    if not isinstance(colors, dict) or not isinstance(lab_colors, dict):
        colors, lab_colors = {}, {}
    labs_by_color: dict[str, list[str]] = {}
    for lab, color in lab_colors.items():
        if isinstance(lab, str) and isinstance(color, str):
            labs_by_color.setdefault(color, []).append(lab.strip()[:200])

    entries: list[FrontierCodeEntry] = []
    for model in models:
        if not isinstance(model, str) or not model.strip() or len(model) > 255:
            raise ValueError("FrontierCode response contains an invalid model name")
        model_efforts = efforts.get(model)
        harness = harnesses.get(model)
        model_data = data.get(model)
        if not isinstance(model_efforts, list) or not model_efforts:
            raise ValueError(f"FrontierCode has no efforts for {model}")
        if not isinstance(harness, str) or not harness.strip() or len(harness) > 255:
            raise ValueError(f"FrontierCode has an invalid harness for {model}")
        if not isinstance(model_data, dict):
            raise TypeError(f"FrontierCode has no data for {model}")
        color = colors.get(model)
        labs = labs_by_color.get(color, []) if isinstance(color, str) else []
        lab = labs[0] if len(labs) == 1 else ""
        for effort in model_efforts:
            if not isinstance(effort, str) or not effort.strip() or len(effort) > 32:
                raise ValueError(f"FrontierCode has an invalid effort for {model}")
            effort_data = model_data.get(effort)
            if not isinstance(effort_data, dict):
                raise TypeError(f"FrontierCode has no {effort} data for {model}")
            for subset in EXPECTED_SUBSET_SIZES:
                result = effort_data.get(subset)
                if not isinstance(result, dict):
                    raise TypeError(
                        f"FrontierCode has no {subset} data for {model}/{effort}"
                    )
                entries.append(
                    FrontierCodeEntry(
                        model=model,
                        effort=effort,
                        harness=HARNESS_NAMES.get(harness, harness),
                        subset=subset,
                        score=_finite_rate(
                            result.get("new_score"), field_name="score", model=model
                        ),
                        pass_rate=_finite_rate(
                            result.get("correct"), field_name="pass rate", model=model
                        ),
                        lab=lab,
                    )
                )
    return FrontierCodeLeaderboard(entries=entries)


def fetch_frontiercode_leaderboard(
    client: httpx.Client | None = None,
) -> FrontierCodeLeaderboard:
    html = fetch_text(FRONTIERCODE_SOURCE_URL, client, user_agent=USER_AGENT)
    return parse_frontiercode_leaderboard(leaderboard_payload(html))


def select_best_entries(entries: list[FrontierCodeEntry]) -> list[FrontierCodeEntry]:
    best: dict[tuple[str, str], FrontierCodeEntry] = {}
    for entry in entries:
        key = (entry.model, entry.subset)
        current = best.get(key)
        if current is None or entry.score > current.score:
            best[key] = entry
    return sorted(
        best.values(), key=lambda entry: (entry.subset, -entry.score, entry.model)
    )


def leaderboard_entries(leaderboard: FrontierCodeLeaderboard) -> list[LeaderboardEntry]:
    """Every model's best reasoning effort by score."""
    entries = []
    for entry in select_best_entries(leaderboard.entries):
        score = round(entry.score * 100, 4)
        pass_rate = round(entry.pass_rate * 100, 4)
        entries.append(
            LeaderboardEntry(
                name=entry.model,
                value=score,
                detail=(
                    f"score {score:g}% and pass rate {pass_rate:g}% at its best "
                    f"reasoning effort ({entry.effort})"
                ),
                harness=entry.harness,
                lab=entry.lab,
                extra_metrics={PASS_RATE: pass_rate},
            )
        )
    return entries


def fetch_frontiercode(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_frontiercode_leaderboard(client))


BOARD = LiveLeaderboard(
    source="FrontierCode",
    provider="frontiercode",
    url=FRONTIERCODE_SOURCE_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=SCORE,
    extra_metrics=(PASS_RATE,),
    identities=MODEL_PAPER_IDENTITIES,
    min_selected=MIN_SELECTED_MODELS,
    protocol=(
        f"FrontierCode 2.0 main set, {EXPECTED_SUBSET_SIZES['main']} tasks; score "
        "is a weighted aggregate of maintainer rubric items, and solutions that "
        "fail a blocking criterion score 0."
    ),
)
