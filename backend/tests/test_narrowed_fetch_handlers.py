import asyncio
from unittest.mock import Mock

import aiohttp
import httpx
import psycopg2
import pytest
from fastapi import HTTPException

import backend.services.cron.evidence as cron_evidence
import backend.utils.paper_utils as paper_utils
from backend.routers import thumbnails as thumbnails_router
from backend.services.arxiv_service import ArxivService
from backend.services.cron.log_parser import get_cron_job_status
from backend.services.paper_thumbnails.service import is_thumbnail_valid
from backend.utils.exceptions import ThumbnailGenerationError
from backend.utils.github_utils import parse_github_url


def test_unparseable_github_url_has_no_owner():
    assert parse_github_url("https://[::1") == (None, None)


def _thumbnail_service(error: Exception) -> Mock:
    service = Mock()
    service.get_local_thumbnail_path.side_effect = error
    service.get_existing_custom_thumbnail_path.side_effect = error
    return service


@pytest.mark.parametrize(
    "error",
    [ThumbnailGenerationError("Invalid thumbnail filename"), OSError("too long")],
)
def test_unservable_thumbnail_is_missing(error):
    with pytest.raises(HTTPException) as raised:
        thumbnails_router.serve_thumbnail("x", _thumbnail_service(error))
    assert raised.value.status_code == 404


@pytest.mark.parametrize(
    "error",
    [ThumbnailGenerationError("Invalid"), httpx.ConnectError("bucket down")],
)
def test_unservable_custom_thumbnail_is_missing(error):
    with pytest.raises(HTTPException) as raised:
        thumbnails_router.serve_custom_thumbnail("x.jpg", _thumbnail_service(error))
    assert raised.value.status_code == 404


@pytest.mark.parametrize(
    "serve",
    [thumbnails_router.serve_thumbnail, thumbnails_router.serve_custom_thumbnail],
)
def test_thumbnail_serving_bugs_propagate(serve):
    with pytest.raises(TypeError):
        serve("x.jpg", _thumbnail_service(TypeError("bug")))


def test_corrupt_thumbnail_is_invalid(tmp_path):
    path = tmp_path / "broken.jpg"
    path.write_bytes(b"not a jpeg")

    assert is_thumbnail_valid(path) is False


def _arxiv_with_request_error(monkeypatch, error):
    service = ArxivService()

    async def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(service, "_make_request", fail)
    return service


def test_arxiv_transport_failure_is_temporary(monkeypatch):
    service = _arxiv_with_request_error(monkeypatch, httpx.ConnectError("down"))

    metadata = asyncio.run(service.get_paper_metadata("2401.00001"))

    assert metadata.success is False
    assert metadata.error_type == "temporary_failure"


def test_arxiv_metadata_bugs_propagate(monkeypatch):
    service = _arxiv_with_request_error(monkeypatch, TypeError("bug"))

    with pytest.raises(TypeError):
        asyncio.run(service.get_paper_metadata("2401.00001"))


def _daily_papers_session(error):
    class FailingSession:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        def get(self, *_args, **_kwargs):
            raise error

    return FailingSession


def test_daily_papers_transport_errors_degrade(monkeypatch):
    monkeypatch.setattr(
        paper_utils.aiohttp,
        "ClientSession",
        _daily_papers_session(aiohttp.ClientConnectionError("down")),
    )

    urls = asyncio.run(
        paper_utils.get_github_and_project_page_urls_from_daily_papers("2401.00001")
    )

    assert urls == ("", "")


def test_daily_papers_bugs_propagate(monkeypatch):
    monkeypatch.setattr(
        paper_utils.aiohttp, "ClientSession", _daily_papers_session(TypeError("bug"))
    )

    with pytest.raises(TypeError):
        asyncio.run(
            paper_utils.get_github_and_project_page_urls_from_daily_papers("2401.00001")
        )


def test_unreadable_cron_log_reports_error(tmp_path):
    (tmp_path / "job_20261201.log").mkdir()

    status = get_cron_job_status("job", "20261201", logs_dir=tmp_path)

    assert status["error"].startswith("Failed to parse log file:")


class _Cursor:
    def __init__(self, error):
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, _query, _params=None):
        raise self.error


class _Connection:
    def __init__(self, error):
        self.error = error
        self.autocommit = False

    def cursor(self, **_kwargs):
        return _Cursor(self.error)

    def close(self):
        pass


def _freshness_job():
    job = Mock()
    job.id = "job"
    job.enablement_operator = None
    job.db_freshness_query = "SELECT max(updated_at) AS last_write FROM papers"
    return job


def test_failed_freshness_query_is_reported(monkeypatch):
    monkeypatch.setattr(
        cron_evidence.psycopg2,
        "connect",
        lambda **_kwargs: _Connection(psycopg2.OperationalError("timeout")),
    )

    results = cron_evidence.fetch_db_freshness_batch([_freshness_job()])

    assert results["job"] == {"freshness_error": "database freshness request timed out"}


def test_freshness_collection_bugs_propagate(monkeypatch):
    monkeypatch.setattr(
        cron_evidence.psycopg2,
        "connect",
        lambda **_kwargs: _Connection(TypeError("bug")),
    )

    with pytest.raises(TypeError):
        cron_evidence.fetch_db_freshness_batch([_freshness_job()])
