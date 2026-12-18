"""Other websites open in the user's browser must not be able to use the local server."""
import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


@pytest.fixture
def client():
    from app.security import LocalOnlyMiddleware

    async def ok(request):
        return PlainTextResponse("ok")

    async def ws(sock):
        await sock.accept()
        await sock.send_text("hello")
        await sock.close()
    app = Starlette(routes=[Route("/x", ok, methods=["GET", "POST"]), Route("/{path:path}", ok), WebSocketRoute("/ws", ws)])
    app.add_middleware(LocalOnlyMiddleware, allowed_origins=["http://localhost:5173", "*"], allowed_hosts=["*"])
    return TestClient(app, base_url="http://127.0.0.1:8000")


def test_own_pages_and_local_tools_work(client):
    assert client.get("/x").status_code == 200
    assert client.post("/x").status_code == 200  # no Origin: curl, scripts, tests
    for origin in ("http://127.0.0.1:8000", "http://localhost:5173"):
        assert client.post("/x", headers={"Origin": origin}).status_code == 200
        with client.websocket_connect("ws://127.0.0.1:8000/ws", headers={"Origin": origin}) as s:
            assert s.receive_text() == "hello"
    assert client.get("/x").headers["x-frame-options"] == "SAMEORIGIN"


def test_other_websites_are_refused(client):
    for origin in ("https://evil.example", "null", "http://127.0.0.1:9999"):
        assert client.post("/x", headers={"Origin": origin}).status_code == 403
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(
                "ws://127.0.0.1:8000/ws", headers={"Origin": origin}):
            pass


def test_rebound_host_name_is_refused_even_for_reading(client):
    for host in ("evil.example", "evil.example:8000", "127.0.0.1.evil.example", ""):
        assert client.get("/x", headers={"Host": host}).status_code == 403
    assert client.get("/x", headers={"Host": "localhost:8000"}).status_code == 200


def test_only_epub_pages_may_be_framed_and_only_by_the_website(client):
    page = "/api/projects/p1/builds/b1/file/EPUB/text/ch1.xhtml"
    for path in (page, "/t/" + "a" * 43 + page):
        h = client.get(path).headers
        assert "x-frame-options" not in h
        assert h["content-security-policy"] == "frame-ancestors 'self' http://localhost:5173"
    for path in ("/", "/dashboard", "/api/projects/p1/pdf", "/api/projects/p1/kdp", "/other" + page):
        h = client.get(path).headers
        assert h["x-frame-options"] == "SAMEORIGIN" and "content-security-policy" not in h


def test_the_real_app_uses_the_guard():
    from app.main import app
    from app.security import LocalOnlyMiddleware

    assert any(m.cls is LocalOnlyMiddleware for m in app.user_middleware)
