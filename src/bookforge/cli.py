"""Herramienta de línea de órdenes ``bookforge-cli``.

Usa el mismo núcleo que la interfaz gráfica, sin depender de GTK:

- ``bookforge-cli doctor``: qué herramientas hay instaladas y qué falta.
- ``bookforge-cli analyze libro.pdf [--json]``: diagnóstico de un PDF.
- ``bookforge-cli convert libro.pdf [-o salida.epub] [opciones]``: conversión.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import tempfile
import textwrap
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from bookforge import __version__
from bookforge.core.environment import Environment, detect_environment
from bookforge.core.errors import BookForgeError, OcrError, PdfError, ToolNotFoundError
from bookforge.core.formatting import format_duration, format_percent
from bookforge.core.metadata import parse_authors, title_from_filename
from bookforge.core.models import (
    BookMetadata,
    ConversionOptions,
    ConversionRequest,
    CoverMode,
    PdfEngine,
)
from bookforge.core.naming import epub_filename, normalize_user_filename
from bookforge.core.paths import cache_dir, ensure_dir
from bookforge.core.pdf.analyzer import PageKind, PdfAnalyzer, PdfReport
from bookforge.core.pdf.diagnosis import Diagnosis, Severity, Verdict, diagnose, report_summary
from bookforge.core.pipeline import ConversionJob, JobResult, JobState
from bookforge.i18n import _

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_CANCELLED = 130

_SEVERITY_TAGS = {
    Severity.OK: "✓",
    Severity.INFO: "i",
    Severity.WARNING: "!",
    Severity.ERROR: "✗",
}


# --------------------------------------------------------------------------- #
# Salida por consola
# --------------------------------------------------------------------------- #


class ConsoleListener:
    """Muestra el progreso de una conversión en la terminal."""

    def __init__(self, stream: TextIO = sys.stderr, *, verbose: bool = False) -> None:
        self.stream = stream
        self.verbose = verbose
        self.interactive = stream.isatty() and not verbose
        self._stage: str | None = None
        self._lock = threading.Lock()

    def job_progress(self, fraction: float, stage: str) -> None:
        with self._lock:
            if self.interactive:
                self.stream.write(f"\r\x1b[2K[{format_percent(fraction):>5}] {stage}")
                self.stream.flush()
            elif stage != self._stage:
                self.stream.write(f"[{format_percent(fraction)}] {stage}\n")
            self._stage = stage

    def job_log(self, line: str) -> None:
        if self.verbose:
            with self._lock:
                self.stream.write(line + "\n")

    def finish(self) -> None:
        if self.interactive and self._stage is not None:
            self.stream.write("\n")
            self.stream.flush()


def _print_findings(diagnosis: Diagnosis, stream: TextIO, *, minimum: Severity) -> None:
    for finding in diagnosis.findings:
        if finding.severity < minimum:
            continue
        print(f"  [{_SEVERITY_TAGS[finding.severity]}] {finding.title}", file=stream)
        if finding.detail:
            for line in textwrap.wrap(finding.detail, width=76):
                print(f"      {line}", file=stream)


def report_to_json(report: PdfReport, diagnosis: Diagnosis) -> dict[str, Any]:
    """Informe de análisis en un formato estable para otros programas."""
    return {
        "file": str(report.path),
        "file_size": report.file_size,
        "pages": report.page_count,
        "analyzed_pages": report.analyzed_pages,
        "title": report.suggested_title,
        "author": report.suggested_author,
        "language": report.language,
        "estimated_words": report.estimated_words,
        "outline_entries": len(report.outline),
        "page_kinds": {kind.value: report.count(kind) for kind in PageKind},
        "garbled_ratio": round(report.garbled_ratio, 4),
        "kind": diagnosis.kind.value,
        "verdict": diagnosis.verdict.value,
        "headline": diagnosis.headline,
        "findings": [
            {
                "code": finding.code,
                "severity": finding.severity.name.lower(),
                "title": finding.title,
                "detail": finding.detail,
            }
            for finding in diagnosis.findings
        ],
        "recommendation": {
            "offer_ocr": diagnosis.recommendation.offer_ocr,
            "ocr_default": diagnosis.recommendation.ocr_default,
            "ocr_force": diagnosis.recommendation.ocr_force,
        },
        "warnings": list(report.warnings),
    }


# --------------------------------------------------------------------------- #
# Órdenes
# --------------------------------------------------------------------------- #


def _analyze(pdf: Path, environment: Environment) -> tuple[PdfReport, Diagnosis]:
    with tempfile.TemporaryDirectory(prefix="cli-", dir=ensure_dir(cache_dir())) as work:
        analyzer = PdfAnalyzer(environment.poppler, work_dir=Path(work))
        report = analyzer.analyze(pdf, thumbnail_size=None)
    diagnosis = diagnose(report, calibre=environment.calibre, ocr=environment.ocr)
    return report, diagnosis


def cmd_doctor(args: argparse.Namespace) -> int:
    environment = detect_environment(args.calibre)
    print(environment.describe())
    for requirement in environment.missing():
        print(f"\n! {requirement.message}\n  {requirement.hint}")
    return EXIT_OK if environment.can_convert else EXIT_ERROR


def cmd_analyze(args: argparse.Namespace) -> int:
    environment = detect_environment(args.calibre)
    report, diagnosis = _analyze(args.pdf, environment)
    if args.json:
        json.dump(report_to_json(report, diagnosis), sys.stdout, ensure_ascii=False, indent=2)
        print()
        return EXIT_OK
    print(report.path.name)
    print(f"  {report_summary(report)}")
    print(f"\n{diagnosis.headline}")
    _print_findings(diagnosis, sys.stdout, minimum=Severity.OK)
    return EXIT_OK


def _destination(args: argparse.Namespace, title: str, authors: list[str]) -> Path:
    pdf: Path = args.pdf
    output: Path | None = args.output
    if output is None:
        return pdf.with_suffix(".epub")
    if output.is_dir():
        return output / epub_filename(title, authors)
    return output.with_name(normalize_user_filename(output.name))


def cmd_convert(args: argparse.Namespace) -> int:
    pdf: Path = args.pdf
    if not pdf.is_file():
        raise PdfError(_("No se encuentra el archivo «{name}»").format(name=pdf))
    environment = detect_environment(args.calibre)
    if environment.calibre is None:
        raise ToolNotFoundError(
            _("Falta Calibre, el motor de conversión"),
            hint=environment.missing()[0].hint,
        )

    report: PdfReport | None = None
    diagnosis: Diagnosis | None = None
    if environment.can_analyze:
        try:
            report, diagnosis = _analyze(pdf, environment)
        except PdfError:
            raise
        except BookForgeError as exc:
            print(
                _("Aviso: no se pudo analizar el PDF ({error})").format(error=exc.message),
                file=sys.stderr,
            )
    if diagnosis is not None:
        print(f"{diagnosis.headline}", file=sys.stderr)
        _print_findings(diagnosis, sys.stderr, minimum=Severity.WARNING)
        if diagnosis.verdict is Verdict.POOR and not args.ocr:
            print(_("Se convierte igualmente; el resultado puede no ser legible."), file=sys.stderr)
    if args.ocr and not environment.can_ocr:
        raise OcrError(
            _("El OCR no está disponible"),
            hint=_("Necesita OCRmyPDF (AUR: paru -S ocrmypdf) y Calibre 9.20 o posterior."),
        )

    title = args.title or (report.suggested_title if report else title_from_filename(pdf))
    if args.author is not None:
        authors = parse_authors(args.author)
    else:
        suggested = report.suggested_author if report else None
        authors = [suggested] if suggested else []
    destination = _destination(args, title, authors)
    if destination.exists() and not args.force:
        print(
            _("Ya existe «{path}». Usa --force para reemplazarlo.").format(path=destination),
            file=sys.stderr,
        )
        return EXIT_USAGE

    request = ConversionRequest(
        source=pdf,
        destination=destination,
        metadata=BookMetadata(
            title=title,
            authors=authors,
            language=args.language or (report.language if report else None),
            cover_mode=CoverMode.CUSTOM if args.cover else CoverMode.FIRST_PAGE,
            cover_path=args.cover,
        ),
        options=ConversionOptions(
            engine=PdfEngine(args.engine),
            keep_images=not args.no_images,
            remove_headers_footers=not args.keep_headers,
            heuristics=args.heuristics,
            epub_version=args.epub_version,
            ocr=args.ocr,
            ocr_force=args.ocr and bool(diagnosis and diagnosis.recommendation.ocr_force),
        ),
        overwrite=args.force,
        document_kind=diagnosis.kind if diagnosis else None,
        page_count=report.page_count if report else None,
    )
    listener = ConsoleListener(verbose=args.verbose)
    result = run_job(ConversionJob(request, environment, listener))
    listener.finish()

    if result.state is JobState.SUCCEEDED and result.output is not None:
        print(
            _("EPUB guardado en {path} ({elapsed})").format(
                path=result.output, elapsed=format_duration(result.elapsed)
            )
        )
        return EXIT_OK
    if result.state is JobState.CANCELLED:
        print(_("Conversión cancelada"), file=sys.stderr)
        return EXIT_CANCELLED
    error = result.error or BookForgeError(_("La conversión falló"))
    _print_error(error)
    if error.details and not args.verbose:
        print(_("\nÚltimas líneas del registro:"), file=sys.stderr)
        for line in error.details.splitlines()[-15:]:
            print(f"  {line}", file=sys.stderr)
    return EXIT_ERROR


def run_job(job: ConversionJob) -> JobResult:
    """Ejecuta ``job`` en un hilo para poder cancelarlo con Ctrl+C."""
    results: list[JobResult] = []
    thread = threading.Thread(target=lambda: results.append(job.run()), daemon=True)
    thread.start()
    try:
        while thread.is_alive():
            thread.join(0.2)
    except KeyboardInterrupt:
        print(_("\nCancelando…"), file=sys.stderr)
        job.cancel()
        thread.join()
    return results[0]


def _print_error(error: BookForgeError) -> None:
    print(_("Error: {message}").format(message=error.message), file=sys.stderr)
    if error.hint:
        print(error.hint, file=sys.stderr)


# --------------------------------------------------------------------------- #
# Argumentos
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bookforge-cli",
        description=_("Convierte documentos PDF en libros EPUB con Calibre."),
    )
    parser.add_argument("--version", action="version", version=f"BookForge {__version__}")
    parser.add_argument("--debug", action="store_true", help=_("mensajes de depuración"))
    parser.add_argument("--calibre", metavar=_("RUTA"), help=_("ruta a ebook-convert"))
    commands = parser.add_subparsers(dest="command", required=True, metavar=_("ORDEN"))

    commands.add_parser("doctor", help=_("comprueba las herramientas instaladas"))

    analyze = commands.add_parser("analyze", help=_("diagnostica un PDF"))
    analyze.add_argument("pdf", type=Path, help=_("PDF que se va a analizar"))
    analyze.add_argument("--json", action="store_true", help=_("salida en JSON"))

    convert = commands.add_parser("convert", help=_("convierte un PDF en EPUB"))
    convert.add_argument("pdf", type=Path, help=_("PDF de origen"))
    convert.add_argument("-o", "--output", type=Path, help=_("archivo .epub o carpeta de destino"))
    convert.add_argument("--title", help=_("título del libro"))
    convert.add_argument("--author", help=_("autor o autores, separados por «&»"))
    convert.add_argument("--language", help=_("código de idioma, p. ej. es"))
    convert.add_argument("--cover", type=Path, help=_("imagen de portada"))
    convert.add_argument(
        "--engine",
        choices=[engine.value for engine in PdfEngine],
        default=PdfEngine.AUTO.value,
        help=_("motor de PDF de Calibre (por defecto: auto)"),
    )
    convert.add_argument("--no-images", action="store_true", help=_("no incluir imágenes"))
    convert.add_argument(
        "--keep-headers", action="store_true", help=_("conservar encabezados y pies de página")
    )
    convert.add_argument("--heuristics", action="store_true", help=_("corrección heurística"))
    convert.add_argument(
        "--epub-version",
        type=int,
        choices=[2, 3],
        default=3,
        help=_("versión de EPUB (por defecto: 3)"),
    )
    convert.add_argument("--ocr", action="store_true", help=_("reconocer texto con OCRmyPDF"))
    convert.add_argument("--force", action="store_true", help=_("reemplazar si ya existe"))
    convert.add_argument(
        "-v", "--verbose", action="store_true", help=_("mostrar el registro de Calibre")
    )
    return parser


COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "doctor": cmd_doctor,
    "analyze": cmd_analyze,
    "convert": cmd_convert,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        return COMMANDS[args.command](args)
    except BookForgeError as exc:
        _print_error(exc)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
