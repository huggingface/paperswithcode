"""Synchronize LlamaIndex's living ExtractBench schema-guided extraction leaderboard."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from io import StringIO
from math import isfinite

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_model_matching_service import (
    LeaderboardModel,
    vendor_label_model,
)
from backend.services.leaderboard_sync_catalog import ModelIdentity
from backend.services.live_leaderboard_sync import LeaderboardEntry, LiveLeaderboard

EXTRACTBENCH_CSV_URL = (
    "https://raw.githubusercontent.com/run-llama/ExtractBench/main/leaderboard.csv"
)
EXTRACTBENCH_SOURCE_URL = "https://github.com/run-llama/ExtractBench#leaderboard"
TASK_SLUG = "document-understanding"
DATASET_SLUG = "extractbench"
PRIMARY_METRIC_NAME = "Value F1"
GROUNDING_METRICS = (
    ("Word Grounding F1", "Word_Grounding"),
    ("Page Grounding F1", "Page_Grounding"),
)
REQUIRED_COLUMNS = frozenset(
    {
        "Provider",
        "Category",
        "Overall",
        "Cost_Per_Page",
        *(column for _, column in GROUNDING_METRICS),
    }
)
MIN_EXPECTED_ENTRIES = 30
MAX_EXPECTED_ENTRIES = 400
MIN_REVIEWED_ENTRIES = 20
MODEL_CATEGORIES = frozenset({"Commercial VLM", "OSS"})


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


def arxiv(arxiv_id: str, *, is_open: bool = True) -> PaperIdentity:
    return PaperIdentity(arxiv_id=arxiv_id, is_open=is_open)


_SONNET_5_5 = source("https://www.anthropic.com/claude-sonnet-5-5")
_OPUS_5_5 = source("https://www.anthropic.com/claude-opus-5-5")
_OPUS_4_8 = source("https://www.anthropic.com/news/claude-opus-4-8")
_GPT_6_SOL_LUNA = source("https://openai.com/index/introducing-gpt-6-sol-and-luna/")
_GPT_6_1_SOL = source("https://openai.com/index/introducing-gpt-6-1-sol/")
_GPT_6_1_TERRA = source("https://openai.com/index/introducing-gpt-6-1-terra")
_GPT_5_6 = source("https://openai.com/index/gpt-5-6/")
_GPT_5_5 = source("https://openai.com/index/introducing-gpt-5-5/")
_QWEN_3_5 = source("https://qwen.ai/blog?id=qwen3.5", is_open=True)
_GEMINI_4_HYDROGEN = source(
    "https://blog.google/innovation-and-ai/models-and-research/gemini-models/introducing-gemini-4-hydrogen/"
)
_INTERNVL_3_5 = arxiv("2508.18265")
_GEMMA_4 = arxiv("2607.02770")
_LLAMAEXTRACT = arxiv("2607.29677", is_open=False)

MODEL_PAPER_IDENTITIES: dict[str, PaperIdentity] = {
    "LlamaExtract Agentic Plus": _LLAMAEXTRACT,
    "LlamaExtract Agentic": _LLAMAEXTRACT,
    "LlamaExtract Cost-Effective": _LLAMAEXTRACT,
    "Antigravity CLI (Gemini 4 Hydrogen)": _GEMINI_4_HYDROGEN,
    "Gemini CLI (Gemini 4 Hydrogen)": _GEMINI_4_HYDROGEN,
    "Claude Code (Sonnet 5.5 Evidence)": _SONNET_5_5,
    "Claude Code (Opus 5.5 Evidence)": _OPUS_5_5,
    "Claude Code (Opus 4.8 Evidence)": _OPUS_4_8,
    "Claude Code (Opus 4.8)": _OPUS_4_8,
    "Claude Code (Opus 4.8 No-Evidence)": _OPUS_4_8,
    "Claude Code (Opus 5.5)": _OPUS_5_5,
    "Claude Code (Sonnet 5.5)": _SONNET_5_5,
    "Codex (GPT-5.5 No-Evidence)": _GPT_5_5,
    "Codex (GPT-5.6 Luna)": _GPT_5_6,
    "Codex (GPT-5.6 Sol)": _GPT_5_6,
    "Codex (GPT-5.6 Terra)": _GPT_5_6,
    "Codex (GPT-6 Luna)": _GPT_6_SOL_LUNA,
    "Codex (GPT-6 Sol)": _GPT_6_SOL_LUNA,
    "Codex (GPT-6.1 Sol)": _GPT_6_1_SOL,
    "Codex (GPT-6.1 Terra)": _GPT_6_1_TERRA,
    "LlamaExtract Agentic Plus (Max Effort)": _LLAMAEXTRACT,
    "Codex (GPT-6.1 Sol Evidence)": _GPT_6_1_SOL,
    "Codex (GPT-6.1 Terra Evidence)": _GPT_6_1_TERRA,
    "Codex (GPT-6 Sol Evidence)": _GPT_6_SOL_LUNA,
    "Codex (GPT-6 Luna Evidence)": _GPT_6_SOL_LUNA,
    "Codex (GPT-5.6 Sol Evidence)": _GPT_5_6,
    "Codex (GPT-5.6 Terra Evidence)": _GPT_5_6,
    "Codex (GPT-5.6 Luna Evidence)": _GPT_5_6,
    "Codex (GPT-5.5)": _GPT_5_5,
    "Codex (GPT-5.5 Evidence)": _GPT_5_5,
    "OpenAI GPT-6 Astra": source("https://openai.com/index/gpt-6-astra/"),
    "OpenAI GPT-5.4 Nano": source(
        "https://openai.com/index/introducing-gpt-5-4-mini-and-nano/"
    ),
    "Google Gemini 3.8 Flash": source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/3-8-flash-and-3-8-flash-cyber/"
    ),
    "Google Gemini 3.5 Flash": source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-5/"
    ),
    "DeepSeek V4.1 Flash": arxiv("2609.19969"),
    "GLM-5.3 Flash": source("https://z.ai/blog/glm-5.3-flash", is_open=True),
    "Kimi K3": arxiv("2607.24653"),
    "Qwen3.8 27B": source("https://huggingface.co/Qwen/Qwen3.8-27B", is_open=True),
    "Qwen3.8 Flash Next": source(
        "https://huggingface.co/Qwen/Qwen3.8-Flash-Next", is_open=True
    ),
    "Qwen3.6 35B": source(
        "https://huggingface.co/collections/Qwen/qwen36", is_open=True
    ),
    "Qwen3.5 35B": _QWEN_3_5,
    "Qwen3.5 9B": _QWEN_3_5,
    "Qwen3.5 4B": _QWEN_3_5,
    "Qwen3.5 2B": _QWEN_3_5,
    "Qwen3.5 0.8B": _QWEN_3_5,
    "Gemma4 26B": _GEMMA_4,
    "Gemma4 12B": _GEMMA_4,
    "Gemma4 E4B": _GEMMA_4,
    "Gemma4 E2B": _GEMMA_4,
    "InternVL3.5 8B": _INTERNVL_3_5,
    "InternVL3.5 14B": _INTERNVL_3_5,
    "MiniCPM-V 4.5": arxiv("2509.18154"),
    "Kimi-VL A3B": arxiv("2504.07491"),
    "GLM-4.6V Flash": arxiv("2507.01006"),
    "NuExtract3": source(
        "https://about.nuextract.ai/blog/nuextract-3-release", is_open=True
    ),
    "NuExtract 2.0 8B": source(
        "https://huggingface.co/numind/NuExtract-2.0-8B", is_open=True
    ),
    "Lift Datalab 9B": source("https://huggingface.co/datalab-to/lift", is_open=True),
}

EXCLUDED_PROVIDERS: frozenset[str] = frozenset(
    {
        "Pulse (Effort)",
        "Pulse (Non-effort)",
        "Reducto Deep Extract",
        "Reducto Extract",
        "Reducto Extract (v4)",
        "Extend Extract",
        "Extend (Max Context)",
        "Datalab (Accurate + Balanced)",
        "Datalab Balanced",
        "Datalab Accurate",
        "Datalab Fast",
        "Extend Max Context + Review Agent",
        "Extend Performance + Review Agent",
        "Parseur",
        "KYNEX (GPT-5.4)",
        "KYNEX (GPT-5.5)",
        "KYNEX (GPT-6.1 Sol)",
        "Pi (Tencent Hy4)",
    }
)


@dataclass(frozen=True)
class ExtractBenchEntry:
    provider: str
    category: str
    value_f1: float
    grounding: dict[str, float]
    cost_per_page_usd: float | None

    @property
    def metrics(self) -> dict[str, float]:
        return {PRIMARY_METRIC_NAME: self.value_f1, **self.grounding}


def _leaderboard_model(entry: ExtractBenchEntry) -> LeaderboardModel:
    return vendor_label_model(entry.provider)


def _score(value: str, *, field_name: str, provider: str) -> float:
    try:
        score = float(value.strip())
    except ValueError as exc:
        raise ValueError(
            f"ExtractBench {field_name} is invalid for {provider!r}"
        ) from exc
    if not isfinite(score) or not 0 <= score <= 100:
        raise ValueError(f"ExtractBench {field_name} is outside 0-100 for {provider!r}")
    return score


def _cost(value: str, *, provider: str) -> float | None:
    if not value.strip():
        return None
    try:
        cost = float(value.strip())
    except ValueError as exc:
        raise ValueError(f"ExtractBench cost is invalid for {provider!r}") from exc
    if not isfinite(cost) or cost < 0:
        raise ValueError(f"ExtractBench cost is negative for {provider!r}")
    return cost


def _grounding(raw: dict[str, str], *, provider: str) -> dict[str, float]:
    """Return grounding scores, or none for systems that emit no evidence.

    Upstream writes 0.00 for both grounding columns when a system returns no
    evidence at all; publishing those zeros would rank non-participants last.
    """
    scores = {
        name: _score(raw.get(column) or "", field_name=name, provider=provider)
        for name, column in GROUNDING_METRICS
    }
    return scores if any(scores.values()) else {}


def parse_extractbench_leaderboard(csv_text: str) -> list[ExtractBenchEntry]:
    """Validate the published leaderboard CSV before it can affect rows."""
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise TypeError("ExtractBench response must be non-empty CSV text")
    reader = csv.DictReader(StringIO(csv_text))
    columns = set(reader.fieldnames or ())
    missing = sorted(REQUIRED_COLUMNS - columns)
    if missing:
        raise ValueError(f"ExtractBench CSV is missing columns: {missing!r}")

    entries: list[ExtractBenchEntry] = []
    providers: set[str] = set()
    for raw in reader:
        provider = (raw.get("Provider") or "").strip()
        if not provider or len(provider) > 255 or ";" in provider:
            raise ValueError(f"ExtractBench provider label is invalid: {provider!r}")
        if provider in providers:
            raise ValueError(f"ExtractBench CSV repeats provider {provider!r}")
        providers.add(provider)
        category = (raw.get("Category") or "").strip()
        if not category:
            raise ValueError(f"ExtractBench category is missing for {provider!r}")
        entries.append(
            ExtractBenchEntry(
                provider=provider,
                category=category,
                value_f1=_score(
                    raw.get("Overall") or "", field_name="overall", provider=provider
                ),
                grounding=_grounding(raw, provider=provider),
                cost_per_page_usd=_cost(
                    raw.get("Cost_Per_Page") or "", provider=provider
                ),
            )
        )

    if not MIN_EXPECTED_ENTRIES <= len(entries) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"ExtractBench returned {len(entries)} rows; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )
    return entries


def fetch_extractbench_leaderboard(
    client: httpx.Client | None = None,
) -> list[ExtractBenchEntry]:
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(20, connect=5),
        follow_redirects=True,
        headers={"User-Agent": "paperswithcode-extractbench-sync/1.0"},
    )
    try:
        response = active_client.get(EXTRACTBENCH_CSV_URL)
        response.raise_for_status()
        return parse_extractbench_leaderboard(response.text)
    finally:
        if owned_client:
            active_client.close()


_LEGACY_PROVIDER = re.compile(r" provider=([^;]+);")


def legacy_provider(row: Evaluation) -> str | None:
    match = _LEGACY_PROVIDER.search(row.methodology or "")
    return match[1] if match else None


def leaderboard_entries(
    entries: list[ExtractBenchEntry], board: LiveLeaderboard | None = None
) -> list[LeaderboardEntry]:
    """Reviewed, excluded and model-category rows; extraction services that are
    neither reviewed nor excluded are left out rather than sent to the radar."""
    board = board or BOARD
    published = []
    for entry in entries:
        if (
            entry.provider not in board.identities
            and entry.provider not in board.excluded
            and entry.category not in MODEL_CATEGORIES
        ):
            continue
        cost = (
            f"${entry.cost_per_page_usd:g}/page"
            if entry.cost_per_page_usd is not None
            else "cost not published"
        )
        grounding = (
            "grounding F1 scored on documents with verified box ground truth"
            if entry.grounding
            else "no grounding evidence returned"
        )
        model = _leaderboard_model(entry)
        published.append(
            LeaderboardEntry(
                name=entry.provider,
                value=entry.value_f1,
                detail=(
                    f"value F1 {entry.value_f1:g}, category {entry.category}, "
                    f"{grounding}, {cost}"
                ),
                lab=model.lab,
                match_name=model.name,
                extra_metrics=entry.grounding,
                is_open=entry.category == "OSS",
            )
        )
    return published


def fetch_extractbench(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_extractbench_leaderboard(client))


BOARD = LiveLeaderboard(
    source="ExtractBench",
    provider="extractbench",
    url=EXTRACTBENCH_SOURCE_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=PRIMARY_METRIC_NAME,
    extra_metrics=tuple(name for name, _ in GROUNDING_METRICS),
    identities={
        label: ModelIdentity(
            label,
            arxiv_id=paper.arxiv_id,
            source_url=paper.source_url,
            is_open=paper.is_open,
        )
        for label, paper in MODEL_PAPER_IDENTITIES.items()
    },
    excluded={label: "not a model" for label in EXCLUDED_PROVIDERS},
    min_selected=MIN_REVIEWED_ENTRIES,
    adopt_unmanaged=False,
    effort_in_model_name=True,
    legacy_key=legacy_provider,
    protocol=(
        "Unified value F1 is the unweighted document mean from the official "
        "leaderboard.csv."
    ),
)
