"""Carpetas de usuario según la especificación XDG."""

from __future__ import annotations

import os
from pathlib import Path

_APP_DIR = "bookforge"


def config_dir() -> Path:
    """Carpeta de configuración: ``$XDG_CONFIG_HOME/bookforge`` (``~/.config/bookforge``)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / _APP_DIR


def cache_dir() -> Path:
    """Carpeta de caché: ``$XDG_CACHE_HOME/bookforge`` (``~/.cache/bookforge``).

    Los temporales de conversión van aquí y no en ``/tmp``: en CachyOS ``/tmp``
    es un tmpfs en memoria y un PDF grande con muchas imágenes podría llenarlo.
    Además, un Calibre instalado como Flatpak ve la carpeta personal pero no el
    ``/tmp`` del sistema.
    """
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / _APP_DIR


def ensure_dir(path: Path) -> Path:
    """Crea ``path`` (y sus padres) si no existe y lo devuelve."""
    path.mkdir(parents=True, exist_ok=True)
    return path
