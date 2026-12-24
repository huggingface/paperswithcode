"""Synchronize paper-linked Artificial Analysis text-to-speech quality scores."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any

import httpx
from bs4 import BeautifulSoup

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.artificial_analysis import PaperIdentity
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard

TTS_MODELS_URL = "https://artificialanalysis.ai/text-to-speech/models"
SOURCE_URL_PREFIX = f"{TTS_MODELS_URL}/"
TASK_SLUG = "text-to-speech"
DATASET_SLUG = "artificial-analysis-provider-voice-tts-arena"
METRIC_NAME = "Quality Elo"
MIN_EXPECTED_MODELS = 80
MAX_EXPECTED_MODELS = 200
MIN_SCORED_REVIEWED_MODELS = 10


MODEL_PAPER_IDENTITIES: dict[str, PaperIdentity] = {
    "fish-audio-s2-pro": PaperIdentity(arxiv_id="2603.08823", is_open=True),
    "luna-tts": PaperIdentity(arxiv_id="2608.11593"),
    "openvoice-v2": PaperIdentity(arxiv_id="2312.01479", is_open=True),
    "qwen3-tts-vc-realtime": PaperIdentity(arxiv_id="2601.15621"),
    "qwen3-tts-flash": PaperIdentity(arxiv_id="2601.15621"),
    "raon-speechlm": PaperIdentity(arxiv_id="2605.23912"),
    "step-audio-2.5-tts": PaperIdentity(arxiv_id="2605.23463"),
    "step-audio-editx-mar-2026": PaperIdentity(arxiv_id="2511.03601", is_open=True),
    "styletts-2": PaperIdentity(arxiv_id="2306.07691", is_open=True),
    "vibe-voice-1-5b": PaperIdentity(arxiv_id="2508.19205"),
    "voxtral-tts": PaperIdentity(arxiv_id="2603.25551", is_open=True),
    "wavenet": PaperIdentity(arxiv_id="1609.03499"),
    "xtts-v2": PaperIdentity(arxiv_id="2406.04904", is_open=True),
}


@dataclass(frozen=True)
class ArtificialAnalysisTtsEntry:
    slug: str
    name: str
    quality_elo: float
    is_open: bool


def next_payloads(html: str, source: str = "Artificial Analysis TTS") -> str:
    """Concatenate the Next.js flight chunks a server-rendered page embeds."""
    soup = BeautifulSoup(html, "html.parser")
    chunks: list[str] = []
    prefix = "self.__next_f.push("
    for script in soup.find_all("script"):
        text = script.string or ""
        if not text.startswith(prefix) or not text.endswith(")"):
            continue
        try:
            payload = json.loads(text[len(prefix) : -1])
        except json.JSONDecodeError as exc:
            raise ValueError(f"{source} page has invalid Next data") from exc
        if (
            not isinstance(payload, list)
            or len(payload) < 2
            or not isinstance(payload[1], str)
        ):
            raise TypeError(f"{source} Next payload is malformed")
        chunks.append(payload[1])
    if not chunks:
        raise ValueError(f"{source} page has no Next data")
    return "".join(chunks)


def _model_objects(payload: str) -> dict[str, dict[str, Any]]:
    decoder = json.JSONDecoder()
    models: dict[str, dict[str, Any]] = {}
    position = 0
    marker = re.compile(r'"model"\s*:\s*(?=\{)')
    while True:
        match = marker.search(payload, position)
        if match is None:
            break
        try:
            model, end = decoder.raw_decode(payload, match.end())
        except json.JSONDecodeError as exc:
            raise ValueError(
                "Artificial Analysis TTS page has an invalid model payload"
            ) from exc
        position = end
        if not isinstance(model, dict):
            raise TypeError("Artificial Analysis TTS model payload must be an object")
        slug = model.get("slug")
        url = model.get("url")
        if not isinstance(url, str) or not url.startswith("/text-to-speech/models/"):
            continue
        if not isinstance(slug, str) or not slug or len(slug) > 255:
            raise ValueError("Artificial Analysis TTS model has an invalid slug")
        if url != f"/text-to-speech/models/{slug}":
            raise ValueError(f"Artificial Analysis TTS URL is invalid for {slug}")
        previous = models.get(slug)
        if previous is not None and previous != model:
            raise ValueError(
                f"Artificial Analysis TTS has conflicting payloads for {slug}"
            )
        models[slug] = model
    return models


def parse_artificial_analysis_tts_leaderboard(
    html: str,
) -> list[ArtificialAnalysisTtsEntry]:
    if not isinstance(html, str) or not html.strip():
        raise TypeError("Artificial Analysis TTS response must be non-empty HTML")
    models = _model_objects(next_payloads(html))
    if not MIN_EXPECTED_MODELS <= len(models) <= MAX_EXPECTED_MODELS:
        raise ValueError(
            f"Artificial Analysis TTS returned {len(models)} models; expected "
            f"{MIN_EXPECTED_MODELS}-{MAX_EXPECTED_MODELS}"
        )
    missing = sorted(set(MODEL_PAPER_IDENTITIES) - set(models))
    if missing:
        raise ValueError(
            f"Artificial Analysis TTS is missing reviewed models: {','.join(missing)}"
        )

    entries: list[ArtificialAnalysisTtsEntry] = []
    for slug, identity in MODEL_PAPER_IDENTITIES.items():
        model = models[slug]
        name = model.get("name")
        raw_score = model.get("qualityElo")
        is_open = model.get("isOpenWeights")
        if not isinstance(name, str) or not name or len(name) > 255:
            raise ValueError(f"Artificial Analysis TTS name is invalid for {slug}")
        if raw_score is None:
            continue
        if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
            raise TypeError(
                f"Artificial Analysis TTS Quality Elo is invalid for {slug}"
            )
        score = float(raw_score)
        if not math.isfinite(score) or not 0 <= score <= 3_000:
            raise ValueError(
                f"Artificial Analysis TTS Quality Elo is out of bounds for {slug}"
            )
        if is_open is not None and not isinstance(is_open, bool):
            raise TypeError(
                f"Artificial Analysis TTS open-weights flag is invalid for {slug}"
            )
        entries.append(ArtificialAnalysisTtsEntry(slug, name, score, identity.is_open))
    return entries


def fetch_artificial_analysis_tts_leaderboard(
    client: httpx.Client | None = None,
) -> list[ArtificialAnalysisTtsEntry]:
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(30, connect=5),
        follow_redirects=True,
        headers={"User-Agent": "paperswithcode-artificial-analysis-tts-sync/1.0"},
    )
    try:
        response = active_client.get(TTS_MODELS_URL)
        response.raise_for_status()
        return parse_artificial_analysis_tts_leaderboard(response.text)
    finally:
        if owned_client:
            active_client.close()


def legacy_slug(row: Evaluation) -> str | None:
    source_url = row.source_url or ""
    return (
        source_url.removeprefix(SOURCE_URL_PREFIX)
        if source_url.startswith(SOURCE_URL_PREFIX)
        else None
    )


def leaderboard_entries(
    entries: list[ArtificialAnalysisTtsEntry],
) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            name=entry.name,
            value=entry.quality_elo,
            detail=f"Provider Voice Arena Quality Elo {entry.quality_elo:g}",
            source_url=f"{SOURCE_URL_PREFIX}{entry.slug}",
            upstream_id=entry.slug,
        )
        for entry in entries
    ]


def fetch_tts(client: httpx.Client | None = None) -> list[LeaderboardEntry]:
    return leaderboard_entries(fetch_artificial_analysis_tts_leaderboard(client))


BOARD = LiveLeaderboard(
    source="Artificial Analysis TTS",
    provider="artificial-analysis-tts",
    url=TTS_MODELS_URL,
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
    min_selected=MIN_SCORED_REVIEWED_MODELS,
    adopt_unmanaged=False,
    effort_in_model_name=True,
    legacy_key=legacy_slug,
    protocol="Score is stored exactly as published by Artificial Analysis.",
)
