"""Herramientas externas disponibles en el sistema.

BookForge depende de programas externos que pueden faltar o tener versiones
distintas. :func:`detect_environment` los busca una vez (al arrancar) y el
resto del código consulta el :class:`Environment` resultante en lugar de
suponer nada.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from bookforge.core.calibre import (
    IMAGES_ENGINE_VERSION,
    CalibreInstallation,
    locate_calibre,
    probe_calibre,
)
from bookforge.core.calibre import (
    INSTALL_HINT as CALIBRE_HINT,
)
from bookforge.core.ocr import OcrTools, locate_ocr
from bookforge.core.pdf.poppler import INSTALL_HINT as POPPLER_HINT
from bookforge.core.pdf.poppler import PopplerTools
from bookforge.i18n import _

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Requirement:
    """Algo que falta para usar BookForge con normalidad."""

    message: str
    hint: str
    blocking: bool  # True si impide convertir


@dataclass(frozen=True)
class Environment:
    calibre: CalibreInstallation | None
    poppler: PopplerTools
    ocr: OcrTools | None

    @property
    def can_convert(self) -> bool:
        return self.calibre is not None

    @property
    def can_analyze(self) -> bool:
        return self.poppler.has("pdfinfo") and self.poppler.has("pdftohtml")

    @property
    def can_ocr(self) -> bool:
        """OCR útil: OCRmyPDF instalado y un Calibre que lea su capa de texto."""
        return self.ocr is not None and self.calibre is not None and self.calibre.reads_ocr_layer

    def missing(self) -> list[Requirement]:
        """Requisitos que faltan, del más grave al menos grave."""
        problems: list[Requirement] = []
        if self.calibre is None:
            problems.append(
                Requirement(_("Falta Calibre, el motor de conversión"), CALIBRE_HINT, blocking=True)
            )
        if self.poppler.missing:
            problems.append(
                Requirement(
                    _("Faltan utilidades de Poppler: {tools}").format(
                        tools=", ".join(self.poppler.missing)
                    ),
                    _("Sin ellas no se puede analizar el PDF. {hint}").format(hint=POPPLER_HINT),
                    blocking=False,
                )
            )
        return problems

    def describe(self) -> str:
        """Resumen en texto (para «bookforge-cli doctor» y «Acerca de»)."""
        lines: list[str] = []
        if self.calibre is None:
            lines.append(_("Calibre: no encontrado. {hint}").format(hint=CALIBRE_HINT))
        else:
            lines.append(
                _("Calibre: {description} — {command}").format(
                    description=self.calibre.description, command=" ".join(self.calibre.command)
                )
            )
            yes, no = _("sí"), _("no")
            lines.append(
                _("  Motor de PDF configurable: {value}").format(
                    value=yes if self.calibre.has_engine_option else no
                )
            )
            lines.append(
                _("  Lee capas OCR y motor «images» (≥ {version}): {value}").format(
                    version=".".join(map(str, IMAGES_ENGINE_VERSION)),
                    value=yes if self.calibre.reads_ocr_layer else no,
                )
            )
        if self.poppler.missing:
            lines.append(
                _("Poppler: faltan {tools}. {hint}").format(
                    tools=", ".join(self.poppler.missing), hint=POPPLER_HINT
                )
            )
        else:
            lines.append(_("Poppler: {path}").format(path=self.poppler.paths["pdfinfo"]))
        if self.ocr is None:
            lines.append(_("OCR: OCRmyPDF no encontrado (opcional, AUR: paru -S ocrmypdf)"))
        else:
            languages = ", ".join(sorted(self.ocr.languages)) or _("ninguno")
            lines.append(
                _("OCR: {path} — idiomas de Tesseract: {languages}").format(
                    path=self.ocr.ocrmypdf, languages=languages
                )
            )
        return "\n".join(lines)


def detect_environment(calibre_path: str | None = None, *, probe: bool = True) -> Environment:
    """Busca Calibre, Poppler y OCRmyPDF.

    Con ``probe`` se consulta además la versión y las opciones de Calibre, lo
    que tarda uno o dos segundos (Calibre arranca dos veces): conviene
    llamarla fuera del hilo de la interfaz.
    """
    calibre = locate_calibre(calibre_path)
    if calibre is not None and probe:
        calibre = probe_calibre(calibre)
    environment = Environment(calibre=calibre, poppler=PopplerTools.locate(), ocr=locate_ocr())
    log.info("Entorno detectado:\n%s", environment.describe())
    return environment
