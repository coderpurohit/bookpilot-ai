"""Password login for a BookPilot that is reachable from the internet (scripts/go-live.ps1).

Off unless BOOKPILOT_PASSWORD is set; a purely local BookPilot works without a login. When it is on,
every API call, file and WebSocket needs a session. The website runs on another domain (Vercel), where
browsers block cookies, so a session is two random tokens kept by the page:

* ``token``  - sent as "Authorization: Bearer ..." with API calls.
* ``media``  - read-only, part of the address (/t/<media>/api/...) where a page cannot send headers:
  images, downloads, EPUB pages with their relative files, and WebSockets.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

from .config import get_settings

SESSION_HOURS = 12
MAX_SESSIONS = 200
TRIES_PER_MINUTE = 5        # wrong passwords per visitor
TRIES_PER_MINUTE_ALL = 30   # ... and from everyone together
OPEN_PATHS = {"/api/auth/login", "/api/auth/status"}
_MEDIA = re.compile(r"^/t/([A-Za-z0-9_-]{20,100})(/(?:api|ws)(?:/.*)?)$")

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def _file():
    return get_settings().data_dir / "sessions.json"


def _key() -> str:
    """Ties the saved sessions to the password without storing the password."""
    return hashlib.pbkdf2_hmac("sha256", get_settings().password.encode("utf-8"), b"bookpilot-sessions", 200_000).hex()


class Sessions:
    """Only hashes of the tokens are kept, also in the file that lets sessions survive a restart.
    A different password ends all sessions."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_token: dict[bytes, tuple[float, bytes]] = {}   # token -> (expires, media)
        self._by_media: dict[bytes, float] = {}
        self._failures: list[tuple[float, str]] = []
        self._loaded = False

    def _load(self) -> None:
        """Call with the lock held."""
        if self._loaded:
            return
        self._loaded = True
        try:
            saved = json.loads(_file().read_text("utf-8"))
            if not hmac.compare_digest(saved["key"], _key()):
                return
            for t, expires, media in saved["sessions"]:
                self._by_token[bytes.fromhex(t)] = (expires, bytes.fromhex(media))
                self._by_media[bytes.fromhex(media)] = expires
        except (OSError, ValueError, KeyError, TypeError):
            pass  # none saved yet, or unreadable: everyone signs in again

    def _save(self) -> None:
        data = {"key": _key(), "sessions": [[t.hex(), e, m.hex()] for t, (e, m) in self._by_token.items()]}
        try:
            tmp = _file().with_suffix(".tmp")
            tmp.write_text(json.dumps(data), "utf-8")
            tmp.replace(_file())
        except OSError:
            pass  # the sessions still work until the next restart

    def create(self) -> dict:
        token, media = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self._lock:
            self._load()
            now = time.time()
            for t in [t for t, (exp, _) in self._by_token.items() if exp < now]:
                self._drop(t)
            while len(self._by_token) >= MAX_SESSIONS:
                self._drop(min(self._by_token, key=lambda t: self._by_token[t][0]))
            expires = now + SESSION_HOURS * 3600
            self._by_token[_digest(token)] = (expires, _digest(media))
            self._by_media[_digest(media)] = expires
            self._save()
        return {"token": token, "media": media, "expires_in": SESSION_HOURS * 3600}

    def _drop(self, t: bytes) -> None:
        _, media = self._by_token.pop(t, (0, b""))
        self._by_media.pop(media, None)

    def valid(self, token: str) -> bool:
        with self._lock:
            self._load()
            return self._by_token.get(_digest(token), (0, b""))[0] > time.time()

    def valid_media(self, media: str) -> bool:
        with self._lock:
            self._load()
            return self._by_media.get(_digest(media), 0) > time.time()

    def end(self, token: str) -> None:
        with self._lock:
            self._load()
            self._drop(_digest(token))
            self._save()

    def login(self, password: str, visitor: str) -> dict | None:
        """A new session; None for a wrong password. Raises 429 after too many wrong ones."""
        with self._lock:
            now = time.time()
            self._failures = [f for f in self._failures if f[0] > now - 60]
            mine = sum(1 for _, v in self._failures if v == visitor)
            if mine >= TRIES_PER_MINUTE or len(self._failures) >= TRIES_PER_MINUTE_ALL:
                raise HTTPException(429, "Too many wrong passwords. Wait a minute and try again.",
                                    headers={"Retry-After": "60"})
            if not hmac.compare_digest(_digest(password), _digest(get_settings().password)):
                self._failures.append((now, visitor))
                return None
        return self.create()


sessions = Sessions()


def enabled() -> bool:
    return bool(get_settings().password)


def _bearer(value: str | None) -> str:
    scheme, _, token = (value or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


class Login(BaseModel):
    password: str = Field(max_length=500)


@router.get("/status")
def status(request: Request):
    return {"required": enabled(),
            "signed_in": not enabled() or sessions.valid(_bearer(request.headers.get("authorization")))}


@router.post("/login")
def login(body: Login, request: Request):
    if not enabled():
        raise HTTPException(400, "This BookPilot has no password.")
    # Through Cloudflare's tunnel every visitor comes from 127.0.0.1; Cloudflare itself sets this header.
    visitor = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")
    session = sessions.login(body.password, visitor)
    if session is None:
        raise HTTPException(403, "Wrong password.")
    return session


@router.post("/logout")
def logout(request: Request):
    sessions.end(_bearer(request.headers.get("authorization")))
    return {"ok": True}


class AuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not enabled():
            return await self.app(scope, receive, send)
        path, ok = scope["path"], False
        media = _MEDIA.match(path)
        if media:
            ok = sessions.valid_media(media.group(1)) and scope.get("method", "GET") in ("GET", "HEAD")
            scope = {**scope, "path": media.group(2), "raw_path": media.group(2).encode("utf-8")}
        elif scope["type"] == "http" and (path in OPEN_PATHS or not path.startswith(
                ("/api", "/t/", "/ws", "/docs", "/redoc", "/openapi"))):
            ok = True  # the login itself and the page's own files (no data in them)
        else:
            headers = dict(scope["headers"])
            ok = sessions.valid(_bearer(headers.get(b"authorization", b"").decode("latin-1")))
        if ok:
            async def private(message):
                if message["type"] == "http.response.start":  # never pass a /t/ address on to other sites
                    message["headers"] = [*message.get("headers", []), (b"referrer-policy", b"no-referrer")]
                await send(message)
            return await self.app(scope, receive, private if scope["type"] == "http" else send)
        if scope["type"] == "websocket":
            await receive()  # websocket.connect
            return await send({"type": "websocket.close", "code": 1008})
        await JSONResponse({"detail": "Please sign in."}, status_code=401)(scope, receive, send)
