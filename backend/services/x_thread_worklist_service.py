"""Papers that still have no linked X thread, most trending or most cited first."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from backend.models.database import Author, Paper, PaperAuthor, PaperXThread
from backend.models.x_thread_worklist import (
    WorklistSort,
    XThreadWantedPaper,
    XThreadWorklist,
)
from backend.services.x_thread_discovery_service import paper_links, short_name
from backend.utils.urls import get_paper_route_identifier

SITE = "https://paperswithcode.co"
MAX_AUTHORS = 12
MAX_OFFSET = 100_000


def wanted_papers(
    db: Session,
    *,
    today: date,
    days: int,
    limit: int,
    offset: int = 0,
    sort: WorklistSort = "trending",
) -> XThreadWorklist:
    since = today - timedelta(days=days)
    query = select(Paper).where(
        Paper.is_latest_version,
        Paper.source == "arxiv",
        Paper.date_published >= since,
        ~exists().where(PaperXThread.paper_id == Paper.id),
    )
    if sort == "citations":
        query = query.where(Paper.citation_count > 0).order_by(
            Paper.citation_count.desc(), Paper.id.desc()
        )
    else:
        query = query.where(
            or_(Paper.hf_daily_featured_on >= since, Paper.trending_score > 0)
        ).order_by(
            func.coalesce(Paper.trending_score, 0).desc(),
            Paper.hf_daily_featured_on.desc().nullslast(),
            Paper.id.desc(),
        )
    papers = list(db.scalars(query.offset(offset).limit(limit)))
    return XThreadWorklist(
        since=since,
        sort=sort,
        offset=offset,
        next_offset=(
            offset + limit
            if len(papers) == limit and offset + limit <= MAX_OFFSET
            else None
        ),
        papers=[_wanted(db, paper) for paper in papers],
    )


def _wanted(db: Session, paper: Paper) -> XThreadWantedPaper:
    project_pages, repositories = paper_links(db, paper.id)
    return XThreadWantedPaper(
        paper_id=paper.id,
        arxiv_id=paper.arxiv_id,
        title=paper.title,
        short_name=short_name(paper.title),
        published=paper.date_published,
        citation_count=paper.citation_count or 0,
        url=f"{SITE}/paper/{get_paper_route_identifier(paper.source, paper.arxiv_id, paper.id)}",
        arxiv_url=f"https://arxiv.org/abs/{paper.arxiv_id}" if paper.arxiv_id else None,
        authors=ordered_authors(db, paper.id),
        organizations=[organization.name for organization in paper.organizations],
        project_pages=project_pages,
        repositories=repositories,
    )


def ordered_authors(db: Session, paper_id: int) -> list[str]:
    return list(
        db.scalars(
            select(Author.name)
            .join(PaperAuthor, PaperAuthor.author_id == Author.id)
            .where(PaperAuthor.paper_id == paper_id)
            .order_by(PaperAuthor.author_order, PaperAuthor.author_id)
            .limit(MAX_AUTHORS)
        )
    )
