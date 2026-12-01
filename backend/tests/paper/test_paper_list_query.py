from datetime import date

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend.routers.paper_list_query import PaperListRequest, paper_list_request
from backend.services.paper_list_query import PaperListQuery


@pytest.fixture
def client():
    app = FastAPI()

    @app.get("/papers/")
    def papers(request: PaperListRequest = Depends(paper_list_request)):
        query = request.query
        return {
            "query": {
                **{
                    name: getattr(query, name)
                    for name in query.__dataclass_fields__
                    if name != "cursor"
                },
                "cursor": query.cursor is not None,
            },
            "fields": request.fields,
        }

    return TestClient(app)


def test_defaults_build_the_default_query_with_cursor_issuing(client):
    query = client.get("/papers/").json()["query"]
    expected = PaperListQuery(issue_cursors=True)
    assert query == {
        **{
            name: getattr(expected, name)
            for name in expected.__dataclass_fields__
            if name != "cursor"
        },
        "cursor": False,
    }


def test_query_parameters_build_the_service_query(client):
    response = client.get(
        "/papers/",
        params={
            "page": 2,
            "page_size": 5,
            "search": "robot",
            "task": "robotics",
            "author": ["Ada", "@lovelace"],
            "latest_only": "false",
            "order_by": "date_published",
            "order_dir": "asc",
            "has_code": "true",
            "source": "external",
            "start_date": "2026-01-01",
            "end_date": "2026-02-01",
            "fields": "id,title",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["fields"] == ["id", "title"]
    query = body["query"]
    assert query["page"] == 2
    assert query["page_size"] == 5
    assert query["search"] == "robot"
    assert query["task"] == "robotics"
    assert query["authors"] == ["Ada", "@lovelace"]
    assert query["latest_only"] is False
    assert query["order_by"] == "date_published"
    assert query["order_dir"] == "asc"
    assert query["has_code"] is True
    assert query["source"] == "external"
    assert query["start_date"] == date(2026, 1, 1).isoformat()
    assert query["end_date"] == date(2026, 2, 1).isoformat()
    assert query["issue_cursors"] is True
    assert query["cursor"] is False


@pytest.mark.parametrize(
    ("params", "detail"),
    [
        (
            {"framework": "pytorch", "repository": "a/b"},
            "framework and repository are mutually exclusive",
        ),
        (
            {"cursor": "abc"},
            "cursor requires order_by=date_published or citation_count",
        ),
        (
            {"cursor": "abc", "order_by": "date_published", "page": 2},
            "cursor cannot be combined with page",
        ),
        (
            {"start_date": "2026-02-01", "end_date": "2026-01-01"},
            "start_date must be on or before end_date",
        ),
    ],
)
def test_invalid_combinations_are_rejected(client, params, detail):
    response = client.get("/papers/", params=params)
    assert response.status_code == 422
    assert response.json()["detail"] == detail


def test_unknown_fields_are_rejected_before_other_checks(client):
    response = client.get(
        "/papers/",
        params={"fields": "nope", "framework": "pytorch", "repository": "a/b"},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_fields"


def test_get_papers_still_accepts_keyword_options(monkeypatch):
    from backend.services.paper_service import PaperService

    seen = []
    monkeypatch.setattr(
        PaperService,
        "_resolve_paper_feed_scope",
        lambda self, **_kwargs: seen.append(self) or (None, None),
    )
    monkeypatch.setattr(
        PaperService,
        "_get_trending_papers",
        lambda self, **kwargs: seen.append(kwargs) or _empty_papers(),
    )
    PaperService(None).get_papers(page=2, page_size=5, order_by="trending")
    assert seen[-1]["page"] == 2
    assert seen[-1]["page_size"] == 5


def _empty_papers():
    from backend.models.papers import Papers

    return Papers(count=0, next_page=None, previous_page=None, results=[])
