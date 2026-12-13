"""Per-account API keys and quota account persistence."""

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func, text

from backend.models.database.base import Base


class ApiKey(Base):
    """A Hugging Face account's API key; only the SHA-256 of the secret is kept."""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_hf_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False, unique=True)
    secret_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "idx_api_keys_owner_active",
            "owner_hf_subject",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )


class ApiQuotaAccount(Base):
    """Tier and per-window overrides shared by every key of one account."""

    __tablename__ = "api_quota_accounts"

    owner_hf_subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    tier: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'standard'")
    )
    per_minute: Mapped[Optional[int]] = mapped_column(Integer)
    per_hour: Mapped[Optional[int]] = mapped_column(Integer)
    per_day: Mapped[Optional[int]] = mapped_column(Integer)
    per_month: Mapped[Optional[int]] = mapped_column(Integer)
    note: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    updated_by: Mapped[Optional[str]] = mapped_column(String(255))

    __table_args__ = (
        CheckConstraint(
            "tier IN ('standard', 'partner')", name="api_quota_accounts_tier_check"
        ),
        CheckConstraint(
            "(per_minute IS NULL OR per_minute >= 0)"
            " AND (per_hour IS NULL OR per_hour >= 0)"
            " AND (per_day IS NULL OR per_day >= 0)"
            " AND (per_month IS NULL OR per_month >= 0)",
            name="api_quota_accounts_overrides_check",
        ),
    )
