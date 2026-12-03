"""Application outcomes and transaction boundaries without an HTTP adapter."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.models.chat import ChatRequest
from backend.models.database import (
    ChatMessageRecord,
    ChatOpenAIProviderCall,
    ChatOpenRouterProviderCall,
    ChatSession,
    ChatTurnAdmissionBudget,
    ChatTurnJob,
    ChatTurnReservation,
)
from backend.services import chat_admission_service as admission_module
from backend.services import chat_application_service as application
from backend.services.chat_admission_service import (
    PreparedAdmission,
    admit_prepared_turn,
)
from backend.services.chat_paper_context_service import PreparedPaperTurn
from backend.services.chat_session_service import (
    ChatOwner,
    ChatServiceError,
    ChatSessionService,
    ReplayAssistant,
    TurnAdmission,
)
from backend.services.chat_stream_service import ChatStreamFrame
from backend.services.chat_turn_admission import ChatTurnAdmissionService
from backend.services.chat_turn_event_repository import JournalFrame
from backend.services.chat_turn_job_repository import ChatTurnJobRepository
from backend.services.chat_turn_lifecycle import NONTERMINAL_STATES


@compiles(JSONB, "sqlite")
def compile_jsonb(_type, _compiler, **_kwargs):
    return "JSON"


OWNER = ChatOwner("owner", "owner")
BODY = ChatRequest(message="hello", client_message_id="request")
PREPARED = PreparedPaperTurn("hello", "paper context hello", [], 0, 0, 0)


def settings(**updates):
    return get_settings().model_copy(
        update={
            "chat_enabled": True,
            "chat_public_admission_enabled": True,
            "chat_sandbox_admission_enabled": True,
            "chat_scope_guardrail_enabled": False,
            "chat_sandbox_spend_enforcement_enabled": False,
            **updates,
        }
    )


def turn(**updates):
    return replace(
        TurnAdmission(
            session_id=uuid.uuid4(),
            turn_id=uuid.uuid4(),
            user_message_id=uuid.uuid4(),
            selected_model="model",
            model_route=next(
                route
                for route, provider in settings().chat_route_providers.items()
                if provider == "huggingface"
            ),
            sdk_session_id=None,
            sdk_project_key=None,
        ),
        **updates,
    )


@pytest.mark.parametrize("kind", ["execute", "attach"])
def test_application_outcomes_select_single_source_without_rebilling_duplicates(
    monkeypatch, kind
):
    events = []
    admission = turn(attach_only=kind == "attach")
    prepared = PreparedAdmission(admission, "openrouter", None, [], False)
    service = application.ChatApplicationService(settings())
    monkeypatch.setattr(
        application.deployment_lifecycle,
        "status",
        lambda: SimpleNamespace(accepting_chat_turns=True),
    )
    monkeypatch.setattr(application, "web_search_available", lambda _: False)
    monkeypatch.setattr(service, "_prepare", AsyncMock(return_value=PREPARED))

    def admit(**_):
        events.append("admit")
        return prepared

    monkeypatch.setattr(application, "admit_prepared_turn", admit)

    @contextmanager
    def db():
        yield object()

    monkeypatch.setattr(application.db_manager, "_session_local", db)

    async def authorize(*_):
        events.append("bill")
        return SimpleNamespace(
            mode="openrouter_funded", token=None, credential_revision=None
        )

    monkeypatch.setattr(application, "authorize_openrouter", authorize)

    async def frames():
        yield ChatStreamFrame("answer_delta", {"text": "hello"})

    class Orchestrator:
        def __init__(self, **kwargs):
            events.append("orchestrator")
            assert kwargs["prompt"] == PREPARED.effective_prompt
            assert kwargs["admission"] is admission

        async def claim_durable_turn(self):
            events.append("claim")
            return "claim"

        def events(self):
            return frames()

    async def durable_start(**kwargs):
        assert kwargs["claim"] == "claim"
        events.append("durable")
        return SimpleNamespace(subscribe=lambda cursor: frames())

    async def replay(*args, **kwargs):
        events.append("attach")
        assert kwargs["after_sequence"] == 7
        yield JournalFrame(8, "answer_delta", {"text": "saved"})

    monkeypatch.setattr(application, "ChatStreamOrchestrator", Orchestrator)
    monkeypatch.setattr(
        application,
        "detached_chat_runtime",
        lambda *_: SimpleNamespace(start=durable_start, coordinator=object()),
    )
    monkeypatch.setattr(application, "replay_detached_frames", replay)

    async def run():
        result = await service.start_turn(
            body=BODY,
            owner=OWNER,
            user_role=None,
            inference_credential_present=False,
            after_sequence=7,
        )
        assert result.kind == kind
        assert len([frame async for frame in result.frames]) == 1

    asyncio.run(run())
    expected = {
        "execute": ["admit", "bill", "orchestrator", "claim", "durable"],
        "attach": ["admit", "attach"],
    }
    assert events == expected[kind]


@pytest.mark.parametrize(
    "failure",
    [TimeoutError(), ChatServiceError("paper_context_unavailable", 503, "unavailable")],
)
def test_preparation_failure_never_admits_and_preserves_retry_header(
    monkeypatch, failure
):
    def prepare(*_):
        raise failure

    monkeypatch.setattr(application, "_prepare_paper_turn", prepare)
    monkeypatch.setattr(
        application,
        "admit_prepared_turn",
        lambda **_: pytest.fail("admitted before preparation"),
    )
    monkeypatch.setattr(application, "web_search_available", lambda _: False)
    monkeypatch.setattr(
        application.deployment_lifecycle,
        "status",
        lambda: SimpleNamespace(accepting_chat_turns=True),
    )
    with pytest.raises(application.ChatApplicationError) as error:
        asyncio.run(
            application.ChatApplicationService(settings()).start_turn(
                body=BODY,
                owner=OWNER,
                user_role=None,
                inference_credential_present=True,
            )
        )
    assert error.value.status_code == 503
    assert error.value.headers == {"Retry-After": "2"}


@pytest.fixture
def admission_db(monkeypatch):
    engine = create_engine("sqlite://")
    ChatSession.__table__.create(engine)
    ChatMessageRecord.__table__.create(engine)
    with Session(engine) as db:

        @contextmanager
        def session():
            yield db

        monkeypatch.setattr(admission_module.db_manager, "_session_local", session)
        yield db
    engine.dispose()


def admit(**kwargs):
    return admit_prepared_turn(
        settings=settings(),
        owner=OWNER,
        body=BODY,
        prepared=PREPARED,
        request_id="request",
        search_is_available=False,
        qualification_scope=None,
        **kwargs,
    )


@pytest.mark.parametrize("kind", ["execute", "replay", "attach"])
@pytest.mark.parametrize("credential", [False, True])
def test_hf_credential_requirement_preserves_attach_and_replay_behavior(
    monkeypatch, admission_db, kind, credential
):
    admission = turn(
        attach_only=kind == "attach",
        replay_assistant=ReplayAssistant("saved", []) if kind == "replay" else None,
    )

    class Service:
        def __init__(self, db, _settings):
            self.db = db

        def begin_turn(self, *_args, **_kwargs):
            self.db.add(
                ChatSession(
                    id=admission.session_id,
                    hf_user_id="owner",
                    hf_username="owner",
                    selected_model="model",
                )
            )
            self.db.flush()
            return admission

    monkeypatch.setattr(admission_module, "ChatSessionService", Service)
    monkeypatch.setattr(
        admission_module,
        "ChatLatencyService",
        lambda _: SimpleNamespace(admit=lambda **_: None),
    )
    if not credential and kind != "attach":
        with pytest.raises(ChatServiceError, match="authorization") as error:
            admit(inference_credential_present=credential)
        assert error.value.code == "hf_inference_billing_required"
        assert admission_db.get(ChatSession, admission.session_id) is None
    else:
        assert admit(inference_credential_present=credential).admission is admission
        assert admission_db.get(ChatSession, admission.session_id) is not None


@pytest.mark.parametrize("commit_changes", [False, True])
def test_admission_recovery_error_owns_commit_or_rollback(
    monkeypatch, admission_db, commit_changes
):
    admission = turn()
    error = ChatServiceError(
        "turn_requires_retry", 409, "retry", commit_changes=commit_changes
    )

    class Service:
        def __init__(self, db, _settings):
            self.db = db

        def begin_turn(self, *_args, **_kwargs):
            self.db.add(
                ChatSession(
                    id=admission.session_id,
                    hf_user_id="owner",
                    hf_username="owner",
                    selected_model="model",
                )
            )
            self.db.flush()
            raise error

    monkeypatch.setattr(admission_module, "ChatSessionService", Service)
    with pytest.raises(ChatServiceError) as caught:
        admit(inference_credential_present=True)
    assert caught.value is error
    assert (
        admission_db.get(ChatSession, admission.session_id) is not None
    ) is commit_changes


def test_latency_failure_rolls_back_title_and_new_session(monkeypatch, admission_db):
    admission = turn(title_should_generate=True)

    class Service:
        def __init__(self, db, _settings):
            self.db = db

        def begin_turn(self, *_args, **_kwargs):
            self.db.add(
                ChatSession(
                    id=admission.session_id,
                    hf_user_id="owner",
                    hf_username="owner",
                    selected_model="model",
                )
            )
            self.db.flush()
            return admission

        def begin_title(self, *_args, **_kwargs):
            self.db.get(ChatSession, admission.session_id).title = "reserved"
            self.db.flush()
            return uuid.uuid4()

    def fail(**_kwargs):
        assert admission_db.get(ChatSession, admission.session_id).title == "reserved"
        raise RuntimeError("latency failed")

    monkeypatch.setattr(admission_module, "ChatSessionService", Service)
    monkeypatch.setattr(
        admission_module, "ChatLatencyService", lambda _: SimpleNamespace(admit=fail)
    )
    with pytest.raises(RuntimeError, match="latency failed"):
        admit(inference_credential_present=True)
    assert admission_db.get(ChatSession, admission.session_id) is None


@pytest.fixture
def billing_db(monkeypatch):
    engine = create_engine("sqlite://")
    for model in (
        ChatSession,
        ChatMessageRecord,
        ChatTurnJob,
        ChatTurnAdmissionBudget,
        ChatTurnReservation,
        ChatOpenRouterProviderCall,
        ChatOpenAIProviderCall,
    ):
        model.__table__.create(engine)
    with Session(engine) as db:

        @contextmanager
        def session():
            yield db

        monkeypatch.setattr(application.db_manager, "_session_local", session)
        yield db
    engine.dispose()


def _admit_for_billing(db, app_settings, *, reserve: bool):
    now = datetime.now(UTC)
    admission = turn()
    db.add(
        ChatSession(
            id=admission.session_id,
            hf_user_id="owner",
            hf_username="owner",
            selected_model="model",
            active_turn_id=admission.turn_id,
        )
    )
    db.add(
        ChatMessageRecord(
            id=admission.user_message_id,
            session_id=admission.session_id,
            turn_id=admission.turn_id,
            sequence=1,
            role="user",
            content="hello",
            status="generating",
            model="model",
        )
    )
    db.flush()
    ChatTurnJobRepository(advisory_locker=lambda *_args: None).admit(
        db,
        turn_id=admission.turn_id,
        chat_session_id=admission.session_id,
        hf_user_id="owner",
        request_id="request",
        revision=1,
        dispatch_class="interactive",
        dispatch_route="local",
        app_release_id="release",
        worker_contract_version="local-v1",
        now=now,
        emergency_capacity=8,
    )
    if reserve:
        ledger = ChatTurnAdmissionService(
            environment=app_settings.environment,
            spend_limit_microusd=app_settings.chat_sandbox_application_cap_microusd,
        )
        ledger.initialize(db, now=now)
        reservation = ledger.reserve(
            db,
            turn_id=admission.turn_id,
            request_id="request",
            owner_id="owner",
            reserve_microusd=10_000,
            now=now,
        )
        admission = replace(
            admission, executor_reservation_revision=reservation.revision
        )
    db.commit()
    return admission


def _reject_billing(monkeypatch, app_settings, admission, billing_error):
    service = application.ChatApplicationService(app_settings)
    prepared = PreparedAdmission(admission, "openrouter", None, [], False)
    monkeypatch.setattr(service, "_check_available", lambda *_: False)
    monkeypatch.setattr(service, "_prepare", AsyncMock(return_value=PREPARED))
    monkeypatch.setattr(application, "admit_prepared_turn", lambda **_: prepared)
    start = AsyncMock(side_effect=AssertionError("started after rejected billing"))
    monkeypatch.setattr(service, "_start", start)
    authorize = AsyncMock(side_effect=billing_error)
    monkeypatch.setattr(application, "authorize_openrouter", authorize)
    with pytest.raises(ChatServiceError) as caught:
        asyncio.run(
            service.start_turn(
                body=BODY,
                owner=OWNER,
                user_role=None,
                inference_credential_present=True,
            )
        )
    assert caught.value is billing_error
    start.assert_not_awaited()


def test_post_commit_billing_failure_compensates_before_start(monkeypatch, billing_db):
    app_settings = settings()
    admission = _admit_for_billing(billing_db, app_settings, reserve=False)
    billing_error = ChatServiceError("openrouter_unavailable", 503, "unavailable")

    _reject_billing(monkeypatch, app_settings, admission, billing_error)

    billing_db.expire_all()
    assert billing_db.get(ChatSession, admission.session_id).active_turn_id is None
    message = billing_db.get(ChatMessageRecord, admission.user_message_id)
    assert message.status == "error"
    assert message.error_code == "openrouter_unavailable"
    job = billing_db.get(ChatTurnJob, admission.turn_id)
    assert job.state == "failed"
    assert job.failure_code == "openrouter_unavailable"
    assert job.terminal_at is not None
    assert job.lease_expires_at is None
    assert (
        billing_db.scalar(
            select(func.count())
            .select_from(ChatTurnJob)
            .where(ChatTurnJob.state.in_(NONTERMINAL_STATES))
        )
        == 0
    )


def test_post_commit_billing_failure_releases_reservations_once(
    monkeypatch, billing_db
):
    app_settings = settings(environment="staging")
    admission = _admit_for_billing(billing_db, app_settings, reserve=True)
    budget = billing_db.get(ChatTurnAdmissionBudget, "staging")
    assert budget.active_turns == 1
    assert budget.reserved_microusd == 10_000
    billing_error = ChatServiceError(
        "openrouter_monthly_budget_exhausted", 429, "exhausted"
    )

    _reject_billing(monkeypatch, app_settings, admission, billing_error)
    with application.db_manager.session_local() as db:
        ChatSessionService(db, app_settings).reject_admitted_turn(
            OWNER, admission, billing_error.code
        )
        db.commit()

    billing_db.expire_all()
    reservation = billing_db.get(ChatTurnReservation, admission.turn_id)
    budget = billing_db.get(ChatTurnAdmissionBudget, "staging")
    assert reservation.state == "failed"
    assert reservation.terminal_outcome == "failed"
    assert reservation.actual_microusd == 0
    assert budget.active_turns == 0
    assert budget.reserved_microusd == 0
    assert budget.spent_microusd == 0
    assert (
        billing_db.scalar(select(func.count()).select_from(ChatOpenRouterProviderCall))
        == 0
    )
    job = billing_db.get(ChatTurnJob, admission.turn_id)
    assert (job.state, job.failure_code) == (
        "failed",
        "openrouter_monthly_budget_exhausted",
    )
    assert (
        billing_db.get(ChatMessageRecord, admission.user_message_id).error_code
        == "openrouter_monthly_budget_exhausted"
    )
