"""Página del libro: diagnóstico, metadatos, opciones de conversión y destino."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import TYPE_CHECKING

from gi.repository import Adw, Gio, GLib, Gtk

from bookforge.core.calibre import INSTALL_HINT as CALIBRE_HINT
from bookforge.core.calibre import resolve_engine
from bookforge.core.environment import Environment
from bookforge.core.errors import BookForgeError, PdfError, ToolNotFoundError
from bookforge.core.formatting import display_path, format_size
from bookforge.core.language import available_languages
from bookforge.core.metadata import parse_authors, title_from_filename
from bookforge.core.models import (
    BookMetadata,
    ConversionOptions,
    ConversionRequest,
    CoverMode,
    PdfEngine,
)
from bookforge.core.naming import (
    FilenamePattern,
    epub_filename,
    normalize_user_filename,
    unique_path,
)
from bookforge.core.pdf.analyzer import PdfAnalyzer, PdfReport
from bookforge.core.pdf.diagnosis import (
    Diagnosis,
    Finding,
    Severity,
    Verdict,
    diagnose,
    report_summary,
)
from bookforge.i18n import _
from bookforge.integrations.foliate import INSTALL_HINT as FOLIATE_HINT
from bookforge.integrations.foliate import find_foliate
from bookforge.ui.helpers import (
    alert,
    dim_class,
    label,
    pill_button,
    primary_menu_button,
    run_in_thread,
)
from bookforge.ui.widgets.cover import BookCover
from bookforge.ui.widgets.findings import FindingsGroup

if TYPE_CHECKING:
    from bookforge.ui.window import BookForgeWindow

_VERDICT_STYLE = {
    Verdict.GOOD: "success",
    Verdict.ACCEPTABLE: "warning",
    Verdict.POOR: "error",
}


def engine_label(engine: PdfEngine | None) -> str:
    return {
        PdfEngine.AUTO: _("Automático (recomendado)"),
        PdfEngine.CALIBRE: _("Calibre: reconstruye párrafos"),
        PdfEngine.PDFTOHTML: _("pdftohtml: motor clásico"),
        PdfEngine.IMAGES: _("Imágenes de página"),
        None: _("el predeterminado de Calibre"),
    }[engine]


def default_output_dir(saved: str | None, pdf: Path) -> Path:
    """Última carpeta usada, si sigue disponible; si no, la del PDF; si no, Documentos."""
    candidates = [Path(saved)] if saved else []
    candidates.append(pdf.parent)
    documents = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS)
    if documents:
        candidates.append(Path(documents))
    candidates.append(Path.home())
    for candidate in candidates:
        if candidate.is_dir() and os.access(candidate, os.W_OK | os.X_OK):
            return candidate
    return Path.home()


class BookPage(Adw.NavigationPage):
    """Analiza un PDF y recoge las opciones para convertirlo."""

    def __init__(self, window: BookForgeWindow, path: Path) -> None:
        super().__init__(title=path.name, tag="book")
        self.window = window
        self.path = path
        self.settings = window.app.settings
        self.environment: Environment | None = None
        self.report: PdfReport | None = None
        self.diagnosis: Diagnosis | None = None
        self.analysis_error: BookForgeError | None = None
        self.foliate_available = find_foliate() is not None
        self._custom_cover: Path | None = None
        self._output_dir = default_output_dir(self.settings.output_dir, path)
        self._filename_edited = False
        self._syncing_filename = False
        self._engines: list[PdfEngine] = []
        self._languages = [None, *(language.code for language in available_languages())]

        header = Adw.HeaderBar()
        header.pack_end(primary_menu_button())
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_loading(), "loading")
        self.toolbar = Adw.ToolbarView(content=self.stack)
        self.toolbar.add_top_bar(header)
        self.set_child(self.toolbar)

    # ----------------------------------------------------------- Análisis

    def load(self) -> None:
        """Analiza el PDF en segundo plano (cuando se conozcan las herramientas)."""
        self.window.app.when_environment_ready(self._analyze)

    def _analyze(self, environment: Environment) -> None:
        self.environment = environment
        analyzer = PdfAnalyzer(environment.poppler, work_dir=self.window.app.session_dir)
        run_in_thread(
            lambda: analyzer.analyze(self.path), self._on_analyzed, self._on_analysis_failed
        )

    def _on_analyzed(self, report: PdfReport) -> None:
        assert self.environment is not None
        self.report = report
        self.diagnosis = diagnose(
            report, calibre=self.environment.calibre, ocr=self.environment.ocr
        )
        self._build_form()

    def _on_analysis_failed(self, error: Exception) -> None:
        if isinstance(error, PdfError):
            # Contraseña, archivo dañado o sin páginas: no tiene sentido seguir.
            self.window.go_home()
            self.window.show_error(error)
            return
        # Sin análisis (falta Poppler, tiempo agotado...) aún se puede convertir.
        if isinstance(error, BookForgeError):
            self.analysis_error = error
        else:
            self.analysis_error = BookForgeError(str(error))
        self._build_form()

    # ------------------------------------------------------- Construcción

    def _build_loading(self) -> Gtk.Widget:
        spinner = Adw.Spinner(width_request=32, height_request=32)
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=12,
            valign=Gtk.Align.CENTER,
            halign=Gtk.Align.CENTER,
        )
        box.append(spinner)
        box.append(label(_("Analizando el PDF…"), dim_class()))
        return box

    def _build_form(self) -> None:
        content = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=24,
            margin_top=24,
            margin_bottom=24,
            margin_start=12,
            margin_end=12,
        )
        content.append(self._build_summary())
        content.append(self._build_findings())
        content.append(self._build_metadata_group())
        content.append(self._build_content_group())
        content.append(self._build_output_group())

        clamp = Adw.Clamp(maximum_size=600, tightening_threshold=400, child=content)
        scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp, vexpand=True
        )
        self.stack.add_named(scroller, "form")
        self.stack.set_visible_child_name("form")

        self.convert_button = pill_button(_("Convertir a EPUB"), suggested=True)
        self.convert_button.connect("clicked", self._on_convert_clicked)
        bar = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=12, margin_bottom=12)
        bar.append(self.convert_button)
        self.toolbar.add_bottom_bar(bar)
        self.toolbar.set_bottom_bar_style(Adw.ToolbarStyle.RAISED_BORDER)

        self._update_dependent_rows()
        self.convert_button.grab_focus()

    def _build_summary(self) -> Gtk.Widget:
        report = self.report
        self.cover = BookCover()
        self.cover.set_image(report.thumbnail if report else None)
        self.cover.widget.set_margin_bottom(12)

        title = report.suggested_title if report else title_from_filename(self.path)
        self.summary_title = label(title, "title-2")
        self.summary_title.set_selectable(True)
        author = (report.suggested_author or "") if report else ""
        self.summary_author = label(author, "heading")
        self.summary_author.set_visible(bool(self.summary_author.get_text()))

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self.cover.widget)
        box.append(self.summary_title)
        box.append(self.summary_author)

        if report is not None:
            stats = f"{report_summary(report)} · {format_size(report.file_size)}"
            box.append(label(stats, "caption", dim_class()))
        if self.diagnosis is not None:
            pill = label(self.diagnosis.headline, "verdict-pill")
            pill.add_css_class(_VERDICT_STYLE[self.diagnosis.verdict])
            pill.set_halign(Gtk.Align.CENTER)
            pill.set_margin_top(6)
            box.append(pill)
        return box

    def _build_findings(self) -> Gtk.Widget:
        group = FindingsGroup()
        if self.diagnosis is not None:
            outline = self.report.outline if self.report else []
            group.show_findings(self.diagnosis.findings, outline)
        else:
            error = self.analysis_error or BookForgeError(_("Análisis no disponible"))
            detail = error.hint or _("Se puede convertir, pero sin comprobar antes el PDF.")
            group.show_findings([Finding("not-analyzed", Severity.WARNING, error.message, detail)])
        return group

    def _build_metadata_group(self) -> Gtk.Widget:
        report = self.report
        group = Adw.PreferencesGroup(
            title=_("Libro"),
            description=_("Datos que Foliate mostrará en tu biblioteca."),
        )

        self.title_row = Adw.EntryRow(title=_("Título"))
        self.title_row.set_text(
            report.suggested_title if report else title_from_filename(self.path)
        )
        self.title_row.connect("changed", self._on_title_changed)
        group.add(self.title_row)

        self.author_row = Adw.EntryRow(title=_("Autor"))
        self.author_row.set_text((report.suggested_author or "") if report else "")
        self.author_row.set_tooltip_text(_("Separa varios autores con «&» o «;»"))
        self.author_row.connect("changed", self._on_author_changed)
        group.add(self.author_row)

        names = [_("Sin especificar"), *(language.name for language in available_languages())]
        self.language_row = Adw.ComboRow(title=_("Idioma"), model=Gtk.StringList.new(names))
        detected = report.language if report else None
        if detected in self._languages:
            self.language_row.set_selected(self._languages.index(detected))
        group.add(self.language_row)

        self.cover_row = Adw.ActionRow(title=_("Portada"))
        self.cover_row.set_use_markup(False)
        choose = Gtk.Button(
            icon_name="document-open-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text=_("Elegir una imagen…"),
        )
        choose.add_css_class("flat")
        choose.connect("clicked", self._on_choose_cover)
        self.reset_cover_button = Gtk.Button(
            icon_name="edit-undo-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text=_("Usar la primera página"),
        )
        self.reset_cover_button.add_css_class("flat")
        self.reset_cover_button.connect("clicked", self._on_reset_cover)
        self.cover_row.add_suffix(self.reset_cover_button)
        self.cover_row.add_suffix(choose)
        self.cover_row.set_activatable_widget(choose)
        group.add(self.cover_row)
        self._show_cover_choice()
        return group

    def _build_content_group(self) -> Gtk.Widget:
        settings = self.settings
        calibre = self.environment.calibre if self.environment else None
        recommendation = self.diagnosis.recommendation if self.diagnosis else None
        group = Adw.PreferencesGroup(title=_("Contenido"))

        self.ocr_row = Adw.SwitchRow(
            title=_("Reconocer texto (OCR)"),
            subtitle=_("Con OCRmyPDF y Tesseract. Tarda unos segundos por página."),
        )
        self.ocr_row.set_visible(bool(recommendation and recommendation.offer_ocr))
        self.ocr_row.set_active(bool(recommendation and recommendation.ocr_default))
        self.ocr_row.connect("notify::active", self._on_option_changed)
        group.add(self.ocr_row)

        self.images_row = Adw.SwitchRow(
            title=_("Conservar imágenes"),
            subtitle=_("Ilustraciones, fotografías y gráficos del PDF."),
            active=settings.keep_images,
        )
        group.add(self.images_row)

        self.headers_row = Adw.SwitchRow(
            title=_("Quitar encabezados y pies de página"),
            active=settings.remove_headers_footers,
        )
        group.add(self.headers_row)

        advanced = Adw.ExpanderRow(title=_("Opciones avanzadas"))
        group.add(advanced)

        self._engines = [PdfEngine.AUTO, PdfEngine.CALIBRE, PdfEngine.PDFTOHTML]
        if calibre is not None and calibre.has_images_engine:
            self._engines.append(PdfEngine.IMAGES)
        self.engine_row = Adw.ComboRow(
            title=_("Motor de conversión"),
            model=Gtk.StringList.new([engine_label(engine) for engine in self._engines]),
        )
        self.engine_row.set_visible(calibre is None or calibre.has_engine_option)
        self.engine_row.connect("notify::selected", self._on_option_changed)
        advanced.add_row(self.engine_row)

        self.heuristics_row = Adw.SwitchRow(
            title=_("Corrección heurística"),
            subtitle=_(
                "Une líneas partidas y quita guiones de fin de línea. Puede alterar el texto."
            ),
            active=settings.heuristics,
        )
        advanced.add_row(self.heuristics_row)

        self.epub_row = Adw.ComboRow(
            title=_("Versión de EPUB"),
            subtitle=_("EPUB 2 solo para lectores antiguos."),
            model=Gtk.StringList.new([_("EPUB 3 (recomendado)"), _("EPUB 2")]),
        )
        self.epub_row.set_selected(0 if settings.epub_version == 3 else 1)
        self.epub_row.set_visible(calibre is None or calibre.supports("--epub-version"))
        advanced.add_row(self.epub_row)
        return group

    def _build_output_group(self) -> Gtk.Widget:
        group = Adw.PreferencesGroup(title=_("Guardar"))

        self.folder_row = Adw.ActionRow(title=_("Carpeta"))
        self.folder_row.set_use_markup(False)
        change = Gtk.Button(label=_("Cambiar…"), valign=Gtk.Align.CENTER)
        change.connect("clicked", self._on_choose_folder)
        self.folder_row.add_suffix(change)
        self.folder_row.set_activatable_widget(change)
        group.add(self.folder_row)
        self._show_folder()

        self.filename_row = Adw.EntryRow(title=_("Nombre del archivo"))
        self._sync_filename()
        self.filename_row.connect("changed", self._on_filename_changed)
        group.add(self.filename_row)

        self.foliate_row = Adw.SwitchRow(title=_("Abrir en Foliate al terminar"))
        if self.foliate_available:
            self.foliate_row.set_active(self.settings.open_in_foliate)
        else:
            self.foliate_row.set_sensitive(False)
            self.foliate_row.set_subtitle(FOLIATE_HINT)
        group.add(self.foliate_row)
        return group

    # ------------------------------------------------- Estado del formulario

    def _effective_engine(self) -> PdfEngine | None:
        calibre = self.environment.calibre if self.environment else None
        if calibre is None:
            return None
        return resolve_engine(
            self._selected_engine(),
            calibre,
            kind=self.diagnosis.kind if self.diagnosis else None,
            ocr=self._ocr_enabled(),
        )

    def _selected_engine(self) -> PdfEngine:
        index = self.engine_row.get_selected()
        return self._engines[index] if 0 <= index < len(self._engines) else PdfEngine.AUTO

    def _selected_language(self) -> str | None:
        index = self.language_row.get_selected()
        return self._languages[index] if 0 <= index < len(self._languages) else None

    def _ocr_enabled(self) -> bool:
        return self.ocr_row.get_visible() and self.ocr_row.get_active()

    def _on_option_changed(self, *_args: object) -> None:
        self._update_dependent_rows()

    def _update_dependent_rows(self) -> None:
        """Activa o desactiva las opciones que dependen del motor de Calibre."""
        engine = self._effective_engine()
        images = engine is PdfEngine.IMAGES
        self.images_row.set_sensitive(not images)
        self.heuristics_row.set_sensitive(not images)
        calibre_engine = engine is PdfEngine.CALIBRE
        self.headers_row.set_sensitive(calibre_engine)
        self.headers_row.set_subtitle(
            _("Números de página y títulos que se repiten en cada página.")
            if calibre_engine
            else _("Solo disponible con el motor «Calibre».")
        )
        if self._selected_engine() is PdfEngine.AUTO and engine is not None:
            self.engine_row.set_subtitle(
                _("Se usará: {engine}").format(engine=engine_label(engine))
            )
        else:
            self.engine_row.set_subtitle("")

    def _on_title_changed(self, *_args: object) -> None:
        title = self.title_row.get_text().strip()
        self.summary_title.set_text(title or _("Sin título"))
        self._sync_filename()

    def _on_author_changed(self, *_args: object) -> None:
        authors = parse_authors(self.author_row.get_text())
        self.summary_author.set_text(" & ".join(authors))
        self.summary_author.set_visible(bool(authors))
        self._sync_filename()

    def _suggested_filename(self) -> str:
        title = self.title_row.get_text().strip() or title_from_filename(self.path)
        authors = parse_authors(self.author_row.get_text())
        pattern = FilenamePattern(self.settings.filename_pattern)
        return epub_filename(title, authors, pattern)

    def _sync_filename(self) -> None:
        """Propone el nombre del archivo mientras el usuario no lo cambie."""
        if self._filename_edited:
            return
        self._syncing_filename = True
        try:
            self.filename_row.set_text(self._suggested_filename())
        finally:
            self._syncing_filename = False

    def _on_filename_changed(self, *_args: object) -> None:
        if not self._syncing_filename:
            # Si lo vacía, se vuelve a proponer el nombre automáticamente.
            self._filename_edited = bool(self.filename_row.get_text().strip())

    def _show_folder(self) -> None:
        self.folder_row.set_subtitle(display_path(self._output_dir))

    def _show_cover_choice(self) -> None:
        if self._custom_cover is not None:
            self.cover_row.set_subtitle(self._custom_cover.name)
        else:
            self.cover_row.set_subtitle(_("Primera página del PDF"))
        self.reset_cover_button.set_visible(self._custom_cover is not None)

    # ------------------------------------------------------------ Diálogos

    def _on_choose_cover(self, _button: Gtk.Button) -> None:
        images = Gtk.FileFilter(name=_("Imágenes JPEG, PNG o WebP"))
        for mime_type in ("image/jpeg", "image/png", "image/webp"):
            images.add_mime_type(mime_type)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(images)
        dialog = Gtk.FileDialog(title=_("Elegir portada"), modal=True)
        dialog.set_filters(filters)
        dialog.set_default_filter(images)
        dialog.open(self.window, None, self._on_cover_chosen)

    def _on_cover_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelado
        path = gfile.get_path() if gfile else None
        if path is None:
            self.window.toast(_("Elige una imagen de una carpeta local"))
            return
        if not self.cover.set_image(Path(path)):
            self.window.toast(_("No se pudo abrir la imagen"))
            self.cover.set_image(self._current_cover_image())
            return
        self._custom_cover = Path(path)
        self._show_cover_choice()

    def _on_reset_cover(self, _button: Gtk.Button) -> None:
        self._custom_cover = None
        self.cover.set_image(self._current_cover_image())
        self._show_cover_choice()

    def _current_cover_image(self) -> Path | None:
        if self._custom_cover is not None:
            return self._custom_cover
        return self.report.thumbnail if self.report else None

    def _on_choose_folder(self, _button: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title=_("Carpeta de destino"), modal=True)
        dialog.set_initial_folder(Gio.File.new_for_path(str(self._output_dir)))
        dialog.select_folder(self.window, None, self._on_folder_chosen)

    def _on_folder_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        path = gfile.get_path() if gfile else None
        if path is None:
            self.window.toast(_("Elige una carpeta local"))
            return
        self._output_dir = Path(path)
        self._show_folder()

    # ---------------------------------------------------------- Conversión

    def _build_request(self) -> ConversionRequest:
        title = self.title_row.get_text().strip() or title_from_filename(self.path)
        metadata = BookMetadata(
            title=title,
            authors=parse_authors(self.author_row.get_text()),
            language=self._selected_language(),
            cover_mode=CoverMode.CUSTOM if self._custom_cover else CoverMode.FIRST_PAGE,
            cover_path=self._custom_cover,
        )
        ocr = self._ocr_enabled()
        force = bool(self.diagnosis and self.diagnosis.recommendation.ocr_force)
        options = ConversionOptions(
            engine=self._selected_engine(),
            keep_images=self.images_row.get_active(),
            remove_headers_footers=self.headers_row.get_active(),
            heuristics=self.heuristics_row.get_active(),
            epub_version=3 if self.epub_row.get_selected() == 0 else 2,
            ocr=ocr,
            ocr_force=ocr and force,
        )
        typed = self.filename_row.get_text().strip()
        filename = normalize_user_filename(typed) if typed else self._suggested_filename()
        return ConversionRequest(
            source=self.path,
            destination=self._output_dir / filename,
            metadata=metadata,
            options=options,
            document_kind=self.diagnosis.kind if self.diagnosis else None,
            page_count=self.report.page_count if self.report else None,
        )

    def _remember_choices(self) -> None:
        settings = self.settings
        settings.output_dir = str(self._output_dir)
        settings.keep_images = self.images_row.get_active()
        settings.remove_headers_footers = self.headers_row.get_active()
        settings.heuristics = self.heuristics_row.get_active()
        settings.epub_version = 3 if self.epub_row.get_selected() == 0 else 2
        if self.foliate_available:
            settings.open_in_foliate = self.foliate_row.get_active()
        self.window.app.save_settings()

    def _on_convert_clicked(self, _button: Gtk.Button) -> None:
        environment = self.window.app.environment or self.environment
        if environment is None or environment.calibre is None:
            self.window.show_error(
                ToolNotFoundError(_("Falta Calibre, el motor de conversión"), hint=CALIBRE_HINT)
            )
            return
        request = self._build_request()
        self._remember_choices()
        diagnosis = self.diagnosis
        if diagnosis is not None and diagnosis.verdict is Verdict.POOR and not request.options.ocr:
            self._confirm_unsuitable(diagnosis, request, environment)
        else:
            self._confirm_destination(request, environment)

    def _confirm_unsuitable(
        self, diagnosis: Diagnosis, request: ConversionRequest, environment: Environment
    ) -> None:
        """Advierte antes de convertir un PDF que no es apto (escaneado, vacío...)."""
        main = diagnosis.findings[0]
        dialog = alert(
            _("¿Convertir de todos modos?"),
            _("{headline}. {detail}").format(headline=diagnosis.headline, detail=main.detail),
            responses=[("cancel", _("Cancelar")), ("convert", _("Convertir igualmente"))],
            default="cancel",
            close="cancel",
        )

        def on_response(_dialog: Adw.AlertDialog, response: str) -> None:
            if response == "convert":
                self._confirm_destination(request, environment)

        dialog.connect("response", on_response)
        dialog.present(self.window)

    def _confirm_destination(self, request: ConversionRequest, environment: Environment) -> None:
        """Pregunta qué hacer si ya existe un archivo con el mismo nombre."""
        if not request.destination.exists():
            self._start(request, environment)
            return
        dialog = alert(
            _("¿Reemplazar «{name}»?").format(name=request.destination.name),
            _("Ya existe un archivo con ese nombre en la carpeta de destino."),
            responses=[
                ("cancel", _("Cancelar")),
                ("copy", _("Guardar como copia")),
                ("replace", _("Reemplazar")),
            ],
            default="copy",
            close="cancel",
            destructive="replace",
        )

        def on_response(_dialog: Adw.AlertDialog, response: str) -> None:
            if response == "copy":
                destination = unique_path(request.destination)
                self._start(dataclasses.replace(request, destination=destination), environment)
            elif response == "replace":
                self._start(dataclasses.replace(request, overwrite=True), environment)

        dialog.connect("response", on_response)
        dialog.present(self.window)

    def _start(self, request: ConversionRequest, environment: Environment) -> None:
        open_when_done = self.foliate_available and self.foliate_row.get_active()
        self.window.start_conversion(request, environment, open_when_done=open_when_done)
