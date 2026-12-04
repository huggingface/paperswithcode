"""Synchronize the Artificial Analysis Decision Index board.

The Data API has no Decision Index field, so the scores come from the
server-rendered evaluation page. Fetching it costs no API quota.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.artificial_analysis import PaperIdentity, source
from backend.services.leaderboard_sync.artificial_analysis_tts import next_payloads
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    fetch_text,
)

DECISION_INDEX_URL = (
    "https://artificialanalysis.ai/evaluations/artificial-analysis-decision-index"
)
TASK_SLUG = "decision-making"
DATASET_SLUG = "artificial-analysis-decision-index"
METRIC_NAME = "Score"
INDEX_VERSION = "v2.1"
USER_AGENT = "paperswithcode-artificial-analysis-sync/1.0"
KIND_SOURCE_PREFIXES = {
    "decisionModel": "https://artificialanalysis.ai/decision-models/",
    "llm": "https://artificialanalysis.ai/models/",
}
MIN_EXPECTED_DECISION_MODELS = 10
MAX_EXPECTED_CONTESTANTS = 200
_EFFORT_SUFFIX = re.compile(
    r"\s*\((?:max|xhigh|high|medium|low|minimal)\)\s*$", re.IGNORECASE
)

DREX_REPORT = PaperIdentity(arxiv_id="2611.07854", is_open=True)
CLAUDE_HAIKU_5_5 = source("https://www.anthropic.com/claude-haiku-5-5")
GPT_6_LUNA = source("https://openai.com/index/introducing-gpt-6-sol-and-luna/")
MODEL_PAPER_IDENTITIES: dict[str, PaperIdentity] = {
    "anthropic_claude-haiku-5-5": CLAUDE_HAIKU_5_5,
    "anthropic_claude-haiku-5-5-low": CLAUDE_HAIKU_5_5,
    "google-ai-studio_gemini-decision-1": source(
        "https://blog.google/innovation-and-ai/technology/developers-tools/gemini-decisions-api/"
    ),
    "nace_drex-max-v1-1": PaperIdentity(arxiv_id="2611.07854"),
    "nace_drex-v2-0": DREX_REPORT,
    "openai_gpt-6-luna": GPT_6_LUNA,
    "openai_gpt-6-luna-low": GPT_6_LUNA,
}


@dataclass(frozen=True)
class DecisionIndexEntry:
    slug: str
    name: str
    kind: str
    lab: str
    score: float

    @property
    def source_url(self) -> str:
        return KIND_SOURCE_PREFIXES[self.kind] + self.slug.split("_", 1)[1]


@dataclass(frozen=True)
class DecisionIndexLeaderboard:
    version: str
    entries: list[DecisionIndexEntry]


_INDEX_NAME = re.compile(
    r'"name"\s*:\s*"Artificial Analysis Decision Index (v\d+(?:\.\d+)*)"'
)
_INDEX_HEADING = re.compile(
    r'"h1"\s*,\s*null\s*,\s*\{[^{}]*?"children"\s*:\s*'
    r'"Artificial Analysis Decision Index (v\d+(?:\.\d+)*)"'
)


def _index_version(payload: str) -> str:
    versions = set(_INDEX_NAME.findall(payload)) | set(_INDEX_HEADING.findall(payload))
    if not versions:
        raise ValueError("Artificial Analysis Decision Index version is missing")
    if len(versions) > 1:
        raise ValueError(
            "Artificial Analysis Decision Index names several versions: "
            + ",".join(sorted(versions))
        )
    return versions.pop()


def _contestants(payload: str) -> list[Any]:
    starts = [m.end() for m in re.finditer(r'"contestants"\s*:\s*(?=\[)', payload)]
    if len(starts) != 1:
        raise ValueError(
            f"Artificial Analysis Decision Index has {len(starts)} contestant lists"
        )
    contestants, _ = json.JSONDecoder().raw_decode(payload, starts[0])
    return contestants


def _entry(raw: Any) -> DecisionIndexEntry:
    if not isinstance(raw, dict):
        raise TypeError("Artificial Analysis Decision Index contestant is malformed")
    slug = raw.get("contestantSlug")
    name, kind, lab = (raw.get(k) for k in ("name", "kind", "creatorName"))
    if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9-]+_[a-z0-9.-]+", slug):
        raise ValueError(f"Artificial Analysis Decision Index slug is invalid: {slug}")
    if kind not in KIND_SOURCE_PREFIXES:
        raise ValueError(f"Artificial Analysis Decision Index kind is invalid: {kind}")
    for value in (name, lab):
        if not isinstance(value, str) or not value.strip() or len(value) > 255:
            raise ValueError(f"Artificial Analysis Decision Index {slug} is unnamed")
    score = raw.get("indexScore")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        raise TypeError(f"Artificial Analysis Decision Index score is invalid: {slug}")
    if not math.isfinite(score) or not 0 <= score <= 100:
        raise ValueError(
            f"Artificial Analysis Decision Index score is out of bounds: {slug}"
        )
    return DecisionIndexEntry(slug, name.strip(), kind, lab.strip(), float(score))


def parse_decision_index_leaderboard(html: str) -> DecisionIndexLeaderboard:
    payload = next_payloads(html, "Artificial Analysis Decision Index")
    version = _index_version(payload)
    if version != INDEX_VERSION:
        raise ValueError(
            f"Artificial Analysis Decision Index is {version}, not {INDEX_VERSION}; "
            "review the new methodology before syncing"
        )
    entries = [_entry(raw) for raw in _contestants(payload)]
    if len({entry.slug for entry in entries}) != len(entries):
        raise ValueError("Artificial Analysis Decision Index repeats a contestant")
    decision_models = sum(1 for entry in entries if entry.kind == "decisionModel")
    if (
        decision_models < MIN_EXPECTED_DECISION_MODELS
        or len(entries) > MAX_EXPECTED_CONTESTANTS
    ):
        raise ValueError(
            f"Artificial Analysis Decision Index returned {decision_models} decision "
            f"models of {len(entries)} contestants"
        )
    missing = sorted(set(MODEL_PAPER_IDENTITIES) - {entry.slug for entry in entries})
    if missing:
        raise ValueError(
            "Artificial Analysis Decision Index is missing reviewed models: "
            + ",".join(missing)
        )
    return DecisionIndexLeaderboard(version, entries)


def fetch_decision_index_leaderboard(
    client: httpx.Client | None = None,
) -> DecisionIndexLeaderboard:
    html = fetch_text(DECISION_INDEX_URL, client, user_agent=USER_AGENT)
    return parse_decision_index_leaderboard(html)


def leaderboard_entries(
    leaderboard: DecisionIndexLeaderboard,
) -> list[LeaderboardEntry]:
    """Each model's best effort setting, named after that setting.

    Settings collapse before papers are resolved, so a reviewed setting wins
    over an unreviewed one of the same model: a reviewed row is never retired
    in favour of a setting that may not resolve to a paper.
    """

    def rank(entry: DecisionIndexEntry) -> tuple[bool, float]:
        return entry.slug in MODEL_PAPER_IDENTITIES, entry.score

    best: dict[str, DecisionIndexEntry] = {}
    for entry in leaderboard.entries:
        base = _EFFORT_SUFFIX.sub("", entry.name)
        if base not in best or rank(entry) > rank(best[base]):
            best[base] = entry
    return [
        LeaderboardEntry(
            name=entry.name,
            value=entry.score,
            detail=f"Decision Index {leaderboard.version} headline score {entry.score:g}",
            lab=entry.lab,
            source_url=entry.source_url,
            upstream_id=entry.slug,
            match_name=entry.name,
        )
        for entry in best.values()
    ]


def fetch_decision_index(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_decision_index_leaderboard(client))


def legacy_model_name(row: Evaluation) -> str | None:
    """A pre-engine row is named exactly after its upstream entry."""
    return row.model_name


BOARD = LiveLeaderboard(
    source="Artificial Analysis Decision Index",
    provider="artificial-analysis-decision",
    url=DECISION_INDEX_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=METRIC_NAME,
    identities={
        slug: ModelIdentity(
            slug,
            arxiv_id=paper.arxiv_id,
            source_url=paper.source_url,
            is_open=paper.is_open,
        )
        for slug, paper in MODEL_PAPER_IDENTITIES.items()
    },
    min_selected=3,
    adopt_unmanaged=False,
    effort_in_model_name=True,
    keep_row_paper=True,
    legacy_key=legacy_model_name,
    protocol="Score is stored exactly as published.",
)
