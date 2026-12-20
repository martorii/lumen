"""SQLite access with versioned migrations (tracked in PRAGMA user_version)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DEFAULT_DATA_DIR = Path.home() / "Library" / "Application Support" / "Lumen"

# Append new migrations; never edit an applied one.
MIGRATIONS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE roots (
        id       INTEGER PRIMARY KEY,
        path     TEXT NOT NULL UNIQUE,
        name     TEXT NOT NULL,
        added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE files (
        id           INTEGER PRIMARY KEY,
        root_id      INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
        path         TEXT NOT NULL UNIQUE,
        rel_path     TEXT NOT NULL,
        size         INTEGER NOT NULL,
        mtime        REAL NOT NULL,
        content_hash TEXT,
        status       TEXT NOT NULL DEFAULT 'pending',
        error        TEXT
    );
    CREATE INDEX files_root ON files(root_id);
    """,
    """
    ALTER TABLE files ADD COLUMN chunk_count INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE index_meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
]


def migrate(conn: sqlite3.Connection) -> None:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
        conn.executescript(f"BEGIN;{script}PRAGMA user_version = {number};COMMIT;")


class Database:
    """Opens a short-lived connection per use. Cheap for SQLite and safe across threads."""

    def __init__(self, data_dir: Path = DEFAULT_DATA_DIR) -> None:
        self.data_dir = data_dir
        self.path = data_dir / "lumen.db"
        self._ready = False

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if not self._ready:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.path) as conn:
                migrate(conn)
            self._ready = True
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()
