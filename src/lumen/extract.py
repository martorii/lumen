"""Turn a file into text plus a location map (step 3).

The extracted text is the single coordinate system: chunks refer to it by `char_start` /
`char_end`, and a PDF keeps a `PageSpan` per page so a chunk can be tied back to its page.
Nothing here talks to a model or to the index.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import pymupdf

MARKDOWN_EXTS = frozenset({".md", ".markdown"})
PLAIN_EXTS = frozenset({".txt", ".text", ".csv", ".tsv", ".json", ".jsonl", ".log", ".rst"})
CODE_EXTS = frozenset(
    {
        ".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".c", ".h", ".cpp", ".hpp", ".cs", ".go",
        ".rs", ".rb", ".php", ".swift", ".kt", ".sh", ".zsh", ".sql", ".html", ".css", ".scss",
        ".yaml", ".yml", ".toml", ".ini", ".xml",
    }
)  # fmt: skip
PDF_EXTS = frozenset({".pdf"})

PAGE_SEPARATOR = "\n\n"
_SNIFF_BYTES = 8192


class ExtractStatus(StrEnum):
    OK = "ok"
    NO_TEXT = "no_text"  # readable file, but nothing to index (e.g. a scanned PDF)
    UNSUPPORTED = "unsupported"  # unknown extension or binary content
    ERROR = "error"  # unreadable or corrupt


class DocKind(StrEnum):
    TEXT = "text"
    MARKDOWN = "markdown"
    PDF = "pdf"


@dataclass(frozen=True)
class PageSpan:
    """Where one PDF page sits in the extracted text (`text[char_start:char_end]`)."""

    number: int  # 1-based
    char_start: int
    char_end: int


@dataclass(frozen=True)
class ExtractedDocument:
    status: ExtractStatus
    kind: DocKind | None = None
    text: str = ""
    pages: tuple[PageSpan, ...] = field(default=())
    encoding: str | None = None
    error: str | None = None


def kind_for(path: Path) -> DocKind | None:
    ext = path.suffix.lower()
    if ext in PDF_EXTS:
        return DocKind.PDF
    if ext in MARKDOWN_EXTS:
        return DocKind.MARKDOWN
    if ext in PLAIN_EXTS or ext in CODE_EXTS:
        return DocKind.TEXT
    return None


def extract(path: Path) -> ExtractedDocument:
    """Extract text from `path`. Never raises for bad content: the status says what happened."""
    kind = kind_for(path)
    if kind is None:
        return ExtractedDocument(ExtractStatus.UNSUPPORTED, error=f"unsupported type {path.suffix}")
    try:
        if kind is DocKind.PDF:
            return _extract_pdf(path)
        return _extract_text(path, kind)
    except OSError as exc:
        return ExtractedDocument(ExtractStatus.ERROR, kind=kind, error=str(exc))


def decode_bytes(data: bytes) -> tuple[str, str]:
    """Decode text bytes, returning (text, encoding). UTF-8 first, then a cheap fallback guess."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16"), "utf-16"
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    # Not UTF-8: western-European Mac/Windows text is the realistic case for EN/DE/ES files.
    try:
        return data.decode("cp1252"), "cp1252"
    except UnicodeDecodeError:
        return data.decode("latin-1"), "latin-1"


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _extract_text(path: Path, kind: DocKind) -> ExtractedDocument:
    data = path.read_bytes()
    is_utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    if not is_utf16 and b"\x00" in data[:_SNIFF_BYTES]:
        return ExtractedDocument(ExtractStatus.UNSUPPORTED, kind=kind, error="binary content")
    raw, encoding = decode_bytes(data)
    text = normalize_newlines(raw)
    if not text.strip():
        return ExtractedDocument(ExtractStatus.NO_TEXT, kind=kind, encoding=encoding)
    return ExtractedDocument(ExtractStatus.OK, kind=kind, text=text, encoding=encoding)


def _extract_pdf(path: Path) -> ExtractedDocument:
    try:
        with pymupdf.open(path) as pdf:  # type: ignore[no-untyped-call]
            if pdf.needs_pass:
                return ExtractedDocument(
                    ExtractStatus.ERROR, kind=DocKind.PDF, error="PDF is password protected"
                )
            page_texts = [
                (index + 1, normalize_newlines(page.get_text("text")).strip())
                for index, page in enumerate(pdf)
            ]
    except (pymupdf.FileDataError, pymupdf.EmptyFileError, RuntimeError, ValueError) as exc:
        return ExtractedDocument(ExtractStatus.ERROR, kind=DocKind.PDF, error=str(exc))

    parts: list[str] = []
    spans: list[PageSpan] = []
    cursor = 0
    for number, page_text in page_texts:
        if not page_text:
            continue  # blank or image-only page: no span, so no chunk can point at it
        if parts:
            cursor += len(PAGE_SEPARATOR)
        spans.append(PageSpan(number, cursor, cursor + len(page_text)))
        parts.append(page_text)
        cursor += len(page_text)
    if not spans:
        return ExtractedDocument(ExtractStatus.NO_TEXT, kind=DocKind.PDF)
    return ExtractedDocument(
        ExtractStatus.OK, kind=DocKind.PDF, text=PAGE_SEPARATOR.join(parts), pages=tuple(spans)
    )
