"""Integración con Calibre a través de ``ebook-convert``.

Responsabilidades:

1. **Localizar** Calibre: ruta configurada, ``PATH``, binario oficial en
   ``/opt/calibre`` o Flatpak ``com.calibre_ebook.calibre``.
2. **Sondear** la instalación: versión (``--version``) y opciones disponibles
   para PDF → EPUB (``entrada.pdf salida.epub --help``). BookForge solo pasa
   opciones que la versión instalada anuncia.
3. **Construir** la línea de órdenes de una conversión.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from bookforge.core.errors import BookForgeError
from bookforge.core.models import BookMetadata, ConversionOptions, DocumentKind, PdfEngine
from bookforge.core.process import run_tool
from bookforge.i18n import _

log = logging.getLogger(__name__)

FLATPAK_APP_ID = "com.calibre_ebook.calibre"
OFFICIAL_BINARY = Path("/opt/calibre/ebook-convert")
INSTALL_HINT = _("Instala Calibre: sudo pacman -S calibre")

# Funciones que no aparecen en la ayuda y dependen de la versión
# (verificado en el Changelog de Calibre).
OCR_LAYER_VERSION = (9, 20, 0)  # extrae el texto OCR invisible de los escaneados
IMAGES_ENGINE_VERSION = (9, 20, 0)  # --pdf-engine images

_VERSION_RE = re.compile(r"calibre\s+(\d+(?:\.\d+)+)", re.IGNORECASE)
_OPTION_RE = re.compile(r"^\s*(?:-[A-Za-z0-9],\s*)?(--[a-z0-9][a-z0-9-]*)", re.MULTILINE)


class InstallKind(StrEnum):
    """Forma en que está instalado Calibre."""

    SYSTEM = "system"  # paquete de la distribución (/usr/bin/ebook-convert)
    OFFICIAL = "official"  # binario oficial en /opt/calibre
    FLATPAK = "flatpak"
    CUSTOM = "custom"  # ruta indicada por el usuario


@dataclass(frozen=True)
class CalibreInstallation:
    """Una instalación de Calibre y lo que sabemos de ella."""

    command: tuple[str, ...]  # prefijo para ejecutar ebook-convert
    kind: InstallKind
    version: tuple[int, ...] | None = None
    options: frozenset[str] = frozenset()  # opciones largas de PDF → EPUB, p. ej. "--pdf-engine"

    @property
    def version_text(self) -> str:
        return ".".join(map(str, self.version)) if self.version else _("versión desconocida")

    @property
    def description(self) -> str:
        kinds = {
            InstallKind.SYSTEM: _("paquete del sistema"),
            InstallKind.OFFICIAL: _("binario oficial"),
            InstallKind.FLATPAK: _("Flatpak"),
            InstallKind.CUSTOM: _("ruta personalizada"),
        }
        return f"Calibre {self.version_text} ({kinds[self.kind]})"

    def at_least(self, *version: int) -> bool:
        return self.version is not None and self.version >= version

    def supports(self, option: str) -> bool:
        """¿Anuncia la ayuda de esta versión la opción ``option``?"""
        return option in self.options

    @property
    def has_engine_option(self) -> bool:
        return self.supports("--pdf-engine")

    @property
    def has_images_engine(self) -> bool:
        return self.has_engine_option and self.at_least(*IMAGES_ENGINE_VERSION)

    @property
    def reads_ocr_layer(self) -> bool:
        return self.at_least(*OCR_LAYER_VERSION)


def parse_version(text: str) -> tuple[int, ...] | None:
    """Extrae la versión de ``ebook-convert (calibre 9.19.0)``."""
    match = _VERSION_RE.search(text)
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def parse_help_options(text: str) -> frozenset[str]:
    """Opciones largas (``--algo``) que aparecen en la ayuda de ``ebook-convert``."""
    return frozenset(_OPTION_RE.findall(text))


def locate_calibre(custom_path: str | None = None) -> CalibreInstallation | None:
    """Busca ``ebook-convert``. Devuelve ``None`` si Calibre no está instalado."""
    if custom_path:
        candidate = Path(custom_path).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return CalibreInstallation((str(candidate),), InstallKind.CUSTOM)
        log.warning("La ruta de Calibre configurada no es válida: %s", candidate)

    found = shutil.which("ebook-convert")
    if found:
        real = Path(found).resolve()
        kind = InstallKind.OFFICIAL if real.is_relative_to("/opt/calibre") else InstallKind.SYSTEM
        return CalibreInstallation((found,), kind)

    if OFFICIAL_BINARY.is_file() and os.access(OFFICIAL_BINARY, os.X_OK):
        return CalibreInstallation((str(OFFICIAL_BINARY),), InstallKind.OFFICIAL)

    flatpak = shutil.which("flatpak")
    if flatpak and _flatpak_has_app(flatpak, FLATPAK_APP_ID):
        command = (flatpak, "run", "--command=ebook-convert", FLATPAK_APP_ID)
        return CalibreInstallation(command, InstallKind.FLATPAK)
    return None


def _flatpak_has_app(flatpak: str, app_id: str) -> bool:
    try:
        return run_tool([flatpak, "info", app_id], timeout=15).ok
    except BookForgeError:
        return False


def probe_calibre(
    installation: CalibreInstallation, *, timeout: float = 90.0
) -> CalibreInstallation:
    """Completa la versión y las opciones disponibles de ``installation``.

    Nunca falla: si algo no se puede averiguar, se deja vacío y BookForge
    usará solo las opciones básicas, que existen en todas las versiones.
    """
    version = None
    try:
        result = run_tool([*installation.command, "--version"], timeout=timeout)
        version = parse_version(result.stdout + "\n" + result.stderr)
    except BookForgeError as exc:
        log.warning("No se pudo obtener la versión de Calibre: %s", exc.message)

    options: frozenset[str] = frozenset()
    with tempfile.TemporaryDirectory(prefix="bookforge-probe-") as tmp:
        # Con --help, ebook-convert no lee la entrada; el archivo solo da el formato.
        probe_pdf = Path(tmp, "probe.pdf")
        probe_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        args = [*installation.command, str(probe_pdf), str(Path(tmp, "probe.epub")), "--help"]
        try:
            result = run_tool(args, timeout=timeout)
            options = parse_help_options(result.stdout)
        except BookForgeError as exc:
            log.warning("No se pudieron leer las opciones de Calibre: %s", exc.message)

    log.info("Calibre %s: %d opciones de PDF → EPUB", version, len(options))
    return dataclasses.replace(installation, version=version, options=options)


def resolve_engine(
    requested: PdfEngine,
    calibre: CalibreInstallation,
    *,
    kind: DocumentKind | None,
    ocr: bool,
) -> PdfEngine | None:
    """Motor que se pasará a ``--pdf-engine`` (``None``: no pasar la opción).

    Con «automático» se usa el motor ``calibre`` (el recomendado por Calibre),
    salvo en escaneados sin texto, donde el motor ``images`` produce un EPUB de
    páginas en vez de un documento roto, siempre que no se vaya a aplicar OCR.
    """
    if not calibre.has_engine_option:
        return None
    if requested is PdfEngine.IMAGES and not calibre.has_images_engine:
        return PdfEngine.CALIBRE
    if requested is not PdfEngine.AUTO:
        return requested
    if kind is DocumentKind.SCANNED and not ocr and calibre.has_images_engine:
        return PdfEngine.IMAGES
    return PdfEngine.CALIBRE


def _clean_value(value: str) -> str:
    """Los valores van en una sola línea (Calibre los usa como metadatos)."""
    return " ".join(value.split())


def build_command(
    calibre: CalibreInstallation,
    *,
    source: Path,
    output: Path,
    metadata: BookMetadata,
    options: ConversionOptions,
    engine: PdfEngine | None,
    cover: Path | None,
) -> list[str]:
    """Construye la orden ``ebook-convert`` completa.

    Los valores se pasan como ``--opcion=valor`` para que un título que empiece
    por «-» no se confunda con una opción. Las rutas son absolutas por el
    mismo motivo.
    """
    args = [*calibre.command, str(source.absolute()), str(output.absolute())]

    def option(name: str, value: str) -> None:
        args.append(f"{name}={value}")

    title = _clean_value(metadata.title)
    if title:
        option("--title", title)
    authors = [_clean_value(author) for author in metadata.authors if author.strip()]
    if authors:
        option("--authors", " & ".join(authors))  # Calibre separa autores con «&»
    if metadata.language:
        option("--language", metadata.language)
    if cover is not None:
        option("--cover", str(cover.absolute()))
        args.append("--preserve-cover-aspect-ratio")

    if engine is not None:
        option("--pdf-engine", engine.value)
    if not options.keep_images and engine is not PdfEngine.IMAGES:
        args.append("--no-images")
    if engine is PdfEngine.CALIBRE and not options.remove_headers_footers:
        # El motor calibre los detecta y quita por defecto (-1); 0 los conserva.
        for name in ("--pdf-header-skip", "--pdf-footer-skip"):
            if calibre.supports(name):
                option(name, "0")
    if options.heuristics and engine is not PdfEngine.IMAGES:
        args.append("--enable-heuristics")
    if calibre.supports("--epub-version"):
        option("--epub-version", str(options.epub_version))
    return args


def calibre_environment(calibre: CalibreInstallation, temp_dir: Path | None) -> dict[str, str]:
    """Variables de entorno para ejecutar ``ebook-convert``.

    ``CALIBRE_TEMP_DIR`` dirige los temporales de Calibre a una carpeta del
    trabajo que BookForge borra al terminar (también si se cancela). Con
    Flatpak no se usa: Calibre tiene su propio ``/tmp`` dentro del sandbox.
    """
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    if temp_dir is not None and calibre.kind is not InstallKind.FLATPAK:
        env["CALIBRE_TEMP_DIR"] = str(temp_dir)
    return env
