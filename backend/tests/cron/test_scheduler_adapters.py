"""Scheduler evidence adapter for systemd units."""

from __future__ import annotations

from unittest.mock import patch


from backend.services.cron.health import fetch_systemd_status
from backend.services.cron.registry import get_cron_job


def _job(job_id: str):
    job = get_cron_job(job_id)
    assert job is not None
    return job


def test_systemd_adapter_reads_only_registry_units():
    responses = [
        type(
            "Result",
            (),
            {
                "returncode": 0,
                "stdout": "UnitFileState=enabled\nActiveState=active\nSubState=waiting\nLastTriggerUSec=Fri 2026-08-14 12:19:00 UTC\nNextElapseUSecRealtime=\nActiveEnterTimestamp=Fri 2026-08-14 08:00:10 UTC\n",
            },
        )(),
        type(
            "Result",
            (),
            {
                "returncode": 0,
                "stdout": "Result=success\nExecMainStatus=0\nActiveState=inactive\nJob=101665\nExecMainStartTimestamp=Fri 2026-08-14 12:19:00 UTC\nExecMainExitTimestamp=Fri 2026-08-14 12:19:05 UTC\n",
            },
        )(),
        type(
            "Result",
            (),
            {"returncode": 0, "stdout": "JobType=start\nState=waiting\n"},
        )(),
    ]
    job = _job("monitor_chat_operational_alerts")
    with (
        patch(
            "backend.services.cron.scheduler_evidence.subprocess.run",
            side_effect=responses,
        ) as run,
        patch(
            "backend.services.cron.scheduler_evidence._system_boot_started_at",
            return_value="2026-08-14T08:00:00Z",
        ),
    ):
        status = fetch_systemd_status(job)
    assert status["available"] is True
    assert status["enabled"] is True
    assert status["service_result"] == "success"
    assert status["service_start_queued"] is True
    assert status["boot_started_at"] == "2026-08-14T08:00:00Z"
    assert status["timer_activated_at"] == "Fri 2026-08-14 08:00:10 UTC"
    assert [call.args[0][2] for call in run.call_args_list] == [
        job.systemd_timer,
        job.systemd_service,
        "101665",
    ]


def test_systemd_adapter_does_not_treat_a_stop_job_as_a_queued_start():
    responses = [
        type(
            "Result",
            (),
            {
                "returncode": 0,
                "stdout": "UnitFileState=enabled\nActiveState=active\nSubState=waiting\n",
            },
        )(),
        type(
            "Result",
            (),
            {
                "returncode": 0,
                "stdout": "Result=success\nExecMainStatus=0\nActiveState=inactive\nJob=42\n",
            },
        )(),
        type(
            "Result",
            (),
            {"returncode": 0, "stdout": "JobType=stop\nState=waiting\n"},
        )(),
    ]
    job = _job("monitor_chat_operational_alerts")
    with (
        patch(
            "backend.services.cron.scheduler_evidence.subprocess.run",
            side_effect=responses,
        ),
        patch(
            "backend.services.cron.scheduler_evidence._system_boot_started_at",
            return_value="2026-08-14T08:00:00Z",
        ),
    ):
        status = fetch_systemd_status(job)

    assert status["service_start_queued"] is False


def test_multi_unit_adapter_preserves_the_oldest_queued_lane_trigger():
    job = _job("preload_thumbnails")
    common = {
        "available": True,
        "enabled": True,
        "timer_active": True,
        "service_active": False,
        "service_result": "success",
        "exec_main_status": 0,
        "next_trigger_at": None,
        "boot_started_at": "2026-08-14T08:00:00Z",
    }
    statuses = [
        {
            **common,
            "timer": job.systemd_unit_pairs[0][0],
            "service": job.systemd_unit_pairs[0][1],
            "service_start_queued": True,
            "last_trigger_at": "2026-08-14T08:30:00Z",
            "last_started_at": "2026-08-14T07:30:00Z",
            "last_completed_at": "2026-08-14T07:31:00Z",
        },
        *[
            {
                **common,
                "timer": timer,
                "service": service,
                "service_start_queued": False,
                "last_trigger_at": "2026-08-14T12:00:00Z",
                "last_started_at": "2026-08-14T12:00:00Z",
                "last_completed_at": "2026-08-14T12:01:00Z",
            }
            for timer, service in job.systemd_unit_pairs[1:]
        ],
    ]

    with patch(
        "backend.services.cron.scheduler_evidence._read_systemd_pair",
        side_effect=statuses,
    ):
        status = fetch_systemd_status(job)

    assert status["service_start_queued"] is True
    assert status["queued_since_at"] == "2026-08-14T08:30:00Z"


def test_multi_unit_adapter_dates_activity_from_the_oldest_active_lane():
    job = _job("preload_thumbnails")
    common = {
        "available": True,
        "enabled": True,
        "timer_active": True,
        "service_result": "success",
        "exec_main_status": 0,
        "service_start_queued": False,
        "next_trigger_at": None,
        "last_trigger_at": None,
        "boot_started_at": "2026-08-14T08:00:00Z",
    }
    starts = ["2026-08-14T09:00:00Z", "2026-08-14T07:00:00Z", "2026-08-14T11:00:00Z"]
    statuses = [
        {
            **common,
            "timer": timer,
            "service": service,
            "service_active": index < 2,
            "last_started_at": starts[index] if index < 3 else "2026-08-14T06:00:00Z",
            "last_completed_at": "2026-08-14T06:01:00Z",
        }
        for index, (timer, service) in enumerate(job.systemd_unit_pairs)
    ]

    with patch(
        "backend.services.cron.scheduler_evidence._read_systemd_pair",
        side_effect=statuses,
    ):
        status = fetch_systemd_status(job)

    assert status["last_started_at"] == "2026-08-14T11:00:00Z"
    assert status["active_started_at"] == "2026-08-14T07:00:00Z"


def test_systemd_adapter_attaches_persistent_execution_when_boot_lost_timestamps():
    job = _job("mirror_thumbnails_to_disk")
    pair = {
        "available": True,
        "timer": job.systemd_timer,
        "service": job.systemd_service,
        "enabled": True,
        "timer_active": True,
        "service_active": False,
        "last_started_at": None,
        "last_completed_at": None,
        "next_trigger_at": None,
    }
    persistent = {
        "status": "success",
        "started_at": "2026-08-14T05:00:00Z",
        "completed_at": "2026-08-14T05:04:00Z",
        "release_sha": "a" * 40,
        "source": "launcher_and_file_log",
    }
    with (
        patch(
            "backend.services.cron.scheduler_evidence._read_systemd_pair",
            return_value=pair,
        ),
        patch(
            "backend.services.cron.scheduler_evidence.fetch_persistent_execution",
            return_value=persistent,
        ) as fetch_persistent,
    ):
        status = fetch_systemd_status(job, {"status": "success"})

    assert status["persistent_execution"] == persistent
    fetch_persistent.assert_called_once_with(job, {"status": "success"})
