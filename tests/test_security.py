from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lumen.app import HOST, create_app
from lumen.cli import main

TOKEN = "test-token"
PORT = 8765
VITE = "http://localhost:5173"


def client(dev: bool = False, host: str = f"{HOST}:{PORT}") -> TestClient:
    return TestClient(create_app(TOKEN, PORT, dev, web_dist=None), base_url=f"http://{host}")


def test_health_with_token() -> None:
    r = client().get("/api/health", headers={"X-Lumen-Token": TOKEN})
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_without_token() -> None:
    assert client().get("/api/health").status_code == 401


def test_health_wrong_token() -> None:
    assert client().get("/api/health", headers={"X-Lumen-Token": "nope"}).status_code == 401


def test_token_url_sets_cookie_that_authorizes_api() -> None:
    c = client()
    c.get(f"/?token={TOKEN}")
    assert c.get("/api/health").status_code == 200


def test_evil_origin_rejected() -> None:
    r = client().get(
        "/api/health", headers={"X-Lumen-Token": TOKEN, "Origin": "http://evil.example"}
    )
    assert r.status_code == 403


def test_evil_host_rejected() -> None:
    r = client(host="evil.example").get("/api/health", headers={"X-Lumen-Token": TOKEN})
    assert r.status_code == 403


def test_vite_origin_rejected_unless_dev() -> None:
    h = {"X-Lumen-Token": TOKEN, "Origin": VITE}
    assert client(dev=False).get("/api/health", headers=h).status_code == 403
    assert client(dev=True).get("/api/health", headers=h).status_code == 200


def test_server_binds_loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    monkeypatch.setattr("lumen.cli.uvicorn.run", lambda app, **kw: captured.update(kw))
    monkeypatch.setenv("LUMEN_NO_BROWSER", "1")
    main([])
    assert captured["host"] == "127.0.0.1"


def test_cli_opens_token_url(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []

    class FakeOpener:
        def open_url(self, url: str) -> None:
            opened.append(url)

    monkeypatch.setattr("lumen.cli.uvicorn.run", lambda app, **kw: None)
    monkeypatch.delenv("LUMEN_NO_BROWSER", raising=False)
    main([], opener=FakeOpener())
    assert opened and opened[0].startswith("http://127.0.0.1:") and "?token=" in opened[0]


def test_serves_built_frontend(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<h1>hi</h1>")
    c = TestClient(create_app(TOKEN, PORT, web_dist=tmp_path), base_url=f"http://{HOST}:{PORT}")
    assert "hi" in c.get("/").text
