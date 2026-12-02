"""The ``GET /papers/`` query contract and its result-field projection."""

from dataclasses import dataclass
from typing import List, Literal, Optional

from fastapi import Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.models.papers import Paper, PaperDateRange
from backend.routers.paper_date_range import get_paper_date_range
from backend.services.papers.cursor import (
    CURSOR_ORDER_FIELDS,
    InvalidPaperCursorError,
    PaperCursor,
)
from backend.services.papers.list_query import PaperListQuery
from backend.services.papers.service import MAX_AUTHOR_FILTERS

MAX_PAGE = 100


@dataclass(frozen=True)
class PaperListRequest:
    query: PaperListQuery
    fields: list[str] | None


def paper_list_request(
    page: int = Query(1, ge=1, le=MAX_PAGE, description="Page number (1-based)"),
    page_size: Optional[int] = Query(
        None, ge=1, le=500, description="Number of papers per page"
    ),
    search: Optional[str] = Query(None, description="Search term for title/abstract"),
    conference: Optional[str] = Query(None, description="Filter by conference"),
    task: Optional[str] = Query(
        None, description="Filter by an exact task name, slug, or ID"
    ),
    method: Optional[str] = Query(
        None, description="Filter by an exact method name, full name, slug, or ID"
    ),
    organization: Optional[str] = Query(
        None, description="Filter by an exact organization name, slug, or ID"
    ),
    authors: Optional[List[str]] = Query(
        None,
        alias="author",
        description=(
            "Repeatable exact author name, numeric author ID, or @HF username"
        ),
    ),
    latest_only: bool = Query(
        True, description="Whether to only include latest versions of papers"
    ),
    order_by: Literal["trending", "date_published", "citation_count"] = Query(
        "trending",
        description=(
            "Field to order by. Only changes the order, except that the "
            "unfiltered trending feed (no search, date, conference, task, "
            "method, organization, author, framework or repository filter) "
            "lists only papers with a trending score from the last 24 hours. "
            "Use date_published to list the whole catalog."
        ),
    ),
    order_dir: Literal["asc", "desc"] = Query("desc", description="Order direction"),
    cursor: Optional[str] = Query(
        None,
        max_length=200,
        description=(
            "Opaque `next_cursor` from a previous response with the same filters, "
            "order_by and order_dir. Cursors continue past page 100, so they can "
            "walk the whole catalog; use them only with page=1. Requires "
            "order_by=date_published or citation_count."
        ),
    ),
    include_resources: bool = Query(
        False,
        description=(
            "Include repositories, project pages and Hugging Face artifacts. "
            "Without it those relation fields are null (not requested), not []."
        ),
    ),
    has_code: bool = Query(
        False, description="Only include papers with a linked GitHub repository"
    ),
    has_official_implementation: bool = Query(
        False,
        description=(
            "Only include papers with a catalog-linked official implementation"
        ),
    ),
    has_hf_artifacts: bool = Query(
        False, description="Only include papers with linked Hugging Face artifacts"
    ),
    framework: Optional[str] = Query(
        None, description="Filter by an exact framework name, slug, or ID"
    ),
    repository: Optional[str] = Query(
        None, description="Filter by GitHub owner/name or repository URL"
    ),
    source: Optional[Literal["arxiv", "external"]] = Query(
        None,
        description=(
            "Only include papers from this source: `arxiv` for arXiv papers, "
            "`external` for non-arXiv entries such as model cards, technical "
            "reports and blog posts"
        ),
    ),
    fields: Optional[str] = Query(
        None,
        max_length=1000,
        description=(
            "Comma-separated result fields to return, for example `id,title`. "
            "Other fields are left out of each result; page metadata is kept. "
            "Unknown names return 422 with the allowed fields."
        ),
    ),
    date_range: PaperDateRange = Depends(get_paper_date_range),
) -> PaperListRequest:
    selected_fields = parse_result_fields(fields, Paper)
    if framework is not None and repository is not None:
        raise HTTPException(
            status_code=422,
            detail="framework and repository are mutually exclusive",
        )
    if authors is not None and len(authors) > MAX_AUTHOR_FILTERS:
        raise HTTPException(
            status_code=422,
            detail=f"At most {MAX_AUTHOR_FILTERS} author filters are allowed",
        )
    decoded_cursor = None
    if cursor is not None:
        if order_by not in CURSOR_ORDER_FIELDS:
            raise HTTPException(
                status_code=422,
                detail="cursor requires order_by=date_published or citation_count",
            )
        if page != 1:
            raise HTTPException(
                status_code=422, detail="cursor cannot be combined with page"
            )
        try:
            decoded_cursor = PaperCursor.decode(cursor, order_by, order_dir)
        except InvalidPaperCursorError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    return PaperListRequest(
        query=PaperListQuery(
            page=page,
            page_size=page_size,
            search=search,
            start_date=date_range.start_date,
            end_date=date_range.end_date,
            conference=conference,
            task=task,
            method=method,
            organization=organization,
            authors=authors,
            latest_only=latest_only,
            order_by=order_by,
            order_dir=order_dir,
            include_resources=include_resources,
            has_code=has_code,
            has_official_implementation=has_official_implementation,
            has_hf_artifacts=has_hf_artifacts,
            framework=framework,
            repository=repository,
            source=source,
            cursor=decoded_cursor,
            issue_cursors=True,
        ),
        fields=selected_fields,
    )


def parse_result_fields(
    fields: Optional[str], model: type[BaseModel]
) -> list[str] | None:
    if fields is None:
        return None
    requested = list(
        dict.fromkeys(name.strip() for name in fields.split(",") if name.strip())
    )
    unknown = [name for name in requested if name not in model.model_fields]
    if not requested or unknown:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_fields",
                "message": (
                    f"Unknown fields: {', '.join(unknown)}"
                    if unknown
                    else "fields must name at least one field"
                ),
                "allowed": sorted(model.model_fields),
            },
        )
    return requested


def select_result_fields(response: BaseModel, fields: list[str] | None):
    if fields is None:
        return response
    payload = response.model_dump(mode="json")
    payload["results"] = [
        {name: result[name] for name in fields} for result in payload["results"]
    ]
    return JSONResponse(payload)


def cap_next_page(response):
    if response.next_page is not None and response.next_page > MAX_PAGE:
        response.next_page = None
    return response
