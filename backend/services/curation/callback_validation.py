"""Validate a curator's proposed mutation before it is applied."""

from __future__ import annotations

import math
import re
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func

from backend.models.curation import ApplyMutationRequest, CurationLink
from backend.models.database import (
    Evaluation,
    EvaluationBadgeTombstone,
    Metric,
    ModelProviderAlias,
    ModelRelease,
    Paper,
    PaperCurationWorkflow,
    PaperMethod,
    PaperRepository,
    PaperTask,
    Repository,
    TaskDataset,
    TaskDatasetMetric,
    TrendingModelCandidate,
)
from backend.services.curation.callback_rules import (
    CodexCurationEnrichmentNotAllowedError,
    CodexCurationEnrichmentRequiredError,
    CodexCurationEvaluationPaperMismatchError,
    CodexCurationEvaluationsNotAllowedError,
    CodexCurationMutationClosedError,
    promoted_dataset_id,
)
from backend.services.curation.job_policy import (
    BENCHMARK_GAP_KINDS,
)
from backend.services.leaderboard_ranking_service import parse_metric_value
from backend.utils.source_urls import source_url_identity


class CurationCallbackValidation:
    @staticmethod
    def _review_scope(row) -> list[str]:
        if row.review_scope is None:
            raise ValueError("Read the review context before applying decisions")
        return row.review_scope

    def _validate_mutation(self, row, body: ApplyMutationRequest) -> None:
        if (
            row.status in {"completed", "failed", "canceled"}
            or row.submitted_at is not None
            or row.applied_at is not None
        ):
            raise CodexCurationMutationClosedError(
                "This job may no longer apply mutations"
            )
        if row.kind in BENCHMARK_GAP_KINDS:
            expected = (
                "review_benchmark_gaps"
                if row.kind == "review-benchmark-gaps"
                else "add_benchmark"
            )
            unexpected = (
                body.enrich,
                body.resolve_model_paper,
                body.review_benchmark_gaps if expected == "add_benchmark" else None,
                body.add_benchmark if expected == "review_benchmark_gaps" else None,
            )
            if (
                getattr(body, expected) is None
                or any(value is not None for value in unexpected)
                or any(
                    (
                        body.evaluations,
                        body.evaluation_removals,
                        body.benchmark_gaps,
                        body.validation_evidence,
                        body.score_evidence,
                        body.source_coverage,
                    )
                )
            ):
                raise ValueError(f"{row.kind} jobs accept only {expected} payloads")
            return
        if body.review_benchmark_gaps is not None or body.add_benchmark is not None:
            raise ValueError("Benchmark-gap payloads are allowed only for their jobs")
        if row.kind == "resolve-model-paper":
            if (
                body.resolve_model_paper is None
                or body.enrich is not None
                or body.evaluations
                or body.evaluation_removals
                or body.benchmark_gaps
                or body.validation_evidence
                or body.score_evidence
            ):
                raise ValueError(
                    "Resolution jobs accept only model resolution payloads"
                )
            if (
                row.trigger == "hf-trending-cron"
                and body.resolve_model_paper.external_paper is not None
            ):
                raise ValueError(
                    "The trending-model cron cannot create external papers; "
                    "resolve to an existing paper or arXiv paper, or reject the candidate"
                )
            return
        if body.resolve_model_paper is not None:
            raise ValueError("Model resolution is allowed only for resolution jobs")
        if row.kind == "add-evals":
            if body.enrich is not None:
                raise CodexCurationEnrichmentNotAllowedError(
                    "Enrichment is not allowed for this job"
                )
            if any(item.paper_id != row.paper_id for item in body.evaluations):
                raise CodexCurationEvaluationPaperMismatchError(
                    "Evaluation paper does not match job"
                )
            self._validate_trending_model_ownership(row, body)
            self._validate_trending_source_coverage(row, body)
            self._validate_results_image_coverage(row, body)
            for removal in body.evaluation_removals:
                existing = self.db.get(Evaluation, removal.evaluation_id)
                if existing is None or existing.paper_id != row.paper_id:
                    raise CodexCurationEvaluationPaperMismatchError(
                        "Evaluation removal does not match job paper"
                    )
            self._validate_promotion_scope(row, body)
            self._validate_already_present_outcomes(row, body)
            return
        if body.benchmark_gaps:
            raise CodexCurationEvaluationsNotAllowedError(
                "Benchmark gaps are allowed only for add-evals jobs"
            )
        if body.evaluations:
            raise CodexCurationEvaluationsNotAllowedError(
                "Evaluations are not allowed for this job"
            )
        if body.enrich is None:
            raise CodexCurationEnrichmentRequiredError("Enrichment payload is required")

    def _validate_promotion_scope(self, row, body: ApplyMutationRequest) -> None:
        """Keep a new-benchmark re-check on the benchmark it was queued for.

        The re-check reads the whole paper, so without this it re-adds results
        for every other board the paper reports, including rows a curator
        removed after author feedback.
        """
        promoted = promoted_dataset_id(row)
        if promoted is None:
            return
        datasets = {item.dataset_id for item in body.evaluations} | {
            self.db.get(Evaluation, removal.evaluation_id).dataset_id
            for removal in body.evaluation_removals
        }
        outside = sorted(datasets - {promoted})
        if outside:
            raise ValueError(
                f"This job re-checks only benchmark dataset {promoted} "
                "(context.promoted_benchmark). Drop every evaluation and "
                f"evaluation_removal on datasets {outside}; report those "
                "benchmarks as not_applicable outcomes with detail "
                "'outside the promoted benchmark'."
            )

    def _removed_leaderboards(self, paper_id: int) -> dict[tuple[int, int], int]:
        """(task_id, dataset_id) boards where a row of this paper was deleted.

        Deletion leaves an ``evaluation_badge_tombstones`` row (DB trigger),
        whether a curator removed an incompatible result or a curation job
        superseded it. Automated curation never creates rows there again.
        """
        rows = (
            self.db.query(
                EvaluationBadgeTombstone.task_id,
                EvaluationBadgeTombstone.dataset_id,
                func.max(EvaluationBadgeTombstone.evaluation_id),
            )
            .filter(
                EvaluationBadgeTombstone.paper_id == paper_id,
                EvaluationBadgeTombstone.task_id.isnot(None),
                EvaluationBadgeTombstone.dataset_id.isnot(None),
            )
            .group_by(
                EvaluationBadgeTombstone.task_id,
                EvaluationBadgeTombstone.dataset_id,
            )
            .all()
        )
        return {
            (int(task_id), int(dataset_id)): int(evaluation_id)
            for task_id, dataset_id, evaluation_id in rows
        }

    @staticmethod
    def _model_identity_key(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", value.rsplit("/", 1)[-1].casefold())

    def _validate_trending_model_ownership(
        self, row, body: ApplyMutationRequest
    ) -> None:
        """Keep one trending release's model lanes on its canonical paper."""
        if row.parent_workflow_id is None:
            return
        workflow = self.db.get(PaperCurationWorkflow, row.parent_workflow_id)
        if workflow is None or workflow.source_candidate_id is None:
            if row.trigger == "hf-trending-cron":
                raise ValueError(
                    "Trending evaluation job has no source model candidate"
                )
            return
        candidate = self.db.get(TrendingModelCandidate, workflow.source_candidate_id)
        if candidate is None or candidate.model_release_id is None:
            raise ValueError("Trending evaluation job has no resolved model release")
        release = self.db.get(ModelRelease, candidate.model_release_id)
        if release is None or release.paper_id != row.paper_id:
            raise ValueError("Resolved model release does not belong to the job paper")
        provider_aliases = (
            self.db.query(ModelProviderAlias)
            .filter(ModelProviderAlias.model_release_id == release.id)
            .all()
        )
        identities = {
            self._model_identity_key(value)
            for value in (
                release.canonical_name,
                *(release.aliases or []),
                candidate.repo_id,
                *(alias.alias for alias in provider_aliases),
            )
            if value
        }
        identities.discard("")
        for evaluation in body.evaluations:
            model_key = self._model_identity_key(evaluation.model_name)
            if not any(
                model_key == identity or model_key.startswith(identity)
                for identity in identities
            ):
                raise ValueError(
                    f"Evaluation model {evaluation.model_name!r} does not belong "
                    "to the resolved model release"
                )

    @staticmethod
    def _validate_trending_source_coverage(row, body: ApplyMutationRequest) -> None:
        if row.trigger != "hf-trending-cron":
            return
        documents = (row.url_candidates or {}).get("source_documents") or []
        expected = {
            source_url_identity(item.get("url"))
            for item in documents
            if isinstance(item, dict) and item.get("url")
        }
        if not expected:
            return
        supplied = {
            source_url_identity(item.get("url"))
            for item in body.source_coverage
            if isinstance(item, dict) and item.get("url")
        }
        missing = sorted(expected - supplied)
        if missing:
            raise ValueError(
                "Evaluation proposal did not account for every authoritative "
                f"source: {', '.join(missing)}"
            )
        for item in body.source_coverage:
            if source_url_identity(item.get("url")) not in expected:
                continue
            if item.get("status") not in {"inspected", "unavailable"}:
                raise ValueError("Source coverage has an invalid inspection status")
            if not isinstance(item.get("benchmark_outcomes"), list):
                raise ValueError("Source coverage must include benchmark outcomes")

    @staticmethod
    def _validate_results_image_coverage(row, body: ApplyMutationRequest) -> None:
        """Release pages often publish their only results table as an image.

        The preflight downloads such images; each must be viewed and reported.
        """
        documents = (row.url_candidates or {}).get("source_documents") or []
        expected = {
            source_url_identity(item["url"])
            for item in documents
            if isinstance(item, dict)
            and item.get("kind") == "results_image"
            and item.get("url")
        }
        covered = {
            source_url_identity(item.get("url"))
            for item in body.source_coverage
            if isinstance(item, dict)
            and item.get("url")
            and isinstance(item.get("benchmark_outcomes"), list)
        }
        missing = sorted(expected - covered)
        if missing:
            raise ValueError(
                "Open every results_image source document with view_image and add "
                "a source_coverage entry listing each benchmark it shows: "
                f"{', '.join(missing)}"
            )

    @staticmethod
    def _benchmark_outcomes(body: ApplyMutationRequest, dispositions: set[str]):
        for source in body.source_coverage:
            outcomes = (
                source.get("benchmark_outcomes") if isinstance(source, dict) else None
            )
            for outcome in outcomes if isinstance(outcomes, list) else []:
                if (
                    isinstance(outcome, dict)
                    and outcome.get("disposition") in dispositions
                ):
                    yield source.get("url"), outcome

    def _validate_already_present_outcomes(
        self, row, body: ApplyMutationRequest
    ) -> None:
        """Allow an ``already_present`` skip only when this paper's own row is at least as good.

        Higher-ranked rows from other papers never make a paper-native result
        redundant, so the outcome must name the exact leaderboard and the
        paper's best eligible score, and an existing row of this paper on that
        leaderboard must be equal or better under the metric direction.
        """
        removed_ids = {item.evaluation_id for item in body.evaluation_removals}
        for _url, outcome in self._benchmark_outcomes(body, {"already_present"}):
            label = outcome.get("benchmark")
            task_id = outcome.get("task_id")
            dataset_id = outcome.get("dataset_id")
            metric_name = outcome.get("metric")
            value = parse_metric_value(outcome.get("value"))
            if (
                not isinstance(task_id, int)
                or not isinstance(dataset_id, int)
                or not isinstance(metric_name, str)
                or not metric_name
                or value is None
            ):
                raise ValueError(
                    f"already_present outcome {label!r} must name task_id, "
                    "dataset_id, metric, and value (this paper's best eligible "
                    "score on that leaderboard's scale)"
                )
            metric = (
                self.db.query(Metric)
                .join(TaskDatasetMetric, TaskDatasetMetric.metric_id == Metric.id)
                .filter(
                    TaskDatasetMetric.task_id == task_id,
                    TaskDatasetMetric.dataset_id == dataset_id,
                    Metric.name == metric_name,
                )
                .one_or_none()
            )
            if metric is None:
                raise ValueError(
                    f"already_present outcome {label!r} names metric "
                    f"{metric_name!r} that is not configured for task {task_id} "
                    f"and dataset {dataset_id}"
                )
            existing = [
                (evaluation, score)
                for evaluation in self.db.query(Evaluation)
                .filter(
                    Evaluation.paper_id == row.paper_id,
                    Evaluation.task_id == task_id,
                    Evaluation.dataset_id == dataset_id,
                )
                .all()
                if evaluation.id not in removed_ids
                and (
                    score := parse_metric_value(
                        (evaluation.metrics or {}).get(metric_name)
                    )
                )
                is not None
            ]
            lower_is_better = metric.direction == "lower_is_better"
            if not any(
                math.isclose(score, value, rel_tol=1e-9, abs_tol=1e-9)
                or (score < value if lower_is_better else score > value)
                for _evaluation, score in existing
            ):
                stored = ", ".join(
                    f"evaluation {evaluation.id} {evaluation.model_name!r} = {score:g}"
                    for evaluation, score in existing
                )
                raise ValueError(
                    f"Benchmark {label!r} is not already_present: this paper has "
                    f"no row on task {task_id} / dataset {dataset_id} / "
                    f"{metric_name} that is equal to or better than {value:g}. "
                    f"This paper's stored rows there: {stored or 'none'}. "
                    "Recheck the source table column for this benchmark; if the "
                    "stored row matches the paper's best eligible result, report "
                    "that value. Rows from other papers ranking higher never "
                    "justify a skip; otherwise submit the paper's best eligible "
                    "result as an evaluation."
                )

    def _skipped_configured_leaderboards(
        self, body: ApplyMutationRequest
    ) -> list[dict[str, Any]]:
        """List skips that name a configured leaderboard so losses stay auditable."""
        skipped = []
        for url, outcome in self._benchmark_outcomes(
            body, {"already_present", "not_applicable"}
        ):
            task_id = outcome.get("task_id")
            dataset_id = outcome.get("dataset_id")
            if not isinstance(task_id, int) or not isinstance(dataset_id, int):
                continue
            configured = (
                self.db.query(TaskDataset)
                .filter(
                    TaskDataset.task_id == task_id,
                    TaskDataset.dataset_id == dataset_id,
                )
                .one_or_none()
            )
            if configured is None:
                continue
            skipped.append(
                {
                    "source_url": url,
                    "benchmark": outcome.get("benchmark"),
                    "disposition": outcome.get("disposition"),
                    "task_id": task_id,
                    "dataset_id": dataset_id,
                    "metric": outcome.get("metric"),
                    "value": outcome.get("value"),
                    "detail": outcome.get("detail"),
                }
            )
        return skipped

    @staticmethod
    def _preapply_proposal(row) -> dict[str, Any] | None:
        try:
            proposal = ApplyMutationRequest.model_validate(row.proposal or {})
        except ValidationError:
            return None
        return proposal.model_dump(mode="json")

    def shadow_validation_body(
        self, row, body: ApplyMutationRequest
    ) -> ApplyMutationRequest:
        """Rebase a Pi shadow enrichment onto links added after its snapshot.

        The paired Codex job may apply while Pi still runs. Scheduled
        enrichment must preserve every current link, so without this a Pi
        proposal built from the frozen snapshot would fail only because Codex
        was faster. The stored proposal stays Pi's own.
        """
        snapshot = (row.context_snapshot or {}).get("paper")
        if snapshot is None or body.enrich is None:
            return body
        enrich = body.enrich.model_copy(deep=True)
        if enrich.task_ids is not None:
            seen = {item["id"] for item in snapshot.get("tasks") or []}
            live = {
                item.task_id
                for item in self.db.query(PaperTask).filter(
                    PaperTask.paper_id == row.paper_id
                )
            }
            enrich.task_ids = sorted(set(enrich.task_ids) | (live - seen))
        if enrich.method_ids is not None:
            seen = {item["id"] for item in snapshot.get("methods") or []}
            live = {
                item.method_id
                for item in self.db.query(PaperMethod).filter(
                    PaperMethod.paper_id == row.paper_id
                )
            }
            enrich.method_ids = sorted(set(enrich.method_ids) | (live - seen))
        paper = self.db.get(Paper, row.paper_id)
        if enrich.repositories is not None:
            seen = {item["url"] for item in snapshot.get("repositories") or []}
            proposed = {link.url for link in enrich.repositories}
            enrich.repositories += [
                CurationLink(url=repository.url, is_official=is_official)
                for repository, is_official in self.db.query(
                    Repository, PaperRepository.is_official
                )
                .join(PaperRepository, PaperRepository.repository_id == Repository.id)
                .filter(PaperRepository.paper_id == row.paper_id)
                if repository.url not in seen | proposed
            ]
        if enrich.project_pages is not None and paper is not None:
            seen = {item["url"] for item in snapshot.get("project_pages") or []}
            proposed = {link.url for link in enrich.project_pages}
            enrich.project_pages += [
                CurationLink(url=page.url, is_official=page.is_official)
                for page in paper.project_pages
                if page.url not in seen | proposed
            ]
        return body.model_copy(update={"enrich": enrich})
