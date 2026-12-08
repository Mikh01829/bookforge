"""Utilidades compartidas por la interfaz."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any, TypeVar

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from bookforge.i18n import _

log = logging.getLogger(__name__)

T = TypeVar("T")


def run_in_thread(
    work: Callable[[], T],
    on_done: Callable[[T], None],
    on_error: Callable[[Exception], None],
) -> threading.Thread:
    """Ejecuta ``work`` en un hilo y entrega el resultado en el hilo de la interfaz.

    GTK no es seguro entre hilos: ``on_done`` y ``on_error`` se llaman desde
    el bucle principal mediante ``GLib.idle_add``.
    """

    def deliver(callback: Callable[[Any], None], value: Any) -> bool:
        callback(value)
        return GLib.SOURCE_REMOVE

    def worker() -> None:
        try:
            result = work()
        except Exception as exc:
            log.debug("Tarea en segundo plano fallida", exc_info=True)
            GLib.idle_add(deliver, on_error, exc)
        else:
            GLib.idle_add(deliver, on_done, result)

    thread = threading.Thread(target=worker, name="bookforge-worker", daemon=True)
    thread.start()
    return thread


def dim_class() -> str:
    """Clase CSS para texto atenuado («dimmed» desde libadwaita 1.7)."""
    if (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 7):
        return "dimmed"
    return "dim-label"


def label(
    text: str = "",
    *css_classes: str,
    wrap: bool = True,
    xalign: float = 0.5,
    selectable: bool = False,
) -> Gtk.Label:
    """Etiqueta de texto plano (nunca interpreta marcado Pango)."""
    widget = Gtk.Label(label=text, wrap=wrap, xalign=xalign, selectable=selectable)
    widget.set_use_markup(False)
    if wrap:
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        widget.set_justify(Gtk.Justification.CENTER if xalign == 0.5 else Gtk.Justification.LEFT)
    for css_class in css_classes:
        widget.add_css_class(css_class)
    return widget


def pill_button(
    text: str, *, suggested: bool = False, action_name: str | None = None
) -> Gtk.Button:
    button = Gtk.Button(label=text, halign=Gtk.Align.CENTER)
    button.add_css_class("pill")
    if suggested:
        button.add_css_class("suggested-action")
    if action_name:
        button.set_action_name(action_name)
    return button


def plain_row(row: Adw.PreferencesRow) -> Adw.PreferencesRow:
    """Desactiva el marcado Pango de una fila (para textos que vienen del PDF)."""
    row.set_use_markup(False)
    return row


def primary_menu_button() -> Gtk.MenuButton:
    """Botón del menú principal, común a todas las páginas."""
    menu = Gio.Menu()
    section = Gio.Menu()
    section.append(_("Abrir PDF…"), "win.open")
    menu.append_section(None, section)
    section = Gio.Menu()
    section.append(_("Preferencias"), "app.preferences")
    section.append(_("Acerca de BookForge"), "app.about")
    menu.append_section(None, section)
    button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True)
    button.set_tooltip_text(_("Menú principal"))
    return button


def alert(
    heading: str,
    body: str = "",
    *,
    responses: list[tuple[str, str]],
    default: str | None = None,
    close: str | None = None,
    destructive: str | None = None,
    suggested: str | None = None,
) -> Adw.AlertDialog:
    """Crea un ``Adw.AlertDialog`` con las respuestas indicadas (id, etiqueta)."""
    dialog = Adw.AlertDialog(heading=heading, body=body)
    for response_id, text in responses:
        dialog.add_response(response_id, text)
    if destructive:
        dialog.set_response_appearance(destructive, Adw.ResponseAppearance.DESTRUCTIVE)
    if suggested:
        dialog.set_response_appearance(suggested, Adw.ResponseAppearance.SUGGESTED)
    if default:
        dialog.set_default_response(default)
    if close:
        dialog.set_close_response(close)
    return dialog
