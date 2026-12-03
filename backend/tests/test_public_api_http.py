"""HTTP caching, HEAD, field selection, spec and changelog-feed behaviour."""

import json
from datetime import datetime, timezone
from xml.etree import ElementTree

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.models.papers import PaperSearchResults, PaperSummary
from backend.routers.http_semantics import (
    ConditionalGetMiddleware,
    HeadAsGetMiddleware,
)
from backend.routers.papers import parse_result_fields, select_result_fields
from backend.services import public_api_schema
from backend.services.public_api_docs_service import (
    changelog_atom,
    changelog_entries,
)
from backend.services.public_api_schema import (
    OPERATION_IDS,
    PUBLIC_ENDPOINTS,
    Deprecation,
    public_openapi,
)


def http_client():
    app = FastAPI()

    @app.get("/api/v1/papers/{paper_id}")
    def paper(paper_id: str):
        return JSONResponse(
            {"id": paper_id, "title": "A paper"},
            headers={"Cache-Control": "public, max-age=60", "Vary": "Origin"},
        )

    @app.get("/api/v1/me/")
    def private():
        return JSONResponse({"user": 1}, headers={"Cache-Control": "no-store"})

    app.add_middleware(ConditionalGetMiddleware)
    app.add_middleware(HeadAsGetMiddleware)
    return TestClient(app)


def test_public_reads_get_an_etag_and_matching_revalidations_return_304():
    client = http_client()
    first = client.get("/api/v1/papers/755")
    etag = first.headers["ETag"]
    assert etag.startswith('W/"')
    assert client.get("/api/v1/papers/755").headers["ETag"] == etag

    for if_none_match in (etag, etag.removeprefix("W/"), f'"other", {etag}', "*"):
        revalidated = client.get(
            "/api/v1/papers/755", headers={"If-None-Match": if_none_match}
        )
        assert revalidated.status_code == 304
        assert revalidated.content == b""
        assert revalidated.headers["ETag"] == etag
        assert revalidated.headers["Cache-Control"] == "public, max-age=60"
        assert revalidated.headers["Vary"] == "Origin"
        assert "content-type" not in revalidated.headers

    changed = client.get("/api/v1/papers/756", headers={"If-None-Match": etag})
    assert changed.status_code == 200
    assert changed.json()["id"] == "756"
    assert changed.headers["ETag"] != etag


def test_private_reads_get_no_etag():
    response = http_client().get("/api/v1/me/")
    assert response.status_code == 200
    assert "ETag" not in response.headers


def test_head_answers_every_get_route_with_headers_and_no_body():
    client = http_client()
    get = client.get("/api/v1/papers/755")
    head = client.head("/api/v1/papers/755")
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["Content-Length"] == get.headers["Content-Length"]
    assert head.headers["ETag"] == get.headers["ETag"]
    assert client.head("/api/v1/missing").status_code == 404


def test_application_answers_head_on_get_routes():
    client = TestClient(create_app())
    head = client.head("/docs/api/changelog.atom")
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["Content-Type"].startswith("application/atom+xml")


def test_fields_selection_keeps_page_metadata_and_rejects_unknown_names():
    assert parse_result_fields(None, PaperSummary) is None
    assert parse_result_fields(" id, title ,id", PaperSummary) == ["id", "title"]
    with pytest.raises(HTTPException) as error:
        parse_result_fields("id,bogus", PaperSummary)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "invalid_fields"
    assert "title" in error.value.detail["allowed"]
    with pytest.raises(HTTPException):
        parse_result_fields(" , ", PaperSummary)

    page = PaperSearchResults(
        next_page=2,
        previous_page=None,
        results=[PaperSummary(id="755", title="Attention Is All You Need", authors=[])],
        applied_filters={"source": "arxiv"},
    )
    assert select_result_fields(page, None) is page
    selected = select_result_fields(page, ["id", "title"])
    assert selected.status_code == 200
    body = json.loads(selected.body)
    assert body["next_page"] == 2
    assert body["applied_filters"] == {"source": "arxiv"}
    assert body["results"] == [{"id": "755", "title": "Attention Is All You Need"}]


def test_public_schema_names_operations_defines_tags_and_describes_fields():
    schema = public_openapi(create_app())
    assert set(OPERATION_IDS) == set(PUBLIC_ENDPOINTS)
    operation_ids = [item["get"]["operationId"] for item in schema["paths"].values()]
    assert len(operation_ids) == len(set(operation_ids))
    assert schema["paths"]["/api/v1/papers/"]["get"]["operationId"] == "listPapers"
    assert (
        schema["paths"]["/api/v1/papers/search"]["get"]["operationId"] == "searchPapers"
    )
    defined_tags = {tag["name"] for tag in schema["tags"]}
    used_tags = {
        tag for item in schema["paths"].values() for tag in item["get"]["tags"]
    }
    assert used_tags <= defined_tags
    assert all(tag["description"] for tag in schema["tags"])
    undescribed = [
        f"{name}.{field}"
        for name, model in schema["components"]["schemas"].items()
        for field, value in model.get("properties", {}).items()
        if "description" not in value
    ]
    assert undescribed == []
    papers = schema["paths"]["/api/v1/papers/"]["get"]
    parameters = {parameter["name"] for parameter in papers["parameters"]}
    assert {"fields", "source"} <= parameters


def test_deprecated_operations_send_deprecation_and_sunset_headers(monkeypatch):
    deprecation = Deprecation(
        announced=datetime(2026, 12, 1, tzinfo=timezone.utc),
        sunset=datetime(2026, 12, 15, tzinfo=timezone.utc),
    )
    assert deprecation.headers() == {
        "Deprecation": "@1796083200",
        "Sunset": "Tue, 15 Dec 2026 00:00:00 GMT",
        "Link": '<https://paperswithcode.co/docs/api#changelog>; rel="deprecation"',
    }
    monkeypatch.setitem(
        public_api_schema.DEPRECATIONS, "/api/v1/papers/recent", deprecation
    )
    app = create_app()
    operation = public_openapi(app)["paths"]["/api/v1/papers/recent"]["get"]
    assert operation["deprecated"] is True


def test_changelog_feed_lists_dated_entries_newest_first():
    entries = changelog_entries()
    assert entries[0][0] == "2026-11-29"
    assert all(day for day, _ in entries)
    assert [day for day, _ in entries] == sorted(
        (day for day, _ in entries), reverse=True
    )
    feed = ElementTree.fromstring(changelog_atom())
    namespace = {"atom": "http://www.w3.org/2005/Atom"}
    ids = [
        entry.find("atom:id", namespace).text
        for entry in feed.findall("atom:entry", namespace)
    ]
    assert len(ids) == len(entries)
    assert len(set(ids)) == len(ids)
    assert feed.find("atom:updated", namespace).text == "2026-11-29T00:00:00Z"
