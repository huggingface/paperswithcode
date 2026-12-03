"""Synchronize MMEB-v2/v3 scores from the official MMEB Space."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, replace
from datetime import date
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
    PaperProjectPage,
    PaperRepository,
    ProjectPage,
    Repository,
)
from backend.services.leaderboard_sync.model_matching import (
    LeaderboardModel,
    LeaderboardModelMatcher,
    MatchedModel,
    link_owner,
)
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard

MMEB_SPACE_URL = "https://huggingface.co/spaces/TIGER-Lab/MMEB-Leaderboard"
MMEB_CONFIG_URL = "https://tiger-lab-mmeb-leaderboard.hf.space/config"
MIN_EXPECTED_ENTRIES = 50
MAX_EXPECTED_ENTRIES = 500
MIN_RESOLVED_ENTRIES = {"v2": 5, "v3": 5}
TASK_SLUG = "embedding-models"

LANES = {
    "v2": ("mmeb-v2", "MMEB-v2 Score", "Overall-V2"),
    "v3": ("mmeb-v3", "MMEB-v3 Score", "Overall"),
}

V3_HEADERS = (
    "Rank",
    "Models",
    "Size(B)",
    "Date",
    "Overall",
    "Overall-V3🆕",
    "Text-Overall",
    "Audio-Overall",
    "Agent-Overall",
    "Image-Overall",
    "Video-Overall",
    "Visdoc-Overall",
)
V2_HEADERS = (
    "Rank",
    "Models",
    "Size(B)",
    "Date",
    "Overall-V2",
    "Image-Overall(V2)",
    "Video-Overall",
    "Visdoc-Overall",
)

_LINK_PATTERN = re.compile(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE)


@dataclass(frozen=True)
class MmebEntry:
    model_name: str
    model_url: str
    total_params: int | None
    reported_on: date | None
    scores: dict[str, float | None]
    ranks: dict[str, int]
    is_open: bool
    hf_model_url: str | None


def _model_link(value: Any) -> tuple[str, str]:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("MMEB model names must be non-empty strings")
    match = _LINK_PATTERN.fullmatch(value.strip())
    if match:
        return html.unescape(match.group(2)).strip(), html.unescape(match.group(1))
    return html.unescape(value).strip(), ""


def _score(value: Any, *, model_name: str, version: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise TypeError(f"MMEB {version} score is invalid for {model_name}")
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"MMEB {version} score is invalid for {model_name}") from exc
    if not isfinite(score) or not 0 <= score <= 100:
        raise ValueError(f"MMEB {version} score is out of bounds for {model_name}")
    return score


def _params(value: Any, *, model_name: str) -> int | None:
    if value in (None, "", "unknown"):
        return None
    if isinstance(value, bool):
        raise TypeError(f"MMEB parameter count is invalid for {model_name}")
    try:
        billions = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"MMEB parameter count is invalid for {model_name}") from exc
    if not isfinite(billions) or not 0 <= billions < 1_000_000:
        raise ValueError(f"MMEB parameter count is out of bounds for {model_name}")
    return round(billions * 1_000_000_000)


def _reported_on(value: Any) -> date | None:
    if not isinstance(value, str) or value.strip().lower() == "unknown":
        return None
    try:
        year, month, day = (int(part) for part in value.strip().split("-"))
        return date(2000 + year, month, day)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"MMEB reported date is invalid: {value}") from exc


def _hf_model_url(model_url: str) -> str | None:
    parsed = urlsplit(model_url.rstrip("/"))
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.netloc.lower() != "huggingface.co" or len(parts) < 2:
        return None
    if parts[0] in {"datasets", "spaces"}:
        return None
    return f"https://huggingface.co/{parts[0]}/{parts[1]}"


def _is_open(model_url: str, hf_model_url: str | None) -> bool:
    if hf_model_url:
        return True
    host = urlsplit(model_url).netloc.lower()
    return host in {"github.com", "www.github.com"}


def _table(payload: dict[str, Any], headers: tuple[str, ...]) -> list[list[Any]]:
    for component in payload.get("components", []):
        if not isinstance(component, dict) or component.get("type") != "dataframe":
            continue
        value = component.get("props", {}).get("value")
        if isinstance(value, dict) and value.get("headers") == list(headers):
            rows = value.get("data")
            if not isinstance(rows, list):
                raise TypeError("MMEB dataframe rows must be a list")
            if not MIN_EXPECTED_ENTRIES <= len(rows) <= MAX_EXPECTED_ENTRIES:
                raise ValueError(
                    f"MMEB dataframe returned {len(rows)} rows; expected at least "
                    f"{MIN_EXPECTED_ENTRIES} and at most {MAX_EXPECTED_ENTRIES}"
                )
            return rows
    raise ValueError(f"MMEB dataframe headers not found: {headers}")


def _parse_table(
    payload: dict[str, Any], *, version: str, headers: tuple[str, ...], score_key: str
) -> dict[str, MmebEntry]:
    rows = _table(payload, headers)
    score_index = headers.index(score_key)
    parsed: dict[str, MmebEntry] = {}
    for raw in rows:
        if not isinstance(raw, list) or len(raw) != len(headers):
            raise TypeError("MMEB dataframe rows do not match the published headers")
        model_name, model_url = _model_link(raw[1])
        if len(model_name) > 255:
            raise ValueError("MMEB model names must be at most 255 chars")
        try:
            rank = int(
                str(raw[0]).replace("🏆", "1").replace("🥈", "2").replace("🥉", "3")
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"MMEB rank is invalid for {model_name}") from exc
        if rank < 1:
            raise ValueError(f"MMEB rank is invalid for {model_name}")
        if model_name in parsed and parsed[model_name].ranks[version] <= rank:
            continue
        hf_model_url = _hf_model_url(model_url)
        parsed[model_name] = MmebEntry(
            model_name=model_name,
            model_url=model_url,
            total_params=_params(raw[2], model_name=model_name),
            reported_on=_reported_on(raw[3]),
            scores={
                version: _score(
                    raw[score_index], model_name=model_name, version=version
                )
            },
            ranks={version: rank},
            is_open=_is_open(model_url, hf_model_url),
            hf_model_url=hf_model_url,
        )
    return parsed


def parse_mmeb_leaderboard(payload: Any, *, version: str) -> list[MmebEntry]:
    """Strictly parse one precomputed overall table in the Gradio config."""
    if not isinstance(payload, dict):
        raise TypeError("MMEB config payload must be an object")
    if version == "v2":
        parsed = _parse_table(
            payload, version="v2", headers=V2_HEADERS, score_key="Overall-V2"
        )
    elif version == "v3":
        parsed = _parse_table(
            payload, version="v3", headers=V3_HEADERS, score_key="Overall"
        )
    else:
        raise ValueError(f"Unknown MMEB version: {version}")
    return list(parsed.values())


def fetch_mmeb_leaderboard(
    *, version: str, client: httpx.Client | None = None
) -> list[MmebEntry]:
    """Fetch one official MMEB overall leaderboard from the live Space."""
    owned_client = client is None
    active_client = client or httpx.Client(
        timeout=httpx.Timeout(60, connect=10),
        follow_redirects=True,
        headers={"User-Agent": "paperswithcode-mmeb-sync/1.0"},
    )
    try:
        response = active_client.get(MMEB_CONFIG_URL)
        response.raise_for_status()
        return parse_mmeb_leaderboard(response.json(), version=version)
    finally:
        if owned_client:
            active_client.close()


_ARXIV_URL = re.compile(
    r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5})(?:v[0-9]+)?",
    re.IGNORECASE,
)


def _repo_id(url: str | None) -> str | None:
    if not url:
        return None
    parsed = urlsplit(url)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.netloc.lower() != "huggingface.co" or len(parts) < 2:
        return None
    if parts[0] in {"datasets", "spaces"}:
        return None
    return "/".join(parts[:2])


_PAPER_HOSTS = {"arxiv.org", "openreview.net", "aclanthology.org", "doi.org"}


def _lab(model_url: str) -> str:
    """The best available publisher of a model link.

    The Space has no organization column, so this is the Hub or GitHub owner,
    else the link's host. Paper hosts and unlinked models name no publisher.
    """
    if (owner := link_owner(model_url)) is not None:
        return owner
    host = urlsplit(model_url).netloc.lower().removeprefix("www.")
    return "" if host in _PAPER_HOSTS else host


def _paper_candidates(db: Session, entry: MmebEntry) -> list[Paper]:
    """The local papers an entry's model link points to: an arXiv abstract,
    or the paper linking its Hub repository, GitHub repository, project page
    or source URL."""
    ids: set[int] = set()
    match = _ARXIV_URL.search(entry.model_url)
    if match:
        ids.update(
            paper_id
            for (paper_id,) in db.query(Paper.id)
            .filter(Paper.arxiv_id == match.group(1), Paper.is_latest_version)
            .all()
        )
        if ids:
            return db.query(Paper).filter(Paper.id.in_(ids)).all()

    repo_id = _repo_id(entry.hf_model_url)
    if repo_id:
        ids.update(
            paper_id
            for (paper_id,) in db.query(PaperHfArtifact.paper_id)
            .join(HfArtifact, HfArtifact.id == PaperHfArtifact.hf_artifact_id)
            .join(Paper, Paper.id == PaperHfArtifact.paper_id)
            .filter(HfArtifact.repo_id == repo_id, Paper.is_latest_version)
            .all()
        )
        ids.update(
            paper_id
            for (paper_id,) in db.query(Evaluation.paper_id)
            .join(Paper, Paper.id == Evaluation.paper_id)
            .filter(
                Evaluation.hf_model_url == entry.hf_model_url,
                Paper.is_latest_version,
            )
            .distinct()
            .all()
        )

    parsed = urlsplit(entry.model_url.rstrip("/"))
    if parsed.netloc.lower() in {"github.com", "www.github.com"}:
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 2:
            canonical = f"https://github.com/{parts[0].lower()}/{parts[1].lower()}"
            ids.update(
                paper_id
                for (paper_id,) in db.query(PaperRepository.paper_id)
                .join(Repository, Repository.id == PaperRepository.repository_id)
                .join(Paper, Paper.id == PaperRepository.paper_id)
                .filter(
                    Repository.url == canonical,
                    Paper.is_latest_version,
                )
                .all()
            )

    if entry.model_url:
        ids.update(
            paper_id
            for (paper_id,) in db.query(PaperProjectPage.paper_id)
            .join(ProjectPage, ProjectPage.id == PaperProjectPage.project_page_id)
            .join(Paper, Paper.id == PaperProjectPage.paper_id)
            .filter(
                ProjectPage.url == entry.model_url,
                Paper.is_latest_version,
            )
            .all()
        )
        ids.update(
            paper_id
            for (paper_id,) in db.query(Paper.id)
            .filter(Paper.source_url == entry.model_url, Paper.is_latest_version)
            .all()
        )
    if not ids:
        return []
    return db.query(Paper).filter(Paper.id.in_(ids)).all()


def resolver(parsed: list[MmebEntry], version: str):
    """Resolve entries through the one paper their model link points to; an
    entry with no linked paper goes to the catalog matcher, whose misses
    become release-radar signals, and an ambiguous one is left unpublished.
    A run that links fewer than the version's floor is refused."""
    by_name = {entry.model_name: entry for entry in parsed}

    def resolve(db: Session, entries: list[LeaderboardEntry]) -> dict:
        matched: dict[str, MatchedModel] = {}
        unknown: list[LeaderboardModel] = []
        for entry in entries:
            model = by_name[entry.key]
            candidates = _paper_candidates(db, model)
            if len(candidates) > 1:
                continue
            if not candidates:
                unknown.append(
                    LeaderboardModel(model.model_name, _lab(model.model_url))
                )
                continue
            paper = candidates[0]
            matched[model.model_name] = MatchedModel(
                paper.id, model.model_name, model.is_open, model.hf_model_url
            )
            if model.hf_model_url and model.hf_model_url not in (paper.hf_models or []):
                paper.hf_models = [*(paper.hf_models or []), model.hf_model_url]
        if len(matched) < MIN_RESOLVED_ENTRIES[version]:
            raise RuntimeError(
                f"MMEB {version} resolved only {len(matched)} linked rows; "
                "refusing to replace the managed leaderboard"
            )
        matcher = LeaderboardModelMatcher(
            db,
            provider="mmeb",
            leaderboard_name="MMEB",
            leaderboard_url=MMEB_SPACE_URL,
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


BOARDS: dict[str, LiveLeaderboard] = {
    version: LiveLeaderboard(
        source="MMEB",
        provider="mmeb",
        url=MMEB_SPACE_URL,
        task_slug=TASK_SLUG,
        dataset_slug=dataset_slug,
        metric=metric_name,
        identities={},
        min_selected=0,
        adopt_unmanaged=False,
        effort_in_model_name=True,
        min_kept_fraction=0.5,
        legacy_key=legacy_model_name,
        protocol=f"Official {source_label} aggregate from the MMEB leaderboard Space.",
    )
    for version, (dataset_slug, metric_name, source_label) in LANES.items()
}


def leaderboard_entries(
    parsed: list[MmebEntry], version: str
) -> list[LeaderboardEntry]:
    """Every model with a positive score on the version's overall column."""
    return [
        LeaderboardEntry(
            name=entry.model_name,
            value=score,
            detail=f"source rank {entry.ranks[version]}",
            lab=_lab(entry.model_url),
            evaluated_on=entry.reported_on,
            hf_model_url=entry.hf_model_url,
            is_open=entry.is_open,
            num_parameters=entry.total_params,
        )
        for entry in parsed
        if (score := entry.scores.get(version) or 0) > 0
    ]


def feed(version: str):
    def fetch(
        client: httpx.Client | None = None,
    ) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
        parsed = fetch_mmeb_leaderboard(version=version, client=client)
        board = replace(BOARDS[version], resolve=resolver(parsed, version))
        return [(board, leaderboard_entries(parsed, version))]

    return fetch
