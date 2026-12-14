"""Authenticate, complete, reconcile, retry and cancel running curation jobs."""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.database.paper_merge import merge_external_release_duplicate
from backend.models.curation_jobs import (
    CodexPaperJob,
)
from backend.models.database import (
    ModelReleaseSignal,
    Paper,
    PaperCurationJob,
    PaperCurationSchedulerState,
    PaperCurationWorkflow,
    TrendingModelCandidate,
)
from backend.services.curation.job_policy import (
    ACTIVE_STATUSES,
    ADMIN_MARKDOWN_KINDS,
    BENCHMARK_GAP_KINDS,
    EXTERNAL_PAPER_POLICY_VERSION,
    READ_RECONCILE_INTERVAL_SECONDS,
    RELEASE_MERGE_ERROR_PREFIX,
    SCHEDULED_TRIGGERS,
    TERMINAL_STATUSES,
    _is_callback_validation_rejection,
    _is_source_evidence_failure,
    _is_transport_failure,
    deferred_workflows_for_release,
)
from backend.services.curation.runner import (
    _curator_bootstrap_bundle,
    _git_revision,
    _persisted_bootstrap_bundle,
    _validated_bootstrap_bundle,
    is_pi_shadow,
)
from backend.services.curation.scheduler_pause import pause_scheduler
from backend.services.paper_thumbnails.curation_queue import (
    queue_missing_paper_thumbnail,
)
from backend.utils.urls import get_paper_route_identifier
from backend.utils.time import utc_now
from jobs.curation_failure_codes import AWAITING_MARKDOWN, parse_failure_code

logger = logging.getLogger(__name__)


class CurationJobLifecycle:
    def retry(
        self,
        db: Session,
        row: PaperCurationJob,
        settings: Settings,
        *,
        priority: int | None = None,
    ) -> CodexPaperJob:
        if row.status not in TERMINAL_STATUSES:
            return self.serialize(row, settings)
        if row.parent_workflow_id is not None:
            workflow = db.get(PaperCurationWorkflow, row.parent_workflow_id)
            if workflow is not None:
                workflow.status = "running"
                workflow.error = None
                workflow.finished_at = None
                db.flush()
        if row.kind in BENCHMARK_GAP_KINDS:
            retried = self.enqueue_benchmark_job(
                db,
                kind=row.kind,
                benchmark_candidate_id=row.benchmark_candidate_id,
                requested_by="admin-retry",
                settings=settings,
                priority=row.priority if priority is None else priority,
                retry_of_id=row.id,
            )
            db.commit()
        elif row.kind == "resolve-model-paper" and row.release_signal_id is not None:
            signal = db.get(ModelReleaseSignal, row.release_signal_id)
            if signal is None:
                raise LookupError("Release signal no longer exists")
            retried = self.enqueue_signal_resolution(
                db,
                signal=signal,
                requested_by="admin-retry",
                settings=settings,
                retry_of_id=row.id,
                dispatch=False,
            )
        elif row.kind == "resolve-model-paper":
            candidate = db.get(TrendingModelCandidate, row.candidate_id)
            if candidate is None:
                raise LookupError("Trending model candidate no longer exists")
            retried = self.enqueue_resolution(
                db,
                candidate=candidate,
                requested_by="admin-retry",
                settings=settings,
                retry_of_id=row.id,
                dispatch=False,
            )
        else:
            retried = self.enqueue(
                db,
                kind=row.kind,
                paper_id=row.paper_id,
                paper_route=row.paper_route,
                paper_title=row.paper_title,
                requested_by="admin-retry",
                settings=settings,
                trigger=row.trigger,
                parent_workflow_id=row.parent_workflow_id,
                cohort_date=row.cohort_date,
                policy_version=row.policy_version,
                priority=(0 if row.trigger == "admin" else row.priority)
                if priority is None
                else priority,
                retry_of_id=row.id,
                dispatch=False,
            )
        self.dispatch_next(db, settings)
        refreshed = db.get(PaperCurationJob, retried.id)
        return self.serialize(refreshed, settings)

    def reconcile_if_due(self, db: Session, settings: Settings) -> None:
        """Reconcile from polled read paths at most once per interval."""
        if (
            time.monotonic() - self._last_read_reconcile
            < READ_RECONCILE_INTERVAL_SECONDS
        ):
            return
        if not self._read_reconcile_lock.acquire(blocking=False):
            return
        try:
            self._last_read_reconcile = time.monotonic()
            self.reconcile(db, settings)
        finally:
            self._read_reconcile_lock.release()

    def reconcile(self, db: Session, settings: Settings) -> None:
        """Mark finished remote Jobs that failed to call back, then advance FIFO."""
        active = dict(
            db.execute(
                select(PaperCurationJob.id, PaperCurationJob.hf_job_id).where(
                    PaperCurationJob.status.in_(ACTIVE_STATUSES)
                )
            ).all()
        )
        if (
            not active
            or not settings.codex_jobs_enabled
            or not settings.codex_jobs_token
        ):
            return
        db.commit()
        remote_stages = {
            str(job.id): str(getattr(getattr(job, "status", None), "stage", ""))
            for job in self._api(settings).list_jobs(
                namespace=settings.codex_jobs_namespace
            )
        }
        ended_stages = {"ERROR", "DELETED", "COMPLETED", "CANCELED"}
        if not any(
            remote_stages.get(hf_job_id or "") in ended_stages
            for hf_job_id in active.values()
        ):
            return
        changed_rows = [
            row
            for row in db.query(PaperCurationJob)
            .filter(
                PaperCurationJob.id.in_(list(active)),
                PaperCurationJob.status.in_(ACTIVE_STATUSES),
            )
            .all()
            if remote_stages.get(row.hf_job_id or "") in ended_stages
        ]
        for row in changed_rows:
            stage = remote_stages[row.hf_job_id]
            if stage == "CANCELED":
                row.status = "canceled"
            else:
                row.status = "failed"
                row.error = (
                    "Hugging Face Job completed without submitting a result."
                    if stage == "COMPLETED"
                    else f"Hugging Face Job ended with {stage.lower()}."
                )
            row.finished_at = utc_now()
        if changed_rows:
            for row in changed_rows:
                self._advance_workflow(db, row, settings)
                self._record_pair_diff(db, row)
            db.commit()
            self.dispatch_next(db, settings)

    def authenticate(
        self, db: Session, job_id: uuid.UUID, token: str
    ) -> PaperCurationJob | None:
        row = db.get(PaperCurationJob, job_id)
        if (
            row is None
            or not row.callback_token_hash
            or row.status in TERMINAL_STATUSES
        ):
            return None
        candidate = hashlib.sha256(token.encode()).hexdigest()
        return (
            row if secrets.compare_digest(candidate, row.callback_token_hash) else None
        )

    def bootstrap_bundle(self, row: PaperCurationJob) -> dict:
        """Return the job's hash-validated minimal curation worktree."""
        bundle = _persisted_bootstrap_bundle(row)
        if bundle is not None:
            return _validated_bootstrap_bundle(row, bundle)
        revision = _git_revision()
        if row.repository_sha != revision:
            raise ValueError("Job revision does not match the active immutable release")
        return _curator_bootstrap_bundle(revision)

    @staticmethod
    def token_owner_for_other_job(
        db: Session, job_id: uuid.UUID, token: str
    ) -> PaperCurationJob | None:
        """Identify a valid active token presented outside its one-job scope."""
        if not hasattr(db, "query"):
            return None
        candidate = hashlib.sha256(token.encode()).hexdigest()
        return (
            db.query(PaperCurationJob)
            .filter(
                PaperCurationJob.id != job_id,
                PaperCurationJob.callback_token_hash == candidate,
                PaperCurationJob.status.in_(ACTIVE_STATUSES),
            )
            .first()
        )

    def complete(
        self,
        db: Session,
        row: PaperCurationJob,
        *,
        report: str,
        error: str | None,
        settings: Settings,
    ) -> CodexPaperJob:
        db.refresh(row, with_for_update=True)
        if row.status in TERMINAL_STATUSES:
            return self.serialize(row, settings)
        completion_error = error
        accepted_apply = bool(
            row.submitted_at is not None
            and row.mutation_result is not None
            and (
                (row.validation_summary or {}).get("post_write_verification")
                == "passed"
                or (
                    (row.validation_summary or {}).get("mode") == "shadow"
                    and (row.mutation_result or {}).get("status") == "shadow"
                )
            )
        )
        if completion_error is None and not accepted_apply:
            completion_error = "Remote job completed without an accepted apply."
        thumbnail_status = row.thumbnail_status
        thumbnail_blocks_completion = (
            row.kind != "resolve-model-paper" and row.trigger not in SCHEDULED_TRIGGERS
        )
        if (
            completion_error is None
            and thumbnail_blocks_completion
            and thumbnail_status in {"queued", "processing"}
        ):
            completion_error = (
                "Remote job completed before requested thumbnail work reached a "
                "terminal state."
            )
        if (
            completion_error is None
            and thumbnail_blocks_completion
            and thumbnail_status == "failed"
        ):
            completion_error = (
                row.thumbnail_error or "Requested thumbnail generation failed."
            )
        trace_finalize_failed = bool(
            completion_error
            and completion_error.startswith("Trace finalization failed")
            and row.applied_at is not None
        )
        row.status = (
            "completed"
            if completion_error is None or trace_finalize_failed
            else "failed"
        )
        row.report = report[:40_000] or None
        row.error = completion_error[:4_000] if completion_error else None
        row.finished_at = utc_now()
        if (
            row.status == "completed"
            and row.kind == "enrich-paper"
            and row.trigger == "admin"
            and row.policy_version == "admin-v1"
            and row.thumbnail_requested_at is None
        ):
            paper = db.get(Paper, row.paper_id)
            if paper is not None and paper.source != "external":
                queue_missing_paper_thumbnail(db, row, paper)
        if self._awaits_markdown(row):
            row.status = AWAITING_MARKDOWN
            row.callback_token_hash = None
        candidate_id = row.candidate_id
        if row.kind == "resolve-model-paper" and candidate_id:
            candidate = db.get(TrendingModelCandidate, candidate_id)
            if candidate is not None:
                if row.status == "completed":
                    self.enqueue_resolved_candidate_workflow(
                        db, candidate, settings, dispatch=False, commit=False
                    )
                elif candidate.status not in {"resolved", "rejected"}:
                    candidate.status = "failed"
                    candidate.rejection_reason = row.error
                    candidate.processed_at = utc_now()
        if row.status != "completed":
            self._fail_release_signal(db, row)
        self._advance_workflow(db, row, settings)
        db.flush()
        self._record_pair_diff(db, row)
        self._evaluate_scheduled_health(db, row)
        db.commit()
        self.dispatch_next(db, settings)
        return self.serialize(row, settings)

    @staticmethod
    def _release_signal(
        db: Session, row: PaperCurationJob
    ) -> ModelReleaseSignal | None:
        signal_id = row.release_signal_id
        if row.kind != "resolve-model-paper" or signal_id is None:
            return None
        return db.get(ModelReleaseSignal, signal_id)

    @classmethod
    def _fail_release_signal(cls, db: Session, row: PaperCurationJob) -> None:
        """Mark an unresolved signal failed so a later sighting can retry it."""
        signal = cls._release_signal(db, row)
        if signal is not None and signal.status not in {"resolved", "rejected"}:
            signal.status = "failed"
            signal.rejection_reason = row.error
            signal.processed_at = utc_now()

    @staticmethod
    def _awaits_markdown(row: PaperCurationJob) -> bool:
        """Park a first admin attempt that found no paper text instead of failing it.

        A released attempt that still finds no text fails normally, so a paper
        whose Markdown never satisfies the runner cannot loop.
        """
        return (
            row.status == "failed"
            and parse_failure_code(row.error) == AWAITING_MARKDOWN
            and row.trigger == "admin"
            and row.parent_workflow_id is None
            and row.kind in ADMIN_MARKDOWN_KINDS
            and row.attempt_count == 1
        )

    def _evaluate_scheduled_health(self, db: Session, row: PaperCurationJob) -> None:
        if row.trigger not in {
            "hf-daily-cron",
            "hf-trending-cron",
        }:
            return
        state = db.get(PaperCurationSchedulerState, 1)
        if state is None:
            return
        uncounted = _is_source_evidence_failure(row.error) or _is_transport_failure(
            row.error
        )
        if row.status == "failed" and not uncounted:
            state.consecutive_apply_failures += 1
        elif row.status == "completed":
            state.consecutive_apply_failures = 0
        condition = None
        reason = None
        if state.consecutive_apply_failures >= 3:
            condition = "apply_or_verification_failures"
            reason = "Three consecutive scheduled apply or verification stages failed"
        recent = (
            db.query(PaperCurationJob)
            .filter(
                PaperCurationJob.trigger.in_({"hf-daily-cron", "hf-trending-cron"}),
                PaperCurationJob.status.in_({"completed", "failed"}),
                *(
                    [PaperCurationJob.finished_at > state.acknowledged_at]
                    if state.acknowledged_at is not None
                    else []
                ),
            )
            .order_by(PaperCurationJob.finished_at.desc())
            .limit(25)
            .all()
        )
        failed = [item for item in recent if item.status == "failed"]
        transport_failures = [
            item for item in failed if _is_transport_failure(item.error)
        ]
        counted_failures = [
            item
            for item in failed
            if not _is_source_evidence_failure(item.error)
            and not _is_transport_failure(item.error)
        ]
        if len(recent) == 25 and len(transport_failures) / 25 > 0.50:
            condition = "runner_transport_failures"
            reason = (
                "More than half of the latest 25 scheduled stages lost their callbacks"
            )
        elif len(recent) == 25 and len(counted_failures) / 25 > 0.20:
            condition = "terminal_failure_rate"
            reason = "More than 20% of the latest 25 scheduled stages failed"
        if condition and state.paused_at is None:
            pause_scheduler(state, condition, reason, at=utc_now())
            logger.error("paper curation dispatch paused condition=%s", condition)

    @staticmethod
    def _merge_external_release(
        db: Session, workflow: PaperCurationWorkflow, paper_id: int | None
    ) -> None:
        """Move an earlier launch page's evals onto its ArXiv report first.

        Otherwise add-evals sees the report's scores as duplicates of the
        launch page and leaves the ArXiv paper without results. A merge that
        conflicts with existing rows is rolled back to its savepoint and
        recorded on the workflow, so evaluation proceeds and operators see it.
        """
        if paper_id is None:
            return
        try:
            stats = merge_external_release_duplicate(db, paper_id)
        except IntegrityError as error:
            logger.exception("external release merge failed for paper %s", paper_id)
            workflow.error = f"{RELEASE_MERGE_ERROR_PREFIX}{error.orig}"[:2000]
            return
        if (workflow.error or "").startswith(RELEASE_MERGE_ERROR_PREFIX):
            workflow.error = None
        if stats is not None:
            logger.info("merged external release into paper %s: %s", paper_id, stats)

    def _advance_workflow(
        self, db: Session, row: PaperCurationJob, settings: Settings
    ) -> None:
        if row.kind in BENCHMARK_GAP_KINDS:
            from backend.services.benchmark_gap_review_service import (  # noqa: PLC0415
                BenchmarkGapReviewService,
            )

            BenchmarkGapReviewService(db, settings, self).handle_terminal_job(row)
            return
        if row.parent_workflow_id is None:
            return
        workflow = db.get(PaperCurationWorkflow, row.parent_workflow_id)
        if workflow is None:
            return
        if row.status == "completed" and row.kind == "enrich-paper":
            evals_done = (
                db.query(PaperCurationJob.id)
                .filter(
                    PaperCurationJob.parent_workflow_id == workflow.id,
                    PaperCurationJob.kind == "add-evals",
                    PaperCurationJob.status == "completed",
                )
                .first()
            )
            if evals_done is not None:
                workflow.status = "completed"
                workflow.finished_at = workflow.finished_at or utc_now()
                return
            workflow.status = "running"
            exists = (
                db.query(PaperCurationJob)
                .filter(
                    PaperCurationJob.parent_workflow_id == workflow.id,
                    PaperCurationJob.kind == "add-evals",
                )
                .first()
            )
            if exists is None and workflow.evals_satisfied_by_job_id is None:
                self._merge_external_release(db, workflow, row.paper_id)
                self.enqueue(
                    db,
                    kind="add-evals",
                    paper_id=row.paper_id,
                    paper_route=row.paper_route,
                    paper_title=row.paper_title,
                    requested_by=row.requested_by,
                    settings=settings,
                    trigger=row.trigger,
                    parent_workflow_id=workflow.id,
                    cohort_date=workflow.cohort_date,
                    policy_version=workflow.policy_version,
                    priority=row.priority,
                    dispatch=False,
                    commit=False,
                )
            elif workflow.evals_satisfied_by_job_id is not None:
                workflow.status = "completed"
                workflow.finished_at = utc_now()
        elif row.status == "completed" and row.kind == "add-evals":
            self._merge_external_release(db, workflow, row.paper_id)
            workflow.status = "completed"
            workflow.finished_at = utc_now()
            if workflow.policy_version != EXTERNAL_PAPER_POLICY_VERSION:
                self._release_canary_backlog(db, workflow.policy_version, settings)
        elif row.status == "failed":
            if parse_failure_code(row.error) == AWAITING_MARKDOWN:
                workflow.status = "deferred"
                workflow.deferred_reason = "awaiting_markdown"
                workflow.error = None
                workflow.finished_at = None
                return
            if (
                row.retry_of_id is None
                and not _is_callback_validation_rejection(row)
                and "validation" not in (row.error or "").lower()
            ):
                self.enqueue(
                    db,
                    kind=row.kind,
                    paper_id=row.paper_id,
                    paper_route=row.paper_route,
                    paper_title=row.paper_title,
                    requested_by="hf-daily-cron-retry",
                    settings=settings,
                    trigger=row.trigger,
                    parent_workflow_id=workflow.id,
                    cohort_date=workflow.cohort_date,
                    policy_version=workflow.policy_version,
                    priority=row.priority,
                    dispatch=False,
                    retry_of_id=row.id,
                    commit=False,
                )
                workflow.status = "running"
            else:
                workflow.status = "partial" if row.kind == "add-evals" else "failed"
                workflow.error = row.error
                workflow.finished_at = utc_now()
        elif row.status == "canceled":
            workflow.status = "canceled"
            workflow.error = "Canceled by an administrator"
            workflow.finished_at = utc_now()

    def _release_canary_backlog(
        self, db: Session, policy_version: str, settings: Settings
    ) -> None:
        db.flush()
        state = db.get(PaperCurationSchedulerState, 1)
        if state is None or state.canary_released:
            return
        canary = (
            db.query(PaperCurationWorkflow)
            .filter(
                PaperCurationWorkflow.policy_version == policy_version,
                PaperCurationWorkflow.status != "deferred",
            )
            .all()
        )
        if not canary or any(
            item.status not in {"completed", "satisfied"} for item in canary
        ):
            return
        state.canary_released = True
        nonterminal = (
            db.query(PaperCurationWorkflow)
            .filter(PaperCurationWorkflow.status.in_({"queued", "running"}))
            .count()
        )
        capacity = max(0, settings.codex_curation_queue_depth - nonterminal)
        deferred = deferred_workflows_for_release(
            db, capacity, policy_version=policy_version
        )
        for deferred_workflow in deferred:
            paper = db.get(Paper, deferred_workflow.paper_id)
            if paper is None:
                deferred_workflow.status = "failed"
                deferred_workflow.error = "Paper was deleted before canary release"
                continue
            kind = (
                "add-evals"
                if deferred_workflow.enrich_satisfied_by_job_id
                else "enrich-paper"
            )
            self.enqueue(
                db,
                kind=kind,
                paper_id=paper.id,
                paper_route=get_paper_route_identifier(
                    paper.source, paper.arxiv_id, paper.id
                ),
                paper_title=paper.title,
                requested_by="hf-daily-cron",
                settings=settings,
                trigger="hf-daily-cron",
                parent_workflow_id=deferred_workflow.id,
                cohort_date=deferred_workflow.cohort_date,
                policy_version=deferred_workflow.policy_version,
                priority=100,
                dispatch=False,
                commit=False,
            )
            deferred_workflow.status = "queued"
            deferred_workflow.deferred_reason = None

    def cancel(
        self, db: Session, row: PaperCurationJob, settings: Settings
    ) -> CodexPaperJob:
        if row.status in TERMINAL_STATUSES:
            return self.serialize(row, settings)
        if (
            row.hf_job_id
            and settings.codex_jobs_token
            and row.status != AWAITING_MARKDOWN
        ):
            self._api(settings).cancel_job(
                job_id=row.hf_job_id, namespace=settings.codex_jobs_namespace
            )
        row.status = "canceled"
        row.finished_at = utc_now()
        self._fail_release_signal(db, row)
        self._advance_workflow(db, row, settings)
        db.commit()
        if not is_pi_shadow(row):
            self._release_model_shadows(db, settings, row)
        self.dispatch_next(db, settings)
        return self.serialize(row, settings)
