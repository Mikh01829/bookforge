# BookForge — Análisis de arquitectura, dependencias y compatibilidad

> Etapa 0 del proyecto. Este documento se escribió **antes de programar** y
> recoge las decisiones técnicas, sus motivos y las alternativas descartadas.
> Los datos de versiones se verificaron el 7 de diciembre de 2026 en
> archlinux.org (CachyOS usa los repositorios de Arch más los suyos propios) y
> en el código fuente de Calibre (rama `master`).

## 1. Objetivo y alcance

BookForge es una aplicación de escritorio para GNOME que convierte un PDF en
un EPUB listo para leer en Foliate u otro lector. No pretende sustituir a
Calibre: lo usa como motor y añade lo que la línea de comandos no ofrece:

- una interfaz sencilla (arrastrar, revisar, convertir);
- un **diagnóstico previo** del PDF que avisa de antemano si el resultado va a
  ser malo (escaneados sin texto, texto ilegible, documentos muy gráficos…);
- elección automática de las opciones de Calibre adecuadas para cada PDF y
  para la versión de Calibre instalada;
- progreso, cancelación, manejo de errores y apertura en Foliate.

Fuera del alcance de la versión 0.1: conversión por lotes, edición del índice
y traducciones a otros idiomas (la interfaz está en español y preparada para
gettext).

## 2. Resumen de decisiones

| Tema | Decisión | Motivo principal |
|---|---|---|
| Lenguaje | Python ≥ 3.11 | Requisito; CachyOS trae Python 3.14 |
| Interfaz | GTK 4 + libadwaita vía PyGObject | Es la pila nativa de GNOME (HIG, modo oscuro, diseño adaptable, portales) |
| Definición de la UI | Código Python (sin Blueprint ni `.ui`) | Sin paso de compilación: se ejecuta directamente desde el código fuente |
| Motor de conversión | `ebook-convert` de Calibre por línea de órdenes | API estable y documentada; aísla a BookForge de la versión de Python de Calibre |
| Análisis del PDF | Herramientas de Poppler (`pdfinfo`, `pdftohtml`, `pdfimages`, `pdftoppm`) | Son las mismas que usa Calibre, así que el diagnóstico refleja lo que Calibre podrá extraer; ya son dependencia de Calibre en Arch |
| Concurrencia | Hilos de trabajo + `GLib.idle_add`/temporizador para volver al hilo de la UI | El núcleo no depende de GLib y se puede probar sin entorno gráfico |
| Configuración | JSON en `$XDG_CONFIG_HOME/bookforge/` | Funciona sin instalar esquemas GSettings (ejecución desde el código fuente) |
| Empaquetado | `pyproject.toml` + `PKGBUILD` para CachyOS/Arch | Integración con pacman; respeta PEP 668 |
| OCR (opcional) | OCRmyPDF + Tesseract, si están instalados | Única forma de obtener texto de un escaneado |
| Licencia | GPL-3.0-or-later | Coherente con Calibre y Poppler |

## 3. Arquitectura

### 3.1 Capas

```
┌──────────────────────────────────────────────────────────────────────┐
│ bookforge.ui  (GTK 4 + libadwaita)                                   │
│  Application · Window (NavigationView, arrastrar y soltar)           │
│  Páginas: Bienvenida → Libro → Progreso → Resultado                  │
├──────────────────────────────────────────────────────────────────────┤
│ bookforge.integrations  (Gio, sin GTK)                               │
│  Foliate: detección y apertura (nativo o Flatpak)                    │
├──────────────────────────────────────────────────────────────────────┤
│ bookforge.core  (Python puro, sin gi: se prueba en cualquier sistema)│
│  environment  → detecta Calibre, Poppler y OCR                       │
│  calibre      → localización, versión, capacidades, línea de órdenes │
│  pdf.poppler  → ejecuta y analiza la salida de las herramientas      │
│  pdf.analyzer → informe por página (texto visible/oculto, imágenes)  │
│  pdf.diagnosis→ veredicto, avisos y recomendaciones                  │
│  pipeline     → trabajo de conversión: OCR? → portada → Calibre      │
│  progress · process · naming · language · settings · errors          │
└──────────────────────────────────────────────────────────────────────┘
        │                    │                       │
   ebook-convert         pdfinfo, pdftohtml,      ocrmypdf
   (Calibre)             pdfimages, pdftoppm      tesseract
```

Regla de dependencias: `ui` → `integrations` → `core`. El núcleo nunca importa
`gi`. Eso permite:

- probar toda la lógica con `pytest` sin GTK (en CI o en otra máquina);
- ofrecer además una herramienta de línea de órdenes (`bookforge-cli`) que
  reutiliza exactamente el mismo código (útil para depurar PDF problemáticos).

### 3.2 Flujo de una conversión

1. **Importar**: selector de archivos (`Gtk.FileDialog`, usa el portal de
   GNOME) o arrastrar y soltar (`Gtk.DropTarget`). También `bookforge archivo.pdf`
   y «Abrir con» desde Nautilus (la aplicación declara `application/pdf`).
2. **Analizar** (hilo de trabajo, 1–3 s): metadatos, texto por página, imágenes,
   índice (marcadores) y miniatura de la primera página.
3. **Diagnosticar**: clasifica el documento y genera avisos y recomendaciones
   (por ejemplo, «escaneado sin texto: aplica OCR»).
4. **Revisar**: el usuario ajusta título, autor, idioma, portada, opciones y
   destino. Todo viene rellenado con valores razonables.
5. **Convertir** (hilo de trabajo): `ConversionJob` ejecuta los pasos, emite
   progreso y registro, y permite cancelar en cualquier momento.
6. **Resultado**: abrir en Foliate (automático si se eligió), mostrar en la
   carpeta o volver a las opciones si algo falló.

### 3.3 Comunicación entre hilos

- El trabajo pesado (análisis y conversión) corre en `threading.Thread`.
- El resultado final vuelve al hilo principal con `GLib.idle_add`.
- El progreso y las líneas del registro **no** se envían una a una al bucle
  principal (Calibre puede emitir cientos de líneas): el hilo las deja en un
  búfer protegido por un cerrojo y la página de progreso lo vacía cada 200 ms.
- La cancelación envía `SIGTERM` al **grupo de procesos** (se lanza con
  `start_new_session=True`), de modo que también terminan los procesos hijos
  de Calibre (`pdftohtml`, `pdftotext`…). Si no responde en 5 s, `SIGKILL`.

## 4. Motor de conversión: Calibre

### 4.1 Por qué la línea de órdenes y no la API de Python

Calibre se distribuye de tres formas en Linux (paquete de Arch en
`/usr/bin`, binario oficial en `/opt/calibre`, Flatpak). Solo `ebook-convert`
es común a las tres; su API de Python no es pública ni estable y en el binario
oficial está congelada dentro de su propio intérprete. Llamar al ejecutable
desacopla además a BookForge de la versión de Python con la que se compiló
Calibre.

Orden de búsqueda: ruta configurada por el usuario → `ebook-convert` en el
`PATH` → `/opt/calibre/ebook-convert` → Flatpak `com.calibre_ebook.calibre`
(`flatpak run --command=ebook-convert …`).

### 4.2 Capacidades según la versión

Calibre ha cambiado mucho la entrada PDF en 2025–2026. Verificado en el
código fuente (`ebooks/conversion/plugins/pdf_input.py`, `ebooks/pdf/pdftohtml.py`)
y en el `Changelog.txt`:

| Función | Desde | Opción |
|---|---|---|
| Motor `calibre` (reconstruye párrafos, quita encabezados y pies automáticamente) y motor clásico `pdftohtml` | serie 8.x / 9.x | `--pdf-engine calibre\|pdftohtml` |
| Mejor detección de párrafos, títulos y columnas | 9.19.0 | — |
| Texto OCR invisible (ABBYY, OCRmyPDF): Calibre lo extrae y descarta la imagen escaneada | **9.20.0** (4-12-2026) | automático |
| Motor `images` (cada página como imagen) | **9.20.0** | `--pdf-engine images` |
| Encabezados/pies: autodetección por defecto (`-1`), `0` los conserva | motor `calibre` | `--pdf-header-skip`, `--pdf-footer-skip` |

Como CachyOS tiene ahora **Calibre 9.19.0** y la 9.20 acaba de salir, BookForge
no supone nada: al arrancar ejecuta `ebook-convert --version` y
`ebook-convert entrada.pdf salida.epub --help`, y solo pasa opciones que la
versión instalada anuncia. Lo que no se ve en la ayuda (soporte de OCR, motor
`images`) se decide por número de versión.

### 4.3 Opciones que usa BookForge

| Opción | Uso |
|---|---|
| `--title=…`, `--authors=A & B`, `--language=es` | Metadatos (Calibre separa autores con `&`) |
| `--cover=imagen` + `--preserve-cover-aspect-ratio` | Portada. Para «primera página», BookForge la renderiza con `pdftoppm` a 1600 px, así funciona igual con todos los motores |
| `--pdf-engine=…` | Motor elegido (automático por defecto, ver §5.4) |
| `--no-images` | Si el usuario no quiere imágenes |
| `--pdf-header-skip=0 --pdf-footer-skip=0` | Solo si el usuario desactiva la eliminación de encabezados |
| `--enable-heuristics` | Opcional (une líneas, quita guiones, marca capítulos); útil sobre todo con el motor clásico |
| `--epub-version=3` (o `2`) | EPUB 3 por defecto: Foliate lo soporta completo |

El índice (marcadores del PDF) lo convierte Calibre en tabla de contenidos sin
opciones extra. Si no hay marcadores, Calibre detecta capítulos por los
títulos (`h1`/`h2`) y, en documentos de más de 7000 palabras procesados con
`pdftohtml`, por patrones como «Capítulo 3».

### 4.4 Progreso

`ebook-convert` imprime líneas `NN% mensaje` (clase `ProgressBar` de
`conversion/cli.py`) y vacía la salida tras cada mensaje. Las fases son:

| Porcentaje | Fase |
|---|---|
| 1 % → 34 % | Lectura del PDF y conversión a HTML |
| 34 % → 67 % | Transformaciones: estructura, índice, CSS |
| 67 % → 100 % | Escritura del EPUB |

Los mensajes vienen traducidos al idioma de Calibre, así que BookForge solo
usa el número y muestra su propio texto de fase. Como el progreso real avanza
a saltos, un estimador lo hace avanzar suavemente **dentro** de cada fase sin
superar nunca el siguiente hito real.

### 4.5 Temporales y escritura segura

- `CALIBRE_TEMP_DIR` apunta a una carpeta temporal del trabajo, que BookForge
  borra siempre (también si se cancela).
- Calibre escribe en `.<nombre>.bookforge-tmp.epub` dentro de la carpeta de
  destino; al terminar bien se renombra atómicamente (`os.replace`). Un fallo o
  una cancelación nunca dejan un EPUB a medias ni pisan uno existente.

## 5. Diagnóstico del PDF

### 5.1 Herramientas y medidas

| Herramienta | Qué aporta |
|---|---|
| `pdfinfo` | Páginas, título, autor, cifrado, tamaño de página. Detecta contraseña y PDF dañado |
| `pdftohtml -xml -i` | Texto **visible** por página, tamaños de letra (posibles títulos) e índice. Es exactamente lo que ve el motor de Calibre |
| `pdftohtml -xml -i -hidden` | Texto total, incluido el invisible de una capa OCR |
| `pdfimages -list` | Imágenes por página y su superficie mostrada (a partir de los ppp) → cobertura de la página |
| `pdftoppm` | Miniatura de la primera página (vista previa y portada) |

Se analizan como máximo las primeras 400 páginas (en paralelo, unos segundos
incluso en libros grandes).

### 5.2 Clasificación de cada página

Las reglas imitan las de Calibre 9.20 (`find_ocr_pages`), para que el aviso
coincida con lo que hará la conversión:

- **Capa OCR**: texto visible ≤ 500 caracteres y texto oculto > 3 × visible.
- **Solo imagen**: casi sin texto (< 40 caracteres) e imágenes que cubren ≥ 50 % de la página.
- **Texto**: el resto de páginas con texto visible.
- **Vacía**: sin texto ni imágenes significativas (no cuenta en los porcentajes).

### 5.3 Clasificación del documento y veredicto

| Tipo | Condición | Veredicto |
|---|---|---|
| Texto digital | mayoría de páginas con texto | **Apto** |
| Mixto | ≥ 15 % de páginas solo imagen | Apto con avisos |
| Escaneado con OCR | ≥ 50 % de páginas con capa OCR | Apto con avisos si Calibre ≥ 9.20; si no, **no recomendado** (actualizar Calibre) |
| Escaneado sin texto | ≥ 60 % de páginas solo imagen | **No recomendado**: requiere OCR |
| Muy gráfico | poco texto por página y mucha imagen (cómic, revista, diapositivas) | Apto con avisos (sugiere el motor de imágenes) |
| Texto ilegible | > 20 % de caracteres no válidos (fuentes sin mapa Unicode) | Apto con avisos; > 40 %: no recomendado |
| Protegido con contraseña / dañado | `pdfinfo` falla | **No se puede convertir** |

Además se informa de: índice encontrado (número de entradas), títulos
detectados por tamaño de letra, idioma detectado, páginas apaisadas
(presentaciones) y restricciones de copia (Calibre las ignora con `-nodrm`).

### 5.4 Recomendaciones automáticas

- Motor «Automático» = `calibre`; para un escaneado sin texto y Calibre ≥ 9.20,
  `images` (si no se va a aplicar OCR).
- Escaneado sin texto + OCRmyPDF instalado + Calibre ≥ 9.20 → se ofrece
  «Aplicar OCR antes de convertir». El paso de OCR se ejecuta con
  `ocrmypdf --skip-text --output-type pdf --optimize 0 -l spa+…` y después
  Calibre extrae la capa de texto resultante. Si el texto existente es
  ilegible (≥ 20 % de caracteres no válidos), se usa `--force-ocr` para
  reconocer todas las páginas de nuevo.
- El idioma detectado (por palabras frecuentes) rellena el metadato de idioma
  y elige el idioma de Tesseract.

## 6. Interfaz

- `Adw.ApplicationWindow` con `Adw.NavigationView`: Bienvenida → Libro →
  Progreso → Resultado. Cada página tiene su `Adw.HeaderBar`; el botón «atrás»
  y el gesto de deslizar vienen de libadwaita. La página de progreso no permite
  volver (`can-pop = false`).
- Formularios con filas de libadwaita (`EntryRow`, `ComboRow`, `SwitchRow`,
  `ExpanderRow`) dentro de `Adw.Clamp`: se adapta a ventanas estrechas (desde
  360 px). El resumen del libro (portada, título, autor, cifras y veredicto) va
  siempre centrado y en vertical, así que no necesita puntos de ruptura.
- Avisos del diagnóstico como filas con icono y color según gravedad; el índice
  del PDF se puede desplegar para ver los capítulos que se conservarán.
- Errores: notificaciones (`Adw.Toast`) para lo leve, `Adw.AlertDialog` para
  confirmar (reemplazar archivo, salir durante una conversión) y una página de
  resultado con explicación, sugerencia y registro técnico copiable.
- Un PDF «no apto» (escaneado sin OCR, vacío, texto ilegible) se puede convertir
  igualmente, pero antes un `Adw.AlertDialog` explica por qué no se recomienda.
- Atajos: Ctrl+O abrir, Ctrl+, preferencias, Ctrl+Q salir, Ctrl+W cerrar ventana.
- Modo oscuro y colores de acento automáticos (libadwaita); sin colores fijos.

## 7. Dependencias

Versiones en los repositorios de Arch/CachyOS a 7-12-2026:

| Componente | Paquete | Versión | Tipo |
|---|---|---|---|
| Python | `python` | 3.14.10 | obligatoria (≥ 3.11) |
| PyGObject | `python-gobject` | 3.58.1 | obligatoria |
| GTK | `gtk4` | 4.24.2 | obligatoria (≥ 4.10) |
| libadwaita | `libadwaita` | 1.10.0 | obligatoria (≥ 1.6) |
| Calibre | `calibre` | 9.19.0 | obligatoria (≥ 9.20 recomendada) |
| Poppler | `poppler` | 26.11.0 | obligatoria (ya la exige `calibre`) |
| Foliate | `foliate` | 3.3.0 | opcional: apertura automática |
| Tesseract + idiomas | `tesseract`, `tesseract-data-spa`, `tesseract-data-eng` | 5.5.5 | opcional: OCR |
| OCRmyPDF | `ocrmypdf` (AUR) | — | opcional: OCR |
| Pruebas | `python-pytest` | 9.2.0 | desarrollo |
| Empaquetado | `python-build`, `python-installer`, `python-setuptools`, `python-wheel` | — | construcción |

BookForge no instala nada desde PyPI en tiempo de ejecución: todo viene de
pacman.

## 8. Compatibilidad con CachyOS

- **Distribución rolling**: siempre trae la pila de GNOME más reciente
  (GTK 4.24, libadwaita 1.10). El código exige solo libadwaita 1.6 / GTK 4.10,
  así que también funciona en Fedora, Debian 13 o Ubuntu recientes.
- **Python gestionado por el sistema (PEP 668)**: `pip install` fuera de un
  entorno virtual está bloqueado. Por eso la instalación recomendada es el
  `PKGBUILD` (paquete de pacman) y, para desarrollo, ejecutar desde el código
  fuente (`make run`) o un venv con `--system-site-packages` para ver
  `python-gobject`.
- **Repositorios optimizados de CachyOS (x86-64-v3/v4, znver4)**: no afectan:
  BookForge es Python puro (`arch=any`). Calibre, GTK y Poppler sí se benefician
  de esas compilaciones.
- **Wayland/X11**: GTK 4 funciona igual en ambos. Los diálogos de archivo usan
  el portal de escritorio (`xdg-desktop-portal-gnome`), que también funciona si
  algún día se empaqueta como Flatpak.
- **Calibre en CachyOS**: el paquete de Arch (`/usr/bin/ebook-convert`) tiene
  `poppler` como dependencia obligatoria, así que `pdftohtml`, `pdfinfo`, etc.
  siempre están. También se detecta el binario oficial (`/opt/calibre`, que
  trae su propio Poppler en `/opt/calibre/bin`) y el Flatpak (9.18 en Flathub;
  su sandbox debe poder leer el PDF y escribir en el destino).
- **Foliate**: se detecta por su identificador `com.github.johnfactotum.Foliate`
  tanto en el paquete `foliate` como en el Flatpak de Flathub; si no está, se
  ofrece abrir con la aplicación predeterminada para EPUB.
- **OCR**: Tesseract y sus idiomas están en los repositorios oficiales;
  OCRmyPDF solo en AUR (`paru -S ocrmypdf`). Es opcional y la interfaz explica
  cómo instalarlo cuando hace falta.

## 9. Alternativas descartadas

| Alternativa | Por qué no |
|---|---|
| Qt (PyQt/PySide) | No sigue la guía de GNOME; Calibre ya usa Qt pero eso no aporta nada a la integración con GNOME |
| Blueprint / archivos `.ui` | Requieren compilar recursos; para una app de este tamaño el código Python es igual de legible y se ejecuta sin construir |
| PyMuPDF para el análisis | Análisis excelente, pero añade una dependencia AGPL de ~50 MB y no ve el PDF «como lo ve Calibre» |
| Poppler-GLib (introspección) | Nativo de GNOME, pero su API en Python es incómoda y obliga a probar el núcleo con GTK instalado |
| `Gio.Subprocess` | Idiomático en GNOME, pero ataría el núcleo a GLib; con `subprocess` el mismo código sirve para la CLI y las pruebas |
| GSettings | Exige instalar y compilar un esquema incluso para ejecutar desde el código fuente |
| Flatpak como formato principal | Calibre (~300 MB) tendría que ir dentro o llamarse con `flatpak-spawn --host`; se deja para más adelante |

## 10. Riesgos y limitaciones

- **La calidad final depende de Calibre**: PDF con varias columnas, tablas
  complejas, fórmulas o maquetación de revista no se convierten bien. El
  diagnóstico lo advierte, pero no lo resuelve.
- **OCR**: la calidad depende de Tesseract y del escaneo; es lento (segundos
  por página). Con Calibre < 9.20 la capa OCR no se aprovecha.
- **Calibre en Flatpak**: su sandbox no ve el `/tmp` del sistema. BookForge
  copia a su carpeta de trabajo los PDF que estén ahí y hace que Calibre
  escriba el EPUB en esa carpeta antes de moverlo al destino. Si aun así no ve
  alguna ruta (fuera de la carpeta personal), la conversión falla y el error lo
  indica.
- **Los mensajes de Calibre** cambian entre versiones; por eso el progreso se
  basa en porcentajes y los errores se reconocen por patrones con un mensaje
  genérico de respaldo y el registro completo a mano.

## 11. Estrategia de pruebas

- **Unitarias (sin GTK ni herramientas externas)**: analizadores de la salida
  de Poppler con muestras de su formato, reglas de diagnóstico, construcción
  de la línea de órdenes de Calibre para distintas versiones, progreso, nombres
  de archivo, idioma, configuración y errores.
- **Pipeline con un `ebook-convert` simulado**: progreso, éxito, fallo,
  cancelación, limpieza de temporales y escritura atómica.
- **Integración (se omiten automáticamente si falta la herramienta)**: genera
  PDF sintéticos (texto con índice, escaneado, escaneado con OCR invisible) y
  los pasa por el Poppler y el Calibre reales del sistema.
- **Tipos**: `mypy` con `pygobject-stubs` comprueba también el uso de la API de
  GTK y libadwaita.

## 12. Plan por etapas

El detalle de cada etapa y su estado está en [ETAPAS.md](ETAPAS.md).
