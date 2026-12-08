"""Interfaz gráfica con GTK 4 y libadwaita.

Al importar este paquete se fijan las versiones de las bibliotecas de GObject
Introspection, antes de que cualquier módulo haga
``from gi.repository import Gtk``.
"""

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Pango", "1.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
