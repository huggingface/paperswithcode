"""Registry-selected output contracts that judge each job's durable results."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Literal, TypedDict

from backend.services.cron.timestamps import minutes_since

HealthStatus = Literal["healthy", "running", "unknown", "degraded", "broken", "stuck"]


class HealthResult(TypedDict):
    status: HealthStatus
    reason: str


class OutputHealthResult(HealthResult):
    last_verified_at: str | None


_OUTPUT_RANK = {
    "healthy": 0,
    "running": 0,
    "unknown": 1,
    "degraded": 2,
    "broken": 3,
    "stuck": 4,
}


def _worse_output(current: str, candidate: str) -> str:
    return candidate if _OUTPUT_RANK[candidate] > _OUTPUT_RANK[current] else current


@dataclass(frozen=True)
class OutputEvaluationContext:
    """Typed evidence available to one registry-selected output policy."""

    work: Dict[str, Any]
    db: Dict[str, Any]
    systemd: Dict[str, Any]
    now: datetime
    running: bool
    recent_log_success: bool
    db_reason: str | None
    dependency_status: str | None


def _tabarena_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    stale = context.db.get("stale_evaluations")
    if stale is None:
        return _worse_output(status, "unknown"), reasons + [
            "TabArena owned-row freshness evidence is unavailable"
        ]
    if stale:
        return _worse_output(status, "degraded"), reasons + [
            f"{stale} managed TabArena evaluations are stale; "
            "check unresolved paper identities"
        ]
    return status, reasons


def _conference_deadlines_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    overdue = context.db.get("top_tier_overdue")
    if overdue is None:
        return _worse_output(status, "unknown"), reasons + [
            "conference deadline freshness evidence is unavailable"
        ]
    without = context.db.get("top_tier_without_upcoming")
    total = context.db.get("top_tier_series")
    note = (
        f"{without} of {total} top-tier conferences have no upcoming deadline; "
        f"{overdue} are overdue by last cycle's calendar"
    )
    failed = context.db.get("failed_since_applied") or 0
    if failed:
        status = _worse_output(status, "degraded")
        reasons = reasons + [
            f"{failed} sweep(s) failed since the last applied sweep; "
            "check the failed sweep's HF job logs"
        ]
    if overdue >= 3:
        return _worse_output(status, "degraded"), reasons + [
            note + "; check the latest sweep's results and add editions by hand"
        ]
    return status, reasons + [note]


def _paper_markdown_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    remaining = int(work.get("missing_after_upstream", 0) or 0)
    blocker = work.get("blocker_classification")
    budget_blocked = blocker in {"budget", "reliability_and_budget"}
    reliability_blocked = blocker in {"reliability", "reliability_and_budget"}
    if work.get("paid_authorization_required") and remaining:
        status = _worse_output(status, "degraded")
        reasons.append(
            "measured OCR profile awaits explicit paid execution authorization"
        )
    if (work.get("budget_exhausted") or budget_blocked) and remaining:
        status = _worse_output(status, "degraded")
        next_admission = work.get("next_admission_at")
        suffix = f"; next admission {next_admission}" if next_admission else ""
        reasons.append(
            (
                "OCR budget is exhausted and is the only blocker with "
                f"{remaining} papers still missing{suffix}"
            )
            if not reliability_blocked
            else (
                "OCR budget is exhausted alongside a reliability blocker with "
                f"{remaining} papers still missing{suffix}"
            )
        )
    semantic_invalid = int(work.get("semantic_invalid_existing", 0) or 0)
    if semantic_invalid:
        status = _worse_output(status, "broken")
        reasons.append(
            f"{semantic_invalid} semantic-invalid existing Markdown object(s) "
            "are excluded from usable coverage"
        )
    semantic_failures = int(work.get("semantic_validation_failures", 0) or 0)
    if semantic_failures:
        status = _worse_output(status, "broken")
        reasons.append(
            f"{semantic_failures} Markdown semantic validation failure(s) were recorded"
        )
    semantic_unavailable = int(work.get("semantic_evidence_unavailable", 0) or 0)
    if semantic_unavailable:
        status = _worse_output(status, "unknown")
        reasons.append(
            f"semantic evidence is unavailable for {semantic_unavailable} "
            "recent Markdown object(s)"
        )
    if work.get("remote_monitor_available") is False and status == "healthy":
        status = "unknown"
        reasons.append("remote OCR shard evidence is unavailable")
    terminal = int(work.get("terminal_shard_failures", 0) or 0)
    unresolved_mounts = int(work.get("unresolved_mount_failures", 0) or 0)
    if unresolved_mounts:
        status = _worse_output(status, "broken")
        reasons.append(
            f"{unresolved_mounts} logical OCR shard(s) have an unresolved "
            "volume mount failure"
        )
    if terminal and not unresolved_mounts:
        status = _worse_output(status, "broken")
        reasons.append(
            f"{terminal} remote OCR shard(s) had no usable output or a worker failure"
        )
    interrupted = int(work.get("interrupted_shards", 0) or 0)
    if interrupted:
        status = _worse_output(status, "degraded")
        reasons.append(
            f"{interrupted} remote OCR shard(s) made partial progress before interruption"
        )
    checkpoint_age = work.get("oldest_active_checkpoint_age_minutes")
    if checkpoint_age is not None and float(checkpoint_age) > 30:
        status = _worse_output(status, "broken")
        reasons.append("remote OCR progress checkpoint is stale")
    return status, reasons


def _paper_embeddings_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work, db = context.work, context.db
    missing = int(db.get("missing_embeddings", 0) or 0)
    hash_mismatches = int(db.get("content_hash_mismatches", 0) or 0)
    candidates = work.get("candidates")
    embedded = int(work.get("embeddings_updated", work.get("embedded", 0)) or 0)
    if missing and candidates == 0:
        status = _worse_output(status, "broken")
        reasons.append(
            f"{missing} eligible embeddings are missing despite a no-work run"
        )
    elif missing and candidates is not None and embedded == 0:
        status = _worse_output(status, "degraded")
        reasons.append(f"no embeddings were written while {missing} remain eligible")
    if hash_mismatches and candidates == 0:
        status = _worse_output(status, "broken")
        reasons.append(
            f"{hash_mismatches} active-generation content hashes are stale "
            "despite a no-work run"
        )
    elif hash_mismatches and candidates is not None and embedded == 0:
        status = _worse_output(status, "degraded")
        reasons.append(
            f"no embeddings were written while {hash_mismatches} content hashes are stale"
        )
    return status, reasons


def _hf_import_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    if work.get("upstream_fetch_succeeded") is False:
        return "broken", reasons + ["Hugging Face daily-paper feed fetch failed"]
    if work.get("upstream_fetch_succeeded") is True:
        failed = int(work.get("failed", 0) or 0)
        if failed:
            status = _worse_output(status, "broken")
            reasons.append(f"{failed} imported paper(s) failed")
        elif status == "unknown":
            status = "healthy"
            reasons.append("upstream feed was fetched and the import summary completed")
    return status, reasons


def _github_stars_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    if not context.running:
        for queue in ("fresh", "weekly"):
            selected = int(work.get(f"{queue}_selected_groups", 0) or 0)
            successes = int(work.get(f"{queue}_successes", 0) or 0)
            failures = int(work.get(f"{queue}_failures", 0) or 0)
            credential_failures = int(work.get(f"{queue}_credential_failures", 0) or 0)
            credential = work.get(f"{queue}_credential", f"{queue} GitHub credential")
            if selected and not successes and failures:
                status = _worse_output(status, "broken")
                if credential_failures:
                    reasons.append(
                        f"{credential} was rejected by GitHub; "
                        f"the {queue} queue had no successful fetches"
                    )
                else:
                    reasons.append(
                        f"{queue} GitHub queue had no successful fetches "
                        f"({failures} failures)"
                    )
            elif credential_failures:
                status = _worse_output(status, "degraded")
                reasons.append(
                    f"{credential} had {credential_failures} rejected request(s)"
                )

    for queue in ("fresh", "weekly"):
        stops = int(work.get(f"{queue}_rate_limit_stops", 0) or 0)
        selected = int(work.get(f"{queue}_selected_groups", 0) or 0)
        successes = int(work.get(f"{queue}_successes", 0) or 0)
        if stops:
            candidate = "broken" if selected and not successes else "degraded"
            status = _worse_output(status, candidate)
            reasons.append(f"{queue} queue exhausted its GitHub rate-limit reserve")
    return status, reasons


def _hot_github_trending_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work, db = context.work, context.db
    oldest_wait = int(db.get("oldest_eligible_wait_minutes", 0) or 0)
    stale_scores = int(db.get("stale_paper_scores", 0) or 0)
    one_snapshot = int(db.get("one_snapshot_over_30m", 0) or 0)
    reserve_stops = int(work.get("rate_limit_stops", 0) or 0)
    remaining = work.get("rate_limit_remaining")
    reserve = work.get("rate_limit_reserve")
    credential_failures = int(work.get("credential_failures", 0) or 0)
    credential = work.get("credential", "GitHub credential")

    if db.get("hot_repository_count") == 0 and context.recent_log_success:
        status = "healthy"
        if context.db_reason:
            reasons = [reason for reason in reasons if reason != context.db_reason]

    if oldest_wait > (45 if context.running else 30):
        status = _worse_output(status, "broken")
        reasons.append(f"oldest eligible hot repository has waited {oldest_wait}m")
    if stale_scores:
        status = _worse_output(status, "broken")
        reasons.append(f"{stale_scores} hot paper scores are missing or stale")
    if credential_failures:
        status = _worse_output(status, "broken")
        reasons.append(
            f"{credential} was rejected by GitHub "
            f"({credential_failures} failed requests)"
        )
    if one_snapshot and status == "healthy":
        status = "degraded"
        reasons.append(f"{one_snapshot} hot repositories have one snapshot after 30m")
    if reserve_stops:
        if status == "healthy":
            status = "degraded"
        reasons.append(f"rate-limit reserve stopped {reserve_stops} run(s)")
    if remaining is not None and reserve is not None and int(remaining) < int(reserve):
        if reserve_stops:
            status = _worse_output(status, "degraded")
            reasons.append(
                f"shared GitHub budget below reserve ({remaining} remaining < {reserve})"
            )
        else:
            status = _worse_output(status, "broken")
            reasons.append(
                f"rate-limit reserve violated ({remaining} remaining < {reserve})"
            )
    return status, reasons


def _counter_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work, db = context.work, context.db
    scanned = work.get(
        "papers_scanned",
        work.get(
            "papers_processed",
            work.get("repositories_processed", work.get("eligible_population")),
        ),
    )
    if scanned is None and db.get("papers_scanned") is None and status == "healthy":
        status = "unknown"
        reasons.append("job-owned scanned/fetched counters are unavailable")
    return status, reasons


def _provider_counter_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    status, reasons = _counter_contract(status, reasons, context)
    throttled = int(work.get("rate_limit_hits", 0) or 0)
    api_calls = int(work.get("api_calls", 0) or 0)
    failures = int(
        work.get("api_errors", 0)
        or work.get("papers_failed", 0)
        or work.get("artifacts_failed", 0)
        or 0
    )
    if throttled and (not api_calls or throttled / api_calls >= 0.05):
        status = _worse_output(status, "degraded")
        reasons.append(f"upstream provider rate-limited {throttled} request(s)")
    if failures:
        status = _worse_output(status, "degraded")
        reasons.append(f"{failures} upstream item(s) failed")
    return status, reasons


def _trending_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    db = context.db
    status, reasons = _counter_contract(status, reasons, context)
    eligible = int(db.get("eligible_population", 0) or 0)
    positive = int(
        db.get("fresh_positive_scores", db.get("fresh_github_component_scores", 0)) or 0
    )
    if eligible and not positive:
        status = _worse_output(status, "broken")
        reasons.append("eligible population produced no positive trending components")
    elif "eligible_population" in db and eligible == 0:
        status = "healthy"
        reasons.append("eligible population is empty; successful no-work is valid")
    elif status == "unknown" and positive and int(db.get("recent_writes", 0) or 0) > 0:
        status = "healthy"
        reasons.append("database confirms fresh positive trending output")
    dependency_status = context.dependency_status
    if dependency_status and dependency_status not in {"healthy", "running"}:
        status = _worse_output(status, "degraded")
        reasons.append(f"dependency calculate_trending_scores is {dependency_status}")
    return status, reasons


def _organization_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    db = context.db
    status, reasons = _counter_contract(status, reasons, context)
    missing = int(db.get("missing_today_snapshots", 0) or 0)
    if missing:
        status = _worse_output(status, "degraded")
        reasons.append(f"{missing} managed organization(s) missed today's snapshot")
    return status, reasons


def _thumbnail_preload_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    failures = int(work.get("failed_downloads", 0) or 0)
    if failures:
        status = _worse_output(status, "degraded")
        reasons.append(f"{failures} thumbnail download(s) failed")
    return status, reasons


def _backfill_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work, db = context.work, context.db
    completed_age = minutes_since(
        context.systemd.get("last_completed_at"), now=context.now
    )
    if (
        status == "degraded"
        and reasons == [context.db_reason]
        and not db.get("freshness_error")
        and int(db.get("total_partitions", 0) or 0) > 0
        and db.get("incomplete_partitions") == 0
        and db.get("unaccounted_partitions") == 0
        and db.get("retryable_failures") == 0
        and context.systemd.get("service_result") == "success"
        and context.systemd.get("exec_main_status") == 0
        and completed_age is not None
        and 0 <= completed_age <= 120
    ):
        status = "healthy"
        reasons = [
            "latest successful reconciliation found all recorded reference "
            "partitions complete and all papers processed or unresolvable"
        ]
    stale_running = int(db.get("stale_running", 0) or 0)
    if stale_running:
        status = _worse_output(status, "broken")
        reasons.append(f"{stale_running} stale database run row(s) block progress")
        blocking_age = int(db.get("blocking_run_age_minutes", 0) or 0)
        cursor = db.get("resume_cursor")
        if blocking_age:
            reasons.append(f"blocking run age is {blocking_age}m")
        if cursor is not None:
            reasons.append(f"resume cursor is {cursor}")
    elif int(db.get("running_runs", 0) or 0):
        checkpoint_age = int(db.get("checkpoint_age_minutes", 0) or 0)
        cursor = db.get("resume_cursor")
        reasons.append(
            f"fresh resumable checkpoint is {checkpoint_age}m old"
            + (f" at cursor {cursor}" if cursor is not None else "")
        )
    failed_runs = int(db.get("failed_runs", 0) or 0)
    if failed_runs:
        status = _worse_output(status, "degraded")
        reasons.append(f"{failed_runs} backfill run partition(s) are failed")
    provider_429 = int(db.get("provider_429_rows", 0) or 0)
    retryable = int(db.get("retryable_failures", 0) or 0)
    if provider_429:
        status = _worse_output(status, "degraded")
        reasons.append(
            f"provider rate limiting affects {provider_429} partition(s); "
            f"{retryable} retryable item(s) remain"
        )
    throttled = int(
        work.get("provider_rate_limit_hits", work.get("rate_limit_hits", 0)) or 0
    )
    if throttled:
        status = _worse_output(status, "degraded")
        reasons.append(f"provider throttled {throttled} request(s)")
    return status, reasons


def _daily_curation_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    db = context.db
    pause_condition = db.get("pause_condition")
    if pause_condition:
        status = _worse_output(status, "broken")
        reasons.append(f"scheduled dispatch is paused: {pause_condition}")

    for metric, label in (
        ("failed_workflows", "failed workflow"),
        ("partial_workflows", "partial workflow"),
    ):
        count = int(db.get(metric, 0) or 0)
        if count:
            status = _worse_output(status, "broken")
            reasons.append(f"{count} recent {label}(s) require attention")

    for metric, label in (
        ("oldest_queued_age_minutes", "queued curation job"),
        ("oldest_running_age_minutes", "running curation job"),
    ):
        age = db.get(metric)
        if age is None:
            continue
        age_minutes = float(age)
        if age_minutes > 300:
            status = _worse_output(status, "broken")
            reasons.append(f"oldest {label} is {int(age_minutes)}m old")
        elif age_minutes > 180:
            status = _worse_output(status, "degraded")
            reasons.append(f"oldest {label} is {int(age_minutes)}m old")
    return status, reasons


def _trending_curation_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    status, reasons = _daily_curation_contract(status, reasons, context)
    failed = int(context.db.get("failed", 0) or 0)
    if failed:
        status = _worse_output(status, "broken")
        reasons.append(f"{failed} model resolution candidate(s) failed")
    return status, reasons


def _research_topics_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    """Topic feeds go stale when Jev keeps failing; no fallback hides it."""
    db = context.db
    age = db.get("oldest_unjudged_age_minutes")
    if age is not None and float(age) > 360:
        status = _worse_output(status, "broken")
        reasons.append(
            f"a paper has waited {int(float(age))}m for a verdict on a followed topic"
        )
    pending = db.get("oldest_pending_backfill_minutes")
    if pending is not None and float(pending) > 60:
        status = _worse_output(status, "degraded")
        reasons.append(
            f"a new topic has waited {int(float(pending))}m for its backfill"
        )
    failed = int(db.get("failed_backfills", 0) or 0)
    if failed:
        status = _worse_output(status, "degraded")
        reasons.append(f"{failed} followed topic backfill(s) gave up after retries")
    return status, reasons


def _curation_thumbnail_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    db = context.db
    queue_is_empty = not any(
        int(db.get(key, 0) or 0) for key in ("queued", "processing", "stale_processing")
    )
    if context.systemd.get("service_result") == "success" and queue_is_empty:
        status = "healthy"
        reasons = ["latest queue poll completed and no thumbnail work is pending"]
    stale = int(db.get("stale_processing", 0) or 0)
    failed = int(db.get("failed", 0) or 0)
    if stale:
        status = _worse_output(status, "broken")
        reasons.append(f"{stale} curation thumbnail request(s) are stuck processing")
    if failed:
        status = _worse_output(status, "degraded")
        reasons.append(f"{failed} curation thumbnail request(s) failed in 24h")
    return status, reasons


def _chat_alert_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    if not work.get("monitor_record_available"):
        return "unknown", reasons + [
            "content-free monitor output record is unavailable"
        ]
    age = minutes_since(work.get("monitor_completed_at"), now=context.now)
    if age is None or age > 5:
        return "broken", reasons + ["latest operational poll output is stale"]
    pending = int(work.get("undelivered_alert_events", 0) or 0)
    monitor_status = work.get("monitor_status")
    if pending or monitor_status == "degraded":
        return "broken", reasons + [
            f"{pending} operational alert event(s) remain undelivered"
        ]
    if monitor_status == "dormant":
        return "healthy", ["monitor is dormant because production chat is disabled"]
    if monitor_status == "paused":
        reason = work.get("monitor_reason_code")
        return "healthy", [
            f"paid synthetic probe is paused by autonomous control ({reason})"
        ]
    if monitor_status == "healthy":
        return "healthy", [
            "latest content-free operational poll completed successfully"
        ]
    return "unknown", reasons + ["operational monitor output state is unknown"]


def _submission_review_contract(
    _status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    if not work.get("review_record_available"):
        return "unknown", reasons + [
            "content-free submission review output record is unavailable"
        ]
    age = minutes_since(work.get("review_completed_at"), now=context.now)
    if age is None:
        return "unknown", reasons + ["submission review completion time is unavailable"]
    if age > 135:
        return "broken", reasons + ["latest submission review output is stale"]
    if work.get("review_status") == "failed":
        return "broken", reasons + ["latest submission review pass failed"]
    if work.get("review_status") == "healthy":
        claimed = int(work.get("submissions_claimed", 0) or 0)
        return "healthy", [
            f"latest content-free submission review completed; claimed={claimed}"
        ]
    return "unknown", reasons + ["submission review output state is unknown"]


def _autonomous_cron_contract(
    _status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    work = context.work
    if not work.get("operator_record_available"):
        return "unknown", reasons + ["content-free operator record is unavailable"]
    age = minutes_since(work.get("operator_completed_at"), now=context.now)
    if age is None:
        return "unknown", reasons + ["operator completion time is unavailable"]
    if age > 390:
        return "broken", reasons + ["latest autonomous CRON pass is stale"]
    if work.get("operator_status") == "healthy":
        return "healthy", ["latest bounded autonomous CRON pass completed"]
    return "broken", reasons + [
        f"autonomous CRON pass reported {work.get('operator_reason_code') or 'failure'}"
    ]


def _suggested_questions_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    db = context.db
    if "visible_missing" not in db:
        return status, reasons
    missing = int(db.get("visible_missing") or 0)
    if not missing:
        reasons = [reason for reason in reasons if reason != context.db_reason]
        if status in {"degraded", "broken", "unknown"} and not reasons:
            status = "healthy"
        reasons.append("every home-feed paper has stored suggested questions")
    elif missing > 5:
        status = _worse_output(status, "degraded")
        reasons.append(
            f"{missing} of {db.get('visible_papers')} home-feed papers lack "
            "suggested questions"
        )
    return status, reasons


def _research_digests_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    """Weekly digests: the current window exists and nothing is stuck."""
    db = context.db
    if "current_window_digests" not in db:
        return status, reasons
    current = int(db.get("current_window_digests") or 0)
    previous = int(db.get("previous_window_digests") or 0)
    age = int(db.get("current_window_age_minutes") or 0)
    uncertain = int(db.get("uncertain_digests") or 0)
    overdue = int(db.get("overdue_pending_digests") or 0)
    problems: List[str] = []
    if not current and previous and age > 120:
        problems.append(
            f"no digests for this week's window although last week had {previous}"
        )
    if uncertain:
        problems.append(
            f"{uncertain} digest(s) uncertain; reconcile with the provider "
            "before any resend"
        )
    if overdue:
        problems.append(f"{overdue} digest(s) still pending after the retry window")
    if problems:
        return _worse_output(status, "degraded"), reasons + problems
    reasons = [reason for reason in reasons if reason != context.db_reason]
    reasons = [
        reason
        for reason in reasons
        if reason != "insufficient log and database evidence"
    ]
    if status in {"degraded", "unknown"} and not reasons:
        status = "healthy"
    reasons.append(
        f"this week's window has {current} digest(s), "
        f"{int(db.get('current_window_sent') or 0)} sent"
    )
    return status, reasons


def _enrichment_snapshot_contract(status, reasons, context):
    if status in {"broken", "stuck", "running"}:
        return status, reasons
    if not context.work.get("snapshot_valid"):
        return "unknown", ["enrichment snapshot is missing or invalid"]
    age = minutes_since(context.work.get("snapshot_generated_at"), now=context.now)
    completed_age = minutes_since(
        context.systemd.get("last_completed_at"), now=context.now
    )
    if age is None or age < 0:
        return "unknown", ["enrichment snapshot timestamp is invalid"]
    if age > 36 * 60:
        return "degraded", ["enrichment snapshot is more than 36 hours old"]
    if (
        context.systemd.get("service_result") != "success"
        or context.systemd.get("exec_main_status") != 0
        or completed_age is None
        or not 0 <= completed_age <= age
    ):
        return "unknown", ["snapshot has no matching successful export completion"]
    return "healthy", ["fresh valid local snapshot and successful export completion"]


def _artificial_analysis_contract(
    status: str,
    reasons: List[str],
    context: OutputEvaluationContext,
) -> tuple[str, List[str]]:
    stale = context.db.get("stale_evaluations")
    missing = context.db.get("missing_fresh_datasets")
    if stale is None or missing is None:
        return _worse_output(status, "unknown"), reasons + [
            "Artificial Analysis cohort freshness evidence is unavailable"
        ]
    if missing:
        status = _worse_output(status, "degraded")
        reasons.append(
            f"{missing} Artificial Analysis datasets lack fresh managed rows"
        )
    if stale:
        status = _worse_output(status, "degraded")
        reasons.append(f"{stale} Artificial Analysis managed evaluations are stale")
    return status, reasons


OutputEvaluator = Callable[
    [str, List[str], OutputEvaluationContext],
    tuple[str, List[str]],
]


@dataclass(frozen=True)
class OutputPolicy:
    """Registry-selected output rules and their operator guidance."""

    evaluate: OutputEvaluator
    dependency_diagnostic: str | None = None
    refresh_db_freshness: bool = False
    accept_systemd_completion: bool = False


OUTPUT_POLICIES = {
    "artificial_analysis": OutputPolicy(_artificial_analysis_contract),
    "enrichment_snapshot": OutputPolicy(_enrichment_snapshot_contract),
    "generic": OutputPolicy(lambda status, reasons, _context: (status, reasons)),
    "research_digests": OutputPolicy(_research_digests_contract),
    "tabarena": OutputPolicy(_tabarena_contract),
    "conference_deadlines": OutputPolicy(_conference_deadlines_contract),
    "github_stars": OutputPolicy(_github_stars_contract),
    "hot_github_trending": OutputPolicy(_hot_github_trending_contract),
    "repository_trending": OutputPolicy(_trending_contract),
    "paper_trending": OutputPolicy(
        _trending_contract,
        dependency_diagnostic=(
            "Fix repo trending scores before trusting paper trending output"
        ),
    ),
    "hf_paper_import": OutputPolicy(_hf_import_contract),
    "daily_curation": OutputPolicy(_daily_curation_contract),
    "trending_curation": OutputPolicy(_trending_curation_contract),
    "citations": OutputPolicy(_provider_counter_contract),
    "hf_artifacts": OutputPolicy(_provider_counter_contract),
    "paper_markdown": OutputPolicy(_paper_markdown_contract),
    "paper_embeddings": OutputPolicy(_paper_embeddings_contract),
    "organization_sync": OutputPolicy(_organization_contract),
    "organization_trending": OutputPolicy(_organization_contract),
    "backfill": OutputPolicy(_backfill_contract),
    "thumbnail_preload": OutputPolicy(
        _thumbnail_preload_contract,
        accept_systemd_completion=True,
    ),
    "thumbnail_mirror": OutputPolicy(
        lambda status, reasons, _context: (status, reasons),
        refresh_db_freshness=True,
        accept_systemd_completion=True,
    ),
    "weekly_linker": OutputPolicy(
        lambda status, reasons, _context: (status, reasons),
        accept_systemd_completion=True,
    ),
    "curation_thumbnails": OutputPolicy(_curation_thumbnail_contract),
    "research_topics": OutputPolicy(_research_topics_contract),
    "chat_alert_monitor": OutputPolicy(_chat_alert_contract),
    "suggested_questions": OutputPolicy(_suggested_questions_contract),
    "report_only": OutputPolicy(
        lambda status, reasons, _context: (status, reasons),
        accept_systemd_completion=True,
    ),
    "submission_review": OutputPolicy(_submission_review_contract),
    "autonomous_cron_operator": OutputPolicy(_autonomous_cron_contract),
}
