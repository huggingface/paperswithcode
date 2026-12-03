"""Effective contracts captured before removing the registry migration overlays."""

import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from backend.services.cron.registry import (
    CronJobDefinition,
    SchedulePolicy,
    get_cron_job,
    list_cron_jobs,
    validate_cron_jobs,
)


def test_every_effective_scheduler_and_output_contract_is_preserved():
    expected = json.loads(
        (
            Path(__file__).parent / "fixtures" / "cron_effective_contracts.json"
        ).read_text()
    )
    actual = [
        {key: asdict(job)[key] for key in expected[0]} for job in list_cron_jobs()
    ]
    assert json.loads(json.dumps(actual)) == expected


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"scheduler": "unknown"}, "unknown scheduler"),
        ({"schedule_policies": ()}, "require schedule policies"),
        ({"schedule_grace_minutes": -1}, "grace must be nonnegative"),
        ({"output_evaluator": None}, "evaluator must be explicit"),
        ({"output_evaluator": " "}, "evaluator must be explicit"),
        ({"systemd_timer": None}, "require a timer/service pair"),
        ({"systemd_service": None}, "require a timer/service pair"),
        (
            {"systemd_extra_units": (("broken", "test.service"),)},
            "invalid timer/service",
        ),
        ({"schedule_policies": (SchedulePolicy("weekly"),)}, "invalid schedule policy"),
        ({"schedule_policies": (SchedulePolicy.fixed(0),)}, "invalid schedule policy"),
        (
            {"schedule_policies": (SchedulePolicy.daily(24, 0),)},
            "invalid schedule policy",
        ),
        (
            {"schedule_policies": (SchedulePolicy.weekly(7, 0, 0),)},
            "invalid schedule policy",
        ),
    ],
)
def test_incomplete_policies_fail_at_registry_validation(changes, message):
    job = replace(get_cron_job("update_citations"), **changes)
    with pytest.raises(ValueError, match=message):
        validate_cron_jobs((job,))


def test_duplicate_ids_are_rejected():
    job = get_cron_job("update_citations")
    with pytest.raises(ValueError, match="duplicate CRON job ID"):
        validate_cron_jobs((job, job))


def test_manual_schedule_with_generic_evaluator_is_valid():
    manual = get_cron_job("extract_urls")
    assert manual.scheduler == "manual"
    assert manual.output_evaluator == "generic"
    assert not manual.schedule_policies
    validate_cron_jobs((manual,))
    assert manual.evidence_contract.semantic_source == "unavailable"
    with pytest.raises(ValueError, match="unknown scheduler"):
        validate_cron_jobs((replace(manual, scheduler="github_actions"),))
    with pytest.raises(ValueError, match="cannot own systemd units"):
        validate_cron_jobs((replace(manual, systemd_timer="unexpected.timer"),))


EXAMPLE_JOB = {
    "id": "sync_example_board",
    "display_name": "Sync Example",
    "category": "hourly",
    "schedule": "5 * * * *",
    "script_path": "hourly/sync_example_board.py",
    "process_patterns": ("sync_example_board",),
    "expected_runtime_minutes": 5,
    "stale_after_minutes": 150,
    "critical": False,
    "healthy_no_work_allowed": False,
    "output_evaluator": "generic",
}


def test_unset_fields_follow_job_id_conventions():
    job = CronJobDefinition(
        **EXAMPLE_JOB,
        schedule_policies=(SchedulePolicy.fixed(60, offset_minutes=5),),
    )
    assert job.log_name == "sync_example_board"
    assert job.lock_file == (
        "/var/lib/paperswithcode/production/cron-locks/sync_example_board.lock"
    )
    assert job.systemd_unit_pairs == (
        ("pwc-cron-sync-example-board.timer", "pwc-cron-sync-example-board.service"),
    )
    assert replace(job, lock_file=None).lock_file is None
    with pytest.raises(ValueError, match="require a timer/service pair"):
        validate_cron_jobs((replace(job, systemd_timer=None),))

    manual = CronJobDefinition(**EXAMPLE_JOB, scheduler="manual")
    assert manual.systemd_unit_pairs == ()
    validate_cron_jobs((manual,))


def test_freshness_queries_attach_by_job_id():
    assert (
        "research_digests" in get_cron_job("send_research_digests").db_freshness_query
    )
    assert get_cron_job("paper_markdown_backfill").db_freshness_query is None
