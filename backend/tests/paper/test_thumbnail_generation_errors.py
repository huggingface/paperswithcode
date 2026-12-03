import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from backend.services.paper_thumbnails.service import ThumbnailService
from backend.utils.exceptions import ThumbnailGenerationError


def _service(tmp_path: Path) -> ThumbnailService:
    service = ThumbnailService.__new__(ThumbnailService)
    service.arxiv_service = MagicMock()
    service.arxiv_service.download_pdf = AsyncMock(return_value=b"%PDF-1.7")
    service.get_filename = lambda arxiv_id, version: f"{arxiv_id}_{version}.jpg"
    service.get_existing_thumbnail_path = MagicMock(return_value=None)
    service._get_cache_path = MagicMock(return_value=tmp_path / "paper.jpg")
    service._convert_pdf_to_thumbnail = MagicMock(return_value="rendered")
    service._save_thumbnail = MagicMock()
    service._upload_to_bucket = MagicMock()
    return service


REAL_FAILURES = [
    httpx.ConnectError("bucket unreachable"),
    httpx.ReadTimeout("bucket timed out"),
    OSError("disk full"),
    TimeoutError("upload timed out"),
    RuntimeError("Network error: HTTP status client error (429 Too Many Requests)"),
]


@pytest.mark.parametrize("failure", REAL_FAILURES, ids=lambda exc: type(exc).__name__)
def test_bucket_upload_failure_becomes_generation_error(tmp_path: Path, failure):
    service = _service(tmp_path)
    service._upload_to_bucket.side_effect = failure

    with pytest.raises(ThumbnailGenerationError) as raised:
        asyncio.run(service.generate_thumbnail("2401.00001", "v1"))

    assert raised.value.__cause__ is failure


@pytest.mark.parametrize("failure", REAL_FAILURES, ids=lambda exc: type(exc).__name__)
def test_pdf_download_failure_becomes_generation_error(tmp_path: Path, failure):
    service = _service(tmp_path)
    service.arxiv_service.download_pdf.side_effect = failure

    with pytest.raises(ThumbnailGenerationError) as raised:
        asyncio.run(service.generate_thumbnail("2401.00001", "v1"))

    assert raised.value.__cause__ is failure
    service._upload_to_bucket.assert_not_called()


def test_save_failure_keeps_its_generation_error(tmp_path: Path):
    service = _service(tmp_path)
    failure = ThumbnailGenerationError("Failed to save thumbnail: disk full")
    service._save_thumbnail.side_effect = failure

    with pytest.raises(ThumbnailGenerationError) as raised:
        asyncio.run(service.generate_thumbnail("2401.00001", "v1"))

    assert raised.value is failure


@pytest.mark.parametrize(
    "bug",
    [TypeError("bad argument"), AttributeError("missing"), KeyError("key")],
    ids=lambda exc: type(exc).__name__,
)
def test_programming_error_propagates(tmp_path: Path, bug):
    service = _service(tmp_path)
    service._upload_to_bucket.side_effect = bug

    with pytest.raises(type(bug)) as raised:
        asyncio.run(service.generate_thumbnail("2401.00001", "v1"))

    assert raised.value is bug
