"""Isolated production boundary tests. No network or private database required."""

import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import production


ORIGIN = "https://football.example"
PASSWORD = secrets.token_urlsafe(22)


@pytest.fixture(scope="module")
def encoded():
    return production.hash_password(PASSWORD)


@pytest.fixture
def server(monkeypatch, tmp_path, encoded):
    monkeypatch.setenv("EXPRESSER_ORIGIN", ORIGIN)
    monkeypatch.setenv("EXPRESSER_PASSWORD_HASH", encoded)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://localhost/test")
    monkeypatch.delenv("EXPRESSER_LOCAL_HTTP", raising=False)
    monkeypatch.delenv("EXPRESSER_TRUST_PROXY", raising=False)
    (tmp_path / "index.html").write_text("application", encoding="utf-8")
    api = FastAPI()

    @api.get("/api/health")
    def health():
        return {"status": "ok"}

    @api.post("/api/refresh")
    def refresh(payload: dict | None = None):
        return {"started": True}

    return production.create_app(api, tmp_path)


def test_password_salt_and_minimum(encoded):
    assert production.hash_password(PASSWORD) != encoded
    assert PASSWORD not in encoded
    with pytest.raises(ValueError):
        production.hash_password("short")


@pytest.mark.parametrize("key,value", [
    ("EXPRESSER_ORIGIN", "http://football.example"),
    ("EXPRESSER_ORIGIN", "https://football.example/path"),
    ("EXPRESSER_PASSWORD_HASH", "password"),
    ("EXPRESSER_PASSWORD_HASH", ""),
    ("DATABASE_URL", "sqlite://"),
])
def test_fail_closed_configuration(monkeypatch, server, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError, match=key):
        with TestClient(server):
            pass


def login(client, password=PASSWORD):
    return client.post("/auth/login", data={"password": password},
                       headers={"Origin": ORIGIN}, follow_redirects=False)


def test_guarded_routes_cookie_and_sign_out(server):
    with TestClient(server, base_url=ORIGIN) as client:
        assert client.get("/api/health").headers["X-Authentication"] == "required"
        assert client.get("/").url.path == "/auth/login"
        for path in ("/api/fixtures", "/api/model-status", "/api/refresh/state", "/openapi.json", "/docs", "/assets/data.json"):
            assert client.get(path).status_code == 401
        assert client.post("/api/refresh", headers={"Origin": ORIGIN}).status_code == 401
        assert login(client, "wrong").status_code == 401
        assert not client.cookies
        response = login(client)
        assert response.status_code == 303
        cookie = response.headers["set-cookie"]
        for item in ("__Host-", "HttpOnly", "Secure", "SameSite=strict", "Path=/"):
            assert item in cookie
        home = client.get("/")
        assert home.text == "application"
        assert "no-store" in home.headers["cache-control"]
        assert "frame-ancestors 'none'" in home.headers["content-security-policy"]
        assert "strict-transport-security" in home.headers
        assert "access-control-allow-origin" not in home.headers
        for headers in ({}, {"Origin": "https://attacker.example"}):
            rejected = client.post("/api/refresh", headers=headers)
            assert rejected.status_code == 403 and "no-store" in rejected.headers["cache-control"]
            assert client.post("/auth/logout", headers=headers).status_code == 403
        assert client.post("/api/refresh", headers={"Origin": ORIGIN}).json()["started"]
        stolen = home.request.headers["cookie"]
        assert client.post("/auth/logout", headers={"Origin": ORIGIN}).url.path == "/auth/login"
        assert client.get("/api/fixtures", headers={"cookie": stolen}).status_code == 401


def test_login_rate_limit_input_and_expiration(server, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(production, "monotonic", lambda: clock[0])
    with TestClient(server, base_url=ORIGIN) as client:
        assert client.post("/auth/login", data={"password": PASSWORD}).status_code == 403
        assert login(client, "x" * 10_000).status_code == 413
        assert login(client).status_code == 303
        clock[0] += 8 * 3600 + 1
        assert client.get("/api/fixtures").status_code == 401
        for _ in range(10):
            assert login(client, "wrong").status_code == 401
        assert login(client).status_code == 429
        clock[0] += 61
        assert login(client).status_code == 303


def test_static_compression_preserves_authentication_and_plain_responses(server, tmp_path):
    script = "console.log('test');" * 200
    (tmp_path / "app.js").write_text(script, encoding="utf-8")
    with TestClient(server, base_url=ORIGIN) as client:
        assert client.get("/app.js").status_code == 401
        assert login(client).status_code == 303
        zipped = client.get("/app.js", headers={"Accept-Encoding": "gzip"})
        plain = client.get("/app.js", headers={"Accept-Encoding": "identity"})
        assert zipped.headers["content-encoding"] == "gzip"
        assert "content-encoding" not in plain.headers
        assert zipped.text == plain.text == script
        assert "no-store" in zipped.headers["cache-control"]


def test_origin_and_transport(server):
    with TestClient(server, base_url="http://football.example") as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/", headers={"X-Forwarded-Proto": "https"}).status_code == 400
        rejected = client.get("https://elsewhere.example/")
        assert rejected.status_code == 400 and rejected.headers["x-content-type-options"] == "nosniff"


def test_loopback_compose(monkeypatch, server):
    local = "http://127.0.0.1:15173"
    monkeypatch.setenv("EXPRESSER_ORIGIN", local)
    monkeypatch.setenv("EXPRESSER_LOCAL_HTTP", "1")
    with TestClient(server, base_url=local) as client:
        client.post("/auth/login", data={"password": PASSWORD}, headers={"Origin": local})
        assert client.get("/").text == "application"


@pytest.mark.asyncio
async def test_scheduled_refresh_uses_only_due_ids(monkeypatch):
    from app import main

    called = []
    monkeypatch.setattr(main, "refresh_state", lambda db: {"run_id": None, "due": []})
    assert await production.refresh_due() == 0

    monkeypatch.setattr(main, "refresh_state", lambda db: {"run_id": None, "due": [18, 22]})

    def submit(body, background, db):
        background.add_task(called.extend, body.competition_ids)
        assert body.force
        return {"run_id": 7}

    monkeypatch.setattr(main, "refresh", submit)
    monkeypatch.setattr(main, "refresh_status", lambda rid, db: {
        "status": "completed", "progress": {"steps": [{"status": "error"}]}
    })
    assert await production.refresh_due() == 1
    assert called == [18, 22]


def test_authenticated_api_limits_and_headers(server):
    from app.http_policy import MAX_REQUEST_BYTES

    with TestClient(server, base_url=ORIGIN) as client:
        assert login(client, "x" * 513).status_code == 413
        assert login(client).status_code == 303
        headers = {"Origin": ORIGIN}
        response = client.post("/api/refresh", json={"body": "x" * MAX_REQUEST_BYTES}, headers=headers)
        assert response.status_code == 413
        assert response.headers["cross-origin-resource-policy"] == "same-origin"
        assert "no-store" in response.headers["cache-control"]
        invalid = client.post("/api/refresh", json=["private text"], headers=headers)
        assert invalid.status_code == 422 and "private text" not in invalid.text
        assert client.post("/api/refresh", json={}, headers=headers).status_code == 200
