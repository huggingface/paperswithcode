"""Citation refresh selection, orchestration, and persistence."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from backend.models.database import Paper as DBPaper
from backend.services.semantic_scholar_service import SemanticScholarService
from backend.utils.exceptions import DatabaseError


RECENT_PAPER_DAYS = 365
MIN_SHARED_AUTHORS = 0.5
NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def _surnames(names: list[str]) -> Counter[str]:
    surnames: Counter[str] = Counter()
    for name in names:
        ascii_name = (
            unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
        )
        words = re.findall(r"[a-z]+", ascii_name.lower())
        while len(words) > 1 and words[-1] in NAME_SUFFIXES:
            words.pop()
        if words:
            surnames[words[-1]] += 1
    return surnames


def is_retitled_paper(
    arxiv_id: str, authors: list[str], candidate: dict[str, Any]
) -> bool:
    """Whether a Semantic Scholar record is this paper under another title.

    The record must carry the same arXiv ID and share at least half of the
    shorter author list, compared by surname.
    """
    if (candidate.get("externalIds") or {}).get("ArXiv") != arxiv_id:
        return False
    ours = _surnames(authors)
    theirs = _surnames(
        [author.get("name") or "" for author in candidate.get("authors") or []]
    )
    if not ours or not theirs:
        return False
    shared = (ours & theirs).total()
    return shared / min(ours.total(), theirs.total()) >= MIN_SHARED_AUTHORS


class PaperCitationRefreshService:
    """Own Semantic Scholar refresh workflows shared by HTTP and cron callers."""

    def __init__(self, db: Session):
        self.db = db

    async def update_citation_counts(self, limit: int = 100) -> dict[str, Any]:
        """Refresh a bounded batch and return the public endpoint result."""
        updated_count = await SemanticScholarService(
            self.db
        ).batch_update_citation_counts(limit)
        return {
            "updated_count": updated_count,
            "limit": limit,
            "status": "completed",
        }

    def count_pending(self, threshold_days: int = 7) -> int:
        """Return the number of ArXiv papers whose citations need refreshing."""
        try:
            threshold_date = datetime.now() - timedelta(  # noqa: DTZ005
                days=threshold_days
            )
            return (
                self.db.query(DBPaper)
                .filter(DBPaper.is_latest_version)
                .filter(DBPaper.arxiv_id.is_not(None))
                .filter(
                    or_(
                        DBPaper.citation_updated_at.is_(None),
                        DBPaper.citation_updated_at < threshold_date,
                    )
                )
                .count()
            )
        except SQLAlchemyError as error:
            raise DatabaseError(
                f"Error counting papers needing citation updates: {error}"
            )

    def count_refreshable(self) -> int:
        """Return every ArXiv paper the hourly refresh cycles through."""
        return (
            self.db.query(DBPaper)
            .filter(DBPaper.is_latest_version)
            .filter(DBPaper.arxiv_id.is_not(None))
            .count()
        )

    def refresh_ahead_chunk(
        self, limit: int, threshold_days: int = 7
    ) -> list[dict[str, Any]]:
        """Return not-yet-due papers whose citations were refreshed longest ago.

        Refreshing them early in quiet hours spreads a weekly wave of papers
        refreshed on the same days across the whole cycle.
        """
        threshold_date = datetime.now() - timedelta(  # noqa: DTZ005
            days=threshold_days
        )
        papers = (
            self.db.query(DBPaper)
            .options(selectinload(DBPaper.authors))
            .filter(DBPaper.is_latest_version)
            .filter(DBPaper.arxiv_id.is_not(None))
            .filter(DBPaper.citation_updated_at >= threshold_date)
            .order_by(DBPaper.citation_updated_at.asc(), DBPaper.id.asc())
            .limit(limit)
            .all()
        )
        return [self._pending_projection(paper) for paper in papers]

    def pending_chunk(
        self, offset: int, limit: int, threshold_days: int = 7
    ) -> list[dict[str, Any]]:
        """Return one priority-ordered projection for the hourly refresh job."""
        try:
            threshold_date = datetime.now() - timedelta(  # noqa: DTZ005
                days=threshold_days
            )
            recent_cutoff = (
                datetime.now() - timedelta(days=RECENT_PAPER_DAYS)  # noqa: DTZ005
            ).date()
            priority_order = case(
                (DBPaper.citation_updated_at.is_(None), 0),
                (DBPaper.date_published >= recent_cutoff, 1),
                else_=2,
            )
            papers = (
                self.db.query(DBPaper)
                .options(selectinload(DBPaper.authors))
                .filter(DBPaper.is_latest_version)
                .filter(DBPaper.arxiv_id.is_not(None))
                .filter(
                    or_(
                        DBPaper.citation_updated_at.is_(None),
                        DBPaper.citation_updated_at < threshold_date,
                    )
                )
                .order_by(
                    priority_order,
                    DBPaper.citation_updated_at.asc().nullsfirst(),
                    DBPaper.id.asc(),
                )
                .offset(offset)
                .limit(limit)
                .all()
            )
            return [self._pending_projection(paper) for paper in papers]
        except SQLAlchemyError as error:
            raise DatabaseError(
                f"Error fetching papers chunk for citation updates: {error}"
            )

    @staticmethod
    def _pending_projection(paper: DBPaper) -> dict[str, Any]:
        return {
            "id": paper.id,
            "arxiv_id": paper.arxiv_id,
            "title": paper.title,
            "authors": [author.name for author in paper.authors],
            "citation_count": paper.citation_count or 0,
            "citation_updated_at": paper.citation_updated_at,
            "date_published": paper.date_published,
            "priority_type": (
                "NEVER_UPDATED"
                if paper.citation_updated_at is None
                else ("ZERO_CITATIONS" if paper.citation_count == 0 else "REFRESH")
            ),
        }

    def update_batch(self, citation_updates: list[dict[str, Any]]) -> dict[str, int]:
        """Persist a batch of Semantic Scholar results in one transaction."""
        try:
            stats = {"updated": 0, "failed": 0}
            for update in citation_updates:
                paper = (
                    self.db.query(DBPaper)
                    .filter(DBPaper.id == update["paper_id"])
                    .first()
                )
                if paper is None:
                    stats["failed"] += 1
                    continue

                if update.get("success", True) and update.get("semantic_scholar_id"):
                    paper.citation_count = update["citation_count"]
                    paper.semantic_scholar_id = update["semantic_scholar_id"]
                    stats["updated"] += 1
                else:
                    stats["failed"] += 1

                paper.citation_updated_at = func.now()
                paper.updated_at = func.now()

            self.db.commit()
            return stats
        except SQLAlchemyError as error:
            self.db.rollback()
            raise DatabaseError(f"Error updating citation counts batch: {error}")

    def statistics(self) -> dict[str, Any]:
        """Return aggregate citation-refresh coverage statistics."""
        try:
            latest_papers = self.db.query(DBPaper).filter(DBPaper.is_latest_version)
            total_papers = latest_papers.count()
            papers_processed = latest_papers.filter(
                DBPaper.citation_updated_at.is_not(None)
            ).count()
            papers_with_citations = latest_papers.filter(
                DBPaper.citation_count > 0
            ).count()

            return {
                "total_papers": total_papers,
                "papers_processed": papers_processed,
                "papers_with_citations": papers_with_citations,
                "processed_percentage": round(
                    papers_processed / total_papers * 100 if total_papers else 0, 1
                ),
                "citations_percentage": round(
                    papers_with_citations / total_papers * 100 if total_papers else 0,
                    1,
                ),
            }
        except SQLAlchemyError as error:
            raise DatabaseError(f"Error getting citation statistics: {error}")
