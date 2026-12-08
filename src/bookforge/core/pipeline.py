"""Conversión completa de un PDF a EPUB.

Pasos de :class:`ConversionJob`:

1. Comprobaciones previas: Calibre, archivos y permisos.
2. OCR opcional con OCRmyPDF (el resultado va a la carpeta de trabajo; el PDF
   original no se modifica).
3. Portada: la imagen elegida o la primera página del PDF.
4. Calibre (``ebook-convert``) escribe un archivo temporal oculto junto al
   destino.
5. El temporal se renombra al nombre final, una operación atómica: nunca queda
   un EPUB a medias con el nombre definitivo.
6. Limpieza de la carpeta de trabajo, también si falla o se cancela.

:meth:`ConversionJob.run` bloquea: la interfaz lo ejecuta en un hilo y recibe
los avances mediante un :class:`JobListener`, al que se llama desde ese hilo.
"""

from __future__ import annotations

import collections
import logging
import os
import shlex
import shutil
import threading
import time
import traceback
import uuid
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from bookforge.core.calibre import (
    INSTALL_HINT as CALIBRE_HINT,
)
from bookforge.core.calibre import (
    CalibreInstallation,
    InstallKind,
    build_command,
    calibre_environment,
    resolve_engine,
)
from bookforge.core.environment import Environment
from bookforge.core.errors import (
    BookForgeError,
    ConversionError,
    OcrError,
    ToolNotFoundError,
    explain_calibre_failure,
    explain_ocr_failure,
)
from bookforge.core.models import ConversionRequest, CoverMode, DocumentKind, PdfEngine
from bookforge.core.naming import temporary_output_path, unique_path
from bookforge.core.ocr import INSTALL_HINT as OCR_HINT
from bookforge.core.ocr import build_ocr_command, ocr_languages
from bookforge.core.paths import cache_dir
from bookforge.core.process import StreamingProcess
from bookforge.core.progress import (
    Segment,
    calibre_phase_label,
    calibre_segments,
    parse_calibre_line,
    strip_ansi,
)
from bookforge.i18n import _

log = logging.getLogger(__name__)

LOG_LIMIT = 5000  # líneas del registro que se conservan
COVER_SIZE = 1600  # lado mayor de la portada generada, en píxeles
OCR_EXIT_INVALID_OUTPUT = 4  # OCRmyPDF: PDF generado, pero con avisos de validación
JOB_PREFIX = "job-"
# Rutas que un Calibre en Flatpak no ve aunque tenga acceso a todo el sistema.
_SANDBOX_PRIVATE = (Path("/tmp"), Path("/var/tmp"), Path("/run/user"))
_HEAVY_KINDS = frozenset(
    {DocumentKind.SCANNED, DocumentKind.MIXED, DocumentKind.IMAGE_HEAVY, DocumentKind.OCR_SCANNED}
)


class JobState(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class JobResult:
    """Resultado de :meth:`ConversionJob.run`."""

    state: JobState
    output: Path | None = None  # ruta final del EPUB si se completó
    error: BookForgeError | None = None
    log: tuple[str, ...] = ()
    elapsed: float = 0.0  # segundos
    engine: PdfEngine | None = None  # motor de Calibre usado


class JobListener(Protocol):
    """Recibe los avances de un trabajo. Se llama desde el hilo del trabajo."""

    def job_progress(self, fraction: float, stage: str) -> None: ...

    def job_log(self, line: str) -> None: ...


class NullListener:
    """Listener que lo ignora todo."""

    def job_progress(self, fraction: float, stage: str) -> None:
        pass

    def job_log(self, line: str) -> None:
        pass


@dataclass(frozen=True)
class RelayBatch:
    """Eventos acumulados desde la última llamada a :meth:`JobRelay.drain`."""

    fraction: float | None  # None: sin avances nuevos
    stage: str | None
    lines: list[str]


class JobRelay:
    """:class:`JobListener` que guarda los eventos para recogerlos desde otro hilo.

    La interfaz llama a :meth:`drain` periódicamente desde su hilo principal,
    de modo que el hilo del trabajo nunca toca los widgets.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fraction: float | None = None
        self._stage: str | None = None
        self._lines: list[str] = []

    def job_progress(self, fraction: float, stage: str) -> None:
        with self._lock:
            self._fraction = fraction if self._fraction is None else max(self._fraction, fraction)
            self._stage = stage

    def job_log(self, line: str) -> None:
        with self._lock:
            self._lines.append(line)

    def drain(self) -> RelayBatch:
        with self._lock:
            batch = RelayBatch(self._fraction, self._stage, self._lines)
            self._fraction = None
            self._stage = None
            self._lines = []
        return batch


class _Cancelled(Exception):
    """Interrumpe el trabajo cuando el usuario cancela."""


def estimate_seconds(
    request: ConversionRequest, engine: PdfEngine | None, *, cpu_count: int | None = None
) -> tuple[float, float]:
    """Duración aproximada (OCR, Calibre) en segundos, solo para animar la barra.

    El progreso real lo marcan Calibre (hitos del 34 % y 67 %) y el final de
    cada paso; esta estimación solo decide la velocidad entre hitos.
    """
    pages = request.page_count or 100
    heavy = engine is PdfEngine.IMAGES or request.document_kind in _HEAVY_KINDS
    calibre_seconds = 4.0 + pages * (0.25 if heavy else 0.1)
    ocr_seconds = 0.0
    if request.options.ocr:
        workers = max(1, (cpu_count or os.cpu_count() or 2) // 2)
        ocr_seconds = 5.0 + pages * 3.0 / workers
    return ocr_seconds, calibre_seconds


class ConversionJob:
    """Una conversión PDF → EPUB. Se ejecuta una sola vez."""

    def __init__(
        self,
        request: ConversionRequest,
        environment: Environment,
        listener: JobListener | None = None,
        *,
        work_root: Path | None = None,
    ) -> None:
        self.request = request
        self.environment = environment
        self.listener: JobListener = listener or NullListener()
        self.work_root = work_root or cache_dir() / "jobs"
        calibre = environment.calibre
        self.engine = (
            resolve_engine(
                request.options.engine,
                calibre,
                kind=request.document_kind,
                ocr=request.options.ocr,
            )
            if calibre is not None
            else None
        )
        ocr_seconds, calibre_seconds = estimate_seconds(request, self.engine)
        if request.options.ocr:
            split = min(max(ocr_seconds / (ocr_seconds + calibre_seconds), 0.2), 0.85)
            self.segments: list[Segment] = [
                Segment(0.0, split, ocr_seconds),
                *calibre_segments(split, 1.0, calibre_seconds),
            ]
        else:
            split = 0.0
            self.segments = calibre_segments(0.0, 1.0, calibre_seconds)
        self._calibre_start = split
        self._log: collections.deque[str] = collections.deque(maxlen=LOG_LIMIT)
        self._lock = threading.Lock()
        self._cancelled = threading.Event()
        self._process: StreamingProcess | None = None

    # ------------------------------------------------------------------ API

    def cancel(self) -> None:
        """Detiene el trabajo lo antes posible. Se puede llamar desde cualquier hilo."""
        with self._lock:
            self._cancelled.set()
            process = self._process
        if process is not None:
            process.terminate()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def run(self) -> JobResult:
        """Ejecuta la conversión completa. Nunca lanza excepciones."""
        started = time.monotonic()
        job_dir: Path | None = None
        temp_output: Path | None = None
        output: Path | None = None
        error: BookForgeError | None = None
        state = JobState.FAILED
        try:
            calibre = self._check_requirements()
            job_dir = self._make_job_dir()
            temp_output = temporary_output_path(self.request.destination)
            output = self._convert(calibre, job_dir, temp_output)
            state = JobState.SUCCEEDED
        except _Cancelled:
            state = JobState.CANCELLED
            self._note(_("Conversión cancelada"))
        except BookForgeError as exc:
            error = exc
            self._note(_("Error: {message}").format(message=exc.message))
        except OSError as exc:
            error = ConversionError(
                _("No se pudo leer o escribir un archivo: {error}").format(
                    error=exc.strerror or exc
                ),
                hint=_("Comprueba el espacio libre y los permisos de la carpeta de destino."),
                details=str(exc),
            )
            self._note(str(exc))
        except Exception as exc:  # un fallo imprevisto no debe dejar la interfaz esperando
            log.exception("Error inesperado durante la conversión")
            error = ConversionError(
                _("Error inesperado: {error}").format(error=exc),
                hint=_("Es un fallo de BookForge. Revisa el registro técnico."),
                details=traceback.format_exc(),
            )
        finally:
            if state is not JobState.SUCCEEDED and temp_output is not None:
                _remove(temp_output)
            if job_dir is not None:
                shutil.rmtree(job_dir, ignore_errors=True)
        return JobResult(
            state=state,
            output=output,
            error=error,
            log=tuple(self._log),
            elapsed=time.monotonic() - started,
            engine=self.engine,
        )

    # -------------------------------------------------------------- Pasos

    def _check_requirements(self) -> CalibreInstallation:
        request = self.request
        calibre = self.environment.calibre
        if calibre is None:
            raise ToolNotFoundError(_("Falta Calibre, el motor de conversión"), hint=CALIBRE_HINT)
        if not request.source.is_file():
            raise ConversionError(
                _("No se encuentra el PDF «{name}»").format(name=request.source.name),
                hint=_("Puede que se haya movido o borrado."),
            )
        destination = request.destination
        folder = destination.parent
        if not folder.is_dir():
            raise ConversionError(
                _("La carpeta de destino no existe"),
                hint=_("Elige otra carpeta."),
                details=str(folder),
            )
        if not os.access(folder, os.W_OK | os.X_OK):
            raise ConversionError(
                _("No tienes permiso para guardar en «{folder}»").format(
                    folder=folder.name or folder
                ),
                hint=_("Elige otra carpeta de destino."),
                details=str(folder),
            )
        if destination.is_dir():
            raise ConversionError(
                _("Ya existe una carpeta llamada «{name}»").format(name=destination.name),
                hint=_("Elige otro nombre para el archivo."),
            )
        if destination.exists() and not request.overwrite:
            raise ConversionError(
                _("Ya existe un archivo llamado «{name}»").format(name=destination.name),
                hint=_("Elige otro nombre o permite reemplazarlo."),
            )
        metadata = request.metadata
        if metadata.cover_mode is CoverMode.CUSTOM and (
            metadata.cover_path is None or not metadata.cover_path.is_file()
        ):
            raise ConversionError(
                _("No se encuentra la imagen de portada"),
                hint=_("Elige otra imagen o usa la primera página del PDF."),
            )
        if request.options.ocr and self.environment.ocr is None:
            raise OcrError(_("OCRmyPDF no está instalado"), hint=OCR_HINT)
        return calibre

    def _make_job_dir(self) -> Path:
        self.work_root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        job_dir = self.work_root / f"{JOB_PREFIX}{stamp}-{uuid.uuid4().hex[:8]}"
        job_dir.mkdir()
        return job_dir

    def _convert(self, calibre: CalibreInstallation, job_dir: Path, temp_output: Path) -> Path:
        request = self.request
        self._note(
            _("Convirtiendo «{name}» con {calibre}").format(
                name=request.source.name, calibre=calibre.description
            )
        )
        source = request.source.absolute()
        sandboxed = calibre.kind is InstallKind.FLATPAK
        if request.options.ocr:
            source = self._run_ocr(source, job_dir)
        elif sandboxed and _is_private_to_sandbox(source):
            source = Path(shutil.copyfile(source, job_dir / "source.pdf"))
        self._check_cancelled()

        cover = self._prepare_cover(job_dir)
        self._check_cancelled()

        # Un Calibre en Flatpak escribe en la carpeta de trabajo, que siempre puede ver.
        calibre_output = job_dir / "book.epub" if sandboxed else temp_output
        _remove(temp_output)  # restos de un intento anterior interrumpido
        calibre_temp = job_dir / "calibre-tmp"
        calibre_temp.mkdir()
        args = build_command(
            calibre,
            source=source,
            output=calibre_output,
            metadata=request.metadata,
            options=request.options,
            engine=self.engine,
            cover=cover,
        )
        self._progress(self._calibre_start, _("Iniciando Calibre…"))
        returncode, tail = self._stream(
            args,
            env=calibre_environment(calibre, calibre_temp),
            cwd=job_dir,
            missing_hint=CALIBRE_HINT,
            on_line=self._on_calibre_line,
        )
        self._check_cancelled()
        if returncode != 0:
            raise explain_calibre_failure(tail, returncode)
        if not calibre_output.is_file() or calibre_output.stat().st_size == 0:
            raise ConversionError(
                _("Calibre terminó sin generar el EPUB"),
                hint=_("Revisa el registro técnico."),
                details="\n".join(tail[-120:]),
            )
        if not zipfile.is_zipfile(calibre_output):
            raise ConversionError(
                _("El archivo generado no es un EPUB válido"),
                hint=_("Revisa el registro técnico."),
                details="\n".join(tail[-120:]),
            )

        self._progress(1.0, _("Guardando el EPUB…"))
        if calibre_output != temp_output:
            shutil.copyfile(calibre_output, temp_output)
        final = request.destination
        if final.exists() and not request.overwrite:
            final = unique_path(final)  # alguien creó ese archivo mientras tanto
        os.replace(temp_output, final)
        self._note(_("EPUB guardado en {path}").format(path=final))
        return final

    def _run_ocr(self, source: Path, job_dir: Path) -> Path:
        tools = self.environment.ocr
        assert tools is not None  # comprobado en _check_requirements
        output = job_dir / "ocr.pdf"
        languages = ocr_languages(self.request.metadata.language, tools.languages)
        args = build_ocr_command(
            tools,
            source=source,
            output=output,
            languages=languages,
            force=self.request.options.ocr_force,
        )
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env["TMPDIR"] = str(job_dir)  # no llenar /tmp (tmpfs en CachyOS)
        self._progress(0.0, _("Reconociendo el texto (OCR)…"))
        returncode, tail = self._stream(args, env=env, cwd=job_dir, missing_hint=OCR_HINT)
        self._check_cancelled()
        if returncode == OCR_EXIT_INVALID_OUTPUT and output.is_file():
            self._note(_("OCRmyPDF generó el PDF con avisos de validación; se continúa."))
        elif returncode != 0 or not output.is_file():
            raise explain_ocr_failure(tail, returncode)
        self._progress(self._calibre_start, _("Texto reconocido"))
        return output

    def _prepare_cover(self, job_dir: Path) -> Path | None:
        """Imagen de portada para ``--cover`` (``None``: la decide Calibre)."""
        metadata = self.request.metadata
        if metadata.cover_mode is CoverMode.CUSTOM and metadata.cover_path is not None:
            # Copia con nombre neutro: evita rutas que Calibre (o un Flatpak) no vea.
            suffix = metadata.cover_path.suffix.lower() or ".jpg"
            return Path(shutil.copyfile(metadata.cover_path, job_dir / f"cover{suffix}"))
        if self.engine is PdfEngine.IMAGES:
            return None  # cada página ya es una imagen; Calibre usa la primera
        poppler = self.environment.poppler
        if not poppler.has("pdftoppm"):
            self._note(_("Falta pdftoppm: Calibre elegirá la portada."))
            return None
        self._progress(self._calibre_start, _("Preparando la portada…"))
        try:
            return poppler.render_page(
                self.request.source.absolute(),
                page=1,
                output=job_dir / "cover.jpg",
                longest_side=COVER_SIZE,
            )
        except BookForgeError as exc:
            self._note(
                _("No se pudo generar la portada ({error}); Calibre usará la suya.").format(
                    error=exc.message
                )
            )
            return None

    # ------------------------------------------------------------ Apoyo

    def _stream(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str],
        cwd: Path,
        missing_hint: str,
        on_line: Callable[[str], None] | None = None,
    ) -> tuple[int, list[str]]:
        """Ejecuta un proceso cancelable; devuelve su código y sus últimas líneas."""
        tail: collections.deque[str] = collections.deque(maxlen=400)
        process = StreamingProcess(args, env=env, cwd=cwd, missing_hint=missing_hint)
        with self._lock:
            if self._cancelled.is_set():
                raise _Cancelled
            self._process = process
        self._append("$ " + shlex.join(args))

        def handle(raw: str) -> None:
            line = strip_ansi(raw)
            tail.append(line)
            self._append(line)
            if on_line is not None:
                on_line(line)

        try:
            returncode = process.run(handle)
        finally:
            with self._lock:
                self._process = None
        return returncode, list(tail)

    def _on_calibre_line(self, line: str) -> None:
        progress = parse_calibre_line(line)
        if progress is None:
            return
        start = self._calibre_start
        fraction = start + (1.0 - start) * progress.fraction
        self._progress(min(fraction, 0.999), calibre_phase_label(progress.fraction))

    def _check_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise _Cancelled

    def _progress(self, fraction: float, stage: str) -> None:
        self.listener.job_progress(min(max(fraction, 0.0), 1.0), stage)

    def _append(self, line: str) -> None:
        self._log.append(line)
        self.listener.job_log(line)

    def _note(self, text: str) -> None:
        """Añade al registro un mensaje de BookForge (no de un programa externo)."""
        self._append(f"[BookForge] {text}")


def _is_private_to_sandbox(path: Path) -> bool:
    resolved = path.resolve()
    return any(resolved.is_relative_to(private) for private in _SANDBOX_PRIVATE)


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        log.warning("No se pudo borrar %s: %s", path, exc)


def remove_stale_work_dirs(root: Path, *, max_age_seconds: float = 24 * 3600) -> int:
    """Borra carpetas de trabajo antiguas (de una sesión que terminó mal).

    Devuelve cuántas se borraron.
    """
    if not root.is_dir():
        return 0
    limit = time.time() - max_age_seconds
    removed = 0
    for entry in root.iterdir():
        try:
            if entry.is_dir() and entry.stat().st_mtime < limit:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed
