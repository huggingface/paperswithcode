"""Pause and resume scheduled paper curation dispatch."""

from datetime import UTC, datetime

from backend.models.database import PaperCurationSchedulerState


def pause_scheduler(
    state: PaperCurationSchedulerState,
    condition: str,
    reason: str,
    *,
    at: datetime | None = None,
) -> None:
    state.paused_at = at or datetime.now(UTC)
    state.pause_condition = condition
    state.pause_reason = reason


def clear_scheduler_pause(state: PaperCurationSchedulerState) -> None:
    state.paused_at = None
    state.pause_condition = None
    state.pause_reason = None
