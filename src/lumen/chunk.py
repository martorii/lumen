"""Split extracted text into chunks that carry their location (step 3).

Invariant: `doc.text[chunk.char_start:chunk.char_end] == chunk.text` for every chunk, because a
chunk is always a contiguous slice of the extracted text, never a rebuilt string.

Sizes are estimated at ~4 characters per token, which is close enough for EN/DE/ES and avoids a
tokenizer dependency.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from dataclasses import dataclass

from lumen.extract import DocKind, ExtractedDocument, ExtractStatus

CHARS_PER_TOKEN = 4
TARGET_TOKENS = 500
MAX_TOKENS = 600
OVERLAP_FRACTION = 0.15
# Overlap is made of whole units, so it can only approximate the 15%; this is the hard ceiling.
OVERLAP_CEILING_FRACTION = 0.20

_BLANK_LINE = re.compile(r"\n[ \t]*\n+")
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]*(```|~~~)")


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


@dataclass(frozen=True)
class ChunkConfig:
    target_chars: int = TARGET_TOKENS * CHARS_PER_TOKEN
    max_chars: int = MAX_TOKENS * CHARS_PER_TOKEN
    overlap_chars: int = int(TARGET_TOKENS * CHARS_PER_TOKEN * OVERLAP_FRACTION)
    overlap_ceiling_chars: int = int(TARGET_TOKENS * CHARS_PER_TOKEN * OVERLAP_CEILING_FRACTION)


DEFAULT_CONFIG = ChunkConfig()


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    char_start: int
    char_end: int
    page: int | None = None  # PDF, 1-based
    heading_path: tuple[str, ...] | None = None  # Markdown
    line_start: int | None = None  # text/code/Markdown, 1-based, inclusive
    line_end: int | None = None


Span = tuple[int, int]


def chunk_document(doc: ExtractedDocument, config: ChunkConfig = DEFAULT_CONFIG) -> list[Chunk]:
    if doc.status is not ExtractStatus.OK:
        return []
    if doc.kind is DocKind.PDF:
        chunks = _chunk_pdf(doc, config)
    elif doc.kind is DocKind.MARKDOWN:
        chunks = _chunk_markdown(doc.text, config)
    else:
        chunks = [(span, None, None) for span in _chunk_region(doc.text, 0, len(doc.text), config)]
    return _finalize(doc, chunks)


# --- per-kind drivers: produce (span, page, heading_path) triples ---------------------------

_Raw = tuple[Span, int | None, tuple[str, ...] | None]


def _chunk_pdf(doc: ExtractedDocument, config: ChunkConfig) -> list[_Raw]:
    raw: list[_Raw] = []
    for page in doc.pages:  # each page is chunked on its own, so no chunk crosses a page
        for span in _chunk_region(doc.text, page.char_start, page.char_end, config):
            raw.append((span, page.number, None))
    return raw


def _chunk_markdown(text: str, config: ChunkConfig) -> list[_Raw]:
    raw: list[_Raw] = []
    for start, end, path in _markdown_sections(text):
        for span in _chunk_region(text, start, end, config):
            raw.append((span, None, path))
    return raw


def _markdown_sections(text: str) -> list[tuple[int, int, tuple[str, ...]]]:
    """Split on ATX headings (outside code fences). A section runs from its heading line."""
    starts: list[tuple[int, tuple[str, ...]]] = []
    stack: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    pos = 0
    for line in text.split("\n"):
        fence = _FENCE.match(line)
        if fence:
            marker = fence.group(1)
            if not in_fence:
                in_fence, fence_marker = True, marker
            elif marker == fence_marker:
                in_fence = False
        elif not in_fence:
            heading = _HEADING.match(line)
            if heading:
                level, title = len(heading.group(1)), heading.group(2).strip()
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, title))
                starts.append((pos, tuple(t for _, t in stack)))
        pos += len(line) + 1

    sections: list[tuple[int, int, tuple[str, ...]]] = []
    if not starts or starts[0][0] > 0:
        sections.append((0, starts[0][0] if starts else len(text), ()))
    for i, (start, path) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        sections.append((start, end, path))
    return sections


# --- the packing algorithm ------------------------------------------------------------------


def _chunk_region(text: str, start: int, end: int, config: ChunkConfig) -> list[Span]:
    units = _units(text, start, end, config)
    spans: list[Span] = []
    i = 0
    n = len(units)
    while i < n:
        j = i
        while j + 1 < n and units[j + 1][1] - units[i][0] <= config.target_chars:
            j += 1
        spans.append((units[i][0], units[j][1]))
        if j + 1 >= n:
            break
        # Next chunk re-reads the tail of this one (overlap), but must contain a new unit and
        # must still fit in max_chars with it.
        nxt = i + 1
        while nxt <= j and (
            units[j][1] - units[nxt][0] > config.overlap_ceiling_chars
            or units[j + 1][1] - units[nxt][0] > config.max_chars
        ):
            nxt += 1
        i = nxt
    return spans


def _units(text: str, start: int, end: int, config: ChunkConfig) -> list[Span]:
    """Paragraphs (blank-line separated); any paragraph over max_chars is split further."""
    units: list[Span] = []
    for p_start, p_end in _paragraphs(text, start, end):
        if p_end - p_start <= config.max_chars:
            units.append((p_start, p_end))
        else:
            units.extend(_split_oversized(text, p_start, p_end, config.max_chars))
    return units


def _paragraphs(text: str, start: int, end: int) -> list[Span]:
    spans: list[Span] = []
    cursor = start
    region = text[start:end]
    for match in _BLANK_LINE.finditer(region):
        _append_trimmed(text, spans, cursor, start + match.start())
        cursor = start + match.end()
    _append_trimmed(text, spans, cursor, end)
    return spans


def _append_trimmed(text: str, spans: list[Span], start: int, end: int) -> None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if end > start:
        spans.append((start, end))


def _split_oversized(text: str, start: int, end: int, limit: int) -> list[Span]:
    """Split a long paragraph at line breaks, then whitespace, then (last resort) anywhere."""
    spans: list[Span] = []
    cursor = start
    while cursor < end:
        hard_end = min(cursor + limit, end)
        if hard_end == end:
            cut = end
        else:
            cut = _last_break(text, cursor, hard_end)
        _append_trimmed(text, spans, cursor, cut)
        cursor = cut
    return spans


def _last_break(text: str, start: int, hard_end: int) -> int:
    newline = text.rfind("\n", start, hard_end)
    if newline > start:
        return newline + 1
    space = max(text.rfind(" ", start, hard_end), text.rfind("\t", start, hard_end))
    if space > start:
        return space + 1
    return hard_end


# --- metadata -------------------------------------------------------------------------------


def _finalize(doc: ExtractedDocument, raw: list[_Raw]) -> list[Chunk]:
    text = doc.text
    line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
    with_lines = doc.kind is not DocKind.PDF
    chunks: list[Chunk] = []
    for index, ((start, end), page, path) in enumerate(raw):
        line_start = line_end = None
        if with_lines:
            line_start = bisect_right(line_starts, start)
            line_end = bisect_right(line_starts, end - 1)
        chunks.append(
            Chunk(
                index=index,
                text=text[start:end],
                char_start=start,
                char_end=end,
                page=page,
                heading_path=path,
                line_start=line_start,
                line_end=line_end,
            )
        )
    return chunks
