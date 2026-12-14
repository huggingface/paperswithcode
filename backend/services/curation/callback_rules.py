"""Errors and proposal-identity helpers shared by the curation callback stages."""

from __future__ import annotations

from typing import Any, NamedTuple

from sqlalchemy.exc import IntegrityError

from backend.models.database import (
    Evaluation,
)
from backend.services.catalog_errors import CatalogValidationError
from backend.services.catalog_mutation_service import SINGLE_BOARD_CONSTRAINT
from backend.services.curation.job_policy import (
    NEW_BENCHMARK_POLICY_PREFIX,
)


class CodexCurationPaperNotFoundError(LookupError):
    """The paper attached to a curation job no longer exists."""


class CodexCurationMutationClosedError(RuntimeError):
    """The durable job state no longer permits a callback mutation."""


class CodexCurationEnrichmentNotAllowedError(ValueError):
    """An evaluation job received an enrichment payload."""


class CodexCurationEvaluationPaperMismatchError(ValueError):
    """An evaluation payload targets a paper outside the scoped job."""


class CodexCurationEvaluationsNotAllowedError(ValueError):
    """An enrichment job received evaluation rows."""


class CodexCurationEnrichmentRequiredError(ValueError):
    """An enrichment job did not receive its mutation payload."""


class _ProposalIdentity(NamedTuple):
    task_id: int
    dataset_id: int
    model_name: str | None
    harness: str | None
    best_metric: str | None


def _proposal_identity(values: dict[str, Any]) -> _ProposalIdentity:
    return _ProposalIdentity(
        *(values.get(field) for field in _ProposalIdentity._fields)
    )


def _row_identity(evaluation) -> _ProposalIdentity:
    return _ProposalIdentity(
        *(getattr(evaluation, field) for field in _ProposalIdentity._fields)
    )


def promoted_dataset_id(row) -> int | None:
    """The one benchmark a new-benchmark re-check may write, else None."""
    version = row.policy_version or ""
    if not version.startswith(NEW_BENCHMARK_POLICY_PREFIX):
        return None
    return int(version.removeprefix(NEW_BENCHMARK_POLICY_PREFIX))


def _evaluation_harness_clause(harness: str | None):
    if harness is None:
        return Evaluation.harness.is_(None)
    return Evaluation.harness == harness


def _requires_scheduled_dispatch_pause(_exc: Exception) -> bool:
    """Never halt the daily queue because one paper's apply failed."""
    return False


def as_catalog_validation_error(exc: Exception) -> Exception:
    """The single-benchmark-board trigger's rejection as a proposal-fixable error."""
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    if (
        isinstance(exc, IntegrityError)
        and getattr(diag, "constraint_name", None) == SINGLE_BOARD_CONSTRAINT
    ):
        return CatalogValidationError(diag.message_primary)
    return exc


def _retryable_validation(row, exc: Exception) -> bool:
    """Allow one correction only for ordinary, proposal-fixable validation."""
    prior_rejection = (row.validation_summary or {}).get("status") == "rejected"
    return bool(
        not prior_rejection
        and (
            type(exc) is ValueError
            or isinstance(
                exc,
                (CatalogValidationError, CodexCurationEvaluationsNotAllowedError),
            )
        )
    )
