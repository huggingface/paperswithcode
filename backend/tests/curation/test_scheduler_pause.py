from datetime import UTC, datetime

from backend.models.database import PaperCurationSchedulerState
from backend.services.curation.scheduler_pause import (
    clear_scheduler_pause,
    pause_scheduler,
)


def test_pause_records_condition_reason_and_time():
    state = PaperCurationSchedulerState(id=1)
    at = datetime(2026, 12, 1, tzinfo=UTC)

    pause_scheduler(state, "operator", "disabled by operator", at=at)

    assert (state.paused_at, state.pause_condition, state.pause_reason) == (
        at,
        "operator",
        "disabled by operator",
    )


def test_pause_defaults_to_now_and_clear_resets_every_field():
    state = PaperCurationSchedulerState(id=1)
    before = datetime.now(UTC)

    pause_scheduler(state, "server_invariant", "breach")

    assert before <= state.paused_at <= datetime.now(UTC)
    clear_scheduler_pause(state)
    assert (state.paused_at, state.pause_condition, state.pause_reason) == (
        None,
        None,
        None,
    )
