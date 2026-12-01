"""CRON job health evaluation for the admin dashboard."""

from __future__ import annotations

from backend.services.cron.dashboard import build_cron_dashboard
from backend.services.cron.evaluation import evaluate_job_health
from backend.services.cron.evidence import (
    WORK_METRICS_PROVIDERS,
    fetch_autonomous_cron_output,
    fetch_chat_monitor_output,
    fetch_chat_synthetic_output,
    fetch_db_freshness,
    fetch_db_freshness_batch,
    fetch_launcher_history,
    fetch_persistent_execution,
    fetch_submission_review_output,
    fetch_thumbnail_cache_freshness,
    get_lock_state,
    is_process_running,
)
from backend.services.cron.execution import failure_alert_status
from backend.services.cron.output_policies import (
    OUTPUT_POLICIES,
    OutputEvaluationContext,
    OutputPolicy,
)
from backend.services.cron.scheduler_evidence import (
    discover_scheduled_duties,
    fetch_systemd_status,
    schedule_enabled,
)
from backend.services.cron.timestamps import to_iso8601

__all__ = [
    "OUTPUT_POLICIES",
    "WORK_METRICS_PROVIDERS",
    "OutputEvaluationContext",
    "OutputPolicy",
    "build_cron_dashboard",
    "discover_scheduled_duties",
    "evaluate_job_health",
    "failure_alert_status",
    "fetch_autonomous_cron_output",
    "fetch_chat_monitor_output",
    "fetch_chat_synthetic_output",
    "fetch_db_freshness",
    "fetch_db_freshness_batch",
    "fetch_launcher_history",
    "fetch_persistent_execution",
    "fetch_submission_review_output",
    "fetch_systemd_status",
    "fetch_thumbnail_cache_freshness",
    "get_lock_state",
    "is_process_running",
    "schedule_enabled",
    "to_iso8601",
]
