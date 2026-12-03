"""Queue enrich-paper then add-evals for every newly created external paper.

External papers (model cards, release blogs, vendor reports) are created by
admins, agents, and leaderboard syncs. None of the scheduled curation paths
(HF daily papers, top HF trending models, benchmark gaps) reach them, so each
new row gets one admin-lane workflow under its own policy version.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.config import Settings, get_settings
from backend.models.database import Paper, PaperCurationJob, PaperCurationWorkflow
from backend.services.curation.job_policy import (
    EXTERNAL_PAPER_POLICY_VERSION,
    THUMBNAIL_ARTWORK_POLICY_VERSION,
)
from backend.services.paper_thumbnails.curation_queue import supplied_thumbnail_source
from backend.services.papers.curation_jobs import (
    CodexPaperJobService,
    codex_paper_job_service,
)
from backend.utils.urls import get_paper_route_identifier

EXTERNAL_PAPER_REQUESTED_BY = "external-paper-created"
EXTERNAL_PAPER_BACKFILL_REQUESTED_BY = "external-paper-backfill"
EXTERNAL_PAPER_PRIORITY = 50
_LIVE_JOB_STATUSES = {"queued", "dispatching", "running", "awaiting_markdown"}
THUMBNAIL_ARTWORK_REQUESTED_BY = "thumbnail-artwork-queue"
THUMBNAIL_ARTWORK_PRIORITY = 80
THUMBNAIL_ARTWORK_DAILY_CAP = 20
THUMBNAIL_ARTWORK_COOLDOWN_DAYS = 30
THUMBNAIL_ARTWORK_MIN_AGE_DAYS = 2
THUMBNAIL_HANDOFF_MAX_ATTEMPTS = 3
THUMBNAIL_HANDOFF_RETRY_AFTER = timedelta(hours=12)


def enqueue_external_paper_curation(
    db: Session,
    paper: Paper,
    *,
    settings: Settings | None = None,
    requested_by: str = EXTERNAL_PAPER_REQUESTED_BY,
    jobs: CodexPaperJobService = codex_paper_job_service,
) -> bool:
    """Add one queued enrich -> add-evals workflow (flush only, no dispatch).

    The caller's transaction commits it; the hourly curation reconcile and
    every job completion dispatch queued admin-lane work. Returns False when
    the paper is not external, already had this workflow, or already has live
    curation work.
    """
    if paper.source != "external":
        return False
    already_curated = (
        db.query(PaperCurationWorkflow.id)
        .filter(
            PaperCurationWorkflow.paper_id == paper.id,
            (PaperCurationWorkflow.policy_version == EXTERNAL_PAPER_POLICY_VERSION)
            | PaperCurationWorkflow.status.in_({"queued", "running", "deferred"}),
        )
        .first()
    )
    live_job = (
        db.query(PaperCurationJob.id)
        .filter(
            PaperCurationJob.paper_id == paper.id,
            PaperCurationJob.kind.in_({"enrich-paper", "add-evals"}),
            PaperCurationJob.status.in_(_LIVE_JOB_STATUSES),
        )
        .first()
    )
    if already_curated is not None or live_job is not None:
        return False
    workflow = PaperCurationWorkflow(
        id=uuid.uuid4(),
        paper_id=paper.id,
        cohort_date=datetime.now(UTC).date(),
        cohort_order=0,
        policy_version=EXTERNAL_PAPER_POLICY_VERSION,
        status="queued",
    )
    db.add(workflow)
    db.flush()
    jobs.enqueue(
        db,
        kind="enrich-paper",
        paper_id=paper.id,
        paper_route=get_paper_route_identifier(paper.source, paper.arxiv_id, paper.id),
        paper_title=paper.title,
        requested_by=requested_by,
        settings=settings or get_settings(),
        trigger="admin",
        parent_workflow_id=workflow.id,
        cohort_date=workflow.cohort_date,
        policy_version=EXTERNAL_PAPER_POLICY_VERSION,
        priority=EXTERNAL_PAPER_PRIORITY,
        dispatch=False,
        commit=False,
    )
    return True


def backfill_external_paper_curation(
    db: Session,
    *,
    days: int,
    limit: int,
    dry_run: bool = False,
    settings: Settings | None = None,
    jobs: CodexPaperJobService = codex_paper_job_service,
) -> dict:
    """Queue recent external papers that never had any curation job.

    Papers with Hugging Face models go first, newest first within each group.
    """
    has_job = (
        db.query(PaperCurationJob.id)
        .filter(PaperCurationJob.paper_id == Paper.id)
        .exists()
    )
    candidates = (
        db.query(Paper)
        .filter(
            Paper.source == "external",
            Paper.created_at >= datetime.now(UTC) - timedelta(days=days),
            ~has_job,
        )
        .all()
    )
    candidates.sort(key=lambda paper: paper.created_at, reverse=True)
    candidates.sort(key=lambda paper: not paper.hf_models)
    queued: list[int] = []
    for paper in candidates[:limit]:
        if dry_run or enqueue_external_paper_curation(
            db,
            paper,
            settings=settings,
            requested_by=EXTERNAL_PAPER_BACKFILL_REQUESTED_BY,
            jobs=jobs,
        ):
            queued.append(paper.id)
    if not dry_run:
        db.commit()
    return {
        "dry_run": dry_run,
        "eligible": len(candidates),
        "eligible_with_hf_models": sum(bool(paper.hf_models) for paper in candidates),
        "queued": len(queued),
        "queued_paper_ids": queued,
    }


def has_live_thumbnail_artwork_job(db: Session, paper_id: int) -> bool:
    """Whether an agent is currently finding artwork for this paper."""
    return (
        db.query(PaperCurationJob.id)
        .filter(
            PaperCurationJob.paper_id == paper_id,
            PaperCurationJob.policy_version == THUMBNAIL_ARTWORK_POLICY_VERSION,
            or_(
                PaperCurationJob.status.in_(_LIVE_JOB_STATUSES),
                PaperCurationJob.thumbnail_status.in_({"queued", "processing"}),
            ),
        )
        .first()
        is not None
    )


def enqueue_missing_thumbnail_artwork(
    db: Session,
    *,
    daily_cap: int = THUMBNAIL_ARTWORK_DAILY_CAP,
    cooldown_days: int = THUMBNAIL_ARTWORK_COOLDOWN_DAYS,
    min_age_days: int = THUMBNAIL_ARTWORK_MIN_AGE_DAYS,
    dry_run: bool = False,
    settings: Settings | None = None,
    jobs: CodexPaperJobService = codex_paper_job_service,
) -> dict:
    """Queue external papers still without a thumbnail to an artwork agent.

    Each queued paper gets one admin-lane enrich-paper job that looks for an
    official PDF or artwork and hands it to the VPS. Papers must be at least
    `min_age_days` old so the daily automatic preload has tried them first.
    At most `daily_cap` jobs are created per rolling 24 hours, and a paper
    is not queued again within `cooldown_days`. Newest papers go first.
    """
    now = datetime.now(UTC)
    queued_today = (
        db.query(PaperCurationJob.id)
        .filter(
            PaperCurationJob.policy_version == THUMBNAIL_ARTWORK_POLICY_VERSION,
            PaperCurationJob.created_at >= now - timedelta(days=1),
        )
        .count()
    )
    budget = max(0, daily_cap - queued_today)
    recent_or_live_job = (
        db.query(PaperCurationJob.id)
        .filter(
            PaperCurationJob.paper_id == Paper.id,
            or_(
                (PaperCurationJob.policy_version == THUMBNAIL_ARTWORK_POLICY_VERSION)
                & (PaperCurationJob.created_at >= now - timedelta(days=cooldown_days)),
                PaperCurationJob.status.in_(_LIVE_JOB_STATUSES),
            ),
        )
        .exists()
    )
    candidates = (
        db.query(Paper)
        .filter(
            Paper.source == "external",
            Paper.is_latest_version,
            or_(Paper.thumbnail_url.is_(None), Paper.thumbnail_url == ""),
            Paper.created_at < now - timedelta(days=min_age_days),
            ~recent_or_live_job,
        )
        .order_by(Paper.date_published.desc().nullslast(), Paper.id.desc())
        .limit(budget)
        .all()
        if budget
        else []
    )
    if not dry_run:
        for paper in candidates:
            jobs.enqueue(
                db,
                kind="enrich-paper",
                paper_id=paper.id,
                paper_route=get_paper_route_identifier(
                    paper.source, paper.arxiv_id, paper.id
                ),
                paper_title=paper.title,
                requested_by=THUMBNAIL_ARTWORK_REQUESTED_BY,
                settings=settings or get_settings(),
                trigger="admin",
                policy_version=THUMBNAIL_ARTWORK_POLICY_VERSION,
                priority=THUMBNAIL_ARTWORK_PRIORITY,
                dispatch=False,
                commit=False,
            )
        db.commit()
    return {
        "dry_run": dry_run,
        "daily_cap": daily_cap,
        "queued_last_24h": queued_today,
        "queued": len(candidates),
        "queued_paper_ids": [paper.id for paper in candidates],
    }


def retry_failed_thumbnail_handoffs(
    db: Session,
    *,
    max_attempts: int = THUMBNAIL_HANDOFF_MAX_ATTEMPTS,
    retry_after: timedelta = THUMBNAIL_HANDOFF_RETRY_AFTER,
    cooldown_days: int = THUMBNAIL_ARTWORK_COOLDOWN_DAYS,
    dry_run: bool = False,
) -> dict:
    """Re-queue artwork handoffs whose agent-supplied source failed to publish.

    A source host can refuse the VPS for a while (WAF, rate limit) even after
    an agent fetched it. Retrying the URL the agent already chose costs no
    agent run, so it is retried up to `max_attempts` times, `retry_after`
    apart, while the paper still has no thumbnail and its job is within the
    artwork cooldown that keeps the paper from being queued again.
    """
    now = datetime.now(UTC)
    rows = (
        db.query(PaperCurationJob)
        .join(Paper, Paper.id == PaperCurationJob.paper_id)
        .filter(
            PaperCurationJob.policy_version == THUMBNAIL_ARTWORK_POLICY_VERSION,
            PaperCurationJob.thumbnail_status == "failed",
            PaperCurationJob.thumbnail_attempt_count < max_attempts,
            PaperCurationJob.thumbnail_finished_at < now - retry_after,
            PaperCurationJob.created_at >= now - timedelta(days=cooldown_days),
            or_(Paper.thumbnail_url.is_(None), Paper.thumbnail_url == ""),
        )
        .order_by(PaperCurationJob.thumbnail_finished_at)
        .all()
    )
    retried = [row for row in rows if supplied_thumbnail_source(row) is not None]
    if not dry_run:
        for row in retried:
            row.thumbnail_status = "queued"
            row.thumbnail_requested_at = now
            row.thumbnail_claimed_at = None
            row.thumbnail_finished_at = None
            row.thumbnail_error = None
        db.commit()
    return {
        "handoffs_requeued": len(retried),
        "handoffs_requeued_paper_ids": [row.paper_id for row in retried],
    }
