"""Bound concurrent catalog reads before they allocate DB and response state."""

import asyncio
import re

from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


_CATALOG_RESOURCES = frozenset(
    {
        "papers",
        "tasks",
        "methods",
        "datasets",
        "evaluations",
        "metrics",
        "conferences",
        "organizations",
        "frameworks",
        "repositories",
        "authors",
        "areas",
        "search",
        "stats",
    }
)
_CATALOG_PAGES = _CATALOG_RESOURCES | {"paper", "orgs"}


_CATALOG_POST_READS = frozenset({"/api/v1/papers/lookup"})

_CATALOG_IMAGE = re.compile(
    r"/api/v1/(?:organizations/[^/]+/logo(?:[./][^/]+)?"
    r"|(?:tasks|methods|conferences)/[^/]+/image"
    r"|authors/[^/]+/photo/[^/]+)/?"
)


def admission_limits(pool_capacity: int) -> tuple[int, int]:
    return max(1, pool_capacity * 8 // 15), max(1, pool_capacity * 2 // 15)


def is_catalog_image(scope: Scope) -> bool:
    return (
        is_catalog_read(scope)
        and scope["method"] in {"GET", "HEAD"}
        and _CATALOG_IMAGE.fullmatch(scope["path"]) is not None
    )


def is_catalog_read(scope: Scope) -> bool:
    if scope["type"] != "http":
        return False
    path = scope["path"]
    if scope["method"] == "POST":
        return path.rstrip("/") in _CATALOG_POST_READS
    if scope["method"] not in {"GET", "HEAD"}:
        return False
    if path.startswith("/api/v1/"):
        return path.removeprefix("/api/v1/").split("/", 1)[0] in _CATALOG_RESOURCES
    return path == "/" or path.strip("/").split("/", 1)[0] in _CATALOG_PAGES


class CatalogAdmissionMiddleware:
    """Shed excess reads; queue images on their own slots; reserve chat capacity.

    Defaults fit production's 15-connection pool per worker; ``admission_limits``
    scales them to other pool sizes so chat keeps a share of connections. Keep the slot until the ASGI response and dependency cleanup finish,
    including streaming responses. Counters are local to each worker/event loop.
    """

    def __init__(
        self,
        app: ASGIApp,
        limit: int = 8,
        image_limit: int = 2,
        image_wait_seconds: float = 10,
    ) -> None:
        self.app = app
        self.limit = limit
        self.active = 0
        self.images = asyncio.Semaphore(image_limit)
        self.image_wait_seconds = image_wait_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not is_catalog_read(scope):
            await self.app(scope, receive, send)
            return
        if is_catalog_image(scope):
            await self._serve_image(scope, receive, send)
            return
        if self.active >= self.limit:
            response = JSONResponse(
                {"detail": "Catalog is busy. Please retry shortly."},
                status_code=503,
                headers={"Retry-After": "1", "Cache-Control": "no-store"},
            )
            if not scope["path"].startswith("/api/") and "text/html" in Headers(
                scope=scope
            ).get("accept", ""):
                response = HTMLResponse(
                    '<!doctype html><html lang="en"><head>'
                    '<meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width, initial-scale=1">'
                    "<title>Please try again · Papers with Code</title>"
                    '</head><body style="font:18px system-ui;max-width:36rem;'
                    'margin:12vh auto;padding:24px">'
                    "<h1>Please try again</h1>"
                    "<p>Papers with Code is busy. Please try again in a moment.</p>"
                    '<a href="">Try again</a></body></html>',
                    status_code=503,
                    headers={"Retry-After": "1", "Cache-Control": "no-store"},
                )
            await response(scope, receive, send)
            return
        self.active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1

    async def _serve_image(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await asyncio.wait_for(self.images.acquire(), self.image_wait_seconds)
        except TimeoutError:
            response = JSONResponse(
                {"detail": "Catalog is busy. Please retry shortly."},
                status_code=503,
                headers={"Retry-After": "1", "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.images.release()
