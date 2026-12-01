"""Deterministic CRON health findings for one job or the whole registry."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from backend.services.cron.evaluation import evaluate_jobs
from backend.services.cron.findings import (
    CronAudit,
    FindingState,
    HealthFinding,
    _iso,
    build_job_findings,
)
from backend.services.cron_registry import CronJobDefinition, list_cron_jobs

__all__ = [
    "AutonomousCronProbe",
    "CronAudit",
    "FindingState",
    "HealthFinding",
    "audit_all_jobs",
    "build_job_findings",
    "probe_job",
]


class AutonomousCronProbe:
    def __init__(
        self,
        *,
        dashboard_provider: Callable[[], dict[str, Any]] | None = None,
        definitions: Sequence[CronJobDefinition] | None = None,
    ) -> None:
        self.dashboard_provider = dashboard_provider
        self.definitions = tuple(
            definitions if definitions is not None else list_cron_jobs()
        )
        self.by_id = {job.id: job for job in self.definitions}

    def _evaluated_jobs(
        self, definitions: Sequence[CronJobDefinition]
    ) -> dict[str, dict[str, Any]]:
        if self.dashboard_provider is not None:
            jobs = self.dashboard_provider().get("jobs", ())
        else:
            jobs, _shared = evaluate_jobs(definitions)
        return {item.get("job_name"): item for item in jobs}

    def probe_job(self, job_name: str, now: datetime) -> tuple[HealthFinding, ...]:
        definition = self.by_id.get(job_name)
        if definition is None:
            raise KeyError(f"CRON job is not declared: {job_name}")
        job = self._evaluated_jobs((definition,)).get(job_name)
        return build_job_findings(definition, job, now)

    def audit_all_jobs(self, now: datetime) -> CronAudit:
        dashboard_by_id = self._evaluated_jobs(self.definitions)
        findings = tuple(
            finding
            for definition in self.definitions
            for finding in build_job_findings(
                definition, dashboard_by_id.get(definition.id), now
            )
        )
        states = Counter(finding.state.value for finding in findings)
        plane_counts = {
            plane: dict(
                Counter(
                    finding.state.value
                    for finding in findings
                    if finding.plane == plane
                )
            )
            for plane in (
                "scheduler",
                "process_logs",
                "durable_data",
                "semantic_outcome",
            )
        }
        return CronAudit(
            mode="daily",
            generated_at=_iso(now),
            total_jobs=len(self.definitions),
            healthy=states[FindingState.HEALTHY.value],
            degraded=states[FindingState.DEGRADED.value],
            unknown=states[FindingState.UNKNOWN.value],
            plane_counts=plane_counts,
            findings=findings,
        )


def probe_job(job_name: str, now: datetime) -> tuple[HealthFinding, ...]:
    return AutonomousCronProbe().probe_job(job_name, now)


def audit_all_jobs(now: datetime) -> CronAudit:
    return AutonomousCronProbe().audit_all_jobs(now)
