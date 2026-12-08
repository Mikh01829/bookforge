"""Nombres de archivo para los EPUB generados."""

from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from bookforge.i18n import _

# Además de «/» y NUL (prohibidos en Linux) se evitan los caracteres que no
# admiten FAT/exFAT, el sistema de archivos habitual de los lectores de libros.
_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')
_SPACES = re.compile(r"\s+")
# ext4 admite 255 bytes por nombre; se deja margen para «(2)» y temporales.
MAX_NAME_BYTES = 200


class FilenamePattern(StrEnum):
    TITLE = "title"  # «Título.epub»
    AUTHOR_TITLE = "author-title"  # «Autor - Título.epub»


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", "ignore").rstrip(" .")


def sanitize_filename(name: str, *, fallback: str | None = None) -> str:
    """Convierte ``name`` en un nombre de archivo seguro (sin extensión)."""
    cleaned = unicodedata.normalize("NFC", name)
    cleaned = _FORBIDDEN.sub(" ", cleaned)
    cleaned = _SPACES.sub(" ", cleaned).strip(" .")
    if not cleaned:
        cleaned = fallback or _("libro")
    return _truncate_utf8(cleaned, MAX_NAME_BYTES)


def ensure_epub_suffix(name: str) -> str:
    """Añade «.epub» si falta."""
    return name if name.lower().endswith(".epub") else f"{name}.epub"


def epub_filename(
    title: str,
    authors: Sequence[str] = (),
    pattern: FilenamePattern = FilenamePattern.TITLE,
) -> str:
    """Nombre de archivo propuesto para el EPUB."""
    base = title.strip() or _("Libro sin título")
    if pattern is FilenamePattern.AUTHOR_TITLE and authors:
        base = f"{authors[0]} - {base}"
    return ensure_epub_suffix(sanitize_filename(base))


def normalize_user_filename(text: str) -> str:
    """Limpia el nombre escrito por el usuario y le añade «.epub»."""
    stem = text.strip()
    if stem.lower().endswith(".epub"):
        stem = stem[: -len(".epub")]
    return ensure_epub_suffix(sanitize_filename(stem))


def unique_path(path: Path) -> Path:
    """``path`` si no existe; si no, «nombre (2).epub», «nombre (3).epub»..."""
    if not path.exists():
        return path
    for index in itertools.count(2):
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise AssertionError("inalcanzable")


def temporary_output_path(destination: Path) -> Path:
    """Ruta temporal (oculta) junto al destino.

    Calibre deduce el formato por la extensión, así que debe terminar en
    «.epub». Estar en la misma carpeta permite renombrar de forma atómica.
    """
    stem = _truncate_utf8(destination.stem, MAX_NAME_BYTES - 32)
    return destination.with_name(f".{stem}.bookforge-tmp.epub")
