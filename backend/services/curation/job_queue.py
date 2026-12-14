"""Enqueue paper curation jobs and their workflows."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models.curation_jobs import (
    CodexPaperJob,
    JobKind,
)
from backend.models.database import (
    ModelRelease,
    ModelReleaseSignal,
    Paper,
    PaperCurationJob,
    PaperCurationWorkflow,
    TrendingModelCandidate,
)
from backend.services.curation.job_policy import (
    BENCHMARK_GAP_KINDS,
    BENCHMARK_GAP_TRIGGER,
    PI_SHADOW_KINDS,
    PI_SHADOW_TRIGGER,
    RADAR_POLICY_VERSION,
    RADAR_TRIGGER,
)
from backend.services.curation.runner import (
    _curator_skill_digest,
    _git_revision,
    _runner_fields,
    _store_bootstrap_bundle,
)
from backend.services.paper_thumbnails.curation_queue import (
    queue_missing_paper_thumbnail,
)
from backend.utils.urls import get_paper_route_identifier
from backend.utils.time import utc_now


class CurationJobQueue:
    def enqueue(
        self,
        db: Session,
        *,
        kind: JobKind,
        paper_id: int,
        paper_route: str,
        paper_title: str,
        requested_by: str,
        settings: Settings,
        trigger: str = "admin",
        parent_workflow_id: uuid.UUID | None = None,
        cohort_date=None,
        policy_version: str | None = None,
        priority: int | None = None,
        dispatch: bool = True,
        retry_of_id: uuid.UUID | None = None,
        commit: bool = True,
        shadow_model: str | None = None,
    ) -> CodexPaperJob:
        if shadow_model and (trigger != "admin" or kind not in PI_SHADOW_KINDS):
            raise ValueError("Model shadows pair only admin enrich or add-evals jobs")
        repository_sha = _git_revision()
        bootstrap_bundle_sha256 = _store_bootstrap_bundle(db, repository_sha)
        row = PaperCurationJob(
            id=uuid.uuid4(),
            kind=kind,
            paper_id=paper_id,
            paper_route=paper_route,
            paper_title=paper_title,
            requested_by=requested_by,
            status="queued",
            trigger=trigger,
            parent_workflow_id=parent_workflow_id,
            cohort_date=cohort_date,
            policy_version=policy_version
            or (
                settings.codex_curation_policy_version
                if trigger != "admin"
                else "admin-v1"
            ),
            priority=priority
            if priority is not None
            else (0 if trigger == "admin" else 100),
            repository_sha=repository_sha if len(repository_sha) == 40 else None,
            skill_sha256=_curator_skill_digest(kind),
            bootstrap_bundle_sha256=bootstrap_bundle_sha256,
            model=settings.codex_jobs_model,
            reasoning_effort=settings.codex_jobs_reasoning_effort,
            codex_cli_version=settings.codex_jobs_cli_version,
            validator_version="scheduled-policy-v1",
            retry_of_id=retry_of_id,
        )
        db.add(row)
        db.flush()
        if shadow_model:
            db.add(
                PaperCurationJob(
                    id=uuid.uuid4(),
                    kind=kind,
                    paper_id=paper_id,
                    paper_route=paper_route,
                    paper_title=paper_title,
                    requested_by=requested_by,
                    status="queued",
                    trigger=PI_SHADOW_TRIGGER,
                    policy_version=row.policy_version,
                    priority=row.priority,
                    repository_sha=row.repository_sha,
                    skill_sha256=row.skill_sha256,
                    bootstrap_bundle_sha256=bootstrap_bundle_sha256,
                    validator_version=row.validator_version,
                    runner="codex",
                    paired_job_id=row.id,
                    **{
                        **_runner_fields(settings, "codex", kind),
                        "model": shadow_model,
                    },
                )
            )
            db.flush()
        if trigger in {"hf-daily-cron", "hf-trending-cron"} or (
            trigger == "admin" and kind == "enrich-paper"
        ):
            queue_missing_paper_thumbnail(db, row, db.get(Paper, paper_id))
        if commit:
            db.commit()
            db.refresh(row)
        if dispatch:
            self.dispatch_next(db, settings)
        if commit:
            db.refresh(row)
        return self.serialize(row, settings)

    def enqueue_resolution(
        self,
        db: Session,
        *,
        candidate: TrendingModelCandidate,
        requested_by: str,
        settings: Settings,
        dispatch: bool = True,
        commit: bool = True,
        retry_of_id: uuid.UUID | None = None,
    ) -> CodexPaperJob:
        repository_sha = _git_revision()
        row = PaperCurationJob(
            id=uuid.uuid4(),
            kind="resolve-model-paper",
            paper_id=None,
            candidate_id=candidate.id,
            paper_route=None,
            paper_title=None,
            requested_by=requested_by,
            status="queued",
            trigger="hf-trending-cron",
            cohort_date=utc_now().date(),
            policy_version="hf-trending-v1",
            priority=25,
            repository_sha=repository_sha if len(repository_sha) == 40 else None,
            skill_sha256=_curator_skill_digest("resolve-model-paper"),
            bootstrap_bundle_sha256=_store_bootstrap_bundle(db, repository_sha),
            model=settings.codex_jobs_model,
            reasoning_effort=settings.codex_jobs_reasoning_effort,
            codex_cli_version=settings.codex_jobs_cli_version,
            validator_version="trending-model-policy-v1",
            retry_of_id=retry_of_id,
        )
        candidate.status = "queued"
        db.add(row)
        if commit:
            db.commit()
            db.refresh(row)
        else:
            db.flush()
        if dispatch:
            self.dispatch_next(db, settings)
        if commit:
            db.refresh(row)
        return self.serialize(row, settings)

    def enqueue_signal_resolution(
        self,
        db: Session,
        *,
        signal: ModelReleaseSignal,
        requested_by: str,
        settings: Settings,
        dispatch: bool = True,
        commit: bool = True,
        retry_of_id: uuid.UUID | None = None,
    ) -> CodexPaperJob:
        """Queue one release-radar signal for paper resolution."""
        repository_sha = _git_revision()
        row = PaperCurationJob(
            id=uuid.uuid4(),
            kind="resolve-model-paper",
            paper_id=None,
            release_signal_id=signal.id,
            paper_route=None,
            paper_title=None,
            requested_by=requested_by,
            status="queued",
            trigger=RADAR_TRIGGER,
            cohort_date=utc_now().date(),
            policy_version=RADAR_POLICY_VERSION,
            priority=25,
            repository_sha=repository_sha if len(repository_sha) == 40 else None,
            skill_sha256=_curator_skill_digest("resolve-model-paper"),
            bootstrap_bundle_sha256=_store_bootstrap_bundle(db, repository_sha),
            model=settings.codex_jobs_model,
            reasoning_effort=settings.codex_jobs_reasoning_effort,
            codex_cli_version=settings.codex_jobs_cli_version,
            validator_version="release-radar-policy-v1",
            retry_of_id=retry_of_id,
        )
        signal.status = "queued"
        db.add(row)
        if commit:
            db.commit()
            db.refresh(row)
        else:
            db.flush()
        if dispatch:
            self.dispatch_next(db, settings)
        if commit:
            db.refresh(row)
        return self.serialize(row, settings)

    def enqueue_benchmark_job(
        self,
        db: Session,
        *,
        kind: JobKind,
        benchmark_candidate_id: uuid.UUID | None,
        requested_by: str,
        settings: Settings,
        priority: int,
        retry_of_id: uuid.UUID | None = None,
    ) -> PaperCurationJob:
        """Add one unscoped review or candidate-scoped creation job (no commit)."""
        if kind not in BENCHMARK_GAP_KINDS:
            raise ValueError(f"{kind} is not a benchmark-gap job kind")
        repository_sha = _git_revision()
        row = PaperCurationJob(
            id=uuid.uuid4(),
            kind=kind,
            paper_id=None,
            benchmark_candidate_id=benchmark_candidate_id,
            paper_route=None,
            paper_title=None,
            requested_by=requested_by,
            status="queued",
            trigger=BENCHMARK_GAP_TRIGGER,
            cohort_date=utc_now().date(),
            policy_version="benchmark-gap-v1",
            priority=priority,
            repository_sha=repository_sha if len(repository_sha) == 40 else None,
            skill_sha256=_curator_skill_digest(kind),
            bootstrap_bundle_sha256=_store_bootstrap_bundle(db, repository_sha),
            model=settings.codex_jobs_model,
            reasoning_effort=settings.codex_jobs_reasoning_effort,
            codex_cli_version=settings.codex_jobs_cli_version,
            validator_version="benchmark-gap-policy-v1",
            retry_of_id=retry_of_id,
        )
        db.add(row)
        db.flush()
        return row

    def enqueue_resolved_candidate_workflow(
        self,
        db: Session,
        candidate: TrendingModelCandidate,
        settings: Settings,
        *,
        dispatch: bool = True,
        commit: bool = True,
    ) -> bool:
        """Start the standard enrich -> add-evals workflow for one resolved card."""
        if dispatch and not commit:
            raise ValueError("Dispatch requires a committed workflow")
        if candidate.status != "resolved" or candidate.model_release_id is None:
            return False
        revision = candidate.readme_revision or candidate.readme_sha
        existing = (
            db.query(PaperCurationWorkflow)
            .filter(
                PaperCurationWorkflow.source_candidate_id == candidate.id,
                PaperCurationWorkflow.source_revision == revision,
                PaperCurationWorkflow.policy_version == "hf-trending-v1",
            )
            .first()
        )
        if existing is not None:
            return False
        release = db.get(ModelRelease, candidate.model_release_id)
        if release is None or release.paper_id is None:
            return False
        active = (
            db.query(PaperCurationWorkflow)
            .filter(
                PaperCurationWorkflow.paper_id == release.paper_id,
                PaperCurationWorkflow.status.in_({"queued", "running", "deferred"}),
            )
            .first()
        )
        if active is not None:
            return False
        paper = db.get(Paper, release.paper_id)
        if paper is None:
            return False
        workflow = PaperCurationWorkflow(
            id=uuid.uuid4(),
            paper_id=paper.id,
            source_candidate_id=candidate.id,
            source_revision=revision,
            cohort_date=utc_now().date(),
            cohort_order=0,
            policy_version="hf-trending-v1",
            status="queued",
        )
        db.add(workflow)
        db.flush()
        self.enqueue(
            db,
            kind="enrich-paper",
            paper_id=paper.id,
            paper_route=get_paper_route_identifier(
                paper.source, paper.arxiv_id, paper.id
            ),
            paper_title=paper.title,
            requested_by="hf-trending-cron",
            settings=settings,
            trigger="hf-trending-cron",
            parent_workflow_id=workflow.id,
            cohort_date=workflow.cohort_date,
            policy_version=workflow.policy_version,
            priority=25,
            dispatch=False,
            commit=False,
        )
        if commit:
            db.commit()
        if dispatch:
            self.dispatch_next(db, settings)
        return True
