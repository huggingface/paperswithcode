"""Read models of curation jobs for the admin dashboard and paper history."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models.curation_jobs import (
    CodexPaperJob,
    CodexPaperJobCounts,
    CodexPaperJobsResponse,
    PaperCurationHistoryResponse,
)
from backend.models.database import (
    BenchmarkCurationCandidate,
    BenchmarkCurationEvidence,
    PaperCurationJob,
    PaperCurationSchedulerState,
    PaperCurationWorkflow,
)
from backend.services.curation_job_policy import (
    SCHEDULED_TRIGGERS,
)
from backend.services.curation_runner import (
    runner_summary,
)
from backend.services.curation_thumbnail_queue_service import (
    serialize_thumbnail,
)
from backend.services.curation_trace_service import agent_trace_url, trace_folder_url
from backend.utils.time import utc_now


class CurationJobViews:
    @staticmethod
    def serialize(row: PaperCurationJob, settings: Settings) -> CodexPaperJob:
        return CodexPaperJob(
            id=row.id,
            paper_id=int(row.paper_id) if row.paper_id is not None else None,
            candidate_id=row.candidate_id,
            benchmark_candidate_id=row.benchmark_candidate_id,
            release_signal_id=row.release_signal_id,
            paper_route=row.paper_route,
            paper_title=row.paper_title,
            requested_by=row.requested_by,
            kind=row.kind,
            status=row.status,
            hf_job_id=row.hf_job_id,
            hf_job_url=(
                f"https://huggingface.co/jobs/{settings.codex_jobs_namespace}/{row.hf_job_id}"
                if row.hf_job_id
                else None
            ),
            created_at=row.created_at,
            started_at=row.started_at,
            finished_at=row.finished_at,
            submitted_at=row.submitted_at,
            applied_at=row.applied_at,
            report=row.report,
            error=row.error,
            attempt_count=row.attempt_count,
            thumbnail=(
                serialize_thumbnail(row)
                if row.thumbnail_requested_at is not None
                else None
            ),
            parent_workflow_id=row.parent_workflow_id,
            trigger=row.trigger,
            cohort_date=row.cohort_date,
            policy_version=row.policy_version,
            priority=row.priority,
            repository_sha=row.repository_sha,
            skill_sha256=row.skill_sha256,
            prompt_sha256=row.prompt_sha256,
            model=row.model,
            reasoning_effort=row.reasoning_effort,
            codex_cli_version=row.codex_cli_version,
            trace_status=row.trace_status,
            trace_uri=row.trace_uri,
            trace_sha256=row.trace_sha256,
            trace_files_url=trace_folder_url(row.trace_uri),
            agent_trace_url=agent_trace_url(
                row.trace_uri,
                row.trace_session_sha256,
            ),
            proposal=row.proposal,
            validation_summary=row.validation_summary,
            mutation_result=row.mutation_result,
            url_candidates=row.url_candidates,
            input_tokens=row.input_tokens,
            output_tokens=row.output_tokens,
            duration_ms=row.duration_ms,
            audit_status=row.audit_status,
            runner=row.runner,
            paired_job_id=row.paired_job_id,
            pair_diff=row.pair_diff,
        )

    def get(
        self, db: Session, job_id: uuid.UUID, settings: Settings
    ) -> CodexPaperJob | None:
        self.reconcile_if_due(db, settings)
        row = db.get(PaperCurationJob, job_id)
        return self.serialize(row, settings) if row else None

    def list_jobs(
        self,
        db: Session,
        settings: Settings,
        *,
        limit: int = 100,
        trigger: str | None = None,
        status: str | None = None,
        policy_version: str | None = None,
        cohort_date: date | None = None,
        review_status: str | None = None,
        runner: str | None = None,
    ) -> CodexPaperJobsResponse:
        """Return recent curation history plus counts for the full durable queue."""
        self.reconcile_if_due(db, settings)
        query = db.query(PaperCurationJob)
        if trigger:
            query = query.filter(PaperCurationJob.trigger == trigger)
        if runner:
            query = query.filter(PaperCurationJob.runner == runner)
        if status:
            query = query.filter(PaperCurationJob.status == status)
        if policy_version:
            query = query.filter(PaperCurationJob.policy_version == policy_version)
        if cohort_date:
            query = query.filter(PaperCurationJob.cohort_date == cohort_date)
        if review_status:
            query = query.filter(PaperCurationJob.audit_status == review_status)
        rows = (
            query.order_by(
                PaperCurationJob.created_at.desc(), PaperCurationJob.id.desc()
            )
            .limit(limit)
            .all()
        )
        counts = CodexPaperJobCounts()
        for job_status, count in (
            db.query(PaperCurationJob.status, func.count(PaperCurationJob.id))
            .group_by(PaperCurationJob.status)
            .all()
        ):
            setattr(counts, job_status, int(count))
            counts.total += int(count)
        workflow_query = db.query(PaperCurationWorkflow)
        if policy_version:
            workflow_query = workflow_query.filter(
                PaperCurationWorkflow.policy_version == policy_version
            )
        if cohort_date:
            workflow_query = workflow_query.filter(
                PaperCurationWorkflow.cohort_date == cohort_date
            )
        if status:
            workflow_query = workflow_query.filter(
                PaperCurationWorkflow.status == status
            )
        if review_status:
            workflow_query = workflow_query.filter(
                PaperCurationWorkflow.review_status == review_status
            )
        workflows = (
            workflow_query.order_by(
                PaperCurationWorkflow.created_at.desc(), PaperCurationWorkflow.id.desc()
            )
            .limit(limit)
            .all()
        )
        workflow_payload = []
        for workflow in workflows:
            jobs = sorted(
                workflow.jobs, key=lambda item: (item.created_at, str(item.id))
            )
            workflow_payload.append(
                {
                    "id": str(workflow.id),
                    "paper_id": workflow.paper_id,
                    "cohort_date": workflow.cohort_date.isoformat(),
                    "policy_version": workflow.policy_version,
                    "status": workflow.status,
                    "review_status": workflow.review_status,
                    "dependency_override": workflow.dependency_override,
                    "deferred_reason": workflow.deferred_reason,
                    "error": workflow.error,
                    "created_at": workflow.created_at.isoformat(),
                    "finished_at": workflow.finished_at.isoformat()
                    if workflow.finished_at
                    else None,
                    "stages": [
                        self.serialize(job, settings).model_dump(mode="json")
                        for job in jobs
                    ],
                }
            )
        benchmark_candidates = []
        for candidate in (
            db.query(BenchmarkCurationCandidate)
            .order_by(
                BenchmarkCurationCandidate.status,
                BenchmarkCurationCandidate.distinct_paper_count.desc(),
                BenchmarkCurationCandidate.last_seen_at.desc(),
            )
            .limit(100)
            .all()
        ):
            evidence_rows = (
                db.query(BenchmarkCurationEvidence)
                .filter(BenchmarkCurationEvidence.candidate_id == candidate.id)
                .order_by(BenchmarkCurationEvidence.created_at)
                .all()
            )
            benchmark_candidates.append(
                {
                    "id": str(candidate.id),
                    "canonical_name": candidate.canonical_name,
                    "gap_type": candidate.gap_type,
                    "canonical_url": candidate.canonical_url,
                    "task_ids": candidate.task_ids,
                    "aliases": candidate.aliases,
                    "status": candidate.status,
                    "distinct_paper_count": candidate.distinct_paper_count,
                    "confidence": candidate.confidence,
                    "first_seen_at": candidate.first_seen_at.isoformat(),
                    "last_seen_at": candidate.last_seen_at.isoformat(),
                    "promoted_at": (
                        candidate.promoted_at.isoformat()
                        if candidate.promoted_at
                        else None
                    ),
                    "review_reason": candidate.review_reason,
                    "reviewed_at": (
                        candidate.reviewed_at.isoformat()
                        if candidate.reviewed_at
                        else None
                    ),
                    "deferred_until": (
                        candidate.deferred_until.isoformat()
                        if candidate.deferred_until
                        else None
                    ),
                    "merged_into_id": (
                        str(candidate.merged_into_id)
                        if candidate.merged_into_id
                        else None
                    ),
                    "resolution": candidate.resolution,
                    "evidence_paper_ids": sorted(
                        {int(item.paper_id) for item in evidence_rows}
                    ),
                }
            )
        scheduler_state = db.get(PaperCurationSchedulerState, 1)
        scheduled_usage = self._scheduled_usage_snapshot(db, scheduler_state)
        oldest_scheduled = (
            db.query(func.min(PaperCurationJob.created_at))
            .filter(
                PaperCurationJob.trigger.in_({"hf-daily-cron", "hf-trending-cron"}),
                PaperCurationJob.status == "queued",
            )
            .scalar()
        )
        return CodexPaperJobsResponse(
            timestamp=utc_now(),
            jobs=[self.serialize(row, settings) for row in rows],
            summary=counts,
            workflows=workflow_payload,
            benchmark_candidates=benchmark_candidates,
            scheduler={
                "dispatch_enabled": bool(
                    scheduler_state and scheduler_state.dispatch_enabled
                ),
                "paused_at": scheduler_state.paused_at.isoformat()
                if scheduler_state and scheduler_state.paused_at
                else None,
                "pause_reason": scheduler_state.pause_reason
                if scheduler_state
                else None,
                "pause_condition": scheduler_state.pause_condition
                if scheduler_state
                else None,
                "canary_released": bool(
                    scheduler_state and scheduler_state.canary_released
                ),
                "oldest_scheduled_queued_at": oldest_scheduled.isoformat()
                if oldest_scheduled
                else None,
                "queue_age_level": (
                    "critical"
                    if oldest_scheduled
                    and oldest_scheduled < utc_now() - timedelta(hours=5)
                    else "warning"
                    if oldest_scheduled
                    and oldest_scheduled < utc_now() - timedelta(hours=3)
                    else "healthy"
                ),
                "usage": scheduled_usage,
                "runners": runner_summary(db, settings),
            },
        )

    def paper_history(
        self, db: Session, settings: Settings, paper_id: int, *, limit: int = 50
    ) -> PaperCurationHistoryResponse:
        """Return one paper's curation jobs, including its workflows' stages."""
        self.reconcile_if_due(db, settings)
        workflow_ids = select(PaperCurationWorkflow.id).where(
            PaperCurationWorkflow.paper_id == paper_id
        )
        rows = (
            db.query(PaperCurationJob)
            .filter(
                or_(
                    PaperCurationJob.paper_id == paper_id,
                    PaperCurationJob.parent_workflow_id.in_(workflow_ids),
                )
            )
            .order_by(PaperCurationJob.created_at.desc(), PaperCurationJob.id.desc())
            .limit(limit)
            .all()
        )
        held_job_ids = [
            row.id
            for row in rows
            if row.status == "queued" and row.trigger in SCHEDULED_TRIGGERS
        ]
        scheduler_pause = None
        state = db.get(PaperCurationSchedulerState, 1) if held_job_ids else None
        enabled = settings.codex_curation_scheduler_enabled
        if held_job_ids and (
            not enabled
            or state is None
            or state.paused_at is not None
            or not state.dispatch_enabled
        ):
            reason = state.pause_reason if state else None
            if not enabled:
                reason = reason or "scheduler disabled in settings"
            scheduler_pause = {
                "dispatch_enabled": bool(enabled and state and state.dispatch_enabled),
                "paused_at": state.paused_at.isoformat()
                if state and state.paused_at
                else None,
                "pause_reason": reason,
                "pause_condition": state.pause_condition if state else None,
                "job_ids": [str(job_id) for job_id in held_job_ids],
            }
        return PaperCurationHistoryResponse(
            paper_id=paper_id,
            jobs=[self.serialize(row, settings) for row in rows],
            scheduler_pause=scheduler_pause,
        )
