"""API models for the list of papers still missing an X thread."""

from datetime import date

from pydantic import BaseModel


class XThreadWantedPaper(BaseModel):
    paper_id: int
    arxiv_id: str | None
    title: str
    short_name: str | None
    published: date | None
    url: str
    arxiv_url: str | None
    authors: list[str]
    organizations: list[str]
    project_pages: list[str]
    repositories: list[str]


class XThreadWorklist(BaseModel):
    since: date
    papers: list[XThreadWantedPaper]
