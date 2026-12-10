"""Tests for bounded active-generation embedding refreshes."""

from __future__ import annotations

import json

import httpx
import pytest

from backend.services.embedding_contracts import (
    INPUT_FORMAT_VERSION,
    SPECTER3_INPUT_FORMAT_VERSION,
    content_hash,
)
from backend.services.incremental_paper_embeddings import (
    ActiveEmbeddingGeneration,
    EmbeddingCandidate,
    embedding_backlog_counts,
    encode_documents,
    find_refresh_candidates,
    upsert_current_embeddings,
    verify_endpoint_model,
)


def test_refresh_candidates_compare_hash_even_without_timestamp_hint():
    class Result:
        def __init__(self, rows):
            self.rows = rows

        def mappings(self):
            return self

        def all(self):
            return list(self.rows)

        def yield_per(self, _size):
            return iter(self.rows)

        def close(self):
            pass

    class FakeDatabase:
        execution_options = []

        def execute(self, statement, _params=None):
            if "e.paper_id IS NULL" in str(statement):
                return Result([])
            self.execution_options.append(statement.get_execution_options())
            return Result(
                [
                    {
                        "id": 7,
                        "title": "Stale",
                        "abstract": "Body",
                        "content_hash": "bad",
                    },
                    {
                        "id": 8,
                        "title": "Current",
                        "abstract": "Body",
                        "content_hash": content_hash("Current", "Body"),
                    },
                ]
            )

    database = FakeDatabase()
    candidates = find_refresh_candidates(
        database, generation_id=1, limit=10, input_format_version=INPUT_FORMAT_VERSION
    )

    assert [candidate.paper_id for candidate in candidates] == [7]
    assert database.execution_options[0]["stream_results"] is True


def test_embedding_backlog_counts_missing_and_hash_mismatches():
    class Result:
        def mappings(self):
            return self

        def yield_per(self, _size):
            return iter(
                [
                    {"title": "Missing", "abstract": None, "content_hash": None},
                    {"title": "Stale", "abstract": "Body", "content_hash": "bad"},
                    {
                        "title": "Current",
                        "abstract": "Body",
                        "content_hash": content_hash("Current", "Body"),
                    },
                ]
            )

    class FakeDatabase:
        def execute(self, _statement, _params=None):
            return Result()

    assert embedding_backlog_counts(
        FakeDatabase(), generation_id=7, input_format_version=INPUT_FORMAT_VERSION
    ) == (1, 1)


def test_encode_documents_uses_document_contract():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        payload = json.loads(request.content)
        assert payload == {
            "inputs": ["Title\n\nAbstract"],
            "dimensions": 2,
            "normalize": True,
            "prompt_name": "document",
        }
        return httpx.Response(200, json=[[1.0, 0.0]])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        vectors = encode_documents(
            client,
            endpoint_url="https://endpoint.example",
            token="secret",
            texts=["Title\n\nAbstract"],
            dimensions=2,
        )
    assert vectors == [[1.0, 0.0]]


def test_encode_documents_retries_cold_endpoint(monkeypatch):
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503)
        return httpx.Response(200, json=[[1.0, 0.0]])

    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        vectors = encode_documents(
            client,
            endpoint_url="https://endpoint.example",
            token="secret",
            texts=["paper"],
            dimensions=2,
        )
    assert vectors == [[1.0, 0.0]]
    assert calls == 2


@pytest.mark.parametrize(
    "payload",
    [
        [[1.0]],
        [[0.5, 0.0]],
        [[float("nan"), 0.0]],
    ],
)
def test_encode_documents_rejects_invalid_vectors(payload):
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json=payload))
    with httpx.Client(transport=transport) as client:
        with pytest.raises(ValueError):
            encode_documents(
                client,
                endpoint_url="https://endpoint.example",
                token="secret",
                texts=["paper"],
                dimensions=2,
            )


def test_upsert_discards_source_that_changed_during_inference():
    statements = []

    class Result:
        def mappings(self):
            return self

        def __iter__(self):
            return iter([{"id": 7, "title": "Changed", "abstract": "New abstract"}])

    class FakeDatabase:
        committed = False

        def execute(self, statement, _params=None):
            statements.append(str(statement))
            return Result()

        def commit(self):
            self.committed = True

    candidate = EmbeddingCandidate(
        paper_id=7,
        title="Original",
        abstract="Old abstract",
        content_hash="0" * 64,
        input_format_version=INPUT_FORMAT_VERSION,
    )
    embedded, stale = upsert_current_embeddings(
        FakeDatabase(),
        generation=ActiveEmbeddingGeneration(
            1, "model", "rev", 2, INPUT_FORMAT_VERSION
        ),
        candidates=[candidate],
        vectors=[[1.0, 0.0]],
    )
    assert (embedded, stale) == (0, 1)
    assert len(statements) == 1


@pytest.mark.parametrize(
    "provider_error",
    [
        "Hardware aws-us-east-1-nvidia-l4-x1 is out of availability. Please try again later.",
        "Scheduling failure: unable to schedule",
    ],
)
def test_encode_documents_recovers_failed_capacity_allocation(
    monkeypatch, provider_error
):
    from types import SimpleNamespace
    from backend.services import incremental_paper_embeddings as module

    recovered = []

    class Endpoint:
        url = "https://endpoint.example"
        status = "failed"
        raw = {"status": {"errorMessage": provider_error}}

        def resume(self):
            recovered.append(self.url)
            return self

        def wait(self, **kwargs):
            self.status = "running"
            return self

    endpoint = Endpoint()
    monkeypatch.setattr(
        module,
        "HfApi",
        lambda **kwargs: SimpleNamespace(
            list_inference_endpoints=lambda **kwargs: [endpoint]
        ),
        raising=False,
    )

    def handler(request):
        if not recovered:
            return httpx.Response(
                400,
                json={
                    "error": "Bad Request: Your endpoint is in error, check its status on endpoints.huggingface.co"
                },
            )
        return httpx.Response(200, json=[[1.0, 0.0]])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert encode_documents(
            client,
            endpoint_url=endpoint.url + "/embed",
            token="secret",
            texts=["document"],
            dimensions=2,
        ) == [[1.0, 0.0]]
    assert recovered == [endpoint.url]


def test_encode_documents_does_not_recover_bad_input():
    def handler(request):
        return httpx.Response(400, json={"error": "input exceeds maximum token length"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            encode_documents(
                client,
                endpoint_url="https://endpoint.example/embed",
                token="secret",
                texts=["document"],
                dimensions=2,
            )


def test_capacity_recovery_never_resumes_an_unrelated_endpoint(monkeypatch):
    from types import SimpleNamespace
    from backend.services import incremental_paper_embeddings as module

    class Endpoint:
        url = "https://another-endpoint.example"
        status = "failed"
        raw = {"status": {"errorMessage": "Hardware is out of availability"}}

        def resume(self):
            raise AssertionError("unrelated endpoint must not be resumed")

    monkeypatch.setattr(
        module,
        "HfApi",
        lambda **kwargs: SimpleNamespace(
            list_inference_endpoints=lambda **kwargs: [Endpoint()]
        ),
    )
    assert not module._recover_capacity_failure(
        "https://endpoint.example/embed", "secret"
    )


@pytest.mark.parametrize(
    "configured, same",
    [
        ("https://abc123.endpoints.huggingface.cloud/embed", True),
        ("https://abc123.us-east-1.aws.endpoints.huggingface.cloud/embed", True),
        ("https://other.us-east-1.aws.endpoints.huggingface.cloud/embed", False),
        ("https://abc123.endpoints.huggingface.cloud.evil.example/embed", False),
        ("http://abc123.endpoints.huggingface.cloud/embed", False),
        ("https://abc123.endpoints.huggingface.cloud/other", False),
    ],
)
def test_capacity_recovery_matches_only_same_hf_endpoint(monkeypatch, configured, same):
    from types import SimpleNamespace
    from backend.services import incremental_paper_embeddings as module

    resumed = []
    endpoint = SimpleNamespace(
        url="https://abc123.endpoints.huggingface.cloud",
        status="failed",
        raw={"status": {"errorMessage": "Scheduling failure: unable to schedule"}},
    )
    endpoint.resume = lambda: (
        resumed.append(True) or SimpleNamespace(wait=lambda **kw: None)
    )
    monkeypatch.setattr(
        module,
        "HfApi",
        lambda **kw: SimpleNamespace(list_inference_endpoints=lambda **kw: [endpoint]),
    )
    assert module._recover_capacity_failure(configured, "secret") is same
    assert bool(resumed) is same


def test_candidate_input_and_hash_follow_generation_format():
    candidate = EmbeddingCandidate(
        paper_id=1,
        title="SPECTER3",
        abstract="Scientific  embeddings.",
        content_hash=content_hash(
            "SPECTER3", "Scientific embeddings.", SPECTER3_INPUT_FORMAT_VERSION
        ),
        input_format_version=SPECTER3_INPUT_FORMAT_VERSION,
    )
    assert candidate.embedding_input == (
        "Title: SPECTER3\n\nAbstract: Scientific embeddings."
    )
    assert candidate.content_hash != content_hash("SPECTER3", "Scientific embeddings.")


class _Endpoint:
    def __init__(self, url, repository, revision):
        self.url = url
        self.raw = {"model": {"repository": repository, "revision": revision}}


@pytest.mark.parametrize(
    ("repository", "revision", "accepted"),
    [
        ("allenai/specter3-base", "rev", True),
        ("Qwen/Qwen3-Embedding-0.6B", "rev", False),
        ("allenai/specter3-base", "other", False),
    ],
)
def test_refresh_refuses_endpoint_serving_another_model(
    monkeypatch, repository, revision, accepted
):
    url = "https://abc123.us-east-1.aws.endpoints.huggingface.cloud"
    monkeypatch.setattr(
        "backend.services.incremental_paper_embeddings.HfApi",
        lambda token: type(
            "Api",
            (),
            {
                "list_inference_endpoints": lambda self, namespace: [
                    _Endpoint(url, repository, revision),
                    _Endpoint("https://other.endpoints.huggingface.cloud", "x", "y"),
                ]
            },
        )(),
    )
    generation = ActiveEmbeddingGeneration(
        2, "allenai/specter3-base", "rev", 512, SPECTER3_INPUT_FORMAT_VERSION
    )
    if accepted:
        verify_endpoint_model(url + "/embed", "token", generation)
    else:
        with pytest.raises(RuntimeError, match="needs"):
            verify_endpoint_model(url + "/embed", "token", generation)
