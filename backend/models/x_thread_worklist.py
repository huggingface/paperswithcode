"""API models for the list of papers still missing an X thread."""

from datetime import date
from typing import Literal

from pydantic import BaseModel


class XThreadWantedPaper(BaseModel):
    paper_id: int
    arxiv_id: str | None
    title: str
    short_name: str | None
    published: date | None
    citation_count: int
    url: str
    arxiv_url: str | None
    authors: list[str]
    organizations: list[str]
    project_pages: list[str]
    repositories: list[str]


WorklistSort = Literal["trending", "citations"]


class XThreadWorklist(BaseModel):
    since: date
    sort: WorklistSort
    offset: int
    next_offset: int | None
    papers: list[XThreadWantedPaper]
