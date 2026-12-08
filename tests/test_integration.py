"""Pruebas con Poppler y Calibre reales.

Se omiten automáticamente si las herramientas no están instaladas. En CachyOS:

    sudo pacman -S calibre poppler
    python -m pytest -m integration
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest

from bookforge.core.calibre import locate_calibre
from bookforge.core.environment import detect_environment
from bookforge.core.models import (
    BookMetadata,
    ConversionOptions,
    ConversionRequest,
    DocumentKind,
)
from bookforge.core.pdf.analyzer import PageKind, PdfAnalyzer, PdfReport
from bookforge.core.pdf.diagnosis import Diagnosis, Verdict, diagnose
from bookforge.core.pdf.poppler import PopplerTools
from bookforge.core.pipeline import ConversionJob, JobState
from pdfgen import scanned_book, text_book

POPPLER = PopplerTools.locate()

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(bool(POPPLER.missing), reason="Faltan las utilidades de Poppler"),
]
needs_calibre = pytest.mark.skipif(locate_calibre() is None, reason="Calibre no está instalado")


def analyze(pdf: Path, tmp_path: Path) -> tuple[PdfReport, Diagnosis]:
    report = PdfAnalyzer(POPPLER, work_dir=tmp_path / "analisis").analyze(pdf)
    return report, diagnose(report, calibre=None, ocr=None)


def test_text_pdf(tmp_path: Path) -> None:
    report, diagnosis = analyze(text_book(tmp_path / "libro.pdf"), tmp_path)
    assert report.page_count == 6
    assert all(page.kind is PageKind.TEXT for page in report.pages)
    assert diagnosis.kind is DocumentKind.TEXT
    assert diagnosis.verdict is Verdict.GOOD
    assert [item.title for item in report.outline] == [f"Capítulo {n}" for n in range(1, 7)]
    assert report.language == "es"
    assert report.suggested_title == "Libro de prueba"
    assert report.suggested_author == "Ana Pérez"
    assert report.heading_candidates >= 6
    assert report.garbled_ratio < 0.01
    assert report.thumbnail is not None and report.thumbnail.stat().st_size > 0


def test_scanned_pdf(tmp_path: Path) -> None:
    report, diagnosis = analyze(scanned_book(tmp_path / "escaneo.pdf"), tmp_path)
    assert all(page.kind is PageKind.IMAGE for page in report.pages)
    assert diagnosis.kind is DocumentKind.SCANNED
    assert diagnosis.verdict is Verdict.POOR


def test_scanned_pdf_with_ocr_layer(tmp_path: Path) -> None:
    pdf = scanned_book(tmp_path / "ocr.pdf", ocr_layer=True)
    report, diagnosis = analyze(pdf, tmp_path)
    assert all(page.kind is PageKind.OCR for page in report.pages)
    assert diagnosis.kind is DocumentKind.OCR_SCANNED


@needs_calibre
def test_convert_text_pdf(tmp_path: Path) -> None:
    pdf = text_book(tmp_path / "libro.pdf")
    environment = detect_environment()
    report, diagnosis = analyze(pdf, tmp_path)
    request = ConversionRequest(
        source=pdf,
        destination=tmp_path / "Libro de prueba.epub",
        metadata=BookMetadata("Libro de prueba", ["Ana Pérez"], "es"),
        options=ConversionOptions(),
        document_kind=diagnosis.kind,
        page_count=report.page_count,
    )
    result = ConversionJob(request, environment, work_root=tmp_path / "trabajo").run()
    assert result.state is JobState.SUCCEEDED, result.error and result.error.describe()
    assert result.output is not None

    with zipfile.ZipFile(result.output) as epub:
        assert epub.read("mimetype") == b"application/epub+zip"
        names = epub.namelist()
        opf = next(name for name in names if name.endswith(".opf"))
        package = epub.read(opf).decode("utf-8")
        toc = "".join(
            epub.read(name).decode("utf-8", "replace")
            for name in names
            if name.endswith((".ncx", "nav.xhtml", "nav.html"))
        )
    assert re.search(r"<dc:title[^>]*>Libro de prueba</dc:title>", package)
    assert re.search(r"<dc:creator[^>]*>Ana Pérez</dc:creator>", package)
    assert re.search(r"<dc:language[^>]*>es</dc:language>", package)
    assert "cover" in package.lower()
    assert "Capítulo 3" in toc
    assert list((tmp_path / "trabajo").iterdir()) == []
