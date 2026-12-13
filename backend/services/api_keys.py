"""Per-account API keys and the request allowances they unlock."""

from __future__ import annotations

import re
import secrets
import string
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.models.database import ApiKey, ApiQuotaAccount

API_KEY_SCHEME = "pwc_"
MAX_ACTIVE_KEYS = 5
PREFIX_ALPHABET = string.ascii_lowercase + "234567"
SECRET_ALPHABET = string.digits + string.ascii_letters
PREFIX_LENGTH = 8
SECRET_LENGTH = 43
API_KEY_PATTERN = re.compile(
    rf"pwc_[a-z2-7]{{{PREFIX_LENGTH}}}_[0-9A-Za-z]{{{SECRET_LENGTH}}}"
)
TIERS = ("standard", "partner")
QUOTA_WINDOWS = ("per_minute", "per_hour", "per_day", "per_month")
MONTH_WINDOW = "calendar month, UTC"


@dataclass(frozen=True)
class QuotaLimits:
    per_minute: int
    per_hour: int
    per_day: int
    per_month: int


TIER_LIMITS = {
    "standard": QuotaLimits(
        per_minute=300, per_hour=5_000, per_day=50_000, per_month=500_000
    ),
    "partner": QuotaLimits(
        per_minute=1_200, per_hour=30_000, per_day=500_000, per_month=10_000_000
    ),
}
ANONYMOUS_LIMITS = QuotaLimits(
    per_minute=120, per_hour=1_000, per_day=5_000, per_month=50_000
)


class ApiKeyLimitError(Exception):
    pass


class ApiKeyNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class CreatedApiKey:
    key: ApiKey
    secret: str


@dataclass(frozen=True)
class ApiKeyIdentity:
    key_id: int
    owner_hf_subject: str


@dataclass(frozen=True)
class AccountLimits:
    tier: str
    limits: QuotaLimits


def secret_hash(secret: str) -> str:
    return sha256(secret.encode()).hexdigest()


def api_key_from_authorization(authorization: str) -> Optional[str]:
    scheme, _, credential = authorization.partition(" ")
    if scheme.lower() != "bearer" or not credential.startswith(API_KEY_SCHEME):
        return None
    return credential


def month_window_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def generate_api_key() -> tuple[str, str]:
    prefix = API_KEY_SCHEME + "".join(
        secrets.choice(PREFIX_ALPHABET) for _ in range(PREFIX_LENGTH)
    )
    body = "".join(secrets.choice(SECRET_ALPHABET) for _ in range(SECRET_LENGTH))
    return prefix, f"{prefix}_{body}"


def _lock_owner(db: Session, owner_hf_subject: str) -> None:
    if db.bind.dialect.name == "postgresql":
        key = int.from_bytes(
            sha256(f"api-keys:{owner_hf_subject}".encode()).digest()[:8],
            "big",
            signed=True,
        )
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def _active(owner_hf_subject: str):
    return select(ApiKey).where(
        ApiKey.owner_hf_subject == owner_hf_subject, ApiKey.revoked_at.is_(None)
    )


def list_active_keys(db: Session, owner_hf_subject: str) -> list[ApiKey]:
    return list(
        db.scalars(_active(owner_hf_subject).order_by(ApiKey.created_at, ApiKey.id))
    )


def create_key(db: Session, owner_hf_subject: str, name: str) -> CreatedApiKey:
    _lock_owner(db, owner_hf_subject)
    active = db.scalar(
        _active(owner_hf_subject).with_only_columns(func.count(ApiKey.id))
    )
    if active >= MAX_ACTIVE_KEYS:
        raise ApiKeyLimitError(
            f"An account may hold at most {MAX_ACTIVE_KEYS} active API keys"
        )
    prefix, secret = generate_api_key()
    key = ApiKey(
        owner_hf_subject=owner_hf_subject,
        name=name.strip(),
        prefix=prefix,
        secret_hash=secret_hash(secret),
        created_at=datetime.now(UTC),
    )
    db.add(key)
    db.commit()
    db.refresh(key)
    return CreatedApiKey(key=key, secret=secret)


def revoke_key(db: Session, owner_hf_subject: str, key_id: int) -> None:
    key = db.scalar(
        select(ApiKey).where(
            ApiKey.id == key_id, ApiKey.owner_hf_subject == owner_hf_subject
        )
    )
    if key is None:
        raise ApiKeyNotFoundError("API key not found")
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)
        db.commit()


def lookup_key(db: Session, presented: str) -> Optional[ApiKeyIdentity]:
    if not API_KEY_PATTERN.fullmatch(presented):
        return None
    key = db.scalar(
        select(ApiKey).where(
            ApiKey.secret_hash == secret_hash(presented), ApiKey.revoked_at.is_(None)
        )
    )
    if key is None:
        return None
    return ApiKeyIdentity(key_id=key.id, owner_hf_subject=key.owner_hf_subject)


def quota_account(db: Session, owner_hf_subject: str) -> Optional[ApiQuotaAccount]:
    return db.get(ApiQuotaAccount, owner_hf_subject)


def limits_for(account: Optional[ApiQuotaAccount]) -> AccountLimits:
    if account is None:
        return AccountLimits(tier="standard", limits=TIER_LIMITS["standard"])
    overrides = {
        window: getattr(account, window)
        for window in QUOTA_WINDOWS
        if getattr(account, window) is not None
    }
    return AccountLimits(
        tier=account.tier, limits=replace(TIER_LIMITS[account.tier], **overrides)
    )


def effective_limits(db: Session, owner_hf_subject: str) -> AccountLimits:
    return limits_for(quota_account(db, owner_hf_subject))


def set_quota_account(
    db: Session,
    owner_hf_subject: str,
    *,
    tier: str,
    overrides: dict[str, Optional[int]],
    note: Optional[str],
    updated_by: Optional[str],
) -> ApiQuotaAccount:
    account = quota_account(db, owner_hf_subject)
    if account is None:
        account = ApiQuotaAccount(owner_hf_subject=owner_hf_subject)
        db.add(account)
    account.tier = tier
    for window in QUOTA_WINDOWS:
        setattr(account, window, overrides.get(window))
    account.note = note
    account.updated_by = updated_by
    account.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(account)
    return account
