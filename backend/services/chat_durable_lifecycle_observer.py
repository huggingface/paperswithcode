"""Bounded content-free telemetry for durable chat lifecycle operations."""

from __future__ import annotations

import logging

from backend.config import Settings
from backend.services.chat_turn_lifecycle import LIFECYCLE_CODES

logger = logging.getLogger(__name__)

EVENTS = frozenset(
    {
        "turn_state",
        "typed_failure",
        "journal_events",
        "journal_bytes",
        "journal_cleanup",
        "worker_reconnect",
        "capacity_saturation",
        "executor_recovery",
        "workspace_state",
        "workspace_active_ms",
        "turn_replay",
        "ttft_ms",
        "terminal_latency_ms",
        "stale_fence_rejection",
        "expired_turn_lease",
    }
)
CODES = LIFECYCLE_CODES | {"reconnecting"}
MAX_VALUE = 16 * 1024 * 1024


class DurableLifecycleObserver:
    def __call__(self, event: str, code: str | None, value: int) -> None:
        if (
            event not in EVENTS
            or (code is not None and code not in CODES)
            or not isinstance(value, int)
            or isinstance(value, bool)
            or not 0 <= value <= MAX_VALUE
        ):
            raise ValueError("Durable lifecycle observation is invalid")
        logger.info(
            "chat durable lifecycle event=%s code=%s value=%d",
            event,
            code or "none",
            value,
        )


def durable_lifecycle_observer(settings: Settings) -> DurableLifecycleObserver:
    del settings
    return DurableLifecycleObserver()
