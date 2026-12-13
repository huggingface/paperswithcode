"""Signed-in users manage their API keys; admins manage account quotas."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from sqlalchemy.orm import Session

from backend.database.connection import get_database_session
from backend.models.api_keys import (
    ApiKeyCreated,
    ApiKeyCreateRequest,
    ApiKeyList,
    ApiKeyView,
    ApiQuotaAccountUpdate,
    ApiQuotaAccountView,
    ApiQuotaLimits,
    ApiQuotaOverrides,
)
from backend.services import api_keys
from backend.utils.auth import require_admin, require_recent_user, require_user


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["api-keys"], dependencies=[Depends(_no_store)])


def _limits(limits: api_keys.QuotaLimits) -> ApiQuotaLimits:
    return ApiQuotaLimits.model_validate(limits)


@router.get("/me/api-keys", response_model=ApiKeyList)
def list_my_api_keys(
    user: dict = Depends(require_user),
    db: Session = Depends(get_database_session),
) -> ApiKeyList:
    owner = user["hf_subject"]
    account = api_keys.effective_limits(db, owner)
    return ApiKeyList(
        keys=[
            ApiKeyView.model_validate(key)
            for key in api_keys.list_active_keys(db, owner)
        ],
        tier=account.tier,
        limits=_limits(account.limits),
        max_active_keys=api_keys.MAX_ACTIVE_KEYS,
    )


@router.post("/me/api-keys", response_model=ApiKeyCreated, status_code=201)
def create_my_api_key(
    body: ApiKeyCreateRequest,
    user: dict = Depends(require_recent_user),
    db: Session = Depends(get_database_session),
) -> ApiKeyCreated:
    try:
        created = api_keys.create_key(db, user["hf_subject"], body.name)
    except api_keys.ApiKeyLimitError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            {"code": "api_key_limit", "message": str(error)},
        ) from error
    return ApiKeyCreated(
        **ApiKeyView.model_validate(created.key).model_dump(), secret=created.secret
    )


@router.delete("/me/api-keys/{key_id}", status_code=204)
def revoke_my_api_key(
    key_id: int,
    user: dict = Depends(require_user),
    db: Session = Depends(get_database_session),
) -> Response:
    try:
        api_keys.revoke_key(db, user["hf_subject"], key_id)
    except api_keys.ApiKeyNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def _account_view(db: Session, owner: str) -> ApiQuotaAccountView:
    account = api_keys.quota_account(db, owner)
    effective = api_keys.limits_for(account)
    return ApiQuotaAccountView(
        owner_hf_subject=owner,
        tier=effective.tier,
        overrides=ApiQuotaOverrides.model_validate(account)
        if account
        else ApiQuotaOverrides(),
        note=account.note if account else None,
        updated_at=account.updated_at if account else None,
        updated_by=account.updated_by if account else None,
        limits=_limits(effective.limits),
        active_keys=len(api_keys.list_active_keys(db, owner)),
    )


@router.get("/admin/api-quotas/{owner}", response_model=ApiQuotaAccountView)
def get_api_quota(
    owner: str = Path(max_length=255),
    _admin: dict = Depends(require_admin),
    db: Session = Depends(get_database_session),
) -> ApiQuotaAccountView:
    return _account_view(db, owner)


@router.put("/admin/api-quotas/{owner}", response_model=ApiQuotaAccountView)
def set_api_quota(
    body: ApiQuotaAccountUpdate,
    owner: str = Path(max_length=255),
    admin: dict = Depends(require_admin),
    db: Session = Depends(get_database_session),
) -> ApiQuotaAccountView:
    api_keys.set_quota_account(
        db,
        owner,
        tier=body.tier,
        overrides=body.overrides.model_dump(),
        note=body.note,
        updated_by=admin.get("username") or admin.get("hf_subject"),
    )
    return _account_view(db, owner)
