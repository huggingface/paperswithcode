"""Resolve a public paper route identifier to its canonical database row."""

from sqlalchemy.orm import Session

from backend.models.database import Paper as DBPaper
from backend.utils.exceptions import PaperNotFoundError
from backend.utils.urls import normalize_paper_route_identifier, validate_arxiv_id


def resolve_paper_row(db: Session, identifier: str) -> DBPaper:
    """Follow the ``/papers/{paper_id}`` rules: latest arXiv version first,
    then a numeric ID, following merge redirects."""
    from backend.database.paper_merge import lookup_paper_merge_redirect

    identifier = normalize_paper_route_identifier(identifier)
    if validate_arxiv_id(identifier):
        paper = (
            db.query(DBPaper)
            .filter(DBPaper.arxiv_id == identifier, DBPaper.is_latest_version)
            .first()
        )
        if paper is not None:
            return paper
    try:
        paper_id = int(identifier)
    except (TypeError, ValueError):
        raise PaperNotFoundError(f"No paper found for identifier '{identifier}'")
    redirect = lookup_paper_merge_redirect(db, paper_id)
    if redirect:
        return resolve_paper_row(db, redirect)
    paper = db.query(DBPaper).filter(DBPaper.id == paper_id).first()
    if paper is None:
        raise PaperNotFoundError(f"Paper with ID {paper_id} not found")
    return paper
