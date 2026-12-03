from datetime import date

from sqlalchemy.dialects import postgresql

from backend.services.papers.filters import PAPER_FILTERS_SQL, PaperFilters
from backend.services.papers.service import PaperService


def _sql(filters: PaperFilters) -> list[str]:
    return [
        str(clause.compile(dialect=postgresql.dialect()))
        for clause in filters.clauses()
    ]


def test_default_filters_keep_only_latest_versions():
    assert _sql(PaperFilters()) == ["papers.is_latest_version"]
    assert PaperFilters(latest_only=False).clauses() == []


def test_every_filter_adds_one_clause():
    filters = PaperFilters(
        start_date=date(2026, 1, 1),
        end_date=date(2026, 2, 1),
        has_code=True,
        has_official_implementation=True,
        has_hf_artifacts=True,
        source="arxiv",
    )
    clauses = _sql(filters)
    assert len(clauses) == 7
    assert "papers.date_published >= %(date_published_1)s" in clauses
    assert "papers.date_published <= %(date_published_1)s" in clauses
    assert "papers.source = %(source_1)s" in clauses
    assert sum("is_official" in clause for clause in clauses) == 1


def test_sql_params_bind_every_placeholder_in_the_fragment():
    params = PaperFilters(has_code=True, source="external").sql_params()
    for name in params:
        assert f":{name}" in PAPER_FILTERS_SQL
    assert params["has_code"] is True
    assert params["latest_only"] is True
    assert params["source"] == "external"


def test_date_range_drops_every_other_filter():
    filters = PaperFilters(
        start_date=date(2026, 1, 1), has_code=True, source="arxiv"
    ).date_range()
    assert filters == PaperFilters(latest_only=False, start_date=date(2026, 1, 1))


def test_both_trending_rankings_share_the_filter_fragment():
    service = PaperService(None)
    for mode in ("github", "composite"):
        sql, params = service._build_trending_query(
            mode, None, None, PaperFilters(has_hf_artifacts=True), 1, 10
        )
        assert PAPER_FILTERS_SQL in str(sql)
        assert params["has_hf_artifacts"] is True
