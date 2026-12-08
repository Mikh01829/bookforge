"""Reconocimiento de texto (OCR) opcional con OCRmyPDF y Tesseract.

OCRmyPDF añade a un PDF escaneado una capa de texto invisible. Calibre 9.20 o
posterior sabe extraer esa capa, así que el flujo es: OCR → Calibre.
OCRmyPDF no está en los repositorios oficiales de Arch (sí en AUR); Tesseract y
sus idiomas sí (``tesseract-data-spa``, ``tesseract-data-eng``...).
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

from bookforge.core.errors import BookForgeError
from bookforge.core.process import run_tool
from bookforge.i18n import _

log = logging.getLogger(__name__)

INSTALL_HINT = _(
    "Instala OCRmyPDF (AUR: paru -S ocrmypdf) y el idioma de Tesseract "
    "(sudo pacman -S tesseract-data-spa)."
)

# Código ISO 639-1 → código de idioma de Tesseract (paquete tesseract-data-<código>).
TESSERACT_CODES: dict[str, str] = {
    "es": "spa",
    "en": "eng",
    "fr": "fra",
    "de": "deu",
    "it": "ita",
    "pt": "por",
    "ca": "cat",
    "gl": "glg",
    "eu": "eus",
    "nl": "nld",
    "la": "lat",
    "ru": "rus",
    "pl": "pol",
    "zh": "chi_sim",
    "ja": "jpn",
}


@dataclass(frozen=True)
class OcrTools:
    """Herramientas de OCR disponibles."""

    ocrmypdf: str
    tesseract: str | None
    languages: frozenset[str]  # idiomas de Tesseract instalados ("spa", "eng"...)


def parse_tesseract_languages(text: str) -> frozenset[str]:
    """Interpreta la salida de ``tesseract --list-langs``."""
    languages: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or " " in line or line.endswith(":"):
            continue  # cabecera «List of available languages in ...:»
        languages.add(line)
    languages.discard("osd")  # detección de orientación, no es un idioma
    return frozenset(languages)


def locate_ocr() -> OcrTools | None:
    """Devuelve las herramientas de OCR o ``None`` si OCRmyPDF no está instalado."""
    ocrmypdf = shutil.which("ocrmypdf")
    if not ocrmypdf:
        return None
    tesseract = shutil.which("tesseract")
    languages: frozenset[str] = frozenset()
    if tesseract:
        try:
            result = run_tool([tesseract, "--list-langs"], timeout=20)
            languages = parse_tesseract_languages(result.stdout + "\n" + result.stderr)
        except BookForgeError as exc:
            log.warning("No se pudieron listar los idiomas de Tesseract: %s", exc.message)
    return OcrTools(ocrmypdf, tesseract, languages)


def tesseract_code(language: str | None) -> str | None:
    """Código de Tesseract para un idioma ISO 639-1 (``"es"`` → ``"spa"``)."""
    if not language:
        return None
    return TESSERACT_CODES.get(language.split("-")[0].lower())


def ocr_languages(language: str | None, available: frozenset[str]) -> list[str]:
    """Idiomas que se pasarán a Tesseract.

    Se usa el idioma del libro si está instalado; si no, inglés si está
    instalado; si no, ninguno (OCRmyPDF usará su valor por defecto).
    """
    wanted = tesseract_code(language)
    if wanted and (not available or wanted in available):
        return [wanted]
    if not available or "eng" in available:
        return ["eng"]
    return []


def missing_language_package(language: str | None, available: frozenset[str]) -> str | None:
    """Paquete de Arch que falta para hacer OCR en ``language`` (o ``None``)."""
    wanted = tesseract_code(language)
    if wanted and available and wanted not in available:
        return f"tesseract-data-{wanted}"
    return None


def build_ocr_command(
    tools: OcrTools,
    *,
    source: Path,
    output: Path,
    languages: list[str],
    force: bool = False,
) -> list[str]:
    """Orden ``ocrmypdf`` para añadir una capa de texto a ``source``.

    - ``--skip-text`` respeta las páginas que ya tienen texto; ``--force-ocr``
      rasteriza y reconoce todas (útil si el texto existente es ilegible).
    - ``--output-type pdf`` evita la conversión a PDF/A, que es más lenta.
    - ``--optimize 0``: el PDF es intermedio, no merece la pena optimizarlo.
    """
    args = [tools.ocrmypdf, "--force-ocr" if force else "--skip-text"]
    args += ["--output-type", "pdf", "--optimize", "0"]
    if languages:
        args += ["-l", "+".join(languages)]
    args += [str(source.absolute()), str(output.absolute())]
    return args
