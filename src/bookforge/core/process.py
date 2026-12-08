"""Ejecución de programas externos.

- :func:`run_tool`: órdenes cortas cuya salida completa se necesita (Poppler,
  ``--version``...).
- :class:`StreamingProcess`: procesos largos (Calibre, OCRmyPDF) cuya salida se
  lee línea a línea y que se pueden cancelar.
"""

from __future__ import annotations

import logging
import os
import shlex
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from bookforge.core.errors import ToolNotFoundError, ToolTimeoutError
from bookforge.i18n import _

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolResult:
    """Resultado de :func:`run_tool`."""

    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def _not_found(program: str, hint: str) -> ToolNotFoundError:
    return ToolNotFoundError(
        _("No se encontró el programa «{program}»").format(program=Path(program).name),
        hint=hint,
    )


def run_tool(
    args: Sequence[str],
    *,
    timeout: float = 60.0,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    missing_hint: str = "",
) -> ToolResult:
    """Ejecuta ``args`` y devuelve su salida completa (decodificada como UTF-8).

    No lanza excepción si el programa termina con error: hay que revisar
    :attr:`ToolResult.ok`. Sí la lanza si no existe o si supera ``timeout``.
    """
    log.debug("Ejecutando: %s", shlex.join(args))
    try:
        completed = subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except FileNotFoundError as exc:
        raise _not_found(args[0], missing_hint) from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolTimeoutError(
            _("«{program}» tardó más de {seconds} s en responder").format(
                program=Path(args[0]).name, seconds=int(timeout)
            )
        ) from exc
    return ToolResult(tuple(args), completed.returncode, completed.stdout, completed.stderr)


class StreamingProcess:
    """Proceso largo cuya salida (stdout y stderr juntos) se entrega línea a línea.

    El proceso se lanza en una sesión propia (``start_new_session``), así que
    :meth:`terminate` puede detener también a sus hijos (``pdftohtml``,
    ``tesseract``...). Las barras de progreso que reescriben la línea con
    ``\\r`` llegan como líneas separadas gracias a los saltos de línea
    universales del modo texto.
    """

    def __init__(
        self,
        args: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        kill_timeout: float = 5.0,
        missing_hint: str = "",
    ) -> None:
        self.args = list(args)
        self._env = dict(env) if env is not None else None
        self._cwd = cwd
        self._kill_timeout = kill_timeout
        self._missing_hint = missing_hint
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._terminated = False

    @property
    def terminated(self) -> bool:
        """``True`` si se pidió detener el proceso."""
        return self._terminated

    def run(self, on_line: Callable[[str], None]) -> int:
        """Ejecuta el proceso (bloquea) y devuelve su código de salida.

        Un código negativo indica que terminó por una señal (p. ej. al cancelar).
        """
        with self._lock:
            if self._terminated:
                return -int(signal.SIGTERM)
            log.debug("Ejecutando: %s", shlex.join(self.args))
            try:
                self._proc = subprocess.Popen(
                    self.args,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=self._env,
                    cwd=self._cwd,
                    start_new_session=True,
                )
            except FileNotFoundError as exc:
                raise _not_found(self.args[0], self._missing_hint) from exc
            proc = self._proc
        assert proc.stdout is not None
        with proc.stdout:
            for line in proc.stdout:
                on_line(line.rstrip("\r\n"))
        return proc.wait()

    def terminate(self) -> None:
        """Pide al proceso (y a sus hijos) que termine; lo fuerza si no responde.

        Se puede llamar desde cualquier hilo, también antes de :meth:`run`.
        """
        with self._lock:
            self._terminated = True
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        self._send(proc, signal.SIGTERM)
        timer = threading.Timer(self._kill_timeout, self._kill_if_alive, args=(proc,))
        timer.daemon = True
        timer.start()

    def _kill_if_alive(self, proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            log.warning("El proceso %s no terminó a tiempo; se fuerza su cierre", proc.pid)
            self._send(proc, signal.SIGKILL)

    @staticmethod
    def _send(proc: subprocess.Popen[str], sig: signal.Signals) -> None:
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError:
            proc.send_signal(sig)
