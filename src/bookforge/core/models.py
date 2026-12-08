"""Modelos de datos compartidos por el núcleo, la CLI y la interfaz."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class PdfEngine(StrEnum):
    """Motor de entrada PDF de Calibre (opción ``--pdf-engine``)."""

    AUTO = "auto"  # BookForge decide según el PDF y la versión de Calibre
    CALIBRE = "calibre"  # reconstruye párrafos y quita encabezados y pies
    PDFTOHTML = "pdftohtml"  # motor clásico basado en pdftohtml
    IMAGES = "images"  # cada página como imagen (Calibre >= 9.20)


class CoverMode(StrEnum):
    """Origen de la portada del EPUB."""

    FIRST_PAGE = "first-page"
    CUSTOM = "custom"


class DocumentKind(StrEnum):
    """Tipo de documento según el diagnóstico (ver ``core.pdf.diagnosis``)."""

    TEXT = "text"  # texto digital: el mejor caso
    MIXED = "mixed"  # texto con algunas páginas escaneadas o solo imagen
    OCR_SCANNED = "ocr-scanned"  # escaneado con capa de texto OCR invisible
    SCANNED = "scanned"  # escaneado sin texto: necesita OCR
    IMAGE_HEAVY = "image-heavy"  # cómic, revista, diapositivas...
    EMPTY = "empty"  # sin texto ni imágenes detectables
    UNKNOWN = "unknown"  # no se pudo analizar el contenido


@dataclass
class BookMetadata:
    """Metadatos que se escriben en el EPUB."""

    title: str
    authors: list[str] = field(default_factory=list)
    language: str | None = None  # código ISO 639-1, p. ej. "es"
    cover_mode: CoverMode = CoverMode.FIRST_PAGE
    cover_path: Path | None = None  # solo con CoverMode.CUSTOM


@dataclass
class ConversionOptions:
    """Opciones de conversión elegidas por el usuario."""

    engine: PdfEngine = PdfEngine.AUTO
    keep_images: bool = True
    remove_headers_footers: bool = True
    heuristics: bool = False
    epub_version: int = 3
    ocr: bool = False  # aplicar OCR (OCRmyPDF) antes de convertir
    ocr_force: bool = False  # rehacer el OCR aunque la página ya tenga texto


@dataclass
class ConversionRequest:
    """Todo lo necesario para ejecutar una conversión."""

    source: Path
    destination: Path  # ruta final del .epub
    metadata: BookMetadata
    options: ConversionOptions = field(default_factory=ConversionOptions)
    overwrite: bool = False
    document_kind: DocumentKind | None = None  # del diagnóstico, para el motor «automático»
    page_count: int | None = None  # para estimar la duración
