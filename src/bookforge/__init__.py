"""BookForge: convierte documentos PDF en libros EPUB usando Calibre.

Paquetes:

- :mod:`bookforge.core`: lógica sin dependencias gráficas (análisis del PDF,
  diagnóstico, integración con Calibre, trabajo de conversión).
- :mod:`bookforge.integrations`: integración con el escritorio vía Gio (Foliate).
- :mod:`bookforge.ui`: interfaz GTK 4 + libadwaita.
"""

APP_ID = "io.github.bookforge.BookForge"
APP_NAME = "BookForge"
__version__ = "0.1.0"

__all__ = ["APP_ID", "APP_NAME", "__version__"]
