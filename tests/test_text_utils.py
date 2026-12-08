"""Nombres de archivo, metadatos, idioma y formato de cifras."""

from __future__ import annotations

from pathlib import Path

import pytest

from bookforge.core.formatting import (
    display_path,
    format_count,
    format_duration,
    format_percent,
    format_size,
)
from bookforge.core.language import detect_language, language_name
from bookforge.core.metadata import (
    clean_author,
    clean_title,
    is_probably_pdf,
    parse_authors,
    title_from_filename,
)
from bookforge.core.naming import (
    MAX_NAME_BYTES,
    FilenamePattern,
    epub_filename,
    normalize_user_filename,
    sanitize_filename,
    temporary_output_path,
    unique_path,
)

NNBSP = " "

# ----------------------------------------------------------------- naming


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Cien años de soledad", "Cien años de soledad"),
        ("¿Quién?: una historia", "¿Quién una historia"),
        ("a/b\\c", "a b c"),
        ('Comillas "dobles" <y> |barras|', "Comillas dobles y barras"),
        ("  espacios   múltiples  ", "espacios múltiples"),
        ("...", "libro"),
        ("Tab\tcontrol\x00", "Tab control"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_sanitize_filename_normalizes_unicode() -> None:
    decomposed = "Cervantes Saavedra, Miguél"  # «é» como e + acento
    assert sanitize_filename(decomposed) == "Cervantes Saavedra, Miguél"


def test_sanitize_filename_truncates_by_bytes() -> None:
    name = sanitize_filename("ñ" * 300)
    assert len(name.encode("utf-8")) <= MAX_NAME_BYTES
    assert set(name) == {"ñ"}  # no corta un carácter por la mitad


def test_epub_filename_patterns() -> None:
    assert epub_filename("El Aleph", ["Jorge Luis Borges"]) == "El Aleph.epub"
    assert (
        epub_filename("El Aleph", ["Jorge Luis Borges"], FilenamePattern.AUTHOR_TITLE)
        == "Jorge Luis Borges - El Aleph.epub"
    )
    assert epub_filename("El Aleph", [], FilenamePattern.AUTHOR_TITLE) == "El Aleph.epub"
    assert epub_filename("   ") == "Libro sin título.epub"


@pytest.mark.parametrize(
    ("typed", "expected"),
    [("mi libro", "mi libro.epub"), ("mi libro.EPUB", "mi libro.epub"), ("a:b.epub", "a b.epub")],
)
def test_normalize_user_filename(typed: str, expected: str) -> None:
    assert normalize_user_filename(typed) == expected


def test_unique_path(tmp_path: Path) -> None:
    target = tmp_path / "libro.epub"
    assert unique_path(target) == target
    target.touch()
    assert unique_path(target) == tmp_path / "libro (2).epub"
    (tmp_path / "libro (2).epub").touch()
    assert unique_path(target) == tmp_path / "libro (3).epub"


def test_temporary_output_path_is_hidden_epub_in_same_folder(tmp_path: Path) -> None:
    temp = temporary_output_path(tmp_path / "Mi libro.epub")
    assert temp.parent == tmp_path
    assert temp.name.startswith(".")
    assert temp.suffix == ".epub"


# --------------------------------------------------------------- metadata


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Rayuela", "Rayuela"),
        ("Microsoft Word - Informe final.docx", "Informe final"),
        ("tesis_v2.pdf", "tesis_v2"),
        ("untitled", None),
        ("Sin título", None),
        ("12345", None),
        ("", None),
        (None, None),
    ],
)
def test_clean_title(raw: str | None, expected: str | None) -> None:
    assert clean_title(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("Isabel Allende", "Isabel Allende"), ("Administrator", None), ("user", None), ("", None)],
)
def test_clean_author(raw: str, expected: str | None) -> None:
    assert clean_author(raw) == expected


def test_parse_authors_keeps_commas_and_y() -> None:
    assert parse_authors("García Márquez, Gabriel") == ["García Márquez, Gabriel"]
    assert parse_authors("José Ortega y Gasset") == ["José Ortega y Gasset"]
    assert parse_authors("Ana & Luis; Marta\nPedro") == ["Ana", "Luis", "Marta", "Pedro"]
    assert parse_authors("  ") == []


def test_title_from_filename() -> None:
    assert title_from_filename(Path("/x/El_nombre_de_la_rosa.pdf")) == "El nombre de la rosa"


def test_is_probably_pdf(tmp_path: Path) -> None:
    named = tmp_path / "a.PDF"
    named.write_bytes(b"cualquier cosa")
    assert is_probably_pdf(named)
    unnamed = tmp_path / "descarga"
    unnamed.write_bytes(b"%PDF-1.7\n...")
    assert is_probably_pdf(unnamed)
    other = tmp_path / "foto.jpg"
    other.write_bytes(b"\xff\xd8\xff")
    assert not is_probably_pdf(other)


# ---------------------------------------------------------------- idioma

SPANISH = (
    "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho tiempo que "
    "vivía un hidalgo de los de lanza en astillero, adarga antigua, rocín flaco y galgo "
    "corredor. Una olla de algo más vaca que carnero, salpicón las más noches, duelos y "
    "quebrantos los sábados, lentejas los viernes, algún palomino de añadidura los domingos."
)
ENGLISH = (
    "It was the best of times, it was the worst of times, it was the age of wisdom, it was "
    "the age of foolishness, it was the epoch of belief, it was the epoch of incredulity, "
    "it was the season of light, and it was the season of darkness, and we had everything."
)
PORTUGUESE = (
    "Não é fácil dizer o que se passou naquela casa, mas foi muito mais do que eles "
    "esperavam. Quando a noite chegou, ela estava com os filhos na sala e não queria "
    "falar com ninguém, porque já sabia que o pai não ia voltar para a cidade."
)


@pytest.mark.parametrize(("text", "code"), [(SPANISH, "es"), (ENGLISH, "en"), (PORTUGUESE, "pt")])
def test_detect_language(text: str, code: str) -> None:
    assert detect_language(text) == code


def test_detect_language_needs_enough_words() -> None:
    assert detect_language("hola mundo") is None
    assert detect_language("1234 5678 " * 50) is None


def test_language_name() -> None:
    assert language_name("es") == "Español"
    assert language_name(None) == "Sin especificar"
    assert language_name("xx") == "xx"


# ---------------------------------------------------------------- formato


def test_format_count_uses_thin_space_from_ten_thousand() -> None:
    assert format_count(9999) == "9999"
    assert format_count(85_000) == f"85{NNBSP}000"
    assert format_count(1_234_567) == f"1{NNBSP}234{NNBSP}567"


def test_format_size() -> None:
    assert format_size(512) == "512 bytes"
    assert format_size(1_234_567) == f"1,2{NNBSP}MB"
    assert format_size(250_000_000) == f"250{NNBSP}MB"


def test_format_duration_and_percent() -> None:
    assert format_duration(42.7) == "42 s"
    assert format_duration(185) == "3:05"
    assert format_duration(3723) == "1:02:03"
    assert format_percent(0.456) == f"46{NNBSP}%"
    assert format_percent(1.5) == f"100{NNBSP}%"


def test_display_path() -> None:
    home = Path("/home/ana")
    assert display_path(Path("/home/ana/Libros"), home) == "~/Libros"
    assert display_path(home, home) == "~"
    assert display_path(Path("/mnt/usb"), home) == "/mnt/usb"
