from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from lumen.chunk import (
    DEFAULT_CONFIG,
    ChunkConfig,
    chunk_document,
    estimate_tokens,
)
from lumen.extract import DocKind, ExtractedDocument, ExtractStatus, extract

CORPUS = Path(__file__).parent / "fixtures" / "corpus"

EXPECTED_STATUS = {
    "en_guide.md": ExtractStatus.OK,
    "de_notizen.md": ExtractStatus.OK,
    "es_resumen.txt": ExtractStatus.OK,
    "en_story.txt": ExtractStatus.OK,
    "people.csv": ExtractStatus.OK,
    "helper.py": ExtractStatus.OK,
    "data.json": ExtractStatus.OK,
    "latin1_note.txt": ExtractStatus.OK,
    "report.pdf": ExtractStatus.OK,
    "scan.pdf": ExtractStatus.NO_TEXT,
}


def text_doc(text: str, kind: DocKind = DocKind.TEXT) -> ExtractedDocument:
    return ExtractedDocument(ExtractStatus.OK, kind=kind, text=text)


@pytest.mark.parametrize(("name", "status"), EXPECTED_STATUS.items())
def test_fixture_status(name: str, status: ExtractStatus) -> None:
    assert extract(CORPUS / name).status is status


def test_scanned_pdf_has_no_text_and_no_chunks() -> None:
    doc = extract(CORPUS / "scan.pdf")
    assert doc.status is ExtractStatus.NO_TEXT
    assert doc.text == ""
    assert chunk_document(doc) == []


def test_unsupported_and_missing_and_binary(tmp_path: Path) -> None:
    assert extract(CORPUS / "nope.xyz").status is ExtractStatus.UNSUPPORTED
    binary = tmp_path / "b.txt"
    binary.write_bytes(b"abc\x00\x01\x02")
    assert extract(binary).status is ExtractStatus.UNSUPPORTED
    assert extract(tmp_path / "missing.txt").status is ExtractStatus.ERROR
    empty = tmp_path / "e.md"
    empty.write_text("  \n\n")
    assert extract(empty).status is ExtractStatus.NO_TEXT


def test_corrupt_pdf_is_an_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf at all")
    assert extract(bad).status is ExtractStatus.ERROR


def test_pdf_chunks_carry_pages_and_never_span_two() -> None:
    doc = extract(CORPUS / "report.pdf")
    assert [p.number for p in doc.pages] == [1, 2, 3]
    chunks = chunk_document(doc)
    assert {c.page for c in chunks} == {1, 2, 3}
    assert sum(1 for c in chunks if c.page == 2) >= 2  # the long page is split
    spans = {p.number: (p.char_start, p.char_end) for p in doc.pages}
    markers = {1: "ALPHA", 2: "BETA", 3: "GAMMA"}
    for chunk in chunks:
        assert chunk.page is not None
        start, end = spans[chunk.page]
        assert start <= chunk.char_start and chunk.char_end <= end
        for page, marker in markers.items():
            if marker in chunk.text:
                assert chunk.page == page
        assert chunk.line_start is None and chunk.heading_path is None


def test_markdown_heading_paths() -> None:
    chunks = chunk_document(extract(CORPUS / "en_guide.md"))
    paths = [c.heading_path for c in chunks]
    assert paths == [
        ("Lumen User Guide",),
        ("Lumen User Guide", "Getting started"),
        ("Lumen User Guide", "Getting started", "Adding a folder"),
        ("Lumen User Guide", "Getting started", "Rescanning"),
        ("Lumen User Guide", "Searching"),
        ("Lumen User Guide", "Troubleshooting"),
    ]
    # '#' lines inside a code fence are not headings
    searching = chunks[4]
    assert "## neither is this" in searching.text
    assert all(c.page is None for c in chunks)


def test_markdown_without_leading_heading_has_empty_path() -> None:
    chunks = chunk_document(text_doc("intro text\n\n# Title\n\nbody\n", DocKind.MARKDOWN))
    assert [c.heading_path for c in chunks] == [(), ("Title",)]


def test_text_line_ranges() -> None:
    chunks = chunk_document(extract(CORPUS / "es_resumen.txt"))
    assert len(chunks) == 1
    assert (chunks[0].line_start, chunks[0].line_end) == (1, 6)
    text = "a\n\nb\nc\n\nd"
    config = ChunkConfig(target_chars=1, max_chars=10, overlap_chars=0, overlap_ceiling_chars=0)
    chunks = chunk_document(text_doc(text), config)
    assert [(c.text, c.line_start, c.line_end) for c in chunks] == [
        ("a", 1, 1),
        ("b\nc", 3, 4),
        ("d", 6, 6),
    ]


@pytest.mark.parametrize(
    ("name", "needles"),
    [
        ("de_notizen.md", ["Größe", "Düsseldorf", "Köln", "München", "Prüfung"]),
        ("es_resumen.txt", ["señor", "Muñoz", "reunión", "mañana", "niños", "canción"]),
        ("people.csv", ["Zoë", "José", "Málaga", "Köln"]),
        ("latin1_note.txt", ["Grüße", "Köln"]),  # non-UTF-8 file, decoded by the fallback
        ("data.json", ["München", "café"]),
    ],
)
def test_accents_survive(name: str, needles: list[str]) -> None:
    doc = extract(CORPUS / name)
    for needle in needles:
        assert needle in doc.text
    assert needle in "".join(c.text for c in chunk_document(doc))


def test_pdf_accents_survive() -> None:
    text = extract(CORPUS / "report.pdf").text
    for needle in ["Prüfung", "señor", "Muñoz", "mañana", "Größere"]:
        assert needle in text


def test_utf16_and_crlf(tmp_path: Path) -> None:
    f = tmp_path / "w.txt"
    f.write_bytes("zeile eins\r\nzeile zwei ü\r\n".encode("utf-16"))
    doc = extract(f)
    assert doc.text == "zeile eins\nzeile zwei ü\n"
    assert doc.encoding == "utf-16"


# --- size and overlap ----------------------------------------------------------------------


def long_text(paragraphs: int, sentence_count: int = 3) -> str:
    sentence = "Die Größe der Änderung wurde im Büro geprüft und bestätigt. "
    return "\n\n".join(sentence * sentence_count + f"({i})" for i in range(paragraphs))


def test_size_and_overlap_bounds() -> None:
    doc = text_doc(long_text(200))
    chunks = chunk_document(doc)
    assert len(chunks) > 5
    cfg = DEFAULT_CONFIG
    for chunk in chunks:
        assert estimate_tokens(chunk.text) <= 600
        assert len(chunk.text) <= cfg.max_chars
    for chunk in chunks[:-1]:
        assert estimate_tokens(chunk.text) >= 250  # not tiny unless it is the last
    overlaps = [
        prev.char_end - nxt.char_start for prev, nxt in zip(chunks, chunks[1:], strict=False)
    ]
    assert all(0 <= o <= cfg.overlap_ceiling_chars for o in overlaps)
    assert any(o > 0 for o in overlaps)
    mean = sum(overlaps) / len(overlaps)
    assert 0.05 * cfg.target_chars <= mean <= 0.25 * cfg.target_chars
    # chunks make progress and cover the text
    assert chunks[0].char_start == 0
    assert chunks[-1].char_end == len(doc.text.rstrip())
    assert all(a.char_start < b.char_start for a, b in zip(chunks, chunks[1:], strict=False))
    assert all(b.char_start <= a.char_end for a, b in zip(chunks, chunks[1:], strict=False))


def test_oversized_paragraph_is_split_within_max() -> None:
    csv = "\n".join(f"{i},name {i},Köln,{'x' * 40}" for i in range(2000))  # no blank lines
    chunks = chunk_document(text_doc(csv))
    assert len(chunks) > 3
    assert all(len(c.text) <= DEFAULT_CONFIG.max_chars for c in chunks)
    assert "".join(c.text for c in chunks).count("name 1999") >= 1


def test_unbroken_text_is_hard_split_within_max() -> None:
    chunks = chunk_document(text_doc("x" * 20000))
    assert len(chunks) >= 8
    assert all(len(c.text) <= DEFAULT_CONFIG.max_chars for c in chunks)


# --- the offsets invariant -----------------------------------------------------------------

FRAGMENTS = st.sampled_from(
    ["word ", "Größe ", "señor ", "\n", "\n\n", "\n\n\n", "# Heading\n", "## Sub\n", "```\n",
     "~~~\n", "  ", "\t", "x" * 300, "line of text.\n", "ñ", "é"]
)  # fmt: skip


@settings(max_examples=200, deadline=None)
@given(
    parts=st.lists(FRAGMENTS, min_size=0, max_size=400),
    markdown=st.booleans(),
    target=st.integers(min_value=20, max_value=2000),
)
def test_chunk_text_equals_slice_of_extracted_text(
    parts: list[str], markdown: bool, target: int
) -> None:
    text = "".join(parts)
    config = ChunkConfig(
        target_chars=target,
        max_chars=target * 6 // 5,
        overlap_chars=target * 15 // 100,
        overlap_ceiling_chars=target // 5,
    )
    doc = text_doc(text, DocKind.MARKDOWN if markdown else DocKind.TEXT)
    chunks = chunk_document(doc, config)
    assert (not chunks) == (not text.strip())
    for chunk in chunks:
        assert doc.text[chunk.char_start : chunk.char_end] == chunk.text
        assert chunk.text.strip() == chunk.text and chunk.text
        assert len(chunk.text) <= config.max_chars
        assert chunk.line_start is not None and chunk.line_end is not None
        assert chunk.line_start <= chunk.line_end
        assert text[: chunk.char_start].count("\n") + 1 == chunk.line_start


@pytest.mark.parametrize("name", [n for n in EXPECTED_STATUS if n != "scan.pdf"])
def test_fixture_chunks_equal_slices(name: str) -> None:
    doc = extract(CORPUS / name)
    chunks = chunk_document(doc)
    assert chunks
    for chunk in chunks:
        assert doc.text[chunk.char_start : chunk.char_end] == chunk.text
