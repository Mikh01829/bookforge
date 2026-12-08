"""Herramienta de línea de órdenes con herramientas simuladas."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest

from bookforge import cli
from bookforge.core.calibre import InstallKind
from bookforge.core.environment import Environment
from bookforge.core.pdf.poppler import TOOL_NAMES, PopplerTools
from factories import FIXTURES, calibre

FAKES = Path(__file__).parent / "fakes"


@pytest.fixture
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Environment:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tools = {}
    for name in TOOL_NAMES:
        script = bin_dir / name
        script.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{FAKES / "fake_tools.py"}" {name} "$@"\n'
        )
        script.chmod(0o755)
        tools[name] = str(script)
    monkeypatch.setenv("FAKE_PDFINFO", str(FIXTURES / "pdfinfo_word.txt"))
    monkeypatch.setenv("FAKE_XML_VISIBLE", str(FIXTURES / "pdftohtml_visible.xml"))
    monkeypatch.setenv("FAKE_XML_HIDDEN", str(FIXTURES / "pdftohtml_visible.xml"))
    monkeypatch.setenv("FAKE_IMAGES", str(FIXTURES / "pdfimages_list.txt"))
    env = Environment(
        calibre=calibre(
            (9, 20, 0),
            kind=InstallKind.CUSTOM,
            command=(sys.executable, str(FAKES / "fake_ebook_convert.py")),
        ),
        poppler=PopplerTools(tools),
        ocr=None,
    )
    monkeypatch.setattr(cli, "detect_environment", lambda calibre_path=None: env)
    return env


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    path = tmp_path / "El_ingenioso_hidalgo.pdf"
    path.write_bytes(b"%PDF-1.4\n%%EOF\n")
    return path


def test_parser_convert_options() -> None:
    args = cli.build_parser().parse_args(
        ["convert", "a.pdf", "--engine", "images", "--epub-version", "2", "--ocr", "-o", "x"]
    )
    assert args.command == "convert"
    assert args.engine == "images" and args.epub_version == 2 and args.ocr
    assert args.output == Path("x")


def test_doctor(environment: Environment, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["doctor"]) == cli.EXIT_OK
    output = capsys.readouterr().out
    assert "Calibre 9.20.0" in output
    assert "OCRmyPDF no encontrado" in output


def test_analyze_json(
    environment: Environment, pdf: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["analyze", str(pdf), "--json"]) == cli.EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["pages"] == 312
    assert data["title"] == "El ingenioso hidalgo"
    # El ejemplo tiene poco texto sobre imágenes que cubren la página.
    assert data["kind"] == "image-heavy"
    assert data["verdict"] == "acceptable"
    assert data["outline_entries"] == 3
    assert {finding["code"] for finding in data["findings"]} >= {"outline"}


def test_analyze_text(
    environment: Environment, pdf: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["analyze", str(pdf)]) == cli.EXIT_OK
    output = capsys.readouterr().out
    assert output.startswith("El_ingenioso_hidalgo.pdf")
    assert "312 páginas" in output


def test_convert(environment: Environment, pdf: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["convert", str(pdf), "--author", "Cervantes & Otro"]) == cli.EXIT_OK
    epub = pdf.with_suffix(".epub")
    assert zipfile.is_zipfile(epub)
    assert "EPUB guardado en" in capsys.readouterr().out
    # Ya existe: sin --force no se sobrescribe.
    assert cli.main(["convert", str(pdf)]) == cli.EXIT_USAGE
    assert cli.main(["convert", str(pdf), "--force"]) == cli.EXIT_OK


def test_convert_to_folder(environment: Environment, pdf: Path, tmp_path: Path) -> None:
    folder = tmp_path / "libros"
    folder.mkdir()
    assert cli.main(["convert", str(pdf), "-o", str(folder), "--title", "Don Quijote"]) == 0
    assert (folder / "Don Quijote.epub").is_file()


def test_convert_failure_shows_log(
    environment: Environment,
    pdf: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("FAKE_CALIBRE_MODE", "fail")
    assert cli.main(["convert", str(pdf)]) == cli.EXIT_ERROR
    errors = capsys.readouterr().err
    assert "Error: Calibre no pudo convertir el PDF" in errors
    assert "ValueError" in errors


def test_convert_missing_file(environment: Environment, tmp_path: Path) -> None:
    assert cli.main(["convert", str(tmp_path / "no.pdf")]) == cli.EXIT_ERROR


def test_convert_ocr_unavailable(
    environment: Environment, pdf: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["convert", str(pdf), "--ocr"]) == cli.EXIT_ERROR
    assert "OCR no está disponible" in capsys.readouterr().err
