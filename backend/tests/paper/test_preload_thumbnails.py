"""Tests for the preload_thumbnails cron job (visible priority + validity filter)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

WORKFLOWS_SCRIPTS_PATH = Path(__file__).resolve().parents[3] / ".github" / "workflows"
if str(WORKFLOWS_SCRIPTS_PATH) not in sys.path:
    sys.path.insert(0, str(WORKFLOWS_SCRIPTS_PATH))


def _make_job(
    *,
    priority: str = "visible",
    limit=None,
    citation_top: int = 1000,
    trending_top: int = 500,
    newest_top: int = 300,
    per_task: int = 20,
    per_method: int = 20,
    missing_only: bool = True,
    cache_dir: Path | None = None,
):
    """Construct a ThumbnailPreloadJob without going through __init__'s settings."""
    from scripts.daily.preload_thumbnails import ThumbnailPreloadJob

    job = ThumbnailPreloadJob.__new__(ThumbnailPreloadJob)
    job.logger = MagicMock()
    job.settings = MagicMock(thumbnail_storage_backend="local")
    job.priority = priority
    job.limit = limit
    job.batch_size = 50
    job.recent_days = None
    job.per_task = per_task
    job.per_method = per_method
    job.trending_max_age_days = 180
    job.citation_top = citation_top
    job.trending_top = trending_top
    job.newest_top = newest_top
    job.after_id = None
    job.before_id = None
    job.shard = None
    job.missing_only = missing_only
    job.trust_local_cache = True
    job.max_failures = None
    job.dry_run = True
    job.refresh_existing = False
    job.request_delay_seconds = 0.0
    job.max_runtime_seconds = None
    job.stopped_at_runtime_budget = False
    job.candidates_seen = 0
    job.already_cached = 0
    job.generated = 0
    job.would_generate = 0
    job.failures = 0
    job.unavailable = 0

    if cache_dir is not None:
        job._local_cache_dir = lambda: cache_dir  # type: ignore[method-assign]
    return job


def test_iter_visible_dedups_paper_ids_citation_first():
    from scripts.daily.preload_thumbnails import Candidate

    job = _make_job()

    job._iter_citation_top = lambda session: iter(
        [Candidate(1, "1234.5678", "v1"), Candidate(2, "2345.6789", "v2")]
    )
    job._iter_trending = lambda session, limit_override=None: iter(
        [Candidate(2, "2345.6789", "v2"), Candidate(3, "3456.7890", "v1")]
    )
    job._iter_newest_top = lambda session, limit_override=None: iter(
        [Candidate(3, "3456.7890", "v1"), Candidate(5, "5678.9012", "v1")]
    )
    job._iter_task_top = lambda session: iter(
        [Candidate(1, "1234.5678", "v1"), Candidate(4, "4567.8901", "v3")]
    )
    job._iter_method_top = lambda session: iter(
        [Candidate(4, "4567.8901", "v3"), Candidate(6, "6789.0123", "v1")]
    )

    result = [
        (candidate.paper_id, candidate.arxiv_id, candidate.version)
        for candidate in job._iter_visible(session=None)
    ]

    assert result == [
        (1, "1234.5678", "v1"),
        (2, "2345.6789", "v2"),
        (3, "3456.7890", "v1"),
        (5, "5678.9012", "v1"),
        (4, "4567.8901", "v3"),
        (6, "6789.0123", "v1"),
    ]


def test_iter_visible_passes_trending_top_to_trending_iterator():
    job = _make_job(trending_top=42)

    job._iter_citation_top = lambda session: iter([])
    captured = {}

    def fake_trending(session, limit_override=None):
        captured["limit_override"] = limit_override
        return iter([])

    job._iter_trending = fake_trending
    job._iter_newest_top = lambda session, limit_override=None: iter([])
    job._iter_task_top = lambda session: iter([])
    job._iter_method_top = lambda session: iter([])

    list(job._iter_visible(session=None))

    assert captured["limit_override"] == 42


def test_collect_candidates_visible_caps_to_limit_after_dedup():
    from scripts.daily.preload_thumbnails import Candidate

    job = _make_job(limit=2, missing_only=False)

    job._iter_citation_top = lambda session: iter(
        [
            Candidate(1, "1.2", "v1"),
            Candidate(2, "2.3", "v1"),
            Candidate(3, "3.4", "v1"),
        ]
    )
    job._iter_trending = lambda session, limit_override=None: iter([])
    job._iter_newest_top = lambda session, limit_override=None: iter([])
    job._iter_task_top = lambda session: iter([])
    job._iter_method_top = lambda session: iter([])

    result = job._collect_candidates(session=None)
    assert len(result) == 2
    assert [candidate.paper_id for candidate in result] == [1, 2]


def _save_jpeg(path: Path, width: int, height: int = 560) -> None:
    from PIL import Image

    Image.new("RGB", (width, height), "white").save(path, "JPEG", quality=85)


def test_missing_only_filter_keeps_invalid_local_thumbnails(tmp_path: Path):
    from scripts.daily.preload_thumbnails import Candidate, build_thumbnail_filename

    job = _make_job(cache_dir=tmp_path)

    valid_filename = build_thumbnail_filename("9999.0001", "v1")
    invalid_filename = build_thumbnail_filename("9999.0002", "v1")
    _save_jpeg(tmp_path / valid_filename, 400)
    _save_jpeg(tmp_path / invalid_filename, 200)

    job._iter_citation_top = lambda session: iter(
        [
            Candidate(10, "9999.0001", "v1"),
            Candidate(11, "9999.0002", "v1"),
            Candidate(12, "9999.0003", "v1"),
        ]
    )
    job._iter_trending = lambda session, limit_override=None: iter([])
    job._iter_newest_top = lambda session, limit_override=None: iter([])
    job._iter_task_top = lambda session: iter([])
    job._iter_method_top = lambda session: iter([])

    result = job._collect_candidates(session=None)
    paper_ids = sorted(candidate.paper_id for candidate in result)

    assert paper_ids == [11, 12]


def test_process_paper_regenerates_when_local_thumbnail_invalid(tmp_path: Path):
    from scripts.daily.preload_thumbnails import (
        Candidate,
        ThumbnailPreloadJob,
        build_thumbnail_filename,
    )

    job = _make_job(cache_dir=tmp_path)
    job.dry_run = False
    job.trust_local_cache = True

    filename = build_thumbnail_filename("8888.0001", "v1")
    invalid_path = tmp_path / filename
    _save_jpeg(invalid_path, 100)

    thumbnail_service = MagicMock()
    thumbnail_service.get_filename.return_value = filename
    thumbnail_service._get_active_cache_path.return_value = invalid_path

    async def fake_generate(arxiv_id, version, force=False):
        captured["force"] = force
        return invalid_path

    captured: dict = {}
    thumbnail_service.generate_thumbnail = fake_generate

    import asyncio

    status = asyncio.run(
        ThumbnailPreloadJob._process_paper(
            job, thumbnail_service, Candidate(1, "8888.0001", "v1")
        )
    )

    assert status == "generated"
    assert captured["force"] is True


def test_iter_group_top_uses_per_group_param_for_method_table():
    job = _make_job(per_method=7)

    captured = {}

    class FakeSession:
        def execute(self, stmt, params):
            captured["sql"] = str(stmt)
            captured["params"] = params

            class _Result:
                @staticmethod
                def fetchall():
                    return []

            return _Result()

    list(
        job._iter_group_top(
            FakeSession(), join_table="paper_methods", per_group=job.per_method
        )
    )

    assert captured["params"] == {"per_group": 7}
    assert "paper_methods" in captured["sql"]
    assert "method_id" in captured["sql"]
    assert "rn_trending" in captured["sql"]
    assert "rn_newest" in captured["sql"]
    assert "rn_citations" in captured["sql"]


def test_iter_group_top_rejects_unknown_join_table():
    import pytest

    job = _make_job()

    with pytest.raises(ValueError):
        list(job._iter_group_top(session=None, join_table="paper_evil", per_group=10))


def test_process_paper_treats_valid_local_thumbnail_as_cached(tmp_path: Path):
    from scripts.daily.preload_thumbnails import (
        Candidate,
        ThumbnailPreloadJob,
        build_thumbnail_filename,
    )

    job = _make_job(cache_dir=tmp_path)
    job.dry_run = False
    job.trust_local_cache = True

    filename = build_thumbnail_filename("8888.0002", "v1")
    valid_path = tmp_path / filename
    _save_jpeg(valid_path, 400)

    thumbnail_service = MagicMock()
    thumbnail_service.get_filename.return_value = filename
    thumbnail_service._get_active_cache_path.return_value = valid_path

    import asyncio

    status = asyncio.run(
        ThumbnailPreloadJob._process_paper(
            job, thumbnail_service, Candidate(1, "8888.0002", "v1")
        )
    )

    assert status == "cached"
    thumbnail_service.generate_thumbnail.assert_not_called()


def test_run_async_tracks_confirmed_unavailable_separately(monkeypatch):
    import asyncio

    from backend.utils.exceptions import ThumbnailUnavailableError
    from scripts.daily.preload_thumbnails import Candidate, ThumbnailPreloadJob

    job = _make_job()
    job.dry_run = False
    job._collect_candidates = lambda session: [Candidate(7, "2402.17012", "v4")]

    async def unavailable(_service, _candidate):
        raise ThumbnailUnavailableError("ArXiv has no PDF")

    job._process_paper = unavailable
    monkeypatch.setattr(
        "scripts.daily.preload_thumbnails.db_manager",
        MagicMock(session_local=lambda: MagicMock()),
    )

    asyncio.run(ThumbnailPreloadJob._run_async(job))

    assert job.unavailable == 1
    assert job.failures == 0


def test_run_async_stops_at_runtime_budget_and_leaves_rest_for_next_run(
    monkeypatch,
):
    import asyncio

    from scripts.daily.preload_thumbnails import Candidate, ThumbnailPreloadJob

    job = _make_job()
    job.dry_run = False
    job.max_runtime_seconds = 10
    job._collect_candidates = lambda session: [
        Candidate(paper_id, f"2402.{paper_id:05d}", "v1") for paper_id in range(5)
    ]
    clock = iter([0, 0, 4, 8, 12, 16])
    monkeypatch.setattr(
        "scripts.daily.preload_thumbnails.time.time", lambda: next(clock)
    )
    processed = []

    async def generate(_service, candidate):
        processed.append(candidate.paper_id)
        return "generated"

    job._process_paper = generate
    monkeypatch.setattr(
        "scripts.daily.preload_thumbnails.db_manager",
        MagicMock(session_local=lambda: MagicMock()),
    )

    asyncio.run(ThumbnailPreloadJob._run_async(job))

    assert processed == [0, 1, 2]
    assert job.generated == 3
    assert job.candidates_seen == 3
    assert job.stopped_at_runtime_budget is True


def test_process_paper_passes_title_and_pdf_url_for_external_papers(tmp_path: Path):
    from scripts.daily.preload_thumbnails import Candidate, ThumbnailPreloadJob

    job = _make_job(cache_dir=tmp_path)
    job.dry_run = False
    job._persist_external_thumbnail_url = MagicMock()
    job._artwork_agent_owns = MagicMock(return_value=False)

    thumbnail_service = MagicMock()
    thumbnail_service._get_active_cache_path.return_value = tmp_path / "missing.jpg"
    thumbnail_service._bucket_thumbnail_exists.return_value = False
    captured: dict = {}

    async def fake_generate(paper_id, source_url, **kwargs):
        captured.update(kwargs)
        return tmp_path / "external_7.jpg"

    thumbnail_service.generate_external_thumbnail = fake_generate

    import asyncio

    status = asyncio.run(
        ThumbnailPreloadJob._process_paper(
            job,
            thumbnail_service,
            Candidate(
                7,
                None,
                "external",
                source_url="https://www.isca-archive.org/x/paper.html",
                title="A Speech Paper",
                pdf_url="https://www.isca-archive.org/x/paper.pdf",
            ),
        )
    )

    assert status == "generated"
    assert captured["title"] == "A Speech Paper"
    assert captured["pdf_url"] == "https://www.isca-archive.org/x/paper.pdf"
    job._artwork_agent_owns.assert_called_once_with(7)


def test_process_paper_leaves_papers_an_artwork_agent_owns(tmp_path: Path):
    from scripts.daily.preload_thumbnails import Candidate, ThumbnailPreloadJob

    job = _make_job(cache_dir=tmp_path)
    job.dry_run = False
    job._artwork_agent_owns = MagicMock(return_value=True)
    thumbnail_service = MagicMock()

    import asyncio

    status = asyncio.run(
        ThumbnailPreloadJob._process_paper(
            job,
            thumbnail_service,
            Candidate(7, None, "external", source_url="https://openreview.net/x"),
        )
    )

    assert status == "agent"
    thumbnail_service.generate_external_thumbnail.assert_not_called()


def test_iter_trending_ranks_this_week_first_then_all_time(monkeypatch):
    from datetime import date, datetime, timedelta, timezone

    from sqlalchemy import create_engine
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    from backend.models.database import Paper
    from backend.services.papers.service import PaperService

    @compiles(JSONB, "sqlite")
    def _jsonb(_type, _compiler, **_kwargs):
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _array(_type, _compiler, **_kwargs):
        return "JSON"

    engine = create_engine("sqlite://", poolclass=StaticPool)
    Paper.__table__.create(engine)
    calls = []

    def fake_trending_paper_ids(
        self, limit, published_after=None, published_before=None
    ):
        calls.append((limit, published_after, published_before))
        if published_before is not None:
            return [4, 2, 1]
        return [3, 1, 5]

    monkeypatch.setattr(PaperService, "trending_paper_ids", fake_trending_paper_ids)

    with Session(engine) as session:
        session.add_all(
            [
                Paper(
                    id=1,
                    arxiv_id="2611.00001",
                    source="arxiv",
                    version="v2",
                    is_latest_version=True,
                    title="X-only trending paper",
                ),
                Paper(
                    id=2,
                    source="external",
                    source_url="https://example.com/release",
                    conference_url_pdf="https://example.com/release.pdf",
                    is_latest_version=True,
                    title="External release",
                ),
                Paper(
                    id=3,
                    arxiv_id="2512.00003",
                    source="arxiv",
                    version=None,
                    is_latest_version=True,
                    title="GitHub trending paper",
                ),
                Paper(
                    id=4,
                    arxiv_id="2611.00004",
                    source="arxiv",
                    version="v1",
                    is_latest_version=True,
                    title="New paper trending this week",
                ),
                Paper(
                    id=5,
                    source="external",
                    source_url="https://example.com/other",
                    thumbnail_url="/api/thumbnails/custom/external_5_abc.jpg",
                    is_latest_version=True,
                    title="External release with a thumbnail",
                ),
            ]
        )
        session.commit()

        job = _make_job(priority="trending")
        job.trending_max_age_days = None
        candidates = list(job._iter_trending(session, limit_override=10))
        job.trending_max_age_days = 30
        list(job._iter_trending(session, limit_override=5))

    today = datetime.now(timezone.utc).date()
    assert [(c.paper_id, c.arxiv_id, c.version) for c in candidates] == [
        (4, "2611.00004", "v1"),
        (2, None, "external"),
        (1, "2611.00001", "v2"),
        (3, "2512.00003", "v1"),
    ]
    external = candidates[1]
    assert external.source_url == "https://example.com/release"
    assert external.title == "External release"
    assert external.pdf_url == "https://example.com/release.pdf"
    assert calls == [
        (10, today - timedelta(days=6), today),
        (10, None, None),
        (5, today - timedelta(days=6), today),
        (5, date.today() - timedelta(days=30), None),
    ]


def test_missing_only_filter_keeps_external_trending_papers(tmp_path: Path):
    from scripts.daily.preload_thumbnails import Candidate

    (tmp_path / "external_2.jpg").write_bytes(b"not a jpeg")
    job = _make_job(priority="trending", cache_dir=tmp_path)
    job._local_thumbnail_is_valid = lambda filename: True  # type: ignore[method-assign]
    external = Candidate(
        paper_id=2,
        arxiv_id=None,
        version="external",
        source_url="https://example.com/release",
    )
    job._iter_trending = lambda session, limit_override=None: iter(
        [Candidate(1, "2611.00001", "v1"), external]
    )

    assert job._collect_candidates(MagicMock()) == [external]
