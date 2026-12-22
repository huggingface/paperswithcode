"""Project a mutation and verify the catalog matches it after it is applied."""

from __future__ import annotations

from typing import Any

from backend.models.curation import ApplyMutationRequest
from backend.models.database import (
    Evaluation,
    Paper,
    PaperMethod,
    PaperMethodEvidence,
    PaperOrganization,
    PaperRepository,
    PaperTask,
    Repository,
)
from backend.services.curation.callback_rules import (
    _proposal_identity,
    _row_identity,
)


class CurationCallbackVerification:
    def _mutation_projection(self, row, body: ApplyMutationRequest) -> dict[str, Any]:
        """Bound the durable before/after trace to relations touched by this stage."""
        if not hasattr(self.db, "flush"):
            return {"paper_id": row.paper_id, "evaluations": []}
        if row.kind == "enrich-paper":
            paper = self.db.get(Paper, row.paper_id)
            task_links = (
                self.db.query(PaperTask)
                .filter(PaperTask.paper_id == row.paper_id)
                .all()
            )
            method_links = (
                self.db.query(PaperMethod)
                .filter(PaperMethod.paper_id == row.paper_id)
                .all()
            )
            evidence = (
                self.db.query(PaperMethodEvidence)
                .filter(PaperMethodEvidence.paper_id == row.paper_id)
                .all()
            )
            evidence_by_method: dict[int, list[str]] = {}
            for item in evidence:
                evidence_by_method.setdefault(int(item.method_id), []).append(
                    item.evidence_type
                )
            repository_rows = (
                self.db.query(Repository, PaperRepository.is_official)
                .join(PaperRepository, PaperRepository.repository_id == Repository.id)
                .filter(PaperRepository.paper_id == row.paper_id)
                .all()
            )
            return {
                "paper_id": row.paper_id,
                "urls_extracted": bool(paper.urls_extracted),
                "thumbnail_url": paper.thumbnail_url,
                "tasks": [
                    {"id": int(item.task_id), "source": item.source}
                    for item in sorted(task_links, key=lambda value: value.task_id)
                ],
                "methods": [
                    {
                        "id": int(item.method_id),
                        "evidence_types": sorted(
                            evidence_by_method.get(int(item.method_id), [])
                        ),
                    }
                    for item in sorted(method_links, key=lambda value: value.method_id)
                ],
                "repositories": [
                    {
                        "url": repository.url,
                        "is_official": bool(is_official),
                        "source": repository.source,
                    }
                    for repository, is_official in sorted(
                        repository_rows, key=lambda value: value[0].url
                    )
                ],
                "project_pages": [
                    {
                        "url": page.url,
                        "is_official": bool(page.is_official),
                        "source": getattr(page, "source", None),
                    }
                    for page in sorted(paper.project_pages, key=lambda value: value.url)
                ],
                "hf_models": sorted(paper.hf_models or []),
                "hf_datasets": sorted(paper.hf_datasets or []),
                "hf_spaces": sorted(paper.hf_spaces or []),
                "organizations": sorted(
                    int(link.organization_id)
                    for link in self.db.query(PaperOrganization).filter(
                        PaperOrganization.paper_id == row.paper_id
                    )
                ),
            }

        identities = {
            (
                item.task_id,
                item.dataset_id,
                item.model_name,
                item.harness,
                item.best_metric,
            )
            for item in body.evaluations
        }
        removal_ids = {item.evaluation_id for item in body.evaluation_removals}
        evaluations = (
            self.db.query(Evaluation).filter(Evaluation.paper_id == row.paper_id).all()
        )
        selected = [
            item
            for item in evaluations
            if item.id in removal_ids
            or (
                item.task_id,
                item.dataset_id,
                item.model_name,
                item.harness,
                item.best_metric,
            )
            in identities
        ]
        return {
            "paper_id": row.paper_id,
            "evaluations": [
                self._evaluation_state(item)
                for item in sorted(selected, key=lambda value: value.id)
            ][:200],
        }

    def _verify_after_state(
        self,
        row,
        body: ApplyMutationRequest,
        after_state: dict[str, Any],
        skipped_duplicates: list[dict[str, Any]] | None = None,
        replaced_removals: set[int] = frozenset(),
    ) -> None:
        if not hasattr(self.db, "flush"):
            return
        if row.kind == "enrich-paper":
            mutation = body.enrich
            assert mutation is not None
            if mutation.task_ids is not None and {
                item["id"] for item in after_state["tasks"]
            } != set(mutation.task_ids):
                raise ValueError("Post-write task verification failed")
            if mutation.method_ids is not None and {
                item["id"] for item in after_state["methods"]
            } != set(mutation.method_ids):
                raise ValueError("Post-write method verification failed")
            if (
                mutation.urls_extracted is not None
                and after_state["urls_extracted"] != mutation.urls_extracted
            ):
                raise ValueError("Post-write URL extraction verification failed")
            return

        states = {item["id"]: item for item in after_state["evaluations"]}
        for removal in body.evaluation_removals:
            if (
                removal.evaluation_id in states
                and removal.evaluation_id not in replaced_removals
            ):
                raise ValueError("Post-write evaluation removal verification failed")
        all_rows = (
            self.db.query(Evaluation).filter(Evaluation.paper_id == row.paper_id).all()
        )
        skipped = {_proposal_identity(item) for item in skipped_duplicates or []}
        for proposal in body.evaluations:
            if _proposal_identity(proposal.model_dump()) in skipped:
                continue
            matches = [
                item
                for item in all_rows
                if (
                    item.task_id,
                    item.dataset_id,
                    item.model_name,
                    item.harness,
                    item.best_metric,
                )
                == (
                    proposal.task_id,
                    proposal.dataset_id,
                    proposal.model_name,
                    proposal.harness,
                    proposal.best_metric,
                )
            ]
            changes = self._evaluation_changes(matches[0], proposal) if matches else {}
            if len(matches) != 1 or changes:
                raise ValueError(
                    "Post-write evaluation verification failed"
                    + (
                        f": {len(matches)} matching rows"
                        if len(matches) != 1
                        else f": {sorted(changes)}"
                    )
                )

        for task_id, dataset_id, best_metric in {
            (item.task_id, item.dataset_id, item.best_metric)
            for item in body.evaluations
        }:
            leaderboard_rows = [
                item
                for item in all_rows
                if item.task_id == task_id
                and item.dataset_id == dataset_id
                and item.best_metric == best_metric
            ]
            if len(leaderboard_rows) > 1:
                proposed = {
                    identity
                    for item in body.evaluations
                    if (identity := _proposal_identity(item.model_dump()))
                    not in skipped
                }
                submitted = [
                    item.model_name
                    for item in leaderboard_rows
                    if _row_identity(item) in proposed
                ]
                stored = [
                    (item.id, item.model_name)
                    for item in leaderboard_rows
                    if _row_identity(item) not in proposed
                ]
                raise ValueError(
                    "Scheduled curation must keep one paper-native result per leaderboard; "
                    f"paper {row.paper_id}, task {task_id}, dataset {dataset_id}, "
                    f"metric {best_metric!r} would hold {len(leaderboard_rows)} rows. "
                    f"Already stored before this proposal: {stored or 'none'}. "
                    f"Submitted by this proposal: {submitted or 'none'}. "
                    "Submit only the paper's best result there; to replace a stored "
                    "row with a better one, include an evidence-backed removal of "
                    "that stored row's id."
                )
