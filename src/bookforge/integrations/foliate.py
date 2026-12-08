"""Abrir libros con Foliate.

Se busca la aplicación por su archivo ``.desktop``. Así funciona igual con el
paquete de Arch (``foliate``) que con el Flatpak de Flathub: ambos instalan
``com.github.johnfactotum.Foliate.desktop`` y GIO sabe lanzarlos.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import gi
from gi.repository import Gio

from bookforge.i18n import _

log = logging.getLogger(__name__)

FOLIATE_DESKTOP_ID = "com.github.johnfactotum.Foliate.desktop"
INSTALL_HINT = _("Instala Foliate: sudo pacman -S foliate")
EPUB_MIME_TYPE = "application/epub+zip"


def _desktop_app_info_class() -> Any:
    """``GioUnix.DesktopAppInfo`` (GLib ≥ 2.86) o ``Gio.DesktopAppInfo`` (anteriores)."""
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository import GioUnix

        return GioUnix.DesktopAppInfo
    except (ImportError, ValueError):
        return Gio.DesktopAppInfo


def find_foliate() -> Gio.AppInfo | None:
    """Información de lanzamiento de Foliate, o ``None`` si no está instalado."""
    try:
        app_info: Gio.AppInfo | None = _desktop_app_info_class().new(FOLIATE_DESKTOP_ID)
    except (TypeError, AttributeError) as exc:
        log.debug("No se pudo consultar %s: %s", FOLIATE_DESKTOP_ID, exc)
        app_info = None
    if app_info is not None:
        return app_info
    # Por si el identificador cambia: cualquier lector de EPUB llamado Foliate.
    for candidate in Gio.AppInfo.get_all_for_type(EPUB_MIME_TYPE):
        if "foliate" in (candidate.get_id() or "").lower():
            return candidate
    return None


def open_with(app_info: Gio.AppInfo, path: Path, context: Gio.AppLaunchContext | None) -> None:
    """Abre ``path`` con ``app_info``. Lanza ``GLib.Error`` si falla."""
    app_info.launch([Gio.File.new_for_path(str(path))], context)
