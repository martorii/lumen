"""Persistent settings in SQLite. Step 2 adds the full schema and migrations around this."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pydantic import BaseModel

DEFAULT_DATA_DIR = Path.home() / "Library" / "Application Support" / "Lumen"


class Settings(BaseModel):
    base_url: str = "http://localhost:1234/v1"
    chat_model: str = "google/gemma-4-e4b"
    embedding_model: str = "text-embedding-nomic-embed-text-v1.5"


class SettingsStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )

    @classmethod
    def open(cls, data_dir: Path = DEFAULT_DATA_DIR) -> SettingsStore:
        data_dir.mkdir(parents=True, exist_ok=True)
        return cls(sqlite3.connect(data_dir / "lumen.db"))

    def load(self) -> Settings:
        rows = dict(self.conn.execute("SELECT key, value FROM settings").fetchall())
        return Settings.model_validate(rows)

    def save(self, settings: Settings) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                settings.model_dump().items(),
            )
