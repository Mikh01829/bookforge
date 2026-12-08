"""Detección de capacidades de Calibre y construcción de la orden."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from bookforge.core.calibre import (
    InstallKind,
    build_command,
    calibre_environment,
    locate_calibre,
    parse_help_options,
    parse_version,
    resolve_engine,
)
from bookforge.core.models import (
    BookMetadata,
    ConversionOptions,
    DocumentKind,
    PdfEngine,
)
from factories import HELP_OPTIONS, calibre


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ebook-convert.py (calibre 9.19.0)\nCreated by: Kovid Goyal", (9, 19, 0)),
        ("ebook-convert (calibre 9.20)", (9, 20)),
        ("algo inesperado", None),
    ],
)
def test_parse_version(text: str, expected: tuple[int, ...] | None) -> None:
    assert parse_version(text) == expected


def test_parse_help_options() -> None:
    expected = {
        "--help",
        "--version",
        "--no-images",
        "--pdf-engine",
        "--pdf-header-skip",
        "--pdf-footer-skip",
        "--epub-version",
        "--title",
        "--authors",
        "--cover",
        "--language",
        "--enable-heuristics",
        "--preserve-cover-aspect-ratio",
    }
    assert expected <= HELP_OPTIONS
    # Las palabras de las descripciones no son opciones.
    assert "--pdf" not in HELP_OPTIONS
    assert parse_help_options("") == frozenset()


def test_capabilities_depend_on_version() -> None:
    old = calibre((9, 19, 0))
    new = calibre((9, 20, 0))
    assert old.has_engine_option and new.has_engine_option
    assert not old.has_images_engine and new.has_images_engine
    assert not old.reads_ocr_layer and new.reads_ocr_layer
    unknown = calibre(None)
    assert not unknown.reads_ocr_layer
    assert unknown.version_text == "versión desconocida"
    assert new.description == "Calibre 9.20.0 (paquete del sistema)"


@pytest.mark.parametrize(
    ("requested", "version", "kind", "ocr", "expected"),
    [
        (PdfEngine.AUTO, (9, 19, 0), DocumentKind.TEXT, False, PdfEngine.CALIBRE),
        (PdfEngine.AUTO, (9, 19, 0), DocumentKind.SCANNED, False, PdfEngine.CALIBRE),
        (PdfEngine.AUTO, (9, 20, 0), DocumentKind.SCANNED, False, PdfEngine.IMAGES),
        (PdfEngine.AUTO, (9, 20, 0), DocumentKind.SCANNED, True, PdfEngine.CALIBRE),
        (PdfEngine.AUTO, (9, 20, 0), None, False, PdfEngine.CALIBRE),
        (PdfEngine.PDFTOHTML, (9, 20, 0), DocumentKind.TEXT, False, PdfEngine.PDFTOHTML),
        (PdfEngine.IMAGES, (9, 19, 0), DocumentKind.TEXT, False, PdfEngine.CALIBRE),
        (PdfEngine.IMAGES, (9, 20, 0), DocumentKind.TEXT, False, PdfEngine.IMAGES),
    ],
)
def test_resolve_engine(
    requested: PdfEngine,
    version: tuple[int, ...],
    kind: DocumentKind | None,
    ocr: bool,
    expected: PdfEngine,
) -> None:
    assert resolve_engine(requested, calibre(version), kind=kind, ocr=ocr) is expected


def test_resolve_engine_without_engine_option() -> None:
    old = calibre((7, 0, 0), options=frozenset({"--title"}))
    assert resolve_engine(PdfEngine.CALIBRE, old, kind=DocumentKind.TEXT, ocr=False) is None


def _command(
    *,
    options: ConversionOptions | None = None,
    engine: PdfEngine | None = PdfEngine.CALIBRE,
    metadata: BookMetadata | None = None,
    cover: Path | None = None,
    installation_options: frozenset[str] | None = None,
) -> list[str]:
    return build_command(
        calibre((9, 20, 0), options=installation_options),
        source=Path("/libros/entrada.pdf"),
        output=Path("/libros/.salida.bookforge-tmp.epub"),
        metadata=metadata or BookMetadata("El Aleph", ["Jorge Luis Borges", "Otro Autor"], "es"),
        options=options or ConversionOptions(),
        engine=engine,
        cover=cover,
    )


def test_build_command_defaults() -> None:
    args = _command(cover=Path("/tmp/job/cover.jpg"))
    assert args[:3] == [
        "ebook-convert",
        "/libros/entrada.pdf",
        "/libros/.salida.bookforge-tmp.epub",
    ]
    assert "--title=El Aleph" in args
    assert "--authors=Jorge Luis Borges & Otro Autor" in args
    assert "--language=es" in args
    assert "--cover=/tmp/job/cover.jpg" in args
    assert "--preserve-cover-aspect-ratio" in args
    assert "--pdf-engine=calibre" in args
    assert "--epub-version=3" in args
    assert "--no-images" not in args
    assert "--enable-heuristics" not in args
    assert not any(arg.startswith("--pdf-header-skip") for arg in args)


def test_build_command_options() -> None:
    options = ConversionOptions(
        keep_images=False, remove_headers_footers=False, heuristics=True, epub_version=2
    )
    args = _command(options=options)
    assert "--no-images" in args
    assert "--enable-heuristics" in args
    assert "--pdf-header-skip=0" in args
    assert "--pdf-footer-skip=0" in args
    assert "--epub-version=2" in args


def test_build_command_images_engine_ignores_text_options() -> None:
    options = ConversionOptions(keep_images=False, heuristics=True)
    args = _command(options=options, engine=PdfEngine.IMAGES)
    assert "--pdf-engine=images" in args
    assert "--no-images" not in args
    assert "--enable-heuristics" not in args


def test_build_command_values_that_look_like_options() -> None:
    metadata = BookMetadata("-raro\ncon salto", ["  "], None)
    args = _command(metadata=metadata, engine=None)
    assert "--title=-raro con salto" in args
    assert not any(arg.startswith("--authors") for arg in args)
    assert not any(arg.startswith("--language") for arg in args)
    assert not any(arg.startswith("--pdf-engine") for arg in args)


def test_build_command_skips_unsupported_options() -> None:
    args = _command(
        options=ConversionOptions(remove_headers_footers=False),
        installation_options=frozenset({"--pdf-engine"}),
    )
    assert not any(arg.startswith("--epub-version") for arg in args)
    assert not any(arg.startswith("--pdf-header-skip") for arg in args)


def test_calibre_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CALIBRE_TEMP_DIR", raising=False)
    env = calibre_environment(calibre(), tmp_path)
    assert env["CALIBRE_TEMP_DIR"] == str(tmp_path)
    assert env["PYTHONUNBUFFERED"] == "1"
    flatpak = calibre(kind=InstallKind.FLATPAK)
    assert "CALIBRE_TEMP_DIR" not in calibre_environment(flatpak, tmp_path)


def test_locate_calibre_custom_path(tmp_path: Path) -> None:
    binary = tmp_path / "ebook-convert"
    binary.write_text("#!/bin/sh\n")
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    found = locate_calibre(str(binary))
    assert found is not None
    assert found.kind is InstallKind.CUSTOM
    assert found.command == (str(binary),)
