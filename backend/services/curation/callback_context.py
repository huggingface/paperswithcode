"""Build the context a curator receives and answer its catalog lookups."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, or_

from backend.config import Settings
from backend.models.curation import ApplyMutationRequest
from backend.models.database import (
    Dataset,
    Evaluation,
    HfArtifact,
    Method,
    Metric,
    ModelRelease,
    ModelReleaseSignal,
    Organization,
    Paper,
    PaperCurationJob,
    PaperCurationWorkflow,
    PaperHfArtifact,
    PaperMethodEvidence,
    PaperMethodExclusion,
    PaperRepository,
    PaperTask,
    Repository,
    Task,
    TaskDataset,
    TaskDatasetMetric,
    TrendingModelCandidate,
)
from backend.services.autonomous.capabilities import (
    AutonomousCapabilityDenied,
)
from backend.services.autonomous.operations_repository import RunContext
from backend.services.benchmark_gap_review_service import BenchmarkGapReviewService
from backend.services.curation.callback_rules import (
    CodexCurationPaperNotFoundError,
    promoted_dataset_id,
)
from backend.services.curation.job_policy import (
    ADMIN_MARKDOWN_KINDS,
    BENCHMARK_GAP_KINDS,
)
from backend.services.model_release_signal_service import (
    signal_paper_candidates,
)
from backend.services.trending_model_resolution_service import (
    model_family_key,
)


class CurationCallbackContext:
    def authorize_autonomous_callback(
        self,
        row,
        body: ApplyMutationRequest,
        *,
        context: RunContext,
    ) -> None:
        """Authorize the authenticated scheduled callback before any write."""
        if row.trigger == "admin":
            raise AutonomousCapabilityDenied("admin_callback_is_not_autonomous")
        for capability, resource in self._validate_scheduled_capability_boundary(
            row, body
        ):
            decision = self.autonomous_policy.authorize(
                self.db, context, capability, resource
            )
            if not decision.allowed:
                raise AutonomousCapabilityDenied(decision.reason_code)

    def _resolution_candidates(
        self, candidate: TrendingModelCandidate
    ) -> tuple[list[Paper], set[int]]:
        exact_candidates = (
            self.db.query(Paper)
            .join(PaperHfArtifact, PaperHfArtifact.paper_id == Paper.id)
            .join(HfArtifact, HfArtifact.id == PaperHfArtifact.hf_artifact_id)
            .filter(
                HfArtifact.kind == "model",
                HfArtifact.repo_id == candidate.repo_id,
                Paper.is_latest_version,
            )
            .order_by(Paper.id)
            .all()
        )
        family_candidates: list[Paper] = []
        publisher_candidates: list[Paper] = []
        if candidate.author:
            candidate_family = model_family_key(candidate.repo_id)
            releases = (
                self.db.query(ModelRelease)
                .filter(
                    func.lower(ModelRelease.publisher) == candidate.author.casefold()
                )
                .order_by(ModelRelease.id.desc())
                .yield_per(100)
            )
            for release in releases:
                if candidate_family not in {
                    model_family_key(identity)
                    for identity in [release.canonical_name, *(release.aliases or [])]
                }:
                    continue
                paper = self.db.get(Paper, release.paper_id)
                if paper is not None and paper.is_latest_version:
                    family_candidates.append(paper)
                if len(family_candidates) == 20:
                    break
            publisher_candidates = (
                self.db.query(Paper)
                .join(ModelRelease, ModelRelease.paper_id == Paper.id)
                .filter(
                    func.lower(ModelRelease.publisher) == candidate.author.casefold(),
                    Paper.is_latest_version,
                )
                .order_by(Paper.id.desc())
                .limit(20)
                .all()
            )

        candidates = list(exact_candidates)
        seen_paper_ids = {paper.id for paper in candidates}
        for paper in [*family_candidates, *publisher_candidates]:
            if paper.id not in seen_paper_ids:
                candidates.append(paper)
                seen_paper_ids.add(paper.id)
        return candidates, {
            paper.id for paper in [*exact_candidates, *family_candidates]
        }

    def _resolution_paper_candidates(
        self, candidate: TrendingModelCandidate
    ) -> list[Paper]:
        candidates, allowed_ids = self._resolution_candidates(candidate)
        return [paper for paper in candidates if paper.id in allowed_ids]

    def _allowed_resolution_paper_ids(
        self, candidate: TrendingModelCandidate
    ) -> set[int]:
        """Allow exact and same-family matches, never publisher-only siblings."""
        return self._resolution_candidates(candidate)[1]

    def _retry_feedback(self, row) -> dict[str, Any] | None:
        retry_id = row.retry_of_id
        if retry_id is None:
            return None
        previous = self.db.get(PaperCurationJob, retry_id)
        if (
            previous is None
            or previous.kind != row.kind
            or (
                previous.paper_id != row.paper_id
                or previous.candidate_id != row.candidate_id
                or getattr(previous, "release_signal_id", None) != row.release_signal_id
            )
        ):
            return None
        validation = previous.validation_summary or {}
        return {
            "job_id": str(previous.id),
            "error": previous.error,
            "validation_error": validation.get("error"),
            "benchmark_gaps_rejected": validation.get("benchmark_gaps_rejected", []),
            "instruction": "Correct this rejection using fresh context and primary sources; do not repeat the rejected proposal or bypass validation.",
        }

    def _release_signal_context(self, row, settings: Settings) -> dict[str, Any]:
        signal = self.db.get(ModelReleaseSignal, row.release_signal_id)
        if signal is None:
            raise CodexCurationPaperNotFoundError("Release signal not found")
        return {
            "job": self.job_service.serialize(row, settings).model_dump(mode="json"),
            "retry_feedback": self._retry_feedback(row),
            "candidate": {
                "id": str(signal.id),
                "repo_id": f"{signal.lab}: {signal.model_name}",
                "readme_sha": None,
                "model_card_url": signal.lead_url,
            },
            "release_signal": {
                "id": str(signal.id),
                "lab": signal.lab,
                "model_name": signal.model_name,
                "title": signal.title,
                "lead_url": signal.lead_url,
                "lead_is_first_party": signal.lead_is_official,
                "published": (
                    signal.published.isoformat() if signal.published else None
                ),
                "sightings": signal.sightings,
            },
            "paper_candidates": [
                {
                    "id": paper.id,
                    "title": paper.title,
                    "arxiv_id": paper.arxiv_id,
                    "source_url": paper.source_url,
                }
                for paper in signal_paper_candidates(self.db, signal)
            ],
        }

    def context(self, row, settings: Settings) -> dict[str, Any]:
        snapshot = row.context_snapshot
        if snapshot is not None:
            return {
                **snapshot,
                "job": self.job_service.serialize(row, settings).model_dump(
                    mode="json"
                ),
                "retry_feedback": self._retry_feedback(row),
            }
        if row.kind in BENCHMARK_GAP_KINDS:
            review = BenchmarkGapReviewService(self.db, settings, self.job_service)
            try:
                scope = (
                    {"review": review.review_context(row)}
                    if row.kind == "review-benchmark-gaps"
                    else {"benchmark": review.creation_context(row)}
                )
            except LookupError as error:
                raise CodexCurationPaperNotFoundError(str(error)) from error
            return {
                "job": self.job_service.serialize(row, settings).model_dump(
                    mode="json"
                ),
                "retry_feedback": self._retry_feedback(row),
                "paper": {"id": None},
                **scope,
            }
        if row.kind == "resolve-model-paper" and row.release_signal_id is not None:
            return self._release_signal_context(row, settings)
        if row.kind == "resolve-model-paper":
            candidate = self.db.get(TrendingModelCandidate, row.candidate_id)
            if candidate is None:
                raise CodexCurationPaperNotFoundError(
                    "Trending model candidate not found"
                )
            paper_candidates = self._resolution_paper_candidates(candidate)
            revision = candidate.readme_revision or "main"
            return {
                "job": self.job_service.serialize(row, settings).model_dump(
                    mode="json"
                ),
                "retry_feedback": self._retry_feedback(row),
                "candidate": {
                    "id": str(candidate.id),
                    "repo_id": candidate.repo_id,
                    "author": candidate.author,
                    "featured_publisher": candidate.featured_publisher,
                    "trending_score": float(candidate.trending_score or 0),
                    "readme_sha": candidate.readme_sha,
                    "readme_revision": candidate.readme_revision,
                    "model_url": f"https://huggingface.co/{candidate.repo_id}",
                    "model_card_url": (
                        f"https://huggingface.co/{candidate.repo_id}/raw/"
                        f"{revision}/README.md"
                    ),
                },
                "paper_candidates": [
                    {
                        "id": paper.id,
                        "title": paper.title,
                        "arxiv_id": paper.arxiv_id,
                        "source_url": paper.source_url,
                    }
                    for paper in paper_candidates
                ],
            }
        paper = self.db.get(Paper, row.paper_id)
        if paper is None:
            raise CodexCurationPaperNotFoundError("Paper not found")
        source_candidate = None
        if row.parent_workflow_id is not None:
            workflow = self.db.get(PaperCurationWorkflow, row.parent_workflow_id)
            if workflow is not None and workflow.source_candidate_id is not None:
                candidate = self.db.get(
                    TrendingModelCandidate, workflow.source_candidate_id
                )
                if candidate is not None:
                    revision = candidate.readme_revision or "main"
                    release = (
                        self.db.get(ModelRelease, candidate.model_release_id)
                        if candidate.model_release_id is not None
                        else None
                    )
                    source_candidate = {
                        "id": str(candidate.id),
                        "repo_id": candidate.repo_id,
                        "readme_sha": candidate.readme_sha,
                        "readme_revision": candidate.readme_revision,
                        "model_card_url": (
                            f"https://huggingface.co/{candidate.repo_id}/raw/"
                            f"{revision}/README.md"
                        ),
                        "model_release": (
                            {
                                "id": int(release.id),
                                "paper_id": int(release.paper_id),
                                "canonical_name": release.canonical_name,
                                "aliases": list(release.aliases or []),
                            }
                            if release is not None and release.paper_id is not None
                            else None
                        ),
                    }
        repository_rows = (
            self.db.query(Repository, PaperRepository.is_official, Repository.source)
            .join(PaperRepository, PaperRepository.repository_id == Repository.id)
            .filter(PaperRepository.paper_id == paper.id)
            .all()
        )
        repositories = [
            (
                values[0],
                values[1],
                values[2] if len(values) > 2 else getattr(values[0], "source", None),
            )
            for values in repository_rows
        ]
        task_rows = (
            self.db.query(Task, PaperTask.source)
            .join(PaperTask, PaperTask.task_id == Task.id)
            .filter(PaperTask.paper_id == paper.id)
            .all()
        )
        if task_rows and not all(
            isinstance(values, (tuple, list))
            and len(values) == 2
            and hasattr(values[0], "id")
            for values in task_rows
        ):
            task_rows = [(task, "unknown") for task in getattr(paper, "tasks", [])]

        def method_evidence(method_id: int) -> list:
            values = (
                self.db.query(PaperMethodEvidence)
                .filter(
                    PaperMethodEvidence.paper_id == paper.id,
                    PaperMethodEvidence.method_id == method_id,
                )
                .all()
            )
            return [value for value in values if hasattr(value, "evidence_type")]

        exclusions = [
            value
            for value in self.db.query(PaperMethodExclusion)
            .filter(PaperMethodExclusion.paper_id == paper.id)
            .all()
            if hasattr(value, "method_id")
        ]
        markdown_expected = bool(
            row.kind in ADMIN_MARKDOWN_KINDS
            and paper.source == "external"
            and not paper.arxiv_id
            and self.markdown_pending(
                paper,
                bucket_id=settings.paper_markdown_hf_bucket_id,
                token=settings.hf_token or None,
            )
        )
        promoted = promoted_dataset_id(row)
        promoted_dataset = (
            self.db.get(Dataset, promoted) if promoted is not None else None
        )
        return {
            "job": self.job_service.serialize(row, settings).model_dump(mode="json"),
            "promoted_benchmark": (
                {
                    "dataset_id": promoted,
                    "name": getattr(promoted_dataset, "name", None),
                    "slug": getattr(promoted_dataset, "slug", None),
                }
                if promoted is not None
                else None
            ),
            "source_candidate": source_candidate,
            "retry_feedback": self._retry_feedback(row),
            "paper": {
                "id": paper.id,
                "title": paper.title,
                "abstract": paper.abstract,
                "arxiv_id": paper.arxiv_id,
                "source": paper.source,
                "source_url": paper.source_url,
                "conference_url_pdf": paper.conference_url_pdf,
                "markdown_expected": markdown_expected,
                "date_published": paper.date_published,
                "urls_extracted": paper.urls_extracted,
                "thumbnail_url": paper.thumbnail_url,
                "tasks": [
                    {
                        "id": task.id,
                        "name": task.name,
                        "slug": task.slug,
                        "source": source,
                    }
                    for task, source in task_rows
                ],
                "methods": [
                    {
                        "id": method.id,
                        "name": method.name,
                        "slug": method.slug,
                        "evidence": [
                            {
                                "type": evidence.evidence_type,
                                "details": evidence.details,
                            }
                            for evidence in method_evidence(method.id)
                        ],
                    }
                    for method in paper.methods
                ],
                "repositories": [
                    {
                        "url": repository.url,
                        "is_official": is_official,
                        "source": source,
                    }
                    for repository, is_official, source in repositories
                ],
                "project_pages": [
                    {
                        "url": page.url,
                        "is_official": page.is_official,
                        "source": getattr(page, "source", None),
                    }
                    for page in paper.project_pages
                ],
                "hf_models": getattr(paper, "hf_models", None) or [],
                "hf_datasets": getattr(paper, "hf_datasets", None) or [],
                "hf_spaces": getattr(paper, "hf_spaces", None) or [],
                "organizations": [
                    {
                        "id": organization.id,
                        "name": organization.name,
                        "slug": organization.slug,
                        "hf_slug": organization.hf_slug,
                    }
                    for organization in getattr(paper, "organizations", None) or []
                ],
                "method_exclusions": [
                    {"method_id": item.method_id, "reason": item.reason}
                    for item in exclusions
                ],
                "evaluations": [
                    self._evaluation_state(item)
                    for item in getattr(paper, "evaluations", [])
                ],
                "removed_leaderboards": [
                    {
                        "task_id": task_id,
                        "dataset_id": dataset_id,
                        "removed_evaluation_id": evaluation_id,
                    }
                    for (task_id, dataset_id), evaluation_id in sorted(
                        self._removed_leaderboards(paper.id).items()
                    )
                ],
            },
        }

    def search_taxonomy(self, query: str) -> dict[str, list[dict[str, Any]]]:
        pattern = f"%{query}%"
        return {
            "tasks": [
                {"id": task.id, "name": task.name, "slug": task.slug}
                for task in self.db.query(Task)
                .filter(or_(Task.name.ilike(pattern), Task.slug.ilike(pattern)))
                .limit(30)
            ],
            "methods": [
                {"id": method.id, "name": method.name, "slug": method.slug}
                for method in self.db.query(Method)
                .filter(or_(Method.name.ilike(pattern), Method.slug.ilike(pattern)))
                .limit(30)
            ],
            "organizations": [
                {
                    "id": organization.id,
                    "name": organization.name,
                    "slug": organization.slug,
                    "hf_slug": organization.hf_slug,
                }
                for organization in self.db.query(Organization)
                .filter(
                    or_(
                        Organization.name.ilike(pattern),
                        Organization.slug.ilike(pattern),
                        Organization.hf_slug.ilike(pattern),
                    )
                )
                .limit(30)
            ],
        }

    def leaderboard_inventory(self, query: str) -> list[dict[str, Any]]:
        """Return configured leaderboard IDs and score-scale evidence."""
        normalized_query = re.sub(r"[^a-z0-9]", "", query.lower())

        def match_quality(dataset: Dataset) -> str:
            names = [dataset.name, dataset.slug or "", dataset.full_name or ""]
            normalized_names = [
                re.sub(r"[^a-z0-9]", "", name.lower()) for name in names
            ]
            if normalized_query in normalized_names:
                return "exact"
            if any(
                name.startswith(normalized_query) or normalized_query.startswith(name)
                for name in normalized_names
            ):
                return "close"
            return "fuzzy"

        flexible = (
            "%" + "%".join(query.replace("_", "-").replace("-", " ").split()) + "%"
        )
        matches = (
            self.db.query(Dataset, Task, TaskDataset, Metric)
            .join(TaskDataset, TaskDataset.dataset_id == Dataset.id)
            .join(Task, Task.id == TaskDataset.task_id)
            .join(
                TaskDatasetMetric,
                (TaskDatasetMetric.task_id == Task.id)
                & (TaskDatasetMetric.dataset_id == Dataset.id),
            )
            .join(Metric, Metric.id == TaskDatasetMetric.metric_id)
            .filter(
                or_(
                    Dataset.name.ilike(f"%{query}%"),
                    Dataset.full_name.ilike(f"%{query}%"),
                    Dataset.slug.ilike(flexible),
                    Dataset.name.ilike(flexible),
                )
            )
            .order_by(Dataset.name, Task.name, Metric.name)
            .limit(200)
            .all()
        )
        matches.sort(
            key=lambda row: (
                {"exact": 0, "close": 1, "fuzzy": 2}[match_quality(row[0])],
                row[0].name,
                row[1].name,
                row[3].name,
            )
        )

        grouped: dict[tuple[int, int], dict[str, Any]] = {}
        for dataset, task, task_dataset, metric in matches:
            key = (int(task.id), int(dataset.id))
            if key not in grouped:
                if len(grouped) == 30:
                    continue
                grouped[key] = {
                    "dataset": {
                        "id": int(dataset.id),
                        "name": dataset.name,
                        "slug": dataset.slug,
                        "full_name": dataset.full_name,
                        "split_name": dataset.split_name,
                        "variant_type": dataset.variant_type,
                        "description": (
                            dataset.short_description or dataset.description or ""
                        )[:1_000]
                        or None,
                        "warning": dataset.warning,
                    },
                    "task": {
                        "id": int(task.id),
                        "name": task.name,
                        "slug": task.slug,
                    },
                    "match_quality": match_quality(dataset),
                    "supports_harness": bool(task_dataset.supports_harness),
                    "metrics": [],
                }
            if key not in grouped:
                continue

            examples = (
                self.db.query(Evaluation)
                .filter(
                    Evaluation.task_id == task.id,
                    Evaluation.dataset_id == dataset.id,
                    Evaluation.best_metric == metric.name,
                )
                .order_by(Evaluation.created_at.desc(), Evaluation.id.desc())
                .limit(5)
                .all()
            )
            grouped[key]["metrics"].append(
                {
                    "id": int(metric.id),
                    "name": metric.name,
                    "direction": metric.direction,
                    "scale": metric.scale,
                    "recent_values": [
                        {
                            "model_name": example.model_name,
                            "value": example.metrics.get(metric.name),
                        }
                        for example in examples
                        if metric.name in example.metrics
                    ],
                }
            )
        return list(grouped.values())
