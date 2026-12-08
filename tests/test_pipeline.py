"""Conversión completa con un ``ebook-convert`` y un Poppler simulados."""

from __future__ import annotations

import os
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from bookforge.core.calibre import InstallKind
from bookforge.core.environment import Environment
from bookforge.core.errors import ConversionError, OcrError, PdfEncryptedError, ToolNotFoundError
from bookforge.core.models import (
    BookMetadata,
    ConversionOptions,
    ConversionRequest,
    CoverMode,
    DocumentKind,
    PdfEngine,
)
from bookforge.core.ocr import OcrTools
from bookforge.core.pdf.analyzer import PageKind, PdfAnalyzer
from bookforge.core.pdf.poppler import TOOL_NAMES, PopplerTools
from bookforge.core.pipeline import (
    ConversionJob,
    JobRelay,
    JobState,
    estimate_seconds,
    remove_stale_work_dirs,
)
from factories import FIXTURES, calibre

FAKES = Path(__file__).parent / "fakes"


def make_tool(directory: Path, name: str) -> str:
    """Ejecutable que llama a la herramienta simulada ``name``."""
    script = directory / name
    script.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{FAKES / "fake_tools.py"}" {name} "$@"\n'
    )
    script.chmod(0o755)
    return str(script)


@pytest.fixture
def poppler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> PopplerTools:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("FAKE_PDFINFO", str(FIXTURES / "pdfinfo_word.txt"))
    monkeypatch.setenv("FAKE_XML_VISIBLE", str(FIXTURES / "pdftohtml_visible.xml"))
    monkeypatch.setenv("FAKE_XML_HIDDEN", str(FIXTURES / "pdftohtml_visible.xml"))
    monkeypatch.setenv("FAKE_IMAGES", str(FIXTURES / "pdfimages_list.txt"))
    return PopplerTools({name: make_tool(bin_dir, name) for name in TOOL_NAMES})


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    path = tmp_path / "entrada" / "libro.pdf"
    path.parent.mkdir()
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return path


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    path = tmp_path / "salida"
    path.mkdir()
    return path


@pytest.fixture
def args_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "args.txt"
    monkeypatch.setenv("FAKE_CALIBRE_ARGS", str(path))
    return path


def environment(poppler: PopplerTools | None = None, ocr: OcrTools | None = None) -> Environment:
    fake = calibre(
        (9, 20, 0),
        kind=InstallKind.CUSTOM,
        command=(sys.executable, str(FAKES / "fake_ebook_convert.py")),
    )
    return Environment(calibre=fake, poppler=poppler or PopplerTools({}), ocr=ocr)


def request(pdf: Path, out_dir: Path, **changes: object) -> ConversionRequest:
    base = ConversionRequest(
        source=pdf,
        destination=out_dir / "Mi libro.epub",
        metadata=BookMetadata("Mi libro", ["Ana Pérez"], "es"),
        options=ConversionOptions(),
        document_kind=DocumentKind.TEXT,
        page_count=10,
    )
    for key, value in changes.items():
        setattr(base, key, value)
    return base


def run(job: ConversionJob) -> tuple[JobState, ConversionJob]:
    return job.run().state, job


# ------------------------------------------------------------------ éxito


def test_successful_conversion(
    pdf: Path, out_dir: Path, poppler: PopplerTools, args_file: Path, tmp_path: Path
) -> None:
    relay = JobRelay()
    work_root = tmp_path / "trabajo"
    job = ConversionJob(request(pdf, out_dir), environment(poppler), relay, work_root=work_root)
    result = job.run()

    assert result.state is JobState.SUCCEEDED, result.error
    assert result.output == out_dir / "Mi libro.epub"
    assert zipfile.is_zipfile(result.output)
    assert sorted(p.name for p in out_dir.iterdir()) == ["Mi libro.epub"]  # sin temporales
    assert list(work_root.iterdir()) == []  # carpeta de trabajo borrada
    assert result.engine is PdfEngine.CALIBRE

    args = args_file.read_text(encoding="utf-8").splitlines()
    assert args[1].endswith(".Mi libro.bookforge-tmp.epub")
    assert "--title=Mi libro" in args
    assert "--authors=Ana Pérez" in args
    assert "--pdf-engine=calibre" in args
    assert any(arg.startswith("--cover=") and arg.endswith("cover.jpg") for arg in args)

    batch = relay.drain()
    assert batch.fraction == 1.0
    assert any("Output saved to" in line for line in batch.lines)
    assert any(line.startswith("$ ") for line in batch.lines)
    assert relay.drain().lines == []  # drenar vacía la cola


def test_custom_cover_is_copied(pdf: Path, out_dir: Path, args_file: Path, tmp_path: Path) -> None:
    cover = tmp_path / "Mi portada.PNG"
    cover.write_bytes(b"\x89PNG")
    metadata = BookMetadata("Mi libro", [], None, CoverMode.CUSTOM, cover)
    result = ConversionJob(request(pdf, out_dir, metadata=metadata), environment()).run()
    assert result.state is JobState.SUCCEEDED
    args = args_file.read_text(encoding="utf-8").splitlines()
    cover_args = [arg for arg in args if arg.startswith("--cover=")]
    assert len(cover_args) == 1 and cover_args[0].endswith("/cover.png")


def test_overwrite_replaces_existing_file(pdf: Path, out_dir: Path) -> None:
    existing = out_dir / "Mi libro.epub"
    existing.write_text("viejo")
    result = ConversionJob(request(pdf, out_dir, overwrite=True), environment()).run()
    assert result.state is JobState.SUCCEEDED
    assert zipfile.is_zipfile(existing)


# ------------------------------------------------------------------ fallos


def test_existing_destination_without_overwrite(pdf: Path, out_dir: Path) -> None:
    (out_dir / "Mi libro.epub").write_text("viejo")
    result = ConversionJob(request(pdf, out_dir), environment()).run()
    assert result.state is JobState.FAILED
    assert isinstance(result.error, ConversionError)
    assert "Ya existe" in result.error.message
    assert (out_dir / "Mi libro.epub").read_text() == "viejo"


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("fail", "ValueError: No se pudo procesar la página 7"),
        ("password", "El PDF está protegido con contraseña"),
        ("empty", "Calibre terminó sin generar el EPUB"),
    ],
)
def test_calibre_failures(
    pdf: Path, out_dir: Path, monkeypatch: pytest.MonkeyPatch, mode: str, message: str
) -> None:
    monkeypatch.setenv("FAKE_CALIBRE_MODE", mode)
    result = ConversionJob(request(pdf, out_dir), environment()).run()
    assert result.state is JobState.FAILED
    assert result.error is not None
    assert message in result.error.message
    assert list(out_dir.iterdir()) == []  # ni EPUB ni temporales


def test_missing_calibre(pdf: Path, out_dir: Path) -> None:
    env = Environment(calibre=None, poppler=PopplerTools({}), ocr=None)
    result = ConversionJob(request(pdf, out_dir), env).run()
    assert result.state is JobState.FAILED
    assert isinstance(result.error, ToolNotFoundError)


def test_missing_source_and_folder(pdf: Path, out_dir: Path, tmp_path: Path) -> None:
    gone = ConversionJob(request(tmp_path / "no.pdf", out_dir), environment()).run()
    assert gone.state is JobState.FAILED
    assert gone.error is not None and "No se encuentra" in gone.error.message
    no_folder = request(pdf, out_dir, destination=tmp_path / "nada" / "x.epub")
    result = ConversionJob(no_folder, environment()).run()
    assert result.error is not None and "no existe" in result.error.message


def test_ocr_requires_tools(pdf: Path, out_dir: Path) -> None:
    options = ConversionOptions(ocr=True)
    result = ConversionJob(request(pdf, out_dir, options=options), environment()).run()
    assert isinstance(result.error, OcrError)


# ---------------------------------------------------------------------- OCR


def test_ocr_step(
    pdf: Path, out_dir: Path, tmp_path: Path, args_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "ocr-bin"
    bin_dir.mkdir()
    tools = OcrTools(make_tool(bin_dir, "ocrmypdf"), None, frozenset({"spa"}))
    options = ConversionOptions(ocr=True)
    req = request(pdf, out_dir, options=options, document_kind=DocumentKind.SCANNED)
    job = ConversionJob(req, environment(ocr=tools))
    assert len(job.segments) == 4  # OCR + las tres fases de Calibre
    result = job.run()
    assert result.state is JobState.SUCCEEDED, result.error
    assert result.engine is PdfEngine.CALIBRE  # con OCR no se usa el motor de imágenes
    args = args_file.read_text(encoding="utf-8").splitlines()
    assert args[0].endswith("/ocr.pdf")  # Calibre recibe el PDF con texto
    assert any("ocrmypdf" in line and "-l spa" in line for line in result.log)

    monkeypatch.setenv("FAKE_OCR_FAIL", "1")
    (out_dir / "Mi libro.epub").unlink()
    failed = ConversionJob(req, environment(ocr=tools)).run()
    assert failed.state is JobState.FAILED
    assert failed.error is not None
    assert failed.error.message == "Falta el idioma de Tesseract para el OCR"


# -------------------------------------------------------------- cancelación


def test_cancel_running_conversion(
    pdf: Path, out_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FAKE_CALIBRE_MODE", "slow")
    relay = JobRelay()
    work_root = tmp_path / "trabajo"
    job = ConversionJob(request(pdf, out_dir), environment(), relay, work_root=work_root)
    results = []
    thread = threading.Thread(target=lambda: results.append(job.run()))
    begin = time.monotonic()
    thread.start()

    seen: list[str] = []
    deadline = time.monotonic() + 15
    while not any(line.startswith("1%") for line in seen) and time.monotonic() < deadline:
        seen.extend(relay.drain().lines)
        time.sleep(0.05)
    job.cancel()
    thread.join(20)

    assert not thread.is_alive()
    assert results[0].state is JobState.CANCELLED
    assert results[0].error is None
    assert time.monotonic() - begin < 20
    assert list(out_dir.iterdir()) == []
    assert list(work_root.iterdir()) == []


def test_cancel_before_start(pdf: Path, out_dir: Path) -> None:
    job = ConversionJob(request(pdf, out_dir), environment())
    job.cancel()
    assert job.run().state is JobState.CANCELLED
    assert list(out_dir.iterdir()) == []


# ------------------------------------------------------------------- varios


def test_estimate_seconds() -> None:
    req = ConversionRequest(Path("a.pdf"), Path("a.epub"), BookMetadata("a"), page_count=100)
    ocr_s, calibre_s = estimate_seconds(req, PdfEngine.CALIBRE, cpu_count=8)
    assert ocr_s == 0.0
    assert calibre_s == pytest.approx(14.0)
    req.options.ocr = True
    req.document_kind = DocumentKind.SCANNED
    ocr_s, calibre_s = estimate_seconds(req, PdfEngine.CALIBRE, cpu_count=8)
    assert ocr_s == pytest.approx(5 + 100 * 3 / 4)
    assert calibre_s == pytest.approx(29.0)


def test_remove_stale_work_dirs(tmp_path: Path) -> None:
    old = tmp_path / "job-viejo"
    new = tmp_path / "job-nuevo"
    old.mkdir()
    new.mkdir()
    past = time.time() - 3 * 24 * 3600
    os.utime(old, (past, past))
    assert remove_stale_work_dirs(tmp_path) == 1
    assert not old.exists() and new.exists()
    assert remove_stale_work_dirs(tmp_path / "no-existe") == 0


# ------------------------------------------------ análisis con Poppler simulado


def test_analyzer_with_fake_poppler(poppler: PopplerTools, pdf: Path, tmp_path: Path) -> None:
    report = PdfAnalyzer(poppler, work_dir=tmp_path / "analisis").analyze(pdf)
    assert report.page_count == 312
    assert report.analyzed_pages == 312
    assert report.pages[0].kind is PageKind.TEXT
    assert report.pages[2].kind is PageKind.BLANK  # página 3 del XML: sin texto
    assert report.thumbnail is not None and report.thumbnail.is_file()
    assert report.outline[0].title == "Capítulo primero"
    assert report.heading_candidates == 2
    assert report.suggested_title == "El ingenioso hidalgo"
    assert report.suggested_author == "Miguel de Cervantes"
    assert report.warnings == []


def test_analyzer_reports_encrypted_pdf(
    poppler: PopplerTools, pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_PDFINFO_ERROR", "Command Line Error: Incorrect password")
    with pytest.raises(PdfEncryptedError):
        PdfAnalyzer(poppler, work_dir=tmp_path / "analisis").analyze(pdf)


def test_analyzer_partial_when_a_tool_fails(
    poppler: PopplerTools, pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("FAKE_IMAGES")
    report = PdfAnalyzer(poppler, work_dir=tmp_path / "analisis").analyze(pdf)
    assert len(report.warnings) == 1
    assert "imágenes" in report.warnings[0]
    assert report.text_available
