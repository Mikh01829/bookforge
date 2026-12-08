"""Preferencias persistentes del usuario.

Se guardan como JSON en ``~/.config/bookforge/settings.json``. Se eligió JSON
en lugar de GSettings para que la aplicación funcione igual instalada que
ejecutada desde el código fuente (GSettings exige compilar e instalar un
esquema). Los valores desconocidos o con un tipo incorrecto se ignoran.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from bookforge.core.naming import FilenamePattern
from bookforge.core.paths import config_dir

log = logging.getLogger(__name__)

_OPTIONAL_STRINGS = frozenset({"output_dir", "calibre_path"})


@dataclass
class Settings:
    """Preferencias de BookForge (los valores por defecto son los de un usuario nuevo)."""

    output_dir: str | None = None  # última carpeta de destino usada
    open_in_foliate: bool = True
    keep_images: bool = True
    remove_headers_footers: bool = True
    heuristics: bool = False
    epub_version: int = 3
    filename_pattern: str = FilenamePattern.TITLE.value
    calibre_path: str | None = None  # ruta manual a ebook-convert (opcional)
    window_width: int = 720
    window_height: int = 860
    window_maximized: bool = False


def _is_valid(name: str, value: Any, default: Any) -> bool:
    if name in _OPTIONAL_STRINGS:
        return value is None or isinstance(value, str)
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        if name == "epub_version":
            return value in (2, 3)
        if name.startswith("window_"):
            return 200 <= value <= 10000
        return True
    if name == "filename_pattern":
        return value in {pattern.value for pattern in FilenamePattern}
    return isinstance(value, type(default))


class SettingsStore:
    """Lee y guarda :class:`Settings` en disco."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config_dir() / "settings.json"

    def load(self) -> Settings:
        """Carga las preferencias (valores por defecto si el archivo falta o está dañado)."""
        settings = Settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return settings
        except (OSError, ValueError) as exc:
            log.warning("No se pudieron leer las preferencias (%s): %s", self.path, exc)
            return settings
        if not isinstance(raw, dict):
            return settings
        for field in fields(Settings):
            if field.name not in raw:
                continue
            value = raw[field.name]
            if _is_valid(field.name, value, getattr(settings, field.name)):
                setattr(settings, field.name, value)
            else:
                log.warning("Preferencia «%s» ignorada: valor no válido %r", field.name, value)
        return settings

    def save(self, settings: Settings) -> None:
        """Guarda las preferencias de forma atómica (archivo temporal + renombrado)."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(asdict(settings), indent=2, ensure_ascii=False, sort_keys=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".json")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(data + "\n")
                os.replace(tmp, self.path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
        except OSError as exc:
            log.warning("No se pudieron guardar las preferencias (%s): %s", self.path, exc)
