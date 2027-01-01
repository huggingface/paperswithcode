"""Admin CRON dashboard assembly from per-job evaluations."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List

from backend.services.cron.evaluation import evaluate_jobs
from backend.services.cron.output_policies import _OUTPUT_RANK
from backend.services.cron.scheduler_evidence import discover_scheduled_duties
from backend.services.cron.sheet_feeds import x_trending_sheet_issues
from backend.services.cron.timestamps import to_iso8601, utcnow
from backend.services.cron.registry import list_cron_jobs

logger = logging.getLogger(__name__)


def _dashboard_job_summary(jobs: List[Dict[str, Any]]) -> Dict[str, Any]:
    scheduled_jobs = [job for job in jobs if job["category"] != "manual"]
    manual_jobs = [job for job in jobs if job["category"] == "manual"]
    counts = {
        state: sum(1 for job in scheduled_jobs if job["status"] == state)
        for state in ("healthy", "degraded", "broken", "running", "stuck", "unknown")
    }
    passing = counts["healthy"] + counts["running"]
    scheduled_total = len(scheduled_jobs)
    return {
        "total_jobs": len(jobs),
        "scheduled_jobs": scheduled_total,
        "manual_jobs": len(manual_jobs),
        **counts,
        "health_score": (passing / scheduled_total * 100) if scheduled_total else 0.0,
    }


def build_cron_dashboard() -> Dict[str, Any]:
    collection_started = time.perf_counter()
    jobs, shared = evaluate_jobs(list_cron_jobs())

    manual_jobs = [job for job in jobs if job["category"] == "manual"]
    job_summary = _dashboard_job_summary(jobs)

    critical_issues = [
        f"{job['display_name']}: {job['status_reason']}"
        for job in jobs
        if (job["critical"] and job["status"] in {"broken", "stuck", "degraded"})
        or (job["failure_alert"] or {}).get("alerting")
    ]
    sheet_issues = x_trending_sheet_issues(shared.now)
    critical_issues += sheet_issues

    what_to_check_next = next(
        (
            job["diagnostics"]
            for job in sorted(jobs, key=lambda job: -_OUTPUT_RANK.get(job["status"], 0))
            if job["diagnostics"]
        ),
        sheet_issues[0] if sheet_issues else "All monitored jobs look healthy",
    )

    registered_ids = {job.id for job in list_cron_jobs() if job.scheduler == "systemd"}
    discovered_ids = discover_scheduled_duties()
    registered_scheduled = len(registered_ids)
    discovered_scheduled = len(discovered_ids)
    monitored_duties = len(registered_ids & discovered_ids)
    gap_ids = sorted(discovered_ids - registered_ids)

    payload = {
        "timestamp": to_iso8601(utcnow()),
        "jobs": jobs,
        "manual_operations": manual_jobs,
        "summary": {
            **job_summary,
            "critical_issues": critical_issues,
            "what_to_check_next": what_to_check_next,
            "coverage": {
                "registered_scheduled_duties": registered_scheduled,
                "discovered_scheduled_duties": discovered_scheduled,
                "monitored_duties": monitored_duties,
                "coverage_gaps": len(gap_ids),
                "gap_ids": gap_ids,
            },
        },
    }
    total_ms = (time.perf_counter() - collection_started) * 1000
    logger.info(
        "cron_dashboard_collection jobs=%d total_ms=%.1f "
        "database_ms=%.1f process_ms=%.1f thumbnail_ms=%.1f",
        len(jobs),
        total_ms,
        shared.timings_ms["database"],
        shared.timings_ms["process"],
        shared.timings_ms["thumbnail"],
    )
    return payload
