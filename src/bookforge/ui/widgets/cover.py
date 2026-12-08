"""Portada del libro a tamaño fijo.

``Gtk.Picture`` muestra las imágenes a su tamaño natural. Para enseñar la
portada siempre a la misma altura (y nítida en pantallas HiDPI) se envuelve la
imagen en un ``Gdk.Paintable`` con un tamaño intrínseco fijo que la dibuja
escalada con filtrado trilineal.
"""

from __future__ import annotations

import logging
from pathlib import Path

from gi.repository import Gdk, GLib, GObject, Graphene, Gsk, Gtk

from bookforge.i18n import _

log = logging.getLogger(__name__)

COVER_HEIGHT = 200
_DEFAULT_RATIO = 1 / 1.414  # proporción de una página A4 vertical
_MIN_RATIO, _MAX_RATIO = 0.5, 1.6


def cover_size(width: int, height: int, *, target_height: int = COVER_HEIGHT) -> tuple[int, int]:
    """Tamaño en pantalla de una portada de ``width`` × ``height`` píxeles."""
    ratio = width / height if width > 0 and height > 0 else _DEFAULT_RATIO
    ratio = min(max(ratio, _MIN_RATIO), _MAX_RATIO)
    return round(target_height * ratio), target_height


class CoverPaintable(GObject.Object, Gdk.Paintable):
    """Dibuja una textura (o nada) con un tamaño intrínseco fijo."""

    def __init__(self, texture: Gdk.Texture | None, width: int, height: int) -> None:
        super().__init__()
        self._texture = texture
        self._width = width
        self._height = height

    def do_get_intrinsic_width(self) -> int:
        return self._width

    def do_get_intrinsic_height(self) -> int:
        return self._height

    def do_get_intrinsic_aspect_ratio(self) -> float:
        return self._width / self._height

    def do_get_flags(self) -> Gdk.PaintableFlags:
        return Gdk.PaintableFlags.SIZE | Gdk.PaintableFlags.CONTENTS

    def do_snapshot(self, snapshot: Gdk.Snapshot, width: float, height: float) -> None:
        if self._texture is None:
            return  # el fondo lo pone el CSS (.book-cover)
        bounds = Graphene.Rect().init(0, 0, width, height)
        if isinstance(snapshot, Gtk.Snapshot):
            snapshot.append_scaled_texture(self._texture, Gsk.ScalingFilter.TRILINEAR, bounds)
        else:
            self._texture.snapshot(snapshot, width, height)


class BookCover:
    """Imagen de portada con esquinas redondeadas y sombra."""

    def __init__(self, height: int = COVER_HEIGHT) -> None:
        self.height = height
        self.widget = Gtk.Picture(
            content_fit=Gtk.ContentFit.FILL,
            can_shrink=False,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            overflow=Gtk.Overflow.HIDDEN,
        )
        self.widget.add_css_class("book-cover")
        self.widget.set_alternative_text(_("Portada del libro"))
        self.set_image(None)

    def set_image(self, path: Path | None) -> bool:
        """Muestra la imagen de ``path``. Devuelve ``False`` si no se pudo cargar."""
        texture: Gdk.Texture | None = None
        if path is not None:
            try:
                texture = Gdk.Texture.new_from_filename(str(path))
            except GLib.Error as exc:
                log.warning("No se pudo cargar la portada %s: %s", path, exc.message)
        if texture is not None:
            width, height = cover_size(
                texture.get_width(), texture.get_height(), target_height=self.height
            )
        else:
            width, height = cover_size(0, 0, target_height=self.height)
        self.widget.set_paintable(CoverPaintable(texture, width, height))
        return texture is not None
