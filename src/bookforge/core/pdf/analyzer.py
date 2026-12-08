"""Análisis de un PDF: qué contiene cada página y cómo está estructurado.

El resultado (:class:`PdfReport`) solo describe el documento; las conclusiones
(«necesita OCR», «apto»...) las saca :mod:`bookforge.core.pdf.diagnosis`.

Medidas por página:

- **texto visible**: ``pdftohtml -xml`` (lo que ve el motor de Calibre);
- **texto total**: ``pdftohtml -xml -hidden`` (incluye capas OCR invisibles);
- **cobertura de imágenes**: superficie de las imágenes / superficie de la página.

Las herramientas se ejecutan en paralelo sobre las primeras ``max_pages``
páginas. Si alguna falla, el informe se completa con lo disponible y anota el
problema en :attr:`PdfReport.warnings`.
"""

from __future__ import annotations

import logging
import re
import statistics
import unicodedata
import uuid
from collections import Counter, defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TypeVar

from bookforge.core.errors import BookForgeError, PdfError
from bookforge.core.language import detect_language
from bookforge.core.metadata import clean_author, clean_title, title_from_filename
from bookforge.core.pdf.poppler import ImageEntry, OutlineItem, PdfInfo, PopplerTools, XmlDocument
from bookforge.i18n import _

log = logging.getLogger(__name__)

T = TypeVar("T")

MAX_PAGES = 400
# Mismos umbrales que Calibre 9.20 (find_ocr_pages en ebooks/pdf/pdftohtml.py).
OCR_MAX_VISIBLE_CHARS = 500
OCR_HIDDEN_FACTOR = 3
SCAN_MIN_COVERAGE = 0.5
# Por debajo de este número de caracteres una página cuenta como «sin texto».
MIN_TEXT_CHARS = 40
_SAMPLE_CHARS = 60_000
_WORD = re.compile(r"\w+", re.UNICODE)


class PageKind(StrEnum):
    TEXT = "text"  # texto visible
    OCR = "ocr"  # texto invisible sobre una imagen (capa OCR)
    IMAGE = "image"  # imagen que ocupa la página y apenas texto (escaneo o ilustración)
    BLANK = "blank"  # vacía o casi


@dataclass(frozen=True)
class PageStats:
    """Medidas de una página."""

    number: int
    width: float  # puntos
    height: float
    visible_chars: int
    total_chars: int  # visible + invisible
    image_count: int
    image_coverage: float  # 0..1

    @property
    def hidden_chars(self) -> int:
        return max(0, self.total_chars - self.visible_chars)

    @property
    def landscape(self) -> bool:
        return self.width > self.height * 1.1

    @property
    def kind(self) -> PageKind:
        if (
            self.visible_chars <= OCR_MAX_VISIBLE_CHARS
            and self.hidden_chars >= MIN_TEXT_CHARS
            and self.hidden_chars > OCR_HIDDEN_FACTOR * self.visible_chars
        ):
            return PageKind.OCR
        if self.visible_chars >= MIN_TEXT_CHARS:
            return PageKind.TEXT
        if self.image_coverage >= SCAN_MIN_COVERAGE:
            return PageKind.IMAGE
        if self.visible_chars > 0:
            return PageKind.TEXT  # poco texto: portadilla, título de capítulo...
        return PageKind.BLANK


@dataclass
class PdfReport:
    """Todo lo que sabemos de un PDF tras analizarlo."""

    path: Path
    file_size: int
    info: PdfInfo
    pages: list[PageStats]
    outline: list[OutlineItem]
    text_available: bool  # False si no se pudo extraer texto (falta pdftohtml...)
    heading_candidates: int  # líneas cortas con letra claramente mayor que el cuerpo
    word_count: int  # palabras en las páginas analizadas
    language: str | None
    garbled_ratio: float  # proporción de caracteres no válidos en el texto extraído
    thumbnail: Path | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return self.info.pages

    @property
    def analyzed_pages(self) -> int:
        return len(self.pages)

    @property
    def estimated_words(self) -> int:
        """Palabras estimadas del documento completo."""
        if not self.pages:
            return 0
        return round(self.word_count * self.page_count / len(self.pages))

    @property
    def image_count(self) -> int:
        return sum(page.image_count for page in self.pages)

    def count(self, kind: PageKind) -> int:
        return sum(1 for page in self.pages if page.kind is kind)

    @property
    def landscape_ratio(self) -> float:
        if not self.pages:
            return 0.0
        return sum(page.landscape for page in self.pages) / len(self.pages)

    @property
    def suggested_title(self) -> str:
        return clean_title(self.info.title) or title_from_filename(self.path)

    @property
    def suggested_author(self) -> str | None:
        return clean_author(self.info.author)


# --------------------------------------------------------------------------- #
# Cálculos puros (se prueban sin Poppler)
# --------------------------------------------------------------------------- #


def build_page_stats(
    *,
    last_page: int,
    info: PdfInfo,
    visible: XmlDocument | None,
    total: XmlDocument | None,
    images: list[ImageEntry] | None,
) -> list[PageStats]:
    """Combina la salida de las herramientas en medidas por página."""
    by_page: dict[int, list[ImageEntry]] = defaultdict(list)
    for entry in images or ():
        if entry.kind == "image":
            by_page[entry.page].append(entry)

    stats: list[PageStats] = []
    for number in range(1, last_page + 1):
        visible_page = visible.page(number) if visible else None
        total_page = total.page(number) if total else None
        reference = visible_page or total_page
        width = (reference.width if reference else None) or info.page_width or 612.0
        height = (reference.height if reference else None) or info.page_height or 792.0

        visible_chars = visible_page.chars if visible_page else 0
        if total is None:
            total_chars = visible_chars  # sin -hidden no se puede distinguir la capa OCR
        else:
            total_chars = max(total_page.chars if total_page else 0, visible_chars)
        if visible is None:
            visible_chars = total_chars

        page_images = by_page.get(number, [])
        area = sum(entry.area_pt2 for entry in page_images)
        coverage = min(1.0, area / (width * height)) if width > 0 and height > 0 else 0.0
        stats.append(
            PageStats(number, width, height, visible_chars, total_chars, len(page_images), coverage)
        )
    return stats


def count_heading_candidates(document: XmlDocument) -> int:
    """Líneas cortas con letra al menos un 35 % mayor que el texto principal.

    El tamaño del cuerpo es el que acumula más caracteres. Es una estimación de
    los títulos que el motor de Calibre podrá reconocer cuando no hay índice.
    """
    size_chars: Counter[float] = Counter()
    for page in document.pages:
        for line in page.lines:
            if line.font_size:
                size_chars[round(line.font_size, 1)] += len(line.text)
    if not size_chars:
        return 0
    body = size_chars.most_common(1)[0][0]
    seen: set[tuple[int, str]] = set()
    for page in document.pages:
        for line in page.lines:
            text = " ".join(line.text.split())
            if (
                line.font_size
                and line.font_size >= body * 1.35
                and 2 <= len(text) <= 100
                and any(ch.isalpha() for ch in text)
            ):
                seen.add((page.number, text.lower()))
    return len(seen)


def garbled_ratio(text: str) -> float:
    """Proporción de caracteres que delatan una extracción de texto rota.

    Cuando una fuente no tiene tabla Unicode, el texto extraído sale como
    caracteres de uso privado, de control o «�». Se ignoran los espacios.
    """
    total = bad = 0
    for char in text:
        if char.isspace():
            continue
        total += 1
        if char == "�" or unicodedata.category(char) in {"Co", "Cc", "Cn", "Cs"}:
            bad += 1
    return bad / total if total else 0.0


def median_visible_chars(pages: list[PageStats]) -> float:
    values = [page.visible_chars for page in pages]
    return float(statistics.median(values)) if values else 0.0


# --------------------------------------------------------------------------- #
# Analizador
# --------------------------------------------------------------------------- #


class PdfAnalyzer:
    """Analiza PDF con las herramientas de Poppler."""

    def __init__(
        self,
        tools: PopplerTools,
        *,
        work_dir: Path,
        max_pages: int = MAX_PAGES,
        timeout: float = 120.0,
    ) -> None:
        self.tools = tools
        self.work_dir = work_dir
        self.max_pages = max_pages
        self.timeout = timeout

    def analyze(self, pdf: Path, *, thumbnail_size: int | None = 480) -> PdfReport:
        """Analiza ``pdf``.

        Lanza :class:`~bookforge.core.errors.PdfEncryptedError`,
        :class:`~bookforge.core.errors.PdfDamagedError` o
        :class:`~bookforge.core.errors.ToolNotFoundError` si no se puede ni
        siquiera abrir. El resto de problemas quedan en ``warnings``.
        """
        pdf = pdf.absolute()
        if not pdf.is_file():
            raise PdfError(_("No se encuentra el archivo «{name}»").format(name=pdf.name))
        self.work_dir.mkdir(parents=True, exist_ok=True)

        info = self.tools.info(pdf, timeout=self.timeout)
        if info.pages == 0:
            raise PdfError(_("El PDF no tiene páginas"))
        last = min(info.pages, self.max_pages)
        warnings: list[str] = []

        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="bookforge-analysis") as pool:
            visible_job = pool.submit(self._xml, pdf, last, False)
            total_job = pool.submit(self._xml, pdf, last, True)
            images_job = pool.submit(
                self.tools.images, pdf, first=1, last=last, timeout=self.timeout
            )
            thumb_job = (
                pool.submit(self._thumbnail, pdf, thumbnail_size) if thumbnail_size else None
            )

            visible = _collect(visible_job, warnings, _("lectura del texto"))
            total = _collect(total_job, warnings, _("lectura del texto oculto (OCR)"))
            images = _collect(images_job, warnings, _("lectura de las imágenes"))
            thumbnail = _collect(thumb_job, warnings, _("miniatura")) if thumb_job else None

        pages = build_page_stats(
            last_page=last, info=info, visible=visible, total=total, images=images
        )
        text_source = total or visible
        structure = visible or total
        sample = _text_sample(text_source)
        return PdfReport(
            path=pdf,
            file_size=pdf.stat().st_size,
            info=info,
            pages=pages,
            outline=structure.outline if structure else [],
            text_available=text_source is not None,
            heading_candidates=count_heading_candidates(visible) if visible else 0,
            word_count=_count_words(text_source),
            language=detect_language(sample),
            garbled_ratio=garbled_ratio(sample),
            thumbnail=thumbnail,
            warnings=warnings,
        )

    def render_page(self, pdf: Path, *, page: int, longest_side: int, name: str) -> Path:
        """Guarda una página como PNG dentro de la carpeta de trabajo."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        output = self.work_dir / name
        return self.tools.render_page(
            pdf, page=page, output=output, longest_side=longest_side, timeout=self.timeout
        )

    def _xml(self, pdf: Path, last: int, hidden: bool) -> XmlDocument:
        return self.tools.xml(
            pdf, first=1, last=last, hidden=hidden, cwd=self.work_dir, timeout=self.timeout
        )

    def _thumbnail(self, pdf: Path, size: int) -> Path:
        return self.render_page(
            pdf, page=1, longest_side=size, name=f"thumb-{uuid.uuid4().hex}.png"
        )


def _collect(job: Future[T], warnings: list[str], what: str) -> T | None:
    """Resultado de ``job`` o ``None`` (anotando el problema) si falló."""
    try:
        return job.result()
    except BookForgeError as exc:
        log.warning("Análisis parcial (%s): %s", what, exc.message)
        warnings.append(_("Falló la {what}: {error}").format(what=what, error=exc.message))
        return None


def _text_sample(document: XmlDocument | None) -> str:
    if document is None:
        return ""
    parts: list[str] = []
    size = 0
    for page in document.pages:
        text = page.text
        parts.append(text)
        size += len(text)
        if size >= _SAMPLE_CHARS:
            break
    return "\n".join(parts)[:_SAMPLE_CHARS]


def _count_words(document: XmlDocument | None) -> int:
    if document is None:
        return 0
    return sum(len(_WORD.findall(page.text)) for page in document.pages)


__all__ = [
    "MAX_PAGES",
    "PageKind",
    "PageStats",
    "PdfAnalyzer",
    "PdfReport",
    "build_page_stats",
    "count_heading_candidates",
    "garbled_ratio",
    "median_visible_chars",
]
