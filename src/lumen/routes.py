"""Roots and file-system routes. Every path goes through safe_path."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .db import Database
from .index import Indexer
from .opener import Opener
from .paths import PathNotAllowed, ignored_names, is_ignored, safe_path
from .settings import SettingsStore
from .vectorstore import VectorStore

TEXT_PREVIEW_LIMIT = 1_000_000  # bytes

router = APIRouter(prefix="/api")

MACOS_BLOCKED = (
    "macOS blocked access to this folder. Give your terminal app permission in "
    "System Settings > Privacy & Security > Files and Folders (or Full Disk Access), "
    "then restart Lumen."
)


@contextmanager
def permission_guard() -> Iterator[None]:
    """Turn a macOS privacy block (EPERM/EACCES) into a readable 403 instead of a crash."""
    try:
        yield
    except PermissionError as exc:
        raise HTTPException(403, MACOS_BLOCKED) from exc


class PathBody(BaseModel):
    path: str


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _indexer(request: Request) -> Indexer:
    indexer: Indexer = request.app.state.indexer
    return indexer


def _store(request: Request) -> VectorStore:
    store: VectorStore = request.app.state.store
    return store


def _opener(request: Request) -> Opener:
    opener: Opener = request.app.state.opener
    return opener


def _root_paths(conn: sqlite3.Connection) -> list[Path]:
    return [Path(row[0]) for row in conn.execute("SELECT path FROM roots")]


def _ignore(conn: sqlite3.Connection) -> frozenset[str]:
    return ignored_names(SettingsStore(conn).load().ignore_names)


def _checked(request: Request, raw: str) -> tuple[Path, Path, frozenset[str]]:
    with _db(request).connect() as conn:
        roots, ignore = _root_paths(conn), _ignore(conn)
    try:
        resolved, root = safe_path(roots, raw, ignore)
    except PathNotAllowed as exc:
        raise HTTPException(403, str(exc)) from exc
    return resolved, root, ignore


# -- Roots --------------------------------------------------------------------------------


@router.get("/roots")
def list_roots(request: Request) -> list[dict[str, object]]:
    with _db(request).connect() as conn:
        rows = conn.execute("SELECT id, path, name FROM roots ORDER BY name").fetchall()
    return [{"id": r[0], "path": r[1], "name": r[2]} for r in rows]


@router.post("/roots", status_code=201)
def add_root(body: PathBody, request: Request) -> dict[str, object]:
    candidate = Path(body.path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        raise HTTPException(400, "Enter an absolute folder path.")
    with permission_guard():
        resolved = candidate.resolve()
        if not resolved.is_dir():
            raise HTTPException(400, f"{resolved} is not a folder.")
        os.listdir(resolved)  # fails fast if macOS will not let us read it
    with _db(request).connect() as conn:
        for existing in _root_paths(conn):
            if resolved == existing or existing in resolved.parents or resolved in existing.parents:
                raise HTTPException(409, f"Overlaps the existing root {existing}.")
        cursor = conn.execute(
            "INSERT INTO roots (path, name) VALUES (?, ?)", (str(resolved), resolved.name)
        )
    return {"id": cursor.lastrowid, "path": str(resolved), "name": resolved.name}


@router.delete("/roots/{root_id}", status_code=204)
def remove_root(root_id: int, request: Request) -> None:
    """Forget a root and its index rows. Files on disk are never touched."""
    with _db(request).connect() as conn:
        deleted = conn.execute("DELETE FROM roots WHERE id = ?", (root_id,)).rowcount
    if not deleted:
        raise HTTPException(404, "No such root.")
    _store(request).delete_root(root_id)


# -- Indexing -----------------------------------------------------------------------------


@router.post("/roots/{root_id}/rescan", status_code=202)
def rescan_root(root_id: int, request: Request) -> dict[str, bool]:
    """Start a background rescan of one root. Poll GET /api/index/status for progress."""
    with _db(request).connect() as conn:
        if conn.execute("SELECT 1 FROM roots WHERE id = ?", (root_id,)).fetchone() is None:
            raise HTTPException(404, "No such root.")
    if not _indexer(request).start(root_id):
        raise HTTPException(409, "A rescan is already running.")
    return {"started": True}


@router.get("/index/status")
def index_status(request: Request) -> dict[str, object]:
    return _indexer(request).status()


# -- File system --------------------------------------------------------------------------


@router.get("/fs/list")
def fs_list(path: str, request: Request) -> list[dict[str, object]]:
    resolved, root, ignore = _checked(request, path)
    entries: list[dict[str, object]] = []
    with permission_guard():
        if not resolved.is_dir():
            raise HTTPException(404, "Not a folder.")
        with os.scandir(resolved) as it:
            for entry in it:
                if is_ignored(entry.name, ignore):
                    continue
                target = Path(entry.path)
                try:
                    if entry.is_symlink():
                        real = target.resolve()
                        if real != root and root not in real.parents:
                            continue  # a symlink leading out of the root is not listed
                    stat = entry.stat()
                    is_dir = entry.is_dir()
                except OSError:
                    continue  # one unreadable entry must not break the whole listing
                entries.append(
                    {
                        "name": entry.name,
                        "path": str(target),
                        "is_dir": is_dir,
                        "size": stat.st_size,
                        "mtime": stat.st_mtime,
                    }
                )
    entries.sort(key=lambda e: (not e["is_dir"], str(e["name"]).lower()))
    return entries


@router.get("/fs/text")
def fs_text(path: str, request: Request) -> dict[str, object]:
    resolved, _, _ = _checked(request, path)
    with permission_guard():
        if not resolved.is_file():
            raise HTTPException(404, "Not a file.")
        if resolved.stat().st_size > TEXT_PREVIEW_LIMIT:
            raise HTTPException(413, "File is too large to preview (limit 1 MB).")
        try:
            text = resolved.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(415, "Not a UTF-8 text file.") from exc
    return {"path": str(resolved), "text": text}


@router.post("/fs/open", status_code=204)
def fs_open(body: PathBody, request: Request) -> None:
    resolved, _, _ = _checked(request, body.path)
    if not resolved.exists():
        raise HTTPException(404, "No such file or folder.")
    _opener(request).open_path(resolved)


@router.post("/fs/reveal", status_code=204)
def fs_reveal(body: PathBody, request: Request) -> None:
    resolved, _, _ = _checked(request, body.path)
    if not resolved.exists():
        raise HTTPException(404, "No such file or folder.")
    _opener(request).reveal_path(resolved)
