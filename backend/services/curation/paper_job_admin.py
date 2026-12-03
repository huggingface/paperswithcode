"""Shared admin workflow for starting and managing paper-curation jobs."""

from __future__ import annotations

import uuid
from typing import Literal

from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models.database import Paper, PaperCurationJob
from backend.models.curation_jobs import CodexPaperJob
from backend.services.curation.job_policy import TERMINAL_STATUSES
from backend.services.papers.curation_jobs import (
    CodexPaperJobService,
    codex_paper_job_service,
)
from backend.utils.urls import get_paper_route_identifier

CodexPaperJobKind = Literal["add-evals", "enrich-paper"]


class CodexPaperJobsDisabledError(LookupError):
    """Paper-curation job routes are disabled."""


class CodexPaperNotFoundError(LookupError):
    """The requested paper does not exist."""


class CodexPaperJobNotFoundError(LookupError):
    """The requested paper-curation job does not exist."""


class CodexPaperJobAdminService:
    """Own shared paper lookup and durable job lifecycle dispatch."""

    def __init__(
        self,
        db: Session,
        *,
        job_service: CodexPaperJobService = codex_paper_job_service,
    ):
        self.db = db
        self.job_service = job_service

    @staticmethod
    def _require_enabled(settings: Settings) -> None:
        if not settings.codex_jobs_enabled:
            raise CodexPaperJobsDisabledError("Not found")

    def start(
        self,
        *,
        kind: CodexPaperJobKind,
        paper_id: int,
        requested_by: str,
        settings: Settings,
        shadow_model: str | None = None,
    ) -> CodexPaperJob:
        self._require_enabled(settings)
        paper = (
            self.db.query(Paper)
            .filter(Paper.id == paper_id)
            .with_for_update()
            .one_or_none()
        )
        if paper is None:
            raise CodexPaperNotFoundError("Paper not found")
        active = (
            self.db.query(PaperCurationJob)
            .filter(
                PaperCurationJob.paper_id == paper.id,
                PaperCurationJob.kind == kind,
                PaperCurationJob.trigger == "admin",
                PaperCurationJob.requested_by == requested_by,
                PaperCurationJob.parent_workflow_id.is_(None),
                PaperCurationJob.status.notin_(TERMINAL_STATUSES),
            )
            .order_by(PaperCurationJob.created_at)
            .first()
        )
        if active is not None:
            job = self.job_service.serialize(active, settings)
            self.db.rollback()
            return job
        route = get_paper_route_identifier(paper.source, paper.arxiv_id, paper.id)
        return self.job_service.enqueue(
            self.db,
            kind=kind,
            paper_id=paper.id,
            paper_route=route,
            paper_title=paper.title,
            requested_by=requested_by,
            settings=settings,
            shadow_model=shadow_model,
        )

    def get(self, job_id: uuid.UUID, settings: Settings) -> CodexPaperJob:
        self._require_enabled(settings)
        job = self.job_service.get(self.db, job_id, settings)
        if job is None:
            raise CodexPaperJobNotFoundError("Job not found")
        return job

    def cancel(self, job_id: uuid.UUID, settings: Settings) -> CodexPaperJob:
        self._require_enabled(settings)
        row = self.db.get(PaperCurationJob, job_id)
        if row is None:
            raise CodexPaperJobNotFoundError("Job not found")
        return self.job_service.cancel(self.db, row, settings)
