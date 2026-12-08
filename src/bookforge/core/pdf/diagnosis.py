"""Diagnóstico: ¿es este PDF adecuado para convertirlo a EPUB?

A partir de un :class:`~bookforge.core.pdf.analyzer.PdfReport` y de las
herramientas disponibles (versión de Calibre, OCR) se obtiene:

- el **tipo de documento** (texto digital, escaneado, escaneado con OCR...);
- un **veredicto** (apto / con avisos / no apto);
- una lista de **avisos** explicados en lenguaje llano;
- **recomendaciones** que la interfaz aplica (ofrecer OCR, forzarlo...).

Los umbrales se documentan en ``docs/ARQUITECTURA.md`` (§5).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum

from bookforge.core.calibre import CalibreInstallation
from bookforge.core.formatting import format_count
from bookforge.core.language import language_name
from bookforge.core.models import DocumentKind
from bookforge.core.ocr import OcrTools, missing_language_package
from bookforge.core.pdf.analyzer import PageKind, PdfReport, median_visible_chars
from bookforge.i18n import _, ngettext

SCANNED_RATIO = 0.6  # páginas solo imagen para considerar el PDF escaneado
OCR_RATIO = 0.5  # páginas con capa OCR para considerar el PDF escaneado con OCR
MIXED_RATIO = 0.15  # páginas solo imagen para avisar de un documento mixto
IMAGE_HEAVY_MEDIAN_CHARS = 400  # poco texto por página...
IMAGE_HEAVY_COVERAGE = 0.35  # ...y mucha superficie con imágenes
GARBLED_WARNING = 0.2
GARBLED_POOR = 0.4
LANDSCAPE_RATIO = 0.6
LONG_DOCUMENT_PAGES = 800


class Severity(IntEnum):
    OK = 0
    INFO = 1
    WARNING = 2
    ERROR = 3


class Verdict(StrEnum):
    GOOD = "good"
    ACCEPTABLE = "acceptable"
    POOR = "poor"


@dataclass(frozen=True)
class Finding:
    """Un aviso del diagnóstico."""

    code: str  # identificador estable (útil para pruebas y para la interfaz)
    severity: Severity
    title: str
    detail: str = ""


@dataclass(frozen=True)
class Recommendation:
    """Ajustes que la interfaz aplica según el diagnóstico."""

    offer_ocr: bool = False  # mostrar la opción «Reconocer texto (OCR)»
    ocr_default: bool = False  # y activarla por defecto
    ocr_force: bool = False  # rehacer el OCR aunque haya texto (texto ilegible)


@dataclass(frozen=True)
class Diagnosis:
    kind: DocumentKind
    verdict: Verdict
    headline: str
    findings: tuple[Finding, ...]
    recommendation: Recommendation

    @property
    def worst(self) -> Severity:
        return max((finding.severity for finding in self.findings), default=Severity.OK)

    def has(self, code: str) -> bool:
        return any(finding.code == code for finding in self.findings)


def classify(report: PdfReport) -> DocumentKind:
    """Tipo de documento según la proporción de cada tipo de página."""
    if not report.text_available:
        return DocumentKind.UNKNOWN
    counted = [page for page in report.pages if page.kind is not PageKind.BLANK]
    if not counted:
        return DocumentKind.EMPTY
    total = len(counted)
    image = sum(page.kind is PageKind.IMAGE for page in counted) / total
    ocr = sum(page.kind is PageKind.OCR for page in counted) / total

    if ocr >= OCR_RATIO:
        return DocumentKind.OCR_SCANNED
    if image >= SCANNED_RATIO:
        return DocumentKind.SCANNED
    if ocr > 0 and ocr + image >= SCANNED_RATIO:
        return DocumentKind.OCR_SCANNED  # escaneado con OCR solo en parte de las páginas
    if image >= MIXED_RATIO:
        return DocumentKind.MIXED

    text_pages = [page for page in counted if page.kind is PageKind.TEXT]
    coverage = sum(page.image_coverage for page in counted) / total
    if (
        report.image_count > 0
        and median_visible_chars(text_pages) < IMAGE_HEAVY_MEDIAN_CHARS
        and coverage >= IMAGE_HEAVY_COVERAGE
    ):
        return DocumentKind.IMAGE_HEAVY
    return DocumentKind.TEXT


def _verdict(kind: DocumentKind, garbled: float, reads_ocr: bool) -> Verdict:
    if kind in (DocumentKind.SCANNED, DocumentKind.EMPTY):
        return Verdict.POOR
    if kind is DocumentKind.OCR_SCANNED and not reads_ocr:
        return Verdict.POOR
    if garbled >= GARBLED_POOR:
        return Verdict.POOR
    if kind is DocumentKind.TEXT and garbled < GARBLED_WARNING:
        return Verdict.GOOD
    return Verdict.ACCEPTABLE


def _headline(verdict: Verdict, kind: DocumentKind, garbled: float) -> str:
    """Frase que resume el diagnóstico; concreta cuando el PDF no es apto."""
    if kind is DocumentKind.UNKNOWN:
        return _("Sin diagnóstico del contenido")
    if verdict is Verdict.POOR:
        if kind is DocumentKind.SCANNED:
            return _("No apto sin OCR: es un escaneado")
        if kind is DocumentKind.EMPTY:
            return _("No apto: no hay contenido que convertir")
        if kind is DocumentKind.OCR_SCANNED:
            return _("No apto con esta versión de Calibre")
        if garbled >= GARBLED_POOR:
            return _("No apto: el texto no se puede extraer bien")
        return _("No apto para conversión automática")
    if verdict is Verdict.GOOD:
        return _("Apto para convertir")
    return _("Se puede convertir, con avisos")


def _kind_finding(
    kind: DocumentKind, report: PdfReport, calibre: CalibreInstallation | None
) -> Finding:
    image_pages = report.count(PageKind.IMAGE)
    if kind is DocumentKind.TEXT:
        return Finding(
            "text",
            Severity.OK,
            _("Texto digital"),
            _("El texto se puede extraer directamente: es el mejor caso para un EPUB."),
        )
    if kind is DocumentKind.MIXED:
        return Finding(
            "mixed",
            Severity.WARNING,
            ngettext(
                "{n} página no tiene texto", "{n} páginas no tienen texto", image_pages
            ).format(n=image_pages),
            _(
                "Pueden ser ilustraciones o páginas escaneadas. Se incluirán como imagen, "
                "sin texto que se pueda buscar ni ajustar."
            ),
        )
    if kind is DocumentKind.OCR_SCANNED:
        if calibre is not None and calibre.reads_ocr_layer:
            return Finding(
                "ocr-layer",
                Severity.INFO,
                _("Escaneado con texto reconocido (OCR)"),
                _(
                    "Calibre usará la capa de texto OCR y descartará las imágenes de las "
                    "páginas escaneadas. La calidad dependerá del reconocimiento original."
                ),
            )
        version = calibre.version_text if calibre else "?"
        return Finding(
            "ocr-layer-unsupported",
            Severity.ERROR,
            _("Tu versión de Calibre no aprovecha la capa OCR"),
            _(
                "Es un escaneado con texto OCR invisible. Calibre {version} lo ignora y el "
                "EPUB tendría solo imágenes. Hace falta Calibre 9.20 o posterior: "
                "sudo pacman -Syu cuando llegue a los repositorios, o el instalador "
                "oficial de calibre-ebook.com, que BookForge también detecta."
            ).format(version=version),
        )
    if kind is DocumentKind.SCANNED:
        return Finding(
            "scanned",
            Severity.ERROR,
            _("Escaneado sin texto: necesita OCR"),
            _(
                "Las páginas son imágenes. Sin reconocimiento de texto (OCR) el EPUB solo "
                "tendría fotos de las páginas: no podrás cambiar el tamaño de letra ni buscar."
            ),
        )
    if kind is DocumentKind.IMAGE_HEAVY:
        return Finding(
            "image-heavy",
            Severity.WARNING,
            _("Documento muy gráfico"),
            _(
                "Tiene poco texto por página y muchas imágenes (cómic, revista, "
                "diapositivas). Un EPUB ajustable puede verse peor que el PDF; prueba el "
                "motor «Imágenes de página» en «Opciones avanzadas» si está disponible."
            ),
        )
    if kind is DocumentKind.EMPTY:
        return Finding(
            "empty",
            Severity.ERROR,
            _("No se encontró contenido"),
            _(
                "El PDF no tiene texto ni imágenes detectables (puede estar formado solo "
                "por dibujos vectoriales)."
            ),
        )
    return Finding(
        "unknown",
        Severity.WARNING,
        _("No se pudo analizar el contenido"),
        _("La conversión puede funcionar igualmente, pero no se puede anticipar el resultado."),
    )


def _ocr_findings(
    report: PdfReport,
    kind: DocumentKind,
    calibre: CalibreInstallation | None,
    ocr: OcrTools | None,
) -> list[Finding]:
    findings: list[Finding] = []
    reads_ocr = calibre is not None and calibre.reads_ocr_layer
    if ocr is not None and reads_ocr:
        detail = _(
            "Activa «Reconocer texto (OCR)» en las opciones. Tarda unos segundos por página."
        )
        package = missing_language_package(report.language, ocr.languages)
        if package:
            detail += " " + _(
                "Falta el idioma del libro para Tesseract: sudo pacman -S {package}"
            ).format(package=package)
        findings.append(
            Finding("ocr-available", Severity.INFO, _("BookForge puede reconocer el texto"), detail)
        )
    elif ocr is not None:
        version = calibre.version_text if calibre else "?"
        findings.append(
            Finding(
                "ocr-needs-calibre",
                Severity.WARNING,
                _("Actualiza Calibre para usar el OCR"),
                _(
                    "OCRmyPDF está instalado, pero Calibre {version} no lee la capa de texto "
                    "que añade. Hace falta Calibre 9.20 o posterior."
                ).format(version=version),
            )
        )
    else:
        detail = _(
            "Instala OCRmyPDF (AUR: paru -S ocrmypdf) y el idioma de Tesseract "
            "(sudo pacman -S tesseract-data-spa), y reinicia BookForge."
        )
        if not reads_ocr:
            detail += " " + _("También hace falta Calibre 9.20 o posterior.")
        findings.append(Finding("ocr-missing", Severity.INFO, _("Cómo obtener el texto"), detail))
    if kind is DocumentKind.SCANNED and calibre is not None and calibre.has_images_engine:
        findings.append(
            Finding(
                "images-engine",
                Severity.INFO,
                _("Sin OCR: libro de imágenes"),
                _(
                    "Si no aplicas OCR, se usará el motor «Imágenes de página» de Calibre: "
                    "cada página será una imagen, como en el PDF."
                ),
            )
        )
    return findings


def diagnose(
    report: PdfReport,
    *,
    calibre: CalibreInstallation | None,
    ocr: OcrTools | None,
) -> Diagnosis:
    """Diagnostica ``report`` teniendo en cuenta las herramientas disponibles."""
    kind = classify(report)
    reads_ocr = calibre is not None and calibre.reads_ocr_layer
    findings = [_kind_finding(kind, report, calibre)]

    garbled = report.garbled_ratio
    text_kinds = (DocumentKind.TEXT, DocumentKind.MIXED, DocumentKind.IMAGE_HEAVY)
    ocr_force = garbled >= GARBLED_WARNING and kind in text_kinds
    if ocr_force:
        findings.append(
            Finding(
                "garbled",
                Severity.ERROR if garbled >= GARBLED_POOR else Severity.WARNING,
                _("El texto extraído parece ilegible"),
                _(
                    "El {percent} % de los caracteres no son válidos (fuentes sin tabla "
                    "Unicode). El EPUB podría mostrar símbolos sin sentido; rehacer el OCR "
                    "suele arreglarlo."
                ).format(percent=round(garbled * 100)),
            )
        )

    image_pages = report.count(PageKind.IMAGE)
    needs_ocr = kind in (DocumentKind.SCANNED, DocumentKind.MIXED) or (
        kind is DocumentKind.OCR_SCANNED and image_pages > 0
    )
    if needs_ocr or ocr_force:
        findings.extend(_ocr_findings(report, kind, calibre, ocr))

    if report.outline:
        total = len(report.outline)
        top = sum(1 for item in report.outline if item.level == 1)
        findings.append(
            Finding(
                "outline",
                Severity.OK,
                ngettext("Índice con {n} entrada", "Índice con {n} entradas", total).format(
                    n=total
                ),
                ngettext(
                    "Se usará como tabla de contenidos del EPUB ({top} capítulo principal).",
                    "Se usará como tabla de contenidos del EPUB ({top} capítulos principales).",
                    top,
                ).format(top=top),
            )
        )
    elif kind not in (DocumentKind.SCANNED, DocumentKind.EMPTY, DocumentKind.UNKNOWN):
        detail = _("Calibre detectará los capítulos por sus títulos.")
        if report.heading_candidates >= 3:
            detail = _(
                "Calibre detectará los capítulos por sus títulos; hay unos {n} destacados "
                "por su tamaño de letra."
            ).format(n=report.heading_candidates)
        findings.append(Finding("no-outline", Severity.INFO, _("El PDF no tiene índice"), detail))

    if report.landscape_ratio >= LANDSCAPE_RATIO:
        findings.append(
            Finding(
                "landscape",
                Severity.WARNING,
                _("Páginas apaisadas"),
                _(
                    "Parece una presentación o un documento horizontal; en un lector de "
                    "libros puede verse peor que el PDF."
                ),
            )
        )
    if report.info.encrypted:
        findings.append(
            Finding(
                "restricted",
                Severity.INFO,
                _("PDF con restricciones de uso"),
                _(
                    "Calibre las ignora al convertir. Asegúrate de tener derecho a convertir "
                    "este documento."
                ),
            )
        )
    if report.page_count >= LONG_DOCUMENT_PAGES:
        findings.append(
            Finding(
                "long",
                Severity.INFO,
                _("Documento largo"),
                _("Tiene {pages} páginas: la conversión puede tardar varios minutos.").format(
                    pages=report.page_count
                ),
            )
        )
    if report.analyzed_pages < report.page_count:
        findings.append(
            Finding(
                "partial",
                Severity.INFO,
                _("Análisis parcial"),
                _("Se analizaron las primeras {n} de {total} páginas.").format(
                    n=report.analyzed_pages, total=report.page_count
                ),
            )
        )
    for warning in report.warnings:
        findings.append(
            Finding("analysis-warning", Severity.WARNING, _("Análisis incompleto"), warning)
        )

    can_ocr = ocr is not None and reads_ocr
    recommendation = Recommendation(
        offer_ocr=can_ocr and (needs_ocr or ocr_force),
        ocr_default=can_ocr and kind is DocumentKind.SCANNED,
        ocr_force=ocr_force,
    )
    verdict = _verdict(kind, garbled, reads_ocr)
    return Diagnosis(
        kind, verdict, _headline(verdict, kind, garbled), tuple(findings), recommendation
    )


def report_summary(report: PdfReport) -> str:
    """Resumen de una línea: «312 páginas · ~85 000 palabras · Español»."""
    parts = [
        ngettext("{n} página", "{n} páginas", report.page_count).format(
            n=format_count(report.page_count)
        )
    ]
    if report.text_available and report.estimated_words:
        parts.append(_("~{n} palabras").format(n=format_count(report.estimated_words)))
    if report.language:
        parts.append(language_name(report.language))
    return " · ".join(parts)
