"""Chat artifact persistence models."""

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from backend.models.database.base import Base

if TYPE_CHECKING:
    from backend.models.database.chat import ChatMessageRecord, ChatSession


class ChatArtifact(Base):
    """Stable identity for one private, typed chat artifact."""

    __tablename__ = "chat_artifacts"

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        nullable=False,
    )
    identifier: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    latest_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    session: Mapped["ChatSession"] = relationship(back_populates="artifacts")
    versions: Mapped[list["ChatArtifactVersion"]] = relationship(
        back_populates="artifact",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="ChatArtifactVersion.artifact_id",
    )
    __table_args__ = (
        CheckConstraint("kind IN ('posterly')", name="chat_artifacts_kind_check"),
        CheckConstraint("latest_version >= 0", name="chat_artifacts_version_check"),
        UniqueConstraint(
            "session_id", "identifier", name="uq_chat_artifacts_session_identifier"
        ),
        Index("idx_chat_artifacts_session", "session_id", "created_at"),
    )


class ChatArtifactVersion(Base):
    """One immutable, content-addressed Posterly publication."""

    __tablename__ = "chat_artifact_versions"

    id: Mapped[str] = mapped_column(UUID(as_uuid=True), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chat_artifacts.id", ondelete="CASCADE"),
        nullable=False,
    )
    turn_id: Mapped[str] = mapped_column(UUID(as_uuid=True), nullable=False)
    message_id: Mapped[Optional[str]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chat_messages.id", ondelete="SET NULL"),
        nullable=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest: Mapped[dict] = mapped_column(JSONB, nullable=False)
    bundle_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    preview_path: Mapped[str] = mapped_column(String(300), nullable=False)
    preview_mime: Mapped[str] = mapped_column(String(64), nullable=False)
    gate_status: Mapped[str] = mapped_column(String(16), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    failure_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    artifact: Mapped[ChatArtifact] = relationship(
        back_populates="versions", foreign_keys=[artifact_id]
    )
    message: Mapped[Optional["ChatMessageRecord"]] = relationship(
        back_populates="artifact_versions"
    )
    __table_args__ = (
        CheckConstraint("version >= 1", name="chat_artifact_versions_number_check"),
        CheckConstraint("byte_count >= 0", name="chat_artifact_versions_bytes_check"),
        CheckConstraint(
            "gate_status IN ('passed','warnings','failed')",
            name="chat_artifact_versions_gate_check",
        ),
        CheckConstraint(
            "state IN ('uploading','ready','failed','deleting')",
            name="chat_artifact_versions_state_check",
        ),
        UniqueConstraint(
            "artifact_id", "version", name="uq_chat_artifact_versions_number"
        ),
        UniqueConstraint(
            "artifact_id", "bundle_digest", name="uq_chat_artifact_versions_digest"
        ),
        Index("idx_chat_artifact_versions_turn", "turn_id"),
        Index("idx_chat_artifact_versions_message", "message_id"),
    )
