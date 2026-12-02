"""The paper list request shared by the HTTP route, CLI, chat tools and jobs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Optional

from backend.services.papers.cursor import PaperCursor


@dataclass(frozen=True)
class PaperListQuery:
    page: int = 1
    page_size: Optional[int] = None
    search: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    published_after: Optional[str] = None
    published_before: Optional[str] = None
    conference: Optional[str] = None
    task: Optional[str] = None
    method: Optional[str] = None
    organization: Optional[str] = None
    authors: Optional[Sequence[str]] = None
    latest_only: bool = True
    order_by: str = "trending"
    order_dir: str = "desc"
    time_window: str = "all_time"
    include_resources: bool = False
    has_code: bool = False
    has_official_implementation: bool = False
    has_hf_artifacts: bool = False
    framework: Optional[str] = None
    repository: Optional[str] = None
    source: Optional[str] = None
    cursor: Optional[PaperCursor] = None
    issue_cursors: bool = False
