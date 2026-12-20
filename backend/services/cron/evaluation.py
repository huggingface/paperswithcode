"""Per-job health evaluation across the scheduler, process, lock, data and semantic planes."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import psycopg2

from backend.config import get_settings
from backend.services.cron import evidence, scheduler_evidence
from backend.services.cron.evidence import (
    _sanitized_adapter_error,
    _sanitized_job_error,
)
from backend.services.cron.execution import (
    _aggregate_health,
    _execution_health,
    _launcher_history_health,
    failure_alert_status,
)
from backend.services.cron.findings import build_job_findings
from backend.services.cron.output_policies import (
    OUTPUT_POLICIES,
    OutputEvaluationContext,
    OutputHealthResult,
    OutputPolicy,
)
from backend.services.cron.timestamps import minutes_since, to_iso8601, utcnow
from backend.services.cron.registry import CronJobDefinition, list_cron_jobs

PlaneVerdict = tuple[str, List[str], List[str]]


@dataclass(frozen=True)
class SharedEvidence:
    """Evidence collected once per evaluation pass and read by every job."""

    now: datetime
    running_by_id: Dict[str, bool]
    database_by_id: Dict[str, Dict[str, Any]]
    supplemental_db_metrics: Dict[str, Dict[str, Any]]
    launcher_history: Dict[str, Dict[str, Any]]
    timings_ms: Dict[str, float]


def _db_is_stale(
    db_metrics: Dict[str, Any],
    stale_after_minutes: int,
    *,
    now: Optional[datetime] = None,
) -> tuple[bool, Optional[str]]:
    last_write = db_metrics.get("last_write")
    if last_write is None:
        return True, "no database writes recorded"

    age = minutes_since(last_write, now=now)
    if age is None:
        return True, "could not parse database write timestamp"

    if age > stale_after_minutes:
        return (
            True,
            f"database writes are {age:.0f}m old (stale after {stale_after_minutes}m)",
        )

    recent_writes = db_metrics.get("recent_writes")
    if recent_writes is not None and recent_writes == 0:
        return True, "no recent database writes in the freshness window"

    return False, None


def _recent_log_success(
    job: CronJobDefinition,
    log_status: Dict[str, Any],
    *,
    now: Optional[datetime] = None,
) -> tuple[bool, Optional[str]]:
    if log_status.get("status") not in {"success", "success_no_work"}:
        return False, None
    age = minutes_since(log_status.get("last_run"), now=now)
    if age is None:
        return False, None
    if age > job.stale_after_minutes:
        return False, None
    return True, f"latest successful log run is {age:.0f}m old"


def _durable_data_plane(
    job: CronJobDefinition,
    db_metrics: Dict[str, Any],
    policy: OutputPolicy,
    now: datetime,
) -> tuple[bool, Optional[str]]:
    if policy.refresh_db_freshness and job.db_freshness_reports_writes:
        return _db_is_stale(db_metrics, job.stale_after_minutes, now=now)
    if not job.db_freshness_query:
        return False, None
    if db_metrics.get("freshness_error"):
        return True, f"database freshness query failed: {db_metrics['freshness_error']}"
    if job.db_freshness_reports_writes:
        return _db_is_stale(db_metrics, job.stale_after_minutes, now=now)
    return False, None


def _lock_plane(
    lock_state: Dict[str, Any], running: bool
) -> tuple[bool, bool, List[str], List[str]]:
    held_without_process = lock_state.get("held") is True and not running
    if held_without_process and float(lock_state.get("age_minutes") or 0) > 1:
        return (
            True,
            False,
            [
                f"lock is held with no matching process ({lock_state.get('age_minutes')}m inode age)"
            ],
            ["Inspect the lock owner and wrapper process ancestry"],
        )
    if held_without_process:
        return (
            False,
            True,
            ["lock is held during the wrapper-to-Python handoff window"],
            [],
        )
    return False, False, [], []


def _running_plane(
    job: CronJobDefinition,
    log_status: Dict[str, Any],
    systemd_status: Optional[Dict[str, Any]],
    now: datetime,
) -> PlaneVerdict:
    start_ages = [
        age
        for age in (
            minutes_since(log_status.get("last_run"), now=now),
            minutes_since((systemd_status or {}).get("last_started_at"), now=now),
        )
        if age is not None
    ]
    start_age = min(start_ages) if start_ages else None
    if start_age is not None and start_age > job.expected_runtime_minutes:
        return (
            "stuck",
            [
                f"process running for {start_age:.0f}m (expected <= {job.expected_runtime_minutes}m)"
            ],
            ["Inspect the process ancestry and bounded runtime logs"],
        )
    return "running", ["process currently running"], []


def _completed_output_plane(
    job: CronJobDefinition,
    log_result: str,
    db_metrics: Dict[str, Any],
    db_stale: bool,
    db_reason: Optional[str],
) -> PlaneVerdict:
    reasons = [db_reason] if db_stale and db_reason else []
    log_success = log_result in {"success", "success_no_work"}
    if log_result == "success_no_work" and not job.healthy_no_work_allowed:
        reasons.append("log reports success but zero work items processed")
        if db_stale:
            return (
                "broken" if job.critical else "degraded",
                reasons,
                ["Reconcile log completion with database freshness"],
            )
        return "degraded", reasons, []
    if db_stale and job.db_freshness_query and job.critical:
        return (
            "broken",
            reasons,
            ["Database freshness overrides log success — inspect SQL errors"],
        )
    if db_stale and job.db_freshness_query:
        return "degraded", reasons, []
    if log_result == "unknown" and not db_metrics.get("last_write"):
        return "unknown", reasons + ["insufficient log and database evidence"], []
    if log_success or (db_metrics.get("last_write") and not db_stale):
        return "healthy", reasons, []
    if log_result == "unknown":
        return "unknown", reasons + ["no recent log completion found"], []
    return "degraded", reasons + [f"log status is {log_result}"], []


def _process_log_plane(
    job: CronJobDefinition,
    log_status: Dict[str, Any],
    *,
    running: bool,
    lock_blocks_job: bool,
    safe_log_error: Optional[str],
    db_metrics: Dict[str, Any],
    db_stale: bool,
    db_reason: Optional[str],
    systemd_status: Optional[Dict[str, Any]],
    now: datetime,
) -> PlaneVerdict:
    log_result = log_status.get("status", "unknown")
    if running:
        return _running_plane(job, log_status, systemd_status, now)
    if log_result == "failed":
        return (
            "broken",
            [safe_log_error or "latest log run failed"],
            [f"Tail `{get_settings().cron_log_dir}/{job.log_name}_*.log`"],
        )
    if lock_blocks_job:
        return "broken", [], []
    if log_result == "success_no_work" and job.healthy_no_work_allowed:
        return "healthy", ["completed with no work (allowed for this job)"], []
    return _completed_output_plane(job, log_result, db_metrics, db_stale, db_reason)


def _semantic_plane(
    job: CronJobDefinition,
    policy: OutputPolicy,
    verdict: PlaneVerdict,
    context: OutputEvaluationContext,
) -> tuple[PlaneVerdict, str, List[str]]:
    status, reasons, diagnostics = verdict
    semantic_status, semantic_reasons = policy.evaluate("healthy", [], context)
    status, reasons = policy.evaluate(status, reasons, context)
    if (
        policy.dependency_diagnostic
        and context.dependency_status
        and context.dependency_status not in {"healthy", "running"}
    ):
        diagnostics = diagnostics + [policy.dependency_diagnostic]
    if (
        policy.accept_systemd_completion
        and status == "unknown"
        and context.systemd
        and context.systemd.get("service_result") == "success"
    ):
        status = "healthy"
        reasons = ["latest systemd invocation completed its job-owned output contract"]
    return (status, reasons, diagnostics), semantic_status, semantic_reasons


def evaluate_job_health(
    job: CronJobDefinition,
    log_status: Dict[str, Any],
    db_metrics: Optional[Dict[str, Any]] = None,
    lock_state: Optional[Dict[str, Any]] = None,
    dependency_status: Optional[str] = None,
    systemd_status: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
    process_running: bool | None = None,
    schedule_enabled: bool | None = None,
    launcher_history: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Combine log, process, lock, and DB signals into a dashboard status."""

    lock_state = lock_state or evidence.get_lock_state(
        job.lock_file, job.expected_runtime_minutes
    )
    now = now or utcnow()
    running = bool(log_status.get("is_running")) or (
        evidence.is_process_running(job.process_patterns)
        if process_running is None
        else process_running
    )
    work_metrics = dict(log_status.get("work_metrics") or {})
    db_metrics = db_metrics or {}
    if job.enablement_operator:
        operator_enabled = db_metrics.get("operator_enabled")
        if isinstance(operator_enabled, bool):
            schedule_enabled = operator_enabled
    output_policy = OUTPUT_POLICIES[job.output_evaluator or "generic"]
    safe_log_error = (
        _sanitized_job_error(log_status["error"], job.id)
        if log_status.get("error")
        else None
    )

    db_stale, db_reason = _durable_data_plane(job, db_metrics, output_policy, now)
    recent_log_success, _ = _recent_log_success(job, log_status, now=now)
    lock_blocks_job, lock_handoff, lock_reasons, lock_diagnostics = _lock_plane(
        lock_state, running
    )
    running = running or lock_handoff
    status, process_reasons, process_diagnostics = _process_log_plane(
        job,
        log_status,
        running=running,
        lock_blocks_job=lock_blocks_job,
        safe_log_error=safe_log_error,
        db_metrics=db_metrics,
        db_stale=db_stale,
        db_reason=db_reason,
        systemd_status=systemd_status,
        now=now,
    )
    evaluation_context = OutputEvaluationContext(
        work=work_metrics,
        db=db_metrics,
        systemd=systemd_status or {},
        now=now,
        running=running,
        recent_log_success=recent_log_success,
        db_reason=db_reason,
        dependency_status=dependency_status,
    )
    (status, reasons, diagnostics), semantic_status, semantic_reasons = _semantic_plane(
        job,
        output_policy,
        (
            status,
            lock_reasons + process_reasons,
            lock_diagnostics + process_diagnostics,
        ),
        evaluation_context,
    )
    output_status = status
    output_reason = (
        "; ".join(dict.fromkeys(reasons)) if reasons else "job-owned output is fresh"
    )
    execution_health = _execution_health(
        job,
        running=running,
        log_status=log_status,
        systemd_status=systemd_status,
        schedule_enabled=schedule_enabled,
        now=now,
        open_launches=(launcher_history or {}).get("open_launches") or [],
    )
    if job.scheduler != "manual":
        execution_health = _launcher_history_health(
            job, execution_health, launcher_history
        )
    if (
        execution_health.get("applicable") is False
        and execution_health["status"] == "healthy"
    ):
        output_status = "healthy"
        output_reason = "output is not applicable while the schedule is disabled"
        semantic_status = "healthy"
        semantic_reasons = [output_reason]
        reasons = [output_reason]
    output_health: OutputHealthResult = {
        "status": output_status,
        "reason": output_reason,
        "last_verified_at": db_metrics.get("last_write_iso")
        or to_iso8601(log_status.get("last_run")),
    }
    status = _aggregate_health(execution_health, output_health)
    diagnostics = _diagnostics(job, status, execution_health, diagnostics)
    return _job_payload(
        job,
        log_status,
        status=status,
        running=running,
        safe_log_error=safe_log_error,
        work_metrics=work_metrics,
        db_metrics=db_metrics,
        systemd_status=systemd_status,
        execution_health=execution_health,
        output_health=output_health,
        semantic_status=semantic_status,
        semantic_reasons=semantic_reasons,
        lock_state=lock_state,
        diagnostics=diagnostics,
        reasons=reasons,
    )


def _diagnostics(
    job: CronJobDefinition,
    status: str,
    execution_health: Dict[str, Any],
    diagnostics: List[str],
) -> List[str]:
    diagnostics = list(diagnostics)
    if execution_health["status"] not in {"healthy", "running"}:
        diagnostics.append(execution_health["reason"])
    if job.critical and status in {"broken", "stuck"} and not diagnostics:
        diagnostics.append("Critical writer — investigate immediately")
    if status in {"broken", "degraded", "stuck"} and not diagnostics:
        if job.db_freshness_query:
            diagnostics.append(
                "Compare latest log completion time with database write time"
            )
        else:
            diagnostics.append(
                f"Tail `{get_settings().cron_log_dir}/{job.log_name}_*.log`"
            )
    return diagnostics


def _job_payload(
    job: CronJobDefinition,
    log_status: Dict[str, Any],
    *,
    status: str,
    running: bool,
    safe_log_error: Optional[str],
    work_metrics: Dict[str, Any],
    db_metrics: Dict[str, Any],
    systemd_status: Optional[Dict[str, Any]],
    execution_health: Dict[str, Any],
    output_health: OutputHealthResult,
    semantic_status: str,
    semantic_reasons: List[str],
    lock_state: Dict[str, Any],
    diagnostics: List[str],
    reasons: List[str],
) -> Dict[str, Any]:
    return {
        "job_name": job.id,
        "display_name": job.display_name,
        "category": job.category,
        "dashboard_group": job.dashboard_group,
        "status": status,
        "log_status": log_status.get("status", "unknown"),
        "status_reason": (
            f"Execution: {execution_health['reason']}; "
            f"Output: {output_health['reason']}"
        ),
        "last_run": to_iso8601(log_status.get("last_run")),
        "last_db_write": db_metrics.get("last_write_iso"),
        "recent_write_count": db_metrics.get("recent_writes"),
        "duration": log_status.get("duration"),
        "is_running": running,
        "error": safe_log_error,
        "schedule": job.schedule,
        "critical": job.critical,
        "work_metrics": work_metrics,
        "work_summary": log_status.get("work_summary"),
        "db_metrics": {
            key: value
            for key, value in db_metrics.items()
            if key not in {"last_write", "last_write_iso"}
        },
        "systemd_status": systemd_status,
        "execution_health": execution_health,
        "output_health": output_health,
        "output_contract_evidence": {
            "semantic": {
                "status": semantic_status,
                "reason": "; ".join(dict.fromkeys(semantic_reasons))
                or "job-owned semantic evaluator passed",
                "evaluator": job.output_evaluator or "generic",
            }
        },
        "lock_stale": bool(lock_state.get("stale")),
        "lock_state": lock_state,
        "diagnostics": diagnostics[0] if diagnostics else None,
        "diagnostic_groups": {
            "scheduler_orchestration": (
                [execution_health["reason"]]
                if execution_health["status"] not in {"healthy", "running"}
                else []
            ),
            "output_freshness_completeness": list(dict.fromkeys(reasons)),
        },
    }


def collect_shared_evidence(
    definitions: Sequence[CronJobDefinition],
) -> SharedEvidence:
    now = utcnow()
    process_started = time.perf_counter()
    processes, diagnostic_ancestry = evidence._capture_processes()
    running_by_id = {
        job.id: evidence._patterns_are_running(
            job.process_patterns, processes, diagnostic_ancestry
        )
        for job in definitions
    }
    timings_ms = {"process": (time.perf_counter() - process_started) * 1000}

    def timed(name, collector):
        started = time.perf_counter()
        result = collector()
        timings_ms[name] = (time.perf_counter() - started) * 1000
        return result

    def collect_database():
        try:
            return evidence.fetch_db_freshness_batch(list(definitions))
        except psycopg2.Error as exc:
            return {
                job.id: {
                    "freshness_error": _sanitized_adapter_error(
                        exc, "database freshness"
                    )
                }
                for job in definitions
                if job.db_freshness_query
            }

    with ThreadPoolExecutor(max_workers=4) as executor:
        database = executor.submit(timed, "database", collect_database)
        thumbnail = executor.submit(
            timed, "thumbnail", evidence.fetch_thumbnail_cache_freshness
        )
        launcher = executor.submit(evidence.fetch_launcher_history, now=now)
        return SharedEvidence(
            now=now,
            running_by_id=running_by_id,
            database_by_id=database.result(),
            supplemental_db_metrics={"thumbnail_cache": thumbnail.result()},
            launcher_history=launcher.result(),
            timings_ms=timings_ms,
        )


def evaluate_job(
    job: CronJobDefinition,
    shared: SharedEvidence,
    dependency_status: Optional[str] = None,
) -> Dict[str, Any]:
    log_status = evidence.job_log_status(job, shared.now)
    db_metrics = shared.database_by_id.get(job.id, {})
    if job.db_metrics_provider:
        db_metrics = shared.supplemental_db_metrics[job.db_metrics_provider]
    launcher_history = shared.launcher_history.get(job.id)
    evaluated = evaluate_job_health(
        job,
        log_status,
        db_metrics=db_metrics,
        lock_state=evidence.get_lock_state(job.lock_file, job.expected_runtime_minutes),
        dependency_status=dependency_status,
        systemd_status=(
            scheduler_evidence.fetch_systemd_status(job, log_status)
            if job.scheduler == "systemd"
            else None
        ),
        schedule_enabled=scheduler_evidence.schedule_enabled(job),
        now=shared.now,
        process_running=shared.running_by_id[job.id],
        launcher_history=launcher_history,
    )
    evaluated["failure_alert"] = failure_alert_status(job, launcher_history)
    findings = build_job_findings(job, evaluated, shared.now)
    evaluated["health_findings"] = [finding.as_dict() for finding in findings]
    evaluated["operator_url"] = findings[0].operator_url
    return evaluated


def _with_dependencies(
    definitions: Sequence[CronJobDefinition],
) -> List[CronJobDefinition]:
    by_id = {job.id: job for job in list_cron_jobs()}
    by_id.update({job.id: job for job in definitions})
    ordered: List[CronJobDefinition] = []
    seen: set[str] = set()

    def visit(job: CronJobDefinition) -> None:
        if job.id in seen:
            return
        seen.add(job.id)
        if job.dependency_job_id in by_id:
            visit(by_id[job.dependency_job_id])
        ordered.append(job)

    for job in definitions:
        visit(job)
    return ordered


def evaluate_jobs(
    definitions: Sequence[CronJobDefinition],
) -> tuple[List[Dict[str, Any]], SharedEvidence]:
    """Evaluate jobs, and the jobs they depend on, against one evidence pass."""

    requested = {job.id for job in definitions}
    selected = _with_dependencies(definitions)
    shared = collect_shared_evidence(selected)
    status_by_id: Dict[str, str] = {}
    jobs: List[Dict[str, Any]] = []
    for job in selected:
        evaluated = evaluate_job(
            job,
            shared,
            status_by_id.get(job.dependency_job_id) if job.dependency_job_id else None,
        )
        status_by_id[job.id] = evaluated["status"]
        if job.id in requested:
            jobs.append(evaluated)
    return jobs, shared
