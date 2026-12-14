"""Fail-closed HTTP policy for the separately launched display service."""

import re
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException


_GET = frozenset(
    (
        "/health/live",
        "/health/ready",
        "/api/v1/sources",
        "/api/v1/instruments",
        "/api/v1/sessions",
        "/api/v1/discovery",
    )
)
_POST = frozenset(
    "/api/v1/" + name
    for name in (
        "sessions",
        "subscriptions",
        "comparisons",
        "display/watch",
        "display/listings",
        "display/gemini-product",
        "display/funding",
        "replay",
        "market-data",
        "visualization",
        "visualization/ack",
        "candles",
        "ladder",
        "context",
        "positioning",
        "costs",
        "proposal-risk",
    )
)
_SESSION = re.compile(r"/api/v1/sessions/[a-f0-9]{1,64}\Z")
_LOCAL_HOSTS = frozenset(("127.0.0.1", "localhost", "::1"))
_ASSETS = {
    "assets": frozenset(
        (".js", ".css", ".woff", ".woff2", ".ttf", ".svg", ".png", ".ico")
    ),
    "fonts": frozenset((".woff", ".woff2", ".ttf", ".otf", ".txt")),
    "coins": frozenset((".svg", ".png")),
    "venues": frozenset((".svg", ".png")),
    "licenses": frozenset((".txt",)),
}
_SAFE_DETAILS = frozenset(
    (
        "session closed",
        "unknown session",
        "obsolete session generation",
        "unknown exact instrument",
        "unknown source",
        "source unavailable",
        "live sources have no replay cursor",
        "seek target beyond source deliveries",
        "candle source unavailable",
        "unsupported candle source",
        "visualization observer unavailable",
        "visualization source changed during query",
        "unknown or obsolete visualization publication",
        "visualization publication expired",
        "display listings require idle live owners",
        "display listings refresh in progress",
        "display listings throttled",
        "display listings unavailable",
        "display listings capacity reached",
        "display listings metadata rejected",
        "display listings authority unavailable",
    )
)


def safe_detail(status: int, detail: str = "") -> str:
    """Keep actionable owner fences, never echo arbitrary provider/input errors."""
    if detail in _SAFE_DETAILS:
        return detail
    return {
        400: "invalid display request",
        403: "display operation not allowed",
        404: "display resource unavailable",
        409: "display state changed or unavailable",
        413: "request body too large",
        422: "invalid display request",
        429: "display capacity reached",
        503: "display source unavailable",
    }.get(status, "display request failed")


def _local_authority(authority: str) -> bool:
    try:
        parsed = urlsplit("http://" + authority)
        return bool(
            parsed.hostname in _LOCAL_HOSTS
            and parsed.username is None
            and parsed.password is None
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


def _local_origin(origin: str) -> bool:
    try:
        parsed = urlsplit(origin)
        return (
            parsed.scheme == "http"
            and _local_authority(parsed.netloc)
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


def _asset(path: str) -> bool:
    parts = path.split("/")
    if not path.startswith("/") or any(part in (".", "..") for part in parts):
        return False
    if "\\" in path or "\x00" in path or "//" in path:
        return False
    if path == "/THIRD_PARTY_NOTICES.txt":
        return True
    return len(parts) >= 3 and Path(path).suffix in _ASSETS.get(parts[1], ())


class DisplayBoundary:
    """Apply admission before routing/parsing, including unknown/test routes."""

    def __init__(self, app, *, origins, frontend_dist: Path):
        self.app = app
        self.origins = frozenset(origin for origin in origins if _local_origin(origin))
        self.static = (
            StaticFiles(directory=frontend_dist, follow_symlink=False)
            if frontend_dist.is_dir()
            else None
        )

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        started = completed = False

        async def no_store(message):
            nonlocal started, completed
            if message["type"] == "http.response.start":
                started = True
                headers = [
                    (key, value)
                    for key, value in message.get("headers", ())
                    if key.lower()
                    not in (b"cache-control", b"expires", b"last-modified")
                ]
                message = {
                    **message,
                    "headers": headers
                    + [
                        (b"cache-control", b"private, no-store"),
                        (b"x-content-type-options", b"nosniff"),
                        (b"referrer-policy", b"no-referrer"),
                    ],
                }
            elif message["type"] == "http.response.body":
                completed = not message.get("more_body", False)
            return await send(message)

        async def refuse(status, detail):
            if kind == "websocket":
                return await send({"type": "websocket.close", "code": 1008})
            return await JSONResponse({"detail": detail}, status_code=status)(
                scope, receive, no_store
            )

        headers = scope.get("headers", ())
        hosts = [
            value.decode("latin-1") for key, value in headers if key.lower() == b"host"
        ]
        origins = [
            value.decode("latin-1")
            for key, value in headers
            if key.lower() == b"origin"
        ]
        if len(hosts) != 1 or not _local_authority(hosts[0]):
            return await refuse(403, "host not allowed")
        if (
            len(origins) > 1
            or (origins and origins[0] not in self.origins)
            or any(
                key.lower() == b"sec-fetch-site" and value == b"cross-site"
                for key, value in headers
            )
        ):
            return await refuse(403, "origin not allowed")
        path = scope.get("path", "")
        method = scope.get("method", "")
        asset = kind == "http" and method in ("GET", "HEAD") and _asset(path)
        if kind == "websocket":
            allowed = path == "/api/v1/stream"
        else:
            allowed = (
                (method == "GET" and path in _GET)
                or (method == "POST" and path in _POST)
                or (
                    method in ("GET", "DELETE") and _SESSION.fullmatch(path) is not None
                )
                or (method in ("GET", "HEAD") and path in ("/", "/index.html"))
                or asset
            )
        if not allowed:
            return await refuse(403, "display operation not allowed")
        try:
            # Assets go only to the packaged file server, never application routes.
            if asset:
                if self.static is None:
                    return await refuse(404, "display resource unavailable")
                return await self.static(scope, receive, no_store)
            return await self.app(scope, receive, no_store)
        except HTTPException as exc:
            if not started:
                return await refuse(exc.status_code, safe_detail(exc.status_code))
            if not completed:
                await no_store({"type": "http.response.body", "body": b""})
        except Exception:
            # Do not let server error logging retain request/provider payloads.
            if not started:
                return await refuse(500, "display request failed")
            if not completed:
                await no_store({"type": "http.response.body", "body": b""})


class _Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = None
        self.first = None

    def handle_starttag(self, tag, attrs):
        if self.first is None:
            self.first = self.getpos()
        if tag == "html" and self.root is None:
            self.root = (self.getpos(), self.get_starttag_text(), attrs)


def display_document(index: Path) -> Response:
    """Mark the actual document root before any frontend script can hydrate."""
    with index.open("r", encoding="utf-8") as source:
        text = source.read(1024 * 1024 + 1)
    if len(text) > 1024 * 1024:
        return JSONResponse({"detail": "display frontend unavailable"}, status_code=503)
    parser = _Document()
    parser.feed(text)
    if parser.root is None or parser.root[0] != parser.first:
        return JSONResponse({"detail": "display frontend unavailable"}, status_code=503)
    (line, column), original, attrs = parser.root
    offset = 0
    for _ in range(line - 1):
        offset = text.index("\n", offset) + 1
    offset += column
    attributes = "".join(
        " " + name + ("" if value is None else '="' + escape(value, quote=True) + '"')
        for name, value in attrs
        if name != "data-display-only"
    )
    opening = "<html" + attributes + ' data-display-only="true">'
    text = text[:offset] + opening + text[offset + len(original) :]
    return Response(
        text, media_type="text/html", headers={"Cache-Control": "private, no-store"}
    )
