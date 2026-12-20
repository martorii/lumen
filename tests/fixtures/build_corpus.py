"""Regenerates the binary fixtures in corpus/.

Run: uv run python tests/fixtures/build_corpus.py

The generated files are committed, so the test suite never needs to run this.
"""

from pathlib import Path

import pymupdf

OUT = Path(__file__).parent / "corpus"

SENTENCES = [
    "Die Prüfung der Rechnung ergab, dass die Lieferung vollständig und pünktlich war.",
    "La revisión del contrato confirmó que el año fiscal termina en diciembre.",
    "The quarterly report shows steady growth across all regional offices.",
    "Größere Änderungen müssen schriftlich bestätigt werden, bevor sie wirksam sind.",
    "El señor Muñoz presentó el informe en la reunión de la mañana.",
]


def paragraph(seed: int, sentences: int = 5) -> str:
    return " ".join(SENTENCES[(seed + k) % len(SENTENCES)] for k in range(sentences))


def page_text(marker: str, paragraphs: int) -> str:
    body = [f"{marker}"] + [paragraph(i + len(marker)) for i in range(paragraphs)]
    return "\n\n".join(body)


def text_pdf(path: Path) -> None:
    doc = pymupdf.open()
    for marker, paragraphs in (
        ("Seite eins ALPHA", 2),
        ("Página dos BETA", 9),
        ("Page three GAMMA", 2),
    ):
        page = doc.new_page()
        rc = page.insert_textbox(
            pymupdf.Rect(40, 40, 555, 800), page_text(marker, paragraphs), fontsize=9
        )
        assert rc >= 0, f"text overflowed page for {marker}"
    doc.save(path)


def scanned_pdf(path: Path) -> None:
    """Image-only PDF: text is rendered to a bitmap, so there is no text layer."""
    source = pymupdf.open()
    page = source.new_page()
    page.insert_textbox(pymupdf.Rect(40, 40, 555, 400), page_text("Scanned", 2), fontsize=11)
    jpeg = page.get_pixmap(dpi=70).tobytes("jpg", jpg_quality=40)
    doc = pymupdf.open()
    for _ in range(2):
        target = doc.new_page()
        target.insert_image(target.rect, stream=jpeg)
    doc.save(path)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    text_pdf(OUT / "report.pdf")
    scanned_pdf(OUT / "scan.pdf")
