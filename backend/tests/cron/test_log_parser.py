"""Tests for cron log parsing used by the admin dashboard."""

import importlib.util
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.services.cron import log_parser
from backend.services.cron.health import evaluate_job_health
from backend.services.cron.registry import get_cron_job


REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_SCRIPTS = REPO_ROOT / ".github" / "workflows"


def _load_cron_helpers():
    return log_parser


def test_workflow_cron_helpers_reexport_the_backend_parser():
    if str(WORKFLOW_SCRIPTS) not in sys.path:
        sys.path.append(str(WORKFLOW_SCRIPTS))
    module_path = WORKFLOW_SCRIPTS / "scripts" / "utils" / "cron_helpers.py"
    spec = importlib.util.spec_from_file_location("cron_helpers_for_test", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.get_cron_job_status is log_parser.get_cron_job_status
    assert log_parser.DEFAULT_LOGS_DIR == WORKFLOW_SCRIPTS / "scripts" / "logs"


def test_get_cron_job_status_uses_current_run_start_not_earlier_completion(
    monkeypatch,
):
    cron_helpers = _load_cron_helpers()
    logs_dir = WORKFLOW_SCRIPTS / "scripts" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    test_date = "20990101"
    log_file = logs_dir / f"extract_urls_hourly_{test_date}.log"

    morning = datetime(2099, 1, 1, 8, 8, 0)
    afternoon = datetime(2099, 1, 1, 17, 26, 13)

    log_body = (
        f"{morning.strftime('%Y-%m-%d %H:%M:%S')} - cron.extract_urls_hourly - INFO - "
        "Starting cron job: extract_urls_hourly\n"
        f"{morning.strftime('%Y-%m-%d %H:%M:%S')} - cron.extract_urls_hourly - INFO - "
        "URL Extraction completed successfully\n"
        f"{morning.strftime('%Y-%m-%d %H:%M:%S')} - cron.extract_urls_hourly - INFO - "
        "Cron job completed successfully: extract_urls_hourly\n"
        f"{afternoon.strftime('%Y-%m-%d %H:%M:%S')} - cron.extract_urls_hourly - INFO - "
        "Starting cron job: extract_urls_hourly\n"
    )

    log_file.write_text(log_body, encoding="utf-8")

    def fake_run(cmd, capture_output, text, timeout):
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=0,
            stdout="root 12345 python -m scripts.hourly.extract_urls_hourly\n",
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", fake_run)

    try:
        status = cron_helpers.get_cron_job_status("extract_urls_hourly", test_date)
    finally:
        log_file.unlink(missing_ok=True)

    assert status["is_running"] is True
    assert status["status"] == "running"
    assert status["last_run"] == afternoon.strftime("%Y-%m-%d %H:%M:%S")


def test_get_cron_job_status_ignores_untimestamped_failure_before_current_run():
    cron_helpers = _load_cron_helpers()
    logs_dir = WORKFLOW_SCRIPTS / "scripts" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    test_date = "20990102"
    log_file = logs_dir / f"extract_urls_hourly_{test_date}.log"
    morning = "2099-01-02 08:00:00"
    afternoon = "2099-01-02 17:00:00"
    log_file.write_text(
        f"{morning} - Starting cron job: extract_urls_hourly\n"
        "cron job failed: old wrapped failure\n"
        f"{afternoon} - Starting cron job: extract_urls_hourly\n",
        encoding="utf-8",
    )

    running = subprocess.CompletedProcess(
        args=[], returncode=0, stdout="python extract_urls_hourly", stderr=""
    )
    try:
        with patch("subprocess.run", return_value=running):
            status = cron_helpers.get_cron_job_status("extract_urls_hourly", test_date)
    finally:
        log_file.unlink(missing_ok=True)

    assert status["status"] == "running"
    assert status["last_run"] == afternoon


def test_get_cron_job_status_reads_only_a_bounded_log_tail(monkeypatch, tmp_path):
    cron_helpers = _load_cron_helpers()
    monkeypatch.setenv("PWC_CRON_LOG_DIR", str(tmp_path))
    test_date = "20990103"
    log_file = tmp_path / f"bounded_{test_date}.log"
    log_file.write_bytes(
        b"x" * (cron_helpers.MAX_CRON_LOG_READ_BYTES + 128)
        + b"\n2099-01-03 17:00:00 - Starting cron job: bounded\n"
        + b"2099-01-03 17:00:01 - Cron job completed successfully: bounded\n"
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        ),
    )

    status = cron_helpers.get_cron_job_status("bounded", test_date)

    assert status["status"] == "success_no_work"
    assert status["last_run"] == "2099-01-03 17:00:01"


def test_evaluate_job_health_does_not_mark_recent_run_as_stuck():
    job = get_cron_job("extract_urls")
    assert job is not None
    recent = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with patch("backend.services.cron.evidence.is_process_running", return_value=True):
        evaluated = evaluate_job_health(
            job,
            {
                "status": "running",
                "last_run": recent,
                "is_running": True,
                "work_metrics": {},
            },
            db_metrics={
                "last_write": datetime.now(timezone.utc),
                "recent_writes": 10,
            },
            lock_state={"exists": True, "stale": False},
        )
    assert evaluated["status"] == "running"
    assert evaluated["status"] != "stuck"


def test_get_cron_job_status_parses_queue_specific_github_metrics():
    cron_helpers = _load_cron_helpers()
    logs_dir = WORKFLOW_SCRIPTS / "scripts" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    test_date = "20990103"
    log_file = logs_dir / f"github_stars_cron_{test_date}.log"
    log_file.write_text(
        "2099-01-03 08:00:00 - Starting GitHub Stars Update\n"
        '2099-01-03 08:00:01 - GITHUB_STARS_SUMMARY {"fresh_credential": '
        '"PWC_GITHUB_TOKEN", "fresh_selected_groups": 2, '
        '"fresh_successes": 0, "fresh_failures": 2, '
        '"fresh_credential_failures": 2}\n'
        "2099-01-03 08:00:02 - GitHub Stars Update job failed: credential rejected\n",
        encoding="utf-8",
    )

    try:
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout="", stderr=""
            ),
        ):
            status = cron_helpers.get_cron_job_status("github_stars_cron", test_date)
    finally:
        log_file.unlink(missing_ok=True)

    assert status["status"] == "failed"
    assert status["work_metrics"]["fresh_credential"] == "PWC_GITHUB_TOKEN"
    assert status["work_metrics"]["fresh_credential_failures"] == 2


def test_get_cron_job_status_parses_daily_curation_summary():
    cron_helpers = _load_cron_helpers()
    logs_dir = WORKFLOW_SCRIPTS / "scripts" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    test_date = "20990105"
    log_file = logs_dir / f"enqueue_hf_daily_paper_curation_{test_date}.log"
    log_file.write_text(
        "2099-01-05 08:00:00 - Starting cron job: enqueue_hf_daily_paper_curation\n"
        '2099-01-05 08:00:01 - HF_DAILY_CURATION_SUMMARY {"created": 2, '
        '"dispatch_enabled": true, "queued": 4}\n'
        "2099-01-05 08:00:02 - Cron job completed successfully: "
        "enqueue_hf_daily_paper_curation\n",
        encoding="utf-8",
    )
    try:
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout="", stderr=""
            ),
        ):
            status = cron_helpers.get_cron_job_status(
                "enqueue_hf_daily_paper_curation", test_date
            )
    finally:
        log_file.unlink(missing_ok=True)

    assert status["work_metrics"] == {
        "created": 2,
        "dispatch_enabled": True,
        "queued": 4,
    }


def test_get_cron_job_status_counts_named_paper_groups_as_work():
    cron_helpers = _load_cron_helpers()
    logs_dir = WORKFLOW_SCRIPTS / "scripts" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    test_date = "20990106"
    log_file = logs_dir / f"sync_artificial_analysis_{test_date}.log"
    log_file.write_text(
        "2099-01-06 08:00:00 - Starting cron job: sync_artificial_analysis\n"
        "2099-01-06 08:00:01 - Papers processed: language=60 tts=14\n"
        "2099-01-06 08:00:02 - Cron job completed successfully: "
        "sync_artificial_analysis\n",
        encoding="utf-8",
    )

    try:
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout="", stderr=""
            ),
        ):
            status = cron_helpers.get_cron_job_status(
                "sync_artificial_analysis", test_date
            )
    finally:
        log_file.unlink(missing_ok=True)

    assert status["status"] == "success"
    assert status["work_summary"] == "Processed 74 items"
    assert status["work_metrics"] == {
        "papers_processed": 74,
        "language_processed": 60,
        "tts_processed": 14,
    }


def test_timeout_log_is_a_failure_not_a_success():
    cron_helpers = _load_cron_helpers()
    logs_dir = WORKFLOW_SCRIPTS / "scripts" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    test_date = "20990104"
    log_file = logs_dir / f"update_citations_hourly_{test_date}.log"
    log_file.write_text(
        "2099-01-04 08:00:00 - Starting cron job: update_citations_hourly\n"
        "2099-01-04 08:45:00 - Job timed out after 2700s\n",
        encoding="utf-8",
    )
    try:
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout="", stderr=""
            ),
        ):
            status = cron_helpers.get_cron_job_status(
                "update_citations_hourly", test_date
            )
    finally:
        log_file.unlink(missing_ok=True)

    assert status["status"] == "failed"
    assert "Job timed out" in status["error"]


@pytest.mark.parametrize(
    "outcome,expected",
    [
        ("success", "success"),
        ("idle", "success_no_work"),
        ("error", "failed"),
        ("needs_review", "failed"),
    ],
)
def test_eval_outreach_entrypoint_emits_dashboard_compatible_logs(
    monkeypatch, tmp_path, outcome, expected
):
    import logging
    from backend.scripts import create_eval_verification_issues as entrypoint

    class Runner:
        counts = {}
        events = []

        def __init__(self, *args, **kwargs):
            pass

        def run(self):
            if outcome == "error":
                raise ValueError("API unavailable")
            return {
                "counts": {"needs_review": 1}
                if outcome == "needs_review"
                else {"aliases_checked": 10}
                if outcome == "success"
                else {},
                "events": [],
            }

    monkeypatch.setattr(entrypoint, "OutreachRunner", Runner)
    monkeypatch.setattr(entrypoint, "github_environment", lambda *_: {})
    monkeypatch.setenv("PWC_CRON_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(
        sys,
        "argv",
        ["outreach", "--execute", "--state-file", str(tmp_path / "ledger.sqlite3")],
    )
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", logging.WARNING)
    try:
        assert entrypoint.main() == (0 if outcome in {"success", "idle"} else 1)
        for handler in root.handlers:
            handler.flush()
        helpers = _load_cron_helpers()
        with patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, stdout=""),
        ):
            result = helpers.get_cron_job_status(
                "create_eval_verification_issues", logs_dir=tmp_path
            )
        assert result["exists"]
        assert result["status"] == expected
        assert result["last_run"] is not None
        if outcome == "success":
            assert result["work_metrics"]["repositories_processed"] == 10
    finally:
        for handler in root.handlers:
            handler.close()


def test_evaluate_job_health_measures_running_age_from_newest_systemd_start():
    job = get_cron_job("refresh_paper_embeddings")
    assert job is not None
    now = datetime(2026, 10, 20, 14, 17, tzinfo=timezone.utc)
    evaluated = evaluate_job_health(
        job,
        {
            "status": "success_no_work",
            "last_run": "2026-10-20 13:20:38",
            "work_metrics": {},
        },
        db_metrics={"last_write": now, "recent_writes": 1},
        lock_state={"exists": True, "held": False, "stale": False},
        systemd_status={"last_started_at": "Tue 2026-10-20 14:16:10 UTC"},
        process_running=True,
        now=now,
    )
    assert evaluated["output_health"]["status"] == "running"


def test_merge_duplicate_authors_run_log_reads_as_a_finished_run(monkeypatch, tmp_path):
    from backend.scripts import merge_duplicate_authors as script

    cron_helpers = _load_cron_helpers()
    monkeypatch.setenv("PWC_CRON_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(
        script, "merge_authors", lambda args: '{"dry_run": false, "merged": 3}'
    )
    handlers = list(script.logger.handlers)
    script.add_cron_log_file()
    try:
        script.run_logged(None)
    finally:
        for handler in script.logger.handlers[len(handlers) :]:
            handler.close()
            script.logger.removeHandler(handler)

    with patch(
        "subprocess.run",
        return_value=subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        ),
    ):
        status = cron_helpers.get_cron_job_status(
            "merge_duplicate_authors",
            datetime.now(timezone.utc).strftime("%Y%m%d"),
            logs_dir=tmp_path,
        )
    assert status["status"] in {"success", "success_no_work"}
    assert status["last_run"] is not None

    with patch("backend.services.cron.evidence.is_process_running", return_value=False):
        evaluated = evaluate_job_health(
            get_cron_job("merge_duplicate_authors"),
            status,
            db_metrics={"merged_author_aliases": 5706},
            lock_state={"exists": False, "stale": False},
        )
    assert evaluated["output_health"]["status"] == "healthy"
