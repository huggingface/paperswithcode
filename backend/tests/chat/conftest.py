from __future__ import annotations

import pytest

from backend.services import chat_session_service
from backend.tests.chat.admission_harness import _AdmittingCoordinator


@pytest.fixture
def admitting_coordinator(monkeypatch):
    monkeypatch.setattr(
        chat_session_service, "ChatTurnAdmissionCoordinator", _AdmittingCoordinator
    )
    monkeypatch.setattr(
        chat_session_service.ChatSessionService,
        "_reconcile_durable_expiry",
        lambda *_args: None,
    )
