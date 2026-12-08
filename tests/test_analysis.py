"""Análisis de páginas y diagnóstico del documento."""

from __future__ import annotations

import pytest

from bookforge.core.models import DocumentKind
from bookforge.core.pdf.analyzer import (
    PageKind,
    PageStats,
    build_page_stats,
    count_heading_candidates,
    garbled_ratio,
    median_visible_chars,
)
from bookforge.core.pdf.diagnosis import (
    Diagnosis,
    Severity,
    Verdict,
    classify,
    diagnose,
    report_summary,
)
from bookforge.core.pdf.poppler import (
    ImageEntry,
    OutlineItem,
    PdfInfo,
    TextLine,
    XmlDocument,
    XmlPage,
    parse_pdftohtml_xml,
)
from factories import (
    FIXTURES,
    blank_page,
    calibre,
    ocr_tools,
    report,
    scanned_page,
    text_page,
)

NEW = (9, 20, 0)
OLD = (9, 19, 0)

# ------------------------------------------------------------ Páginas


@pytest.mark.parametrize(
    ("visible", "total", "coverage", "expected"),
    [
        (1800, 1800, 0.0, PageKind.TEXT),
        (1800, 1800, 1.0, PageKind.TEXT),  # texto visible sobre una imagen de fondo
        (0, 1500, 1.0, PageKind.OCR),  # escaneo con capa OCR invisible
        (20, 1500, 1.0, PageKind.OCR),  # número de página visible + capa OCR
        (0, 0, 0.9, PageKind.IMAGE),
        (0, 10, 0.9, PageKind.IMAGE),  # muy poco texto oculto: no es una capa OCR
        (12, 12, 0.0, PageKind.TEXT),  # portadilla con una palabra
        (0, 0, 0.1, PageKind.BLANK),
    ],
)
def test_page_kind(visible: int, total: int, coverage: float, expected: PageKind) -> None:
    page = PageStats(1, 595, 842, visible, total, 1 if coverage else 0, coverage)
    assert page.kind is expected


def test_build_page_stats_combines_tools() -> None:
    info = PdfInfo(pages=3, page_width=595, page_height=842)
    visible = XmlDocument(
        [XmlPage(1, 595, 842, [TextLine("Hola mundo " * 10, 12)]), XmlPage(2, 595, 842)], []
    )
    total = XmlDocument(
        [
            XmlPage(1, 595, 842, [TextLine("Hola mundo " * 10, 12)]),
            XmlPage(2, 595, 842, [TextLine("texto oculto " * 20, 12)]),
        ],
        [],
    )
    images = [
        ImageEntry(2, "image", 1240, 1754, 150, 150),  # cubre la página 2
        ImageEntry(2, "smask", 1240, 1754, 150, 150),  # las máscaras no cuentan
        ImageEntry(3, "image", 620, 877, 150, 150),  # un cuarto de la página 3
    ]
    pages = build_page_stats(last_page=3, info=info, visible=visible, total=total, images=images)
    assert [page.kind for page in pages] == [PageKind.TEXT, PageKind.OCR, PageKind.BLANK]
    assert pages[1].image_count == 1
    assert pages[1].image_coverage == pytest.approx(1.0, abs=0.01)
    assert pages[2].image_coverage == pytest.approx(0.25, abs=0.01)
    assert pages[2].width == 595  # sin datos de pdftohtml se usa el tamaño de pdfinfo


def test_build_page_stats_without_hidden_text_pass() -> None:
    info = PdfInfo(pages=1)
    visible = XmlDocument([XmlPage(1, 612, 792, [TextLine("x" * 100, 10)])], [])
    pages = build_page_stats(last_page=1, info=info, visible=visible, total=None, images=None)
    assert pages[0].total_chars == pages[0].visible_chars == 100


def test_count_heading_candidates() -> None:
    xml = (FIXTURES / "pdftohtml_visible.xml").read_text(encoding="utf-8")
    # Cuerpo a 12 pt; «Capítulo primero» (28 pt) y «Capítulo segundo» (18 pt) destacan.
    assert count_heading_candidates(parse_pdftohtml_xml(xml)) == 2
    assert count_heading_candidates(XmlDocument([], [])) == 0


def test_garbled_ratio() -> None:
    assert garbled_ratio("Texto normal con acentos: áéíóú ñ") == 0.0
    assert garbled_ratio("ab") == pytest.approx(0.6)
    assert garbled_ratio("���� ab") == pytest.approx(4 / 6)
    assert garbled_ratio("   ") == 0.0


def test_median_visible_chars() -> None:
    assert median_visible_chars([]) == 0.0
    assert median_visible_chars([text_page(1, 10), text_page(2, 30), text_page(3, 50)]) == 30


def test_report_properties() -> None:
    sample = report(
        [text_page(1, 1200), text_page(2, 1200, width=842, height=595)],
        page_count=10,
        title="Microsoft Word - El ingenioso hidalgo.docx",
        author="Administrator",
        words=500,
    )
    assert sample.analyzed_pages == 2
    assert sample.estimated_words == 2500
    assert sample.landscape_ratio == 0.5
    assert sample.suggested_title == "El ingenioso hidalgo"
    assert sample.suggested_author is None
    untitled = report([text_page(1)], title="untitled")
    assert untitled.suggested_title == "ejemplo"  # del nombre del archivo


# ---------------------------------------------------------- Clasificación


def test_classify_text() -> None:
    assert classify(report([text_page(n) for n in range(1, 21)])) is DocumentKind.TEXT


def test_classify_scanned() -> None:
    pages = [scanned_page(n) for n in range(1, 21)]
    assert classify(report(pages)) is DocumentKind.SCANNED


def test_classify_ocr_scanned() -> None:
    pages = [scanned_page(n, hidden_chars=1500) for n in range(1, 21)]
    assert classify(report(pages)) is DocumentKind.OCR_SCANNED


def test_classify_partially_ocr_scanned() -> None:
    # 30 % con OCR, 35 % solo imagen y 35 % texto: escaneado con OCR incompleto.
    pages = (
        [scanned_page(n, 1500) for n in range(1, 7)]
        + [scanned_page(n) for n in range(7, 14)]
        + [text_page(n) for n in range(14, 21)]
    )
    assert classify(report(pages)) is DocumentKind.OCR_SCANNED
    # Si la mayoría de las páginas no tiene texto, manda el escaneado (se ofrece OCR).
    pages = [scanned_page(n, 1500) for n in range(1, 9)] + [scanned_page(n) for n in range(9, 21)]
    assert classify(report(pages)) is DocumentKind.SCANNED


def test_classify_mixed() -> None:
    pages = [text_page(n) for n in range(1, 17)] + [scanned_page(n) for n in range(17, 21)]
    assert classify(report(pages)) is DocumentKind.MIXED


def test_classify_image_heavy() -> None:
    pages = [text_page(n, 120, images=1, coverage=0.45) for n in range(1, 21)]
    assert classify(report(pages)) is DocumentKind.IMAGE_HEAVY


def test_classify_ignores_blank_pages() -> None:
    pages = [text_page(n) for n in range(1, 11)] + [blank_page(n) for n in range(11, 31)]
    assert classify(report(pages)) is DocumentKind.TEXT
    assert classify(report([blank_page(1), blank_page(2)])) is DocumentKind.EMPTY


def test_classify_unknown_without_text() -> None:
    assert classify(report([text_page(1)], text_available=False)) is DocumentKind.UNKNOWN


# ------------------------------------------------------------- Diagnóstico


def _codes(diagnosis: Diagnosis) -> list[str]:
    return [finding.code for finding in diagnosis.findings]


def test_diagnose_text_document_is_good() -> None:
    outline = [OutlineItem("Uno", 1, 1), OutlineItem("Uno.1", 2, 2), OutlineItem("Dos", 5, 1)]
    result = diagnose(
        report([text_page(n) for n in range(1, 21)], outline=outline),
        calibre=calibre(OLD),
        ocr=None,
    )
    assert result.kind is DocumentKind.TEXT
    assert result.verdict is Verdict.GOOD
    assert result.headline == "Apto para convertir"
    assert _codes(result)[0] == "text"
    assert "outline" in _codes(result)
    outline_finding = next(f for f in result.findings if f.code == "outline")
    assert outline_finding.title == "Índice con 3 entradas"
    assert "2 capítulos principales" in outline_finding.detail
    assert not result.recommendation.offer_ocr
    assert result.worst is Severity.OK


def test_diagnose_without_outline_mentions_headings() -> None:
    result = diagnose(
        report([text_page(n) for n in range(1, 21)], headings=12), calibre=calibre(), ocr=None
    )
    finding = next(f for f in result.findings if f.code == "no-outline")
    assert "12" in finding.detail


def test_diagnose_scanned_with_ocr_available() -> None:
    pages = [scanned_page(n) for n in range(1, 21)]
    result = diagnose(report(pages, language="fr"), calibre=calibre(NEW), ocr=ocr_tools())
    assert result.kind is DocumentKind.SCANNED
    assert result.verdict is Verdict.POOR
    assert result.headline == "No apto sin OCR: es un escaneado"
    assert result.recommendation.offer_ocr
    assert result.recommendation.ocr_default
    assert {"scanned", "ocr-available", "images-engine"} <= set(_codes(result))
    ocr_finding = next(f for f in result.findings if f.code == "ocr-available")
    assert "tesseract-data-fra" in ocr_finding.detail  # falta el idioma del libro


def test_diagnose_scanned_without_ocr_tools() -> None:
    pages = [scanned_page(n) for n in range(1, 21)]
    result = diagnose(report(pages), calibre=calibre(OLD), ocr=None)
    assert result.verdict is Verdict.POOR
    assert not result.recommendation.offer_ocr
    missing = next(f for f in result.findings if f.code == "ocr-missing")
    assert "paru -S ocrmypdf" in missing.detail
    assert "9.20" in missing.detail
    assert "images-engine" not in _codes(result)


def test_diagnose_scanned_with_ocr_but_old_calibre() -> None:
    pages = [scanned_page(n) for n in range(1, 21)]
    result = diagnose(report(pages), calibre=calibre(OLD), ocr=ocr_tools())
    assert "ocr-needs-calibre" in _codes(result)
    assert not result.recommendation.offer_ocr


@pytest.mark.parametrize(
    ("version", "verdict", "code"),
    [(NEW, Verdict.ACCEPTABLE, "ocr-layer"), (OLD, Verdict.POOR, "ocr-layer-unsupported")],
)
def test_diagnose_ocr_scanned_depends_on_calibre(
    version: tuple[int, ...], verdict: Verdict, code: str
) -> None:
    pages = [scanned_page(n, hidden_chars=1500) for n in range(1, 21)]
    result = diagnose(report(pages), calibre=calibre(version), ocr=None)
    assert result.kind is DocumentKind.OCR_SCANNED
    assert result.verdict is verdict
    assert _codes(result)[0] == code


def test_diagnose_mixed_document() -> None:
    pages = [text_page(n) for n in range(1, 17)] + [scanned_page(n) for n in range(17, 21)]
    result = diagnose(report(pages), calibre=calibre(NEW), ocr=ocr_tools())
    assert result.kind is DocumentKind.MIXED
    assert result.verdict is Verdict.ACCEPTABLE
    assert result.findings[0].title == "4 páginas no tienen texto"
    assert result.recommendation.offer_ocr
    assert not result.recommendation.ocr_default


def test_diagnose_garbled_text_suggests_forced_ocr() -> None:
    pages = [text_page(n) for n in range(1, 21)]
    result = diagnose(report(pages, garbled=0.5), calibre=calibre(NEW), ocr=ocr_tools())
    assert result.verdict is Verdict.POOR
    garbled = next(f for f in result.findings if f.code == "garbled")
    assert garbled.severity is Severity.ERROR
    assert "50 %" in garbled.detail
    assert result.recommendation.ocr_force
    assert result.recommendation.offer_ocr


def test_diagnose_empty_document() -> None:
    result = diagnose(report([blank_page(1), blank_page(2)]), calibre=calibre(), ocr=None)
    assert result.kind is DocumentKind.EMPTY
    assert result.verdict is Verdict.POOR
    assert "no-outline" not in _codes(result)


def test_diagnose_unknown_document() -> None:
    result = diagnose(report([text_page(1)], text_available=False), calibre=None, ocr=None)
    assert result.kind is DocumentKind.UNKNOWN
    assert result.verdict is Verdict.ACCEPTABLE
    assert result.headline == "Sin diagnóstico del contenido"


def test_diagnose_extra_findings() -> None:
    pages = [text_page(n, width=842, height=595) for n in range(1, 401)]
    result = diagnose(
        report(pages, page_count=900, encrypted=True, warnings=["Falló la miniatura: x"]),
        calibre=calibre(),
        ocr=None,
    )
    assert {"landscape", "restricted", "long", "partial", "analysis-warning"} <= set(_codes(result))
    partial = next(f for f in result.findings if f.code == "partial")
    assert partial.detail == "Se analizaron las primeras 400 de 900 páginas."


def test_report_summary() -> None:
    sample = report([text_page(n) for n in range(1, 21)], page_count=312, words=20_000)
    assert report_summary(sample) == "312 páginas · ~312 000 palabras · Español"
    single = report([text_page(1)], language=None, words=0)
    assert report_summary(single) == "1 página"
