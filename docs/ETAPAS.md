# BookForge — Etapas del desarrollo

El proyecto se desarrolló por etapas. Cada una se apoya en la anterior y se
cerró con sus propias comprobaciones (estilo, tipos y pruebas). Estado a
7 de diciembre de 2026, versión 0.1.0.

| Etapa | Contenido | Estado |
|---|---|---|
| 0 | Análisis de arquitectura, dependencias y compatibilidad con CachyOS | Hecha |
| 1 | Núcleo: Calibre, procesos, progreso, OCR, metadatos y configuración | Hecha |
| 2 | Análisis del PDF, diagnóstico y proceso de conversión | Hecha |
| 3 | Interfaz GTK 4 + libadwaita | Hecha; falta probarla en CachyOS |
| 4 | Herramienta de línea de órdenes | Hecha |
| 5 | Pruebas automáticas | Hecha; las de integración, pendientes en CachyOS |
| 6 | Empaquetado y documentación | Hecha; falta ejecutar `makepkg` en CachyOS |

## Etapa 0 — Análisis previo

Antes de escribir código se estudiaron las versiones de los paquetes en
CachyOS/Arch, el código fuente de Calibre (opciones de `ebook-convert`, formato
del progreso y cambios de la serie 9.x en la entrada PDF) y las alternativas
para la interfaz, el análisis del PDF y el empaquetado. El resultado está en
[ARQUITECTURA.md](ARQUITECTURA.md).

Decisiones principales:

- GTK 4 + libadwaita con PyGObject, definida en Python, sin pasos de compilación.
- Calibre por línea de órdenes (`ebook-convert`), con opciones según la versión
  instalada.
- Poppler para el diagnóstico: ve el PDF igual que lo verá Calibre.
- Núcleo en Python puro, sin `gi`, que se prueba sin entorno gráfico y se
  reutiliza en la línea de órdenes.

## Etapa 1 — Núcleo

Módulos de `src/bookforge/core/` sin dependencias gráficas:

| Módulo | Responsabilidad |
|---|---|
| `models.py` | Tipos de datos: petición de conversión, metadatos, opciones, motores |
| `errors.py` | Errores con mensaje para el usuario, sugerencia y detalle técnico |
| `paths.py` | Carpetas XDG de configuración y caché |
| `process.py` | Procesos en su propio grupo; cancelación con `SIGTERM` y `SIGKILL` |
| `progress.py` | Lectura de los porcentajes de Calibre y avance suave entre hitos |
| `calibre.py` | Búsqueda de `ebook-convert` (sistema, `/opt/calibre`, Flatpak), versión, capacidades y orden de conversión |
| `ocr.py` | Detección de OCRmyPDF y Tesseract, idiomas y orden de OCR |
| `metadata.py` | Título y autor sugeridos a partir de los metadatos y el nombre del archivo |
| `naming.py` | Nombre del EPUB seguro para el sistema de archivos |
| `language.py` | Detección del idioma por palabras frecuentes |
| `settings.py` | Configuración en JSON con escritura atómica |
| `formatting.py` | Cifras, tamaños, duraciones y rutas para mostrar |
| `environment.py` | Resumen de lo instalado y de lo que falta |

## Etapa 2 — Análisis, diagnóstico y conversión

- `core/pdf/poppler.py`: ejecuta `pdfinfo`, `pdftohtml`, `pdfimages` y
  `pdftoppm` e interpreta su salida.
- `core/pdf/analyzer.py`: informe por página (texto visible y oculto,
  imágenes, cobertura) con las mismas reglas que Calibre 9.20 usa para
  reconocer páginas con capa OCR.
- `core/pdf/diagnosis.py`: tipo de documento, veredicto («Apto», «Se puede
  convertir, con avisos», «No apto»), avisos y recomendación de OCR.
- `core/pipeline.py`: el trabajo de conversión (OCR opcional → portada →
  Calibre) con progreso por tramos, registro, cancelación, escritura atómica
  del EPUB y limpieza de temporales en cualquier caso.

## Etapa 3 — Interfaz

`src/bookforge/ui/` e `integrations/`:

- `application.py`: aplicación, atajos, detección del entorno en segundo plano,
  ventana «Acerca de» con la información de depuración.
- `window.py`: navegación entre páginas, arrastrar y soltar, confirmación al
  cerrar durante una conversión.
- `pages/welcome.py`: bienvenida, aviso si falta Calibre.
- `pages/book.py`: diagnóstico, datos del libro, portada, opciones y destino.
- `pages/conversion.py`: progreso, registro, resultado y errores.
- `preferences.py`: nombre de archivo, Foliate y ruta de Calibre.
- `widgets/`: portada y lista de avisos.
- `integrations/foliate.py`: localiza Foliate (paquete o Flatpak) y abre el libro.

## Etapa 4 — Línea de órdenes

`bookforge-cli` (`src/bookforge/cli.py`) con las órdenes `doctor`, `analyze`
(texto o JSON) y `convert`. Usa el mismo núcleo que la interfaz, así que sirve
para depurar PDF problemáticos y para automatizar conversiones.

## Etapa 5 — Pruebas

163 pruebas con `pytest`:

| Archivo | Pruebas | Qué cubre |
|---|---|---|
| `test_text_utils.py` | 39 | Nombres de archivo, idioma, metadatos, formato de cifras |
| `test_analysis.py` | 35 | Reglas por página, clasificación del documento, veredictos y avisos |
| `test_support.py` | 29 | Progreso, mensajes de error, OCR, configuración y procesos (incluida la cancelación de los procesos hijos) |
| `test_calibre.py` | 21 | Versiones, capacidades, elección del motor, orden de Calibre y su localización |
| `test_pipeline.py` | 18 | Conversión completa con un `ebook-convert` simulado (éxito, fallos, cancelación, OCR, portada, temporales) y el analizador con un Poppler simulado |
| `test_poppler.py` | 8 | Interpretación de la salida de `pdfinfo`, `pdfimages` y `pdftohtml` |
| `test_cli.py` | 9 | Órdenes `doctor`, `analyze` y `convert` |
| `test_integration.py` | 4 | PDF sintéticos con el Poppler y el Calibre instalados |

Las herramientas externas se simulan con programas de prueba
(`tests/fakes/`) y los PDF de las pruebas de integración se generan al vuelo
(`tests/pdfgen.py`): texto con índice, escaneado y escaneado con capa OCR.

## Etapa 6 — Empaquetado y documentación

- `data/`: lanzador `.desktop` (abre PDF desde Archivos), metadatos AppStream
  y los iconos normal y simbólico.
- `packaging/arch/PKGBUILD`: paquete de pacman construido desde este código.
- `Makefile`: tareas de desarrollo (`make help`).
- [README.md](../README.md): instalación, uso y solución de problemas.

## Verificación

Comprobado en el entorno de desarrollo (Python 3.14, sin GTK, Poppler ni
Calibre instalados):

- `ruff check` y `ruff format --check`: sin avisos.
- `mypy` estricto sobre el código y las pruebas. Con `pygobject-stubs`, comprueba
  también que las llamadas a GTK 4 y libadwaita existen y reciben los tipos
  correctos.
- 159 pruebas superadas; las 4 de integración se omiten porque faltan Poppler
  y Calibre.

Pendiente de comprobar en CachyOS:

1. `make test-all`: las 4 pruebas de integración con el Poppler y el Calibre
   reales.
2. `make run`: la interfaz no se ha podido abrir fuera de Linux. Los tipos
   garantizan que la API existe, pero no el aspecto ni el comportamiento.
3. `cd packaging/arch && makepkg -si`: el paquete completo.
4. OCR real con OCRmyPDF (en cuanto Calibre 9.20 llegue a los repositorios).

Lista para probar la interfaz a mano:

- [ ] Abrir un PDF de texto con índice: veredicto «Apto», índice desplegable,
      portada de la primera página.
- [ ] Arrastrar un PDF a la ventana y abrir uno desde Archivos con «Abrir con».
- [ ] Un escaneado: veredicto «No apto», aviso de OCR y diálogo de confirmación.
- [ ] Convertir y cancelar a mitad: no queda ningún archivo a medias.
- [ ] Convertir sobre un EPUB existente: «Guardar como copia» y «Reemplazar».
- [ ] Al terminar, se abre en Foliate.
- [ ] Modo oscuro y ventana estrecha (360 px).
- [ ] Preferencias: ruta de Calibre incorrecta y luego la correcta.

## Próximas versiones

Fuera del alcance de la 0.1 (ver [ARQUITECTURA.md](ARQUITECTURA.md)):
conversión por lotes, traducciones de la interfaz (ya preparada para gettext),
edición del índice antes de convertir y un paquete Flatpak.
