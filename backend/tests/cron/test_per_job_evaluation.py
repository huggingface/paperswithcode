import subprocess
import sys
from datetime import UTC, datetime

from backend.services.autonomous_cron_probe import AutonomousCronProbe
from backend.services.cron import evaluation
from backend.services.cron_registry import get_cron_job, list_cron_jobs

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_dependencies_are_evaluated_first_and_only_once():
    paper = get_cron_job("calculate_paper_trending_scores")
    repo = get_cron_job("calculate_trending_scores")

    assert evaluation._with_dependencies((paper,)) == [repo, paper]
    assert evaluation._with_dependencies((repo, paper)) == [repo, paper]
    assert evaluation._with_dependencies(list_cron_jobs()) == list(list_cron_jobs())


def test_probe_job_evaluates_only_the_job_and_its_dependency(monkeypatch):
    evaluated = []

    def fake_evaluate_jobs(definitions):
        evaluated.append([job.id for job in definitions])
        return [], None

    monkeypatch.setattr(
        "backend.services.autonomous_cron_probe.evaluate_jobs", fake_evaluate_jobs
    )
    findings = AutonomousCronProbe().probe_job("calculate_paper_trending_scores", NOW)

    assert evaluated == [["calculate_paper_trending_scores"]]
    assert {finding.state.value for finding in findings} == {"unknown"}


def test_dependency_status_reaches_the_dependent_job(monkeypatch):
    paper = get_cron_job("calculate_paper_trending_scores")
    seen = {}

    def fake_evaluate_job(job, _shared, dependency_status=None):
        seen[job.id] = dependency_status
        return {"job_name": job.id, "status": f"{job.id}-status"}

    monkeypatch.setattr(evaluation, "collect_shared_evidence", lambda _jobs: None)
    monkeypatch.setattr(evaluation, "evaluate_job", fake_evaluate_job)
    jobs, _shared = evaluation.evaluate_jobs((paper,))

    assert [job["job_name"] for job in jobs] == [paper.id]
    assert seen == {
        "calculate_trending_scores": None,
        paper.id: "calculate_trending_scores-status",
    }


def test_probe_does_not_import_the_dashboard():
    code = (
        "import sys, backend.services.autonomous_cron_probe; "
        "print('backend.services.cron.dashboard' in sys.modules, "
        "'backend.services.cron_health' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.split() == ["False", "False"]


def test_health_record_and_enablement_come_from_job_fields():
    health_record_jobs = {job.id for job in list_cron_jobs() if job.health_record}
    assert health_record_jobs == {
        "autonomous_cron_health",
        "autonomous_cron_audit",
        "review_submissions",
        "monitor_chat_operational_alerts",
        "run_chat_synthetic_probe",
    }
    operator_jobs = {
        job.id: job.enablement_operator
        for job in list_cron_jobs()
        if job.enablement_operator
    }
    assert operator_jobs == {
        "autonomous_cron_health": "cron_health",
        "autonomous_cron_audit": "cron_health",
    }
    review = get_cron_job("review_submissions")
    assert review.schedule_state_file == "submission-review-schedule.json"
    assert review.duty_name == "autonomous submission review"


def test_naive_timestamps_are_utc_whatever_the_host_zone(monkeypatch):
    import time

    from backend.services.cron.timestamps import parse_timestamp

    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        expected = datetime(2026, 12, 1, 11, 40, tzinfo=UTC)
        assert parse_timestamp("2026-12-01T11:40:00") == expected
        assert parse_timestamp("2026-12-01 11:40:00") == expected
        assert parse_timestamp("2026-12-01T06:40:00-05:00") == expected
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()


def test_log_lookback_follows_the_evaluation_clock(monkeypatch):
    from backend.services.cron import evidence

    dates = []

    def fake_status(_name, date, **_kwargs):
        dates.append(date)
        return {"exists": False, "status": "unknown"}

    monkeypatch.syspath_prepend(str(evidence.WORKFLOWS_DIR))
    from scripts.utils import cron_helpers

    monkeypatch.setattr(cron_helpers, "get_cron_job_status", fake_status)
    monkeypatch.setattr(evidence, "utcnow", lambda: datetime(2030, 1, 1, tzinfo=UTC))
    job = get_cron_job("enqueue_benchmark_gap_review")
    evidence.recent_log_status(job, datetime(2026, 12, 1, 0, 5, tzinfo=UTC))

    assert dates[:3] == ["20261201", "20261130", "20261129"]
