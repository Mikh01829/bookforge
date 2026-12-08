"""Página de conversión: progreso, registro técnico y resultado."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from bookforge import APP_ID
from bookforge.core.environment import Environment
from bookforge.core.errors import BookForgeError
from bookforge.core.formatting import display_path, format_duration, format_percent
from bookforge.core.models import ConversionRequest
from bookforge.core.pipeline import ConversionJob, JobRelay, JobResult, JobState
from bookforge.core.progress import ProgressEstimator
from bookforge.i18n import _
from bookforge.integrations.foliate import find_foliate, open_with
from bookforge.ui.helpers import alert, dim_class, label, pill_button

if TYPE_CHECKING:
    from bookforge.ui.window import BookForgeWindow

log = logging.getLogger(__name__)

TICK_MS = 200
MAX_LOG_LINES = 3000


class ConversionPage(Adw.NavigationPage):
    """Ejecuta un :class:`ConversionJob` en un hilo y muestra su avance."""

    def __init__(
        self,
        window: BookForgeWindow,
        request: ConversionRequest,
        environment: Environment,
        *,
        open_when_done: bool,
    ) -> None:
        super().__init__(title=_("Conversión"), tag="conversion", can_pop=False)
        self.window = window
        self.request = request
        self.open_when_done = open_when_done
        self.relay = JobRelay()
        self.job = ConversionJob(request, environment, self.relay)
        self.estimator = ProgressEstimator(self.job.segments)
        self.result: JobResult | None = None
        self._thread: threading.Thread | None = None
        self._timer_id = 0
        self._started = 0.0
        self._last_tick = 0.0

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_progress(), "progress")
        toolbar = Adw.ToolbarView(content=self.stack)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_child(toolbar)

    @property
    def running(self) -> bool:
        return self._thread is not None and self.result is None

    # ------------------------------------------------------------- Progreso

    def _build_progress(self) -> Gtk.Widget:
        self.progress_bar = Gtk.ProgressBar()
        self.stage_label = label(_("Preparando…"))
        self.detail_label = label("", "caption", "numeric", dim_class())

        self.cancel_button = pill_button(_("Cancelar"))
        self.cancel_button.connect("clicked", self._on_cancel_clicked)

        self.log_buffer = Gtk.TextBuffer()
        self._log_end = self.log_buffer.create_mark(None, self.log_buffer.get_end_iter(), False)
        self.log_view = Gtk.TextView(
            buffer=self.log_buffer,
            editable=False,
            cursor_visible=False,
            monospace=True,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
        )
        self.log_view.add_css_class("log-view")
        scroller = Gtk.ScrolledWindow(child=self.log_view, min_content_height=200)
        scroller.add_css_class("card")
        self.log_expander = Gtk.Expander(label=_("Registro técnico"), child=scroller)
        self.log_expander.set_margin_top(12)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(self.progress_bar)
        box.append(self.stage_label)
        box.append(self.detail_label)
        box.append(self.cancel_button)
        box.append(self.log_expander)

        status = Adw.StatusPage(
            icon_name=APP_ID,
            title=_("Convirtiendo a EPUB"),
            description=GLib.markup_escape_text(self.request.metadata.title),
            child=box,
        )
        status.add_css_class("compact")
        return status

    def start(self) -> None:
        self._started = self._last_tick = time.monotonic()
        self._timer_id = GLib.timeout_add(TICK_MS, self._on_tick)
        self._thread = threading.Thread(target=self._work, name="bookforge-job", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        if self.running:
            self.cancel_button.set_sensitive(False)
            self.stage_label.set_text(_("Cancelando…"))
            self.job.cancel()

    def wait(self, timeout: float) -> None:
        """Espera a que termine el hilo (al cerrar la aplicación)."""
        if self._thread is not None:
            self._thread.join(timeout)

    def _work(self) -> None:
        result = self.job.run()
        GLib.idle_add(self._on_finished, result)

    def _on_cancel_clicked(self, _button: Gtk.Button) -> None:
        self.cancel()

    def _on_tick(self) -> bool:
        now = time.monotonic()
        self._drain()
        shown = self.estimator.tick(now - self._last_tick)
        self._last_tick = now
        self.progress_bar.set_fraction(shown)
        self.detail_label.set_text(
            _("{percent} · {elapsed}").format(
                percent=format_percent(shown), elapsed=format_duration(now - self._started)
            )
        )
        return GLib.SOURCE_CONTINUE

    def _drain(self) -> None:
        batch = self.relay.drain()
        if batch.fraction is not None:
            self.estimator.report(batch.fraction)
        if batch.stage and not self.job.cancelled:
            self.stage_label.set_text(batch.stage)
        if batch.lines:
            self._append_log(batch.lines)

    def _append_log(self, lines: list[str]) -> None:
        buffer = self.log_buffer
        buffer.insert(buffer.get_end_iter(), "\n".join(lines) + "\n")
        excess = buffer.get_line_count() - MAX_LOG_LINES
        if excess > 0:
            found, cut = buffer.get_iter_at_line(excess)
            if found:
                buffer.delete(buffer.get_start_iter(), cut)
        if self.log_expander.get_expanded():
            self.log_view.scroll_mark_onscreen(self._log_end)

    # ------------------------------------------------------------ Resultado

    def _on_finished(self, result: JobResult) -> bool:
        self._drain()
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        self.result = result
        self.set_can_pop(True)

        if result.state is JobState.SUCCEEDED and result.output is not None:
            self.estimator.finish()
            self.progress_bar.set_fraction(1.0)
            self.stack.add_named(self._build_success(result.output, result.elapsed), "success")
            self.stack.set_visible_child_name("success")
            if self.open_when_done:
                self._open_in_foliate(result.output)
        elif result.state is JobState.CANCELLED:
            self.window.toast(_("Conversión cancelada"))
            self.window.navigation.pop()
        else:
            error = result.error or BookForgeError(_("La conversión falló"))
            self.stack.add_named(self._build_failure(error, result), "failure")
            self.stack.set_visible_child_name("failure")
        self.window.conversion_finished(self)
        return GLib.SOURCE_REMOVE

    def _build_success(self, output: Path, elapsed: float) -> Gtk.Widget:
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        if find_foliate() is not None:
            open_button = pill_button(_("Abrir en Foliate"), suggested=True)
            open_button.connect("clicked", lambda _b: self._open_in_foliate(output))
        else:
            open_button = pill_button(_("Abrir"), suggested=True)
            open_button.connect("clicked", lambda _b: self._launch_default(output))
        buttons.append(open_button)

        folder_button = pill_button(_("Mostrar en la carpeta"))
        folder_button.connect("clicked", lambda _b: self._show_in_folder(output))
        buttons.append(folder_button)

        another = Gtk.Button(label=_("Convertir otro PDF"), halign=Gtk.Align.CENTER)
        another.add_css_class("flat")
        another.connect("clicked", lambda _b: self.window.go_home())
        buttons.append(another)

        description = _("{name}\nen {folder} · {elapsed}").format(
            name=output.name,
            folder=display_path(output.parent),
            elapsed=format_duration(elapsed),
        )
        status = Adw.StatusPage(
            icon_name="emblem-ok-symbolic",
            title=_("Libro listo"),
            description=GLib.markup_escape_text(description),
            child=buttons,
        )
        status.add_css_class("compact")
        return status

    def _build_failure(self, error: BookForgeError, result: JobResult) -> Gtk.Widget:
        buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        back = pill_button(_("Volver a las opciones"), suggested=True)
        back.connect("clicked", lambda _b: self.window.navigation.pop())
        buttons.append(back)
        details = pill_button(_("Ver detalles"))
        details.connect("clicked", lambda _b: self._show_details(error, result))
        buttons.append(details)

        status = Adw.StatusPage(
            icon_name="dialog-error-symbolic",
            title=error.message,
            description=GLib.markup_escape_text(error.hint),
            child=buttons,
        )
        status.add_css_class("compact")
        return status

    def _show_details(self, error: BookForgeError, result: JobResult) -> None:
        text = "\n".join(
            part for part in (error.describe(), error.details, "\n".join(result.log)) if part
        )
        view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.add_css_class("log-view")
        view.get_buffer().set_text(text)
        scroller = Gtk.ScrolledWindow(child=view, min_content_height=320, vexpand=True)
        scroller.add_css_class("card")

        dialog = alert(
            _("Detalles técnicos"),
            _("Incluye este texto si informas del problema."),
            responses=[("copy", _("Copiar")), ("close", _("Cerrar"))],
            default="close",
            close="close",
        )
        dialog.set_extra_child(scroller)
        dialog.set_prefer_wide_layout(True)

        def on_response(_dialog: Adw.AlertDialog, response: str) -> None:
            if response == "copy":
                provider = Gdk.ContentProvider.new_for_bytes(
                    "text/plain;charset=utf-8", GLib.Bytes.new(text.encode("utf-8"))
                )
                self.get_clipboard().set_content(provider)
                self.window.toast(_("Detalles copiados"))

        dialog.connect("response", on_response)
        dialog.present(self.window)

    # -------------------------------------------------------- Abrir el libro

    def _open_in_foliate(self, path: Path) -> None:
        app_info = find_foliate()
        if app_info is None:
            self._launch_default(path)
            return
        context = self.get_display().get_app_launch_context()
        try:
            open_with(app_info, path, context)
        except GLib.Error as exc:
            log.warning("No se pudo abrir Foliate: %s", exc.message)
            self.window.toast(_("No se pudo abrir Foliate"))

    def _launch_default(self, path: Path) -> None:
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))

        def done(source: Gtk.FileLauncher, result: Gio.AsyncResult) -> None:
            try:
                source.launch_finish(result)
            except GLib.Error as exc:
                log.warning("No se pudo abrir %s: %s", path, exc.message)
                self.window.toast(_("No hay ninguna aplicación para abrir EPUB"))

        launcher.launch(self.window, None, done)

    def _show_in_folder(self, path: Path) -> None:
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))

        def done(source: Gtk.FileLauncher, result: Gio.AsyncResult) -> None:
            try:
                source.open_containing_folder_finish(result)
            except GLib.Error as exc:
                log.warning("No se pudo mostrar la carpeta: %s", exc.message)
                self.window.toast(_("No se pudo abrir la carpeta"))

        launcher.open_containing_folder(self.window, None, done)
