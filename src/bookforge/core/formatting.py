"""Formato de cifras, duraciones y rutas para mostrarlas al usuario."""

from __future__ import annotations

from pathlib import Path

from bookforge.i18n import _

_NARROW_NBSP = " "


def format_count(value: int) -> str:
    """Número con separador de miles según la RAE: espacio fino desde 10 000.

    >>> format_count(9999), format_count(85000)
    ('9999', '85 000')
    """
    if abs(value) < 10_000:
        return str(value)
    return f"{value:,}".replace(",", _NARROW_NBSP)


def format_size(size: int) -> str:
    """Tamaño de archivo legible (unidades decimales, como GNOME Archivos)."""
    if size < 1000:
        return _("{n} bytes").format(n=size)
    value = float(size)
    for unit in ("kB", "MB", "GB", "TB"):
        value /= 1000
        if value < 1000 or unit == "TB":
            text = f"{value:.1f}".replace(".", ",") if value < 100 else f"{value:.0f}"
            return f"{text}{_NARROW_NBSP}{unit}"
    raise AssertionError("inalcanzable")


def format_duration(seconds: float) -> str:
    """Duración como «42 s», «3:05» o «1:02:03»."""
    total = max(0, int(seconds))
    if total < 60:
        return _("{n} s").format(n=total)
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}:{secs:02d}"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def format_percent(fraction: float) -> str:
    """Porcentaje con espacio fino delante del signo, como recomienda la RAE."""
    return f"{round(min(max(fraction, 0.0), 1.0) * 100)}{_NARROW_NBSP}%"


def display_path(path: Path, home: Path | None = None) -> str:
    """Ruta con «~» en lugar de la carpeta personal."""
    home = home or Path.home()
    if path == home:
        return "~"
    try:
        return f"~/{path.relative_to(home)}"
    except ValueError:
        return str(path)
