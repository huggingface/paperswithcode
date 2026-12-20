"""Bounded readers for CRON process, lock, log, database and launcher evidence."""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import psycopg2
from psycopg2.extras import RealDictCursor

from backend.config import get_settings
from backend.services.cron.log_parser import get_cron_job_status
from backend.services.cron.timestamps import parse_timestamp, to_iso8601, utcnow
from backend.services.cron.artifact_health import enrichment_snapshot_metrics
from backend.services.cron.registry import CronJobDefinition, list_cron_jobs

MAX_LAUNCHER_EVIDENCE_BYTES = 1024 * 1024


MAX_LAUNCHER_HISTORY_BYTES = 4 * 1024 * 1024


LAUNCHER_HISTORY_HOURS = 24


def _capture_processes() -> tuple[list[tuple[int, int, str]], set[int]]:
    result = subprocess.run(
        ["ps", "-eo", "pid=,ppid=,args="],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if result.returncode != 0:
        return [], set()
    processes: list[tuple[int, int, str]] = []
    for line in result.stdout.splitlines():
        fields = line.strip().split(maxsplit=2)
        if len(fields) != 3:
            continue
        pid, parent_pid, command = fields
        processes.append((int(pid), int(parent_pid), command))
    parents = {pid: parent_pid for pid, parent_pid, _command in processes}
    diagnostic_ancestry = {os.getpid()}
    cursor = os.getpid()
    while (parent := parents.get(cursor)) is not None:
        if parent in diagnostic_ancestry:
            break
        diagnostic_ancestry.add(parent)
        if parent == 1:
            break
        cursor = parent
    return processes, diagnostic_ancestry


def _patterns_are_running(
    patterns: tuple[str, ...],
    processes: list[tuple[int, int, str]],
    diagnostic_ancestry: set[int],
) -> bool:
    if not patterns:
        return False
    for pid, _parent_pid, command in processes:
        if pid in diagnostic_ancestry or "python" not in command or "grep" in command:
            continue
        if any(_names_process(pattern, command) for pattern in patterns):
            return True
    return False


def _names_process(pattern: str, command: str) -> bool:
    """Whether ``command`` contains ``pattern`` as a whole name.

    ``scripts.hourly.sync_parsebench`` must not match the command of
    ``scripts.hourly.sync_parsebench_2``, so the pattern may not run on into
    further identifier characters.
    """
    return re.search(re.escape(pattern) + r"(?![A-Za-z0-9_])", command) is not None


def is_process_running(patterns: tuple[str, ...]) -> bool:
    processes, diagnostic_ancestry = _capture_processes()
    return _patterns_are_running(patterns, processes, diagnostic_ancestry)


def get_lock_state(
    lock_file: Optional[str], expected_runtime_minutes: int
) -> Dict[str, Any]:
    if not lock_file:
        return {
            "exists": False,
            "held": False,
            "probe_status": "not_applicable",
            "stale": False,
            "age_minutes": None,
        }

    path = Path(lock_file)
    if not path.exists():
        return {
            "exists": False,
            "held": False,
            "probe_status": "unlocked",
            "stale": False,
            "age_minutes": None,
        }

    age_minutes = (utcnow().timestamp() - path.stat().st_mtime) / 60
    held: Optional[bool]
    probe_status = "unknown"
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                held = True
                probe_status = "held"
            else:
                held = False
                probe_status = "unlocked"
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
    except (PermissionError, OSError):
        held = None
    return {
        "exists": True,
        "held": held,
        "probe_status": probe_status,
        "stale": held is True and age_minutes > expected_runtime_minutes,
        "age_minutes": round(age_minutes, 1),
        "path": str(path),
    }


def fetch_db_freshness(query: str) -> Dict[str, Any]:
    settings = get_settings()
    conn = psycopg2.connect(
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
        connect_timeout=5,
        options="-c statement_timeout=10000",
    )
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(query)
            row = cursor.fetchone() or {}
        metrics: Dict[str, Any] = {}
        last_write = row.get("last_write")
        if last_write is not None:
            metrics["last_write"] = last_write
            metrics["last_write_iso"] = to_iso8601(last_write)
        for key, value in row.items():
            if key == "last_write":
                continue
            metrics[key] = int(value or 0)
        return metrics
    finally:
        conn.close()


def _normalize_db_metric(_key: str, value: Any) -> Any:
    if isinstance(value, datetime):
        return to_iso8601(value)
    if isinstance(value, str):
        return value[:128]
    return int(value or 0)


def fetch_db_freshness_batch(
    jobs: list[CronJobDefinition],
) -> dict[str, Dict[str, Any]]:
    """Run every configured freshness query through one database connection."""

    settings = get_settings()
    conn = psycopg2.connect(
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
        user=settings.db_user,
        password=settings.db_password,
        connect_timeout=5,
        options="-c statement_timeout=10000",
    )
    conn.autocommit = True
    results: dict[str, Dict[str, Any]] = {}
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            operators: dict[str, list[CronJobDefinition]] = {}
            for job in jobs:
                if job.enablement_operator:
                    operators.setdefault(job.enablement_operator, []).append(job)
            for operator, operator_jobs in operators.items():
                try:
                    cursor.execute(
                        "SELECT enabled FROM autonomous_operator_state "
                        "WHERE operator = %s",
                        (operator,),
                    )
                    state = cursor.fetchone() or {}
                    for job in operator_jobs:
                        results[job.id] = {"operator_enabled": state.get("enabled")}
                except psycopg2.Error as exc:
                    for job in operator_jobs:
                        results[job.id] = {
                            "operator_state_error": _sanitized_adapter_error(
                                exc, "operator state"
                            )
                        }
            for job in jobs:
                if not job.db_freshness_query:
                    continue
                try:
                    cursor.execute(job.db_freshness_query)
                    row = cursor.fetchone() or {}
                    metrics: Dict[str, Any] = {}
                    last_write = row.get("last_write")
                    if last_write is not None:
                        metrics["last_write"] = last_write
                        metrics["last_write_iso"] = to_iso8601(last_write)
                    for key, value in row.items():
                        if key != "last_write":
                            metrics[key] = _normalize_db_metric(key, value)
                    results[job.id] = metrics
                except psycopg2.Error as exc:
                    results[job.id] = {
                        "freshness_error": _sanitized_adapter_error(
                            exc, "database freshness"
                        )
                    }
    finally:
        conn.close()
    return results


def fetch_thumbnail_cache_freshness() -> Dict[str, Any]:
    settings = get_settings()
    cache_dir = Path(settings.thumbnail_cache_dir)
    if not cache_dir.is_absolute():
        cache_dir = Path(__file__).resolve().parents[3] / cache_dir

    if not cache_dir.exists():
        return {"file_count": 0, "last_write": None, "last_write_iso": None}

    newest_mtime = None
    file_count = 0
    for path in cache_dir.rglob("*"):
        if not path.is_file():
            continue
        file_count += 1
        mtime = path.stat().st_mtime
        if newest_mtime is None or mtime > newest_mtime:
            newest_mtime = mtime

    last_write = (
        datetime.fromtimestamp(newest_mtime, tz=timezone.utc) if newest_mtime else None
    )
    return {
        "file_count": file_count,
        "last_write": last_write,
        "last_write_iso": to_iso8601(last_write),
        "recent_writes": file_count,
    }


def _fetch_chat_health_output(filename: str) -> Dict[str, Any]:
    path = Path(get_settings().cron_log_dir) / filename
    try:
        raw = path.read_bytes()
    except (FileNotFoundError, PermissionError, OSError):
        return {"monitor_record_available": False}
    if len(raw) > 16 * 1024:
        return {"monitor_record_available": False}
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"monitor_record_available": False}
    if not isinstance(payload, dict):
        return {"monitor_record_available": False}
    return {
        "monitor_record_available": True,
        "monitor_status": str(payload.get("status") or "unknown")[:16],
        "monitor_reason_code": str(payload.get("reason_code") or "")[:64] or None,
        "monitor_completed_at": str(payload.get("completed_at") or "")[:64] or None,
        "undelivered_alert_events": max(0, int(payload.get("pending") or 0)),
        "new_alert_events": max(0, int(payload.get("new_events") or 0)),
        "delivered_alert_events": max(0, int(payload.get("delivered") or 0)),
    }


def fetch_chat_monitor_output() -> Dict[str, Any]:
    return _fetch_chat_health_output("chat-operational-alert-health.json")


def fetch_chat_synthetic_output() -> Dict[str, Any]:
    return _fetch_chat_health_output("chat-synthetic-probe-health.json")


def fetch_submission_review_output() -> Dict[str, Any]:
    path = (
        Path(get_settings().cron_log_dir) / "autonomous-submission-review-health.json"
    )
    try:
        raw = path.read_bytes()
    except (FileNotFoundError, PermissionError, OSError):
        return {"review_record_available": False}
    if len(raw) > 16 * 1024:
        return {"review_record_available": False}
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"review_record_available": False}
    if not isinstance(payload, dict):
        return {"review_record_available": False}
    return {
        "review_record_available": True,
        "review_status": str(payload.get("status") or "unknown")[:16],
        "review_completed_at": str(payload.get("completed_at") or "")[:64] or None,
        "submissions_claimed": max(0, int(payload.get("claimed") or 0)),
        "review_dry_run": bool(payload.get("dry_run")),
        "review_remote_launch": bool(payload.get("remote_launch")),
        "review_error_class": str(payload.get("error_class") or "")[:128] or None,
    }


def _persistent_execution_paths(settings: Any) -> tuple[Path, Path] | None:
    if settings.environment not in {"production", "staging"}:
        return None
    return (
        Path(settings.cron_log_dir) / "launcher.jsonl",
        Path("/srv/paperswithcode/environments")
        / settings.environment
        / "current/release.json",
    )


def _launcher_paths(settings: Any) -> tuple[Path, ...]:
    if settings.environment not in {"production", "staging"}:
        return ()
    directories = [Path(settings.cron_log_dir)]
    if settings.environment == "production":
        directories += [
            Path(job.log_directory) for job in list_cron_jobs() if job.log_directory
        ]
    return tuple(
        dict.fromkeys(directory / "launcher.jsonl" for directory in directories)
    )


def fetch_persistent_execution(
    job: CronJobDefinition,
    log_status: Dict[str, Any],
    *,
    launcher_path: Path | None = None,
    manifest_path: Path | None = None,
) -> Dict[str, Any] | None:
    """Pair an exact-release launcher start with a terminal file-log result."""

    if launcher_path is None or manifest_path is None:
        settings = get_settings()
        paths = _persistent_execution_paths(settings)
        if paths is None:
            return None
        launcher_path, manifest_path = paths
        if job.log_directory and settings.environment == "production":
            launcher_path = Path(job.log_directory) / "launcher.jsonl"

    try:
        manifest_raw = manifest_path.read_bytes()
    except OSError:
        return None
    if len(manifest_raw) > 64 * 1024:
        return None
    try:
        manifest = json.loads(manifest_raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    release_sha = manifest.get("git_sha") if isinstance(manifest, dict) else None
    if not isinstance(release_sha, str) or not re.fullmatch(
        r"[0-9a-f]{40}", release_sha
    ):
        return None

    raw = _read_launcher_tail(launcher_path, MAX_LAUNCHER_EVIDENCE_BYTES)
    if raw is None:
        return None

    terminal_status = str(log_status.get("status") or "unknown")
    if terminal_status not in {"success", "success_no_work", "failed"}:
        return None
    completed = parse_timestamp(log_status.get("last_run"))
    if completed is None:
        return None

    for raw_line in reversed(raw.splitlines()):
        try:
            record = json.loads(raw_line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict) or record.get("event"):
            continue
        if record.get("job") != job.id and record.get("health_job") != job.id:
            continue
        if record.get("git_sha") != release_sha:
            continue
        started = parse_timestamp(record.get("at"))
        if started is None or completed < started:
            return None
        return {
            "status": "failed" if terminal_status == "failed" else "success",
            "started_at": to_iso8601(started),
            "completed_at": to_iso8601(completed),
            "release_sha": release_sha,
            "source": "launcher_and_file_log",
        }
    return None


def _read_launcher_tail(path: Path, max_bytes: int) -> bytes | None:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            offset = max(0, handle.tell() - max_bytes)
            handle.seek(offset)
            raw = handle.read(max_bytes)
    except OSError:
        return None
    return raw.partition(b"\n")[2] if offset else raw


def fetch_launcher_history(
    *,
    launcher_path: Path | None = None,
    now: datetime | None = None,
) -> Dict[str, Dict[str, Any]]:
    """Count recent launcher exits, failures, and lock skips per health job.

    Launches without a matching exit or lock skip are kept as open launches:
    the launcher records a launch only after a throttle slot is free, so an
    open launch dates a run that is still going, not its wait.

    systemd keeps only the latest exit, so a job that fails every run but is
    running now, or a monitor that failed hundreds of times before its latest
    success, looks fine without this history.
    """

    paths = (
        _launcher_paths(get_settings()) if launcher_path is None else (launcher_path,)
    )
    cutoff = (now or utcnow()) - timedelta(hours=LAUNCHER_HISTORY_HOURS)
    records: list[tuple[datetime, int, Dict[str, Any]]] = []
    for path in paths:
        raw = _read_launcher_tail(path, MAX_LAUNCHER_HISTORY_BYTES)
        if raw is None:
            continue
        for raw_line in raw.splitlines():
            try:
                record = json.loads(raw_line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(record, dict) or record.get("event") not in {
                None,
                "exit",
                "lock_skipped",
            }:
                continue
            finished = parse_timestamp(record.get("at"))
            if finished is None or finished < cutoff:
                continue
            records.append((finished, len(records), record))
    records.sort(key=lambda item: item[:2], reverse=True)
    history: Dict[str, Dict[str, Any]] = {}
    streak_closed: set[str] = set()
    ended: Dict[str, set[str]] = {}
    for finished, _, record in records:
        job_id = str(record.get("job") or record.get("health_job") or "")
        summary = history.setdefault(
            job_id,
            {
                "window_hours": LAUNCHER_HISTORY_HOURS,
                "runs": 0,
                "failures": 0,
                "lock_skips": 0,
                "consecutive_failures": 0,
                "last_failure_at": None,
                "open_launches": [],
            },
        )
        if record.get("event") is None:
            if record.get("at") not in ended.get(job_id, set()):
                summary["open_launches"].insert(0, to_iso8601(finished))
            continue
        ended.setdefault(job_id, set()).add(str(record.get("started_at")))
        if record["event"] == "lock_skipped":
            summary["lock_skips"] += 1
            continue
        summary["runs"] += 1
        if record.get("returncode") == 0:
            streak_closed.add(job_id)
            continue
        summary["failures"] += 1
        summary["last_failure_at"] = summary["last_failure_at"] or to_iso8601(finished)
        if job_id not in streak_closed:
            summary["consecutive_failures"] += 1
    return history


def fetch_autonomous_cron_output() -> Dict[str, Any]:
    path = Path(get_settings().cron_log_dir) / "autonomous-cron-operator-health.json"
    try:
        raw = path.read_bytes()
    except (FileNotFoundError, PermissionError, OSError):
        return {"operator_record_available": False}
    if len(raw) > 16 * 1024:
        return {"operator_record_available": False}
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"operator_record_available": False}
    if not isinstance(payload, dict):
        return {"operator_record_available": False}
    status = str(payload.get("status") or "unknown")[:32]
    healthy = status in {
        "healthy",
        "monitoring_only",
        "noop",
        "runtime_recovered",
        "source_repaired",
    }
    return {
        "operator_record_available": True,
        "operator_status": "healthy" if healthy else "degraded",
        "operator_completed_at": str(payload.get("completed_at") or "")[:64] or None,
        "operator_mode": str(payload.get("mode") or "")[:16] or None,
        "operator_reason_code": str(payload.get("reason_code") or "")[:128] or None,
    }


def _sanitized_adapter_error(value: object, adapter: str) -> str:
    message = str(value).lower()
    if any(token in message for token in ("auth", "credential", "401", "403")):
        return f"{adapter} authentication was rejected"
    if "permission" in message:
        return f"{adapter} permission denied"
    if "timeout" in message or "timed out" in message:
        return f"{adapter} request timed out"
    return f"{adapter} status is unavailable"


def _sanitized_job_error(value: object, job_id: str) -> str:
    message = str(value)
    lowered = message.lower()
    variables = sorted(set(re.findall(r"PWC_[A-Z0-9_]+", message)))
    variable = f" ({', '.join(variables)})" if variables else ""
    if any(token in lowered for token in ("credential", "token", "401", "403", "auth")):
        return f"{job_id} credential or authentication failure{variable}"
    if "429" in lowered or "rate limit" in lowered:
        return f"{job_id} upstream provider rate limiting"
    if "endpoint" in lowered:
        return f"{job_id} endpoint configuration or request failure{variable}"
    if "not readable by the backend" in lowered:
        return f"{job_id} log directory is not readable by the backend"
    return f"{job_id} latest run failed"


def _paper_markdown_monitor_snapshot() -> Dict[str, Any]:
    """Use the short cache, but populate it once in a cold health process."""
    from backend.services.papers.markdown_job_monitor import (
        get_cached_paper_markdown_job_monitor,
        get_paper_markdown_job_monitor,
    )

    snapshot = get_cached_paper_markdown_job_monitor()
    if snapshot.get("updated_at") is None:
        snapshot = get_paper_markdown_job_monitor()
    return snapshot


def _merge_paper_markdown_monitor_metrics(
    work_metrics: Dict[str, Any],
    remote: Dict[str, Any],
) -> Dict[str, Any]:
    metrics = dict(work_metrics)
    summary = remote.get("summary") or {}
    metrics["remote_monitor_available"] = bool(remote.get("available"))
    summary_metrics = {
        "progress_evidence_timeouts": "remote_progress_evidence_timeouts",
        "latest_run_failed_jobs": "terminal_shard_failures",
        "latest_run_interrupted_jobs": "interrupted_shards",
        "oldest_active_checkpoint_age_minutes": (
            "oldest_active_checkpoint_age_minutes"
        ),
        "unresolved_mount_failures": "unresolved_mount_failures",
        "recovered_mount_failures": "recovered_mount_failures",
    }
    for summary_key, metric_key in summary_metrics.items():
        if summary_key in summary:
            metrics[metric_key] = int(summary.get(summary_key) or 0)
    metrics.setdefault("remote_progress_evidence_timeouts", 0)
    mode = str(metrics.get("mode") or "live")
    budget = (remote.get("budgets") or {}).get(mode) or {}
    blockers = remote.get("blockers") or {}
    if mode in blockers:
        metrics["blocker_classification"] = blockers.get(mode) or "none"
    else:
        metrics.setdefault("blocker_classification", "none")
    if "next_admission_at" in budget:
        metrics["next_admission_at"] = budget.get("next_admission_at")
    return metrics


def _paper_markdown_work_metrics(metrics: Dict[str, Any]) -> Dict[str, Any]:
    return _merge_paper_markdown_monitor_metrics(
        metrics, _paper_markdown_monitor_snapshot()
    )


def _chat_monitor_work_metrics(metrics: Dict[str, Any]) -> Dict[str, Any]:
    return {**metrics, **fetch_chat_monitor_output()}


def _chat_synthetic_work_metrics(metrics: Dict[str, Any]) -> Dict[str, Any]:
    return {**metrics, **fetch_chat_synthetic_output()}


def _submission_review_work_metrics(metrics: Dict[str, Any]) -> Dict[str, Any]:
    return {**metrics, **fetch_submission_review_output()}


def _autonomous_cron_work_metrics(metrics: Dict[str, Any]) -> Dict[str, Any]:
    return {**metrics, **fetch_autonomous_cron_output()}


WORK_METRICS_PROVIDERS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    "enrichment_snapshot": lambda metrics: {**metrics, **enrichment_snapshot_metrics()},
    "paper_markdown_monitor": _paper_markdown_work_metrics,
    "chat_monitor": _chat_monitor_work_metrics,
    "chat_synthetic": _chat_synthetic_work_metrics,
    "submission_review": _submission_review_work_metrics,
    "autonomous_cron": _autonomous_cron_work_metrics,
}


def recent_log_status(job: CronJobDefinition, now: datetime) -> Dict[str, Any]:
    today = now.strftime("%Y%m%d")
    max_days = max(0, min(14, job.stale_after_minutes // (24 * 60) + 1))
    log_directory = Path(job.log_directory) if job.log_directory else None
    try:
        latest_status = get_cron_job_status(job.log_name, today, logs_dir=log_directory)
    except PermissionError:
        return {
            "job_name": job.log_name,
            "exists": False,
            "status": "failed",
            "error": "log directory is not readable by the backend",
            "work_metrics": {},
        }
    if latest_status.get("exists") or max_days == 0:
        return latest_status

    for days_back in range(1, max_days + 1):
        date = (now - timedelta(days=days_back)).strftime("%Y%m%d")
        candidate = get_cron_job_status(job.log_name, date, logs_dir=log_directory)
        if candidate.get("exists"):
            return candidate
    return latest_status


def job_log_status(job: CronJobDefinition, now: datetime) -> Dict[str, Any]:
    log_status = recent_log_status(job, now)
    if job.work_metrics_provider:
        provider = WORK_METRICS_PROVIDERS[job.work_metrics_provider]
        log_status["work_metrics"] = provider(
            dict(log_status.get("work_metrics") or {})
        )
    return log_status
