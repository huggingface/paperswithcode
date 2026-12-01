"""CRON job declarations: schedule policies, evidence contracts and validation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional, Sequence, Tuple

DEFAULT_LOCK_FILE = "/var/lib/paperswithcode/production/cron-locks/{id}.lock"
DEFAULT_SYSTEMD_TIMER = "pwc-cron-{unit}.timer"
DEFAULT_SYSTEMD_SERVICE = "pwc-cron-{unit}.service"
SYSTEMD_UNIT_DEFAULTS = (DEFAULT_SYSTEMD_TIMER, DEFAULT_SYSTEMD_SERVICE)
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class SchedulePolicy:
    """A deterministic UTC schedule contract, independent of display text."""

    kind: Literal["fixed_interval", "daily", "weekly"]
    interval_minutes: Optional[int] = None
    minute_of_day: Optional[int] = None
    weekday: Optional[int] = None

    @classmethod
    def fixed(cls, minutes: int, *, offset_minutes: int = 0) -> "SchedulePolicy":
        return cls(
            "fixed_interval",
            interval_minutes=minutes,
            minute_of_day=offset_minutes,
        )

    @classmethod
    def daily(cls, hour: int, minute: int) -> "SchedulePolicy":
        return cls("daily", minute_of_day=hour * 60 + minute)

    @classmethod
    def weekly(cls, weekday: int, hour: int, minute: int) -> "SchedulePolicy":
        return cls("weekly", minute_of_day=hour * 60 + minute, weekday=weekday)

    @classmethod
    def from_on_calendar(cls, calendar: str) -> "SchedulePolicy":
        """Parse the restricted systemd OnCalendar grammar of deploy/cron_schedules.py."""

        parts = calendar.split()
        weekday = None
        if len(parts) == 3:
            weekday = WEEKDAYS.index(parts.pop(0))
        if len(parts) != 2 or parts[0] != "*-*-*":
            raise ValueError(f"unsupported OnCalendar expression {calendar!r}")
        hour, minute, second = parts[1].split(":")
        if second != "00":
            raise ValueError(f"unsupported OnCalendar expression {calendar!r}")
        if weekday is not None:
            return cls.weekly(weekday, int(hour), int(minute))
        if hour == "*" and minute == "*":
            return cls.fixed(1)
        if hour == "*" and "/" in minute:
            start, step = minute.split("/")
            return cls.fixed(int(step), offset_minutes=int(start))
        if hour == "*":
            return cls.fixed(60, offset_minutes=int(minute))
        if "/" in hour:
            start, step = hour.split("/")
            if 24 % int(step):
                raise ValueError(f"unsupported OnCalendar expression {calendar!r}")
            return cls.fixed(
                int(step) * 60, offset_minutes=int(start) * 60 + int(minute)
            )
        return cls.daily(int(hour), int(minute))

    def slots(self, now: datetime) -> tuple[datetime, datetime]:
        now = now.astimezone(timezone.utc)
        if self.kind == "fixed_interval":
            interval = timedelta(minutes=int(self.interval_minutes or 1))
            epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
            anchor = epoch + timedelta(minutes=int(self.minute_of_day or 0))
            periods = (now - anchor) // interval
            previous = anchor + periods * interval
            return previous, previous + interval

        minute_of_day = int(self.minute_of_day or 0)
        candidate = now.replace(
            hour=minute_of_day // 60,
            minute=minute_of_day % 60,
            second=0,
            microsecond=0,
        )
        if self.kind == "daily":
            previous = candidate if candidate <= now else candidate - timedelta(days=1)
            return previous, previous + timedelta(days=1)

        days_since = (now.weekday() - int(self.weekday or 0)) % 7
        candidate -= timedelta(days=days_since)
        previous = candidate if candidate <= now else candidate - timedelta(days=7)
        return previous, previous + timedelta(days=7)


@dataclass(frozen=True)
class CronEvidenceContract:
    """Deterministic evidence expected for one declared scheduled job."""

    scheduler: Literal["systemd", "manual"]
    schedule_policies: Tuple[SchedulePolicy, ...]
    accepted_exit_states: Tuple[str, ...]
    accepted_log_states: Tuple[str, ...]
    log_source: Literal["file", "journal", "health_record"]
    lock_expected: bool
    lock_max_age_minutes: int
    durable_data_required: bool
    throughput_policy: Literal["work_required", "no_work_allowed"]
    throughput_source: Literal["work_metrics", "durable_data", "health_record"]
    semantic_source: Literal["output_evaluator", "health_record", "unavailable"]
    semantic_evaluator: str


@dataclass(frozen=True)
class CronJobDefinition:
    id: str
    display_name: str
    category: str
    schedule: str
    script_path: str
    process_patterns: Tuple[str, ...]
    expected_runtime_minutes: int
    stale_after_minutes: int
    critical: bool
    healthy_no_work_allowed: bool
    output_evaluator: str
    log_name: str = "{id}"
    log_directory: Optional[str] = None
    lock_file: Optional[str] = DEFAULT_LOCK_FILE
    db_freshness_query: Optional[str] = None
    db_freshness_reports_writes: bool = True
    dashboard_group: str = "operations"
    scheduler: Literal["systemd", "manual"] = "systemd"
    schedule_policies: Tuple[SchedulePolicy, ...] = ()
    schedule_grace_minutes: int = 20
    systemd_timer: Optional[str] = DEFAULT_SYSTEMD_TIMER
    systemd_service: Optional[str] = DEFAULT_SYSTEMD_SERVICE
    systemd_extra_units: Tuple[Tuple[str, str], ...] = ()
    work_metrics_provider: Optional[
        Literal[
            "paper_markdown_monitor",
            "chat_monitor",
            "chat_synthetic",
            "submission_review",
            "autonomous_cron",
            "enrichment_snapshot",
        ]
    ] = None
    db_metrics_provider: Optional[Literal["thumbnail_cache"]] = None
    dependency_job_id: Optional[str] = None
    enablement_settings: Tuple[str, ...] = ()
    lock_skip_misses_work: bool = False
    failure_alert_after: Optional[int] = None
    health_record: bool = False
    enablement_operator: Optional[str] = None
    schedule_state_file: Optional[str] = None
    duty_name: Optional[str] = None

    def __post_init__(self) -> None:
        names = {"id": self.id, "unit": self.id.replace("_", "-")}
        for field_name in ("log_name", "lock_file", "systemd_timer", "systemd_service"):
            value = getattr(self, field_name)
            if self.scheduler != "systemd" and value in SYSTEMD_UNIT_DEFAULTS:
                value = None
            object.__setattr__(
                self, field_name, None if value is None else value.format(**names)
            )

    @property
    def systemd_unit_pairs(self) -> Tuple[Tuple[str, str], ...]:
        """All (timer, service) pairs owning this duty's execution evidence."""

        pairs: Tuple[Tuple[str, str], ...] = ()
        if self.systemd_timer and self.systemd_service:
            pairs = ((self.systemd_timer, self.systemd_service),)
        return pairs + self.systemd_extra_units

    def schedule_slots(self, now: datetime) -> Optional[Tuple[datetime, datetime]]:
        """Return the latest due slot and the next slot across every policy."""

        if not self.schedule_policies:
            return None
        pairs = [policy.slots(now) for policy in self.schedule_policies]
        return max(pair[0] for pair in pairs), min(pair[1] for pair in pairs)

    @property
    def evidence_contract(self) -> CronEvidenceContract:
        """Return the seven-plane contract used by deterministic probes."""

        evaluator = self.output_evaluator or "generic"
        health_record = self.health_record
        return CronEvidenceContract(
            scheduler=self.scheduler,
            schedule_policies=self.schedule_policies,
            accepted_exit_states=("success", "success_no_work"),
            accepted_log_states=("success", "success_no_work", "running"),
            log_source=(
                "health_record"
                if health_record
                else "journal"
                if self.scheduler == "systemd"
                else "file"
            ),
            lock_expected=self.lock_file is not None,
            lock_max_age_minutes=self.expected_runtime_minutes,
            durable_data_required=self.db_freshness_query is not None,
            throughput_policy=(
                "no_work_allowed" if self.healthy_no_work_allowed else "work_required"
            ),
            throughput_source=(
                "health_record"
                if health_record
                else "durable_data"
                if self.db_freshness_query
                else "work_metrics"
            ),
            semantic_source=(
                "health_record"
                if health_record
                else "output_evaluator"
                if evaluator != "generic"
                else "unavailable"
            ),
            semantic_evaluator=evaluator,
        )


def validate_cron_jobs(jobs: Sequence[CronJobDefinition]) -> None:
    """Reject incomplete declarations before dashboard or probe consumers use them."""
    seen: set[str] = set()
    for job in jobs:
        if not job.id or job.id in seen:
            raise ValueError(f"Invalid or duplicate CRON job ID: {job.id!r}")
        seen.add(job.id)
        if job.scheduler not in {"systemd", "manual"}:
            raise ValueError(f"{job.id}: unknown scheduler {job.scheduler!r}")
        if not job.output_evaluator or not job.output_evaluator.strip():
            raise ValueError(f"{job.id}: output evaluator must be explicit")
        if job.schedule_grace_minutes < 0:
            raise ValueError(f"{job.id}: schedule grace must be nonnegative")
        if job.scheduler != "manual" and not job.schedule_policies:
            raise ValueError(f"{job.id}: scheduled jobs require schedule policies")
        if job.scheduler == "systemd":
            if not job.systemd_timer or not job.systemd_service:
                raise ValueError(f"{job.id}: systemd jobs require a timer/service pair")
        elif job.systemd_timer or job.systemd_service or job.systemd_extra_units:
            raise ValueError(f"{job.id}: non-systemd jobs cannot own systemd units")
        for timer, service in job.systemd_unit_pairs:
            if not timer.endswith(".timer") or not service.endswith(".service"):
                raise ValueError(f"{job.id}: invalid timer/service pair")
        for policy in job.schedule_policies:
            if policy.kind == "fixed_interval":
                valid = (
                    policy.interval_minutes is not None
                    and policy.interval_minutes > 0
                    and policy.minute_of_day is not None
                    and 0 <= policy.minute_of_day < policy.interval_minutes
                    and policy.weekday is None
                )
            else:
                valid = (
                    policy.kind in {"daily", "weekly"}
                    and policy.interval_minutes is None
                    and policy.minute_of_day is not None
                    and 0 <= policy.minute_of_day < 24 * 60
                    and (
                        policy.weekday is None
                        if policy.kind == "daily"
                        else policy.weekday is not None and 0 <= policy.weekday < 7
                    )
                )
            if not valid:
                raise ValueError(f"{job.id}: invalid schedule policy {policy!r}")
