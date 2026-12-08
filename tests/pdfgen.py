"""Generador mínimo de PDF para las pruebas de integración.

Escribe la estructura PDF a mano (sin bibliotecas) y permite crear:

- páginas con texto visible o **invisible** (modo de renderizado 3, como la
  capa de texto que añade un OCR);
- páginas con una imagen en escala de grises que las cubre (como un escaneo);
- índice (marcadores) y metadatos de título y autor.
"""

from __future__ import annotations

import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Page:
    heading: str | None = None
    lines: list[str] = field(default_factory=list)
    invisible: bool = False  # texto en modo 3: no se ve, pero se puede extraer
    image: bool = False  # imagen que cubre toda la página
    width: float = 595.0
    height: float = 842.0


def _text(value: str) -> bytes:
    """Cadena literal PDF en WinAnsi (las letras acentuadas van en octal)."""
    out = bytearray(b"(")
    for byte in value.encode("cp1252", errors="replace"):
        if byte in b"()\\":
            out += b"\\" + bytes([byte])
        elif byte < 32 or byte > 126:
            out += b"\\%03o" % byte
        else:
            out.append(byte)
    return bytes(out + b")")


def _unicode(value: str) -> bytes:
    """Cadena hexadecimal UTF-16BE con BOM (para metadatos e índice)."""
    return b"<" + (b"\xfe\xff" + value.encode("utf-16-be")).hex().upper().encode() + b">"


def _stream(header: bytes, data: bytes) -> bytes:
    return b"<< " + header + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def make_pdf(
    path: Path,
    pages: Sequence[Page],
    *,
    title: str | None = None,
    author: str | None = None,
    outline: Sequence[tuple[str, int]] = (),
) -> Path:
    """Escribe el PDF en ``path``. ``outline``: (título, número de página)."""
    objects: list[bytes] = []

    def add(body: bytes = b"") -> int:
        objects.append(body)
        return len(objects)

    catalog = add()
    pages_id = add()
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")

    page_ids: list[int] = []
    for page in pages:
        resources = [b"/Font << /F1 %d 0 R >>" % font]
        content = bytearray()
        if page.image:
            width_px, height_px = 120, 170
            pixels = zlib.compress(bytes([205]) * (width_px * height_px))
            image = add(
                _stream(
                    b"/Type /XObject /Subtype /Image /Width %d /Height %d "
                    b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode"
                    % (width_px, height_px),
                    pixels,
                )
            )
            resources.append(b"/XObject << /Im1 %d 0 R >>" % image)
            content += b"q %.2f 0 0 %.2f 0 0 cm /Im1 Do Q\n" % (page.width, page.height)
        mode = b"3 Tr " if page.invisible else b""
        y = page.height - 90
        if page.heading:
            content += b"BT /F1 24 Tf %s72 %.2f Td %s Tj ET\n" % (mode, y, _text(page.heading))
            y -= 44
        if page.lines:
            content += b"BT /F1 11 Tf 15 TL %s72 %.2f Td\n" % (mode, y)
            for line in page.lines:
                content += _text(line) + b" Tj T*\n"
            content += b"ET\n"
        contents = add(_stream(b"", bytes(content)))
        page_ids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] "
                b"/Resources << %s >> /Contents %d 0 R >>"
                % (pages_id, page.width, page.height, b" ".join(resources), contents)
            )
        )

    kids = b" ".join(b"%d 0 R" % number for number in page_ids)
    objects[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_ids))

    catalog_entries = [b"/Type /Catalog /Pages %d 0 R" % pages_id]
    if outline:
        root = add()
        items = [add() for _ in outline]
        for index, (item_title, page_number) in enumerate(outline):
            entry = [
                b"/Title " + _unicode(item_title),
                b"/Parent %d 0 R" % root,
                b"/Dest [%d 0 R /Fit]" % page_ids[page_number - 1],
            ]
            if index > 0:
                entry.append(b"/Prev %d 0 R" % items[index - 1])
            if index < len(items) - 1:
                entry.append(b"/Next %d 0 R" % items[index + 1])
            objects[items[index] - 1] = b"<< " + b" ".join(entry) + b" >>"
        objects[root - 1] = b"<< /Type /Outlines /First %d 0 R /Last %d 0 R /Count %d >>" % (
            items[0],
            items[-1],
            len(items),
        )
        catalog_entries.append(b"/Outlines %d 0 R /PageMode /UseOutlines" % root)
    objects[catalog - 1] = b"<< " + b" ".join(catalog_entries) + b" >>"

    info_entries = []
    if title:
        info_entries.append(b"/Title " + _unicode(title))
    if author:
        info_entries.append(b"/Author " + _unicode(author))
    info = add(b"<< " + b" ".join(info_entries) + b" >>") if info_entries else None

    data = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        data += b"%010d 00000 n \n" % offset
    trailer = [b"/Size %d" % (len(objects) + 1), b"/Root %d 0 R" % catalog]
    if info is not None:
        trailer.append(b"/Info %d 0 R" % info)
    data += b"trailer\n<< " + b" ".join(trailer) + b" >>\nstartxref\n%d\n%%%%EOF\n" % xref
    path.write_bytes(bytes(data))
    return path


# Texto de ejemplo en español (dominio público).
SAMPLE_LINES = [
    "En un lugar de la Mancha, de cuyo nombre no quiero acordarme, no ha mucho",
    "tiempo que vivía un hidalgo de los de lanza en astillero, adarga antigua,",
    "rocín flaco y galgo corredor. Una olla de algo más vaca que carnero, salpicón",
    "las más noches, duelos y quebrantos los sábados, lentejas los viernes, algún",
    "palomino de añadidura los domingos, consumían las tres partes de su hacienda.",
    "El resto della concluían sayo de velarte, calzas de velludo para las fiestas",
    "con sus pantuflos de lo mismo, y los días de entre semana se honraba con su",
    "vellorí de lo más fino. Tenía en su casa una ama que pasaba de los cuarenta,",
]


def text_book(path: Path, chapters: int = 6) -> Path:
    """Libro de texto digital con índice, título y autor."""
    pages = [
        Page(heading=f"Capítulo {number}", lines=SAMPLE_LINES * 4)
        for number in range(1, chapters + 1)
    ]
    outline = [(f"Capítulo {number}", number) for number in range(1, chapters + 1)]
    return make_pdf(path, pages, title="Libro de prueba", author="Ana Pérez", outline=outline)


def scanned_book(path: Path, pages: int = 5, *, ocr_layer: bool = False) -> Path:
    """Escaneo: imágenes de página, con o sin capa de texto invisible."""
    lines = SAMPLE_LINES * 3 if ocr_layer else []
    return make_pdf(path, [Page(lines=lines, invisible=True, image=True) for _ in range(pages)])
