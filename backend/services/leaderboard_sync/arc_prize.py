"""Synchronize paper-linked results from the three ARC Prize leaderboards.

Each version is a board on the live leaderboard engine that keeps one row per
paper or release: the strongest configuration mapped to it, unless a
hand-imported row on that paper already scores at least as well.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from math import isfinite
from typing import Any

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard

ARC_PRIZE_SOURCE_URL = "https://arcprize.org/leaderboard"
TASK_SLUG = "reasoning"
MIN_REVIEWED = {"v1": 10, "v2": 10, "v3": 3}
LEGACY_METHODOLOGY_PREFIX = "Strongest verified configuration for this paper/release"
MODEL_TYPES = frozenset({"CoT", "Base LLM"})
COMPETITION_RESULTS_PREFIXES = (
    "/competitions/",
    "https://www.kaggle.com/competitions/",
)
_CONFIG_SUFFIX = re.compile(
    r"\s*\((?=[^)])(?:thinking|reasoning)?,?\s*"
    r"(?:\d+k|none|minimal|low|medium|high|xhigh|max)?\)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VersionConfig:
    version: str
    endpoint: str
    upstream_dataset_id: str
    dataset_name: str
    dataset_slug: str
    metric_name: str
    min_entries: int
    max_entries: int


VERSION_CONFIGS: dict[str, VersionConfig] = {
    "v1": VersionConfig(
        version="v1",
        endpoint="https://arcprize.org/media/data/leaderboard/v1.json",
        upstream_dataset_id="v1_Semi_Private",
        dataset_name="ARC-AGI-1",
        dataset_slug="arc-agi",
        metric_name="Accuracy",
        min_entries=100,
        max_entries=400,
    ),
    "v2": VersionConfig(
        version="v2",
        endpoint="https://arcprize.org/media/data/leaderboard/v2.json",
        upstream_dataset_id="v2_Semi_Private",
        dataset_name="ARC-AGI-2",
        dataset_slug="arc-agi-2",
        metric_name="Accuracy",
        min_entries=100,
        max_entries=400,
    ),
    "v3": VersionConfig(
        version="v3",
        endpoint="https://arcprize.org/media/data/leaderboard/v3.json",
        upstream_dataset_id="v3_Semi_Private",
        dataset_name="ARC-AGI-3",
        dataset_slug="arc-agi-3",
        metric_name="RHAE",
        min_entries=5,
        max_entries=400,
    ),
}


@dataclass(frozen=True)
class PaperIdentity:
    arxiv_id: str | None = None
    source_url: str | None = None
    is_open: bool = False
    hf_model_url: str | None = None

    def __post_init__(self) -> None:
        if (self.arxiv_id is None) == (self.source_url is None):
            raise ValueError("PaperIdentity requires exactly one stable identity")

    @property
    def key(self) -> str:
        return (
            f"arxiv:{self.arxiv_id}" if self.arxiv_id else f"source:{self.source_url}"
        )


def _source(url: str, *, is_open: bool = False, hf: str | None = None) -> PaperIdentity:
    return PaperIdentity(source_url=url, is_open=is_open, hf_model_url=hf)


def _arxiv(
    arxiv_id: str, *, is_open: bool = True, hf: str | None = None
) -> PaperIdentity:
    return PaperIdentity(arxiv_id=arxiv_id, is_open=is_open, hf_model_url=hf)


SELECTOR_PAPER_IDENTITIES: dict[str, PaperIdentity] = {
    "group:anthropic-claude-opus-5-5": _source(
        "https://www.anthropic.com/claude-opus-5-5"
    ),
    "group:anthropic-claude-haiku-5-5": _source(
        "https://www.anthropic.com/claude-haiku-5-5"
    ),
    "group:anthropic-claude-sonnet-5-5": _source(
        "https://www.anthropic.com/claude-sonnet-5-5"
    ),
    "group:anthropic-claude-fable-5-1": _source(
        "https://www.anthropic.com/claude-fable-and-mythos-5-1"
    ),
    "group:openai-gpt-6-1-sol": _source(
        "https://openai.com/index/introducing-gpt-6-1-sol/"
    ),
    "group:openai-gpt-6-astra": _source("https://openai.com/index/gpt-6-astra/"),
    "group:openai-gpt-6-sol": _source(
        "https://openai.com/index/introducing-gpt-6-sol-and-luna/"
    ),
    "group:openai-gpt-6-luna": _source(
        "https://openai.com/index/introducing-gpt-6-sol-and-luna/"
    ),
    "group:google-gemini-4-argon": _source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-4-argon/"
    ),
    "group:google-gemini-3-8-flash": _source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/3-8-flash-and-3-8-flash-cyber/"
    ),
    "group:deepseek-v4-1-flash": _arxiv(
        "2609.19969", hf="https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash"
    ),
    "group:deepseek-v4-1-flash-1017": _arxiv(
        "2609.19969", hf="https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1017"
    ),
    "group:zai-glm-5-3-flash": _source(
        "https://z.ai/blog/glm-5.3-flash",
        is_open=True,
        hf="https://huggingface.co/zai-org/GLM-5.3-Flash",
    ),
    "group:anthropic-claude-fable-5": _source(
        "https://www.anthropic.com/news/claude-fable-5-mythos-5"
    ),
    "group:google-gemini-3-1-pro-preview": _source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-1-pro/"
    ),
    "model:gemini-3-1-pro-preview": _source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-1-pro/"
    ),
    "group:openai-gpt-5-6-sol": _source("https://openai.com/index/gpt-5-6/"),
    "group:openai-gpt-5-6-terra": _source("https://openai.com/index/gpt-5-6/"),
    "group:openai-gpt-5-6-luna": _source("https://openai.com/index/gpt-5-6/"),
    "group:openai-gpt-5-6-luna-2026-07-30": _source(
        "https://openai.com/index/gpt-5-6/"
    ),
    "group:gpt-5-5-2026-04-22-thinking": _source(
        "https://openai.com/index/introducing-gpt-5-5/"
    ),
    "group:gpt-5-5-pro-2026-04-23-thinking": _source(
        "https://openai.com/index/introducing-gpt-5-5/"
    ),
    "group:openai-gpt-5-5-2026-04-23-thinking": _source(
        "https://openai.com/index/introducing-gpt-5-5/"
    ),
    "model:gemini_3_deep_think_022026": _source(
        "https://blog.google/products-and-platforms/products/gemini/gemini-3"
    ),
    "group:gemini-3-deep-think-preview": _source(
        "https://blog.google/products-and-platforms/products/gemini/gemini-3"
    ),
    "group:moonshot-kimi-k3": _arxiv(
        "2607.24653", hf="https://huggingface.co/moonshotai/Kimi-K3"
    ),
    "group:claude-opus-4-6-thinking": _source(
        "https://www.anthropic.com/news/claude-opus-4-6"
    ),
    "group:anthropic-opus-4-6-max-effort": _source(
        "https://www.anthropic.com/news/claude-opus-4-6"
    ),
    "group:claude-4-7": _source("https://www.anthropic.com/news/claude-opus-4-7"),
    "group:anthropic-opus-4-7": _source(
        "https://www.anthropic.com/news/claude-opus-4-7"
    ),
    "group:anthropic-opus-4-8": _source(
        "https://www.anthropic.com/news/claude-opus-4-8"
    ),
    "group:anthropic-claude-opus-5": _source(
        "https://www.anthropic.com/news/claude-opus-5"
    ),
    "group:gemini-3-5-flash": _source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-5/"
    ),
    "group:gemini-3-5-flash-lite": _source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/"
    ),
    "group:gemini-3-6-flash": _source(
        "https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/"
    ),
    "group:deepseek-v4-flash-0731": _arxiv(
        "2606.19348", hf="https://huggingface.co/deepseek-ai/DeepSeek-V4-Flash-0731"
    ),
    "group:deepseek-v4-pro-0813": _arxiv(
        "2606.19348", hf="https://huggingface.co/deepseek-ai/DeepSeek-V4-Pro-0813"
    ),
    "group:alibaba-qwen3-8-27b": _source(
        "https://huggingface.co/Qwen/Qwen3.8-27B",
        is_open=True,
        hf="https://huggingface.co/Qwen/Qwen3.8-27B",
    ),
    "group:xai-grok-4-6": _source("https://x.ai/news/grok-4-6"),
    "group:xai-grok-4-5": _source("https://x.ai/news/grok-4-5"),
    "group:claude-sonnet-4-6": _source(
        "https://www.anthropic.com/news/claude-sonnet-4-6"
    ),
    "group:opus-4-5-thinking": _source(
        "https://www.anthropic.com/news/claude-opus-4-5"
    ),
    "model:thinky-inkling": _source(
        "https://thinkingmachines.ai/news/introducing-inkling/",
        is_open=True,
        hf="https://huggingface.co/thinkingmachines/inkling",
    ),
    "model:glm-5.2": _source(
        "https://z.ai/blog/glm-5.2",
        is_open=True,
        hf="https://huggingface.co/zai-org/GLM-5.2",
    ),
    "model:gpt-5-pro-2025-10-06": _arxiv("2601.03267", is_open=False),
    "model:kimi-k2.5": _arxiv(
        "2602.02276", hf="https://huggingface.co/moonshotai/Kimi-K2.5"
    ),
    "group:gpt-5-4-mini-reasoning": _source(
        "https://openai.com/index/introducing-gpt-5-4-mini-and-nano/"
    ),
    "group:gpt-5-4-nano-reasoning": _source(
        "https://openai.com/index/introducing-gpt-5-4-mini-and-nano/"
    ),
    "group:claude-sonnet-4-5-20250929": _source(
        "https://www.anthropic.com/news/claude-sonnet-4-5"
    ),
    "model:minimax-m2.5": _source(
        "https://huggingface.co/MiniMaxAI/MiniMax-M2.5",
        is_open=True,
        hf="https://huggingface.co/MiniMaxAI/MiniMax-M2.5",
    ),
    "group:o3": _source("https://openai.com/index/introducing-o3-and-o4-mini/"),
    "group:o3-pro": _source("https://openai.com/index/introducing-o3-and-o4-mini/"),
    "group:o4-mini": _source("https://openai.com/index/introducing-o3-and-o4-mini/"),
    "model:deepseek-v3.2": _arxiv("2512.02556"),
    "model:ARChitects": _arxiv("2412.04604"),
    "group:gemini-2-5-pro-2025-06-17-thinking": _arxiv("2507.06261", is_open=False),
    "group:claude-sonnet-4-20250514-thinking": _source(
        "https://www.anthropic.com/news/claude-4"
    ),
    "group:claude-opus-4-20250514-thinking": _source(
        "https://www.anthropic.com/news/claude-4"
    ),
    "model:trm-2025-10-07": _arxiv("2510.04871"),
    "group:Claude_3_7_thinking": _source(
        "https://www.anthropic.com/news/claude-3-7-sonnet"
    ),
    "model:NVARC_2025": _arxiv("2601.10904"),
    "model:R1": _arxiv(
        "2501.12948", hf="https://huggingface.co/deepseek-ai/DeepSeek-R1"
    ),
    "model:deepseek_r1_0528-openrouter": _arxiv(
        "2501.12948", hf="https://huggingface.co/deepseek-ai/DeepSeek-R1"
    ),
    "model:qwen3-235b-a22b-instruct-2507": _arxiv("2505.09388"),
    "model:magistral-medium-2506-thinking": _arxiv("2506.10910", is_open=False),
    "model:magistral-medium-2506-nonthinking": _arxiv("2506.10910", is_open=False),
    "group:Llama 4": _source(
        "https://ai.meta.com/blog/llama-4-multimodal-intelligence/", is_open=True
    ),
    "group:gpt-5-4": _source("https://openai.com/index/introducing-gpt-5-4/"),
    "group:gpt-5-4-pro": _source("https://openai.com/index/introducing-gpt-5-4/"),
    "group:openai-gpt-5-4-2026-03-05-thinking": _source(
        "https://openai.com/index/introducing-gpt-5-4/"
    ),
    "group:gpt-5-2-2025-12-11-thinking": _source(
        "https://openai.com/index/introducing-gpt-5-2/"
    ),
    "group:gpt-5-2-pro-2025-12-11-thinking": _source(
        "https://openai.com/index/introducing-gpt-5-2/"
    ),
    "group:thinky-inkling-small": _source(
        "https://huggingface.co/thinkingmachines/Inkling-Small",
        is_open=True,
        hf="https://huggingface.co/thinkingmachines/Inkling-Small",
    ),
}


@dataclass(frozen=True)
class ArcPrizeEntry:
    version: str
    model_id: str
    model_group: str | None
    model_name: str
    score: float
    results_url: str | None
    model_type: str | None = None
    provider: str | None = None


@dataclass(frozen=True)
class ArcPrizeSnapshot:
    version: str
    generated_at: datetime
    entries: tuple[ArcPrizeEntry, ...]


def _required_text(raw: dict[str, Any], field_name: str) -> str:
    value = raw.get(field_name)
    if not isinstance(value, str) or not value.strip() or len(value) > 255:
        raise ValueError(f"ARC Prize row has an invalid {field_name}")
    return value


def _optional_text(raw: dict[str, Any], field_name: str) -> str | None:
    value = raw.get(field_name) or None
    if value is not None and (not isinstance(value, str) or len(value) > 255):
        raise ValueError(f"ARC Prize row has an invalid {field_name}")
    return value


def parse_arc_prize_leaderboard(
    payload: Any, config: VersionConfig
) -> ArcPrizeSnapshot:
    """Strictly validate one public ARC Prize leaderboard response."""
    if not isinstance(payload, dict) or payload.get("version") != config.version:
        raise ValueError(f"ARC Prize response is not {config.version}")
    generated_raw = payload.get("generatedAt")
    if not isinstance(generated_raw, str):
        raise TypeError("ARC Prize response has no generatedAt timestamp")
    try:
        generated_at = datetime.fromisoformat(generated_raw)
    except ValueError as exc:
        raise ValueError("ARC Prize generatedAt timestamp is invalid") from exc
    if generated_at.tzinfo is None:
        raise ValueError("ARC Prize generatedAt timestamp must include a timezone")

    rows = payload.get("evaluations")
    if not isinstance(rows, list):
        raise TypeError("ARC Prize response must contain an evaluations list")
    if not config.min_entries <= len(rows) <= config.max_entries:
        raise ValueError(
            f"ARC Prize {config.version} returned {len(rows)} rows; expected "
            f"{config.min_entries}-{config.max_entries}"
        )

    entries: list[ArcPrizeEntry] = []
    model_ids: dict[str, tuple[Any, ...]] = {}
    for raw in rows:
        if not isinstance(raw, dict):
            raise TypeError("ARC Prize evaluations must be JSON objects")
        model_id = _required_text(raw, "modelId")
        model_name = _required_text(raw, "modelDisplayName")
        results_url = raw.get("resultsUrl") or None
        if results_url is not None and (
            not isinstance(results_url, str)
            or not results_url.startswith(("/results/", *COMPETITION_RESULTS_PREFIXES))
        ):
            raise ValueError(f"ARC Prize resultsUrl is invalid for {model_id}")
        if results_url is not None and results_url.startswith(
            COMPETITION_RESULTS_PREFIXES
        ):
            continue
        if raw.get("datasetId") != config.upstream_dataset_id:
            raise ValueError(f"ARC Prize datasetId is invalid for {model_id}")
        if raw.get("datasetDisplayName") != config.dataset_name:
            raise ValueError(f"ARC Prize datasetDisplayName is invalid for {model_id}")
        group = raw.get("modelGroup") or None
        if group is not None and (
            not isinstance(group, str) or not group.strip() or len(group) > 255
        ):
            raise ValueError(f"ARC Prize modelGroup is invalid for {model_id}")
        score_raw = raw.get("score")
        if isinstance(score_raw, bool) or not isinstance(score_raw, (int, float)):
            raise TypeError(f"ARC Prize score is invalid for {model_id}")
        score = float(score_raw)
        if not isfinite(score) or not 0 <= score <= 1:
            raise ValueError(f"ARC Prize score is outside 0-1 for {model_id}")
        if not isinstance(raw.get("display"), bool):
            raise TypeError(f"ARC Prize display flag is invalid for {model_id}")
        signature = (group, model_name, score, results_url, raw["display"])
        previous = model_ids.get(model_id)
        if previous is not None:
            if previous == signature:
                continue
            raise ValueError(
                f"ARC Prize response contains conflicting duplicate modelId {model_id}"
            )
        model_ids[model_id] = signature
        if not raw["display"]:
            continue
        entries.append(
            ArcPrizeEntry(
                version=config.version,
                model_id=model_id,
                model_group=group,
                model_name=model_name,
                score=score * 100,
                results_url=results_url,
                model_type=_optional_text(raw, "modelType"),
                provider=_optional_text(raw, "providerDisplayName"),
            )
        )
    return ArcPrizeSnapshot(
        config.version, generated_at.astimezone(UTC), tuple(entries)
    )


def fetch_arc_prize_leaderboards(
    client: httpx.Client | None = None,
) -> list[ArcPrizeSnapshot]:
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(20, connect=5),
        follow_redirects=False,
        headers={"User-Agent": "paperswithcode-arc-prize-sync/1.0"},
    )
    try:
        snapshots = []
        for config in VERSION_CONFIGS.values():
            response = active_client.get(config.endpoint)
            response.raise_for_status()
            snapshots.append(parse_arc_prize_leaderboard(response.json(), config))
        return snapshots
    finally:
        if owned_client:
            active_client.close()


def _entry_identity(entry: ArcPrizeEntry) -> PaperIdentity | None:
    if entry.model_group:
        identity = SELECTOR_PAPER_IDENTITIES.get(f"group:{entry.model_group}")
        if identity:
            return identity
    return SELECTOR_PAPER_IDENTITIES.get(f"model:{entry.model_id}")


def _model_name(entry: ArcPrizeEntry) -> str | None:
    """The model an unreviewed row evaluates, or None for a system.

    Provider-adapter harness runs, refinement and synthesis systems, Kaggle
    entries and human panels are not one model, so they are never matched.
    """
    if entry.model_type not in MODEL_TYPES or entry.model_id.endswith(
        "provider-adapter"
    ):
        return None
    return _CONFIG_SUFFIX.sub("", entry.model_name)


_LEGACY_UPSTREAM_ID = re.compile(r" upstream_model_id=([^;]+);")


def legacy_upstream_id(row: Evaluation) -> str | None:
    match = _LEGACY_UPSTREAM_ID.search(row.methodology or "")
    return match[1] if match else None


REVIEWED_IDENTITIES = {
    selector: ModelIdentity(
        selector,
        arxiv_id=identity.arxiv_id,
        source_url=identity.source_url,
        is_open=identity.is_open,
        hf_model_url=identity.hf_model_url,
    )
    for selector, identity in SELECTOR_PAPER_IDENTITIES.items()
}

BOARDS: dict[str, LiveLeaderboard] = {
    version: LiveLeaderboard(
        source="ARC Prize",
        provider="arc-prize",
        url=ARC_PRIZE_SOURCE_URL,
        task_slug=TASK_SLUG,
        dataset_slug=config.dataset_slug,
        metric=config.metric_name,
        identities=REVIEWED_IDENTITIES,
        min_selected=MIN_REVIEWED[version],
        adopt_unmanaged=False,
        effort_in_model_name=True,
        row_per_paper=True,
        yield_to_unmanaged=True,
        legacy_prefixes=(LEGACY_METHODOLOGY_PREFIX,),
        legacy_key=legacy_upstream_id,
        protocol=(
            f"{config.dataset_name} semi-private set; the strongest mapped "
            "configuration of each release."
        ),
    )
    for version, config in VERSION_CONFIGS.items()
}


def leaderboard_board(
    snapshot: ArcPrizeSnapshot,
) -> tuple[LiveLeaderboard, list[LeaderboardEntry]]:
    """One version's board for this fetch.

    Reviewed identities are looked up by model group, then model id, and keyed
    by model id; entries that are systems rather than one model are excluded.
    """
    config = VERSION_CONFIGS[snapshot.version]
    identities: dict[str, ModelIdentity] = {}
    excluded: dict[str, str] = {}
    entries: list[LeaderboardEntry] = []
    for entry in snapshot.entries:
        if (identity := _entry_identity(entry)) is not None:
            identities[entry.model_id] = ModelIdentity(
                entry.model_name,
                arxiv_id=identity.arxiv_id,
                source_url=identity.source_url,
                is_open=identity.is_open,
                hf_model_url=identity.hf_model_url,
            )
        elif _model_name(entry) is None:
            excluded[entry.model_id] = "not a single model"
        entries.append(
            LeaderboardEntry(
                name=entry.model_name,
                value=entry.score,
                detail=f"{config.dataset_name} {config.metric_name} {entry.score:g}%",
                lab=entry.provider or "",
                source_url=(
                    f"https://arcprize.org{entry.results_url}"
                    if entry.results_url
                    else ARC_PRIZE_SOURCE_URL
                ),
                evaluated_on=snapshot.generated_at.date(),
                upstream_id=entry.model_id,
                match_name=_model_name(entry),
            )
        )
    board = replace(BOARDS[snapshot.version], identities=identities, excluded=excluded)
    return board, entries


def fetch_arc_prize(
    client: httpx.Client | None = None,
) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
    return [
        leaderboard_board(snapshot) for snapshot in fetch_arc_prize_leaderboards(client)
    ]
