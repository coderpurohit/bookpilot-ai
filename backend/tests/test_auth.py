"""Password login: with a password set nothing is readable without a session; without one nothing changes."""
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

PW = "correct horse battery"


@pytest.fixture
def client(db_ready, monkeypatch):
    from app import auth
    from app.config import get_settings
    from app.main import app

    monkeypatch.setattr(get_settings(), "password", PW)
    auth._file().unlink(missing_ok=True)
    monkeypatch.setattr(auth, "sessions", auth.Sessions())
    return TestClient(app, base_url="http://127.0.0.1:8000")


def sign_in(client):
    r = client.post("/api/auth/login", json={"password": PW})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_route_needs_a_session(client):
    from app.main import app

    assert client.get("/api/auth/status").json() == {"required": True, "signed_in": False}
    checked = 0
    for path, methods in {**app.openapi()["paths"], "/openapi.json": ["get"], "/docs": ["get"]}.items():
        for method in methods:
            if path in ("/api/auth/login", "/api/auth/status"):
                continue
            url = path.replace("{", "").replace("}", "")
            assert client.request(method.upper(), url).status_code == 401, (method, path)
            checked += 1
    assert checked > 70
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("ws://127.0.0.1:8000/ws"):
        pass


def test_session_opens_api_files_and_live_updates(client):
    s = sign_in(client)
    h = {"Authorization": f"Bearer {s['token']}"}
    assert client.get("/api/projects", headers=h).status_code == 200
    assert client.get(f"/t/{s['media']}/api/projects").status_code == 200
    with client.websocket_connect(f"ws://127.0.0.1:8000/t/{s['media']}/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
    # The address token only reads, and neither token works in the other's place.
    assert client.post(f"/t/{s['media']}/api/projects/from-topic", json={"topic": "x y"}).status_code == 401
    assert client.get(f"/t/{s['token']}/api/projects").status_code == 401
    assert client.get("/api/projects", headers={"Authorization": f"Bearer {s['media']}"}).status_code == 401
    client.post("/api/auth/logout", headers=h)
    assert client.get("/api/projects", headers=h).status_code == 401
    assert client.get(f"/t/{s['media']}/api/projects").status_code == 401


def test_sessions_expire(client, monkeypatch):
    from app import auth

    s = sign_in(client)
    later = auth.time.time() + auth.SESSION_HOURS * 3600 + 1
    monkeypatch.setattr(auth.time, "time", lambda: later)
    assert client.get("/api/projects", headers={"Authorization": f"Bearer {s['token']}"}).status_code == 401


def test_sessions_survive_a_restart_but_not_a_new_password(client, monkeypatch):
    from app import auth
    from app.config import get_settings

    s = sign_in(client)
    saved = auth._file().read_text()
    assert s["token"] not in saved and s["media"] not in saved and PW not in saved
    monkeypatch.setattr(auth, "sessions", auth.Sessions())  # restarted
    assert client.get("/api/projects", headers={"Authorization": f"Bearer {s['token']}"}).status_code == 200
    assert client.get(f"/t/{s['media']}/api/projects").status_code == 200
    monkeypatch.setattr(get_settings(), "password", "another long password")
    monkeypatch.setattr(auth, "sessions", auth.Sessions())
    assert client.get("/api/projects", headers={"Authorization": f"Bearer {s['token']}"}).status_code == 401


def test_wrong_passwords_are_limited_per_visitor(client):
    codes = [client.post("/api/auth/login", json={"password": "no"}, headers={"CF-Connecting-IP": "1.1.1.1"}).status_code
             for _ in range(6)]
    assert codes == [403] * 5 + [429]
    assert client.post("/api/auth/login", json={"password": PW}, headers={"CF-Connecting-IP": "1.1.1.1"}).status_code == 429
    assert client.post("/api/auth/login", json={"password": PW}, headers={"CF-Connecting-IP": "2.2.2.2"}).status_code == 200


def test_without_a_password_nothing_changes(db_ready):
    from app.main import app

    c = TestClient(app, base_url="http://127.0.0.1:8000")
    assert c.get("/api/auth/status").json() == {"required": False, "signed_in": True}
    assert c.get("/api/projects").status_code == 200
