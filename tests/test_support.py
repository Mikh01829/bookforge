"""Progreso, errores, OCR, preferencias y ejecución de procesos."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

from bookforge.core.errors import (
    ToolNotFoundError,
    ToolTimeoutError,
    explain_calibre_failure,
    explain_ocr_failure,
)
from bookforge.core.naming import FilenamePattern
from bookforge.core.ocr import (
    build_ocr_command,
    missing_language_package,
    ocr_languages,
    parse_tesseract_languages,
    tesseract_code,
)
from bookforge.core.process import StreamingProcess, run_tool
from bookforge.core.progress import (
    ProgressEstimator,
    Segment,
    calibre_phase_label,
    calibre_segments,
    parse_calibre_line,
)
from bookforge.core.settings import Settings, SettingsStore
from factories import FIXTURES, ocr_tools

# --------------------------------------------------------------- progreso


@pytest.mark.parametrize(
    ("line", "fraction"),
    [
        ("1% Converting input to HTML...", 0.01),
        ("34% Running transforms on e-book...", 0.34),
        ("\x1b[32m67% Creating EPUB Output...\x1b[0m", 0.67),
        ("  100% Listo", 1.0),
    ],
)
def test_parse_calibre_line(line: str, fraction: float) -> None:
    progress = parse_calibre_line(line)
    assert progress is not None
    assert progress.fraction == pytest.approx(fraction)


@pytest.mark.parametrize("line", ["Output saved to x.epub", "250% raro", "50%", ""])
def test_parse_calibre_line_ignores_other_lines(line: str) -> None:
    assert parse_calibre_line(line) is None


def test_calibre_phase_label() -> None:
    assert calibre_phase_label(0.01).startswith("Leyendo el PDF")
    assert calibre_phase_label(0.34).startswith("Reconstruyendo")
    assert calibre_phase_label(0.67).startswith("Escribiendo")


def test_calibre_segments_cover_range() -> None:
    segments = calibre_segments(0.2, 1.0, 10.0)
    assert segments[0].start == 0.2
    assert segments[-1].end == pytest.approx(1.0)
    assert [round(s.end, 3) for s in segments] == [0.472, 0.736, 1.0]
    assert sum(s.expected_seconds for s in segments) == pytest.approx(10.0)


def test_progress_estimator_creeps_but_never_passes_milestone() -> None:
    estimator = ProgressEstimator([Segment(0.0, 0.5, 2.0), Segment(0.5, 1.0, 2.0)])
    shown = [estimator.tick(0.5) for _ in range(100)]
    assert shown == sorted(shown)  # nunca retrocede
    assert 0.45 < shown[-1] < 0.5  # se acerca al hito sin alcanzarlo
    estimator.report(0.5)
    assert estimator.shown >= 0.5
    assert estimator.tick(0.5) > 0.5
    estimator.report(0.2)  # un avance menor no hace retroceder
    assert estimator.real == 0.5
    estimator.finish()
    assert estimator.tick(1.0) == 1.0


def test_progress_estimator_needs_segments() -> None:
    with pytest.raises(ValueError):
        ProgressEstimator([])


# ----------------------------------------------------------------- errores


def test_explain_calibre_password() -> None:
    log = [
        "Traceback (most recent call last):",
        "calibre.ebooks.pdf.pdftohtml: pdftohtml failed with return code: 1",
        "Command Line Error: Incorrect password",
    ]
    error = explain_calibre_failure(log, 1)
    assert error.message == "El PDF está protegido con contraseña"
    assert "qpdf" in error.hint
    assert "Incorrect password" in error.details


def test_explain_calibre_signal() -> None:
    error = explain_calibre_failure(["1% Converting input to HTML..."], -9)
    assert "señal 9" in error.message


def test_explain_calibre_unknown_uses_last_exception() -> None:
    log = ["Traceback (most recent call last):", '  File "x.py"', "ValueError: algo raro"]
    error = explain_calibre_failure(log, 1)
    assert "ValueError: algo raro" in error.message
    assert explain_calibre_failure(["nada"], 3).message.endswith("(código 3)")


def test_explain_ocr_failure() -> None:
    missing = explain_ocr_failure(["OCR engine does not have language data for: fra"], 3)
    assert missing.message == "Falta el idioma de Tesseract para el OCR"
    encrypted = explain_ocr_failure(["algo"], 8)
    assert "cifrado" in encrypted.message
    generic = explain_ocr_failure(["RuntimeError: boom"], 15)
    assert "RuntimeError: boom" in generic.message


# --------------------------------------------------------------------- OCR


def test_parse_tesseract_languages() -> None:
    text = (FIXTURES / "tesseract_langs.txt").read_text(encoding="utf-8")
    assert parse_tesseract_languages(text) == frozenset({"eng", "spa"})


def test_ocr_language_selection() -> None:
    installed = frozenset({"eng", "spa"})
    assert tesseract_code("es") == "spa"
    assert tesseract_code("pt-BR") == "por"
    assert tesseract_code(None) is None
    assert ocr_languages("es", installed) == ["spa"]
    assert ocr_languages("fr", installed) == ["eng"]
    assert ocr_languages(None, frozenset({"deu"})) == []
    assert ocr_languages("fr", frozenset()) == ["fra"]  # sin lista: se intenta igualmente
    assert missing_language_package("fr", installed) == "tesseract-data-fra"
    assert missing_language_package("es", installed) is None


def test_build_ocr_command() -> None:
    args = build_ocr_command(
        ocr_tools(), source=Path("/a/in.pdf"), output=Path("/b/out.pdf"), languages=["spa", "eng"]
    )
    assert args[:2] == ["ocrmypdf", "--skip-text"]
    assert args[-4:] == ["-l", "spa+eng", "/a/in.pdf", "/b/out.pdf"]
    forced = build_ocr_command(
        ocr_tools(), source=Path("/a/in.pdf"), output=Path("/b/out.pdf"), languages=[], force=True
    )
    assert "--force-ocr" in forced and "-l" not in forced


# ----------------------------------------------------------- preferencias


def test_settings_roundtrip(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    settings = store.load()
    assert settings == Settings()
    settings.output_dir = "/home/ana/Libros"
    settings.epub_version = 2
    settings.filename_pattern = FilenamePattern.AUTHOR_TITLE.value
    store.save(settings)
    assert store.load() == settings
    assert not list(tmp_path.glob(".settings-*"))  # sin temporales


def test_settings_ignore_invalid_values(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "epub_version": 7,
                "keep_images": "sí",
                "window_width": 50,
                "filename_pattern": "raro",
                "heuristics": True,
                "desconocida": 1,
            }
        )
    )
    settings = SettingsStore(path).load()
    assert settings.epub_version == 3
    assert settings.keep_images is True
    assert settings.window_width == 720
    assert settings.filename_pattern == "title"
    assert settings.heuristics is True


@pytest.mark.parametrize("content", ["{roto", "[1, 2]", ""])
def test_settings_corrupt_file(tmp_path: Path, content: str) -> None:
    path = tmp_path / "settings.json"
    path.write_text(content)
    assert SettingsStore(path).load() == Settings()


# ---------------------------------------------------------------- procesos


def test_run_tool() -> None:
    result = run_tool([sys.executable, "-c", "print('hola'); import sys; sys.exit(3)"])
    assert result.stdout.strip() == "hola"
    assert result.returncode == 3 and not result.ok


def test_run_tool_errors() -> None:
    with pytest.raises(ToolNotFoundError):
        run_tool(["/no/existe/programa"], missing_hint="instálalo")
    with pytest.raises(ToolTimeoutError):
        run_tool([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5)


def test_streaming_process_lines() -> None:
    code = "import sys\nfor i in range(3): print(f'{i}%', flush=True)\nsys.stderr.write('fin\\n')"
    lines: list[str] = []
    process = StreamingProcess([sys.executable, "-c", code])
    assert process.run(lines.append) == 0
    assert lines == ["0%", "1%", "2%", "fin"]


def test_streaming_process_terminate_kills_children() -> None:
    # El proceso lanza un hijo que también duerme: ambos deben terminar.
    code = (
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print('listo', flush=True)\n"
        "time.sleep(60)\n"
    )
    process = StreamingProcess([sys.executable, "-c", code], kill_timeout=2)
    started = threading.Event()

    def on_line(line: str) -> None:
        if line == "listo":
            started.set()

    result: list[int] = []
    thread = threading.Thread(target=lambda: result.append(process.run(on_line)))
    begin = time.monotonic()
    thread.start()
    assert started.wait(10)
    process.terminate()
    thread.join(15)
    assert not thread.is_alive()  # la tubería se cerró: también murió el hijo
    assert result[0] < 0
    assert process.terminated
    assert time.monotonic() - begin < 15


def test_streaming_process_terminate_before_run() -> None:
    process = StreamingProcess([sys.executable, "-c", "print('no')"])
    process.terminate()
    lines: list[str] = []
    assert process.run(lines.append) < 0
    assert lines == []
