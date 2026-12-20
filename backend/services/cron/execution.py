"""Scheduler-plane health: whether each job ran when its schedule required."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Sequence

from backend.services.cron.evidence import LAUNCHER_HISTORY_HOURS
from backend.services.cron.output_policies import (
    HealthResult,
    HealthStatus,
    OutputHealthResult,
    _worse_output,
)
from backend.services.cron.timestamps import minutes_since, parse_timestamp, to_iso8601
from backend.services.cron.registry import CronJobDefinition


class ExecutionHealthResult(HealthResult, total=False):
    scheduler: str
    applicable: bool
    last_expected_at: str | None
    next_expected_at: str | None
    last_started_at: str | None
    last_completed_at: str | None
    evidence_source: str | None
    recent_runs: Dict[str, Any]


def _execution_health(
    job: CronJobDefinition,
    *,
    running: bool,
    log_status: Dict[str, Any],
    systemd_status: Optional[Dict[str, Any]],
    schedule_enabled: bool | None,
    now: datetime,
    open_launches: Sequence[str] = (),
) -> ExecutionHealthResult:
    previous_expected, next_expected = job.schedule_slots(now) or (None, None)
    base = {
        "scheduler": job.scheduler,
        "last_expected_at": to_iso8601(previous_expected),
        "next_expected_at": to_iso8601(next_expected),
        "last_started_at": None,
        "last_completed_at": None,
    }
    if job.scheduler == "manual":
        return _manual_execution(base, running=running, log_status=log_status)
    evidence = systemd_status or {}
    if schedule_enabled is False:
        return _disabled_execution(job, base, evidence, running=running)
    if not evidence.get("available"):
        return {
            **base,
            "status": "unknown",
            "reason": "systemd timer evidence is unavailable",
        }
    base.update(
        last_started_at=to_iso8601(evidence.get("last_started_at")),
        last_completed_at=to_iso8601(evidence.get("last_completed_at")),
        next_expected_at=to_iso8601(evidence.get("next_trigger_at"))
        or base["next_expected_at"],
    )
    if not evidence.get("enabled") or not evidence.get("timer_active"):
        return {
            **base,
            "status": "broken",
            "reason": "systemd timer is disabled or inactive",
        }
    active = _active_execution(
        job, base, evidence, running=running, now=now, open_launches=open_launches
    )
    if active is not None:
        return active
    if evidence.get("service_result") not in {None, "", "success"} or evidence.get(
        "exec_main_status"
    ) not in {None, 0}:
        return {
            **base,
            "status": "broken",
            "reason": "latest systemd service invocation failed",
        }
    return _completion_execution(
        job, base, evidence, previous_expected=previous_expected, now=now
    )


def _manual_execution(
    base: Dict[str, Any], *, running: bool, log_status: Dict[str, Any]
) -> ExecutionHealthResult:
    result = log_status.get("status", "unknown")
    status = (
        "running"
        if running
        else (
            "broken"
            if result == "failed"
            else ("healthy" if result in {"success", "success_no_work"} else "unknown")
        )
    )
    return {
        **base,
        "status": status,
        "reason": (
            "manual invocation is active"
            if running
            else "latest manual invocation status"
        ),
    }


def _disabled_execution(
    job: CronJobDefinition,
    base: Dict[str, Any],
    evidence: Dict[str, Any],
    *,
    running: bool,
) -> ExecutionHealthResult:
    duty_name = job.duty_name or job.display_name
    if not evidence.get("available"):
        return {
            **base,
            "status": "unknown",
            "applicable": False,
            "reason": (
                "cannot verify disabled scheduler state because systemd "
                "evidence is unavailable"
            ),
        }
    if (
        evidence.get("enabled")
        or evidence.get("timer_active")
        or evidence.get("service_active")
        or running
    ):
        return {
            **base,
            "status": "broken",
            "applicable": False,
            "reason": (f"{duty_name} timer is active while disabled by configuration"),
        }
    return {
        **base,
        "status": "healthy",
        "applicable": False,
        "reason": f"{duty_name} is disabled by configuration",
    }


def _active_run_started_at(
    service_started_at: Optional[str], open_launches: Sequence[str]
) -> Optional[datetime | str]:
    service_start = parse_timestamp(service_started_at)
    launches = sorted(
        launch
        for launch in map(parse_timestamp, open_launches)
        if launch is not None and (service_start is None or launch >= service_start)
    )
    return launches[0] if launches else service_started_at


def _active_execution(
    job: CronJobDefinition,
    base: Dict[str, Any],
    evidence: Dict[str, Any],
    *,
    running: bool,
    now: datetime,
    open_launches: Sequence[str] = (),
) -> Optional[ExecutionHealthResult]:
    if evidence.get("service_active") or running:
        age = minutes_since(
            _active_run_started_at(
                evidence.get("active_started_at") or evidence.get("last_started_at"),
                open_launches,
            ),
            now=now,
        )
        if age is not None and age > job.expected_runtime_minutes:
            return {
                **base,
                "status": "stuck",
                "reason": f"systemd service exceeded its {job.expected_runtime_minutes}m runtime budget",
            }
        return {**base, "status": "running", "reason": "systemd service is active"}
    if not evidence.get("service_start_queued"):
        return None
    queue_budget = job.expected_runtime_minutes + job.schedule_grace_minutes
    queue_age = minutes_since(evidence.get("queued_since_at"), now=now)
    if queue_age is None:
        return {
            **base,
            "status": "unknown",
            "reason": ("systemd start is queued but its queue age is unavailable"),
        }
    if queue_age > queue_budget:
        return {
            **base,
            "status": "stuck",
            "reason": (
                f"systemd start remained queued beyond its {queue_budget}m budget"
            ),
        }
    return {
        **base,
        "status": "running",
        "reason": "systemd start is queued",
    }


def _completion_execution(
    job: CronJobDefinition,
    base: Dict[str, Any],
    evidence: Dict[str, Any],
    *,
    previous_expected: Optional[datetime],
    now: datetime,
) -> ExecutionHealthResult:
    grace = timedelta(minutes=job.schedule_grace_minutes)
    completed = parse_timestamp(evidence.get("last_completed_at"))
    if completed is None and (persistent := evidence.get("persistent_execution")):
        base.update(
            last_started_at=to_iso8601(persistent.get("started_at")),
            last_completed_at=to_iso8601(persistent.get("completed_at")),
            evidence_source=persistent.get("source"),
        )
        if persistent.get("status") == "failed":
            return {
                **base,
                "status": "broken",
                "reason": "persistent execution evidence reports failure",
            }
        completed = parse_timestamp(persistent.get("completed_at"))
    if completed is None and previous_expected:
        boot_started = parse_timestamp(evidence.get("boot_started_at"))
        last_trigger = parse_timestamp(evidence.get("last_trigger_at"))
        if (
            boot_started is not None
            and previous_expected < boot_started
            and last_trigger is not None
            and last_trigger < boot_started
        ):
            return {
                **base,
                "status": "unknown",
                "reason": (
                    "pre-reboot systemd slot lacks persistent terminal evidence"
                ),
            }
    if previous_expected and (
        completed is None or completed < previous_expected - grace
    ):
        activated = parse_timestamp(evidence.get("timer_activated_at"))
        if (
            activated is not None
            and previous_expected < activated
            and not evidence.get("last_trigger_at")
        ):
            return {
                **base,
                "status": "healthy",
                "reason": (
                    "timer enabled after the last scheduled slot; "
                    "first systemd invocation pending"
                ),
            }
        late = now > previous_expected + grace
        return {
            **base,
            "status": "broken" if late else "degraded",
            "reason": (
                "expected systemd invocation is overdue"
                if late
                else "waiting for expected systemd invocation"
            ),
        }
    return {
        **base,
        "status": "healthy",
        "reason": "systemd timer and latest service exit are healthy",
    }


def _launcher_history_health(
    job: CronJobDefinition,
    execution: ExecutionHealthResult,
    history: Dict[str, Any] | None,
) -> ExecutionHealthResult:
    """Escalate execution health from recent failures the latest exit hides."""

    if not history or execution.get("applicable") is False:
        return execution
    runs = int(history.get("runs") or 0)
    failures = int(history.get("failures") or 0)
    streak = int(history.get("consecutive_failures") or 0)
    lock_skips = int(history.get("lock_skips") or 0)
    window = history.get("window_hours", LAUNCHER_HISTORY_HOURS)
    findings: list[tuple[str, str]] = []
    if streak >= 2:
        findings.append(("broken", f"the last {streak} launcher exits failed"))
    elif failures >= 3 and runs and failures / runs >= 0.1:
        findings.append(
            (
                "broken" if failures / runs >= 0.5 else "degraded",
                f"{failures} of {runs} runs failed in the last {window}h",
            )
        )
    if lock_skips and job.lock_skip_misses_work:
        findings.append(
            (
                "degraded",
                f"{lock_skips} run(s) skipped in the last {window}h because "
                "another run held the shared lock",
            )
        )
    if not findings:
        return {**execution, "recent_runs": history}
    status = execution["status"]
    for candidate, _reason in findings:
        status = _worse_output(status, candidate)
    reasons = [execution["reason"], *(reason for _status, reason in findings)]
    return {
        **execution,
        "status": status,
        "reason": "; ".join(reasons),
        "recent_runs": history,
    }


def failure_alert_status(
    job: CronJobDefinition, runs: Dict[str, Any] | None
) -> Dict[str, Any] | None:
    if not job.failure_alert_after:
        return None
    streak = int((runs or {}).get("consecutive_failures") or 0)
    return {
        "after_consecutive_failures": job.failure_alert_after,
        "consecutive_failures": streak,
        "alerting": streak >= job.failure_alert_after,
        "last_failure_at": (runs or {}).get("last_failure_at"),
    }


def _aggregate_health(
    execution: ExecutionHealthResult, output: OutputHealthResult
) -> HealthStatus:
    statuses = {execution["status"], output["status"]}
    if "stuck" in statuses:
        return "stuck"
    if "broken" in statuses:
        return "broken"
    if "degraded" in statuses:
        return "degraded"
    if "unknown" in statuses:
        return "unknown"
    if "running" in statuses:
        return "running"
    return "healthy"
