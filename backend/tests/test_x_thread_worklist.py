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
        organizations=[SimpleNamespace(name="Mila")],
    )

    wanted = service._wanted(None, paper)

    assert wanted.short_name == "RoboJEPA"
    assert wanted.url == "https://paperswithcode.co/paper/2610.10515"
    assert wanted.arxiv_url == "https://arxiv.org/abs/2610.10515"
    assert wanted.authors == ["First Author", "Last Author"]
    assert wanted.organizations == ["Mila"]
    assert wanted.project_pages == ["https://robojepa.github.io/"]
    assert wanted.repositories == ["https://github.com/a/b"]


def test_wanted_endpoint_is_public_bounded_and_cached(monkeypatch):
    calls = []

    def fake_wanted(db, *, today, days, limit):
        calls.append((days, limit))
        return XThreadWorklist(since=date(2026, 11, 20), papers=[])

    monkeypatch.setattr(router, "wanted_papers", fake_wanted)
    app = create_app()
    app.dependency_overrides[get_database_session] = lambda: None
    client = TestClient(app)

    response = client.get("/api/v1/x-threads/wanted?days=14&limit=30")

    assert response.status_code == 200
    assert response.json() == {"since": "2026-11-20", "papers": []}
    assert response.headers["cache-control"] == "public, max-age=600"
    assert calls == [(14, 30)]
    assert client.get("/api/v1/x-threads/wanted?limit=101").status_code == 422
    assert client.get("/api/v1/x-threads/wanted?days=31").status_code == 422
