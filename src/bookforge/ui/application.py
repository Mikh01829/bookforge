"""Aplicación GTK: ciclo de vida, acciones globales y detección del entorno."""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from bookforge import APP_ID, APP_NAME, __version__
from bookforge.core.environment import Environment, detect_environment
from bookforge.core.paths import cache_dir
from bookforge.core.pdf.poppler import PopplerTools
from bookforge.core.pipeline import remove_stale_work_dirs
from bookforge.core.settings import SettingsStore
from bookforge.i18n import _
from bookforge.ui.helpers import run_in_thread
from bookforge.ui.preferences import PreferencesDialog
from bookforge.ui.window import BookForgeWindow

log = logging.getLogger(__name__)

# Al ejecutar desde el código fuente: <repo>/data/icons
_SOURCE_ICONS = Path(__file__).resolve().parents[3] / "data" / "icons"


class BookForgeApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.settings_store = SettingsStore()
        self.settings = self.settings_store.load()
        self.environment: Environment | None = None
        self.session_dir = cache_dir() / f"session-{os.getpid()}"
        self._probing = False
        self._waiting: list[Callable[[Environment], None]] = []
        GLib.set_application_name(APP_NAME)

    # ------------------------------------------------------- Ciclo de vida

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        Gtk.Window.set_default_icon_name(APP_ID)
        self._setup_icons()
        self._load_css()
        self._setup_actions()
        self._clean_old_work_dirs()
        self.refresh_environment()

    def do_activate(self) -> None:
        self._main_window().present()

    def do_open(self, files: Sequence[Gio.File], n_files: int, hint: str) -> None:
        window = self._main_window()
        window.present()
        if files:
            window.open_file(files[0])
            if len(files) > 1:
                window.toast(_("BookForge abre los PDF de uno en uno"))

    def do_shutdown(self) -> None:
        for window in self.get_windows():
            if isinstance(window, BookForgeWindow):
                window.shutdown()
        shutil.rmtree(self.session_dir, ignore_errors=True)
        Adw.Application.do_shutdown(self)

    def _main_window(self) -> BookForgeWindow:
        for window in self.get_windows():
            if isinstance(window, BookForgeWindow):
                return window
        window = BookForgeWindow(self)
        if self.environment is not None and not self._probing:
            window.environment_changed(self.environment)
        return window

    # ------------------------------------------------------------ Recursos

    def _setup_icons(self) -> None:
        """Al ejecutar desde el código fuente, los iconos aún no están instalados."""
        display = Gdk.Display.get_default()
        if display is None:
            return
        theme = Gtk.IconTheme.get_for_display(display)
        for folder in ("scalable", "symbolic"):
            icons = _SOURCE_ICONS / "hicolor" / folder / "apps"
            if icons.is_dir():
                theme.add_search_path(str(icons))

    def _load_css(self) -> None:
        display = Gdk.Display.get_default()
        css = Path(__file__).with_name("style.css")
        if display is None or not css.is_file():
            return
        provider = Gtk.CssProvider()
        provider.load_from_path(str(css))
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _setup_actions(self) -> None:
        actions: list[tuple[str, Callable[[], None], list[str]]] = [
            ("quit", self._quit, ["<Control>q"]),
            ("about", self._show_about, []),
            ("preferences", self._show_preferences, ["<Control>comma"]),
        ]
        for name, callback, accels in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _action, _param, cb=callback: cb())
            self.add_action(action)
            if accels:
                self.set_accels_for_action(f"app.{name}", accels)
        self.set_accels_for_action("win.open", ["<Control>o"])
        self.set_accels_for_action("win.close", ["<Control>w"])

    def _clean_old_work_dirs(self) -> None:
        """Borra temporales de sesiones anteriores que no terminaron bien."""
        removed = remove_stale_work_dirs(cache_dir() / "jobs")
        root = cache_dir()
        if root.is_dir():
            for entry in root.glob("session-*"):
                pid = entry.name.removeprefix("session-")
                if pid.isdigit() and not Path(f"/proc/{pid}").exists():
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
        if removed:
            log.info("Borradas %d carpetas temporales antiguas", removed)

    # ------------------------------------------------------------- Entorno

    def refresh_environment(self) -> None:
        """Vuelve a buscar Calibre, Poppler y OCRmyPDF (en segundo plano)."""
        if self._probing:
            return
        self._probing = True
        for window in self.get_windows():
            if isinstance(window, BookForgeWindow):
                window.environment_checking()
        calibre_path = self.settings.calibre_path
        run_in_thread(
            lambda: detect_environment(calibre_path),
            self._on_environment_ready,
            self._on_environment_failed,
        )

    def when_environment_ready(self, callback: Callable[[Environment], None]) -> None:
        """Llama a ``callback`` con el entorno en cuanto se conozca."""
        if self.environment is not None and not self._probing:
            callback(self.environment)
        else:
            self._waiting.append(callback)

    def _on_environment_ready(self, environment: Environment) -> None:
        self._probing = False
        self.environment = environment
        for window in self.get_windows():
            if isinstance(window, BookForgeWindow):
                window.environment_changed(environment)
        waiting, self._waiting = self._waiting, []
        for callback in waiting:
            callback(environment)

    def _on_environment_failed(self, error: Exception) -> None:
        log.error("No se pudo comprobar el entorno: %s", error)
        self._on_environment_ready(Environment(None, PopplerTools.locate(), None))

    # ----------------------------------------------------------- Acciones

    def save_settings(self) -> None:
        self.settings_store.save(self.settings)

    def _quit(self) -> None:
        # Cerrar las ventanas permite confirmar si hay una conversión en curso.
        windows = [w for w in self.get_windows() if isinstance(w, BookForgeWindow)]
        if not windows:
            self.quit()
        for window in windows:
            window.close()

    def _show_about(self) -> None:
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            developer_name=_("Colaboradores de BookForge"),
            version=__version__,
            comments=_("Convierte documentos PDF en libros EPUB para leerlos en Foliate."),
            license_type=Gtk.License.GPL_3_0,
            debug_info=self.environment.describe() if self.environment else "",
            debug_info_filename="bookforge-entorno.txt",
        )
        about.add_acknowledgement_section(
            _("Hecho posible por"),
            [
                "Calibre https://calibre-ebook.com",
                "Poppler https://poppler.freedesktop.org",
                "OCRmyPDF https://ocrmypdf.readthedocs.io",
                "Foliate https://johnfactotum.github.io/foliate/",
            ],
        )
        about.present(self.get_active_window())

    def _show_preferences(self) -> None:
        PreferencesDialog(self).present(self.get_active_window())
