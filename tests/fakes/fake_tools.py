"""Imitación de Poppler y OCRmyPDF para las pruebas.

El programa se elige con el primer argumento (``pdfinfo``, ``pdftohtml``,
``pdfimages``, ``pdftoppm`` u ``ocrmypdf``); la salida sale de los archivos de
ejemplo indicados en variables de entorno ``FAKE_*``.
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import zlib
from pathlib import Path


def tiny_png() -> bytes:
    """PNG válido de 1×1 píxel."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"\x00\xff\xff\xff")
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")
    )


def _print_file(variable: str) -> int:
    path = os.environ.get(variable)
    if not path:
        print(f"{variable} no definida", file=sys.stderr)
        return 99
    sys.stdout.write(Path(path).read_text(encoding="utf-8"))
    return 0


def main(tool: str, args: list[str]) -> int:
    if tool == "pdfinfo":
        if os.environ.get("FAKE_PDFINFO_ERROR"):
            print(os.environ["FAKE_PDFINFO_ERROR"], file=sys.stderr)
            return 1
        return _print_file("FAKE_PDFINFO")
    if tool == "pdftohtml":
        return _print_file("FAKE_XML_HIDDEN" if "-hidden" in args else "FAKE_XML_VISIBLE")
    if tool == "pdfimages":
        return _print_file("FAKE_IMAGES")
    if tool == "pdftoppm":
        suffix = ".jpg" if "-jpeg" in args else ".png"
        Path(args[-1] + suffix).write_bytes(tiny_png())
        return 0
    if tool == "ocrmypdf":
        if os.environ.get("FAKE_OCR_FAIL"):
            print("OCR engine does not have language data for: fra", file=sys.stderr)
            return 3
        shutil.copyfile(args[-2], args[-1])
        print("Output file is a PDF/A-2B (as expected)", file=sys.stderr)
        return 0
    print(f"herramienta desconocida: {tool}", file=sys.stderr)
    return 98


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2:]))
