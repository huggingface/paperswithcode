"""Paper filters shared by feeds, search, and trending rankings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from backend.models.database import Paper as DBPaper
from backend.services.paper_implementation_service import (
    HF_ARTIFACTS_EXIST_SQL,
    family_repository_exists_clause,
    family_repository_exists_sql,
    hf_artifacts_exist_clause,
)


PAPER_FILTERS_SQL = f"""(:latest_only = FALSE OR p.is_latest_version)
    AND (CAST(:start_date AS date) IS NULL
         OR p.date_published >= CAST(:start_date AS date))
    AND (CAST(:end_date AS date) IS NULL
         OR p.date_published <= CAST(:end_date AS date))
    AND (:has_code = FALSE OR {family_repository_exists_sql()})
    AND (:has_official_implementation = FALSE
         OR {family_repository_exists_sql(official_only=True)})
    AND (:has_hf_artifacts = FALSE OR {HF_ARTIFACTS_EXIST_SQL})
    AND (CAST(:source AS text) IS NULL OR p.source = :source)"""


@dataclass(frozen=True)
class PaperFilters:
    """Row filters for a paper query.

    ``clauses`` and ``apply`` serve ORM queries; ``PAPER_FILTERS_SQL`` with
    ``sql_params`` serves raw SQL over a paper aliased ``p``.
    """

    latest_only: bool = True
    start_date: date | None = None
    end_date: date | None = None
    has_code: bool = False
    has_official_implementation: bool = False
    has_hf_artifacts: bool = False
    source: str | None = None

    def clauses(self) -> list:
        clauses = []
        if self.latest_only:
            clauses.append(DBPaper.is_latest_version)
        if self.start_date is not None:
            clauses.append(DBPaper.date_published >= self.start_date)
        if self.end_date is not None:
            clauses.append(DBPaper.date_published <= self.end_date)
        if self.has_code:
            clauses.append(family_repository_exists_clause())
        if self.has_official_implementation:
            clauses.append(family_repository_exists_clause(official_only=True))
        if self.has_hf_artifacts:
            clauses.append(hf_artifacts_exist_clause())
        if self.source is not None:
            clauses.append(DBPaper.source == self.source)
        return clauses

    def apply(self, query):
        clauses = self.clauses()
        return query.filter(*clauses) if clauses else query

    def sql_params(self) -> dict:
        return {
            "latest_only": self.latest_only,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "has_code": self.has_code,
            "has_official_implementation": self.has_official_implementation,
            "has_hf_artifacts": self.has_hf_artifacts,
            "source": self.source,
        }

    def date_range(self) -> PaperFilters:
        return PaperFilters(
            latest_only=False, start_date=self.start_date, end_date=self.end_date
        )
