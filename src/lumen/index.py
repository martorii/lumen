"""Indexing: walk a root, extract + chunk + embed what changed, keep LanceDB in sync (step 4).

A rescan only embeds new or changed files. Unchanged files are skipped by size/mtime first and by
content hash second, so touching a file without editing it costs a hash and no embedding.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .chunk import chunk_document
from .db import Database
from .extract import ExtractStatus, extract, kind_for
from .paths import ignored_names, is_ignored
from .providers import EmbeddingProvider, ProviderError
from .settings import Settings, SettingsStore
from .vectorstore import FileInfo, VectorStore

EmbedderFactory = Callable[[Settings], EmbeddingProvider]

# Statuses that mean "this file was fully handled at its recorded size and mtime".
SETTLED = ("indexed", "no_text", "unsupported")
META_MODEL = "embed_model"
HASH_BLOCK = 1 << 20


@dataclass
class DiskFile:
    path: Path
    rel_path: str
    size: int
    mtime: float


@dataclass
class WorkItem:
    file_id: int
    root_id: int
    disk: DiskFile
    old_hash: str | None
    old_status: str


@dataclass
class Progress:
    state: str = "idle"  # idle | running | done | error
    root_id: int | None = None
    files_total: int = 0
    files_done: int = 0
    files_failed: int = 0
    current: str | None = None
    error: str | None = None


class Indexer:
    def __init__(self, db: Database, store: VectorStore, embedder_for: EmbedderFactory) -> None:
        self.db = db
        self.store = store
        self.embedder_for = embedder_for
        self._progress = Progress()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    # -- status and background start ----------------------------------------------------

    def status(self) -> dict[str, Any]:
        with self._lock:
            p = Progress(**vars(self._progress))
        with self.db.connect() as conn:
            settings = SettingsStore(conn).load()
            indexed_model = _get_meta(conn, META_MODEL)
        wanted = self.embedder_for(settings).model_id
        return {
            "state": p.state,
            "root_id": p.root_id,
            "files_total": p.files_total,
            "files_done": p.files_done,
            "files_failed": p.files_failed,
            "current": p.current,
            "error": p.error,
            "indexed_model": indexed_model,
            "embedding_model": wanted,
            "stale": indexed_model is not None and indexed_model != wanted,
        }

    def start(self, root_id: int) -> bool:
        """Begin a rescan in the background. Returns False if one is already running."""
        with self._lock:
            if self._progress.state == "running":
                return False
            self._progress = Progress(state="running", root_id=root_id)
            self._thread = threading.Thread(target=self._run, args=(root_id,), daemon=True)
            self._thread.start()
        return True

    def wait(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _run(self, root_id: int) -> None:
        try:
            self._scan(root_id)
        except ProviderError as exc:
            self._finish("error", str(exc))
        except Exception as exc:  # keep the background thread from dying silently
            self._finish("error", f"{type(exc).__name__}: {exc}")
        else:
            self._finish("done", None)

    def _finish(self, state: str, error: str | None) -> None:
        with self._lock:
            self._progress.state = state
            self._progress.error = error
            self._progress.current = None

    def rescan(self, root_id: int) -> Progress:
        """Run a rescan in the calling thread (tests, scripts). Raises on provider errors."""
        with self._lock:
            if self._progress.state == "running":
                raise RuntimeError("A rescan is already running.")
            self._progress = Progress(state="running", root_id=root_id)
        try:
            self._scan(root_id)
        except Exception as exc:
            self._finish("error", str(exc))
            raise
        self._finish("done", None)
        with self._lock:
            return Progress(**vars(self._progress))

    # -- the scan -----------------------------------------------------------------------

    def _scan(self, root_id: int) -> None:
        with self.db.connect() as conn:
            settings = SettingsStore(conn).load()
            if conn.execute("SELECT 1 FROM roots WHERE id = ?", (root_id,)).fetchone() is None:
                raise LookupError("No such root.")
        embedder = self.embedder_for(settings)
        model = embedder.model_id

        with self.db.connect() as conn:
            indexed_model = _get_meta(conn, META_MODEL)
        full = not self.store.exists() or indexed_model != model
        if full:
            self.store.reset(embedder.dimension)
            with self.db.connect() as conn:
                conn.execute("UPDATE files SET status = 'pending', chunk_count = 0")
                _set_meta(conn, META_MODEL, model)
        with self.db.connect() as conn:
            root_ids = (
                [int(r[0]) for r in conn.execute("SELECT id FROM roots ORDER BY id")]
                if full
                else [root_id]
            )

        ignore = ignored_names(settings.ignore_names)
        work: list[WorkItem] = []
        for rid in root_ids:
            work.extend(self._plan_root(rid, ignore))
        with self._lock:
            self._progress.files_total = len(work)

        changed = full
        for item in work:
            with self._lock:
                self._progress.current = item.disk.rel_path
            changed |= self._process(item, embedder, model)
            with self._lock:
                self._progress.files_done += 1
        if changed or not self.store.has_fts():
            self.store.refresh_fts()

    def _plan_root(self, root_id: int, ignore: frozenset[str]) -> list[WorkItem]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT path FROM roots WHERE id = ?", (root_id,)).fetchone()
            known = {
                r[1]: r
                for r in conn.execute(
                    "SELECT id, rel_path, size, mtime, content_hash, status FROM files "
                    "WHERE root_id = ?",
                    (root_id,),
                )
            }
        root = Path(row[0])
        on_disk = {f.rel_path: f for f in _walk(root, ignore)}

        gone = [int(known[rel][0]) for rel in known if rel not in on_disk]
        if gone:
            self.store.delete_files(gone)
            with self.db.connect() as conn:
                conn.executemany("DELETE FROM files WHERE id = ?", [(i,) for i in gone])

        work: list[WorkItem] = []
        for rel, disk in on_disk.items():
            old = known.get(rel)
            if kind_for(disk.path) is None:
                self._record_simple(root_id, disk, "unsupported", old)
                continue
            if (
                old is not None
                and old[5] in SETTLED
                and old[2] == disk.size
                and old[3] == disk.mtime
            ):
                continue
            file_id = self._ensure_row(root_id, disk, old)
            work.append(
                WorkItem(
                    file_id,
                    root_id,
                    disk,
                    old[4] if old else None,
                    old[5] if old else "pending",
                )
            )
        return work

    def _ensure_row(
        self, root_id: int, disk: DiskFile, old: sqlite3.Row | tuple[Any, ...] | None
    ) -> int:
        with self.db.connect() as conn:
            if old is not None:
                return int(old[0])
            cursor = conn.execute(
                "INSERT INTO files (root_id, path, rel_path, size, mtime, status) "
                "VALUES (?, ?, ?, ?, ?, 'pending')",
                (root_id, str(disk.path), disk.rel_path, disk.size, disk.mtime),
            )
            return int(cursor.lastrowid or 0)

    def _record_simple(
        self, root_id: int, disk: DiskFile, status: str, old: tuple[Any, ...] | None
    ) -> None:
        """Files Lumen cannot read as text still get a row (they matter for rename/restructure)."""
        with self.db.connect() as conn:
            if old is None:
                conn.execute(
                    "INSERT INTO files (root_id, path, rel_path, size, mtime, status) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (root_id, str(disk.path), disk.rel_path, disk.size, disk.mtime, status),
                )
            else:
                conn.execute(
                    "UPDATE files SET size = ?, mtime = ?, status = ?, content_hash = NULL, "
                    "chunk_count = 0, error = NULL WHERE id = ?",
                    (disk.size, disk.mtime, status, old[0]),
                )

    def _process(self, item: WorkItem, embedder: EmbeddingProvider, model: str) -> bool:
        """Handle one new or changed file. Returns True if the vector table changed."""
        disk = item.disk
        try:
            digest = _hash_file(disk.path)
        except OSError as exc:
            return self._fail(item, str(exc))
        if digest == item.old_hash and item.old_status in SETTLED:
            self._update_row(item, item.old_status, digest, None, None)
            return False  # touched but not edited: nothing to embed

        doc = extract(disk.path)
        if doc.status is ExtractStatus.ERROR:
            return self._fail(item, doc.error or "could not read the file")
        if doc.status is not ExtractStatus.OK:
            self.store.delete_files([item.file_id])
            status = "no_text" if doc.status is ExtractStatus.NO_TEXT else "unsupported"
            self._update_row(item, status, digest, 0, None)
            return True
        chunks = chunk_document(doc)
        vectors = embedder.embed([c.text for c in chunks], "document")
        if len(vectors) != len(chunks):
            raise ProviderError("The model server returned the wrong number of embeddings.")
        info = FileInfo(
            item.file_id,
            item.root_id,
            str(disk.path),
            disk.rel_path,
            disk.path.suffix.lower(),
            digest,
        )
        self.store.replace_file(info, chunks, vectors, model)
        self._update_row(item, "indexed", digest, len(chunks), None)
        return True

    def _fail(self, item: WorkItem, message: str) -> bool:
        self.store.delete_files([item.file_id])
        self._update_row(item, "error", None, 0, message)
        with self._lock:
            self._progress.files_failed += 1
        return True

    def _update_row(
        self,
        item: WorkItem,
        status: str,
        digest: str | None,
        chunk_count: int | None,
        error: str | None,
    ) -> None:
        with self.db.connect() as conn:
            if chunk_count is None:  # unchanged content: keep the existing chunk count
                conn.execute(
                    "UPDATE files SET size = ?, mtime = ?, status = ?, error = NULL WHERE id = ?",
                    (item.disk.size, item.disk.mtime, status, item.file_id),
                )
            else:
                conn.execute(
                    "UPDATE files SET size = ?, mtime = ?, status = ?, content_hash = ?, "
                    "chunk_count = ?, error = ? WHERE id = ?",
                    (
                        item.disk.size,
                        item.disk.mtime,
                        status,
                        digest,
                        chunk_count,
                        error,
                        item.file_id,
                    ),
                )


# -- helpers ----------------------------------------------------------------------------


def _walk(root: Path, ignore: frozenset[str]) -> list[DiskFile]:
    """Every regular file under `root`, skipping hidden/ignored names and never following links."""
    found: list[DiskFile] = []
    stack = [root]
    while stack:
        directory = stack.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            continue  # unreadable folder: skip it, the rest of the tree still indexes
        for entry in entries:
            if is_ignored(entry.name, ignore) or entry.is_symlink():
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    path = Path(entry.path)
                    found.append(
                        DiskFile(
                            path, path.relative_to(root).as_posix(), stat.st_size, stat.st_mtime
                        )
                    )
            except OSError:
                continue
    return found


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(HASH_BLOCK):
            digest.update(block)
    return digest.hexdigest()


def _get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM index_meta WHERE key = ?", (key,)).fetchone()
    return str(row[0]) if row else None


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO index_meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
