"""Objetos de ejemplo para las pruebas (sin herramientas externas)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from bookforge.core.calibre import CalibreInstallation, InstallKind, parse_help_options
from bookforge.core.ocr import OcrTools
from bookforge.core.pdf.analyzer import PageStats, PdfReport
from bookforge.core.pdf.poppler import OutlineItem, PdfInfo

FIXTURES = Path(__file__).parent / "fixtures"
HELP_OPTIONS = parse_help_options((FIXTURES / "calibre_help.txt").read_text(encoding="utf-8"))


def calibre(
    version: tuple[int, ...] | None = (9, 19, 0),
    *,
    options: frozenset[str] | None = None,
    kind: InstallKind = InstallKind.SYSTEM,
    command: tuple[str, ...] = ("ebook-convert",),
) -> CalibreInstallation:
    return CalibreInstallation(command, kind, version, HELP_OPTIONS if options is None else options)


def ocr_tools(languages: Sequence[str] = ("eng", "spa")) -> OcrTools:
    return OcrTools("ocrmypdf", "tesseract", frozenset(languages))


def text_page(number: int, chars: int = 1800, **extra: float) -> PageStats:
    return PageStats(
        number,
        float(extra.get("width", 595)),
        float(extra.get("height", 842)),
        chars,
        chars,
        int(extra.get("images", 0)),
        float(extra.get("coverage", 0.0)),
    )


def scanned_page(number: int, hidden_chars: int = 0) -> PageStats:
    """Página escaneada: una imagen que la cubre, con o sin capa OCR invisible."""
    return PageStats(number, 595.0, 842.0, 0, hidden_chars, 1, 1.0)


def blank_page(number: int) -> PageStats:
    return PageStats(number, 595.0, 842.0, 0, 0, 0, 0.0)


def report(
    pages: Sequence[PageStats],
    *,
    page_count: int | None = None,
    outline: Sequence[OutlineItem] = (),
    language: str | None = "es",
    garbled: float = 0.0,
    headings: int = 0,
    encrypted: bool = False,
    text_available: bool = True,
    warnings: Sequence[str] = (),
    title: str | None = None,
    author: str | None = None,
    words: int | None = None,
) -> PdfReport:
    info = PdfInfo(
        pages=page_count if page_count is not None else len(pages),
        title=title,
        author=author,
        encrypted=encrypted,
        page_width=595.0,
        page_height=842.0,
    )
    return PdfReport(
        path=Path("/libros/ejemplo.pdf"),
        file_size=1_234_567,
        info=info,
        pages=list(pages),
        outline=list(outline),
        text_available=text_available,
        heading_candidates=headings,
        word_count=words if words is not None else sum(p.visible_chars for p in pages) // 6,
        language=language,
        garbled_ratio=garbled,
        warnings=list(warnings),
    )
