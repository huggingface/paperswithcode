"""Explicit, read-only beta surface; keep the application's full schema intact."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import format_datetime

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

PUBLIC_SCHEMA_PATH = "/api/v1/openapi.json"
PUBLIC_ENDPOINTS = {
    "/api/v1/papers/": {"page_size": 5, "include_resources": True},
    "/api/v1/papers/search": {"q": "attention", "page_size": 5},
    "/api/v1/papers/recent": {"limit": 5},
    "/api/v1/papers/trending": {"limit": 5},
    "/api/v1/papers/{paper_id}": {
        "paper_id": "1706.03762",
        "include_resources": True,
    },
    "/api/v1/papers/arxiv/{arxiv_id}": {
        "arxiv_id": "1706.03762",
        "include_resources": True,
    },
    "/api/v1/papers/{identifier:path}/public-metadata": {
        "identifier": "1706.03762",
    },
    "/api/v1/papers/public-metadata/search": {"title": "Deep learning"},
    "/api/v1/research/papers/{paper_id}/read": {
        "paper_id": "1706.03762",
        "offset": 0,
        "limit": 65536,
    },
    "/api/v1/tasks/": {"q": "image classification", "page_size": 5},
    "/api/v1/tasks/{task_id}": {"task_id": "image-classification"},
    "/api/v1/datasets/": {"q": "ImageNet", "page_size": 5},
    "/api/v1/datasets/{dataset_id}": {"dataset_id": "imagenet-1k"},
    "/api/v1/datasets/{dataset_id}/tasks/": {"dataset_id": "imagenet-1k"},
    "/api/v1/datasets/{dataset_id}/tasks/{task_id}/metrics": {
        "dataset_id": 72,
        "task_id": 1,
    },
    "/api/v1/evaluations/": {"page_size": 5},
    "/api/v1/evaluations/{evaluation_id}": {"evaluation_id": 1},
}


OPERATION_IDS = {
    "/api/v1/papers/": "listPapers",
    "/api/v1/papers/search": "searchPapers",
    "/api/v1/papers/recent": "listRecentPapers",
    "/api/v1/papers/trending": "listTrendingPapers",
    "/api/v1/papers/{paper_id}": "getPaper",
    "/api/v1/papers/arxiv/{arxiv_id}": "getPaperByArxivId",
    "/api/v1/papers/{identifier:path}/public-metadata": "getPublicPaperMetadata",
    "/api/v1/papers/public-metadata/search": "searchPublicPaperMetadata",
    "/api/v1/research/papers/{paper_id}/read": "readPaper",
    "/api/v1/tasks/": "listTasks",
    "/api/v1/tasks/{task_id}": "getTask",
    "/api/v1/datasets/": "listDatasets",
    "/api/v1/datasets/{dataset_id}": "getDataset",
    "/api/v1/datasets/{dataset_id}/tasks/": "listDatasetTasks",
    "/api/v1/datasets/{dataset_id}/tasks/{task_id}/metrics": "getLeaderboardMetrics",
    "/api/v1/evaluations/": "listEvaluations",
    "/api/v1/evaluations/{evaluation_id}": "getEvaluation",
}
TAGS = [
    {
        "name": "papers",
        "description": "Search, list and look up papers, with code and project links.",
    },
    {"name": "research", "description": "Paper full text as Markdown."},
    {"name": "tasks", "description": "The research task taxonomy."},
    {
        "name": "datasets",
        "description": "Benchmarks and the task and metric pairs that form leaderboards.",
    },
    {
        "name": "evaluations",
        "description": "Reported scores tying a paper to a dataset, task and metric.",
    },
]
BUILTIN_FIELD_DESCRIPTIONS = {
    "HTTPValidationError": {"detail": "Invalid request parameters"},
    "ValidationError": {
        "loc": "Location of the invalid value, such as ['query', 'page']",
        "msg": "Human-readable error message",
        "type": "Machine-readable error type",
        "input": "The rejected input value",
        "ctx": "Extra context about the constraint that failed",
    },
}


@dataclass(frozen=True)
class Deprecation:
    announced: datetime
    sunset: datetime

    def headers(self) -> dict[str, str]:
        return {
            "Deprecation": f"@{int(self.announced.timestamp())}",
            "Sunset": format_datetime(
                self.sunset.astimezone(timezone.utc), usegmt=True
            ),
            "Link": '<https://paperswithcode.co/docs/api#changelog>; rel="deprecation"',
        }


DEPRECATIONS: dict[str, Deprecation] = {}


def schema_path(route_path: str) -> str:
    return route_path.replace(":path}", "}")


def public_openapi(app: FastAPI) -> dict:
    routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path in PUBLIC_ENDPOINTS
        and "GET" in route.methods
    ]
    schema = get_openapi(
        title="Papers With Code public API",
        version="1.0.0-beta",
        description=(
            "Anonymous, read-only experimental beta for paper search, bounded "
            "catalog lookups and paper full text. List papers past page 100 "
            "with `cursor`. Planned breaking changes are announced at least 14 "
            "days ahead at /docs/api#changelog (Atom feed: "
            "/docs/api/changelog.atom), and affected operations send "
            "`Deprecation` and `Sunset` headers. A Markdown guide is at "
            "/docs/api.md."
        ),
        routes=routes,
        servers=[{"url": "https://paperswithcode.co"}],
    )
    schema["tags"] = deepcopy(TAGS)
    for name, fields in BUILTIN_FIELD_DESCRIPTIONS.items():
        properties = schema["components"]["schemas"].get(name, {}).get("properties", {})
        for field, description in fields.items():
            if field in properties:
                properties[field].setdefault("description", description)
    examples = {
        schema_path(path): example for path, example in PUBLIC_ENDPOINTS.items()
    }
    operation_ids = {schema_path(path): name for path, name in OPERATION_IDS.items()}
    deprecated = {schema_path(path) for path in DEPRECATIONS}
    for path, item in schema["paths"].items():
        operation = deepcopy(item["get"])
        operation["operationId"] = operation_ids[path]
        if path in deprecated:
            operation["deprecated"] = True
        operation["tags"] = list(dict.fromkeys(operation.get("tags", [])))
        operation["security"] = []
        operation["x-example-parameters"] = examples[path]
        operation["responses"]["429"] = {
            "description": "IP traffic limit exceeded. Wait at least Retry-After seconds and retry with backoff.",
            "headers": {
                "Retry-After": {
                    "schema": {"type": "integer"},
                    "description": "Seconds to wait before retrying.",
                }
            },
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {"detail": {"type": "string"}},
                    },
                    "example": {
                        "detail": "API traffic limit exceeded. Retry with backoff."
                    },
                }
            },
        }
        schema["paths"][path] = {"get": operation}
    return schema


def cached_public_openapi(app: FastAPI) -> dict:
    schema = getattr(app.state, "public_api_schema", None)
    if schema is None:
        schema = public_openapi(app)
        app.state.public_api_schema = schema
    return schema
