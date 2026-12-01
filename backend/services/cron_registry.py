"""Production CRON job registry for the admin health dashboard."""

from __future__ import annotations

from dataclasses import replace
from typing import Optional, Sequence, Tuple

from backend.services.cron.freshness_queries import OPERATIONS_FRESHNESS_QUERIES
from backend.services.cron.job_model import (
    DEFAULT_LOCK_FILE,
    CronEvidenceContract,
    CronJobDefinition,
    SchedulePolicy,
    validate_cron_jobs,
)
from backend.services.cron.jobs import DECLARED_JOBS
from backend.services.cron.leaderboard_freshness_queries import (
    LEADERBOARD_FRESHNESS_QUERIES,
)

__all__ = [
    "CRON_JOBS",
    "DEFAULT_LOCK_FILE",
    "CronEvidenceContract",
    "CronJobDefinition",
    "SchedulePolicy",
    "get_cron_job",
    "list_cron_jobs",
    "validate_cron_jobs",
]

FRESHNESS_QUERIES = OPERATIONS_FRESHNESS_QUERIES | LEADERBOARD_FRESHNESS_QUERIES


def _attach_freshness_queries(
    jobs: Sequence[CronJobDefinition],
) -> Tuple[CronJobDefinition, ...]:
    unknown = set(FRESHNESS_QUERIES) - {job.id for job in jobs}
    if unknown:
        raise ValueError(f"Freshness queries for undeclared jobs: {sorted(unknown)}")
    return tuple(
        replace(job, db_freshness_query=FRESHNESS_QUERIES[job.id])
        if job.id in FRESHNESS_QUERIES
        else job
        for job in jobs
    )


CRON_JOBS: Tuple[CronJobDefinition, ...] = _attach_freshness_queries(DECLARED_JOBS)
validate_cron_jobs(CRON_JOBS)


def get_cron_job(job_id: str) -> Optional[CronJobDefinition]:
    for job in CRON_JOBS:
        if job.id == job_id:
            return job
    return None


def list_cron_jobs() -> Sequence[CronJobDefinition]:
    return CRON_JOBS
