"""Public list of papers that still need an X thread."""

from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from backend.database.connection import get_database_session
from backend.models.x_thread_worklist import WorklistSort, XThreadWorklist
from backend.services.x_thread_worklist_service import MAX_OFFSET, wanted_papers

router = APIRouter(prefix="/x-threads", tags=["papers"])


@router.get(
    "/wanted",
    response_model=XThreadWorklist,
    summary="List papers without an X thread",
)
def get_wanted_papers(
    response: Response,
    days: int = Query(10, ge=1, le=3650),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    sort: WorklistSort = "trending",
    db: Session = Depends(get_database_session),
) -> XThreadWorklist:
    """Arxiv papers published in the last `days` days that have no linked X
    thread. `sort=trending` keeps papers that trend or were featured on Hugging
    Face daily papers, most trending first; `sort=citations` keeps cited papers,
    most cited first. Page with `offset` until `next_offset` is null."""
    response.headers["Cache-Control"] = "public, max-age=600"
    return wanted_papers(
        db,
        today=date.today(),
        days=days,
        limit=limit,
        offset=offset,
        sort=sort,
    )
