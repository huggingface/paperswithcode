"""The extra policy scheduled (unattended) curation proposals must satisfy."""

from __future__ import annotations

import json
import math
from typing import Any
from urllib.parse import urlsplit

from backend.models.curation import ApplyMutationRequest
from backend.models.database import (
    BenchmarkCurationCandidate,
    Evaluation,
    Method,
    Metric,
    Paper,
    PaperMethod,
    PaperMethodEvidence,
    PaperRepository,
    PaperTask,
    Repository,
    Task,
    TaskDataset,
    TaskDatasetMetric,
)
from backend.services.autonomous.capabilities import (
    CAPABILITY_RESOURCE_KINDS,
    AutonomousCapabilityDenied,
    Capability,
    ResourceKind,
    ResourceRef,
)
from backend.services.curation.autonomy import curation_primary_authorization
from backend.services.curation.callback_rules import (
    CodexCurationEnrichmentRequiredError,
    CodexCurationMutationClosedError,
    _evaluation_harness_clause,
)
from backend.services.curation.job_policy import (
    BENCHMARK_GAP_KINDS,
)
from backend.services.evaluation_scale_service import (
    metric_scale_bounds,
    validate_board_scale,
    validate_source_score,
)
from backend.services.leaderboard_ranking_service import parse_metric_value


class CurationScheduledPolicy:
    def _validate_scheduled_policy(
        self,
        row,
        body: ApplyMutationRequest,
        *,
        preapply_body: ApplyMutationRequest | None = None,
    ) -> dict[str, Any]:
        if row.trigger == "admin":
            return {"policy": "admin"}
        self._validate_scheduled_capability_boundary(row, body)
        if row.trace_status not in {"preapply_stored", "disabled"}:
            raise CodexCurationMutationClosedError(
                "Scheduled mutation requires a durable pre-apply trace"
            )
        if self._preapply_proposal(row) != (preapply_body or body).model_dump(
            mode="json"
        ):
            raise CodexCurationMutationClosedError(
                "Scheduled mutation does not match its pre-apply proposal"
            )
        if row.kind in BENCHMARK_GAP_KINDS:
            return {"policy": "benchmark-gap-v1"}
        if row.kind == "enrich-paper":
            mutation = body.enrich
            if mutation is None:
                raise CodexCurationEnrichmentRequiredError(
                    "Enrichment payload is required"
                )
            if mutation.regenerate_thumbnail or mutation.thumbnail_source:
                raise ValueError("Scheduled enrichment must not request thumbnail work")
            if (
                mutation.urls_extracted is True
                and row.url_candidates
                and not row.url_candidates.get("complete", False)
            ):
                raise ValueError(
                    "urls_extracted cannot be set after an incomplete evidence search"
                )
            task_ids = set(mutation.task_ids or [])
            method_ids = set(mutation.method_ids or [])
            if task_ids and self.db.query(Task).filter(
                Task.id.in_(task_ids)
            ).count() != len(task_ids):
                raise ValueError("Unknown task ID in enrichment proposal")
            if method_ids and self.db.query(Method).filter(
                Method.id.in_(method_ids)
            ).count() != len(method_ids):
                raise ValueError("Unknown method ID in enrichment proposal")
            removed_auto_tasks: set[int] = set()
            removed_methods: set[int] = set()
            if mutation.task_ids is not None:
                current_tasks = (
                    self.db.query(PaperTask)
                    .filter(PaperTask.paper_id == row.paper_id)
                    .all()
                )
                protected_tasks = {
                    item.task_id for item in current_tasks if item.source != "auto"
                }
                if not protected_tasks <= task_ids:
                    raise ValueError(
                        "Scheduled enrichment cannot remove manual task links"
                    )
                removed_auto_tasks = {
                    item.task_id for item in current_tasks if item.source == "auto"
                } - task_ids
                if removed_auto_tasks - set(mutation.task_removal_reasons):
                    raise ValueError("Every automated task removal requires a reason")
            if mutation.method_ids is not None:
                evidence = (
                    self.db.query(PaperMethodEvidence)
                    .filter(PaperMethodEvidence.paper_id == row.paper_id)
                    .all()
                )
                protected_methods = {
                    item.method_id
                    for item in evidence
                    if item.evidence_type in {"manual", "source", "legacy_unknown"}
                }
                if not protected_methods <= method_ids:
                    raise ValueError(
                        "Scheduled enrichment cannot remove protected method links"
                    )
                current_methods = {
                    item.method_id
                    for item in self.db.query(PaperMethod).filter(
                        PaperMethod.paper_id == row.paper_id
                    )
                }
                removed_methods = current_methods - method_ids
                if removed_methods - set(mutation.method_removal_reasons):
                    raise ValueError("Every automated method removal requires a reason")
            for link in mutation.repositories or []:
                parsed = urlsplit(link.url)
                if (
                    parsed.scheme != "https"
                    or parsed.hostname != "github.com"
                    or len(parsed.path.strip("/").split("/")) < 2
                ):
                    raise ValueError(
                        "Repository links must be public GitHub repository URLs"
                    )
            if mutation.repositories is not None:
                current_urls = {
                    repository.url
                    for repository, _is_official in self.db.query(
                        Repository, PaperRepository.is_official
                    )
                    .join(
                        PaperRepository,
                        PaperRepository.repository_id == Repository.id,
                    )
                    .filter(PaperRepository.paper_id == row.paper_id)
                }
                if not current_urls <= {link.url for link in mutation.repositories}:
                    raise ValueError(
                        "Scheduled enrichment cannot remove an existing repository"
                    )
            removed_pages: set[str] = set()
            if mutation.project_pages is not None:
                current_pages = {
                    page.url: getattr(page, "source", "unknown")
                    for page in self.db.get(Paper, row.paper_id).project_pages
                }
                for link in mutation.project_pages:
                    if (
                        link.url not in current_pages
                        and urlsplit(link.url).scheme != "https"
                    ):
                        raise ValueError("Project page links must use HTTPS")
                removed_pages = set(current_pages) - {
                    link.url for link in mutation.project_pages
                }
                protected_pages = {
                    url for url in removed_pages if current_pages[url] != "hf_api"
                }
                if protected_pages:
                    raise ValueError(
                        "Scheduled enrichment cannot remove a non-HF-imported project page"
                    )
                if removed_pages and mutation.urls_extracted is not True:
                    raise ValueError(
                        "Scheduled project-page removal requires a complete URL search"
                    )
                missing_reasons = {
                    url
                    for url in removed_pages
                    if not mutation.project_page_removal_reasons.get(url, "").strip()
                }
                if missing_reasons:
                    raise ValueError(
                        "Every HF-imported project-page removal requires a reason"
                    )
                if any(
                    len(reason) > 2_000
                    for url, reason in mutation.project_page_removal_reasons.items()
                    if url in removed_pages
                ):
                    raise ValueError("Project-page removal reason is too long")
            return {
                "policy": "scheduled-enrich-v1",
                "removed_auto_tasks": sorted(removed_auto_tasks),
                "removed_methods": sorted(removed_methods),
                "removed_hf_api_project_pages": sorted(removed_pages),
            }

        paper = self.db.get(Paper, row.paper_id)
        paper_route = paper.arxiv_id if paper.source != "external" else paper.id
        expected_source = f"https://paperswithcode.co/paper/{paper_route}"
        leaderboard_keys = [
            (item.task_id, item.dataset_id, item.best_metric)
            for item in body.evaluations
        ]
        if len(leaderboard_keys) != len(set(leaderboard_keys)):
            raise ValueError(
                "Scheduled curation accepts only the best eligible target result "
                "per leaderboard"
            )
        evidence_by_id = {
            int(item["evaluation_id"]): item
            for item in body.validation_evidence
            if isinstance(item, dict) and str(item.get("evaluation_id", "")).isdigit()
        }
        score_evidence = {}
        for entry in body.score_evidence:
            key = (entry.task_id, entry.dataset_id, entry.metric)
            if score_evidence.setdefault(key, entry) != entry:
                raise ValueError(
                    "Scheduled evaluations require exactly one score_evidence entry "
                    f"per task/dataset/metric; conflicting entries for {list(key)}"
                )
        missing_score_keys = sorted(
            {
                (item.task_id, item.dataset_id, metric)
                for item in body.evaluations
                for metric in item.metrics
            }
            - set(score_evidence)
        )
        if missing_score_keys:
            raise ValueError(
                "Scheduled evaluations require exactly one score_evidence entry "
                "per task/dataset/metric with source_value, source_scale, source_url, "
                "and table_reference in the top-level score_evidence array; copy the "
                "original source cell before conversion. Missing [task_id, "
                f"dataset_id, metric]: {[list(key) for key in missing_score_keys]}"
            )
        errors: list[tuple[Any, ValueError]] = []
        for item in body.evaluations:
            try:
                self._validate_scheduled_evaluation(
                    item, expected_source, score_evidence, evidence_by_id
                )
            except ValueError as exc:
                errors.append((item, exc))
        if len(errors) == 1:
            raise errors[0][1]
        if errors:
            raise ValueError(
                f"{len(errors)} evaluation errors; fix all before retrying: "
                + "; ".join(
                    f"[{item.task_id}, {item.dataset_id}] {exc}" for item, exc in errors
                )
            )
        for removal in body.evaluation_removals:
            existing = self.db.get(Evaluation, removal.evaluation_id)
            if removal.before_state != self._evaluation_state(existing):
                raise ValueError(
                    "Evaluation removal target changed after context was read"
                )
            if not removal.evidence:
                raise ValueError("Evaluation removal requires primary-source evidence")
        return {
            "policy": "scheduled-add-evals-v1",
            "evaluations": len(body.evaluations),
        }

    def _validate_scheduled_evaluation(
        self, item, expected_source: str, score_evidence: dict, evidence_by_id: dict
    ) -> None:
        scale_errors: list[str] = []
        leaderboard = (
            self.db.query(TaskDataset)
            .filter(
                TaskDataset.task_id == item.task_id,
                TaskDataset.dataset_id == item.dataset_id,
            )
            .one_or_none()
        )
        if leaderboard is None:
            raise ValueError(
                "Evaluation targets an unconfigured task/dataset leaderboard"
            )
        configured_rows = (
            self.db.query(Metric)
            .join(TaskDatasetMetric, TaskDatasetMetric.metric_id == Metric.id)
            .filter(
                TaskDatasetMetric.task_id == item.task_id,
                TaskDatasetMetric.dataset_id == item.dataset_id,
            )
            .all()
        )
        configured = {metric.name: metric for metric in configured_rows}
        if item.best_metric not in configured or set(item.metrics) - set(configured):
            raise ValueError("Evaluation contains an unconfigured metric")
        if item.harness and not leaderboard.supports_harness:
            raise ValueError("Harness is not supported by this leaderboard")
        item.source_url = expected_source
        item.external_source_url = expected_source
        for metric_name, value in item.metrics.items():
            try:
                numeric = float(str(value).rstrip("%"))
            except ValueError as exc:
                raise ValueError("Evaluation metric must be numeric") from exc
            if not math.isfinite(numeric):
                raise ValueError("Evaluation metric must be finite")
            self._validate_metric_scale(configured[metric_name].scale, numeric)
            evidence = score_evidence[(item.task_id, item.dataset_id, metric_name)]
            try:
                validate_source_score(configured[metric_name].scale, numeric, evidence)
                validate_board_scale(
                    configured[metric_name].scale,
                    evidence,
                    lambda: self._board_metric_values(item, metric_name),
                )
            except ValueError as exc:
                scale_errors.append(str(exc))
        if scale_errors:
            raise ValueError("; ".join(scale_errors))
        matches = self._matching_evaluations(item)
        if matches:
            canonical = self._canonical_evaluation(matches)
            changes = self._evaluation_changes(canonical, item)
            if not changes and len(matches) == 1:
                return
            audit = evidence_by_id.get(canonical.id)
            if not audit:
                raise ValueError(
                    "Existing evaluation updates require matched-row evidence"
                )
            before = audit.get("before_state")
            if before != self._evaluation_state(canonical):
                raise ValueError(
                    "Existing evaluation changed after proposal context was read"
                )
            supplied_diff = dict(audit.get("field_diff") or {})
            for field in ("source_url", "external_source_url"):
                if field in changes:
                    supplied_diff[field] = changes[field]
            audit["field_diff"] = supplied_diff
            if audit.get("field_diff") != changes or not audit.get("evidence"):
                raise ValueError(
                    "Evaluation update requires the exact field diff and primary "
                    f"evidence; expected field_diff for evaluation {canonical.id}: "
                    f"{json.dumps(changes, sort_keys=True, default=str)}"
                )
            if len(matches) > 1:
                duplicate_ids = sorted(
                    int(value) for value in audit.get("duplicate_evaluation_ids", [])
                )
                if duplicate_ids != sorted(value.id for value in matches):
                    raise ValueError(
                        "Duplicate consolidation requires every matched row ID"
                    )
                if not audit.get("canonical_selection_reason"):
                    raise ValueError(
                        "Duplicate consolidation requires a selection reason"
                    )
                duplicate_states = audit.get("duplicate_before_states")
                if not isinstance(duplicate_states, list):
                    raise ValueError(
                        "Duplicate consolidation requires every before-state"
                    )
                states_by_id = {
                    value.get("id"): value
                    for value in duplicate_states
                    if isinstance(value, dict)
                }
                if states_by_id != {
                    value.id: self._evaluation_state(value) for value in matches
                }:
                    raise ValueError(
                        "Duplicate consolidation before-states are incomplete or stale"
                    )

    def _validate_scheduled_capability_boundary(
        self, row, body: ApplyMutationRequest
    ) -> tuple[tuple[Capability, ResourceRef], ...]:
        """Resolve the callback's closed mutation surface from catalog state."""
        capability, primary_resource = curation_primary_authorization(self.db, row)
        if row.kind == "review-benchmark-gaps" and body.review_benchmark_gaps:
            scope = set(self._review_scope(row))
            outside = [
                str(decision.candidate_id)
                for decision in body.review_benchmark_gaps.decisions
                if str(decision.candidate_id) not in scope
            ]
            if outside:
                raise ValueError(
                    "Candidates outside this review's batch: "
                    f"{', '.join(outside[:20])}. Copy each candidate_id exactly "
                    "from context.review.candidates"
                )
            return tuple(
                (
                    capability,
                    ResourceRef(
                        ResourceKind.BENCHMARK_CANDIDATE,
                        str(decision.candidate_id),
                        self.db.get(BenchmarkCurationCandidate, decision.candidate_id)
                        is not None,
                    ),
                )
                for decision in body.review_benchmark_gaps.decisions
            )
        if row.kind in {"resolve-model-paper", *BENCHMARK_GAP_KINDS}:
            return ((capability, primary_resource),)
        resources: list[ResourceRef] = [primary_resource]
        if body.enrich is not None:
            resources.extend(
                ResourceRef(
                    ResourceKind.TASK,
                    str(task_id),
                    self.db.get(Task, task_id) is not None,
                )
                for task_id in body.enrich.task_ids or []
            )
            resources.extend(
                ResourceRef(
                    ResourceKind.METHOD,
                    str(method_id),
                    self.db.get(Method, method_id) is not None,
                )
                for method_id in body.enrich.method_ids or []
            )
        for resource in resources:
            if resource.kind not in CAPABILITY_RESOURCE_KINDS[capability]:
                raise AutonomousCapabilityDenied("resource_kind_not_allowed")
            if not resource.exists:
                raise AutonomousCapabilityDenied("resource_not_found")
        return tuple((capability, resource) for resource in resources)

    @staticmethod
    def _validate_metric_scale(scale: str | None, value: float) -> None:
        """Enforce explicit finite numeric ranges without guessing missing metadata."""
        bounds = metric_scale_bounds(scale)
        if bounds is not None and not bounds[0] <= value <= bounds[1]:
            raise ValueError(
                f"Evaluation metric value {value:g} is outside configured scale {scale}"
            )

    def _board_metric_values(self, item, metric_name: str) -> list[float]:
        """Numeric values of one metric on a leaderboard, excluding this paper."""
        rows = (
            self.db.query(Evaluation.metrics)
            .filter(
                Evaluation.task_id == item.task_id,
                Evaluation.dataset_id == item.dataset_id,
                Evaluation.paper_id != item.paper_id,
                Evaluation.metrics.has_key(metric_name),
            )
            .all()
        )
        values = (parse_metric_value(metrics[metric_name]) for (metrics,) in rows)
        return [value for value in values if value is not None]

    def _matching_evaluations(self, item) -> list[Evaluation]:
        return (
            self.db.query(Evaluation)
            .filter(
                Evaluation.paper_id == item.paper_id,
                Evaluation.task_id == item.task_id,
                Evaluation.dataset_id == item.dataset_id,
                Evaluation.model_name == item.model_name,
                _evaluation_harness_clause(item.harness),
                Evaluation.best_metric == item.best_metric,
            )
            .all()
        )
