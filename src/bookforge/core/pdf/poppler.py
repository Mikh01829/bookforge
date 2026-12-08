"""Herramientas de Poppler: localización, ejecución e interpretación de su salida.

Se usan las mismas utilidades que emplea Calibre por dentro (``pdftohtml``), de
modo que el diagnóstico refleja lo que Calibre podrá extraer:

- ``pdfinfo``: número de páginas, metadatos, cifrado.
- ``pdftohtml -xml``: texto por página, tamaños de letra e índice (marcadores).
  Sin ``-hidden`` omite el texto invisible (capas OCR); con ``-hidden`` lo incluye.
- ``pdfimages -list``: imágenes de cada página y su resolución, de donde se
  deduce qué parte de la página cubren.
- ``pdftoppm``: imagen de una página (miniatura y portada).

Las funciones ``parse_*`` son puras y se prueban con salidas reales de ejemplo.
"""

from __future__ import annotations

import html
import math
import os
import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from bookforge.core.errors import (
    PdfDamagedError,
    PdfEncryptedError,
    PdfError,
    ToolFailedError,
    ToolNotFoundError,
)
from bookforge.core.process import ToolResult, run_tool
from bookforge.i18n import _

TOOL_NAMES = ("pdfinfo", "pdftohtml", "pdfimages", "pdftoppm")
# El binario oficial de Calibre trae su propio Poppler.
_EXTRA_DIRS = (Path("/opt/calibre/bin"),)
INSTALL_HINT = _("Instala Poppler: sudo pacman -S poppler")


# --------------------------------------------------------------------------- #
# Estructuras
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PdfInfo:
    """Datos de ``pdfinfo``."""

    pages: int
    title: str | None = None
    author: str | None = None
    encrypted: bool = False
    permissions: str | None = None  # p. ej. "print:yes copy:no change:no ..."
    page_width: float | None = None  # puntos
    page_height: float | None = None
    producer: str | None = None
    creator: str | None = None
    pdf_version: str | None = None


@dataclass(frozen=True)
class ImageEntry:
    """Una imagen dibujada en una página (fila de ``pdfimages -list``)."""

    page: int
    kind: str  # "image", "mask", "smask" o "stencil"
    width: int  # píxeles
    height: int
    x_ppi: float
    y_ppi: float

    @property
    def area_pt2(self) -> float:
        """Superficie que ocupa en la página, en puntos² (1 pt = 1/72 pulgadas)."""
        if self.x_ppi <= 0 or self.y_ppi <= 0:
            return 0.0
        return (self.width / self.x_ppi * 72.0) * (self.height / self.y_ppi * 72.0)


@dataclass(frozen=True)
class TextLine:
    """Un fragmento de texto de ``pdftohtml -xml``."""

    text: str
    font_size: float | None


@dataclass
class XmlPage:
    """Una página de ``pdftohtml -xml``."""

    number: int
    width: float | None
    height: float | None
    lines: list[TextLine] = field(default_factory=list)

    @property
    def chars(self) -> int:
        """Caracteres que no son espacios."""
        return sum(len("".join(line.text.split())) for line in self.lines)

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


@dataclass(frozen=True)
class OutlineItem:
    """Entrada del índice (marcadores) del PDF."""

    title: str
    page: int | None
    level: int  # 1 = capítulo principal


@dataclass
class XmlDocument:
    """Resultado de interpretar ``pdftohtml -xml``."""

    pages: list[XmlPage]
    outline: list[OutlineItem]

    def page(self, number: int) -> XmlPage | None:
        for page in self.pages:
            if page.number == number:
                return page
        return None


# --------------------------------------------------------------------------- #
# Intérpretes de la salida
# --------------------------------------------------------------------------- #

_INFO_LINE = re.compile(r"^([A-Za-z][A-Za-z ]*?):\s*(.*)$")
_PAGE_SIZE = re.compile(r"([\d.]+)\s*x\s*([\d.]+)\s*pts")
_ATTR = re.compile(r'([\w-]+)="([^"]*)"')
_PAGE = re.compile(r"<page\b([^>]*)>(.*?)</page>", re.DOTALL)
_FONTSPEC = re.compile(r"<fontspec\b([^>]*?)/?>")
_TEXT = re.compile(r"<text\b([^>]*)>(.*?)</text>", re.DOTALL)
_TAG = re.compile(r"<[^>]+>")
_OUTLINE_TOKEN = re.compile(r"<outline>|</outline>|<item\b([^>]*)>(.*?)</item>", re.DOTALL)
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _optional(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def _as_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _as_float(value: str | None) -> float | None:
    try:
        number = float(value) if value is not None else None
    except ValueError:
        return None
    return number if number is not None and math.isfinite(number) else None


def parse_pdfinfo(text: str) -> PdfInfo:
    """Interpreta la salida de ``pdfinfo``. Lanza :class:`PdfDamagedError` si falta «Pages»."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = _INFO_LINE.match(line)
        if match:
            values.setdefault(match.group(1).strip().lower(), match.group(2).strip())

    pages = _as_int(values.get("pages"))
    if pages is None or pages < 0:
        raise PdfDamagedError(
            _("No se pudo leer el número de páginas del PDF"),
            hint=_("El archivo puede estar dañado."),
            details=text[-2000:],
        )

    encrypted_text = values.get("encrypted", "no")
    encrypted = encrypted_text.lower().startswith("yes")
    permissions = None
    if encrypted:
        match = re.search(r"\((.*)\)", encrypted_text)
        permissions = match.group(1) if match else None

    width = height = None
    size = _PAGE_SIZE.search(values.get("page size", ""))
    if size:
        width, height = _as_float(size.group(1)), _as_float(size.group(2))

    return PdfInfo(
        pages=pages,
        title=_optional(values.get("title")),
        author=_optional(values.get("author")),
        encrypted=encrypted,
        permissions=permissions,
        page_width=width,
        page_height=height,
        producer=_optional(values.get("producer")),
        creator=_optional(values.get("creator")),
        pdf_version=_optional(values.get("pdf version")),
    )


def parse_pdfimages_list(text: str) -> list[ImageEntry]:
    """Interpreta ``pdfimages -list``.

    Columnas: ``page num type width height color comp bpc enc interp object ID
    x-ppi y-ppi size ratio``. Las imágenes en línea muestran ``[inline]`` en
    lugar de «object ID», por eso las últimas columnas se leen desde el final.
    """
    entries: list[ImageEntry] = []
    in_table = False
    for line in text.splitlines():
        if not in_table:
            in_table = line.startswith("---")
            continue
        parts = line.split()
        if len(parts) < 14:
            continue
        try:
            page, kind = int(parts[0]), parts[2]
            width, height = int(parts[3]), int(parts[4])
        except ValueError:
            continue
        x_ppi = _as_float(parts[-4]) or 0.0
        y_ppi = _as_float(parts[-3]) or 0.0
        entries.append(ImageEntry(page, kind, width, height, x_ppi, y_ppi))
    return entries


def _attributes(raw: str) -> dict[str, str]:
    return dict(_ATTR.findall(raw))


def _clean_text(raw: str) -> str:
    return html.unescape(_TAG.sub("", raw)).replace(" ", " ")


def parse_pdftohtml_xml(xml: str) -> XmlDocument:
    """Interpreta la salida de ``pdftohtml -xml``.

    Se usan expresiones regulares en lugar de un analizador XML porque la salida
    de pdftohtml no siempre es XML válido (caracteres de control, entidades
    HTML...) y solo hacen falta unos pocos elementos.
    """
    xml = _CONTROL_CHARS.sub("", xml)

    font_sizes: dict[str, float] = {}
    for match in _FONTSPEC.finditer(xml):
        attrs = _attributes(match.group(1))
        size = _as_float(attrs.get("size"))
        if "id" in attrs and size is not None:
            font_sizes[attrs["id"]] = size

    pages: list[XmlPage] = []
    for match in _PAGE.finditer(xml):
        attrs = _attributes(match.group(1))
        number = _as_int(attrs.get("number")) or len(pages) + 1
        page = XmlPage(number, _as_float(attrs.get("width")), _as_float(attrs.get("height")))
        for text_match in _TEXT.finditer(match.group(2)):
            content = _clean_text(text_match.group(2))
            if content.strip():
                font = _attributes(text_match.group(1)).get("font", "")
                page.lines.append(TextLine(content, font_sizes.get(font)))
        pages.append(page)

    return XmlDocument(pages, _parse_outline(xml))


def _parse_outline(xml: str) -> list[OutlineItem]:
    # El índice va al final: <outline><item page="1">Título</item><outline>...hijos...
    start = xml.find("<outline>")
    if start < 0:
        return []
    items: list[OutlineItem] = []
    level = 0
    for match in _OUTLINE_TOKEN.finditer(xml, start):
        token = match.group(0)
        if token == "<outline>":
            level += 1
        elif token == "</outline>":
            level -= 1
            if level <= 0:
                break
        else:
            title = " ".join(_clean_text(match.group(2)).split())
            if title:
                page = _as_int(_attributes(match.group(1) or "").get("page"))
                items.append(OutlineItem(title, page, max(level, 1)))
    return items


# --------------------------------------------------------------------------- #
# Ejecución
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PopplerTools:
    """Rutas de las utilidades de Poppler disponibles."""

    paths: Mapping[str, str]

    @classmethod
    def locate(cls) -> PopplerTools:
        found: dict[str, str] = {}
        for name in TOOL_NAMES:
            path = shutil.which(name)
            if path is None:
                for directory in _EXTRA_DIRS:
                    candidate = directory / name
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        path = str(candidate)
                        break
            if path is not None:
                found[name] = path
        return cls(found)

    @property
    def missing(self) -> list[str]:
        return [name for name in TOOL_NAMES if name not in self.paths]

    def has(self, name: str) -> bool:
        return name in self.paths

    def _require(self, name: str) -> str:
        try:
            return self.paths[name]
        except KeyError:
            raise ToolNotFoundError(
                _("No se encontró «{program}» (Poppler)").format(program=name), hint=INSTALL_HINT
            ) from None

    def info(self, pdf: Path, *, timeout: float = 30.0) -> PdfInfo:
        """Ejecuta ``pdfinfo``. Detecta PDF con contraseña o dañados."""
        result = run_tool([self._require("pdfinfo"), "-enc", "UTF-8", str(pdf)], timeout=timeout)
        if not result.ok:
            raise _pdf_error(result)
        return parse_pdfinfo(result.stdout)

    def xml(
        self,
        pdf: Path,
        *,
        first: int,
        last: int,
        hidden: bool,
        cwd: Path,
        timeout: float = 120.0,
    ) -> XmlDocument:
        """Texto e índice con ``pdftohtml -xml`` (sin imágenes, coordenadas en puntos)."""
        args = [
            self._require("pdftohtml"),
            "-xml",
            "-i",
            "-q",
            "-stdout",
            "-nodrm",
            "-enc",
            "UTF-8",
            "-zoom",
            "1",
            "-f",
            str(first),
            "-l",
            str(last),
        ]
        if hidden:
            args.append("-hidden")
        args.append(str(pdf))
        result = run_tool(args, timeout=timeout, cwd=cwd)
        if not result.ok:
            raise _tool_failed("pdftohtml", result)
        return parse_pdftohtml_xml(result.stdout)

    def images(
        self, pdf: Path, *, first: int, last: int, timeout: float = 120.0
    ) -> list[ImageEntry]:
        """Imágenes de las páginas ``first``–``last`` con ``pdfimages -list``."""
        args = [self._require("pdfimages"), "-list", "-f", str(first), "-l", str(last), str(pdf)]
        result = run_tool(args, timeout=timeout)
        if not result.ok:
            raise _tool_failed("pdfimages", result)
        return parse_pdfimages_list(result.stdout)

    def render_page(
        self, pdf: Path, *, page: int, output: Path, longest_side: int, timeout: float = 60.0
    ) -> Path:
        """Guarda la página ``page`` como imagen (lado mayor: ``longest_side`` px).

        El formato sale de la extensión de ``output``: ``.jpg`` (JPEG de calidad
        90, adecuado para portadas porque ocupa mucho menos) o ``.png``.
        """
        jpeg = output.suffix.lower() in {".jpg", ".jpeg"}
        prefix = output.with_suffix("")
        image_format = ["-jpeg", "-jpegopt", "quality=90"] if jpeg else ["-png"]
        args = [
            self._require("pdftoppm"),
            *image_format,
            "-singlefile",
            "-f",
            str(page),
            "-l",
            str(page),
            "-scale-to",
            str(longest_side),
            str(pdf),
            str(prefix),
        ]
        result = run_tool(args, timeout=timeout)
        produced = prefix.with_suffix(".jpg" if jpeg else ".png")
        if not result.ok or not produced.is_file():
            raise _tool_failed("pdftoppm", result)
        if produced != output:
            produced.replace(output)
        return output


def _pdf_error(result: ToolResult) -> PdfError:
    message = result.stderr.strip() or result.stdout.strip()
    if re.search(r"incorrect password|password", message, re.IGNORECASE):
        return PdfEncryptedError(
            _("El PDF está protegido con contraseña"),
            hint=_(
                "Quítale la contraseña (por ejemplo: qpdf --decrypt "
                "--password=CONTRASEÑA entrada.pdf salida.pdf) y ábrelo de nuevo."
            ),
            details=message[-2000:],
        )
    return PdfDamagedError(
        _("El archivo no es un PDF válido o está dañado"),
        hint=_("Prueba a abrirlo en un visor de PDF y guardarlo de nuevo."),
        details=message[-2000:],
    )


def _tool_failed(name: str, result: ToolResult) -> ToolFailedError:
    message = (result.stderr.strip() or result.stdout.strip())[-2000:]
    return ToolFailedError(
        _("«{program}» terminó con error (código {code})").format(
            program=name, code=result.returncode
        ),
        details=message,
    )
