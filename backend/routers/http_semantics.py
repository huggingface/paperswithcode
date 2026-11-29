"""HEAD support and ETag revalidation for cacheable GET responses."""

import hashlib

from starlette.datastructures import Headers, MutableHeaders

_NOT_MODIFIED_HEADERS = {
    b"cache-control",
    b"content-location",
    b"date",
    b"etag",
    b"expires",
    b"vary",
}


class HeadAsGetMiddleware:
    """Answer HEAD for every GET route with the GET headers and no body."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "HEAD":
            await self.app(scope, receive, send)
            return
        body_sent = False

        async def send_headers_only(message):
            nonlocal body_sent
            if message["type"] == "http.response.start":
                await send(message)
            elif message["type"] == "http.response.body" and not body_sent:
                body_sent = True
                await send({"type": "http.response.body", "body": b""})

        await self.app({**scope, "method": "GET"}, receive, send_headers_only)


def _weak_etag(body: bytes) -> str:
    return f'W/"{hashlib.sha256(body).hexdigest()[:32]}"'


def _matches(if_none_match: str, etag: str) -> bool:
    if if_none_match.strip() == "*":
        return True
    opaque = etag.removeprefix("W/")
    return any(
        candidate.strip().removeprefix("W/") == opaque
        for candidate in if_none_match.split(",")
    )


class ConditionalGetMiddleware:
    """Tag public, cacheable API reads and answer matching If-None-Match with 304."""

    def __init__(self, app, path_prefix: str = "/api/v1/"):
        self.app = app
        self.path_prefix = path_prefix

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "GET"
            or not scope["path"].startswith(self.path_prefix)
        ):
            await self.app(scope, receive, send)
            return
        if_none_match = Headers(scope=scope).get("if-none-match")
        start = None
        chunks = []

        async def buffer_cacheable(message):
            nonlocal start
            if message["type"] == "http.response.start":
                headers = Headers(raw=message["headers"])
                if (
                    message["status"] == 200
                    and "public" in headers.get("cache-control", "")
                    and "etag" not in headers
                ):
                    start = message
                    return
                await send(message)
                return
            if start is None or message["type"] != "http.response.body":
                await send(message)
                return
            chunks.append(message.get("body", b""))
            if message.get("more_body", False):
                return
            body = b"".join(chunks)
            etag = _weak_etag(body)
            headers = MutableHeaders(scope=start)
            headers["ETag"] = etag
            if if_none_match and _matches(if_none_match, etag):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 304,
                        "headers": [
                            (name, value)
                            for name, value in start["headers"]
                            if name.lower() in _NOT_MODIFIED_HEADERS
                            or name.lower().startswith(b"access-control-")
                            or name.lower().startswith(b"ratelimit")
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                return
            await send(start)
            await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, buffer_cacheable)
