"""Ventana principal: navegación entre páginas, arrastrar y soltar, avisos."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from bookforge.core.environment import Environment
from bookforge.core.errors import BookForgeError
from bookforge.core.metadata import is_probably_pdf
from bookforge.core.models import ConversionRequest
from bookforge.i18n import _
from bookforge.ui.helpers import alert, label
from bookforge.ui.pages.book import BookPage
from bookforge.ui.pages.conversion import ConversionPage
from bookforge.ui.pages.welcome import WelcomePage

if TYPE_CHECKING:
    from bookforge.ui.application import BookForgeApplication

log = logging.getLogger(__name__)

SHUTDOWN_WAIT_SECONDS = 8.0


class BookForgeWindow(Adw.ApplicationWindow):
    def __init__(self, app: BookForgeApplication) -> None:
        super().__init__(application=app, title="BookForge")
        self.app = app
        self.conversion: ConversionPage | None = None
        self._close_when_done = False

        settings = app.settings
        self.set_default_size(settings.window_width, settings.window_height)
        self.set_size_request(360, 480)
        if settings.window_maximized:
            self.maximize()

        self.welcome = WelcomePage(on_recheck=app.refresh_environment)
        self.navigation = Adw.NavigationView()
        self.navigation.push(self.welcome)

        overlay = Gtk.Overlay(child=self.navigation)
        self.drop_hint = self._build_drop_hint()
        overlay.add_overlay(self.drop_hint)
        self.toasts = Adw.ToastOverlay(child=overlay)
        self.set_content(self.toasts)

        self._setup_actions()
        self._setup_drop_target()
        self.connect("close-request", self._on_close_request)

    # ------------------------------------------------------------ Acciones

    def _setup_actions(self) -> None:
        open_action = Gio.SimpleAction.new("open", None)
        open_action.connect("activate", lambda *_args: self.choose_pdf())
        self.add_action(open_action)
        close_action = Gio.SimpleAction.new("close", None)
        close_action.connect("activate", lambda *_args: self.close())
        self.add_action(close_action)

    def choose_pdf(self) -> None:
        pdfs = Gtk.FileFilter(name=_("Documentos PDF"))
        pdfs.add_mime_type("application/pdf")
        pdfs.add_suffix("pdf")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(pdfs)
        dialog = Gtk.FileDialog(title=_("Abrir PDF"), modal=True)
        dialog.set_filters(filters)
        dialog.set_default_filter(pdfs)
        dialog.open(self, None, self._on_pdf_chosen)

    def _on_pdf_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelado
        if gfile is not None:
            self.open_file(gfile)

    # ------------------------------------------------------- Abrir un PDF

    def open_file(self, gfile: Gio.File) -> None:
        """Abre un PDF (desde el selector, al soltarlo o desde la línea de órdenes)."""
        if self.conversion is not None and self.conversion.running:
            self.toast(_("Espera a que termine la conversión en curso"))
            return
        path_text = gfile.get_path()
        if path_text is None:
            self.toast(_("Solo se pueden abrir archivos locales"))
            return
        path = Path(path_text)
        if not path.is_file():
            self.toast(_("No se encuentra «{name}»").format(name=path.name))
            return
        if not is_probably_pdf(path):
            self.toast(_("«{name}» no es un PDF").format(name=path.name))
            return
        page = BookPage(self, path)
        if self.navigation.get_visible_page() is self.welcome:
            self.navigation.push(page)
        else:
            self.navigation.replace([self.welcome, page])
        page.load()

    def go_home(self) -> None:
        self.navigation.pop_to_page(self.welcome)

    # --------------------------------------------------------- Conversión

    def start_conversion(
        self, request: ConversionRequest, environment: Environment, *, open_when_done: bool
    ) -> None:
        page = ConversionPage(self, request, environment, open_when_done=open_when_done)
        self.conversion = page
        self.navigation.push(page)
        page.start()

    def conversion_finished(self, page: ConversionPage) -> None:
        if page is self.conversion and self._close_when_done:
            self.close()

    def shutdown(self) -> None:
        """Cancela la conversión en curso y espera a que limpie sus temporales."""
        if self.conversion is not None and self.conversion.running:
            self.conversion.cancel()
            self.conversion.wait(SHUTDOWN_WAIT_SECONDS)

    # ------------------------------------------------------------ Avisos

    def toast(self, text: str) -> None:
        toast = Adw.Toast(title=text)
        toast.set_use_markup(False)
        self.toasts.add_toast(toast)

    def show_error(self, error: BookForgeError) -> None:
        dialog = alert(error.message, error.hint, responses=[("close", _("Cerrar"))])
        dialog.present(self)

    def environment_changed(self, environment: Environment) -> None:
        self.welcome.show_environment(environment)

    def environment_checking(self) -> None:
        self.welcome.show_checking()

    # ---------------------------------------------------- Arrastrar y soltar

    def _build_drop_hint(self) -> Gtk.Widget:
        icon = Gtk.Image.new_from_icon_name("document-send-symbolic")
        icon.set_pixel_size(64)
        icon.add_css_class("accent")
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        box.append(icon)
        box.append(label(_("Suelta el PDF para abrirlo"), "title-2"))
        frame = Gtk.Box(can_target=False, visible=False)
        frame.add_css_class("drop-overlay")
        box.set_hexpand(True)
        frame.append(box)
        return frame

    def _setup_drop_target(self) -> None:
        target = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        target.connect("enter", self._on_drop_enter)
        target.connect("leave", self._on_drop_leave)
        target.connect("drop", self._on_drop)
        self.toasts.add_controller(target)

    def _on_drop_enter(self, _target: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
        self.drop_hint.set_visible(True)
        return Gdk.DragAction.COPY

    def _on_drop_leave(self, _target: Gtk.DropTarget) -> None:
        self.drop_hint.set_visible(False)

    def _on_drop(self, _target: Gtk.DropTarget, value: Gio.File, _x: float, _y: float) -> bool:
        # El destino solo acepta el tipo Gio.File, así que «value» siempre lo es.
        self.drop_hint.set_visible(False)
        self.open_file(value)
        return True

    # ------------------------------------------------------------ Cierre

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        conversion = self.conversion
        if conversion is not None and conversion.running:
            dialog = alert(
                _("¿Detener la conversión?"),
                _("Si cierras BookForge ahora, se cancelará la conversión en curso."),
                responses=[("continue", _("Seguir convirtiendo")), ("stop", _("Detener y cerrar"))],
                default="continue",
                close="continue",
                destructive="stop",
            )

            def on_response(_dialog: Adw.AlertDialog, response: str) -> None:
                if response == "stop":
                    self._close_when_done = True
                    conversion.cancel()

            dialog.connect("response", on_response)
            dialog.present(self)
            return True  # no cerrar todavía
        self._save_state()
        return False

    def _save_state(self) -> None:
        settings = self.app.settings
        width, height = self.get_default_size()
        settings.window_maximized = self.is_maximized()
        if width > 0 and height > 0:
            settings.window_width, settings.window_height = width, height
        self.app.save_settings()
