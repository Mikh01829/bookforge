"""Errores de BookForge y traducción de fallos de programas externos.

Calibre y OCRmyPDF informan de los errores con trazas de Python en inglés. Las
funciones ``explain_*`` buscan patrones conocidos en el registro y devuelven un
error con un mensaje claro, una sugerencia y el final del registro como detalle
técnico. Si no reconocen el fallo, devuelven un mensaje genérico: el registro
completo sigue disponible en la interfaz.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from bookforge.i18n import _


class BookForgeError(Exception):
    """Error con un mensaje pensado para el usuario.

    Atributos:
        message: frase corta que explica qué ha pasado.
        hint: qué puede hacer el usuario para solucionarlo (puede estar vacío).
        details: información técnica (registro, salida de error...).
    """

    def __init__(self, message: str, *, hint: str = "", details: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details

    def describe(self) -> str:
        """Mensaje y sugerencia en un único texto."""
        return f"{self.message}. {self.hint}" if self.hint else self.message


class ToolNotFoundError(BookForgeError):
    """Un programa externo necesario no está instalado."""


class ToolTimeoutError(BookForgeError):
    """Un programa externo tardó demasiado en responder."""


class ToolFailedError(BookForgeError):
    """Un programa externo terminó con un código de error."""


class PdfError(BookForgeError):
    """El PDF no se puede leer."""


class PdfEncryptedError(PdfError):
    """El PDF necesita contraseña para abrirse."""


class PdfDamagedError(PdfError):
    """El archivo no es un PDF válido o está dañado."""


class ConversionError(BookForgeError):
    """Calibre no pudo generar el EPUB."""


class OcrError(BookForgeError):
    """OCRmyPDF no pudo reconocer el texto."""


@dataclass(frozen=True)
class _Rule:
    pattern: re.Pattern[str]
    message: str
    hint: str


def _rule(regex: str, message: str, hint: str) -> _Rule:
    return _Rule(re.compile(regex, re.IGNORECASE), message, hint)


def _calibre_rules() -> tuple[_Rule, ...]:
    # El orden importa: la contraseña también provoca un fallo de pdftohtml.
    return (
        _rule(
            r"incorrect password|password (is )?required|pdf (file )?is encrypted",
            _("El PDF está protegido con contraseña"),
            _(
                "Quítale la contraseña (por ejemplo: qpdf --decrypt "
                "--password=CONTRASEÑA entrada.pdf salida.pdf) y vuelve a intentarlo."
            ),
        ),
        _rule(
            r"\bDRMError\b|locked by DRM",
            _("Calibre no pudo extraer contenido del PDF"),
            _(
                "Puede tener DRM o no contener texto. Si es un escaneado, aplica OCR "
                "antes de convertir."
            ),
        ),
        _rule(
            r"could not find pdftohtml|pdftohtml\S*: (command )?not found|"
            r"no such file or directory: \S*pdftohtml",
            _("Falta pdftohtml (Poppler)"),
            _("Instala Poppler: sudo pacman -S poppler"),
        ),
        _rule(
            r"pdftohtml failed with return code",
            _("pdftohtml no pudo leer el PDF"),
            _(
                "El archivo puede estar dañado. Prueba a abrirlo en un visor de PDF y "
                "guardarlo de nuevo, o usa otro motor en «Opciones avanzadas»."
            ),
        ),
        _rule(
            r"no space left on device",
            _("No queda espacio en el disco"),
            _("Libera espacio en la carpeta de destino y en tu carpeta personal."),
        ),
        _rule(
            r"permission denied|PermissionError",
            _("Permiso denegado al leer o escribir un archivo"),
            _(
                "Comprueba que puedes escribir en la carpeta de destino. Si Calibre es "
                "un Flatpak, debe tener acceso a esa carpeta."
            ),
        ),
        _rule(
            r"\bMemoryError\b|cannot allocate memory",
            _("No hay memoria suficiente para convertir este PDF"),
            _("Cierra otras aplicaciones o desactiva «Conservar imágenes»."),
        ),
        _rule(
            r"cannot read from",
            _("Calibre no pudo leer el PDF"),
            _("Comprueba que el archivo existe y que Calibre tiene acceso a él."),
        ),
    )


def _ocr_rules() -> tuple[_Rule, ...]:
    return (
        _rule(
            r"language data|couldn'?t load any languages|failed loading language|"
            r"OCR engine does not have language data",
            _("Falta el idioma de Tesseract para el OCR"),
            _("Instala el idioma, por ejemplo: sudo pacman -S tesseract-data-spa"),
        ),
        _rule(
            r"\bEncryptedPdfError\b|input file is encrypted",
            _("El PDF está cifrado y OCRmyPDF no puede procesarlo"),
            _("Quítale la contraseña antes de aplicar OCR."),
        ),
        _rule(
            r"\bMissingDependencyError\b|could not find program|not installed",
            _("Falta un programa que necesita OCRmyPDF"),
            _("Instala Tesseract y Ghostscript: sudo pacman -S tesseract ghostscript"),
        ),
        _rule(
            r"no space left on device",
            _("No queda espacio en el disco"),
            _("El OCR necesita espacio temporal: libera espacio y vuelve a intentarlo."),
        ),
    )


# Códigos de salida documentados de OCRmyPDF (enum ``ExitCode``).
def _ocr_exit_codes() -> dict[int, tuple[str, str]]:
    return {
        2: (_("OCRmyPDF no pudo leer el PDF de entrada"), ""),
        3: (
            _("Falta un programa que necesita OCRmyPDF"),
            _("Instala Tesseract y Ghostscript: sudo pacman -S tesseract ghostscript"),
        ),
        5: (_("OCRmyPDF no pudo acceder a un archivo"), ""),
        8: (
            _("El PDF está cifrado y OCRmyPDF no puede procesarlo"),
            _("Quítale la contraseña antes de aplicar OCR."),
        ),
        9: (
            _("La configuración del OCR no es válida"),
            _("Comprueba que el idioma de Tesseract está instalado."),
        ),
    }


_EXCEPTION_LINE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception)):\s*(.+)$")


def _last_exception(lines: Sequence[str]) -> str | None:
    """Devuelve la última línea con forma ``AlgoError: mensaje`` del registro."""
    for line in reversed(lines):
        match = _EXCEPTION_LINE.match(line.strip())
        if match:
            name = match.group(1).rsplit(".", 1)[-1]
            return f"{name}: {match.group(2)}"[:240]
    return None


def explain_calibre_failure(log_lines: Sequence[str], returncode: int) -> ConversionError:
    """Convierte el registro de un ``ebook-convert`` fallido en un error comprensible."""
    tail = list(log_lines)[-300:]
    details = "\n".join(tail[-120:])
    if returncode < 0:
        return ConversionError(
            _("Calibre se detuvo de forma inesperada (señal {signal})").format(signal=-returncode),
            hint=_(
                "Puede deberse a falta de memoria. Inténtalo de nuevo o desactiva las imágenes."
            ),
            details=details,
        )
    text = "\n".join(tail)
    for rule in _calibre_rules():
        if rule.pattern.search(text):
            return ConversionError(rule.message, hint=rule.hint, details=details)
    last = _last_exception(tail)
    message = (
        _("Calibre no pudo convertir el PDF ({error})").format(error=last)
        if last
        else _("Calibre no pudo convertir el PDF (código {code})").format(code=returncode)
    )
    return ConversionError(
        message,
        hint=_(
            "Revisa el registro técnico. Prueba con otro motor en «Opciones avanzadas» "
            "o desactivando la corrección heurística."
        ),
        details=details,
    )


def explain_ocr_failure(log_lines: Sequence[str], returncode: int) -> OcrError:
    """Convierte el registro de un ``ocrmypdf`` fallido en un error comprensible."""
    tail = list(log_lines)[-300:]
    details = "\n".join(tail[-120:])
    text = "\n".join(tail)
    for rule in _ocr_rules():
        if rule.pattern.search(text):
            return OcrError(rule.message, hint=rule.hint, details=details)
    known = _ocr_exit_codes().get(returncode)
    if known:
        return OcrError(known[0], hint=known[1], details=details)
    last = _last_exception(tail)
    message = (
        _("El reconocimiento de texto (OCR) falló ({error})").format(error=last)
        if last
        else _("El reconocimiento de texto (OCR) falló (código {code})").format(code=returncode)
    )
    return OcrError(message, hint=_("Revisa el registro técnico."), details=details)
