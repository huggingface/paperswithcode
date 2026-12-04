"""Authenticated end-user feedback for completed assistant responses.

The database row is the record; ratings are not exported to any trace store.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import Settings
from backend.models.chat import ChatFeedbackEntry, ChatFeedbackListResponse
from backend.models.database import ChatFeedback, ChatMessageRecord, ChatSession


class ChatFeedbackUnavailable(Exception):
    """Raised when feedback cannot be stored."""


class ChatFeedbackService:
    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def submit(
        self,
        *,
        owner_id: str,
        assistant_message_id: uuid.UUID,
        value: bool,
        comment: str | None = None,
    ) -> bool:
        message = self.db.execute(
            select(ChatMessageRecord.turn_id, ChatMessageRecord.session_id)
            .join(ChatSession, ChatSession.id == ChatMessageRecord.session_id)
            .where(
                ChatMessageRecord.id == assistant_message_id,
                ChatMessageRecord.role == "assistant",
                ChatMessageRecord.status == "complete",
                ChatSession.hf_user_id == owner_id,
            )
        ).one_or_none()
        if message is None:
            return False

        normalized_comment = None
        if comment is not None:
            normalized_comment = comment.strip() or None

        now = datetime.now(UTC)
        row = self.db.get(ChatFeedback, assistant_message_id)
        if row is None:
            row = ChatFeedback(
                assistant_message_id=assistant_message_id,
                session_id=message.session_id,
                turn_id=message.turn_id,
                value=value,
                comment=normalized_comment,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
        else:
            row.value = value
            row.comment = normalized_comment
            row.updated_at = now
        self.db.flush()
        return True

    def list_recent(
        self, *, limit: int = 50, value: bool | None = None
    ) -> ChatFeedbackListResponse:
        if not 1 <= limit <= 200:
            raise ValueError("feedback limit is out of range")
        filters = [] if value is None else [ChatFeedback.value.is_(value)]
        rows = self.db.execute(
            select(ChatFeedback)
            .where(*filters)
            .order_by(ChatFeedback.updated_at.desc())
            .limit(limit)
        ).scalars()
        counts = dict(
            self.db.execute(
                select(ChatFeedback.value, func.count()).group_by(ChatFeedback.value)
            ).all()
        )
        return ChatFeedbackListResponse(
            environment=self.settings.environment,
            total=sum(counts.values()),
            positive=counts.get(True, 0),
            negative=counts.get(False, 0),
            items=[
                ChatFeedbackEntry(
                    assistant_message_id=row.assistant_message_id,
                    session_id=row.session_id,
                    turn_id=row.turn_id,
                    value=row.value,
                    comment=row.comment,
                    trace_id=row.trace_id,
                    exported_to=row.exported_to,
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
                for row in rows
            ],
        )
