"""Diálogo de preferencias."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gi.repository import Adw, Gtk

from bookforge.core.environment import Environment
from bookforge.core.naming import FilenamePattern
from bookforge.i18n import _

if TYPE_CHECKING:
    from bookforge.ui.application import BookForgeApplication

_PATTERNS = [FilenamePattern.TITLE, FilenamePattern.AUTHOR_TITLE]


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, app: BookForgeApplication) -> None:
        super().__init__(title=_("Preferencias"))
        self.app = app
        settings = app.settings

        files = Adw.PreferencesGroup(title=_("Libros convertidos"))
        self.pattern_row = Adw.ComboRow(
            title=_("Nombre de archivo propuesto"),
            model=Gtk.StringList.new([_("Título"), _("Autor - Título")]),
        )
        current = FilenamePattern(settings.filename_pattern)
        self.pattern_row.set_selected(_PATTERNS.index(current))
        files.add(self.pattern_row)
        self.foliate_row = Adw.SwitchRow(
            title=_("Abrir en Foliate al terminar"), active=settings.open_in_foliate
        )
        files.add(self.foliate_row)

        calibre = Adw.PreferencesGroup(
            title=_("Calibre"),
            description=_(
                "BookForge busca ebook-convert en el sistema, en /opt/calibre y como "
                "Flatpak. Indica una ruta solo si lo tienes en otro sitio."
            ),
        )
        self.path_row = Adw.EntryRow(
            title=_("Ruta de ebook-convert (opcional)"), show_apply_button=True
        )
        self.path_row.set_text(settings.calibre_path or "")
        self.path_row.connect("apply", self._on_path_applied)
        calibre.add(self.path_row)
        self.detected_row = Adw.ActionRow(title=_("Instalación detectada"))
        self.detected_row.set_use_markup(False)
        self.detected_row.set_subtitle_selectable(True)
        calibre.add(self.detected_row)
        self._show_detected(app.environment)

        page = Adw.PreferencesPage()
        page.add(files)
        page.add(calibre)
        self.add(page)
        self.connect("closed", self._on_closed)

    def _show_detected(self, environment: Environment | None) -> None:
        if environment is None:
            self.detected_row.set_subtitle(_("Comprobando…"))
        elif environment.calibre is None:
            self.detected_row.set_subtitle(_("No se encontró Calibre"))
        else:
            command = " ".join(environment.calibre.command)
            self.detected_row.set_subtitle(f"{environment.calibre.description}\n{command}")

    def _on_path_applied(self, row: Adw.EntryRow) -> None:
        self.app.settings.calibre_path = row.get_text().strip() or None
        self.app.save_settings()
        self._show_detected(None)
        self.app.refresh_environment()
        self.app.when_environment_ready(self._show_detected)

    def _on_closed(self, _dialog: Adw.Dialog) -> None:
        settings = self.app.settings
        settings.filename_pattern = _PATTERNS[self.pattern_row.get_selected()].value
        settings.open_in_foliate = self.foliate_row.get_active()
        self.app.save_settings()
