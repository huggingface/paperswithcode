"""Daily token budget that gates scheduled curation dispatch."""

from __future__ import annotations

import logging
from datetime import UTC, timedelta
from statistics import median

from sqlalchemy.orm import Session

from backend.models.database import (
    PaperCurationJob,
    PaperCurationSchedulerState,
)
from backend.services.curation_job_policy import (
    _now,
)
from backend.services.curation_scheduler_pause import (
    clear_scheduler_pause,
    pause_scheduler,
)

logger = logging.getLogger(__name__)


class CurationUsageBudget:
    @staticmethod
    def _scheduled_usage_snapshot(
        db: Session, state: PaperCurationSchedulerState | None
    ) -> dict:
        now = _now()
        rows = (
            db.query(
                PaperCurationJob.finished_at,
                PaperCurationJob.input_tokens,
                PaperCurationJob.output_tokens,
            )
            .filter(
                PaperCurationJob.trigger.in_({"hf-daily-cron", "hf-trending-cron"}),
                PaperCurationJob.status == "completed",
                PaperCurationJob.finished_at >= now - timedelta(days=8),
            )
            .all()
        )
        totals = {now.date() - timedelta(days=offset): 0 for offset in range(8)}
        for row in rows:
            if row.finished_at and row.finished_at.date() in totals:
                totals[row.finished_at.date()] += (row.input_tokens or 0) + (
                    row.output_tokens or 0
                )
        positive_baseline = [
            tokens
            for offset in range(1, 8)
            if (tokens := totals[now.date() - timedelta(days=offset)]) > 0
        ]
        baseline = median(positive_baseline) if positive_baseline else 0
        baseline_active = bool(
            state
            and state.first_enabled_at
            and state.first_enabled_at <= now - timedelta(days=7)
            and len(positive_baseline) >= 3
        )
        threshold = int(2 * baseline) if baseline_active and baseline > 0 else None
        return {
            "mode": "enforced" if baseline_active else "baseline_alert_only",
            "current_day_tokens": int(totals[now.date()]),
            "trailing_seven_day_median_tokens": int(baseline),
            "positive_baseline_days": len(positive_baseline),
            "pause_threshold_tokens": threshold,
        }

    @classmethod
    def _scheduled_usage_allowed(
        cls, db: Session, state: PaperCurationSchedulerState | None
    ) -> bool:
        if state is None or state.first_enabled_at is None:
            return True
        usage = cls._scheduled_usage_snapshot(db, state)
        threshold = usage["pause_threshold_tokens"]
        now = _now()
        if (
            state.dispatch_enabled
            and state.pause_condition == "daily_token_guardrail"
            and state.paused_at is not None
            and state.paused_at.astimezone(UTC).date() < now.date()
            and threshold is not None
            and usage["current_day_tokens"] <= threshold
        ):
            clear_scheduler_pause(state)
            db.commit()
            logger.info("paper curation daily token pause expired after UTC rollover")
        if threshold is not None and usage["current_day_tokens"] > threshold:
            if state.pause_condition not in {None, "daily_token_guardrail"}:
                return False
            pause_scheduler(
                state,
                "daily_token_guardrail",
                "Scheduled token usage exceeded twice the trailing seven-day median",
                at=now,
            )
            db.commit()
            logger.error(
                "paper curation dispatch paused condition=daily_token_guardrail"
            )
            return False
        return True
