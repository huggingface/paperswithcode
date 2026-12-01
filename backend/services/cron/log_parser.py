"""Parse a CRON job's dated log file into the status the dashboard reads."""

from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_LOGS_DIR = (
    Path(__file__).resolve().parents[3] / ".github" / "workflows" / "scripts" / "logs"
)
MAX_CRON_LOG_READ_BYTES = 2 * 1024 * 1024


def _read_log_tail(path: Path) -> list[str]:
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        offset = max(0, size - MAX_CRON_LOG_READ_BYTES)
        handle.seek(offset)
        raw = handle.read(MAX_CRON_LOG_READ_BYTES)
    if offset:
        raw = raw.partition(b"\n")[2]
    return raw.decode("utf-8", errors="replace").splitlines(keepends=True)


def get_cron_job_status(
    job_name: str,
    date: Optional[str] = None,
    *,
    logs_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Get the status of a cron job from its log file.

    Args:
        job_name: Name of the cron job
        date: Date in YYYYMMDD format (defaults to today)

    Returns:
        Dictionary with job status information
    """
    if not date:
        date = datetime.now().strftime("%Y%m%d")

    logs_dir = logs_dir or Path(os.environ.get("PWC_CRON_LOG_DIR", DEFAULT_LOGS_DIR))
    log_file = logs_dir / f"{job_name}_{date}.log"

    status = {
        "job_name": job_name,
        "date": date,
        "log_file": str(log_file),
        "exists": log_file.exists(),
        "last_run": None,
        "status": "unknown",
        "duration": None,
        "error": None,
        "is_running": False,
        "work_metrics": {},
    }

    if not log_file.exists():
        return status

    try:
        result = subprocess.run(
            ["ps", "aux"], capture_output=True, text=True, timeout=5
        )

        if result.returncode == 0:
            search_patterns = [
                job_name,
                job_name.replace("_", "-"),
                job_name.replace("_", ""),
            ]

            if job_name == "github_stars_cron":
                search_patterns.extend(["update_github_stars", "github_stars"])
            elif job_name == "update_citations_hourly":
                search_patterns.extend(["update_citations", "citations"])

            for line in result.stdout.split("\n"):
                if "python" in line and "grep" not in line:
                    for pattern in search_patterns:
                        if pattern in line:
                            status["is_running"] = True
                            break
                    if status["is_running"]:
                        break
    except (subprocess.TimeoutExpired, subprocess.SubprocessError):
        pass

    try:
        lines = _read_log_tail(log_file)

        found_completion = False
        found_failure = False
        last_start_time = None
        last_start_index = None

        for index, line in enumerate(lines):
            if "Starting" in line and (
                "cron job:" in line
                or "optimized" in line
                or "GitHub Stars Update" in line
                or "Trending Score" in line
                or "Score Calculation" in line
            ):
                timestamp_match = re.match(
                    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line
                )
                if timestamp_match:
                    last_start_time = timestamp_match.group(1)
                    last_start_index = index

        current_run_lines = (
            lines[last_start_index:] if last_start_index is not None else lines
        )

        for line in reversed(current_run_lines):
            if (
                "completed successfully" in line
                or "Job completed successfully" in line
                or "Update Completed" in line
                or "Calculation Completed" in line
            ):
                status["status"] = "success"
                found_completion = True
                break
            elif "Job timed out" in line:
                status["status"] = "failed"
                status["error"] = line.strip()
                found_failure = True
                break
            elif "failed" in line.lower() and (
                "job failed" in line.lower()
                or "cron job failed" in line.lower()
                or "extraction failed" in line.lower()
                or "url extraction failed" in line.lower()
                or "critical error" in line.lower()
                or "invalid api key" in line.lower()
                or "api key" in line.lower()
                and "invalid" in line.lower()
            ):
                status["status"] = "failed"
                found_failure = True

                if "Error:" in line:
                    status["error"] = line.split("Error:")[-1].strip()
                elif "FAILED:" in line:
                    status["error"] = line.split("FAILED:")[-1].strip()
                elif "failed:" in line.lower():
                    status["error"] = line.split(":")[-1].strip()
                break

        current_run_incomplete = (
            last_start_time is not None and not found_completion and not found_failure
        )

        if current_run_incomplete and status["is_running"]:
            status["status"] = "running"
            status["last_run"] = last_start_time
        elif not found_completion and not found_failure and status["is_running"]:
            status["status"] = "running"

        if found_completion or found_failure:
            status["is_running"] = False

        start_time = None
        end_time = None
        completion_time = None

        for line in current_run_lines:
            if "Start time:" in line:
                start_time = line.split("Start time:")[-1].strip()
            elif "End time:" in line:
                end_time = line.split("End time:")[-1].strip()
            elif "Duration:" in line:
                duration_str = line.split("Duration:")[-1].strip()
                try:
                    status["duration"] = float(duration_str.split()[0])
                except (ValueError, IndexError):
                    pass
            elif "Runtime:" in line:
                runtime_str = line.split("Runtime:")[-1].strip()
                try:
                    parts = runtime_str.split()
                    if len(parts) >= 2:
                        value = float(parts[0])
                        unit = parts[1].lower()
                        if "minute" in unit:
                            status["duration"] = value * 60
                        elif "second" in unit:
                            status["duration"] = value
                        elif "hour" in unit:
                            status["duration"] = value * 3600
                except (ValueError, IndexError):
                    pass

        if found_completion:
            for line in reversed(current_run_lines):
                if (
                    "Update Completed" in line
                    or "Calculation Completed" in line
                    or "completed successfully" in line
                ):
                    timestamp_match = re.match(
                        r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line
                    )
                    if timestamp_match:
                        completion_time = timestamp_match.group(1)
                        break

        if current_run_incomplete and status["is_running"] and last_start_time:
            status["last_run"] = last_start_time
        elif not status["last_run"]:
            if completion_time:
                status["last_run"] = completion_time
            elif end_time:
                status["last_run"] = end_time
            elif start_time:
                status["last_run"] = start_time
            elif last_start_time:
                status["last_run"] = last_start_time

        work_metrics = {}
        for line in current_run_lines:
            if "PAPER_MARKDOWN_SUMMARY " in line:
                payload = line.split("PAPER_MARKDOWN_SUMMARY ", 1)[1]
                try:
                    work_metrics.update(json.loads(payload))
                except json.JSONDecodeError:
                    pass
            elif "HOT_GITHUB_TRENDING_SUMMARY " in line:
                payload = line.split("HOT_GITHUB_TRENDING_SUMMARY ", 1)[1]
                try:
                    work_metrics.update(json.loads(payload))
                except json.JSONDecodeError:
                    pass
            elif "GITHUB_STARS_SUMMARY " in line:
                payload = line.split("GITHUB_STARS_SUMMARY ", 1)[1]
                try:
                    work_metrics.update(json.loads(payload))
                except json.JSONDecodeError:
                    pass
            elif any(
                marker in line
                for marker in (
                    "HF_DAILY_PAPERS_SUMMARY ",
                    "HF_DAILY_CURATION_SUMMARY ",
                    "HF_ARTIFACTS_SUMMARY ",
                    "PAPER_EMBEDDINGS_SUMMARY ",
                    "THUMBNAIL_PRELOAD_SUMMARY ",
                    "THUMBNAIL_MIRROR_SUMMARY ",
                    "CURATION_THUMBNAILS_SUMMARY ",
                    "CITATION_UPDATE_SUMMARY ",
                    "TRENDING_SCORES_SUMMARY ",
                    "PAPER_TRENDING_SUMMARY ",
                    "ORGANIZATION_SYNC_SUMMARY ",
                    "ORGANIZATION_TRENDING_SUMMARY ",
                )
            ):
                marker = next(
                    item
                    for item in (
                        "HF_DAILY_PAPERS_SUMMARY ",
                        "HF_DAILY_CURATION_SUMMARY ",
                        "HF_ARTIFACTS_SUMMARY ",
                        "PAPER_EMBEDDINGS_SUMMARY ",
                        "THUMBNAIL_PRELOAD_SUMMARY ",
                        "THUMBNAIL_MIRROR_SUMMARY ",
                        "CURATION_THUMBNAILS_SUMMARY ",
                        "CITATION_UPDATE_SUMMARY ",
                        "TRENDING_SCORES_SUMMARY ",
                        "PAPER_TRENDING_SUMMARY ",
                        "ORGANIZATION_SYNC_SUMMARY ",
                        "ORGANIZATION_TRENDING_SUMMARY ",
                    )
                    if item in line
                )
                try:
                    work_metrics.update(json.loads(line.split(marker, 1)[1]))
                except json.JSONDecodeError:
                    pass

            elif re.search(r"Papers processed:\s*(\d+)", line):
                match = re.search(r"Papers processed:\s*(\d+)", line)
                work_metrics["papers_processed"] = int(match.group(1))

            elif "Papers processed:" in line:
                payload = line.split("Papers processed:", 1)[1]
                named_counts = re.findall(
                    r"\b([a-z][a-z0-9_-]*)=(\d+)\b", payload, re.IGNORECASE
                )
                if named_counts:
                    work_metrics["papers_processed"] = sum(
                        int(value) for _name, value in named_counts
                    )
                    for name, value in named_counts:
                        work_metrics[f"{name.lower()}_processed"] = int(value)

            elif re.search(
                r"(?:Total\s+)?repositories processed:\s*(\d+)", line, re.IGNORECASE
            ):
                match = re.search(
                    r"(?:Total\s+)?repositories processed:\s*(\d+)", line, re.IGNORECASE
                )
                work_metrics["repositories_processed"] = int(match.group(1))

            elif re.search(r"Repository URLs updated:\s*(\d+)", line):
                match = re.search(r"Repository URLs updated:\s*(\d+)", line)
                work_metrics["repository_urls_updated"] = int(match.group(1))

            elif re.search(r"Found (\d+) papers", line):
                match = re.search(r"Found (\d+) papers", line)
                work_metrics["papers_found"] = int(match.group(1))

            elif re.search(
                r"(?:Repos updated|Trending scores updated):\s*(\d+)",
                line,
                re.IGNORECASE,
            ):
                match = re.search(
                    r"(?:Repos updated|Trending scores updated):\s*(\d+)",
                    line,
                    re.IGNORECASE,
                )
                work_metrics["repos_updated"] = int(match.group(1))

        for line in lines:
            if (
                "No papers need citation updates" in line
                and "papers_processed" not in work_metrics
            ):
                work_metrics["papers_processed"] = 0
                work_metrics["reason"] = "no_papers_to_update"
            elif (
                "No more repositories to process" in line
                and "repositories_processed" not in work_metrics
            ):
                work_metrics["repositories_processed"] = 0
                work_metrics["reason"] = "no_repos_to_update"
            elif (
                "No papers found that need processing" in line
                and "papers_processed" not in work_metrics
            ):
                work_metrics["papers_processed"] = 0
                work_metrics["reason"] = "no_papers_found"

        status["work_metrics"] = work_metrics

        if found_completion and not found_failure:
            total_work = (
                work_metrics.get("papers_processed", 0)
                + work_metrics.get("repositories_processed", 0)
                + work_metrics.get("repository_urls_updated", 0)
                + work_metrics.get("repos_updated", 0)
            )

            papers_found = work_metrics.get("papers_found", 0)
            papers_processed = work_metrics.get("papers_processed", 0)
            papers_skipped_critical = None

            for line in lines:
                if "Papers skipped (critical errors):" in line:
                    match = re.search(
                        r"Papers skipped \(critical errors\):\s*(\d+)", line
                    )
                    if match:
                        papers_skipped_critical = int(match.group(1))
                        break

            if (
                papers_found > 0
                and papers_processed == 0
                and papers_skipped_critical is not None
                and papers_skipped_critical > 0
            ):
                status["status"] = "failed"
                status["error"] = (
                    f"Found {papers_found} papers but processed 0 due to "
                    f"{papers_skipped_critical} critical errors (likely invalid API keys)"
                )
                found_failure = True
            elif total_work == 0:
                status["status"] = "success_no_work"
                status["work_summary"] = (
                    "Completed successfully but no items to process"
                )
            else:
                status["work_summary"] = f"Processed {total_work} items"

    except Exception as e:
        status["error"] = f"Failed to parse log file: {e}"

    return status
