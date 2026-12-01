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
from deploy.cron_schedules import TIMERS, TimerSpec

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


def _timer_contracts(
    timers: Sequence[TimerSpec],
) -> dict[str, tuple[Tuple[SchedulePolicy, ...], Tuple[Tuple[str, str], ...]]]:
    policies: dict[str, dict[SchedulePolicy, None]] = {}
    units: dict[str, dict[Tuple[str, str], None]] = {}
    for spec in timers:
        for job_id in dict.fromkeys(invocation[0] for invocation in spec.invocations):
            for calendar in spec.on_calendar:
                policy = SchedulePolicy.from_on_calendar(calendar)
                policies.setdefault(job_id, {})[policy] = None
            pair = (f"{spec.unit}.timer", f"{spec.unit}.service")
            units.setdefault(job_id, {})[pair] = None
    return {
        job_id: (tuple(policies[job_id]), tuple(units[job_id])) for job_id in policies
    }


def _attach_timer_schedules(
    jobs: Sequence[CronJobDefinition], timers: Sequence[TimerSpec] = TIMERS
) -> Tuple[CronJobDefinition, ...]:
    contracts = _timer_contracts(timers)
    systemd = {job.id for job in jobs if job.scheduler == "systemd"}
    unknown = set(contracts) - systemd
    if unknown:
        raise ValueError(f"Timers for undeclared systemd jobs: {sorted(unknown)}")
    attached = []
    for job in jobs:
        if job.id not in contracts:
            attached.append(job)
            continue
        policies, pairs = contracts[job.id]
        if not set(job.schedule_policies) <= set(policies):
            raise ValueError(f"{job.id}: monitored policies are not timer calendars")
        attached.append(
            replace(
                job,
                schedule_policies=job.schedule_policies or policies,
                systemd_timer=pairs[0][0],
                systemd_service=pairs[0][1],
                systemd_extra_units=pairs[1:],
            )
        )
    return tuple(attached)


CRON_JOBS: Tuple[CronJobDefinition, ...] = _attach_freshness_queries(
    _attach_timer_schedules(DECLARED_JOBS)
)
validate_cron_jobs(CRON_JOBS)


def get_cron_job(job_id: str) -> Optional[CronJobDefinition]:
    for job in CRON_JOBS:
        if job.id == job_id:
            return job
    return None


def list_cron_jobs() -> Sequence[CronJobDefinition]:
    return CRON_JOBS
