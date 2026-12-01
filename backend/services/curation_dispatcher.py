"""Pick the next curation job and launch it on Hugging Face Jobs."""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
import uuid
from datetime import timedelta

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models.database import (
    Paper,
    PaperCurationJob,
    PaperCurationSchedulerState,
    PaperCurationWorkflow,
    TrendingModelCandidate,
)
from backend.services.autonomous_capabilities import AutonomousCapabilityDenied
from backend.services.curation_autonomy import authorize_curation_launch
from backend.services.curation_job_policy import (
    ACTIVE_STATUSES,
    BENCHMARK_GAP_MAX_ACTIVE,
    BENCHMARK_GAP_TRIGGER,
    CURATOR_COMMAND,
    EXTERNAL_PAPER_MAX_ACTIVE,
    EXTERNAL_PAPER_POLICY_VERSION,
    NEW_BENCHMARK_MAX_ACTIVE,
    NEW_BENCHMARK_POLICY_PREFIX,
    PI_CURATOR_COMMAND,
    PI_SHADOW_KINDS,
    PI_SHADOW_TRIGGER,
    RADAR_TRIGGER,
    SCHEDULED_HEALTH_PAUSES,
    SCHEDULED_TRIGGERS,
    TERMINAL_STATUSES,
    THUMBNAIL_ARTWORK_MAX_ACTIVE,
    THUMBNAIL_ARTWORK_POLICY_VERSION,
    CanaryDispatchFailed,
    _now,
    curation_dispatch_lock,
    operator_retryable,
)
from backend.services.curation_pair_diff import curation_pair_diff
from backend.services.curation_priority_service import is_priority_paper
from backend.services.curation_runner import (
    _curator_skill_digest,
    _git_revision,
    _launch_error,
    _runner_fields,
    _store_bootstrap_bundle,
    is_pi_shadow,
    live_runner,
)
from backend.services.curation_scheduler_pause import pause_scheduler

logger = logging.getLogger(__name__)


class CurationDispatcher:
    def dispatch_next(self, db: Session, settings: Settings) -> None:
        """Fill configured shared capacity while reserving one slot for admin work."""
        if not settings.codex_jobs_enabled:
            return
        with curation_dispatch_lock(db):
            self._dispatch_next_locked(db, settings)

    def _dispatch_next_locked(self, db: Session, settings: Settings) -> None:
        while True:
            active = (
                db.query(PaperCurationJob)
                .filter(
                    PaperCurationJob.status.in_(ACTIVE_STATUSES),
                    PaperCurationJob.trigger != PI_SHADOW_TRIGGER,
                )
                .all()
            )
            if len(active) >= settings.codex_jobs_max_active:
                return
            scheduled_active = sum(
                item.trigger in SCHEDULED_TRIGGERS for item in active
            )
            benchmark_gap_active = sum(
                item.trigger == BENCHMARK_GAP_TRIGGER for item in active
            )
            scheduler_state = db.get(PaperCurationSchedulerState, 1)
            usage_allowed = self._scheduled_usage_allowed(db, scheduler_state)
            scheduled_allowed = bool(
                settings.codex_curation_scheduler_enabled
                and scheduler_state
                and scheduler_state.dispatch_enabled
                and scheduler_state.paused_at is None
                and usage_allowed
                and scheduled_active < settings.codex_jobs_max_scheduled_active
            )
            admin_rows = db.query(PaperCurationJob).filter(
                PaperCurationJob.status == "queued",
                PaperCurationJob.trigger.in_({"admin", "benchmark-promotion"}),
            )
            external_active = sum(
                item.policy_version == EXTERNAL_PAPER_POLICY_VERSION for item in active
            )
            if external_active >= EXTERNAL_PAPER_MAX_ACTIVE:
                admin_rows = admin_rows.filter(
                    PaperCurationJob.policy_version != EXTERNAL_PAPER_POLICY_VERSION
                )
            artwork_active = sum(
                item.policy_version == THUMBNAIL_ARTWORK_POLICY_VERSION
                for item in active
            )
            if artwork_active >= THUMBNAIL_ARTWORK_MAX_ACTIVE:
                admin_rows = admin_rows.filter(
                    PaperCurationJob.policy_version != THUMBNAIL_ARTWORK_POLICY_VERSION
                )
            new_benchmark_active = sum(
                (item.policy_version or "").startswith(NEW_BENCHMARK_POLICY_PREFIX)
                for item in active
            )
            if new_benchmark_active >= NEW_BENCHMARK_MAX_ACTIVE:
                admin_rows = admin_rows.filter(
                    ~PaperCurationJob.policy_version.startswith(
                        NEW_BENCHMARK_POLICY_PREFIX
                    )
                )
            row = admin_rows.order_by(
                PaperCurationJob.priority,
                PaperCurationJob.created_at,
                PaperCurationJob.id,
            ).first()
            if row is None and self._benchmark_review_allowed(
                settings, scheduler_state, usage_allowed
            ):
                row = self._next_benchmark_gap_row(db, kind="review-benchmark-gaps")
            if (
                row is None
                and scheduled_allowed
                and benchmark_gap_active < BENCHMARK_GAP_MAX_ACTIVE
            ):
                row = self._next_benchmark_gap_row(db)
            if row is None and scheduled_allowed:
                row = self._next_scheduled_row(db)
            if row is None:
                return
            self._dispatch_row(db, settings, row)
            if row.status == "failed":
                continue

    def dispatch_canary(
        self, db: Session, settings: Settings, row: PaperCurationJob
    ) -> PaperCurationJob:
        """Dispatch one selected scheduled row without resuming the scheduler."""
        if not settings.codex_jobs_enabled:
            raise RuntimeError("Codex Jobs are disabled")
        if not settings.codex_curation_scheduler_enabled:
            raise RuntimeError("Scheduled curation is disabled")
        with curation_dispatch_lock(db):
            return self._dispatch_canary_locked(db, settings, row)

    def _dispatch_canary_locked(
        self, db: Session, settings: Settings, row: PaperCurationJob
    ) -> PaperCurationJob:
        get_bind = getattr(db, "get_bind", None)
        bind = get_bind() if get_bind is not None else None
        if bind is not None and bind.dialect.name == "postgresql":
            db.refresh(row, with_for_update=True)
        if not operator_retryable(row):
            raise ValueError("Only scheduled curation jobs may be canary-dispatched")
        if row.status != "queued":
            raise ValueError("Canary dispatch requires a queued curation job")
        state = db.get(PaperCurationSchedulerState, 1)
        if (
            state is None
            or state.dispatch_enabled
            or state.paused_at is None
            or state.pause_condition != "operator"
        ):
            raise RuntimeError("Canary dispatch requires an explicit operator pause")
        if not self._scheduled_usage_allowed(db, state):
            raise RuntimeError("Canary dispatch is blocked by the token guardrail")
        active = (
            db.query(PaperCurationJob)
            .filter(
                PaperCurationJob.status.in_(ACTIVE_STATUSES),
                PaperCurationJob.trigger != PI_SHADOW_TRIGGER,
            )
            .all()
        )
        if len(active) >= settings.codex_jobs_max_active:
            raise RuntimeError("No Codex Job capacity is available")
        if row.trigger == BENCHMARK_GAP_TRIGGER:
            lane_active = sum(item.trigger == BENCHMARK_GAP_TRIGGER for item in active)
            lane_limit = BENCHMARK_GAP_MAX_ACTIVE
        else:
            lane_active = sum(
                item.trigger in {"hf-daily-cron", "hf-trending-cron"} for item in active
            )
            lane_limit = settings.codex_jobs_max_scheduled_active
        if lane_active >= lane_limit:
            raise RuntimeError("No scheduled curation capacity is available")
        self._dispatch_row(db, settings, row)
        if row.status != "running" or not row.hf_job_id:
            raise CanaryDispatchFailed(
                f"Canary job did not launch (terminal status: {row.status})"
            )
        return row

    @staticmethod
    def _next_trending_row(db: Session) -> PaperCurationJob | None:
        return (
            db.query(PaperCurationJob)
            .filter(
                PaperCurationJob.trigger.in_({"hf-trending-cron", RADAR_TRIGGER}),
                PaperCurationJob.status == "queued",
            )
            .order_by(
                PaperCurationJob.priority,
                PaperCurationJob.created_at,
                PaperCurationJob.id,
            )
            .first()
        )

    @staticmethod
    def _benchmark_review_allowed(
        settings: Settings,
        state: PaperCurationSchedulerState | None,
        usage_allowed: bool,
    ) -> bool:
        return bool(
            settings.codex_curation_scheduler_enabled
            and state
            and state.dispatch_enabled
            and (
                state.paused_at is None
                or state.pause_condition in SCHEDULED_HEALTH_PAUSES
            )
            and usage_allowed
        )

    @staticmethod
    def _next_benchmark_gap_row(
        db: Session, kind: str | None = None
    ) -> PaperCurationJob | None:
        query = db.query(PaperCurationJob).filter(
            PaperCurationJob.trigger == BENCHMARK_GAP_TRIGGER,
            PaperCurationJob.status == "queued",
        )
        if kind is not None:
            query = query.filter(PaperCurationJob.kind == kind)
        return query.order_by(
            PaperCurationJob.priority,
            PaperCurationJob.created_at,
            PaperCurationJob.id,
        ).first()

    @classmethod
    def _next_scheduled_row(cls, db: Session) -> PaperCurationJob | None:
        """Choose ready daily and X-trending work first, then keep workers busy."""
        daily = (
            db.query(PaperCurationJob)
            .join(Paper, Paper.id == PaperCurationJob.paper_id)
            .join(
                PaperCurationWorkflow,
                PaperCurationWorkflow.id == PaperCurationJob.parent_workflow_id,
            )
            .filter(
                is_priority_paper(),
                PaperCurationJob.trigger.in_({"hf-daily-cron", "hf-trending-cron"}),
                PaperCurationJob.status == "queued",
                PaperCurationWorkflow.status.in_({"queued", "running"}),
            )
            .order_by(
                PaperCurationJob.priority,
                Paper.hf_daily_featured_on.desc().nullslast(),
                PaperCurationJob.created_at,
                PaperCurationJob.id,
            )
            .first()
        )
        if daily is not None:
            return daily
        cutoff = _now() - timedelta(hours=24)
        overdue_active = (
            db.query(PaperCurationJob.id)
            .join(
                PaperCurationWorkflow,
                PaperCurationWorkflow.id == PaperCurationJob.parent_workflow_id,
            )
            .filter(
                PaperCurationJob.trigger.in_({"hf-daily-cron", "hf-trending-cron"}),
                PaperCurationJob.status.in_(ACTIVE_STATUSES),
                PaperCurationWorkflow.created_at < cutoff,
            )
            .first()
        )
        base = (
            db.query(PaperCurationJob)
            .join(
                PaperCurationWorkflow,
                PaperCurationWorkflow.id == PaperCurationJob.parent_workflow_id,
            )
            .filter(
                PaperCurationJob.trigger.in_({"hf-daily-cron", "hf-trending-cron"}),
                PaperCurationJob.status == "queued",
                PaperCurationWorkflow.status.in_({"queued", "running"}),
            )
        )
        if overdue_active is None:
            overdue = (
                base.filter(PaperCurationWorkflow.created_at < cutoff)
                .order_by(
                    PaperCurationWorkflow.created_at,
                    PaperCurationWorkflow.cohort_order,
                    PaperCurationJob.created_at,
                    PaperCurationJob.id,
                )
                .first()
            )
            if overdue is not None:
                return overdue
        trending = cls._next_trending_row(db)
        if trending is not None:
            return trending
        return base.order_by(
            PaperCurationJob.priority,
            PaperCurationJob.cohort_date.desc().nullslast(),
            PaperCurationWorkflow.cohort_order,
            PaperCurationJob.created_at,
            PaperCurationJob.id,
        ).first()

    def _dispatch_row(
        self, db: Session, settings: Settings, row: PaperCurationJob
    ) -> None:
        if row.trigger in SCHEDULED_TRIGGERS:
            try:
                authorize_curation_launch(db, row)
            except AutonomousCapabilityDenied as error:
                state = db.get(PaperCurationSchedulerState, 1)
                if state is not None:
                    reason = str(error)
                    pause_scheduler(
                        state,
                        "autonomous_policy_denied",
                        "Scheduled curation operator is disabled"
                        if reason == "operator_disabled"
                        else f"Scheduled curation authorization denied: {reason}",
                        at=_now(),
                    )
                db.commit()
                logger.error(
                    "paper curation dispatch paused condition=autonomous_policy_denied reason=%s",
                    error,
                )
                return
        if not is_pi_shadow(row):
            runner = live_runner(settings, row)
            if row.runner != runner:
                row.runner = runner
                for field, value in _runner_fields(settings, runner, row.kind).items():
                    setattr(row, field, value)
        pi = row.runner == "pi"
        if (
            not settings.codex_jobs_namespace
            or not settings.codex_jobs_token
            or not (
                settings.curation_pi_hf_token
                if pi
                else settings.codex_jobs_openai_api_key
            )
        ):
            row.status = "failed"
            row.error = "Hugging Face Jobs namespace or credentials are not configured."
            row.finished_at = _now()
            db.commit()
            if not is_pi_shadow(row):
                self._release_model_shadows(db, settings, row)
            return

        try:
            self._bind_active_release(db, row, settings)
            callback_token = secrets.token_urlsafe(32)
            row.status = "dispatching"
            row.callback_token_hash = hashlib.sha256(
                callback_token.encode()
            ).hexdigest()
            row.attempt_count += 1
            if row.kind == "resolve-model-paper" and row.candidate_id is not None:
                candidate = db.get(TrendingModelCandidate, row.candidate_id)
                if candidate is not None:
                    candidate.status = "resolving"
            signal = self._release_signal(db, row)
            if signal is not None:
                signal.status = "resolving"
            db.commit()
            image = self._verified_job_image(db, settings, row)
            image_name = image.rsplit("/", 1)[-1]
            if (
                not image.startswith("hf.co/spaces/")
                and "@sha256:" not in image
                and ":" not in image_name
            ):
                image = f"{image}:{row.repository_sha or _git_revision()}"
            remote = self._run_job_with_retry(
                settings=settings,
                row=row,
                callback_token=callback_token,
                image=image,
            )
            row.hf_job_id = str(remote.id)
            row.status = "running"
            row.started_at = _now()
            db.commit()
        except Exception as exc:
            row.status = "failed"
            row.error = _launch_error(exc)
            row.finished_at = _now()
            if row.kind == "resolve-model-paper" and row.candidate_id is not None:
                candidate = db.get(TrendingModelCandidate, row.candidate_id)
                if candidate is not None:
                    candidate.status = "failed"
                    candidate.rejection_reason = row.error
                    candidate.processed_at = _now()
            self._fail_release_signal(db, row)
            self._advance_workflow(db, row, settings)
            db.commit()
        if not pi and row.status == "running":
            self._pair_pi_shadow(db, settings, row)
        if not is_pi_shadow(row):
            self._release_model_shadows(db, settings, row)

    @staticmethod
    def _model_shadows(db: Session, row: PaperCurationJob) -> list[PaperCurationJob]:
        return (
            db.query(PaperCurationJob)
            .filter(
                PaperCurationJob.paired_job_id == row.id,
                PaperCurationJob.trigger == PI_SHADOW_TRIGGER,
                PaperCurationJob.runner == "codex",
                PaperCurationJob.status == "queued",
            )
            .all()
        )

    def _release_model_shadows(
        self, db: Session, settings: Settings, row: PaperCurationJob
    ) -> None:
        """Launch an admin job's queued model shadows from its starting context.

        A shadow that cannot start beside its job is canceled, never left queued.
        """
        if row.trigger != "admin" or row.status not in {
            "running",
            *TERMINAL_STATUSES,
        }:
            return
        for shadow in self._model_shadows(db, row):
            if row.status != "running":
                shadow.status = "canceled"
                shadow.finished_at = _now()
                db.commit()
                continue
            from backend.services.codex_curation_callback_service import (  # noqa: PLC0415
                CodexCurationPaperNotFoundError,
            )

            try:
                shadow.context_snapshot = self._shadow_context(db, settings, row)
                db.commit()
            except (CodexCurationPaperNotFoundError, SQLAlchemyError):
                db.rollback()
                logger.exception("Model shadow context failed for job %s", row.id)
                shadow.status = "failed"
                shadow.error = "Starting context unavailable"
                shadow.finished_at = _now()
                db.commit()
                continue
            self._dispatch_row(db, settings, shadow)

    def _shadow_context(
        self, db: Session, settings: Settings, codex_row: PaperCurationJob
    ) -> dict:
        from backend.services.codex_curation_callback_service import (  # noqa: PLC0415
            CodexCurationCallbackService,
        )

        context = CodexCurationCallbackService(db, job_service=self).context(
            codex_row, settings
        )
        context.pop("job", None)
        context.pop("retry_feedback", None)
        return jsonable_encoder(context)

    @staticmethod
    def _pi_shadow_sampled(settings: Settings, row: PaperCurationJob) -> bool:
        """Pick a stable share of papers, so both of a paper's stages pair."""
        if (
            settings.curation_pi_shadow_sample_rate <= 0
            or not settings.curation_pi_jobs_image
            or not settings.curation_pi_hf_token
            or row.trigger != "hf-daily-cron"
            or row.kind not in PI_SHADOW_KINDS
            or row.paper_id is None
            or row.retry_of_id is not None
        ):
            return False
        digest = hashlib.sha256(f"pi-shadow:{row.paper_id}".encode()).digest()
        return (
            int.from_bytes(digest[:4], "big") / 2**32
            < settings.curation_pi_shadow_sample_rate
        )

    def _pair_pi_shadow(
        self, db: Session, settings: Settings, codex_row: PaperCurationJob
    ) -> None:
        """Start a shadow Pi job on the same stage and starting context, if room.

        Pairing is best effort: a full Pi pool skips the pair instead of
        queueing it, and no Pi failure may hold back the Codex job.
        """
        if not self._pi_shadow_sampled(settings, codex_row):
            return
        active = (
            db.query(func.count(PaperCurationJob.id))
            .filter(
                PaperCurationJob.trigger == PI_SHADOW_TRIGGER,
                PaperCurationJob.runner == "pi",
                PaperCurationJob.status.in_(ACTIVE_STATUSES),
            )
            .scalar()
        )
        if active >= settings.curation_pi_shadow_max_active:
            logger.info("Pi shadow pool full; skipped pairing job %s", codex_row.id)
            return
        from backend.services.codex_curation_callback_service import (  # noqa: PLC0415
            CodexCurationPaperNotFoundError,
        )

        try:
            context = self._shadow_context(db, settings, codex_row)
            row = PaperCurationJob(
                id=uuid.uuid4(),
                kind=codex_row.kind,
                paper_id=codex_row.paper_id,
                paper_route=codex_row.paper_route,
                paper_title=codex_row.paper_title,
                requested_by=PI_SHADOW_TRIGGER,
                status="queued",
                trigger=PI_SHADOW_TRIGGER,
                cohort_date=codex_row.cohort_date,
                policy_version=codex_row.policy_version,
                priority=codex_row.priority,
                repository_sha=codex_row.repository_sha,
                skill_sha256=codex_row.skill_sha256,
                bootstrap_bundle_sha256=codex_row.bootstrap_bundle_sha256,
                validator_version=codex_row.validator_version,
                runner="pi",
                paired_job_id=codex_row.id,
                context_snapshot=context,
                **_runner_fields(settings, "pi", codex_row.kind),
            )
            db.add(row)
            db.commit()
        except (CodexCurationPaperNotFoundError, SQLAlchemyError):
            db.rollback()
            logger.exception("Pi shadow pairing failed for job %s", codex_row.id)
            return
        self._dispatch_row(db, settings, row)

    @staticmethod
    def _record_pair_diff(db: Session, row: PaperCurationJob) -> None:
        """Store the comparison on the Pi job once both jobs of a pair are done.

        Both completions of a pair serialize on the Pi row: a Pi completion
        holds it (flushed, so a concurrent Codex completion waits), and a Codex
        completion locks and re-reads it. Whichever commits second sees both
        jobs terminal, so concurrent completions cannot both skip the diff.
        Sessions do not autoflush, so pending terminal states (a reconcile
        batch may end both halves) are flushed before the locked re-read.
        """
        pi = is_pi_shadow(row)
        if not pi and (
            row.trigger not in {"hf-daily-cron", "admin"}
            or row.kind not in PI_SHADOW_KINDS
        ):
            return
        db.flush()
        if pi:
            pi_row = row
            codex_row = db.get(PaperCurationJob, row.paired_job_id)
        else:
            codex_row = row
            pi_row = (
                db.query(PaperCurationJob)
                .filter(
                    PaperCurationJob.paired_job_id == row.id,
                    PaperCurationJob.trigger == PI_SHADOW_TRIGGER,
                )
                .first()
            )
            if pi_row is not None:
                db.refresh(pi_row, with_for_update=True)
        if (
            pi_row is None
            or codex_row is None
            or pi_row.status not in TERMINAL_STATUSES
            or pi_row.status == "canceled"
            or codex_row.status not in TERMINAL_STATUSES
        ):
            return
        pi_row.pair_diff = curation_pair_diff(codex_row, pi_row)

    @staticmethod
    def _bind_active_release(
        db: Session, row: PaperCurationJob, settings: Settings
    ) -> None:
        """Bind an unstarted queue row to the release that will serve bootstrap."""
        revision = _git_revision()
        if len(revision) != 40:
            raise RuntimeError("Active curation release revision is unavailable")
        if row.repository_sha == revision:
            return
        previous = row.repository_sha
        row.repository_sha = revision
        row.skill_sha256 = _curator_skill_digest(row.kind)
        row.bootstrap_bundle_sha256 = _store_bootstrap_bundle(db, revision)
        runner = row.runner
        fields = _runner_fields(settings, runner, row.kind)
        if is_pi_shadow(row) and runner == "codex":
            fields.pop("model")
        for field, value in fields.items():
            setattr(row, field, value)
        row.validator_version = "scheduled-policy-v1"
        logger.info(
            "rebound queued curation job %s from release %s to %s",
            row.id,
            previous,
            revision,
        )

    def _verified_job_image(
        self, db: Session, settings: Settings, row: PaperCurationJob
    ) -> str:
        if row.runner == "pi":
            if not settings.curation_pi_jobs_image:
                raise RuntimeError(
                    "Pi curator image is not configured (PWC_CURATION_PI_JOBS_IMAGE)"
                )
            return settings.curation_pi_jobs_image
        if not settings.codex_jobs_image:
            raise RuntimeError("Curator image is not configured (PWC_CODEX_JOBS_IMAGE)")
        image = settings.codex_jobs_image.replace(
            "{sha}", row.repository_sha or _git_revision()
        )
        prefix = "hf.co/spaces/"
        if not image.startswith(prefix):
            return image
        expected = settings.codex_jobs_image_revision
        if not expected:
            raise RuntimeError("Curator Space revision is not configured")
        repo_id = image.removeprefix(prefix)
        observed = None
        for attempt in range(3):
            try:
                observed = self._api(settings).space_info(repo_id=repo_id).sha
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        if observed == expected:
            return image
        if row.trigger in SCHEDULED_TRIGGERS:
            state = db.get(PaperCurationSchedulerState, 1)
            if state is not None:
                pause_scheduler(
                    state,
                    "curator_image_revision_mismatch",
                    f"Curator Space revision changed from {expected} to {observed}",
                    at=_now(),
                )
                db.commit()
        raise RuntimeError(
            f"Curator Space revision mismatch: expected {expected}, observed {observed}"
        )

    def _run_job_with_retry(
        self,
        *,
        settings: Settings,
        row: PaperCurationJob,
        callback_token: str,
        image: str,
    ):
        runner = row.runner
        defaults = _runner_fields(settings, runner, row.kind)
        command = PI_CURATOR_COMMAND if runner == "pi" else CURATOR_COMMAND
        env = {
            "PWC_CURATION_API_URL": settings.codex_jobs_api_url.rstrip("/"),
            "PWC_CURATION_JOB_ID": str(row.id),
            "PWC_CURATION_KIND": row.kind,
            "PWC_GIT_SHA": row.repository_sha or _git_revision(),
            "PWC_CURATION_TRIGGER": row.trigger,
            "PWC_CURATION_MODEL": row.model or defaults["model"],
            "PWC_CURATION_REASONING_EFFORT": row.reasoning_effort
            or defaults["reasoning_effort"],
            "PWC_CODEX_CLI_VERSION": row.codex_cli_version
            or defaults["codex_cli_version"],
        }
        secrets_env = {
            "PWC_CURATION_JOB_TOKEN": callback_token,
            "PWC_PAPER_MARKDOWN_HF_TOKEN": settings.hf_token,
        }
        if runner == "pi":
            env["PWC_CURATION_PI_PROVIDER"] = settings.curation_pi_provider
            env["PWC_CURATION_PI_BILL_TO"] = settings.curation_pi_bill_to
            secrets_env["HF_TOKEN"] = settings.curation_pi_hf_token
        else:
            secrets_env["OPENAI_API_KEY"] = settings.codex_jobs_openai_api_key

        def launch():
            return self._api(settings).run_job(
                image=image,
                command=[
                    "bash",
                    "-lc",
                    f"sleep 2; {command}" if row.retry_of_id is not None else command,
                ],
                env=env,
                secrets=secrets_env,
                flavor="cpu-basic",
                timeout=f"{2100 if row.kind == 'add-evals' else 1500}s",
                name=f"pwc-{row.kind}-{row.id}",
                labels={
                    "product": "paperswithcode",
                    "workflow": "paper-curation",
                    "pwc_job_id": str(row.id),
                    "paper_id": str(row.paper_id) if row.paper_id is not None else "",
                    "candidate_id": (
                        str(row.candidate_id)
                        if row.candidate_id is not None
                        else str(row.benchmark_candidate_id)
                        if row.benchmark_candidate_id is not None
                        else str(row.release_signal_id)
                        if row.release_signal_id is not None
                        else ""
                    ),
                    "kind": row.kind,
                    "runner": runner,
                },
                namespace=settings.codex_jobs_namespace,
            )

        for attempt in range(3):
            try:
                return launch()
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        raise AssertionError("unreachable")
