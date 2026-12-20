import shutil
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lumen.app import HOST, create_app
from lumen.db import Database
from lumen.index import Indexer
from lumen.providers import FakeProvider
from lumen.settings import SettingsStore
from lumen.vectorstore import VectorStore

CORPUS = Path(__file__).parent / "fixtures" / "corpus"
TEXT_FILES = [p.name for p in CORPUS.iterdir() if p.name != "scan.pdf"]
TOKEN = "t"
PORT = 8765


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "docs"
        shutil.copytree(CORPUS, self.root)
        self.db = Database(tmp_path / "data")
        self.store = VectorStore(tmp_path / "data" / "lancedb")
        self.provider = FakeProvider(dimension=32)
        self.indexer = Indexer(self.db, self.store, lambda _s: self.provider)
        with self.db.connect() as conn:
            cursor = conn.execute(
                "INSERT INTO roots (path, name) VALUES (?, ?)", (str(self.root), "docs")
            )
            self.root_id = int(cursor.lastrowid or 0)

    def rescan(self) -> None:
        self.indexer.rescan(self.root_id)

    def embedded_texts(self) -> int:
        return sum(len(texts) for texts, _kind in self.provider.embed_calls)

    def file_row(self, rel: str) -> tuple[str, int]:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT status, chunk_count FROM files WHERE rel_path = ?", (rel,)
            ).fetchone()
        return str(row[0]), int(row[1])

    def chunk_paths(self) -> set[str]:
        rows = self.store._table().to_arrow().to_pylist()
        return {r["rel_path"] for r in rows}


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_indexing_fixture_root_creates_chunks_for_text_files(env: Env) -> None:
    env.rescan()
    assert env.chunk_paths() == set(TEXT_FILES)
    assert env.store.count() > len(TEXT_FILES)
    assert {k for _t, k in env.provider.embed_calls} == {"document"}
    status, chunks = env.file_row("report.pdf")
    assert status == "indexed" and chunks >= 4


def test_scanned_pdf_has_no_text_row_and_no_chunks(env: Env) -> None:
    env.rescan()
    assert env.file_row("scan.pdf") == ("no_text", 0)
    assert "scan.pdf" not in env.chunk_paths()


def test_unsupported_files_get_a_row_but_no_chunks(env: Env) -> None:
    (env.root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    env.rescan()
    assert env.file_row("photo.png") == ("unsupported", 0)
    assert "photo.png" not in env.chunk_paths()


def test_rows_carry_location_metadata(env: Env) -> None:
    env.rescan()
    rows = env.store._table().to_arrow().to_pylist()
    pdf = [r for r in rows if r["rel_path"] == "report.pdf"]
    assert {r["page"] for r in pdf} == {1, 2, 3}
    md = [r for r in rows if r["rel_path"] == "en_guide.md"]
    assert ["Lumen User Guide", "Searching"] in [r["heading_path"] for r in md]
    assert all(r["embed_model"] == "fake-embed" and len(r["vector"]) == 32 for r in rows)
    assert all(r["path"] == str(env.root / r["rel_path"]) for r in rows)


def test_second_rescan_without_changes_embeds_nothing(env: Env) -> None:
    env.rescan()
    calls = len(env.provider.embed_calls)
    assert calls > 0
    env.rescan()
    assert len(env.provider.embed_calls) == calls


def test_touching_a_file_rehashes_but_does_not_embed(env: Env) -> None:
    env.rescan()
    calls = len(env.provider.embed_calls)
    target = env.root / "en_story.txt"
    target.write_bytes(target.read_bytes())  # same content, new mtime
    time.sleep(0.01)
    target.touch()
    env.rescan()
    assert len(env.provider.embed_calls) == calls


def test_editing_one_file_reembeds_only_that_file(env: Env) -> None:
    env.rescan()
    env.provider.embed_calls.clear()
    (env.root / "en_story.txt").write_text("A brand new story about lighthouses.\n")
    env.rescan()
    assert len(env.provider.embed_calls) == 1
    texts, _ = env.provider.embed_calls[0]
    assert texts == ["A brand new story about lighthouses."]
    hits = env.store.keyword_search("lighthouses")
    assert [h["rel_path"] for h in hits] == ["en_story.txt"]
    assert env.store.keyword_search("harbour") == []  # old chunk is gone


def test_deleting_a_file_removes_its_chunks(env: Env) -> None:
    env.rescan()
    assert "es_resumen.txt" in env.chunk_paths()
    (env.root / "es_resumen.txt").unlink()
    env.rescan()
    assert "es_resumen.txt" not in env.chunk_paths()
    with env.db.connect() as conn:
        assert (
            conn.execute("SELECT 1 FROM files WHERE rel_path = 'es_resumen.txt'").fetchone() is None
        )


def test_file_that_becomes_scanned_loses_its_chunks(env: Env) -> None:
    env.rescan()
    shutil.copy(env.root / "scan.pdf", env.root / "report.pdf")
    env.rescan()
    assert env.file_row("report.pdf") == ("no_text", 0)
    assert "report.pdf" not in env.chunk_paths()


def test_changing_the_embedding_model_reindexes_everything(env: Env) -> None:
    env.rescan()
    env.provider = FakeProvider(dimension=16, model_id="other-embed")
    assert env.indexer.status()["stale"] is True
    env.rescan()
    assert env.store.dimension() == 16
    assert env.embedded_texts() == env.store.count()
    assert env.indexer.status()["stale"] is False
    rows = env.store._table().to_arrow().to_pylist()
    assert {r["embed_model"] for r in rows} == {"other-embed"}
    assert all(len(r["vector"]) == 16 for r in rows)


def test_fts_index_exists_and_keyword_query_finds_the_chunk(env: Env) -> None:
    env.rescan()
    assert env.store.has_fts()
    assert [h["rel_path"] for h in env.store.keyword_search("Düsseldorf")][:1] == ["de_notizen.md"]
    # lowercase + ASCII folding, no stemming
    assert env.store.keyword_search("dusseldorf")[0]["rel_path"] == "de_notizen.md"
    assert env.store.keyword_search("cancion")[0]["rel_path"] == "es_resumen.txt"
    assert env.store.keyword_search("harbours") == []


def test_hidden_ignored_and_linked_files_are_not_indexed(env: Env, tmp_path: Path) -> None:
    (env.root / ".secret.txt").write_text("hidden words")
    (env.root / "node_modules").mkdir()
    (env.root / "node_modules" / "dep.txt").write_text("dependency words")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside words")
    (env.root / "link.txt").symlink_to(outside)
    env.rescan()
    assert env.store.keyword_search("words") == []


def test_provider_failure_marks_error_and_keeps_finished_files(env: Env) -> None:
    class Flaky(FakeProvider):
        def embed(self, texts, kind):  # type: ignore[no-untyped-def]
            if len(self.embed_calls) >= 2:
                from lumen.providers import ProviderUnavailable

                raise ProviderUnavailable("model server is down")
            return super().embed(texts, kind)

    env.provider = Flaky(dimension=32)
    with pytest.raises(Exception, match="model server is down"):
        env.rescan()
    assert env.indexer.status()["state"] == "error"
    assert "down" in str(env.indexer.status()["error"])
    env.provider = FakeProvider(dimension=32)
    env.rescan()  # recovers: unfinished files are picked up again
    assert env.chunk_paths() == set(TEXT_FILES)


# -- HTTP ----------------------------------------------------------------------------------


@pytest.fixture
def client(env: Env) -> Iterator[TestClient]:
    app = create_app(TOKEN, PORT, web_dist=None, database=env.db, embedder=env.provider)
    with TestClient(app, base_url=f"http://{HOST}:{PORT}") as c:
        c.headers.update({"X-Lumen-Token": TOKEN})
        yield c


def test_rescan_endpoint_and_status_polling(env: Env, client: TestClient) -> None:
    assert client.get("/api/index/status").json()["state"] == "idle"
    assert client.post(f"/api/roots/{env.root_id}/rescan").status_code == 202
    for _ in range(200):
        status = client.get("/api/index/status").json()
        if status["state"] != "running":
            break
        time.sleep(0.05)
    assert status["state"] == "done"
    assert status["files_done"] == status["files_total"] > 0
    assert status["stale"] is False


def test_rescan_unknown_root_is_404(client: TestClient) -> None:
    assert client.post("/api/roots/999/rescan").status_code == 404


def test_removing_a_root_removes_its_chunks_but_not_files(env: Env, client: TestClient) -> None:
    app_store: VectorStore = client.app.state.store  # type: ignore[attr-defined]
    client.post(f"/api/roots/{env.root_id}/rescan")
    client.app.state.indexer.wait()  # type: ignore[attr-defined]
    assert app_store.count() > 0
    assert client.delete(f"/api/roots/{env.root_id}").status_code == 204
    assert app_store.count() == 0
    assert (env.root / "en_story.txt").exists()


def test_status_requires_the_token(env: Env, client: TestClient) -> None:
    anonymous = TestClient(client.app, base_url=f"http://{HOST}:{PORT}")
    assert anonymous.get("/api/index/status").status_code == 401


def test_settings_store_is_unaffected(env: Env) -> None:
    with env.db.connect() as conn:
        assert SettingsStore(conn).load().embedding_model.startswith("text-embedding")
