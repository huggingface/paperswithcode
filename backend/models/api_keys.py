"""API contracts for per-account API keys and quota accounts."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

ApiTier = Literal["standard", "partner"]


class ApiQuotaLimits(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    per_minute: int
    per_hour: int
    per_day: int
    per_month: int


class ApiKeyView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    prefix: str = Field(description="Public identifier shown in place of the key.")
    created_at: datetime
    last_used_at: Optional[datetime] = None


class ApiKeyCreated(ApiKeyView):
    secret: str = Field(
        description="The full API key. It is shown only in this response."
    )


class ApiKeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def name_is_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name must not be blank")
        return value.strip()


class ApiKeyList(BaseModel):
    keys: list[ApiKeyView]
    tier: ApiTier
    limits: ApiQuotaLimits
    max_active_keys: int


MAX_QUOTA_OVERRIDE = 2**31 - 1


class ApiQuotaOverrides(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    per_minute: Optional[int] = Field(default=None, ge=0, le=MAX_QUOTA_OVERRIDE)
    per_hour: Optional[int] = Field(default=None, ge=0, le=MAX_QUOTA_OVERRIDE)
    per_day: Optional[int] = Field(default=None, ge=0, le=MAX_QUOTA_OVERRIDE)
    per_month: Optional[int] = Field(default=None, ge=0, le=MAX_QUOTA_OVERRIDE)


class ApiQuotaAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tier: ApiTier = "standard"
    overrides: ApiQuotaOverrides = Field(default_factory=ApiQuotaOverrides)
    note: Optional[str] = Field(default=None, max_length=2000)


class ApiQuotaAccountView(BaseModel):
    owner_hf_subject: str
    tier: ApiTier
    overrides: ApiQuotaOverrides
    note: Optional[str] = None
    updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None
    limits: ApiQuotaLimits
    active_keys: int
