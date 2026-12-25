"""Live board for CoArena's living computer-use agent leaderboard.

CoArena publishes a pairwise-preference Elo per rated model at
https://coarena.ai/api/leaderboard. Exact upstream ids map to reviewed paper
identities; the shared ``LiveLeaderboardSyncService`` publishes the rows.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from math import isfinite
from typing import Any

import httpx

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import (
    LeaderboardEntry,
    LiveLeaderboard,
    fetch_text,
)

COARENA_ENDPOINT = "https://coarena.ai/api/leaderboard"
COARENA_SOURCE_URL = "https://coarena.ai/leaderboard"
DATASET_SLUG = "coarena"
TASK_SLUG = "computer-use-agents"
METRIC_NAME = "Elo (live, external)"
MIN_EXPECTED_ENTRIES = 5
MAX_EXPECTED_ENTRIES = 100
MIN_SELECTED_ENTRIES = 10
VALID_RATING_STATUSES = {"ranked", "provisional", "stable"}
USER_AGENT = "paperswithcode-coarena-sync/1.0"


MODEL_PAPER_IDENTITIES: dict[str, ModelIdentity] = {
    "muse-wonder-1-0": ModelIdentity(
        "Muse Wonder 1.0",
        source_url="https://research.meta.ai/blog/muse-wonder",
        is_open=False,
    ),
    "gemini-4-argon-vertex": ModelIdentity(
        "Gemini 4 Argon",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/gemini-4-argon/"
        ),
        is_open=False,
    ),
    "haiku-5-5": ModelIdentity(
        "Claude Haiku 5.5",
        source_url="https://www.anthropic.com/claude-haiku-5-5",
        is_open=False,
    ),
    "muse-spark-1-3-contributor": ModelIdentity(
        "Muse Spark 1.3",
        source_url="https://research.meta.ai/blog/introducing-muse-spark-1-3",
    ),
    "gemini-3-8-flash": ModelIdentity(
        "Gemini 3.8 Flash",
        source_url="https://blog.google/innovation-and-ai/models-and-research/gemini-models/3-8-flash-and-3-8-flash-cyber/",
        is_open=False,
    ),
    "gpt-6-1-sol": ModelIdentity(
        "GPT-6.1 Sol",
        source_url="https://openai.com/index/introducing-gpt-6-1-sol/",
        is_open=False,
    ),
    "gpt-6-1-terra": ModelIdentity(
        "GPT-6.1 Terra",
        source_url="https://openai.com/index/introducing-gpt-6-1-terra",
        is_open=False,
    ),
    "kimi-k3-1-pro": ModelIdentity(
        "Kimi K3.1 Pro",
        source_url="https://www.kimi.com/blog/kimi-k3-1-pro",
        is_open=True,
    ),
    "opus-5-5": ModelIdentity(
        "Claude Opus 5.5",
        source_url="https://www.anthropic.com/claude-opus-5-5",
        is_open=False,
    ),
    "gpt-6-luna": ModelIdentity(
        "GPT-6 Luna",
        source_url="https://openai.com/index/introducing-gpt-6-sol-and-luna/",
        is_open=False,
    ),
    "gpt-6-sol": ModelIdentity(
        "GPT-6 Sol",
        source_url="https://openai.com/index/introducing-gpt-6-sol-and-luna/",
        is_open=False,
    ),
    "gpt-6-astra": ModelIdentity(
        "GPT-6 Astra", source_url="https://openai.com/index/gpt-6-astra/", is_open=False
    ),
    "fable-5-1": ModelIdentity(
        "Claude Fable 5.1",
        source_url="https://www.anthropic.com/claude-fable-and-mythos-5-1",
        is_open=False,
    ),
    "grok-4-7": ModelIdentity(
        "Grok 4.7", source_url="https://x.ai/news/grok-4-7", is_open=False
    ),
    "sonnet-5-5": ModelIdentity(
        "Claude Sonnet 5.5",
        source_url="https://www.anthropic.com/claude-sonnet-5-5",
        is_open=False,
    ),
    "glm-5-3-flash": ModelIdentity(
        "GLM 5.3 Flash", source_url="https://z.ai/blog/glm-5.3-flash", is_open=True
    ),
    "mimo-v2-6-pro": ModelIdentity(
        "MiMo V2.6 Pro", arxiv_id="2610.11959", is_open=True
    ),
    "fable-5": ModelIdentity(
        "Claude Fable 5",
        source_url="https://www.anthropic.com/news/claude-fable-5-mythos-5",
    ),
    "gemini-3-flash": ModelIdentity(
        "Gemini 3 Flash",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/gemini-3-6-flash-3-5-flash-lite-3-5-flash-cyber/"
        ),
    ),
    "opus-5": ModelIdentity(
        "Claude Opus 5", source_url="https://www.anthropic.com/news/claude-opus-5"
    ),
    "gpt-5-6-sol": ModelIdentity(
        "GPT-5.6 Sol", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "grok-4-6": ModelIdentity("Grok 4.6", source_url="https://x.ai/news/grok-4-6"),
    "qwen3p8-max": ModelIdentity(
        "Qwen3.8-2.4T-A95B", source_url="https://qwen.ai/blog?id=qwen3.8"
    ),
    "gpt-5-6-terra": ModelIdentity(
        "GPT-5.6 Terra", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "gemini-3-7-flash": ModelIdentity(
        "Gemini 3.7 Flash",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/introducing-gemini-3-7-flash/"
        ),
    ),
    "sonnet-5": ModelIdentity(
        "Claude Sonnet 5", source_url="https://www.anthropic.com/news/claude-sonnet-5"
    ),
    "gpt-5-6-luna": ModelIdentity(
        "GPT-5.6 Luna", source_url="https://openai.com/index/gpt-5-6/"
    ),
    "inkling": ModelIdentity(
        "Inkling",
        source_url="https://thinkingmachines.ai/news/introducing-inkling/",
        is_open=True,
    ),
    "haiku-4-5": ModelIdentity(
        "Claude Haiku 4.5", source_url="https://www.anthropic.com/claude/haiku"
    ),
    "kimi-k3": ModelIdentity("Kimi K3", arxiv_id="2607.24653", is_open=True),
    "muse-spark-1-2-contributor": ModelIdentity(
        "Muse Spark 1.2",
        source_url="https://developer.meta.com/ai/resources/blog/build-with-muse-code/",
    ),
    "gemini-3-5-flash": ModelIdentity(
        "Gemini 3.5 Flash",
        source_url=(
            "https://blog.google/innovation-and-ai/models-and-research/"
            "gemini-models/gemini-3-5/"
        ),
    ),
}


@dataclass(frozen=True)
class CoArenaEntry:
    id: str
    name: str
    effort: str | None
    elo: float
    online_elo: float
    rating_basis: str
    rating_status: str
    win_rate: float
    ci: float
    company: str | None


def _finite_number(value: Any, *, field_name: str, model_id: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"CoArena {field_name} is invalid for {model_id}")
    parsed = float(value)
    if not isfinite(parsed):
        raise ValueError(f"CoArena {field_name} is not finite for {model_id}")
    return parsed


def parse_coarena_leaderboard(payload: Any) -> list[CoArenaEntry]:
    """Validate the public response before it can affect persisted rows."""
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        raise TypeError("CoArena response must contain an entries list")
    rows = payload["entries"]
    if not MIN_EXPECTED_ENTRIES <= len(rows) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"CoArena returned {len(rows)} rows; expected "
            f"{MIN_EXPECTED_ENTRIES}-{MAX_EXPECTED_ENTRIES}"
        )

    entries: list[CoArenaEntry] = []
    ids: set[str] = set()
    names: set[str] = set()
    for raw in rows:
        if not isinstance(raw, dict):
            raise TypeError("CoArena entries must be JSON objects")
        if raw.get("rated") is False and raw.get("hasRuns") is False:
            continue
        model_id = raw.get("id")
        name = raw.get("name")
        effort = raw.get("effort")
        company = raw.get("company")
        for field_name, value in (("id", model_id), ("name", name)):
            if not isinstance(value, str) or not value.strip() or len(value) > 255:
                raise ValueError(f"CoArena row has an invalid {field_name}")
        if company is not None and (
            not isinstance(company, str) or not company.strip() or len(company) > 255
        ):
            raise ValueError("CoArena row has an invalid company")
        if model_id in ids or name in names:
            raise ValueError("CoArena response contains duplicate IDs or names")
        if effort is not None and (
            not isinstance(effort, str) or not effort.strip() or len(effort) > 32
        ):
            raise ValueError(f"CoArena effort is invalid for {model_id}")
        if raw.get("rated") is not True or raw.get("hasRuns") is not True:
            raise ValueError(f"CoArena published an unrated entry for {model_id}")
        rating_basis = raw.get("ratingBasis")
        rating_status = raw.get("ratingStatus")
        if rating_basis not in {"bradley_terry", "online_elo"}:
            raise ValueError(f"CoArena rating basis is invalid for {model_id}")
        if rating_status not in VALID_RATING_STATUSES:
            raise ValueError(f"CoArena rating status is invalid for {model_id}")

        elo = _finite_number(raw.get("elo"), field_name="elo", model_id=model_id)
        online_elo = _finite_number(
            raw.get("onlineElo"), field_name="onlineElo", model_id=model_id
        )
        win_rate = _finite_number(
            raw.get("winRate"), field_name="winRate", model_id=model_id
        )
        ci = _finite_number(raw.get("ci"), field_name="ci", model_id=model_id)
        if not 100 <= elo <= 3000 or not 100 <= online_elo <= 3000:
            raise ValueError(f"CoArena Elo is outside accepted bounds for {model_id}")
        if not 0 <= win_rate <= 1 or not 0 <= ci <= 1000:
            raise ValueError(f"CoArena statistics are invalid for {model_id}")

        ids.add(model_id)
        names.add(name)
        entries.append(
            CoArenaEntry(
                id=model_id,
                name=name,
                effort=effort,
                elo=elo,
                online_elo=online_elo,
                rating_basis=rating_basis,
                rating_status=rating_status,
                win_rate=win_rate,
                ci=ci,
                company=company,
            )
        )
    return entries


def leaderboard_entries(entries: list[CoArenaEntry]) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            entry.name,
            entry.elo,
            (
                f"Elo {entry.elo:.1f} (95% CI ±{entry.ci:g}; win rate "
                f"{entry.win_rate:.3f}; {entry.rating_status}, "
                f"{entry.rating_basis.replace('_', '-')} rating)"
            ),
            lab=entry.company or "",
            upstream_id=entry.id,
        )
        for entry in entries
    ]


def fetch_coarena(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    payload = fetch_text(COARENA_ENDPOINT, client, user_agent=USER_AGENT)
    return leaderboard_entries(parse_coarena_leaderboard(json.loads(payload)))


_LEGACY_ID = re.compile(r" upstream_id=([^;]+);")


def legacy_upstream_id(row: Evaluation) -> str | None:
    """Read the upstream id the pre-engine CoArena sync wrote in a methodology."""
    match = _LEGACY_ID.search(row.methodology or "")
    return match and match.group(1)


BOARD = LiveLeaderboard(
    source="CoArena",
    provider="coarena",
    url=COARENA_SOURCE_URL,
    task_slug=TASK_SLUG,
    dataset_slug=DATASET_SLUG,
    metric=METRIC_NAME,
    identities=MODEL_PAPER_IDENTITIES,
    min_selected=MIN_SELECTED_ENTRIES,
    effort_in_model_name=True,
    legacy_key=legacy_upstream_id,
)
