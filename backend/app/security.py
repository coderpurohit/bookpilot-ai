"""Only BookPilot's own pages may use this server.

BookPilot has no login: listening on 127.0.0.1 keeps other computers out, but not websites opened in
a browser on this PC. Without these checks any site could point its own name at 127.0.0.1 and read
the API (DNS rebinding), send it commands (cross-site requests run even when CORS hides the answer)
or listen to the live updates (CORS does not apply to WebSockets).
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Pages of a built EPUB, which the Quality tab shows in a frame (with a login: below /t/<media token>).
EPUB_PAGE = re.compile(r"^(/t/[^/]+)?/api/projects/[^/]+/builds/[^/]+/file/")


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


class LocalOnlyMiddleware:
    """Rejects unknown Host names, and commands or WebSockets coming from another website."""

    def __init__(self, app, allowed_origins: list[str], allowed_hosts: list[str]):
        self.app = app
        self.origins = {o.lower() for o in allowed_origins if o != "*"}
        self.hosts = LOOPBACK | {h.lower() for h in allowed_hosts if h != "*"}

    def _refusal(self, scope) -> str | None:
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        if _hostname(host) not in self.hosts:
            return "Unknown host name. Open BookPilot at http://127.0.0.1:8000."
        if scope["type"] == "http" and scope["method"] in SAFE_METHODS:
            return None  # CORS already keeps other sites from reading the answer
        origin = headers.get("origin")  # browsers always send it here; programs like curl do not
        if origin is None or origin.lower() in self.origins:
            return None
        parts = urlsplit(origin.lower())
        if parts.scheme in ("http", "https") and parts.netloc == host.lower():
            return None
        return "This request came from another website and was blocked."

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        reason = self._refusal(scope)
        if reason and scope["type"] == "websocket":
            await receive()  # websocket.connect
            return await send({"type": "websocket.close", "code": 1008})
        if reason:
            return await JSONResponse({"detail": reason}, status_code=403)(scope, receive, send)

        # No other site may show BookPilot in a frame. Only EPUB pages may be framed, by the configured
        # website. X-Frame-Options cannot name a site, so those pages use frame-ancestors instead.
        framing = (b"x-frame-options", b"SAMEORIGIN")
        if scope["type"] == "http" and self.origins and EPUB_PAGE.match(scope["path"]):
            framing = (b"content-security-policy",
                       ("frame-ancestors 'self' " + " ".join(sorted(self.origins))).encode("latin-1"))

        async def with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), framing, (b"x-content-type-options", b"nosniff")]
            await send(message)
        await self.app(scope, receive, with_headers if scope["type"] == "http" else send)
