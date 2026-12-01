from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.database.connection import get_database_session
from backend.main import create_app
from backend.models.x_thread_worklist import XThreadWorklist
from backend.routers import x_thread_worklist as router
from backend.services import x_thread_worklist_service as service


def test_wanted_paper_lists_search_hints(monkeypatch):
    monkeypatch.setattr(
        service,
        "paper_links",
        lambda db, paper_id: (
            ["https://robojepa.github.io/"],
            ["https://github.com/a/b"],
        ),
    )
    monkeypatch.setattr(
        service, "ordered_authors", lambda db, paper_id: ["First Author", "Last Author"]
    )
    paper = SimpleNamespace(
        id=7,
        source="arxiv",
        arxiv_id="2610.10515",
        title="RoboJEPA: Predictive Robot Learning",
        date_published=date(2026, 10, 12),
        citation_count=42,
        organizations=[SimpleNamespace(name="Mila")],
    )

    wanted = service._wanted(None, paper)

    assert wanted.short_name == "RoboJEPA"
    assert wanted.citation_count == 42
    assert wanted.url == "https://paperswithcode.co/paper/2610.10515"
    assert wanted.arxiv_url == "https://arxiv.org/abs/2610.10515"
    assert wanted.authors == ["First Author", "Last Author"]
    assert wanted.organizations == ["Mila"]
    assert wanted.project_pages == ["https://robojepa.github.io/"]
    assert wanted.repositories == ["https://github.com/a/b"]


def test_wanted_endpoint_is_public_bounded_and_cached(monkeypatch):
    calls = []

    def fake_wanted(db, *, today, days, limit, offset, sort):
        calls.append((days, limit, offset, sort))
        return XThreadWorklist(
            since=date(2026, 11, 20),
            sort=sort,
            offset=offset,
            next_offset=None,
            papers=[],
        )

    monkeypatch.setattr(router, "wanted_papers", fake_wanted)
    app = create_app()
    app.dependency_overrides[get_database_session] = lambda: None
    client = TestClient(app)

    response = client.get("/api/v1/x-threads/wanted?days=14&limit=30")
    cited = client.get("/api/v1/x-threads/wanted?days=730&offset=200&sort=citations")

    assert response.status_code == 200
    assert response.json() == {
        "since": "2026-11-20",
        "sort": "trending",
        "offset": 0,
        "next_offset": None,
        "papers": [],
    }
    assert response.headers["cache-control"] == "public, max-age=600"
    assert cited.status_code == 200
    assert calls == [(14, 30, 0, "trending"), (730, 50, 200, "citations")]
    assert client.get("/api/v1/x-threads/wanted?limit=101").status_code == 422
    assert client.get("/api/v1/x-threads/wanted?days=3651").status_code == 422
    assert client.get("/api/v1/x-threads/wanted?sort=stars").status_code == 422
    assert client.get("/api/v1/x-threads/wanted?offset=-1").status_code == 422


def test_next_offset_stops_at_the_offset_cap(monkeypatch):
    monkeypatch.setattr(service, "_wanted", lambda db, paper: None)
    monkeypatch.setattr(service, "XThreadWorklist", lambda **fields: fields)
    db = SimpleNamespace(scalars=lambda query: [object()] * 2)
    today = date(2026, 11, 30)

    middle = service.wanted_papers(db, today=today, days=30, limit=2, offset=10)
    last = service.wanted_papers(
        db, today=today, days=30, limit=2, offset=service.MAX_OFFSET - 1
    )

    assert middle["next_offset"] == 12
    assert last["next_offset"] is None
