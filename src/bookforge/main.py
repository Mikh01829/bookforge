"""Punto de entrada de la aplicación gráfica (orden ``bookforge``)."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from bookforge import __version__
from bookforge.i18n import _

MIN_GTK = (4, 10)
MIN_ADWAITA = (1, 6)
INSTALL_HINT = "sudo pacman -S python-gobject gtk4 libadwaita"


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog="bookforge",
        description=_("Convierte documentos PDF en libros EPUB."),
    )
    parser.add_argument("--version", action="version", version=f"BookForge {__version__}")
    parser.add_argument(
        "--debug", action="store_true", help=_("muestra mensajes de depuración en la terminal")
    )
    # El resto (archivos PDF y opciones de GTK) lo procesa Gio.Application.
    return parser.parse_known_args(argv[1:])


def _configure_logging(debug: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _check_libraries() -> str | None:
    """Comprueba PyGObject, GTK 4 y libadwaita. Devuelve un mensaje si falta algo."""
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk
    except (ImportError, ValueError) as exc:
        return _("Faltan PyGObject, GTK 4 o libadwaita ({error}). Instálalos con: {hint}").format(
            error=exc, hint=INSTALL_HINT
        )
    gtk = (Gtk.get_major_version(), Gtk.get_minor_version())
    adwaita = (Adw.get_major_version(), Adw.get_minor_version())
    if gtk < MIN_GTK or adwaita < MIN_ADWAITA:
        return _(
            "BookForge necesita GTK {gtk_min} y libadwaita {adw_min} o posteriores "
            "(tienes GTK {gtk} y libadwaita {adw}). Actualiza el sistema: sudo pacman -Syu"
        ).format(
            gtk_min=".".join(map(str, MIN_GTK)),
            adw_min=".".join(map(str, MIN_ADWAITA)),
            gtk=".".join(map(str, gtk)),
            adw=".".join(map(str, adwaita)),
        )
    return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    args, rest = _parse_args(argv)
    _configure_logging(args.debug or bool(os.environ.get("BOOKFORGE_DEBUG")))

    problem = _check_libraries()
    if problem:
        print(problem, file=sys.stderr)
        return 1

    from bookforge.ui.application import BookForgeApplication

    app = BookForgeApplication()
    return app.run([argv[0], *rest])


if __name__ == "__main__":
    raise SystemExit(main())
