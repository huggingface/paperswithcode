"""Publish Artificial Analysis Intelligence and Agentic Index results on the
live leaderboard engine."""

from __future__ import annotations

import logging
import re

import httpx
from sqlalchemy.orm import Session

from backend.models.database import Evaluation
from backend.services.leaderboard_sync.artificial_analysis import (
    ARTIFICIAL_ANALYSIS_URL,
    INDEXES,
    INTELLIGENCE_INDEX,
    METRIC_NAME,
    MODEL_PAPER_IDENTITIES,
    MODEL_SLUG_RENAMES,
    SOURCE_URL_PREFIX,
    ArtificialAnalysisIndex,
    ArtificialAnalysisLeaderboard,
    fetch_artificial_analysis_leaderboard,
)
from backend.services.leaderboard_sync.model_matching import MatchedModel
from backend.services.leaderboard_sync.catalog import ModelIdentity
from backend.services.leaderboard_sync.engine import LeaderboardEntry, LiveLeaderboard
from backend.services.model_release_identity_service import ModelReleaseIdentityService

JOB_LOGGER = logging.getLogger("cron.sync_artificial_analysis")

IDENTITIES: dict[str, ModelIdentity] = {
    slug: ModelIdentity(
        slug,
        arxiv_id=paper.arxiv_id,
        source_url=paper.source_url,
        is_open=paper.is_open,
    )
    for slug, paper in MODEL_PAPER_IDENTITIES.items()
}


def _slug(row: Evaluation) -> str | None:
    source_url = row.source_url or ""
    if not source_url.startswith(SOURCE_URL_PREFIX):
        return None
    slug = source_url.removeprefix(SOURCE_URL_PREFIX)
    return MODEL_SLUG_RENAMES.get(slug, slug)


def _index_version(
    methodology: str | None, index: ArtificialAnalysisIndex
) -> str | None:
    match = re.search(
        rf"{re.escape(index.label)} (\S+?)(?:; fetched|: score)", methodology or ""
    )
    return match[1] if match else None


def resolve_releases(db: Session, entries: list[LeaderboardEntry]) -> dict:
    """Bind unreviewed slugs to papers through the model release catalog."""
    identity_service = ModelReleaseIdentityService(db)
    models = [(entry.key, entry.name) for entry in entries]
    releases = identity_service.resolve_many("artificial-analysis", models)
    releases.update(
        identity_service.bind_release_pages(
            "artificial-analysis",
            [(slug, name) for slug, name in models if slug not in releases],
        )
    )
    return {
        slug: MatchedModel(release.paper_id, release.canonical_name, release.is_open)
        for slug, release in releases.items()
        if release.paper_id is not None
    }


def index_board(
    index: ArtificialAnalysisIndex, leaderboard: ArtificialAnalysisLeaderboard
) -> LiveLeaderboard:
    """The index's board for one fetch.

    Rows of models the API stops listing are kept. A managed row retires when
    the API lists its model without a score, when its model lost this index's
    score, or, on the Intelligence Index, when it names an older index version.
    """
    scored = {entry.slug for entry in leaderboard.entries if index.key in entry.scores}
    listed = {entry.slug for entry in leaderboard.entries} | set(leaderboard.unscored)

    def retire(row: Evaluation) -> bool:
        version = _index_version(row.methodology, index)
        stale = (
            index is INTELLIGENCE_INDEX
            and version is not None
            and version != leaderboard.index_version
        )
        return stale or (_slug(row) in listed and _slug(row) not in scored)

    return LiveLeaderboard(
        source="Artificial Analysis",
        provider="artificial-analysis",
        url=ARTIFICIAL_ANALYSIS_URL,
        task_slug=index.task_slug,
        dataset_slug=index.dataset_slug,
        metric=METRIC_NAME,
        identities=IDENTITIES,
        min_selected=1,
        adopt_unmanaged=False,
        effort_in_model_name=True,
        retire_missing=False,
        resolve=resolve_releases,
        retire_row=retire,
        keep_row_paper=True,
        legacy_key=_slug,
        protocol=(
            "Artificial Analysis Data API v2; the score is stored exactly as the "
            "API returns it."
        ),
    )


def leaderboard_entries(
    index: ArtificialAnalysisIndex, leaderboard: ArtificialAnalysisLeaderboard
) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            name=entry.name,
            value=entry.scores[index.key],
            detail=(
                f"{index.label} {leaderboard.index_version}: score "
                f"{entry.scores[index.key]:g}"
            ),
            source_url=f"{SOURCE_URL_PREFIX}{entry.slug}",
            upstream_id=entry.slug,
            match_name=entry.slug,
        )
        for entry in leaderboard.entries
        if index.key in entry.scores
    ]


def fetch_indexes(
    client: httpx.Client | None = None,
) -> list[tuple[LiveLeaderboard, list[LeaderboardEntry]]]:
    """Every index the API currently scores; a withdrawn index keeps its rows."""
    leaderboard = fetch_artificial_analysis_leaderboard(client=client)
    JOB_LOGGER.info(
        "artificial_analysis_api_quota remaining=%s limit=%s",
        leaderboard.quota_remaining,
        leaderboard.quota_limit,
    )
    if leaderboard.withdrawn_indexes:
        JOB_LOGGER.warning(
            "artificial_analysis_withdrawn_indexes %s (rows kept)",
            ",".join(leaderboard.withdrawn_indexes),
        )
    if leaderboard.missing_reviewed:
        JOB_LOGGER.warning(
            "artificial_analysis_missing_upstream %s",
            ",".join(leaderboard.missing_reviewed),
        )
    return [
        (index_board(index, leaderboard), leaderboard_entries(index, leaderboard))
        for index in INDEXES
        if index.key not in leaderboard.withdrawn_indexes
    ]
