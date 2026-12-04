from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from backend.models.chat import ChatFeedbackRequest
from backend.models.database import (
    Base,
    ChatFeedback,
    ChatMessageRecord,
    ChatSession,
)
from backend.services import chat_feedback_service as feedback


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kwargs):
    return "JSON"


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            ChatSession.__table__,
            ChatMessageRecord.__table__,
            ChatFeedback.__table__,
        ],
    )
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP INDEX idx_chat_messages_current_revision")
    with Session(engine) as session:
        yield session


def _conversation(db: Session, owner_id: str = "owner-1") -> ChatMessageRecord:
    session_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    db.add(
        ChatSession(
            id=session_id,
            hf_user_id=owner_id,
            hf_username="owner",
            selected_model="model",
            execution_backend="modal_cli",
        )
    )
    db.add(
        ChatMessageRecord(
            id=uuid.uuid4(),
            session_id=session_id,
            turn_id=turn_id,
            sequence=1,
            role="user",
            content="Question",
            status="complete",
        )
    )
    assistant = ChatMessageRecord(
        id=uuid.uuid4(),
        session_id=session_id,
        turn_id=turn_id,
        sequence=2,
        role="assistant",
        content="Answer",
        status="complete",
    )
    db.add(assistant)
    db.flush()
    return assistant


def test_feedback_stores_owned_completed_assistant_rating(db):
    assistant = _conversation(db)

    found = feedback.ChatFeedbackService(
        db, SimpleNamespace(environment="staging")
    ).submit(
        owner_id="owner-1",
        assistant_message_id=assistant.id,
        value=False,
        comment="  The answer is too long.  ",
    )

    row = db.get(ChatFeedback, assistant.id)
    assert found is True
    assert (row.value, row.comment) == (False, "The answer is too long.")
    assert (row.turn_id, row.session_id) == (assistant.turn_id, assistant.session_id)
    assert row.trace_id is None and row.exported_to is None


def test_feedback_request_limits_optional_comment():
    assert ChatFeedbackRequest(value=False, comment="x" * 500).comment == "x" * 500
    with pytest.raises(ValidationError):
        ChatFeedbackRequest(value=False, comment="x" * 501)
    with pytest.raises(ValidationError):
        ChatFeedbackRequest(value=0)


def test_feedback_does_not_expose_another_users_message(db):
    assistant = _conversation(db, owner_id="owner-2")

    found = feedback.ChatFeedbackService(
        db, SimpleNamespace(environment="staging")
    ).submit(
        owner_id="owner-1",
        assistant_message_id=assistant.id,
        value=True,
    )

    assert found is False
    assert db.query(ChatFeedback).count() == 0


def test_feedback_upserts_the_latest_rating(db):
    assistant = _conversation(db)
    service = feedback.ChatFeedbackService(db, SimpleNamespace(environment="staging"))

    assert service.submit(
        owner_id="owner-1", assistant_message_id=assistant.id, value=True
    )
    assert service.submit(
        owner_id="owner-1",
        assistant_message_id=assistant.id,
        value=False,
        comment="Changed my mind",
    )

    rows = db.query(ChatFeedback).all()
    assert len(rows) == 1
    assert (rows[0].value, rows[0].comment) == (False, "Changed my mind")


def test_feedback_listing_counts_and_filters_ratings(db):
    service = feedback.ChatFeedbackService(db, SimpleNamespace(environment="staging"))
    liked = _conversation(db)
    disliked = _conversation(db)
    service.submit(owner_id="owner-1", assistant_message_id=liked.id, value=True)
    service.submit(
        owner_id="owner-1",
        assistant_message_id=disliked.id,
        value=False,
        comment="Wrong benchmark",
    )

    listing = service.list_recent(limit=10)
    negatives = service.list_recent(limit=10, value=False)

    assert (listing.total, listing.positive, listing.negative) == (2, 1, 1)
    assert listing.environment == "staging"
    assert {item.assistant_message_id for item in listing.items} == {
        liked.id,
        disliked.id,
    }
    assert [item.comment for item in negatives.items] == ["Wrong benchmark"]
    with pytest.raises(ValueError):
        service.list_recent(limit=0)
