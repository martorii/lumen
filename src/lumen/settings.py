"""Persistent settings stored in the `settings` table (schema comes from db.migrate)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pydantic import BaseModel

from .db import DEFAULT_DATA_DIR, migrate


class Settings(BaseModel):
    base_url: str = "http://localhost:1234/v1"
    chat_model: str = "google/gemma-4-e4b"
    embedding_model: str = "text-embedding-embeddinggemma-300m"
    # Extra folder or file names to hide, comma-separated. Dotfiles are always hidden.
    ignore_names: str = ""


class SettingsStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        migrate(conn)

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
