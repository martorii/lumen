from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lumen.app import HOST, create_app
from lumen.db import Database
from lumen.paths import PathNotAllowed, ignored_names, safe_path

TOKEN = "t"
PORT = 8765


class RecordingOpener:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Path]] = []

    def open_url(self, url: str) -> None:
        self.calls.append(("url", Path(url)))

    def open_path(self, path: Path) -> None:
        self.calls.append(("open", path))

    def reveal_path(self, path: Path) -> None:
        self.calls.append(("reveal", path))


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    root = tmp_path / "docs"
    (root / "sub").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "node_modules").mkdir()
    (root / "a.txt").write_text("hello")
    (root / "sub" / "b.md").write_text("# b")
    (root / ".hidden").write_text("x")
    (root / ".git" / "config").write_text("x")
    (root / "binary.bin").write_bytes(b"\xff\xfe\x00")
    return root


@pytest.fixture
def opener() -> RecordingOpener:
    return RecordingOpener()


@pytest.fixture
def client(tmp_path: Path, opener: RecordingOpener) -> Iterator[TestClient]:
    app = create_app(
        TOKEN, PORT, web_dist=None, database=Database(tmp_path / "data"), opener=opener
    )
    c = TestClient(app, base_url=f"http://{HOST}:{PORT}", headers={"X-Lumen-Token": TOKEN})
    yield c


@pytest.fixture
def root(client: TestClient, corpus: Path) -> Path:
    assert client.post("/api/roots", json={"path": str(corpus)}).status_code == 201
    return corpus.resolve()


def names(client: TestClient, path: Path) -> list[str]:
    r = client.get("/api/fs/list", params={"path": str(path)})
    assert r.status_code == 200, r.text
    return [e["name"] for e in r.json()]


# -- Listing -----------------------------------------------------------------------------


def test_list_inside_root_works_and_sorts_folders_first(client: TestClient, root: Path) -> None:
    assert names(client, root) == ["sub", "a.txt", "binary.bin"]
    assert names(client, root / "sub") == ["b.md"]


def test_ignored_and_hidden_entries_are_not_listed(client: TestClient, root: Path) -> None:
    listing = names(client, root)
    assert not {".git", ".hidden", "node_modules"} & set(listing)


def test_ignored_folder_cannot_be_read_directly(client: TestClient, root: Path) -> None:
    assert client.get("/api/fs/list", params={"path": str(root / ".git")}).status_code == 403
    assert client.get("/api/fs/text", params={"path": str(root / ".git/config")}).status_code == 403


def test_configurable_ignore_list(root: Path) -> None:
    assert ignored_names("build, dist") >= {"build", "dist", "node_modules"}


def test_dotdot_escape_is_forbidden(client: TestClient, root: Path) -> None:
    escape = f"{root}/sub/../../outside"
    assert client.get("/api/fs/list", params={"path": escape}).status_code == 403


def test_absolute_path_outside_roots_is_forbidden(client: TestClient, root: Path) -> None:
    for outside in ("/etc", "/etc/passwd", str(root.parent)):
        assert client.get("/api/fs/list", params={"path": outside}).status_code == 403
        assert client.get("/api/fs/text", params={"path": outside}).status_code == 403


def test_relative_and_empty_paths_are_forbidden(client: TestClient, root: Path) -> None:
    for bad in ("a.txt", "", "sub"):
        assert client.get("/api/fs/list", params={"path": bad}).status_code == 403


def test_symlink_pointing_outside_is_forbidden_and_not_listed(
    client: TestClient, root: Path, tmp_path: Path
) -> None:
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "pw.txt").write_text("hunter2")
    (root / "link").symlink_to(secret)
    (root / "filelink.txt").symlink_to(secret / "pw.txt")
    assert client.get("/api/fs/list", params={"path": str(root / "link")}).status_code == 403
    assert (
        client.get("/api/fs/text", params={"path": str(root / "filelink.txt")}).status_code == 403
    )
    assert "link" not in names(client, root)
    assert "filelink.txt" not in names(client, root)


def test_symlink_inside_root_is_fine(client: TestClient, root: Path) -> None:
    (root / "alias").symlink_to(root / "sub")
    assert "alias" in names(client, root)
    assert names(client, root / "alias") == ["b.md"]


def test_unknown_path_inside_root_is_404(client: TestClient, root: Path) -> None:
    assert client.get("/api/fs/list", params={"path": str(root / "nope")}).status_code == 404


# -- Text preview ------------------------------------------------------------------------


def test_text_preview(client: TestClient, root: Path) -> None:
    r = client.get("/api/fs/text", params={"path": str(root / "a.txt")})
    assert r.json()["text"] == "hello"


def test_binary_and_huge_files_are_refused(client: TestClient, root: Path) -> None:
    assert client.get("/api/fs/text", params={"path": str(root / "binary.bin")}).status_code == 415
    (root / "big.txt").write_text("x" * 1_000_001)
    assert client.get("/api/fs/text", params={"path": str(root / "big.txt")}).status_code == 413


# -- Open / reveal -----------------------------------------------------------------------


def test_open_and_reveal_call_the_injected_opener(
    client: TestClient, root: Path, opener: RecordingOpener
) -> None:
    target = root / "a.txt"
    assert client.post("/api/fs/open", json={"path": str(target)}).status_code == 204
    assert client.post("/api/fs/reveal", json={"path": str(target)}).status_code == 204
    assert opener.calls == [("open", target), ("reveal", target)]


def test_open_outside_roots_never_reaches_the_opener(
    client: TestClient, root: Path, opener: RecordingOpener
) -> None:
    assert client.post("/api/fs/open", json={"path": "/etc/hosts"}).status_code == 403
    assert client.post("/api/fs/reveal", json={"path": "/etc/hosts"}).status_code == 403
    assert opener.calls == []


# -- Roots -------------------------------------------------------------------------------


def test_removing_a_root_does_not_touch_files(client: TestClient, root: Path) -> None:
    root_id = client.get("/api/roots").json()[0]["id"]
    assert client.delete(f"/api/roots/{root_id}").status_code == 204
    assert client.get("/api/roots").json() == []
    assert (root / "a.txt").read_text() == "hello" and (root / "sub" / "b.md").exists()
    assert client.get("/api/fs/list", params={"path": str(root)}).status_code == 403


def test_add_root_validation(client: TestClient, root: Path, tmp_path: Path) -> None:
    assert client.post("/api/roots", json={"path": "relative/dir"}).status_code == 400
    assert client.post("/api/roots", json={"path": str(root / "a.txt")}).status_code == 400
    assert client.post("/api/roots", json={"path": str(root)}).status_code == 409  # duplicate
    assert client.post("/api/roots", json={"path": str(root / "sub")}).status_code == 409  # nested
    assert client.post("/api/roots", json={"path": str(root.parent)}).status_code == 409  # parent


def test_roots_require_the_token(tmp_path: Path) -> None:
    app = create_app(TOKEN, PORT, web_dist=None, database=Database(tmp_path))
    c = TestClient(app, base_url=f"http://{HOST}:{PORT}")
    for method, url in (
        ("get", "/api/roots"),
        ("get", "/api/fs/list?path=/"),
        ("post", "/api/fs/open"),
    ):
        assert getattr(c, method)(url).status_code == 401


def test_roots_survive_a_restart(tmp_path: Path, corpus: Path) -> None:
    db = Database(tmp_path / "data")
    first = TestClient(
        create_app(TOKEN, PORT, web_dist=None, database=db),
        base_url=f"http://{HOST}:{PORT}",
        headers={"X-Lumen-Token": TOKEN},
    )
    first.post("/api/roots", json={"path": str(corpus)})
    second = TestClient(
        create_app(TOKEN, PORT, web_dist=None, database=Database(tmp_path / "data")),
        base_url=f"http://{HOST}:{PORT}",
        headers={"X-Lumen-Token": TOKEN},
    )
    assert [r["path"] for r in second.get("/api/roots").json()] == [str(corpus.resolve())]


# -- safe_path and migrations -------------------------------------------------------------


def test_safe_path_unit(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    ignore = ignored_names()
    assert safe_path([root], str(root), ignore)[0] == root
    with pytest.raises(PathNotAllowed):
        safe_path([root], str(root.parent), ignore)
    with pytest.raises(PathNotAllowed):
        safe_path([root], str(root / "x\0y"), ignore)


def test_migrations_are_idempotent(tmp_path: Path) -> None:
    db = Database(tmp_path)
    with db.connect() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert {"roots", "files", "settings"} <= tables and version >= 1
    with Database(tmp_path).connect() as conn:  # second open must not fail or re-run
        assert conn.execute("PRAGMA user_version").fetchone()[0] == version


# -- macOS privacy blocks ----------------------------------------------------------------


def test_permission_errors_become_a_readable_403(
    client: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def blocked(*args: object, **kwargs: object) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr("lumen.routes.os.scandir", blocked)
    r = client.get("/api/fs/list", params={"path": str(root)})
    assert r.status_code == 403 and "Privacy & Security" in r.json()["detail"]

    monkeypatch.setattr("lumen.routes.os.listdir", blocked)
    other = tmp_path / "other"
    other.mkdir()
    r = client.post("/api/roots", json={"path": str(other)})
    assert r.status_code == 403 and "Privacy & Security" in r.json()["detail"]

    monkeypatch.setattr(Path, "read_text", blocked)
    r = client.get("/api/fs/text", params={"path": str(root / "a.txt")})
    assert r.status_code == 403
