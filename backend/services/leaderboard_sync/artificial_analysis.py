"""Fetch Artificial Analysis Intelligence and Agentic Index results.

The feed, its parser and the reviewed slug map live here, free of the live
leaderboard engine, because the model release radar reads them too;
``artificial_analysis_board`` publishes them.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx

API_ENDPOINT = "https://artificialanalysis.ai/api/v2/language/models/free"
ARTIFICIAL_ANALYSIS_URL = "https://artificialanalysis.ai/"
SOURCE_URL_PREFIX = f"{ARTIFICIAL_ANALYSIS_URL}models/"
METRIC_NAME = "Score"


MODEL_SLUG_RENAMES = {
    "k2-4b-ph1": "k2-horizon-3-7b",
    "k2-7b-ph2": "k2-horizon-7b",
    "k2-mova-36b-mid5": "k2-horizon-mova-36b-a4b",
    "k-exaone-2-0-0803": "k-exaone-2-0",
}


@dataclass(frozen=True)
class ArtificialAnalysisIndex:
    key: str
    evaluation_key: str
    dataset_slug: str
    task_slug: str
    label: str
    min_expected_models: int
    max_expected_models: int


INDEXES: tuple[ArtificialAnalysisIndex, ...] = (
    ArtificialAnalysisIndex(
        key="intelligence",
        evaluation_key="artificial_analysis_intelligence_index",
        dataset_slug="artificial-analysis-intelligence-index",
        task_slug="language-modeling",
        label="Intelligence Index",
        min_expected_models=50,
        max_expected_models=1_000,
    ),
    ArtificialAnalysisIndex(
        key="agentic",
        evaluation_key="artificial_analysis_agentic_index",
        dataset_slug="artificial-analysis-agentic-index",
        task_slug="agents",
        label="Agentic Index",
        min_expected_models=20,
        max_expected_models=1_000,
    ),
)
INDEXES_BY_KEY = {index.key: index for index in INDEXES}
INTELLIGENCE_INDEX = INDEXES_BY_KEY["intelligence"]
AGENTIC_INDEX = INDEXES_BY_KEY["agentic"]
DATASET_SLUG = INTELLIGENCE_INDEX.dataset_slug
TASK_SLUG = INTELLIGENCE_INDEX.task_slug
MIN_EXPECTED_MODELS = INTELLIGENCE_INDEX.min_expected_models
MAX_EXPECTED_MODELS = INTELLIGENCE_INDEX.max_expected_models
MAX_MISSING_REVIEWED_DIVISOR = 4


@dataclass(frozen=True)
class PaperIdentity:
    """A reviewed introducing paper: an arXiv id or an external source URL."""

    arxiv_id: str | None = None
    source_url: str | None = None
    is_open: bool = False

    @property
    def key(self) -> str:
        return self.arxiv_id or self.source_url or ""


def source(source_url: str, *, is_open: bool = False) -> PaperIdentity:
    return PaperIdentity(source_url=source_url, is_open=is_open)


MODEL_PAPER_IDENTITIES: dict[str, PaperIdentity] = {
    "a-x-k2": source(
        "https://github.com/SKT-AI/A.X-K2/blob/main/A_X_K2_Tech_Report.pdf",
        is_open=True,
    ),
    "claude-4-5-haiku-reasoning": source("https://www.anthropic.com/claude/haiku"),
    "claude-fable-5": source("https://www.anthropic.com/news/claude-fable-5-mythos-5"),
    "claude-opus-5": source("https://www.anthropic.com/news/claude-opus-5"),
    "command-a-plus": source("https://cohere.com/blog/command-a-plus", is_open=True),
    "deepseek-v4-pro": PaperIdentity(arxiv_id="2606.19348", is_open=True),
    "gemini-3-5-flash-lite": source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/"
    ),
    "gemini-3-7-flash": source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-3-7-flash/"
    ),
    "glm-5-2": source("https://z.ai/blog/glm-5.2", is_open=True),
    "gpt-5-6-luna": source("https://openai.com/index/gpt-5-6/"),
    "gpt-5-6-sol": source("https://openai.com/index/gpt-5-6/"),
    "gpt-5-6-terra": source("https://openai.com/index/gpt-5-6/"),
    "gpt-oss-120b": PaperIdentity(arxiv_id="2508.10925", is_open=True),
    "grok-4-6": source("https://x.ai/news/grok-4-6"),
    "inkling": source(
        "https://thinkingmachines.ai/news/introducing-inkling/", is_open=True
    ),
    "gemini-3-1-flash-lite-preview": source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-1-flash-lite/"
    ),
    "gemma-4-31b": PaperIdentity(arxiv_id="2607.02770", is_open=True),
    "granite-4-2-8b": source(
        "https://huggingface.co/blog/ibm-granite/granite-4-2", is_open=True
    ),
    "k-exaone-2-0": PaperIdentity(arxiv_id="2608.04505", is_open=True),
    "kimi-k3": PaperIdentity(arxiv_id="2607.24653", is_open=True),
    "ling-3-1-flash": source(
        "https://developer.ant-ling.com/en/docs/models/ling#ling-31-flash"
    ),
    "mimo-v2-6-flash": PaperIdentity(arxiv_id="2610.11959", is_open=True),
    "mimo-v2-6-pro": PaperIdentity(arxiv_id="2610.11959", is_open=True),
    "minimax-m3": source("https://www.minimax.io/blog/minimax-m3", is_open=True),
    "mistral-medium-3-5": source(
        "https://docs.mistral.ai/models/mistral-medium-3-5-26-04", is_open=True
    ),
    "motif-3": PaperIdentity(arxiv_id="2608.09119", is_open=True),
    "muse-glimmer": PaperIdentity(arxiv_id="2610.24628", is_open=True),
    "muse-spark-1-2": source(
        "https://ai.meta.com/blog/introducing-muse-spark-meta-model-api/"
    ),
    "muse-wonder": source("https://research.meta.ai/blog/muse-wonder"),
    "muse-wonder-full": source("https://research.meta.ai/blog/muse-wonder"),
    "nemotron-3-5-lightning": PaperIdentity(arxiv_id="2610.38095", is_open=True),
    "nvidia-nemotron-3-super-120b-a12b": PaperIdentity(
        arxiv_id="2512.20856", is_open=True
    ),
    "nvidia-nemotron-3-ultra-550b-a55b": PaperIdentity(
        arxiv_id="2606.15007", is_open=True
    ),
    "qwen3-8-max": source("https://qwen.ai/blog?id=qwen3.8"),
    "reflection-beam": PaperIdentity(arxiv_id="2611.26358", is_open=True),
    "solar-open2-250b": PaperIdentity(arxiv_id="2607.20062", is_open=True),
    "tencent-hy4": source(
        "https://www.tencent.com/tencent-launches-hy4-joining-the-ranks-of-the-worlds-leading-open-source-ai-models/",
        is_open=True,
    ),
}


@dataclass(frozen=True)
class ArtificialAnalysisEntry:
    slug: str
    name: str
    scores: dict[str, float]
    release_date: date


@dataclass(frozen=True)
class ArtificialAnalysisLeaderboard:
    index_version: str
    entries: list[ArtificialAnalysisEntry]
    quota_remaining: str | None = None
    quota_limit: str | None = None
    missing_reviewed: list[str] = field(default_factory=list)
    withdrawn_indexes: list[str] = field(default_factory=list)
    unscored: list[str] = field(default_factory=list)


def _parse_score(raw_score: Any, *, slug: str, index: ArtificialAnalysisIndex) -> float:
    if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
        raise TypeError(
            f"Artificial Analysis {index.label} score is invalid for {slug}"
        )
    score = float(raw_score)
    if not math.isfinite(score) or not -100 <= score <= 100:
        raise ValueError(
            f"Artificial Analysis {index.label} score is out of bounds for {slug}"
        )
    return score


def _parse_page(
    payload: Any,
) -> tuple[str, list[ArtificialAnalysisEntry], dict, set[str]]:
    if not isinstance(payload, dict):
        raise TypeError("Artificial Analysis response must be a JSON object")
    version = payload.get("intelligence_index_version")
    pagination = payload.get("pagination")
    rows = payload.get("data")
    if isinstance(version, bool) or not isinstance(version, (str, int, float)):
        raise TypeError("Artificial Analysis response has invalid index version")
    version = str(version).strip()
    if not version:
        raise ValueError("Artificial Analysis response has no index version")
    if not isinstance(pagination, dict) or not isinstance(rows, list):
        raise TypeError("Artificial Analysis response has invalid pagination or data")

    entries: list[ArtificialAnalysisEntry] = []
    listed: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("Artificial Analysis model rows must be objects")
        slug = row.get("slug")
        if isinstance(slug, str):
            listed.add(slug)
        name = row.get("name")
        evaluations = row.get("evaluations")
        scores: dict[str, float] = {}
        for index in INDEXES:
            raw_score = (
                evaluations.get(index.evaluation_key)
                if isinstance(evaluations, dict)
                else None
            )
            if raw_score is None:
                continue
            if not isinstance(slug, str) or not slug or len(slug) > 255:
                raise ValueError("Artificial Analysis row has an invalid slug")
            if not isinstance(name, str) or not name or len(name) > 255:
                raise ValueError(f"Artificial Analysis row {slug} has an invalid name")
            scores[index.key] = _parse_score(raw_score, slug=slug, index=index)
        if not scores:
            continue
        if not isinstance(slug, str) or not slug or len(slug) > 255:
            raise ValueError("Artificial Analysis row has an invalid slug")
        if not isinstance(name, str) or not name or len(name) > 255:
            raise ValueError(f"Artificial Analysis row {slug} has an invalid name")
        try:
            released = date.fromisoformat(row["release_date"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"Artificial Analysis release date is invalid for {slug}"
            ) from exc
        entries.append(ArtificialAnalysisEntry(slug, name, scores, released))
    return version, entries, pagination, listed


def fetch_artificial_analysis_leaderboard(
    *, api_key: str | None = None, client: httpx.Client | None = None
) -> ArtificialAnalysisLeaderboard:
    key = api_key or os.environ.get("ARTIFICIAL_ANALYSIS_API_KEY")
    if not key:
        raise RuntimeError("ARTIFICIAL_ANALYSIS_API_KEY is required")
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(30, connect=5),
        follow_redirects=False,
        headers={"User-Agent": "paperswithcode-artificial-analysis-sync/1.0"},
    )
    try:
        all_entries: list[ArtificialAnalysisEntry] = []
        listed_slugs: set[str] = set()
        version: str | None = None
        page = 1
        while True:
            response = active_client.get(
                API_ENDPOINT,
                headers={"x-api-key": key},
                params={"page": page, "page_size": 200},
            )
            response.raise_for_status()
            quota_remaining = response.headers.get("x-ratelimit-remaining")
            quota_limit = response.headers.get("x-ratelimit-limit")
            page_version, entries, pagination, listed = _parse_page(response.json())
            if version is not None and page_version != version:
                raise ValueError(
                    "Artificial Analysis index version changed during fetch"
                )
            version = page_version
            all_entries.extend(entries)
            listed_slugs |= listed
            has_more = pagination.get("has_more")
            total_pages = pagination.get("total_pages")
            if not isinstance(has_more, bool) or not isinstance(total_pages, int):
                raise TypeError("Artificial Analysis pagination fields are invalid")
            if not has_more:
                if page != total_pages:
                    raise ValueError(
                        "Artificial Analysis pagination ended unexpectedly"
                    )
                break
            if page >= total_pages or total_pages > 20:
                raise ValueError("Artificial Analysis pagination is inconsistent")
            page += 1
    finally:
        if owned_client:
            active_client.close()

    unique_entries: dict[str, ArtificialAnalysisEntry] = {}
    for entry in all_entries:
        previous = unique_entries.get(entry.slug)
        if previous is not None and previous != entry:
            raise ValueError(
                f"Artificial Analysis response contains conflicting model slug: {entry.slug}"
            )
        unique_entries[entry.slug] = entry
    all_entries = list(unique_entries.values())
    missing = sorted(set(MODEL_PAPER_IDENTITIES) - listed_slugs)
    if len(missing) > len(MODEL_PAPER_IDENTITIES) // MAX_MISSING_REVIEWED_DIVISOR:
        raise ValueError(
            "Artificial Analysis is missing reviewed models: " + ",".join(missing)
        )
    withdrawn: list[str] = []
    for index in INDEXES:
        scored = [entry.slug for entry in all_entries if index.key in entry.scores]
        if not scored:
            withdrawn.append(index.key)
            continue
        if not index.min_expected_models <= len(scored) <= index.max_expected_models:
            raise ValueError(
                f"Artificial Analysis {index.label} returned {len(scored)} scored "
                f"models; expected {index.min_expected_models}-{index.max_expected_models}"
            )
    return ArtificialAnalysisLeaderboard(
        version or "unknown",
        all_entries,
        quota_remaining=quota_remaining,
        quota_limit=quota_limit,
        missing_reviewed=missing,
        withdrawn_indexes=withdrawn,
        unscored=sorted(listed_slugs - unique_entries.keys()),
    )
