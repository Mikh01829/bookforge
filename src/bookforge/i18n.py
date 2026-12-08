"""Traducciones mediante gettext.

Las cadenas de la interfaz están escritas en español y envueltas en ``_()``.
Así se pueden traducir más adelante (dominio ``bookforge``) sin tocar el
código. Si no hay catálogos instalados, ``_()`` devuelve el texto original.
"""

from __future__ import annotations

import gettext

DOMAIN = "bookforge"

_translation = gettext.translation(DOMAIN, fallback=True)


def _(message: str) -> str:
    """Traduce ``message`` al idioma del usuario (o lo devuelve sin cambios)."""
    return _translation.gettext(message)


def ngettext(singular: str, plural: str, count: int) -> str:
    """Elige la forma singular o plural traducida según ``count``."""
    return _translation.ngettext(singular, plural, count)
