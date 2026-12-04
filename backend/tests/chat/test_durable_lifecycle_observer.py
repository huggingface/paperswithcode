import pytest

from backend.services.chat_durable_lifecycle_observer import (
    DurableLifecycleObserver,
)
from backend.services.chat_operational_alert_service import runtime_failure_counts


def test_observer_logs_only_bounded_content_free_labels(caplog):
    observer = DurableLifecycleObserver()

    with caplog.at_level("INFO"):
        observer("typed_failure", "execution_lost", 1)

    assert (
        "chat durable lifecycle event=typed_failure code=execution_lost value=1"
        in caplog.text
    )
    assert runtime_failure_counts(caplog.messages) == {}


@pytest.mark.parametrize(
    ("event", "code", "value"),
    [
        ("turn_id", None, 1),
        ("typed_failure", "user-controlled-value", 1),
        ("journal_bytes", None, -1),
        ("journal_bytes", None, 16 * 1024 * 1024 + 1),
        ("journal_bytes", None, True),
    ],
)
def test_observer_rejects_high_cardinality_or_unbounded_values(event, code, value):
    observer = DurableLifecycleObserver()

    with pytest.raises(ValueError, match="observation is invalid"):
        observer(event, code, value)
