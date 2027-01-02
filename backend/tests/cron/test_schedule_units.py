"""Consistency contracts between the registry, the schedule table, and the
committed systemd units in deploy/systemd/cron/."""

from __future__ import annotations

import importlib.util
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.services.cron.health import discover_scheduled_duties
from backend.services.cron.job_model import CronJobDefinition, SchedulePolicy
from backend.services.cron.registry import (
    _attach_timer_schedules,
    get_cron_job,
    list_cron_jobs,
)

ROOT = Path(__file__).resolve().parents[3]
UNIT_DIR = ROOT / "deploy" / "systemd" / "cron"


def _load_deploy_module(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(ROOT / "deploy"))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(ROOT / "deploy"))
    return module


cron_schedules = _load_deploy_module("cron_schedules")
generate_cron_units = _load_deploy_module("generate_cron_units")
cron_throttle = _load_deploy_module("cron_throttle")


def _systemd_jobs():
    return [
        job
        for job in list_cron_jobs()
        if job.scheduler == "systemd" and job.id != "process_curation_thumbnails"
        if job.id not in {"monitor_chat_operational_alerts", "review_submissions"}
        if job.output_evaluator != "autonomous_cron_operator"
    ]


def test_generated_units_match_the_schedule_table():
    for spec in cron_schedules.TIMERS:
        service = UNIT_DIR / f"{spec.unit}.service"
        timer = UNIT_DIR / f"{spec.unit}.timer"
        assert service.is_file(), f"missing committed unit {service.name}"
        assert timer.is_file(), f"missing committed unit {timer.name}"
        assert service.read_text() == generate_cron_units.render_service(spec)
        assert timer.read_text() == generate_cron_units.render_timer(spec)
    expected = {
        f"{spec.unit}{suffix}"
        for spec in cron_schedules.TIMERS
        for suffix in (".service", ".timer")
    }
    assert {path.name for path in UNIT_DIR.iterdir()} == expected


def test_method_keyword_backfill_uses_250k_capacity_with_runtime_bound():
    spec = next(
        spec for spec in cron_schedules.TIMERS if spec.job == "backfill_method_keywords"
    )

    limit_index = spec.args.index("--limit")
    runtime_index = spec.args.index("--max-runtime-seconds")

    assert int(spec.args[limit_index + 1]) >= 250_000
    assert spec.args[runtime_index + 1] == "3300"


def test_method_reference_backfill_follows_each_hourly_paper_import():
    reference = next(
        spec
        for spec in cron_schedules.TIMERS
        if spec.job == "backfill_method_references"
    )

    assert reference.on_calendar == ("*-*-* *:15:00",)
    assert (
        "After=pwc-cron-import-hf-daily-papers.service"
        in generate_cron_units.render_service(reference)
    )


def test_every_migrated_registry_job_owns_committed_unit_pairs():
    for job in _systemd_jobs():
        pairs = job.systemd_unit_pairs
        assert pairs, f"{job.id} has no systemd units"
        for timer_unit, service_unit in pairs:
            assert (UNIT_DIR / timer_unit).is_file(), f"{job.id}: missing {timer_unit}"
            assert (UNIT_DIR / service_unit).is_file(), (
                f"{job.id}: missing {service_unit}"
            )
            source = (UNIT_DIR / service_unit).read_text()
            match = re.search(
                r"^ExecStart=.*/pwc-cron(?:-throttled)?\s+([a-z0-9_]+)", source, re.M
            )
            assert match and match.group(1) == job.id


def _calendar_matches(calendar: str, moment: datetime) -> bool:
    """Match the restricted OnCalendar grammar used by the generated timers."""

    parts = calendar.split()
    if len(parts) == 3:
        weekday, _date, clock = parts
        if moment.strftime("%a") != weekday:
            return False
    else:
        _date, clock = parts
    hour_spec, minute_spec, _second = clock.split(":")

    def field_matches(spec: str, value: int) -> bool:
        if spec == "*":
            return True
        if "," in spec:
            return any(field_matches(part, value) for part in spec.split(","))
        if "/" in spec:
            start, step = spec.split("/")
            return value >= int(start) and (value - int(start)) % int(step) == 0
        return value == int(spec)

    return field_matches(hour_spec, moment.hour) and field_matches(
        minute_spec, moment.minute
    )


def _policy_matches(policy, moment: datetime) -> bool:
    previous, _upcoming = policy.slots(moment)
    return previous == moment


def test_unit_calendars_cover_every_registry_schedule_policy():
    specs_by_job: dict[str, list] = {}
    for spec in cron_schedules.TIMERS:
        specs_by_job.setdefault(spec.job, []).append(spec)

    start = datetime(2026, 8, 24, tzinfo=timezone.utc)
    week = [start + timedelta(minutes=offset) for offset in range(7 * 24 * 60)]

    for job in _systemd_jobs():
        calendars = [
            calendar for spec in specs_by_job[job.id] for calendar in spec.on_calendar
        ]
        for policy in job.schedule_policies:
            uncovered = [
                moment
                for moment in week
                if _policy_matches(policy, moment)
                and not any(
                    _calendar_matches(calendar, moment) for calendar in calendars
                )
            ]
            assert not uncovered, (
                f"{job.id}: policy {policy} slot {uncovered[0]} is not covered "
                f"by unit calendars {calendars}"
            )


def test_discovery_includes_all_scheduled_duties():
    duties = discover_scheduled_duties()
    scheduled = {job.id for job in list_cron_jobs() if job.scheduler == "systemd"}
    assert scheduled <= duties | {"extract_urls"}
    missing = {
        job.id
        for job in list_cron_jobs()
        if job.scheduler == "systemd" and job.id not in duties
    }
    assert not missing, f"systemd duties missing from discovery: {missing}"


def test_no_cron_workflow_keeps_a_schedule_trigger():
    for workflow in (ROOT / ".github" / "workflows").glob("cron-*.yml"):
        source = workflow.read_text()
        if "pwc-cron" not in source:
            continue
        assert not re.search(r"^  schedule:\s*$", source, re.M), (
            f"{workflow.name} still has a schedule trigger"
        )


def test_throttle_bounds_concurrency_and_propagates_exit_code(tmp_path, monkeypatch):
    first = cron_throttle.acquire_slot(tmp_path, 1, 0)
    assert first is not None
    second = cron_throttle.acquire_slot(tmp_path, 1, 0)
    assert second is None
    first.close()
    third = cron_throttle.acquire_slot(tmp_path, 1, 0)
    assert third is not None
    third.close()

    monkeypatch.setenv("PWC_CRON_SLOT_DIR", str(tmp_path))
    monkeypatch.setenv("PWC_CRON_THROTTLE_SLOTS", "2")
    completed = type("Completed", (), {"returncode": 7})()
    with patch.object(cron_throttle.subprocess, "run", return_value=completed) as run:
        monkeypatch.setattr(sys, "argv", ["pwc-cron-throttled", "update_citations"])
        assert cron_throttle.main() == 7
    run.assert_called_once_with(
        ["/usr/local/sbin/pwc-cron", "update_citations"], check=False
    )


def test_short_refreshes_get_one_slot_more_than_bulk_jobs(monkeypatch):
    monkeypatch.delenv("PWC_CRON_THROTTLE_SLOTS", raising=False)
    monkeypatch.setattr(sys, "argv", ["pwc-cron-throttled", "update_citations"])
    with patch.object(cron_throttle, "acquire_slot", return_value=None) as acquire:
        assert cron_throttle.main() == 75
    bulk_slots = acquire.call_args.args[1]
    for unit in ("update-hot-github-trending", "paper-markdown-fresh"):
        service = (UNIT_DIR / f"pwc-cron-{unit}.service").read_text()
        assert f"PWC_CRON_THROTTLE_SLOTS={bulk_slots + 1}\n" in service


def test_throttle_requires_a_job_argument(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["pwc-cron-throttled"])
    assert cron_throttle.main() == 2


@pytest.mark.parametrize(
    "job_id,expected_after",
    [
        ("calculate_paper_trending_scores", "pwc-cron-update-hf-artifacts.service"),
        (
            "calculate_paper_trending_scores",
            "pwc-cron-calculate-trending-scores.service",
        ),
        ("refresh_paper_embeddings", "pwc-cron-import-hf-daily-papers.service"),
        ("mirror_thumbnails_to_disk", "pwc-cron-preload-thumbnails-recent.service"),
        (
            "link_papers_by_task_keywords",
            "pwc-cron-link-methods-by-references.service",
        ),
    ],
)
def test_producer_chains_declare_storm_ordering(job_id, expected_after):
    unit = "pwc-cron-" + job_id.replace("_", "-")
    source = (UNIT_DIR / f"{unit}.service").read_text()
    assert expected_after in source


@pytest.mark.parametrize(
    "job_id", ["calculate_trending_scores", "calculate_paper_trending_scores"]
)
def test_trending_units_never_wait_on_the_hourly_stars_service(job_id):
    unit = "pwc-cron-" + job_id.replace("_", "-")
    source = (UNIT_DIR / f"{unit}.service").read_text()
    assert "pwc-cron-update-github-stars.service" not in source


@pytest.mark.parametrize(
    "calendar,policy",
    [
        ("*-*-* *:*:00", SchedulePolicy.fixed(1)),
        ("*-*-* *:00/5:00", SchedulePolicy.fixed(5)),
        ("*-*-* *:17:00", SchedulePolicy.fixed(60, offset_minutes=17)),
        ("*-*-* 01/2:52:00", SchedulePolicy.fixed(120, offset_minutes=112)),
        ("*-*-* 00/3:00:00", SchedulePolicy.fixed(180)),
        ("*-*-* 04:15:00", SchedulePolicy.daily(4, 15)),
        ("Sun *-*-* 02:35:00", SchedulePolicy.weekly(6, 2, 35)),
    ],
)
def test_on_calendar_expressions_parse_into_schedule_policies(calendar, policy):
    assert SchedulePolicy.from_on_calendar(calendar) == policy


@pytest.mark.parametrize(
    "calendar", ["*-*-01 04:00:00", "*-*-* 04:00:30", "*-*-* 00/5:00:00"]
)
def test_unsupported_on_calendar_expressions_are_rejected(calendar):
    with pytest.raises(ValueError):
        SchedulePolicy.from_on_calendar(calendar)


def test_registry_takes_schedules_and_units_from_the_timer_table():
    timer_jobs = {
        invocation[0]
        for spec in cron_schedules.TIMERS
        for invocation in spec.invocations
    }
    for job_id in timer_jobs:
        job = get_cron_job(job_id)
        specs = [
            spec
            for spec in cron_schedules.TIMERS
            if job_id in {invocation[0] for invocation in spec.invocations}
        ]
        calendars = {
            SchedulePolicy.from_on_calendar(calendar)
            for spec in specs
            for calendar in spec.on_calendar
        }
        units = {(f"{spec.unit}.timer", f"{spec.unit}.service") for spec in specs}
        assert set(job.systemd_unit_pairs) == units
        if job_id == "preload_thumbnails":
            assert set(job.schedule_policies) < calendars
        else:
            assert set(job.schedule_policies) == calendars


def _declared(job_id: str, **fields) -> CronJobDefinition:
    return CronJobDefinition(
        id=job_id,
        display_name=job_id,
        category="hourly",
        schedule="hourly",
        script_path=f"hourly/{job_id}.py",
        process_patterns=(job_id,),
        expected_runtime_minutes=5,
        stale_after_minutes=120,
        critical=False,
        healthy_no_work_allowed=True,
        output_evaluator="generic",
        **fields,
    )


def _timer(job: str, *calendars: str):
    return cron_schedules.TimerSpec(job=job, on_calendar=calendars, description=job)


def test_timer_derivation_rejects_drift():
    with pytest.raises(ValueError, match="undeclared"):
        _attach_timer_schedules((), (_timer("orphan", "*-*-* *:05:00"),))
    with pytest.raises(ValueError, match="not timer calendars"):
        _attach_timer_schedules(
            (_declared("demo", schedule_policies=(SchedulePolicy.fixed(30),)),),
            (_timer("demo", "*-*-* *:05:00"),),
        )
    (job,) = _attach_timer_schedules(
        (_declared("demo"),), (_timer("demo", "*-*-* *:05:00", "*-*-* *:35:00"),)
    )
    assert job.schedule_policies == (
        SchedulePolicy.fixed(60, offset_minutes=5),
        SchedulePolicy.fixed(60, offset_minutes=35),
    )
    assert job.systemd_unit_pairs == (("pwc-cron-demo.timer", "pwc-cron-demo.service"),)
