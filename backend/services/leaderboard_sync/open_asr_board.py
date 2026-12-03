"""Publish the Open ASR Leaderboard's English and per-language boards on the
live leaderboard engine.

Rows are keyed by the Hub model id (the upstream id without a runtime
suffix), and older rows are matched to it case-insensitively. The English board binds a
model to its reviewed arXiv paper, else to the paper its board row already
has, else to the one local arXiv paper its Hub card tags (when the paper names
the model), else through the catalog matcher. Language boards reuse the
English board's binding first. Scheduled runs never import papers.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
from huggingface_hub import HfApi
from huggingface_hub.errors import HfHubHTTPError, HFValidationError
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models.database import Dataset, Evaluation, Paper
from backend.services.leaderboard_sync.model_matching import (
    LeaderboardModel,
    LeaderboardModelMatcher,
    MatchedModel,
)
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.ownership import managed_methodology_prefix
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard
from backend.services.leaderboard_sync.open_asr_language import (
    LANGUAGE_BOARDS,
    fetch_open_asr_language_leaderboards,
    language_dataset_slug,
    language_name,
)
from backend.services.leaderboard_sync.open_asr import (
    DATASET_SLUG,
    MODEL_PAPER_ARXIV_IDS,
    RTFX_METRIC,
    SPACE_SOURCE_URL,
    TASK_SLUG,
    WER_METRIC,
    OpenAsrEntry,
    _model_identity_matches_paper,
    _safetensors_total,
    best_runtime_variants,
    display_model_names,
    fetch_open_asr_leaderboard,
    hub_model_id,
)
from backend.utils.urls import validate_arxiv_id

HF_URL = "https://huggingface.co/"
_LEGACY_MODEL = re.compile(r" Upstream model (.+?); rank \d+;")
_ENGINE_MODEL = re.compile(r'"[^"]*" \[upstream id ([^\]]+)\]: ')


def _row_model_id(row: Evaluation) -> str | None:
    methodology = row.methodology or ""
    match = _ENGINE_MODEL.search(methodology) or _LEGACY_MODEL.search(methodology)
    return match[1] if match else None


def _canonical(entries: list[OpenAsrEntry]) -> Callable[[str], str | None]:
    """Map any spelling of a listed model, with or without a runtime suffix,
    to the Hub id it is keyed by on this run."""
    ids = {
        hub_model_id(entry.model_id).casefold(): hub_model_id(entry.model_id)
        for entry in entries
    }

    def canonical(model_id: str) -> str | None:
        return ids.get(hub_model_id(model_id).casefold())

    return canonical


_REVIEWED_ARXIV_IDS = {
    model_id.casefold(): arxiv_id
    for model_id, arxiv_id in MODEL_PAPER_ARXIV_IDS.items()
}


def _reviewed_arxiv_id(model_id: str) -> str | None:
    """The reviewed paper of a model id, in any case, with or without a
    runtime suffix."""
    return _REVIEWED_ARXIV_IDS.get(model_id.casefold()) or _REVIEWED_ARXIV_IDS.get(
        hub_model_id(model_id).casefold()
    )


def _board_rows(db: Session, dataset_slug: str) -> dict[str, Evaluation]:
    """The board's managed rows, keyed by their upstream model id (lowercase)."""
    prefix = managed_methodology_prefix("Open ASR")
    rows = (
        db.query(Evaluation)
        .join(Dataset, Dataset.id == Evaluation.dataset_id)
        .filter(Dataset.slug == dataset_slug, Evaluation.methodology.startswith(prefix))
        .all()
    )
    keyed: dict[str, Evaluation] = {}
    for exact in (True, False):
        for row in rows:
            if (model_id := _row_model_id(row)) is not None:
                key = (model_id if exact else hub_model_id(model_id)).casefold()
                keyed.setdefault(key, row)
    return keyed


def _lookup(rows: dict[str, Any], model_id: str) -> Any:
    return rows.get(model_id.casefold()) or rows.get(hub_model_id(model_id).casefold())


def hub_paper(
    db: Session, hf_api: HfApi, model_id: str
) -> tuple[Paper, str, int | None] | None:
    """The local arXiv paper a Hub model card tags, if exactly one and the
    paper names the model; never imports a paper."""
    try:
        info = hf_api.model_info(
            hub_model_id(model_id), timeout=10, expand=["safetensors", "tags"]
        )
    except (HFValidationError, HfHubHTTPError, httpx.HTTPError):
        return None
    arxiv_ids = {
        tag.split(":", 1)[1]
        for tag in getattr(info, "tags", None) or []
        if tag.casefold().startswith("arxiv:")
        and validate_arxiv_id(tag.split(":", 1)[1])
    }
    if len(arxiv_ids) != 1:
        return None
    paper = (
        db.query(Paper)
        .filter(Paper.arxiv_id == arxiv_ids.pop(), Paper.is_latest_version)
        .order_by(Paper.id.desc())
        .first()
    )
    if paper is None or not _model_identity_matches_paper(
        model_id, paper.title, paper.abstract
    ):
        return None
    return (
        paper,
        f"{HF_URL}{getattr(info, 'id', None) or hub_model_id(model_id)}",
        (_safetensors_total(info)),
    )


def _matcher(db: Session) -> LeaderboardModelMatcher:
    return LeaderboardModelMatcher(
        db,
        provider="open-asr",
        leaderboard_name="Open ASR",
        leaderboard_url=SPACE_SOURCE_URL,
    )


def english_resolver(hf_api_factory: Callable[[], HfApi]):
    def resolve(db: Session, entries: list[LeaderboardEntry]) -> dict:
        rows = _board_rows(db, DATASET_SLUG)
        matched: dict[str, MatchedModel] = {}
        unknown: dict[str, LeaderboardEntry] = {}
        hf_api = None
        for entry in entries:
            if (row := _lookup(rows, entry.key)) is not None:
                matched[entry.key] = MatchedModel(
                    row.paper_id,
                    entry.name,
                    bool(row.is_open),
                    row.hf_model_url,
                    row.num_parameters,
                )
                continue
            hf_api = hf_api or hf_api_factory()
            if (found := hub_paper(db, hf_api, entry.key)) is not None:
                paper, hf_model_url, num_parameters = found
                matched[entry.key] = MatchedModel(
                    paper.id, entry.name, entry.is_open, hf_model_url, num_parameters
                )
                if hf_model_url not in (paper.hf_models or []):
                    paper.hf_models = [*(paper.hf_models or []), hf_model_url]
                continue
            unknown[entry.key] = entry
        matcher = _matcher(db)
        models = [LeaderboardModel(e.name, e.lab) for e in unknown.values()]
        by_catalog = matcher.match(models)
        matcher.report_unmatched([m for m in models if m.name not in by_catalog])
        for key, entry in unknown.items():
            if (match := by_catalog.get(entry.name)) is not None:
                matched[key] = MatchedModel(
                    match.paper_id, entry.name, entry.is_open, match.hf_model_url
                )
        return matched

    return resolve


def language_resolver(db: Session, entries: list[LeaderboardEntry]) -> dict:
    """Reuse the English board's paper and metadata for a model, else its
    reviewed arXiv paper, else match it by name; the English board raises the
    release-radar signals."""
    english = _board_rows(db, DATASET_SLUG)
    reviewed = {
        arxiv_id: paper_id
        for paper_id, arxiv_id in db.query(Paper.id, Paper.arxiv_id)
        .filter(
            Paper.arxiv_id.in_(set(MODEL_PAPER_ARXIV_IDS.values())),
            Paper.is_latest_version,
        )
        .all()
    }
    matched: dict[str, MatchedModel] = {}
    unknown: dict[str, LeaderboardEntry] = {}
    for entry in entries:
        if (row := _lookup(english, entry.key)) is not None:
            matched[entry.key] = MatchedModel(
                row.paper_id,
                entry.name,
                bool(row.is_open),
                row.hf_model_url,
                row.num_parameters,
            )
        elif (
            paper_id := reviewed.get(_reviewed_arxiv_id(entry.key) or "")
        ) is not None:
            matched[entry.key] = MatchedModel(
                paper_id, entry.name, entry.is_open, entry.hf_model_url
            )
        else:
            unknown[entry.key] = entry
    by_catalog = _matcher(db).match(
        [LeaderboardModel(e.name, e.lab) for e in unknown.values()]
    )
    for key, entry in unknown.items():
        if (match := by_catalog.get(entry.name)) is not None:
            matched[key] = MatchedModel(
                match.paper_id, entry.name, entry.is_open, match.hf_model_url
            )
    return matched


def _board(dataset_slug: str, protocol: str) -> LiveLeaderboard:
    return LiveLeaderboard(
        source="Open ASR",
        provider="open-asr",
        url=SPACE_SOURCE_URL,
        task_slug=TASK_SLUG,
        dataset_slug=dataset_slug,
        metric=WER_METRIC,
        extra_metrics=(RTFX_METRIC,),
        lower_is_better=True,
        paper_backed_only=True,
        identities={
            model_id: ModelIdentity(model_id, arxiv_id=arxiv_id, is_open=True)
            for model_id, arxiv_id in MODEL_PAPER_ARXIV_IDS.items()
        },
        min_selected=0,
        min_kept_fraction=0.5,
        effort_in_model_name=True,
        protocol=protocol,
    )


ENGLISH_BOARD = _board(
    DATASET_SLUG, "Default English Average WER across the Space's datasets."
)
LANGUAGE_BOARDS_BY_SLUG = {
    language_dataset_slug(label): _board(
        language_dataset_slug(label),
        f"{language_name(label)} average WER across the Space's "
        f"{language_name(label)} datasets.",
    )
    for label in LANGUAGE_BOARDS
}


def _run_board(
    board: LiveLeaderboard,
    entries: list[OpenAsrEntry],
    resolve,
    *,
    reviewed: bool = True,
) -> tuple[LiveLeaderboard, list[LeaderboardEntry]]:
    """The board for one fetch: runtime variants collapse to each
    checkpoint's lowest WER, and rows are keyed by the Hub id, so a new best
    runtime keeps the row; pre-engine rows are read through the same key.
    Language boards leave reviewed papers to their resolver, which prefers
    the English row's metadata."""
    kept, _ = best_runtime_variants(entries)
    names = display_model_names(kept)
    canonical = _canonical(kept)
    identities = {}
    for entry in kept if reviewed else ():
        if (arxiv_id := _reviewed_arxiv_id(entry.model_id)) is not None:
            identities[hub_model_id(entry.model_id)] = ModelIdentity(
                names[entry.model_id], arxiv_id=arxiv_id, is_open=entry.is_open
            )

    def legacy_key(row: Evaluation) -> str | None:
        model_id = _row_model_id(row) or row.model_name
        return canonical(model_id) or model_id

    return (
        replace(board, identities=identities, resolve=resolve, legacy_key=legacy_key),
        [
            LeaderboardEntry(
                name=names[entry.model_id],
                value=entry.wer,
                detail=f"upstream rank {entry.rank}",
                lab=entry.model_id.split("/", 1)[0],
                upstream_id=hub_model_id(entry.model_id),
                extra_metrics=(
                    {RTFX_METRIC: entry.rtfx} if entry.rtfx is not None else {}
                ),
                hf_model_url=(
                    f"{HF_URL}{hub_model_id(entry.model_id)}" if entry.is_open else None
                ),
                is_open=entry.is_open,
            )
            for entry in kept
        ],
    )


def fetch_english(
    _client: httpx.Client | None = None,
) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
    hf_token = get_settings().hf_token or None
    resolver = english_resolver(lambda: HfApi(token=hf_token))
    return [_run_board(ENGLISH_BOARD, fetch_open_asr_leaderboard(), resolver)]


def fetch_languages(
    _client: httpx.Client | None = None,
) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
    """Fetched after the English board commits, whose papers these reuse."""
    leaderboards = fetch_open_asr_language_leaderboards()
    return [
        _run_board(
            LANGUAGE_BOARDS_BY_SLUG[slug], entries, language_resolver, reviewed=False
        )
        for slug, entries in leaderboards.items()
    ]
