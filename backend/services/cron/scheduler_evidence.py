"""systemd timer evidence, scheduled-duty discovery and configured enablement."""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from backend.config import get_settings
from backend.services.cron.evidence import fetch_persistent_execution
from backend.services.cron.timestamps import parse_timestamp, to_iso8601
from backend.services.cron.registry import CronJobDefinition


MAX_SCHEDULE_STATE_BYTES = 4096

WORKFLOWS_DIR = Path(__file__).resolve().parents[3] / ".github" / "workflows"


def _systemd_show(unit: str, requested: str) -> Optional[Dict[str, str]]:
    try:
        result = subprocess.run(
            ["systemctl", "show", unit, f"--property={requested}"],
            capture_output=True,
            check=False,
            text=True,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return dict(
        line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
    )


def _system_boot_started_at() -> str | None:
    try:
        proc_stat = Path("/proc/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r"^btime\s+(\d+)$", proc_stat, re.MULTILINE)
    if match is None:
        return None
    started = datetime.fromtimestamp(int(match.group(1)), tz=timezone.utc)
    return to_iso8601(started)


def _read_systemd_pair(timer_unit: str, service_unit: str) -> Optional[Dict[str, Any]]:
    timer = _systemd_show(
        timer_unit,
        "LoadState,ActiveState,SubState,UnitFileState,LastTriggerUSec,"
        "NextElapseUSecRealtime,ActiveEnterTimestamp",
    )
    service = _systemd_show(
        service_unit,
        "LoadState,ActiveState,SubState,Result,ExecMainStatus,"
        "ExecMainStartTimestamp,ExecMainExitTimestamp,Job",
    )
    if timer is None or service is None:
        return None
    service_job = (
        _systemd_show(service["Job"], "JobType,State") if service.get("Job") else None
    )
    service_start_queued = bool(
        service_job
        and service_job.get("JobType") == "start"
        and service_job.get("State") in {"waiting", "running"}
    )
    return {
        "available": True,
        "timer": timer_unit,
        "service": service_unit,
        "enabled": timer.get("UnitFileState") in {"enabled", "enabled-runtime"},
        "timer_active": timer.get("ActiveState") == "active",
        "timer_state": timer.get("ActiveState"),
        "timer_substate": timer.get("SubState"),
        "last_trigger_at": timer.get("LastTriggerUSec") or None,
        "timer_activated_at": timer.get("ActiveEnterTimestamp") or None,
        "next_trigger_at": timer.get("NextElapseUSecRealtime") or None,
        "service_result": service.get("Result") or None,
        "exec_main_status": int(service.get("ExecMainStatus") or 0),
        "last_started_at": service.get("ExecMainStartTimestamp") or None,
        "last_completed_at": service.get("ExecMainExitTimestamp") or None,
        "service_active": service.get("ActiveState") == "active",
        "service_start_queued": service_start_queued,
        "boot_started_at": _system_boot_started_at(),
    }


def fetch_systemd_status(
    job: CronJobDefinition,
    log_status: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Read bounded timer/service properties for the registry-owned units.

    Duties driven by several timer/service pairs (for example the six
    preload_thumbnails lanes) are merged: the pair with the most recent
    completion provides the latest exit evidence, mirroring the previous
    latest-scheduled-workflow semantics.
    """

    pairs = job.systemd_unit_pairs
    if job.scheduler != "systemd" or not pairs:
        return {"available": False, "error": "systemd units are not registered"}

    statuses = []
    for timer_unit, service_unit in pairs:
        status = _read_systemd_pair(timer_unit, service_unit)
        if status is None:
            return {
                "available": False,
                "error": "systemd status permission denied or unavailable",
            }
        statuses.append(status)

    def timestamp_key(field: str):
        def key(status: Dict[str, Any]) -> datetime:
            parsed = parse_timestamp(status.get(field))
            return parsed or datetime.min.replace(tzinfo=timezone.utc)

        return key

    latest = max(statuses, key=timestamp_key("last_completed_at"))
    queued_statuses = [
        status for status in statuses if status.get("service_start_queued")
    ]
    queued_triggers = [status.get("last_trigger_at") for status in queued_statuses]
    queued_since_at = None
    if queued_statuses and all(
        parse_timestamp(value) is not None for value in queued_triggers
    ):
        queued_since_at = min(
            queued_triggers,
            key=lambda value: parse_timestamp(value)
            or datetime.max.replace(tzinfo=timezone.utc),
        )
    active_starts = [
        status["last_started_at"]
        for status in statuses
        if status["service_active"] and parse_timestamp(status.get("last_started_at"))
    ]
    merged = dict(latest)
    merged.update(
        enabled=all(status["enabled"] for status in statuses),
        timer_active=all(status["timer_active"] for status in statuses),
        service_active=any(status["service_active"] for status in statuses),
        service_start_queued=any(
            status.get("service_start_queued") for status in statuses
        ),
        queued_since_at=queued_since_at,
        last_started_at=max(statuses, key=timestamp_key("last_started_at")).get(
            "last_started_at"
        ),
        active_started_at=min(active_starts, key=parse_timestamp, default=None),
        next_trigger_at=min(
            (
                status["next_trigger_at"]
                for status in statuses
                if status.get("next_trigger_at")
            ),
            key=lambda value: parse_timestamp(value)
            or datetime.max.replace(tzinfo=timezone.utc),
            default=None,
        ),
        units=[status["service"] for status in statuses],
    )
    if not merged.get("last_completed_at") and log_status is not None:
        persistent = fetch_persistent_execution(job, log_status)
        if persistent is not None:
            merged["persistent_execution"] = persistent
    return merged


def discover_scheduled_duties() -> set[str]:
    """Discover pwc-cron duties from release-owned workflow and unit source."""

    duties: set[str] = set()
    for workflow in WORKFLOWS_DIR.glob("cron-*.yml"):
        source = workflow.read_text(encoding="utf-8")
        if not re.search(r"^\s{2}schedule:\s*$", source, re.MULTILINE):
            continue
        duties.update(re.findall(r"pwc-cron\s+([a-z0-9_]+)", source))
    duties.discard("status")

    deploy_dir = WORKFLOWS_DIR.parents[1] / "deploy"
    for pattern in (
        "systemd/pwc-*.service",
        "systemd/cron/pwc-*.service",
        "autonomous/*.service",
    ):
        for service in deploy_dir.glob(pattern):
            if not service.with_suffix(".timer").is_file():
                continue
            match = re.search(
                r"^ExecStart=.*/pwc-cron(?:-throttled)?\s+([a-z0-9_]+)",
                service.read_text(encoding="utf-8"),
                re.MULTILINE,
            )
            if match:
                duties.add(match.group(1))
    return duties


def schedule_enabled(
    job: CronJobDefinition, settings: Any | None = None
) -> bool | None:
    """Return the configured scheduler state for conditionally enabled duties."""

    if not job.enablement_settings:
        return None
    active_settings = settings or get_settings()
    cron_log_dir = getattr(active_settings, "cron_log_dir", None)
    if job.schedule_state_file and cron_log_dir:
        state_path = Path(cron_log_dir) / job.schedule_state_file
        try:
            state_raw = state_path.read_bytes()
        except FileNotFoundError:
            pass
        except OSError:
            return None
        else:
            if len(state_raw) > MAX_SCHEDULE_STATE_BYTES:
                return None
            try:
                state = json.loads(state_raw)
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None
            if not isinstance(state, dict) or not isinstance(
                state.get("enabled"), bool
            ):
                return None
            return state["enabled"]
    return all(
        bool(getattr(active_settings, setting)) for setting in job.enablement_settings
    )
