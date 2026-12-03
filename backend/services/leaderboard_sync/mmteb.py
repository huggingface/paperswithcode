"""Synchronize arXiv-backed MMTEB v2 scores from the official MTEB API."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from math import isfinite
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from backend.models.database import (
    Evaluation,
    HfArtifact,
    Paper,
    PaperHfArtifact,
)
from backend.services.leaderboard_sync.model_matching import (
    LeaderboardModel,
    LeaderboardModelMatcher,
    MatchedModel,
)
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard

BENCHMARK_NAME = "MTEB(Multilingual, v2)"
MMTEB_API_URL = (
    "https://mteb-leaderboard-backend.hf.space/v1/benchmarks/"
    "MTEB%28Multilingual%2C%20v2%29/scores"
)
DATASET_SLUG = "mmteb-v2"
MIN_EXPECTED_ENTRIES = 100
MAX_EXPECTED_ENTRIES = 2_000
MIN_SCORED_ENTRIES = {"overall": 25}
MIN_RESOLVED_ENTRIES = {"overall": 10}

_ARXIV_PATTERNS = (
    re.compile(
        r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5})(?:v[0-9]+)?", re.IGNORECASE
    ),
    re.compile(
        r"\beprint\s*=\s*[{'\"]*\s*([0-9]{4}\.[0-9]{4,5})",
        re.IGNORECASE,
    ),
    re.compile(r"\barXiv\s*:\s*([0-9]{4}\.[0-9]{4,5})", re.IGNORECASE),
)

MODEL_ARXIV_OVERRIDES = {
    "KaLM-Embedding-Gemma3-12B-2511": "2506.20923",
    "e5-mistral-7b-instruct": "2401.00368",
}


@dataclass(frozen=True)
class MmtebLane:
    task_slug: str
    metric_name: str
    api_score_label: str


LANES: dict[str, MmtebLane] = {
    "overall": MmtebLane(
        task_slug="embedding-models",
        metric_name="MMTEB Score",
        api_score_label="meanTask",
    ),
}


@dataclass(frozen=True)
class MmtebEntry:
    model_name: str
    model_url: str
    api_rank: int
    mean_task: float | None
    arxiv_ids: tuple[str, ...]
    total_params: int | None
    is_open: bool
    hf_model_url: str | None
    organization: str = ""

    def score_for(self, lane: MmtebLane) -> float | None:
        return None if self.mean_task is None else self.mean_task * 100


def _optional_score(value: Any, *, field_name: str, model_name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError(f"MMTEB {field_name} is invalid for {model_name}")
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"MMTEB {field_name} is invalid for {model_name}") from exc
    if not isfinite(score) or not -1 <= score <= 1:
        raise ValueError(f"MMTEB {field_name} is out of bounds for {model_name}")
    return score


def _arxiv_ids(citation: Any) -> tuple[str, ...]:
    if not isinstance(citation, str):
        return ()
    ids: set[str] = set()
    for pattern in _ARXIV_PATTERNS:
        ids.update(pattern.findall(citation))
    return tuple(sorted(ids))


def _official_hf_model_url(model_name: str, model_url: Any) -> str | None:
    if not isinstance(model_url, str):
        return None
    parsed = urlsplit(model_url.rstrip("/"))
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.netloc.lower() != "huggingface.co" or len(parts) != 2:
        return None
    if "/".join(parts).lower() != model_name.lower():
        return None
    return f"https://huggingface.co/{'/'.join(parts)}"


def parse_mmteb_leaderboard(payload: Any) -> list[MmtebEntry]:
    """Strictly parse the official MTEB v2 benchmark summary response."""
    if not isinstance(payload, dict):
        raise TypeError("MMTEB API payload must be an object")
    if payload.get("benchmarkName") != BENCHMARK_NAME:
        raise ValueError(
            "MMTEB API benchmark name does not match the configured source"
        )
    aggregations = payload.get("aggregations")
    if not isinstance(aggregations, list) or "mean_task" not in aggregations:
        raise ValueError("MMTEB API aggregations do not match the published contract")
    rows = payload.get("rows")
    if not isinstance(rows, list):
        raise TypeError("MMTEB API rows must be a list")
    if not all(
        isinstance(row, dict) and isinstance(row.get("model"), dict) for row in rows
    ):
        raise TypeError("MMTEB API rows must contain model objects")
    rows = [row for row in rows if not row.get("experiments")]
    if not MIN_EXPECTED_ENTRIES <= len(rows) <= MAX_EXPECTED_ENTRIES:
        raise ValueError(
            f"MMTEB API returned {len(rows)} default rows; expected at least "
            f"{MIN_EXPECTED_ENTRIES} and at most {MAX_EXPECTED_ENTRIES}"
        )

    entries: dict[str, MmtebEntry] = {}
    for row in rows:
        model = row["model"]
        canonical_name = model.get("name")
        if not isinstance(canonical_name, str) or not canonical_name.strip():
            raise ValueError("MMTEB API model names must be non-empty strings")
        organization, _, model_name = canonical_name.rstrip("/").rpartition("/")
        if len(model_name) > 255:
            raise ValueError("MMTEB model names must be at most 255 chars")

        try:
            api_rank = int(row["rank"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"MMTEB API rank is invalid for {model_name}") from exc
        if api_rank < 1:
            raise ValueError(f"MMTEB API rank is invalid for {model_name}")

        total_params_b = model.get("totalParamsB")
        total_params: int | None = None
        if total_params_b is not None:
            if isinstance(total_params_b, bool):
                raise TypeError(f"MMTEB parameter count is invalid for {model_name}")
            try:
                params_b = float(total_params_b)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"MMTEB parameter count is invalid for {model_name}"
                ) from exc
            if not isfinite(params_b) or not 0 <= params_b < 9_000_000_000:
                raise ValueError(
                    f"MMTEB parameter count is out of bounds for {model_name}"
                )
            total_params = round(params_b * 1_000_000_000)

        open_weights = model.get("openWeights")
        if not isinstance(open_weights, bool):
            raise TypeError(f"MMTEB openWeights is invalid for {model_name}")
        model_url = model.get("url") if isinstance(model.get("url"), str) else ""
        entry = MmtebEntry(
            model_name=model_name,
            model_url=model_url,
            api_rank=api_rank,
            mean_task=_optional_score(
                row.get("meanTask"),
                field_name="meanTask",
                model_name=model_name,
            ),
            arxiv_ids=_arxiv_ids(model.get("citation")),
            total_params=total_params,
            is_open=open_weights,
            hf_model_url=_official_hf_model_url(canonical_name, model_url),
            organization=organization,
        )
        previous = entries.get(model_name)
        if previous is not None and entry.mean_task is not None:
            if previous.mean_task is not None:
                raise ValueError(f"MMTEB lists {model_name} twice with scores")
            entries[model_name] = entry
        elif previous is None:
            entries[model_name] = entry
    return list(entries.values())


def fetch_mmteb_leaderboard(
    client: httpx.Client | None = None,
) -> list[MmtebEntry]:
    """Fetch the official pre-aggregated MMTEB v2 summary API."""
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(60, connect=10),
        follow_redirects=True,
        headers={"User-Agent": "paperswithcode-mmteb-sync/1.0"},
    )
    try:
        response = active_client.get(MMTEB_API_URL)
        response.raise_for_status()
        return parse_mmteb_leaderboard(response.json())
    finally:
        if owned_client:
            active_client.close()


def _hf_repo_id(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlsplit(url)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.netloc.lower() != "huggingface.co" or len(parts) != 2:
        return None
    return "/".join(parts)


def _arxiv_papers(
    db: Session, entries: list[MmtebEntry]
) -> tuple[dict[str, Paper], list[str]]:
    """Papers of the entries whose citation names one local arXiv paper.

    Several cited papers are told apart by MODEL_ARXIV_OVERRIDES, then by the
    paper that links the model's Hub repository; entries left ambiguous are
    returned separately and never matched by name.
    """
    all_ids = {arxiv_id for entry in entries for arxiv_id in entry.arxiv_ids}
    papers = (
        db.query(Paper)
        .filter(Paper.arxiv_id.in_(all_ids), Paper.is_latest_version)
        .all()
        if all_ids
        else []
    )
    papers_by_arxiv = {paper.arxiv_id: paper for paper in papers}
    paper_ids = {paper.id for paper in papers}
    repo_ids = {
        repo_id
        for entry in entries
        if (repo_id := _hf_repo_id(entry.hf_model_url)) is not None
    }
    artifact_links: dict[str, set[int]] = {repo_id: set() for repo_id in repo_ids}
    if repo_ids and paper_ids:
        for paper_id, repo_id in (
            db.query(PaperHfArtifact.paper_id, HfArtifact.repo_id)
            .join(HfArtifact, HfArtifact.id == PaperHfArtifact.hf_artifact_id)
            .filter(
                PaperHfArtifact.paper_id.in_(paper_ids),
                HfArtifact.repo_id.in_(repo_ids),
            )
            .all()
        ):
            artifact_links[repo_id].add(paper_id)

    resolved: dict[str, Paper] = {}
    ambiguous: list[str] = []
    for entry in entries:
        candidates = [
            papers_by_arxiv[arxiv_id]
            for arxiv_id in entry.arxiv_ids
            if arxiv_id in papers_by_arxiv
        ]
        if len(candidates) <= 1:
            if candidates:
                resolved[entry.model_name] = candidates[0]
            continue
        override = MODEL_ARXIV_OVERRIDES.get(entry.model_name)
        if override in entry.arxiv_ids and override in papers_by_arxiv:
            resolved[entry.model_name] = papers_by_arxiv[override]
            continue
        model_url = entry.hf_model_url
        linked_ids = artifact_links.get(_hf_repo_id(model_url) or "", set())
        linked = [paper for paper in candidates if paper.id in linked_ids]
        if model_url:
            linked.extend(
                paper
                for paper in candidates
                if model_url in (paper.hf_models or []) and paper not in linked
            )
        if len(linked) == 1:
            resolved[entry.model_name] = linked[0]
        else:
            ambiguous.append(entry.model_name)
    return resolved, ambiguous


def resolver(parsed: list[MmtebEntry]):
    """Resolve unreviewed entries: cited arXiv paper first, then the catalog
    matcher, whose misses become release-radar signals."""
    by_name = {entry.model_name: entry for entry in parsed}

    def resolve(db: Session, entries: list[LeaderboardEntry]) -> dict:
        models = [by_name[entry.key] for entry in entries]
        papers, ambiguous = _arxiv_papers(db, models)
        if len(papers) < MIN_RESOLVED_ENTRIES["overall"]:
            raise RuntimeError(
                f"MMTEB resolved only {len(papers)} arXiv-backed rows; refusing "
                "to replace the managed leaderboard"
            )
        matched: dict[str, MatchedModel] = {}
        for model in models:
            if (paper := papers.get(model.model_name)) is None:
                continue
            matched[model.model_name] = MatchedModel(
                paper.id, model.model_name, model.is_open, model.hf_model_url
            )
            if model.hf_model_url and model.hf_model_url not in (paper.hf_models or []):
                paper.hf_models = [*(paper.hf_models or []), model.hf_model_url]
        unknown = [
            LeaderboardModel(model.model_name, model.organization)
            for model in models
            if model.model_name not in matched and model.model_name not in ambiguous
        ]
        matcher = LeaderboardModelMatcher(
            db,
            provider="mmteb",
            leaderboard_name="MMTEB v2",
            leaderboard_url=MMTEB_API_URL,
        )
        by_catalog = matcher.match(unknown)
        matcher.report_unmatched([m for m in unknown if m.name not in by_catalog])
        for name, match in by_catalog.items():
            matched[name] = MatchedModel(
                match.paper_id,
                match.model_name,
                by_name[name].is_open,
                by_name[name].hf_model_url or match.hf_model_url,
            )
        return matched

    return resolve


def legacy_model_name(row: Evaluation) -> str | None:
    return row.model_name


BOARD = LiveLeaderboard(
    source="MMTEB v2",
    provider="mmteb",
    url=MMTEB_API_URL,
    task_slug=LANES["overall"].task_slug,
    dataset_slug=DATASET_SLUG,
    metric=LANES["overall"].metric_name,
    identities={},
    min_selected=0,
    adopt_unmanaged=False,
    effort_in_model_name=True,
    min_kept_fraction=0.5,
    legacy_key=legacy_model_name,
    protocol=f"{BENCHMARK_NAME} meanTask × 100 from the official MTEB API.",
)


def leaderboard_entries(parsed: list[MmtebEntry]) -> list[LeaderboardEntry]:
    lane = LANES["overall"]
    return [
        LeaderboardEntry(
            name=entry.model_name,
            value=score,
            detail=f"official API Borda rank {entry.api_rank}",
            lab=entry.organization,
            hf_model_url=entry.hf_model_url,
            is_open=entry.is_open,
            num_parameters=entry.total_params,
        )
        for entry in parsed
        if (score := entry.score_for(lane)) is not None
    ]


def fetch_mmteb(
    client: httpx.Client | None = None,
) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
    parsed = fetch_mmteb_leaderboard(client)
    entries = leaderboard_entries(parsed)
    if len(entries) < MIN_SCORED_ENTRIES["overall"]:
        raise RuntimeError(
            f"MMTEB returned only {len(entries)} scored rows; refusing to update"
        )
    return [(replace(BOARD, resolve=resolver(parsed)), entries)]
