"""Imitación de ``ebook-convert`` para las pruebas.

Se comporta según la variable ``FAKE_CALIBRE_MODE``:

- ``ok`` (por defecto): imprime el progreso como Calibre y escribe un EPUB mínimo.
- ``fail``: termina con una traza de Python.
- ``password``: falla como con un PDF protegido.
- ``empty``: termina bien pero sin escribir el EPUB.
- ``slow``: espera mucho tiempo (para probar la cancelación).

Si ``FAKE_CALIBRE_ARGS`` apunta a un archivo, guarda ahí los argumentos.
"""

from __future__ import annotations

import os
import sys
import time
import zipfile
from pathlib import Path


def main(argv: list[str]) -> int:
    if "--version" in argv:
        print("ebook-convert.py (calibre 9.20.0)")
        return 0
    if "--help" in argv:
        help_text = Path(__file__).parent.parent / "fixtures" / "calibre_help.txt"
        print(help_text.read_text(encoding="utf-8"))
        return 0
    record = os.environ.get("FAKE_CALIBRE_ARGS")
    if record:
        Path(record).write_text("\n".join(argv), encoding="utf-8")
    output = Path(argv[1])
    mode = os.environ.get("FAKE_CALIBRE_MODE", "ok")

    print("Conversion options changed from defaults:", flush=True)
    print("1% Converting input to HTML...", flush=True)
    if mode == "fail":
        print("Traceback (most recent call last):")
        print('  File "convert.py", line 1, in <module>')
        print("ValueError: No se pudo procesar la página 7")
        return 1
    if mode == "password":
        print("calibre.ebooks.pdf.pdftohtml: pdftohtml failed with return code: 1")
        print("Command Line Error: Incorrect password")
        return 1
    if mode == "slow":
        time.sleep(60)
    print("34% Running transforms on e-book...", flush=True)
    print("67% Creating EPUB Output...", flush=True)
    if mode != "empty":
        with zipfile.ZipFile(output, "w") as epub:
            epub.writestr("mimetype", "application/epub+zip")
            epub.writestr("META-INF/container.xml", "<container/>")
    print(f"EPUB output written to {output}")
    print(f"Output saved to   {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
