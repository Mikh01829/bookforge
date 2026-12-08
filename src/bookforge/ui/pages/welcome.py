"""Página inicial: invita a abrir o arrastrar un PDF y avisa si falta algo."""

from __future__ import annotations

from collections.abc import Callable

from gi.repository import Adw, Gtk

from bookforge import APP_ID
from bookforge.core.environment import Environment
from bookforge.i18n import _
from bookforge.ui.helpers import dim_class, label, pill_button, primary_menu_button


class WelcomePage(Adw.NavigationPage):
    def __init__(self, on_recheck: Callable[[], None]) -> None:
        super().__init__(title="BookForge", tag="welcome")

        self.banner = Adw.Banner(button_label=_("Volver a comprobar"))
        self.banner.set_use_markup(False)
        self.banner.connect("button-clicked", lambda _banner: on_recheck())

        header = Adw.HeaderBar()
        header.pack_end(primary_menu_button())

        open_button = pill_button(_("Abrir PDF…"), suggested=True, action_name="win.open")
        self.environment_label = label("", "caption", dim_class())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(open_button)
        box.append(self.environment_label)

        status = Adw.StatusPage(
            icon_name=APP_ID,
            title=_("Convierte PDF en libros EPUB"),
            description=_(
                "Arrastra un PDF a esta ventana o elige uno. BookForge comprobará si es "
                "apto, conservará capítulos e imágenes y lo dejará listo para Foliate."
            ),
            child=box,
        )
        status.add_css_class("compact")  # se adapta mejor a ventanas estrechas

        toolbar = Adw.ToolbarView(content=status)
        toolbar.add_top_bar(header)
        toolbar.add_top_bar(self.banner)
        self.set_child(toolbar)
        self.show_checking()

    def show_checking(self) -> None:
        self.environment_label.set_text(_("Buscando Calibre…"))

    def show_environment(self, environment: Environment) -> None:
        problems = environment.missing()
        if problems:
            first = problems[0]
            self.banner.set_title(f"{first.message}. {first.hint}")
        self.banner.set_revealed(bool(problems))

        if environment.calibre is None:
            self.environment_label.set_text(_("Sin Calibre no se puede convertir."))
            return
        parts = [environment.calibre.description]
        parts.append(_("OCR disponible") if environment.can_ocr else _("Sin OCR"))
        self.environment_label.set_text(" · ".join(parts))
