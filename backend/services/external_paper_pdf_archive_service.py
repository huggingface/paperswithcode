"""Archive a new external paper's PDF so the reader and chat open it at once.

The reader and reader chat's PDF-text fallback read an external paper's PDF
only from the archived copy at ``external/<id>/paper.pdf`` in the paper
Markdown bucket. The OCR worker writes that copy, but only once a GPU slot is
free, which can take hours. Archiving at ingestion closes that gap; the worker
reuses the archived copy instead of downloading the PDF again.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

import fitz
import httpx
from huggingface_hub import HfApi

from backend.scripts.generate_missing_paper_markdown import (
    USER_AGENT,
    download_external_pdf,
    validate_external_pdf_network_target,
)
from backend.services.hf_bucket_filesystem import BucketFileSystem
from backend.services.paper_markdown_service import PAPER_PDF_MAX_BYTES

logger = logging.getLogger(__name__)

DOWNLOAD_TIMEOUT_SECONDS = 20
DOWNLOAD_DEADLINE_SECONDS = 60
PROBE_TIMEOUT_SECONDS = 10


def is_pdf_source_url(url: str) -> bool:
    """Whether the OCR worker reads ``url`` as the PDF (its manifest rule)."""
    parsed = urlsplit(url)
    marker = f"{parsed.path}?{parsed.query}".lower()
    return bool(
        parsed.scheme in {"http", "https"}
        and parsed.netloc
        and (".pdf" in marker or "/pdf" in parsed.path.lower())
    )


def source_url_serves_pdf(url: str) -> bool:
    """Whether ``url`` answers with a PDF, judged by its type or first bytes."""

    def validate_request(request: httpx.Request) -> None:
        validate_external_pdf_network_target(str(request.url))

    target = validate_external_pdf_network_target(url)
    with httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=PROBE_TIMEOUT_SECONDS,
        follow_redirects=True,
        event_hooks={"request": [validate_request]},
    ) as client:
        with client.stream("GET", target) as response:
            response.raise_for_status()
            media_type = response.headers.get("content-type", "")
            if media_type.partition(";")[0].strip().lower() == "application/pdf":
                return True
            return next(response.iter_bytes(), b"").startswith(b"%PDF-")


def served_pdf_url(source_url: str) -> str | None:
    """Return ``source_url`` when it serves a PDF its address does not reveal."""
    if is_pdf_source_url(source_url):
        return None
    try:
        return source_url if source_url_serves_pdf(source_url) else None
    except (httpx.HTTPError, ValueError):
        return None


def archive_external_paper_pdf(
    paper_id: int, pdf_url: str, *, bucket_id: str, token: str | None
) -> bool:
    """Download and archive one PDF; return False when a copy already exists."""
    path = f"hf://buckets/{bucket_id}/external/{paper_id}/paper.pdf"
    filesystem = BucketFileSystem(token=token)
    if filesystem.exists(path):
        return False
    data = download_external_pdf(
        pdf_url,
        timeout_seconds=DOWNLOAD_TIMEOUT_SECONDS,
        max_elapsed_seconds=DOWNLOAD_DEADLINE_SECONDS,
    )
    if len(data) > PAPER_PDF_MAX_BYTES:
        raise ValueError("invalid_pdf")
    with fitz.open(stream=data, filetype="pdf") as document:
        if document.page_count < 1:
            raise ValueError("invalid_pdf")
    HfApi(token=token).batch_bucket_files(
        bucket_id, add=[(data, f"external/{paper_id}/paper.pdf")], token=token
    )
    return True


def archive_new_external_paper_pdf(
    paper_id: int,
    source_url: str,
    *,
    bucket_id: str,
    token: str | None,
    conference_url_pdf: str | None = None,
) -> None:
    """Archive a new paper's PDF, leaving any failure to the OCR worker."""
    pdf_url = source_url if is_pdf_source_url(source_url) else conference_url_pdf
    if not pdf_url or not bucket_id.strip():
        return
    try:
        archive_external_paper_pdf(
            paper_id, pdf_url, bucket_id=bucket_id.strip(), token=token
        )
    except (httpx.HTTPError, ValueError, fitz.FileDataError) as error:
        logger.warning(
            "external paper %s PDF not archived at ingestion: %s", paper_id, error
        )
