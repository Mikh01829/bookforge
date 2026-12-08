"""Limpieza de metadatos del PDF y utilidades relacionadas.

Los metadatos de muchos PDF son poco útiles («Microsoft Word - informe.docx»,
«Administrator», «untitled»...). Estas funciones descartan esos valores para
que la interfaz proponga algo razonable (por ejemplo, el nombre del archivo).
"""

from __future__ import annotations

import re
from pathlib import Path

_SPACES = re.compile(r"\s+")
_AUTHOR_SEPARATORS = re.compile(r"\s*(?:&|;|\n)\s*")
_OFFICE_PREFIX = re.compile(r"^microsoft\s+(?:word|powerpoint|excel)\s*-\s*", re.IGNORECASE)
_FILE_EXTENSION = re.compile(
    r"\.(?:docx?|odt|rtf|pdf|tex|indd|pages|txt|pptx?|odp|xlsx?|html?|qxd)$", re.IGNORECASE
)
_JUNK_TITLES = frozenset(
    {
        "untitled",
        "sin título",
        "sin titulo",
        "documento",
        "document",
        "title",
        "titulo",
        "título",
        "presentation",
        "presentación",
        "slide 1",
        "print",
        "scan",
        "escaneo",
    }
)
_JUNK_AUTHORS = frozenset(
    {
        "administrator",
        "administrador",
        "admin",
        "user",
        "usuario",
        "owner",
        "unknown",
        "desconocido",
        "author",
        "autor",
        "root",
    }
)


def _collapse(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


def parse_authors(text: str) -> list[str]:
    """Separa autores escritos como «A & B» o «A; B».

    No se separa por comas («García Márquez, Gabriel» es un único autor) ni por
    «y» («Ortega y Gasset» también).
    """
    return [part for part in (_collapse(p) for p in _AUTHOR_SEPARATORS.split(text)) if part]


def clean_title(raw: str | None) -> str | None:
    """Título utilizable a partir del metadato del PDF, o ``None``."""
    if not raw:
        return None
    title = _collapse(raw)
    title = _OFFICE_PREFIX.sub("", title)
    title = _FILE_EXTENSION.sub("", title).strip(" -_")
    if len(title) < 2 or title.lower() in _JUNK_TITLES:
        return None
    if not any(ch.isalpha() for ch in title):
        return None
    return title


def clean_author(raw: str | None) -> str | None:
    """Autor utilizable a partir del metadato del PDF, o ``None``."""
    if not raw:
        return None
    author = _collapse(raw)
    if len(author) < 2 or author.lower() in _JUNK_AUTHORS:
        return None
    if not any(ch.isalpha() for ch in author):
        return None
    return author


def title_from_filename(path: Path) -> str:
    """Título aproximado a partir del nombre del archivo (``Mi_libro.pdf`` → «Mi libro»)."""
    stem = path.stem.replace("_", " ")
    return _collapse(stem) or path.name


def is_probably_pdf(path: Path) -> bool:
    """¿Parece un PDF? Por la extensión o por la cabecera ``%PDF-``."""
    if path.suffix.lower() == ".pdf":
        return True
    try:
        with path.open("rb") as handle:
            head = handle.read(1024)
    except OSError:
        return False
    return b"%PDF-" in head
