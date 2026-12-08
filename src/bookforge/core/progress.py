"""Progreso de la conversión.

``ebook-convert`` imprime líneas ``NN% mensaje`` en tres hitos (1 %, 34 % y
67 %), con mensajes traducidos al idioma de Calibre. Este módulo:

- reconoce esas líneas (:func:`parse_calibre_line`);
- traduce el porcentaje a una fase legible (:func:`calibre_phase_label`);
- suaviza el avance para la interfaz (:class:`ProgressEstimator`): dentro de
  cada fase la barra sigue moviéndose, pero nunca supera el siguiente hito real.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

from bookforge.i18n import _

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_PROGRESS_RE = re.compile(r"^\s*(\d{1,3})%\s+(\S.*)$")

# Hitos de ebook-convert: lectura (1→34 %), transformaciones (34→67 %), salida (67→100 %).
CALIBRE_MILESTONES: tuple[float, ...] = (0.34, 0.67, 1.0)
# Parte aproximada del tiempo total que ocupa cada fase.
_CALIBRE_TIME_SHARES: tuple[float, ...] = (0.55, 0.30, 0.15)


def strip_ansi(text: str) -> str:
    """Quita secuencias de color ANSI."""
    return _ANSI_RE.sub("", text)


@dataclass(frozen=True)
class ProgressLine:
    """Línea de progreso de Calibre ya interpretada."""

    fraction: float  # 0..1 dentro de la conversión de Calibre
    message: str  # mensaje original (puede venir traducido por Calibre)


def parse_calibre_line(line: str) -> ProgressLine | None:
    """Devuelve el progreso si ``line`` es una línea ``NN% mensaje`` de Calibre."""
    match = _PROGRESS_RE.match(strip_ansi(line))
    if not match:
        return None
    percent = int(match.group(1))
    if percent > 100:
        return None
    return ProgressLine(percent / 100.0, match.group(2).strip())


def calibre_phase_label(fraction: float) -> str:
    """Texto de la fase de Calibre correspondiente a ``fraction`` (0..1)."""
    if fraction >= CALIBRE_MILESTONES[1]:
        return _("Escribiendo el archivo EPUB…")
    if fraction >= CALIBRE_MILESTONES[0]:
        return _("Reconstruyendo la estructura: capítulos, estilos e índice…")
    return _("Leyendo el PDF: texto, imágenes e índice…")


@dataclass(frozen=True)
class Segment:
    """Tramo de la barra entre dos hitos reales y su duración esperada."""

    start: float
    end: float
    expected_seconds: float


def calibre_segments(start: float, end: float, expected_seconds: float) -> list[Segment]:
    """Tramos de la fase de Calibre cuando ocupa ``[start, end]`` de la barra total."""
    span = end - start
    segments: list[Segment] = []
    previous = start
    for mark, share in zip(CALIBRE_MILESTONES, _CALIBRE_TIME_SHARES, strict=True):
        segment_end = start + span * mark
        segments.append(Segment(previous, segment_end, max(expected_seconds * share, 0.5)))
        previous = segment_end
    return segments


class ProgressEstimator:
    """Convierte un progreso «a saltos» en uno continuo y honesto.

    - :meth:`report` registra el progreso real (nunca retrocede).
    - :meth:`tick` avanza el valor mostrado hacia el final del tramo actual con
      una curva exponencial: se mueve rápido al principio y se frena al
      acercarse al siguiente hito, que nunca alcanza sin un progreso real.
    """

    _MARGIN = 0.004  # distancia mínima al siguiente hito

    def __init__(self, segments: Sequence[Segment]) -> None:
        if not segments:
            raise ValueError("Se necesita al menos un tramo")
        self._segments = tuple(segments)
        self._real = 0.0
        self._shown = 0.0
        self._finished = False

    @property
    def real(self) -> float:
        return self._real

    @property
    def shown(self) -> float:
        return self._shown

    def report(self, fraction: float) -> None:
        """Registra el progreso real (0..1)."""
        fraction = min(max(fraction, 0.0), 1.0)
        self._real = max(self._real, fraction)
        self._shown = max(self._shown, self._real)

    def tick(self, elapsed: float) -> float:
        """Avanza ``elapsed`` segundos y devuelve el valor que hay que mostrar."""
        if self._finished:
            return 1.0
        segment = self._current_segment()
        cap = max(segment.end - self._MARGIN, self._real)
        if self._shown < cap and elapsed > 0:
            time_constant = max(segment.expected_seconds / 2.0, 0.25)
            self._shown += (cap - self._shown) * (1.0 - math.exp(-elapsed / time_constant))
        return self._shown

    def finish(self) -> None:
        """Marca el trabajo como terminado (la barra se llena)."""
        self._finished = True
        self._real = self._shown = 1.0

    def _current_segment(self) -> Segment:
        for segment in self._segments:
            if self._real < segment.end - 1e-9:
                return segment
        return self._segments[-1]
