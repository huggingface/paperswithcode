"""Convert paper rows into API models: cards, details, and summaries."""

import re
from typing import Dict, Optional, Sequence

from sqlalchemy.orm import Session

from backend.models.database import Paper as DBPaper
from backend.models.papers import HfArtifactSummary, Paper, PaperSummary
from backend.services.paper_relation_loader import PaperRelationLoader, PaperRelations
from backend.services.paper_seo_service import build_paper_seo_document
from backend.services.paper_thumbnails.service import (
    ThumbnailService,
    build_custom_thumbnail_url,
    build_external_thumbnail_filename,
    build_thumbnail_filename,
    build_thumbnail_url,
)
from backend.utils.exceptions import ThumbnailGenerationError
from backend.utils.urls import (
    get_paper_abs_url,
    get_paper_pdf_url,
    get_paper_route_identifier,
)


_HF_KIND_TO_PATH = {"model": "models", "dataset": "datasets", "space": "spaces"}


def build_hf_artifact_summary(
    db_paper: DBPaper,
    junction_counts: Dict[str, int],
) -> Optional[HfArtifactSummary]:
    """
    Build the compact HF artifact summary used by feed cards.

    Counts combine the normalized junction-table artifacts (populated by the
    HF cron, authoritative for ArXiv papers) with any explicit URL arrays on
    the paper (used by `source='external'` rows). The winning category is the
    most populated kind, with a deterministic tie-break: model > dataset >
    space.
    """
    explicit = {
        "model": db_paper.hf_models or [],
        "dataset": db_paper.hf_datasets or [],
        "space": db_paper.hf_spaces or [],
    }
    counts = {
        kind: max(junction_counts.get(kind, 0), len(explicit[kind]))
        for kind in ("model", "dataset", "space")
    }

    if not any(counts.values()):
        return None

    best_kind = max(
        ("model", "dataset", "space"),
        key=lambda kind: counts[kind],
    )
    best_count = counts[best_kind]

    path = _HF_KIND_TO_PATH[best_kind]
    if db_paper.arxiv_id:
        if best_kind == "space":
            canonical = re.sub(r"v\d+$", "", db_paper.arxiv_id.strip())
            best_url = f"https://huggingface.co/papers/{canonical}"
        else:
            best_url = f"https://huggingface.co/{path}?other=arxiv:{db_paper.arxiv_id}"
    else:
        best_url = explicit[best_kind][0] if explicit[best_kind] else None

    return HfArtifactSummary(
        model_count=counts["model"],
        dataset_count=counts["dataset"],
        space_count=counts["space"],
        best_kind=best_kind,
        best_count=best_count,
        best_url=best_url,
    )


class PaperPresenter:
    def __init__(self, db: Session):
        self.db = db
        self._thumbnail_service: Optional[ThumbnailService] = None

    def thumbnails(self) -> ThumbnailService:
        if self._thumbnail_service is None:
            self._thumbnail_service = ThumbnailService()
        return self._thumbnail_service

    def resolve_thumbnail_url(self, db_paper: DBPaper) -> Optional[str]:
        """Return the public thumbnail URL for a paper row."""
        if db_paper.thumbnail_url:
            return db_paper.thumbnail_url
        if db_paper.source == "arxiv" and db_paper.arxiv_id:
            filename = build_thumbnail_filename(
                db_paper.arxiv_id, db_paper.version or "v1"
            )
            thumbnail_service = self.thumbnails()
            try:
                thumbnail_path = thumbnail_service.get_local_thumbnail_path(filename)
            except ThumbnailGenerationError:
                return None
            if thumbnail_path:
                return build_thumbnail_url(filename)
        if db_paper.source == "external":
            filename = build_external_thumbnail_filename(db_paper.id)
            if self.thumbnails().get_local_custom_thumbnail_path(filename):
                return build_custom_thumbnail_url(filename)
        return None

    def hydrate_cards(
        self,
        db_papers: Sequence[DBPaper],
        *,
        include_resources: bool = False,
        repository_limit: int | None = None,
    ) -> list[Paper]:
        """Hydrate paper rows with the relations rendered by card surfaces."""
        papers = list(db_papers)
        paper_ids = [paper.id for paper in papers]
        loader = PaperRelationLoader(self.db)
        relations = loader.load_cards(paper_ids)
        if include_resources:
            loader.load_resources(paper_ids, relations, repository_limit)
        return [self._to_api_paper(paper, relations) for paper in papers]

    def hydrate_details(
        self,
        db_papers: Sequence[DBPaper],
        *,
        include_resources: bool = False,
    ) -> list[Paper]:
        """Hydrate paper rows with card and detail-only relations."""
        papers = list(db_papers)
        paper_ids = [paper.id for paper in papers]
        loader = PaperRelationLoader(self.db)
        relations = loader.load_details(paper_ids)
        if include_resources:
            loader.load_resources(paper_ids, relations)
            loader.load_linked_hf_artifacts(paper_ids, relations)
        hydrated = [self._to_api_paper(paper, relations) for paper in papers]
        for paper in hydrated:
            route_identifier = get_paper_route_identifier(
                paper.source, paper.arxiv_id, int(paper.id)
            )
            paper.page_title = build_paper_seo_document(
                paper, route_identifier
            ).search_title
        return hydrated

    def _to_api_paper(
        self,
        db_paper: DBPaper,
        relations: PaperRelations,
    ) -> Paper:
        """Convert one database paper using an already-loaded projection."""
        authors = relations.authors.get(db_paper.id, [])
        author_links = relations.author_links.get(db_paper.id, [])

        url_abs = get_paper_abs_url(
            db_paper.source,
            db_paper.arxiv_id,
            db_paper.version,
            db_paper.source_url,
        )
        url_pdf = get_paper_pdf_url(
            db_paper.source, db_paper.arxiv_id, db_paper.version
        )

        thumbnail_url = self.resolve_thumbnail_url(db_paper)

        tasks = relations.tasks.get(db_paper.id) or None
        methods = relations.methods.get(db_paper.id) or None
        introduced_benchmarks = relations.introduced_benchmarks.get(db_paper.id) or None
        introduced_frameworks = relations.introduced_frameworks.get(db_paper.id) or None
        predecessor_papers = relations.predecessor_papers.get(db_paper.id) or None
        successor_papers = relations.successor_papers.get(db_paper.id) or None
        organizations = relations.organizations.get(db_paper.id) or None
        leaderboard_ranks = relations.leaderboard_ranks.get(db_paper.id) or None
        linked_conference = relations.conferences.get(db_paper.id)
        hf_artifact_summary = build_hf_artifact_summary(
            db_paper,
            relations.hf_artifact_counts.get(db_paper.id) or {},
        )
        repositories = relations.repositories.get(db_paper.id) or None
        has_official_implementation, code_repository_count = (
            relations.repository_coverage.get(db_paper.id, (False, 0))
        )
        project_pages = relations.project_pages.get(db_paper.id) or None
        x_threads = relations.x_threads.get(db_paper.id) or None

        paper_data = {
            "id": str(db_paper.id),
            "arxiv_id": db_paper.arxiv_id,
            "source": db_paper.source,
            "source_url": db_paper.source_url,
            "url_abs": url_abs,
            "url_pdf": url_pdf,
            "thumbnail_url": thumbnail_url,
            "title": db_paper.title,
            "abstract": db_paper.abstract or "",
            "authors": authors,
            "author_links": author_links,
            "published": db_paper.date_published,
            "conference": db_paper.conference,
            "conference_url_abs": db_paper.conference_url_abs,
            "conference_url_pdf": db_paper.conference_url_pdf,
            "proceeding": db_paper.proceeding,
            "conference_slug": linked_conference.slug if linked_conference else None,
            "conference_name": linked_conference.name if linked_conference else None,
            "version": db_paper.version,
            "is_latest_version": db_paper.is_latest_version,
            "citation_count": db_paper.citation_count,
            "semantic_scholar_id": db_paper.semantic_scholar_id,
            "citation_updated_at": db_paper.citation_updated_at,
            "primary_category": db_paper.primary_category,
            "all_categories": db_paper.all_categories or [],
            "urls_extracted": db_paper.urls_extracted,
            "tldr": db_paper.tldr,
            "suggested_questions": relations.suggested_questions.get(db_paper.id),
            "evaluated_benchmarks": relations.evaluated_benchmarks.get(db_paper.id),
            "abstract_mentions": relations.abstract_mentions.get(db_paper.id),
            "num_pages": db_paper.num_pages,
            "document_type": db_paper.document_type,
            "hf_models": db_paper.hf_models or [],
            "hf_datasets": db_paper.hf_datasets or [],
            "hf_spaces": db_paper.hf_spaces or [],
            "hf_artifact_summary": hf_artifact_summary,
            "linked_hf_artifacts": relations.linked_hf_artifacts.get(db_paper.id),
            "has_official_implementation": has_official_implementation,
            "code_repository_count": code_repository_count,
            "repositories": repositories,
            "project_pages": project_pages,
            "x_threads": x_threads,
            "tasks": tasks,
            "methods": methods,
            "introduced_benchmarks": introduced_benchmarks,
            "introduced_frameworks": introduced_frameworks,
            "predecessor_papers": predecessor_papers,
            "successor_papers": successor_papers,
            "organizations": organizations,
            "leaderboard_ranks": leaderboard_ranks,
        }

        return Paper(**paper_data)

    def _to_api_paper_summary(
        self,
        db_paper: DBPaper,
        relations: PaperRelations,
    ) -> PaperSummary:
        """Convert one database paper using an already-loaded card projection."""
        url_abs = get_paper_abs_url(
            db_paper.source,
            db_paper.arxiv_id,
            db_paper.version,
            db_paper.source_url,
        )

        thumbnail_url = self.resolve_thumbnail_url(db_paper)
        has_official_implementation, code_repository_count = (
            relations.repository_coverage.get(db_paper.id, (False, 0))
        )

        return PaperSummary(
            id=str(db_paper.id),
            title=db_paper.title,
            arxiv_id=db_paper.arxiv_id,
            source=db_paper.source,
            source_url=db_paper.source_url,
            authors=relations.authors.get(db_paper.id, []),
            published=db_paper.date_published,
            url_abs=url_abs,
            citation_count=db_paper.citation_count,
            thumbnail_url=thumbnail_url,
            has_official_implementation=has_official_implementation,
            code_repository_count=code_repository_count,
        )

    def summaries(self, db_papers: Sequence[DBPaper]) -> list[PaperSummary]:
        """Hydrate lightweight paper summaries in a bounded relation batch."""
        papers = list(db_papers)
        relations = PaperRelationLoader(self.db).load_cards(
            [paper.id for paper in papers]
        )
        return [self._to_api_paper_summary(paper, relations) for paper in papers]
