"""Curation job kinds, triggers, limits, failure classifiers and the dispatch lock."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models.database import (
    PaperCurationJob,
    PaperCurationWorkflow,
)
from jobs.curation_failure_codes import AWAITING_MARKDOWN, parse_failure_code

BENCHMARK_GAP_KINDS = frozenset({"review-benchmark-gaps", "add-benchmark"})


BENCHMARK_GAP_TRIGGER = "benchmark-gap-cron"


RADAR_TRIGGER = "model-release-radar"


RADAR_POLICY_VERSION = "model-release-radar-v1"


SCHEDULED_TRIGGERS = frozenset(
    {"hf-daily-cron", "hf-trending-cron", BENCHMARK_GAP_TRIGGER, RADAR_TRIGGER}
)


BENCHMARK_GAP_MAX_ACTIVE = 2


def operator_retryable(row: PaperCurationJob) -> bool:
    """Scheduled stages an operator may retry or canary-dispatch by job id.

    Benchmark-promotion add-evals rows re-score one paper on the scheduled
    benchmark-gap lane, so they qualify alongside daily and trending stages.
    """
    return row.trigger in {"hf-daily-cron", "hf-trending-cron"} or (
        row.trigger == BENCHMARK_GAP_TRIGGER and row.kind == "add-evals"
    )


SCHEDULED_HEALTH_PAUSES = frozenset(
    {"apply_or_verification_failures", "terminal_failure_rate"}
)


EXTERNAL_PAPER_POLICY_VERSION = "external-paper-v1"


EXTERNAL_PAPER_MAX_ACTIVE = 2


THUMBNAIL_ARTWORK_POLICY_VERSION = "thumbnail-artwork-v1"


THUMBNAIL_ARTWORK_MAX_ACTIVE = 1


NEW_BENCHMARK_POLICY_PREFIX = "new-benchmark-"


NEW_BENCHMARK_MAX_ACTIVE = 2


ACTIVE_STATUSES = {"dispatching", "running"}


TERMINAL_STATUSES = {"completed", "failed", "canceled"}


ADMIN_MARKDOWN_KINDS = frozenset({"add-evals", "enrich-paper"})


READ_RECONCILE_INTERVAL_SECONDS = 30.0


CURATOR_COMMAND = "exec python3 /runner/run_paper_curation.py"


PI_CURATOR_COMMAND = "exec python3 /runner/run_pi_curation.py"


PI_SHADOW_TRIGGER = "pi-shadow"


PI_SHADOW_KINDS = frozenset({"enrich-paper", "add-evals"})


PI_LIVE_TRIGGER = "hf-daily-cron"


RELEASE_MERGE_ERROR_PREFIX = "External release merge failed: "


CURATION_DISPATCH_LOCK_ID = 0x50574344


CURATOR_BOOTSTRAP_PATHS = (
    ".agents/skills/add-evals/SKILL.md",
    ".agents/skills/enrich-paper/SKILL.md",
    ".agents/skills/remote-paper-curation/SKILL.md",
    ".agents/skills/resolve-model-paper/SKILL.md",
    "jobs/curation_api.py",
    "jobs/curation_failure_codes.py",
    "jobs/schemas/curation_proposal.schema.json",
    "jobs/url_preflight.py",
)


class CanaryDispatchFailed(RuntimeError):
    """The selected canary did not reach the accepted remote-running state."""


@contextmanager
def curation_dispatch_lock(db: Session) -> Iterator[None]:
    """Serialize every curation capacity decision on PostgreSQL."""
    get_bind = getattr(db, "get_bind", None)
    bind = get_bind() if get_bind is not None else None
    if bind is None or bind.dialect.name != "postgresql":
        yield
        return
    engine = getattr(bind, "engine", bind)
    with engine.connect() as connection:
        connection.execute(select(func.pg_advisory_lock(CURATION_DISPATCH_LOCK_ID)))
        try:
            yield
        finally:
            connection.execute(
                select(func.pg_advisory_unlock(CURATION_DISPATCH_LOCK_ID))
            )


def _now() -> datetime:
    return datetime.now(UTC)


def _is_callback_validation_rejection(row: PaperCurationJob) -> bool:
    return (row.validation_summary or {}).get("status") == "rejected"


_TRANSPORT_FAILURE = re.compile(
    r"^Remote runner failed \((URLError|RemoteDisconnected|TimeoutError|"
    r"ConnectionResetError|IncompleteRead|HTTPError|JSONDecodeError)\)\.$"
)


def _is_transport_failure(error: str | None) -> bool:
    return _TRANSPORT_FAILURE.match(error or "") is not None


def _is_source_evidence_failure(error: str | None) -> bool:
    if parse_failure_code(error) == AWAITING_MARKDOWN:
        return True
    lowered = (error or "").lower()
    return any(
        value in lowered
        for value in ("source evidence", "insufficient evidence", "unavailable source")
    )


def deferred_workflows_for_release(
    db: Session,
    limit: int,
    *,
    policy_version: str | None = None,
) -> list[PaperCurationWorkflow]:
    """Release one starved workflow, then fill remaining capacity newest-first."""
    if limit <= 0:
        return []
    query = db.query(PaperCurationWorkflow).filter(
        PaperCurationWorkflow.status == "deferred",
        PaperCurationWorkflow.deferred_reason.in_({"canary_cap", "queue_cap"}),
    )
    if policy_version is not None:
        query = query.filter(PaperCurationWorkflow.policy_version == policy_version)
    overdue = (
        query.filter(PaperCurationWorkflow.created_at < _now() - timedelta(hours=24))
        .order_by(
            PaperCurationWorkflow.created_at,
            PaperCurationWorkflow.cohort_date,
            PaperCurationWorkflow.cohort_order,
            PaperCurationWorkflow.id,
        )
        .first()
    )
    selected = [overdue] if overdue is not None else []
    newest = query
    if overdue is not None:
        newest = newest.filter(PaperCurationWorkflow.id != overdue.id)
    selected.extend(
        newest.order_by(
            PaperCurationWorkflow.cohort_date.desc(),
            PaperCurationWorkflow.cohort_order,
            PaperCurationWorkflow.created_at,
            PaperCurationWorkflow.id,
        )
        .limit(limit - len(selected))
        .all()
    )
    return selected
