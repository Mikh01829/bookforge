# BookForge

Convierte documentos PDF en libros EPUB para leerlos cómodamente en
[Foliate](https://johnfactotum.github.io/foliate/) u otro lector. Es una
aplicación para GNOME (GTK 4 + libadwaita) escrita en Python que usa
[Calibre](https://calibre-ebook.com/) como motor de conversión.

Antes de convertir, BookForge **analiza el PDF** y te dice si el resultado va a
ser bueno: avisa de los escaneados que necesitan OCR, del texto que no se puede
extraer bien o de los documentos muy gráficos, y elige las opciones de Calibre
adecuadas para cada caso.

## Funciones

- Abrir un PDF con el selector de archivos, arrastrándolo a la ventana, con
  «Abrir con» desde Archivos (Nautilus) o desde la terminal (`bookforge libro.pdf`).
- Diagnóstico previo: tipo de documento (texto, mixto, escaneado, escaneado con
  OCR, muy gráfico), veredicto («Apto», «Se puede convertir, con avisos»,
  «No apto»), índice encontrado e idioma detectado.
- Título, autor e idioma rellenados a partir del PDF y editables.
- Portada: la primera página del PDF o una imagen tuya.
- Conserva capítulos (el índice del PDF pasa a ser la tabla de contenidos),
  títulos e imágenes; quita encabezados y pies de página repetidos.
- OCR opcional con OCRmyPDF para PDF escaneados (requiere Calibre 9.20 o posterior).
- Progreso por fases con el tiempo transcurrido, cancelación y registro de Calibre.
- Elección de la carpeta y del nombre del EPUB; nunca deja archivos a medias ni
  sobrescribe uno existente sin preguntar.
- Abre el libro en Foliate al terminar (se puede desactivar).
- Modo oscuro, colores de acento y diseño adaptable de GNOME.
- Herramienta de línea de órdenes `bookforge-cli` con el mismo motor.

## Requisitos en CachyOS

Todo está en los repositorios oficiales salvo OCRmyPDF, que está en AUR. `git`
y `base-devel` sirven para descargar BookForge y construir su paquete:

```bash
sudo pacman -S --needed git base-devel python python-gobject gtk4 libadwaita calibre poppler foliate
```

Para reconocer texto en PDF escaneados (opcional):

```bash
sudo pacman -S --needed tesseract tesseract-data-spa tesseract-data-eng
```

```bash
paru -S ocrmypdf
```

| Componente | Versión mínima | En CachyOS (dic. 2026) |
|---|---|---|
| Python | 3.11 | 3.14 |
| GTK | 4.10 | 4.24 |
| libadwaita | 1.6 | 1.10 |
| Calibre | cualquier 8.x/9.x; **9.20 recomendada** | 9.19 |
| Poppler | la que exige Calibre | 26.11 |

Calibre 9.20 añade dos cosas que BookForge aprovecha en cuanto se instala: la
lectura de la capa de texto que crea el OCR y el motor `images` (cada página
como imagen, útil para cómics y escaneados). Con 9.19 todo lo demás funciona;
el OCR aparece como «necesita Calibre 9.20».

También se detectan el Calibre oficial instalado en `/opt/calibre` y el
Flatpak de Flathub. Si tienes Calibre en otro sitio, indica la ruta de
`ebook-convert` en Preferencias.

## Instalación

### 1. Descargar

```bash
git clone https://github.com/Mikh01829/bookforge.git
```

Se crea la carpeta `bookforge` en el directorio en el que estés (al abrir una
terminal, tu carpeta personal).

### 2. Instalar como paquete de pacman (recomendado)

```bash
cd bookforge/packaging/arch && makepkg -si
```

`makepkg` construye el paquete a partir de la copia descargada: instala lo que
falte para construirlo, pasa las pruebas y te pide la contraseña para
instalarlo con pacman. Después BookForge aparece en Actividades con su icono, y
en la terminal tienes `bookforge` y `bookforge-cli`.

### 3. Comprobar las herramientas

```bash
bookforge-cli doctor
```

Indica si encuentra Calibre (y qué versión), las utilidades de Poppler y
OCRmyPDF, y cómo instalar lo que falte.

### Actualizar

Desde la carpeta `bookforge`, descarga los cambios y vuelve a construir el
paquete:

```bash
git pull
```

```bash
cd packaging/arch && makepkg -sif
```

La `-f` obliga a construirlo de nuevo: sin ella, `makepkg` reinstalaría el
paquete que ya había construido.

### Desinstalar

```bash
sudo pacman -R bookforge
```

### Desde el código fuente, sin instalar

```bash
make run
```

Equivale a `PYTHONPATH=src python -m bookforge`. Usa el Python del sistema,
que ya tiene `python-gobject`. No hace falta `pip` (en CachyOS, `pip install`
fuera de un entorno virtual está bloqueado por PEP 668).

## Uso

1. Abre BookForge y elige un PDF (o arrástralo a la ventana).
2. Revisa el diagnóstico. Si dice «No apto», lee el motivo: casi siempre es un
   escaneado que necesita OCR.
3. Ajusta título, autor, idioma y portada, y elige dónde guardar el EPUB.
4. Pulsa **Convertir a EPUB**. Puedes cancelar en cualquier momento.
5. Al terminar, el libro se abre en Foliate (si lo dejaste activado), o puedes
   abrirlo o mostrarlo en su carpeta desde la página del resultado.

Las opciones de **Contenido** permiten aplicar OCR, quitar imágenes, conservar
encabezados y pies de página y, en «Opciones avanzadas», elegir el motor de
Calibre, la corrección heurística y la versión de EPUB.

Atajos: <kbd>Ctrl</kbd>+<kbd>O</kbd> abrir, <kbd>Ctrl</kbd>+<kbd>,</kbd>
preferencias, <kbd>Ctrl</kbd>+<kbd>W</kbd> cerrar la ventana,
<kbd>Ctrl</kbd>+<kbd>Q</kbd> salir.

### Línea de órdenes

`bookforge-cli` usa el mismo análisis y el mismo proceso de conversión que la
aplicación. Desde el código fuente, sustitúyelo por
`PYTHONPATH=src python -m bookforge.cli`.

Comprobar qué herramientas encuentra:

```bash
bookforge-cli doctor
```

Diagnosticar un PDF (con `--json` para usarlo desde otros programas):

```bash
bookforge-cli analyze libro.pdf
```

Convertir:

```bash
bookforge-cli convert libro.pdf -o ~/Libros/ --title "El título" --author "Ana Pérez & Luis Gil"
```

Convertir un escaneado aplicando OCR:

```bash
bookforge-cli convert escaneado.pdf --ocr --language es
```

Otras opciones: `--cover IMAGEN`, `--engine {auto,calibre,pdftohtml,images}`,
`--no-images`, `--keep-headers`, `--heuristics`, `--epub-version {2,3}`,
`--force` (reemplazar) y `-v` (mostrar el registro de Calibre). Códigos de
salida: 0 bien, 1 error, 2 uso incorrecto, 130 cancelado con Ctrl+C.

## Qué PDF se convierten bien

| PDF | Resultado esperado |
|---|---|
| Libro o documento creado digitalmente (Word, LaTeX, InDesign…) | Bueno: texto fluido, capítulos e imágenes |
| Con algunas páginas escaneadas o de solo imagen | Bueno, con esas páginas como imagen |
| Escaneado al que ya se aplicó OCR | Bueno con Calibre 9.20; con versiones anteriores sale texto desordenado o páginas vacías |
| Escaneado sin texto | Necesita OCR; sin él, el EPUB no tendrá texto |
| Cómic, revista, diapositivas | Mejor con el motor «images» (Calibre 9.20) |
| Varias columnas, tablas complejas, fórmulas | Limitado: es una limitación de la conversión de PDF en general |
| Protegido con contraseña | No se puede convertir; quita antes la contraseña |

## Solución de problemas

- **«No se encontró Calibre»**: instala `calibre` o indica la ruta de
  `ebook-convert` en Preferencias. Comprueba qué detecta BookForge con
  `bookforge-cli doctor`.
- **El OCR aparece desactivado**: hace falta OCRmyPDF (`paru -S ocrmypdf`), los
  datos de Tesseract del idioma del libro (`tesseract-data-spa`, …) y
  Calibre 9.20 o posterior.
- **No se abre en Foliate**: instala `foliate` (o su Flatpak). Si no está,
  BookForge abre el libro con la aplicación predeterminada para EPUB.
- **Calibre en Flatpak no encuentra el archivo**: el sandbox de Flatpak solo ve
  algunas carpetas. Guarda el PDF y el EPUB dentro de tu carpeta personal.
- **La conversión falla**: en la página del error, «Ver detalles» muestra el
  registro completo de Calibre y permite copiarlo.
- **Más información en la terminal**: ejecuta `bookforge --debug` (o define
  `BOOKFORGE_DEBUG=1`).

La configuración se guarda en `~/.config/bookforge/settings.json`; los archivos
temporales, en `~/.cache/bookforge/` (se borran solos).

## Desarrollo

```bash
make help
```

| Orden | Qué hace |
|---|---|
| `make run` | Abre la aplicación desde el código fuente |
| `make test` | Pruebas unitarias (no necesitan Calibre ni Poppler) |
| `make test-all` | Todas las pruebas; las de integración usan el Calibre y el Poppler instalados |
| `make lint` / `make format` | Estilo con ruff |
| `make typecheck` | Tipos con mypy, incluido el uso de GTK y libadwaita |
| `make check` | Todo lo anterior |
| `make package` | Construye e instala el paquete de pacman |

Herramientas de desarrollo en CachyOS:

```bash
sudo pacman -S --needed python-pytest ruff mypy
```

Para que mypy compruebe la API de GTK hacen falta los stubs de PyGObject, que
no están en los repositorios oficiales. Instálalos en un entorno virtual que
vea los paquetes del sistema (así sigue encontrando `python-gobject`):

```bash
python -m venv --system-site-packages .venv && .venv/bin/pip install pygobject-stubs mypy ruff pytest
```

Si existe `.venv`, `make test`, `make lint` y `make typecheck` usan sus
herramientas sin necesidad de activarlo; `make run` y `make package` usan
siempre el Python del sistema.

Estructura:

```
src/bookforge/
├── core/            Python puro, sin GTK: se prueba en cualquier sistema
│   ├── calibre.py      localización, versión, capacidades y orden de ebook-convert
│   ├── pdf/            análisis con Poppler y diagnóstico
│   ├── pipeline.py     trabajo de conversión: OCR → portada → Calibre
│   └── …               progreso, procesos, nombres, idioma, configuración
├── integrations/    Foliate (Gio)
├── ui/              GTK 4 + libadwaita: ventana, páginas, preferencias
├── cli.py           bookforge-cli
└── main.py          punto de entrada de la aplicación
data/                lanzador .desktop, metainfo e iconos
packaging/arch/      PKGBUILD para CachyOS/Arch
docs/                arquitectura y etapas del proyecto
tests/               pruebas, PDF sintéticos y herramientas simuladas
```

Documentación técnica:

- [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md): análisis previo de
  arquitectura, dependencias y compatibilidad con CachyOS, y decisiones de
  diseño.
- [docs/ETAPAS.md](docs/ETAPAS.md): etapas del desarrollo y su estado.

## Licencia

BookForge es software libre bajo la licencia GPL-3.0-or-later. Consulta
[LICENSE](LICENSE).
