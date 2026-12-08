"""Grupo de filas con los avisos del diagnóstico."""

from __future__ import annotations

from collections.abc import Sequence

from gi.repository import Adw, Gtk

from bookforge.core.pdf.diagnosis import Finding, Severity
from bookforge.core.pdf.poppler import OutlineItem
from bookforge.i18n import _, ngettext
from bookforge.ui.helpers import dim_class

MAX_OUTLINE_ROWS = 40

_STYLE: dict[Severity, tuple[str, str]] = {
    Severity.OK: ("emblem-ok-symbolic", "success"),
    Severity.INFO: ("dialog-information-symbolic", "accent"),
    Severity.WARNING: ("dialog-warning-symbolic", "warning"),
    Severity.ERROR: ("dialog-error-symbolic", "error"),
}

_SEVERITY_NAMES = {
    Severity.OK: _("Correcto"),
    Severity.INFO: _("Información"),
    Severity.WARNING: _("Aviso"),
    Severity.ERROR: _("Problema"),
}


def _severity_icon(severity: Severity) -> Gtk.Image:
    icon_name, css_class = _STYLE[severity]
    icon = Gtk.Image.new_from_icon_name(icon_name)
    icon.add_css_class(css_class)
    icon.set_valign(Gtk.Align.CENTER)
    icon.set_tooltip_text(_SEVERITY_NAMES[severity])
    return icon


def finding_row(finding: Finding) -> Adw.ActionRow:
    row = Adw.ActionRow(title=finding.title, subtitle=finding.detail)
    row.set_use_markup(False)  # los textos pueden incluir datos del PDF o rutas
    row.set_subtitle_selectable(True)  # para copiar las órdenes de instalación
    row.add_prefix(_severity_icon(finding.severity))
    return row


def outline_row(finding: Finding, outline: Sequence[OutlineItem]) -> Adw.ExpanderRow:
    """Fila desplegable con las entradas principales del índice del PDF."""
    row = Adw.ExpanderRow(title=finding.title, subtitle=finding.detail)
    row.set_use_markup(False)
    row.add_prefix(_severity_icon(finding.severity))
    top = [item for item in outline if item.level == 1] or list(outline)
    for item in top[:MAX_OUTLINE_ROWS]:
        child = Adw.ActionRow(title=item.title or _("(sin título)"))
        child.set_use_markup(False)
        child.set_title_lines(2)
        if item.page:
            child.set_subtitle(_("Página {n}").format(n=item.page))
        row.add_row(child)
    hidden = len(top) - MAX_OUTLINE_ROWS
    if hidden > 0:
        more = Adw.ActionRow(
            title=ngettext("Y {n} entrada más", "Y {n} entradas más", hidden).format(n=hidden)
        )
        more.add_css_class(dim_class())
        row.add_row(more)
    return row


class FindingsGroup(Adw.PreferencesGroup):
    """Avisos del diagnóstico."""

    def __init__(self) -> None:
        super().__init__(title=_("Diagnóstico"))
        self._rows: list[Gtk.Widget] = []

    def show_findings(
        self, findings: Sequence[Finding], outline: Sequence[OutlineItem] = ()
    ) -> None:
        for previous in self._rows:
            self.remove(previous)
        self._rows = []
        # El primer aviso describe el tipo de documento; el resto, del más grave al menos.
        ordered = [*findings[:1], *sorted(findings[1:], key=lambda f: f.severity, reverse=True)]
        for finding in ordered:
            row: Gtk.Widget
            if finding.code == "outline" and outline:
                row = outline_row(finding, outline)
            else:
                row = finding_row(finding)
            self.add(row)
            self._rows.append(row)
