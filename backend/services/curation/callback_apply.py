"""Apply a validated curator mutation: evaluations, removals, enrichment and benchmark gaps."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from backend.config import get_settings
from backend.models.curation import ApplyMutationRequest
from backend.models.database import (
    Evaluation,
    Paper,
    PaperMethod,
    PaperMethodEvidence,
    PaperMethodExclusion,
    PaperTask,
    TrendingModelCandidate,
)
from backend.models.evaluations import EvaluationUpdateRequest
from backend.services.autonomous.capabilities import (
    AutonomousCapabilityDenied,
)
from backend.services.autonomous.operations_repository import RunContext
from backend.services.benchmark_gap_review_service import BenchmarkGapReviewService
from backend.services.benchmark_gap_service import BenchmarkGapService
from backend.services.curation.callback_rules import (
    CodexCurationMutationClosedError,
    CodexCurationPaperNotFoundError,
    _evaluation_harness_clause,
    _proposal_identity,
    _row_identity,
    _requires_scheduled_dispatch_pause,
    _retryable_validation,
    as_catalog_validation_error,
)
from backend.services.curation.job_policy import (
    BENCHMARK_GAP_KINDS,
)
from backend.services.curation.organizations import (
    CurationOrganizationService,
)
from backend.services.curation.scheduler_pause import pause_scheduler
from backend.services.paper_thumbnails.curation_queue import (
    queue_missing_paper_thumbnail,
    queue_thumbnail,
    serialize_thumbnail,
)
from backend.services.evaluation_service import RankScopes
from backend.services.leaderboard_sync.ownership import is_sync_managed
from backend.services.model_release_signal_service import (
    ReleaseSignalResolutionService,
)
from backend.services.papers.method_links import upsert_evidence_links
from backend.services.trending_model_resolution_service import (
    TrendingModelResolutionService,
)


class CurationCallbackApply:
    def apply(
        self,
        row,
        body: ApplyMutationRequest,
        *,
        autonomous_context: RunContext | None = None,
    ) -> dict[str, Any]:
        if row.trigger != "admin":
            if autonomous_context is None:
                raise AutonomousCapabilityDenied("autonomous_run_context_required")
            self.authorize_autonomous_callback(row, body, context=autonomous_context)
        return self._apply_authorized(row, body)

    def _apply_authorized(self, row, body: ApplyMutationRequest) -> dict[str, Any]:
        if row.kind in BENCHMARK_GAP_KINDS:
            return self._apply_benchmark_gap(row, body)
        if row.kind == "resolve-model-paper":
            try:
                if hasattr(self.db, "refresh"):
                    self.db.refresh(row, with_for_update=True)
                self._validate_mutation(row, body)
                assert body.resolve_model_paper is not None
                if row.release_signal_id is not None:
                    validator_version = "release-radar-policy-v1"
                    result = ReleaseSignalResolutionService(self.db).apply(
                        row.release_signal_id,
                        body.resolve_model_paper,
                        commit=False,
                    )
                else:
                    validator_version = "trending-model-policy-v1"
                    allowed_paper_ids = None
                    if body.resolve_model_paper.decision == "accept":
                        candidate = self.db.get(
                            TrendingModelCandidate, row.candidate_id
                        )
                        if candidate is None:
                            raise CodexCurationPaperNotFoundError(
                                "Trending model candidate not found"
                            )
                        allowed_paper_ids = self._allowed_resolution_paper_ids(
                            candidate
                        )
                    result = TrendingModelResolutionService(self.db).apply(
                        row.candidate_id,
                        body.resolve_model_paper,
                        allowed_paper_ids=allowed_paper_ids,
                        commit=False,
                    )
                now = datetime.now(UTC)
                row.submitted_at = now
                row.applied_at = now
                row.proposal = body.model_dump(mode="json")
                row.validation_summary = {
                    "status": "accepted",
                    "validator_version": validator_version,
                    "post_write_verification": "passed",
                }
                row.mutation_result = result
                if result["status"] == "resolved":
                    paper = self.db.get(Paper, result["paper_id"])
                    queue_missing_paper_thumbnail(self.db, row, paper)
                self.db.commit()
                return dict(result)
            except Exception as raised:
                exc = as_catalog_validation_error(raised)
                self.db.rollback()
                mutation_closed = isinstance(exc, CodexCurationMutationClosedError)
                rejected = (
                    self.db.get(type(row), row.id) if not mutation_closed else None
                )
                if rejected is not None:
                    retryable_validation = _retryable_validation(rejected, exc)
                    rejected.proposal = body.model_dump(mode="json")
                    rejected.validation_summary = {
                        "status": "rejected",
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:2_000],
                        "retryable": retryable_validation,
                    }
                    if not retryable_validation:
                        rejected.submitted_at = datetime.now(UTC)
                    self.db.commit()
                if exc is not raised:
                    raise exc from None
                raise
        gap_service = BenchmarkGapService(self.db)
        accepted_gaps: list[dict] = []
        rejected_gaps: list[dict] = []
        before_state: dict[str, Any] = {"paper_id": row.paper_id}
        try:
            gap_paper = (
                self.db.get(Paper, row.paper_id) if body.benchmark_gaps else None
            )
            source_documents = (row.url_candidates or {}).get("source_documents") or []
            accepted_gaps, rejected_gaps = gap_service.validate(
                body.benchmark_gaps,
                paper=gap_paper,
                source_documents=source_documents,
            )
            if rejected_gaps and row.trigger != "admin":
                details = "; ".join(
                    f"#{item['index']}: {item['error']}" for item in rejected_gaps
                )
                raise ValueError(
                    f"Scheduled benchmark gap validation failed: {details}"
                )
            if hasattr(self.db, "refresh"):
                self.db.refresh(row, with_for_update=True)
            self._validate_mutation(row, body)
            before_state = self._mutation_projection(row, body)
            validation = self._validate_scheduled_policy(row, body)
            created = 0
            updated = 0
            removed = 0
            skipped_duplicates: list[dict[str, Any]] = []
            organization_links = None
            skipped_removed: list[dict[str, Any]] = []
            replaced_removals: set[int] = set()
            if row.kind == "add-evals":
                (
                    created,
                    updated,
                    removed,
                    skipped_duplicates,
                    skipped_removed,
                    replaced_removals,
                ) = self._apply_add_evals(row, body)
            else:
                organization_links = self._apply_enrichment(row, body)

            if hasattr(self.db, "flush"):
                self.db.flush()
            after_state = self._mutation_projection(row, body)
            self._verify_after_state(
                row,
                body,
                after_state,
                [*skipped_duplicates, *skipped_removed],
                replaced_removals,
            )

            before_evaluations = {
                int(item["id"]): item for item in before_state.get("evaluations", [])
            }
            after_evaluations = {
                int(item["id"]): item for item in after_state.get("evaluations", [])
            }
            changed_existing_evaluations = sorted(
                evaluation_id
                for evaluation_id, before in before_evaluations.items()
                if after_evaluations.get(evaluation_id) != before
            )
            flagged_existing_evaluations = (
                changed_existing_evaluations if row.trigger != "admin" else []
            )

            gap_results = (
                gap_service.persist(
                    paper_id=row.paper_id, job_id=row.id, gaps=accepted_gaps
                )
                if accepted_gaps
                else []
            )

            thumbnail_queued = bool(
                body.enrich
                and (body.enrich.regenerate_thumbnail or body.enrich.thumbnail_source)
            )
            changed = (
                before_state != after_state
                or created + updated + removed > 0
                or thumbnail_queued
            )
            row.submitted_at = datetime.now(UTC)
            if changed:
                row.applied_at = row.submitted_at
            row.proposal = body.model_dump(mode="json")
            row.validation_summary = {
                **validation,
                "post_write_verification": "passed",
                "existing_evaluation_rows_affected": sorted(
                    {int(item["id"]) for item in before_state.get("evaluations", [])}
                ),
                "manual_or_legacy_evaluation_rows_affected": (
                    flagged_existing_evaluations
                ),
                "requires_prominent_review": bool(flagged_existing_evaluations),
                "benchmark_gaps_accepted": len(accepted_gaps),
                "benchmark_gaps_rejected": rejected_gaps,
            }
            row.mutation_result = {
                "status": "applied" if changed else "no_changes",
                "evaluations_created": created,
                "evaluations_updated": updated,
            }
            if row.trigger != "admin":
                row.mutation_result.update(
                    before_state=before_state,
                    after_state=after_state,
                )
            if body.benchmark_gaps or row.trigger != "admin":
                row.mutation_result.update(
                    benchmark_gap_candidates=gap_results,
                    benchmark_gaps_rejected=rejected_gaps,
                )
            if removed:
                row.mutation_result["evaluations_removed"] = removed
            if skipped_duplicates:
                row.mutation_result["evaluations_skipped_duplicates"] = (
                    skipped_duplicates
                )
            if skipped_removed:
                row.mutation_result["evaluations_skipped_removed"] = skipped_removed
            if organization_links:
                row.mutation_result["organizations"] = organization_links
            if row.kind == "add-evals":
                skipped = self._skipped_configured_leaderboards(body)
                if skipped:
                    row.mutation_result["skipped_configured_leaderboards"] = skipped
            self.db.commit()
        except Exception as raised:
            exc = as_catalog_validation_error(raised)
            from backend.models.database import PaperCurationSchedulerState

            if hasattr(self.db, "rollback"):
                self.db.rollback()
            mutation_closed = isinstance(exc, CodexCurationMutationClosedError)
            rejected_row = (
                self.db.get(type(row), row.id)
                if not mutation_closed
                and hasattr(self.db, "get")
                and hasattr(row, "id")
                else None
            )
            should_commit = False
            if rejected_row is not None:
                retryable_validation = _retryable_validation(rejected_row, exc)
                rejected_row.proposal = body.model_dump(mode="json")
                rejected_row.validation_summary = {
                    "status": "rejected",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:2_000],
                    "before_state": before_state,
                    "benchmark_gaps_rejected": rejected_gaps,
                    "retryable": retryable_validation,
                }
                if not retryable_validation:
                    rejected_row.submitted_at = datetime.now(UTC)
                should_commit = True
            if (
                not mutation_closed
                and row.trigger != "admin"
                and _requires_scheduled_dispatch_pause(exc)
            ):
                state = self.db.get(PaperCurationSchedulerState, 1)
                if state is not None:
                    pause_scheduler(
                        state,
                        "server_invariant",
                        "Scheduled callback proposal breached a server-side invariant",
                    )
                    should_commit = True
            if should_commit:
                self.db.commit()
            if exc is not raised:
                raise exc from None
            raise

        response: dict[str, Any] = dict(row.mutation_result)
        if body.benchmark_gaps or row.trigger != "admin":
            response["benchmark_gap_candidates"] = gap_results
            response["benchmark_gaps_rejected"] = rejected_gaps
        if row.thumbnail_requested_at is not None:
            response["thumbnail"] = serialize_thumbnail(row)
        return response

    def _apply_benchmark_gap(self, row, body: ApplyMutationRequest) -> dict[str, Any]:
        """Apply one overseer review or one benchmark creation in a transaction."""
        try:
            if hasattr(self.db, "refresh"):
                self.db.refresh(row, with_for_update=True)
            self._validate_mutation(row, body)
            validation = self._validate_scheduled_policy(row, body)
            review = BenchmarkGapReviewService(
                self.db, get_settings(), self.job_service
            )
            result = (
                review.apply_review(
                    body.review_benchmark_gaps, scope=self._review_scope(row)
                )
                if row.kind == "review-benchmark-gaps"
                else review.apply_add_benchmark(row, body.add_benchmark)
            )
            now = datetime.now(UTC)
            row.submitted_at = now
            row.applied_at = now
            row.proposal = body.model_dump(mode="json")
            row.validation_summary = {
                **validation,
                "status": "accepted",
                "validator_version": "benchmark-gap-policy-v1",
                "post_write_verification": "passed",
            }
            row.mutation_result = result
            self.db.commit()
            return dict(result)
        except Exception as raised:
            exc = as_catalog_validation_error(raised)
            self.db.rollback()
            if not isinstance(exc, CodexCurationMutationClosedError):
                rejected = self.db.get(type(row), row.id)
                if rejected is not None:
                    retryable_validation = _retryable_validation(rejected, exc)
                    rejected.proposal = body.model_dump(mode="json")
                    rejected.validation_summary = {
                        "status": "rejected",
                        "error_type": type(exc).__name__,
                        "error": str(exc)[:2_000],
                        "retryable": retryable_validation,
                    }
                    if not retryable_validation:
                        rejected.submitted_at = datetime.now(UTC)
                    self.db.commit()
            if exc is not raised:
                raise exc from None
            raise

    @staticmethod
    def _canonical_evaluation(matches: list[Evaluation]) -> Evaluation:
        return max(
            matches,
            key=lambda value: (
                sum(
                    field is not None
                    for field in (
                        getattr(value, "methodology", None),
                        getattr(value, "source_url", None),
                        getattr(value, "external_source_url", None),
                        getattr(value, "num_parameters", None),
                        getattr(value, "hf_model_url", None),
                    )
                ),
                -value.id,
            ),
        )

    @staticmethod
    def _evaluation_state(value: Evaluation) -> dict[str, Any]:
        return {
            "id": value.id,
            "paper_id": value.paper_id,
            "task_id": value.task_id,
            "dataset_id": value.dataset_id,
            "model_name": value.model_name,
            "harness": value.harness,
            "methodology": value.methodology,
            "metrics": value.metrics,
            "uses_additional_data": value.uses_additional_data,
            "is_open": value.is_open,
            "best_metric": value.best_metric,
            "source_url": value.source_url,
            "external_source_url": value.external_source_url,
            "best_rank": value.best_rank,
            "evaluated_on": value.evaluated_on.isoformat()
            if value.evaluated_on
            else None,
            "num_parameters": value.num_parameters,
            "hf_model_url": value.hf_model_url,
        }

    @classmethod
    def _evaluation_changes(cls, existing: Evaluation, item) -> dict[str, dict]:
        before = cls._evaluation_state(existing)
        proposed = item.model_dump()
        if proposed.get("evaluated_on") is not None:
            proposed["evaluated_on"] = proposed["evaluated_on"].isoformat()
        for field in (
            "methodology",
            "best_rank",
            "evaluated_on",
            "source_url",
            "external_source_url",
        ):
            if proposed.get(field) is None:
                proposed[field] = before[field]
        fields = (
            "methodology",
            "metrics",
            "uses_additional_data",
            "is_open",
            "best_rank",
            "evaluated_on",
            "source_url",
            "external_source_url",
            "num_parameters",
            "hf_model_url",
        )
        return {
            field: {"before": before[field], "after": proposed[field]}
            for field in fields
            if before[field] != proposed[field]
        }

    @staticmethod
    def _reject_sync_managed(existing: Evaluation, action: str) -> None:
        """Keep curators off rows owned by a live leaderboard sync.

        The sync rewrites its rows on every run, so a curator edit would be
        reverted at best and would corrupt the sync's methodology at worst.
        """
        if not is_sync_managed(existing.methodology):
            return
        raise ValueError(
            f"Evaluation {existing.id} ({existing.model_name!r} on task "
            f"{existing.task_id} / dataset {existing.dataset_id}) is managed by a "
            f"live leaderboard sync and cannot be {action} by curation. Leave that "
            "row unchanged: drop this item and report the benchmark as a "
            "not_applicable outcome with task_id, dataset_id, metric, and a detail "
            "saying the leaderboard row is managed by a live sync."
        )

    def _apply_evaluations(
        self,
        body: ApplyMutationRequest,
        *,
        removed_leaderboards: dict[tuple[int, int], int] | None = None,
        rank_scopes: RankScopes,
    ) -> tuple[int, int, list[dict[str, Any]], list[dict[str, Any]]]:
        created = 0
        updated = 0
        skipped_duplicates: list[dict[str, Any]] = []
        skipped_removed: list[dict[str, Any]] = []
        removed_leaderboards = removed_leaderboards or {}
        for item in body.evaluations:
            query = self.db.query(Evaluation).filter(
                Evaluation.paper_id == item.paper_id,
                Evaluation.task_id == item.task_id,
                Evaluation.dataset_id == item.dataset_id,
                Evaluation.model_name == item.model_name,
                _evaluation_harness_clause(item.harness),
                Evaluation.best_metric == item.best_metric,
            )
            if hasattr(query, "with_for_update"):
                query = query.with_for_update()
            if hasattr(query, "all"):
                matches = query.all()
            else:
                value = query.one_or_none()
                matches = [value] if value is not None else []
            existing = self._canonical_evaluation(matches) if matches else None
            values = item.model_dump()
            removed_id = removed_leaderboards.get((item.task_id, item.dataset_id))
            if existing is None and removed_id is not None:
                skipped_removed.append(
                    {
                        **_proposal_identity(values)._asdict(),
                        "removed_evaluation_id": removed_id,
                    }
                )
                continue
            if existing is None:
                duplicate = self.evaluation_service.find_leaderboard_duplicate(
                    task_id=item.task_id,
                    dataset_id=item.dataset_id,
                    best_metric=item.best_metric,
                    model_name=item.model_name,
                    harness=item.harness,
                )
                if duplicate is not None:
                    skipped_duplicates.append(
                        {
                            **_proposal_identity(values)._asdict(),
                            "duplicate_evaluation_id": duplicate.id,
                            "duplicate_paper_id": duplicate.paper_id,
                        }
                    )
                    continue
                self.evaluation_service.create_evaluation(
                    **values, commit=False, rank_scopes=rank_scopes
                )
                created += 1
            else:
                changes = self._evaluation_changes(existing, item)
                if not changes and len(matches) == 1:
                    continue
                for match in matches:
                    self._reject_sync_managed(match, "updated")
                values.pop("paper_id")
                self.evaluation_service.update_evaluation(
                    existing.id,
                    EvaluationUpdateRequest.model_validate(values),
                    commit=False,
                    rank_scopes=rank_scopes,
                )
                updated += 1
                for duplicate in matches:
                    if duplicate.id != existing.id:
                        self.evaluation_service.delete_evaluation(
                            duplicate.id, commit=False, rank_scopes=rank_scopes
                        )
        return created, updated, skipped_duplicates, skipped_removed

    def _apply_add_evals(
        self, row, body: ApplyMutationRequest
    ) -> tuple[int, int, int, list[dict[str, Any]], list[dict[str, Any]], set[int]]:
        removed_leaderboards = self._removed_leaderboards(row.paper_id)
        rank_scopes: RankScopes = set()
        replaced = self._removals_replaced_in_place(row, body)
        created, updated, skipped_duplicates, skipped_removed = self._apply_evaluations(
            body,
            removed_leaderboards=removed_leaderboards,
            rank_scopes=rank_scopes,
        )
        removed = self._apply_evaluation_removals(
            row,
            body,
            removed_leaderboards=removed_leaderboards,
            rank_scopes=rank_scopes,
            replaced=replaced,
        )
        self.evaluation_service.refresh_rank_scopes(rank_scopes)
        return created, updated, removed, skipped_duplicates, skipped_removed, replaced

    def _removals_replaced_in_place(self, row, body: ApplyMutationRequest) -> set[int]:
        removal_ids = {item.evaluation_id for item in body.evaluation_removals}
        if not removal_ids:
            return set()
        resubmitted = {
            _proposal_identity(item.model_dump()) for item in body.evaluations
        }
        return {
            int(existing.id)
            for existing in self.db.query(Evaluation)
            .filter(
                Evaluation.id.in_(removal_ids),
                Evaluation.paper_id == row.paper_id,
            )
            .all()
            if _row_identity(existing) in resubmitted
        }

    def _apply_evaluation_removals(
        self,
        row,
        body: ApplyMutationRequest,
        *,
        removed_leaderboards: dict[tuple[int, int], int] | None = None,
        rank_scopes: RankScopes,
        replaced: set[int] = frozenset(),
    ) -> int:
        removed = 0
        removed_leaderboards = removed_leaderboards or {}
        for removal in body.evaluation_removals:
            if removal.evaluation_id in replaced:
                continue
            existing = (
                self.db.query(Evaluation)
                .filter(
                    Evaluation.id == removal.evaluation_id,
                    Evaluation.paper_id == row.paper_id,
                )
                .with_for_update()
                .one()
            )
            self._reject_sync_managed(existing, "removed")
            if (existing.task_id, existing.dataset_id) in removed_leaderboards:
                raise ValueError(
                    f"Task {existing.task_id} / dataset {existing.dataset_id} had "
                    "a row of this paper removed "
                    "(context.paper.removed_leaderboards), so curation cannot "
                    f"remove evaluation {existing.id} there. Drop that "
                    "evaluation_removal and any new item for the benchmark, and "
                    "report it as not_applicable with detail 'removed by a "
                    "curator'."
                )
            self.evaluation_service.delete_evaluation(
                existing.id, commit=False, rank_scopes=rank_scopes
            )
            removed += 1
        return removed

    def _apply_enrichment(self, row, body: ApplyMutationRequest) -> dict | None:
        mutation = body.enrich
        if mutation is None:
            raise AssertionError("validated enrichment payload is missing")
        scheduled = row.trigger != "admin"
        if mutation.task_ids is not None and scheduled:
            desired_tasks = set(mutation.task_ids)
            current_tasks = (
                self.db.query(PaperTask)
                .filter(PaperTask.paper_id == row.paper_id)
                .all()
            )
            for link in current_tasks:
                if link.task_id not in desired_tasks:
                    self.db.delete(link)
                else:
                    desired_tasks.discard(link.task_id)
            for task_id in desired_tasks:
                self.db.add(
                    PaperTask(paper_id=row.paper_id, task_id=task_id, source="auto")
                )
        elif mutation.task_ids is not None:
            self.paper_associations.update_tasks(
                row.paper_id, mutation.task_ids, commit=False
            )
        if mutation.method_ids is not None and scheduled:
            desired_methods = set(mutation.method_ids)
            current_methods = {
                item.method_id
                for item in self.db.query(PaperMethod).filter(
                    PaperMethod.paper_id == row.paper_id
                )
            }
            for method_id in current_methods - desired_methods:
                self.db.query(PaperMethodEvidence).filter(
                    PaperMethodEvidence.paper_id == row.paper_id,
                    PaperMethodEvidence.method_id == method_id,
                ).delete(synchronize_session=False)
                link = self.db.get(PaperMethod, (row.paper_id, method_id))
                if link is not None:
                    self.db.delete(link)
            for method_id in desired_methods:
                exclusion = self.db.get(PaperMethodExclusion, (row.paper_id, method_id))
                if exclusion is not None:
                    self.db.delete(exclusion)
            self.db.flush()
            upsert_evidence_links(
                self.db,
                (
                    {"paper_id": row.paper_id, "method_id": method_id}
                    for method_id in desired_methods
                ),
                evidence_type="curation",
                details={"job_id": str(row.id), "policy_version": row.policy_version},
            )
        elif mutation.method_ids is not None:
            self.paper_associations.update_methods(
                row.paper_id, mutation.method_ids, commit=False
            )
        if mutation.method_ids is not None:
            for method_id, reason in mutation.method_removal_reasons.items():
                exclusion = self.db.get(PaperMethodExclusion, (row.paper_id, method_id))
                if exclusion is None:
                    self.db.add(
                        PaperMethodExclusion(
                            paper_id=row.paper_id,
                            method_id=method_id,
                            reason=reason[:2_000],
                        )
                    )
                else:
                    exclusion.reason = reason[:2_000]
                    exclusion.updated_at = datetime.now(UTC)
        if mutation.repositories is not None:
            self.paper_associations.update_repositories(
                row.paper_id,
                [item.model_dump() for item in mutation.repositories],
                commit=False,
            )
        if mutation.project_pages is not None:
            self.paper_associations.update_project_pages(
                row.paper_id,
                [item.model_dump() for item in mutation.project_pages],
                commit=False,
            )
        paper = self.db.get(Paper, row.paper_id)
        if mutation.thumbnail_url is not None:
            paper.thumbnail_url = mutation.thumbnail_url
        if mutation.urls_extracted is not None:
            paper.urls_extracted = mutation.urls_extracted
        if any(
            value is not None
            for value in (mutation.hf_models, mutation.hf_datasets, mutation.hf_spaces)
        ):
            self.paper_associations.update_hf_artifacts(
                row.paper_id,
                mutation.hf_models
                if mutation.hf_models is not None
                else (paper.hf_models or []),
                mutation.hf_datasets
                if mutation.hf_datasets is not None
                else (paper.hf_datasets or []),
                mutation.hf_spaces
                if mutation.hf_spaces is not None
                else (paper.hf_spaces or []),
                commit=False,
            )
        if mutation.thumbnail_source is not None and paper.source != "external":
            raise ValueError("thumbnail_source is only accepted for external papers")
        if mutation.regenerate_thumbnail or mutation.thumbnail_source is not None:
            queue_thumbnail(row)
        if not mutation.organizations:
            return None
        organizations = CurationOrganizationService(self.db)
        try:
            return organizations.link(row.paper_id, mutation.organizations).to_dict()
        finally:
            organizations.close()
