"""Recent trending papers that still have no linked X thread."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from backend.models.database import Paper, PaperXThread
from backend.models.x_thread_worklist import XThreadWantedPaper, XThreadWorklist
from backend.services.x_thread_discovery_service import paper_links, short_name
from backend.utils.urls import get_paper_route_identifier

SITE = "https://paperswithcode.co"
MAX_AUTHORS = 12


def wanted_papers(
    db: Session, *, today: date, days: int, limit: int
) -> XThreadWorklist:
    since = today - timedelta(days=days)
    papers = db.scalars(
        select(Paper)
        .where(
            Paper.is_latest_version,
            Paper.source == "arxiv",
            Paper.date_published >= since,
            or_(Paper.hf_daily_featured_on >= since, Paper.trending_score > 0),
            ~exists().where(PaperXThread.paper_id == Paper.id),
        )
        .order_by(
            func.coalesce(Paper.trending_score, 0).desc(),
            Paper.hf_daily_featured_on.desc().nullslast(),
            Paper.id.desc(),
        )
        .limit(limit)
    )
    return XThreadWorklist(since=since, papers=[_wanted(db, paper) for paper in papers])


def _wanted(db: Session, paper: Paper) -> XThreadWantedPaper:
    project_pages, repositories = paper_links(db, paper.id)
    return XThreadWantedPaper(
        paper_id=paper.id,
        arxiv_id=paper.arxiv_id,
        title=paper.title,
        short_name=short_name(paper.title),
        published=paper.date_published,
        url=f"{SITE}/paper/{get_paper_route_identifier(paper.source, paper.arxiv_id, paper.id)}",
        arxiv_url=f"https://arxiv.org/abs/{paper.arxiv_id}" if paper.arxiv_id else None,
        authors=[author.name for author in paper.authors][:MAX_AUTHORS],
        organizations=[organization.name for organization in paper.organizations],
        project_pages=project_pages,
        repositories=repositories,
    )
