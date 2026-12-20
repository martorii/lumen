"""The LanceDB `chunks` table: one row per chunk, a vector, and a full-text index on `text`."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import lancedb
import pyarrow as pa
from lancedb.index import FTS

from .chunk import Chunk

TABLE = "chunks"


@dataclass(frozen=True)
class FileInfo:
    file_id: int
    root_id: int
    path: str
    rel_path: str
    ext: str
    content_hash: str


def chunk_schema(dimension: int) -> pa.Schema:
    return pa.schema(
        [
            ("chunk_id", pa.string()),
            ("file_id", pa.int64()),
            ("root_id", pa.int64()),
            ("path", pa.string()),  # absolute, used for prefix scoping
            ("rel_path", pa.string()),
            ("ext", pa.string()),
            ("text", pa.string()),
            ("vector", pa.list_(pa.float32(), dimension)),
            ("page", pa.int32()),
            ("heading_path", pa.list_(pa.string())),
            ("line_start", pa.int32()),
            ("line_end", pa.int32()),
            ("char_start", pa.int32()),
            ("char_end", pa.int32()),
            ("content_hash", pa.string()),
            ("embed_model", pa.string()),
        ]
    )


class VectorStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._db: Any = None

    @property
    def db(self) -> Any:
        if self._db is None:
            self.directory.mkdir(parents=True, exist_ok=True)
            self._db = lancedb.connect(str(self.directory))
        return self._db

    def exists(self) -> bool:
        return bool(self.db.table_exists([TABLE]))

    def _table(self) -> Any:
        return self.db.open_table(TABLE)

    def reset(self, dimension: int) -> None:
        """Drop everything and start an empty table with this vector dimension."""
        self.db.drop_table(TABLE, ignore_missing=True)
        self.db.create_table(TABLE, schema=chunk_schema(dimension))

    def dimension(self) -> int | None:
        if not self.exists():
            return None
        vector_type = self._table().schema.field("vector").type
        return int(vector_type.list_size)

    def count(self) -> int:
        return int(self._table().count_rows()) if self.exists() else 0

    def replace_file(
        self,
        info: FileInfo,
        chunks: Sequence[Chunk],
        vectors: Sequence[Sequence[float]],
        embed_model: str,
    ) -> None:
        """Swap in the chunks of one file (delete the old rows, add the new ones)."""
        table = self._table()
        table.delete(f"file_id = {int(info.file_id)}")
        if not chunks:
            return
        table.add(
            [
                {
                    "chunk_id": f"{info.file_id}:{chunk.index}",
                    "file_id": info.file_id,
                    "root_id": info.root_id,
                    "path": info.path,
                    "rel_path": info.rel_path,
                    "ext": info.ext,
                    "text": chunk.text,
                    "vector": [float(x) for x in vector],
                    "page": chunk.page,
                    "heading_path": list(chunk.heading_path)
                    if chunk.heading_path is not None
                    else None,
                    "line_start": chunk.line_start,
                    "line_end": chunk.line_end,
                    "char_start": chunk.char_start,
                    "char_end": chunk.char_end,
                    "content_hash": info.content_hash,
                    "embed_model": embed_model,
                }
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
        )

    def delete_files(self, file_ids: Sequence[int]) -> None:
        if file_ids and self.exists():
            ids = ", ".join(str(int(i)) for i in file_ids)
            self._table().delete(f"file_id IN ({ids})")

    def delete_root(self, root_id: int) -> None:
        if self.exists():
            self._table().delete(f"root_id = {int(root_id)}")

    def refresh_fts(self) -> None:
        """(Re)build the FTS index: simple tokenizer, lowercase, ASCII folding, no stemming."""
        if self.count() == 0:
            return
        self._table().create_index(
            "text",
            config=FTS(
                base_tokenizer="simple",
                lower_case=True,
                ascii_folding=True,
                stem=False,
                remove_stop_words=False,
            ),
            replace=True,
        )

    def has_fts(self) -> bool:
        return self.exists() and any(
            index.index_type == "FTS" and "text" in index.columns
            for index in self._table().list_indices()
        )

    def keyword_search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = (
            self._table().search(query, query_type="fts").limit(limit).to_list()
        )
        return rows
