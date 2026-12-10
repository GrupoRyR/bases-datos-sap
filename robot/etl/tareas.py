"""Tareas programadas de Windows de los otros robots: lanzarlas y esperar a que terminen.

El vigilante las usa para la cadena de los otros robots («SAP HANA - todo» y el
publicador del panel). Solo las lanza por nombre con los cmdlets del módulo
ScheduledTasks de PowerShell; nunca toca sus scripts ni su programación.

    Get-ScheduledTask -TaskName '<n>'          -> exactamente una tarea con ese nombre
    ... | Start-ScheduledTask                  -> lanzarla
    ... | Get-ScheduledTaskInfo                -> foto: State|LastRunTime|LastTaskResult

La foto lee el estado, la última corrida y el resultado en una sola llamada a
PowerShell: entre dos llamadas la tarea podría arrancar y verse a medias. Si el
nombre se repite en dos carpetas del Programador de tareas, no se lanza ninguna.

Una tarea corre mientras su estado es Running o Queued, o mientras su resultado es
267009 (0x41301, SCHED_S_TASK_RUNNING) o 267045 (0x41325, SCHED_S_TASK_QUEUED): la
foto pudo leer el estado justo antes de que arrancara.

El resultado solo se acepta si la corrida lanzada de verdad arrancó: se la vio
corriendo, o su LastRunTime cambió desde antes de lanzarla. Si no, el LastTaskResult
todavía es el de la corrida anterior (la tarea puede tardar en arrancar).

Cuando no se sabe si la tarea corre (no se pudo revisar después de lanzarla) o se la
vio corriendo al acabarse el tiempo, el resultado lo dice (`sigue_corriendo`): quien la
lanzó no suelta el candado del robot.

Cada vuelta de la espera llama a `renovar` (el candado del robot): una tarea larga no
deja vencer el candado mientras el robot la espera. Si `renovar` devuelve False (el
candado ya no es de este proceso o no se pudo escribir), queda un aviso en el log.

Los nombres del estado (Ready, Running, Queued, Disabled) son los del enum, no se
traducen con el idioma de Windows.
"""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable

from registro import obtener

log = obtener("tareas")

CORRIENDO = frozenset({"Running", "Queued"})
# LastTaskResult mientras corre o espera turno: SCHED_S_TASK_RUNNING y SCHED_S_TASK_QUEUED.
CODIGOS_CORRIENDO = frozenset({"267009", "267045"})
TIMEOUT_POWERSHELL_S = 120
AVISO_CADA_VUELTAS = 10  # en esperar_fin, una línea del log cada 10 vueltas (5 minutos)


@dataclass(frozen=True)
class Resultado:
    """Cómo terminó la espera de una tarea. `motivo` es None si terminó bien.

    `sigue_corriendo` dice que la tarea puede seguir corriendo: se la vio en Running o
    Queued al acabarse el tiempo, o no se pudo saber. Quien la lanzó no debe soltar lo
    que la protege (el candado del robot).
    """

    motivo: str | None = None
    sigue_corriendo: bool = False

    @property
    def ok(self) -> bool:
        return self.motivo is None


@dataclass(frozen=True)
class Foto:
    """Estado, última corrida (UTC, ISO) y último resultado de una tarea, leídos a la vez."""

    estado: str
    ultima: str
    resultado: str

    @property
    def corriendo(self) -> bool:
        return self.estado in CORRIENDO or self.resultado in CODIGOS_CORRIENDO


def _literal(texto: str) -> str:
    """Cadena literal de PowerShell entre comillas simples (una ' se escribe '')."""
    return "'" + texto.replace("'", "''") + "'"


def _corto(texto: str | None) -> str:
    """Primera línea con texto de la salida de error de PowerShell, para los mensajes."""
    for linea in (texto or "").splitlines():
        if linea.strip():
            return linea.strip()[:200]
    return "sin detalle"


def _minutos(tiempo: timedelta) -> int:
    return int(tiempo.total_seconds() // 60)


def _nada() -> Any:
    return None


def _una(tarea: str) -> str:
    """PowerShell que deja en $t la única tarea con ese nombre, o falla si hay otra cantidad."""
    return (
        f"$t = @(Get-ScheduledTask -TaskName {tarea}); "
        "if ($t.Count -ne 1) { throw ('Hay ' + $t.Count + ' tareas con ese nombre en el Programador "
        "de tareas; deja una sola') }; "
    )


def _script_foto(tarea: str) -> str:
    return (
        _una(tarea)
        + "$i = $t[0] | Get-ScheduledTaskInfo; "
        "$u = if ($i.LastRunTime) { $i.LastRunTime.ToUniversalTime().ToString('o') } else { '' }; "
        "'{0}|{1}|{2}' -f $t[0].State, $u, $i.LastTaskResult"
    )


def _script_inicio(tarea: str) -> str:
    return _una(tarea) + "$t[0] | Start-ScheduledTask"


class TareasWindows:
    """Lanza una tarea programada y espera, revisando cada `intervalo_s`, a que termine."""

    def __init__(
        self,
        *,
        ejecutar: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        dormir: Callable[[float], None] = time.sleep,
        reloj: Callable[[], float] = time.monotonic,
        intervalo_s: float = 30,
    ) -> None:
        self.ejecutar = ejecutar
        self.dormir = dormir
        self.reloj = reloj
        self.intervalo_s = intervalo_s

    def _powershell(self, comando: str) -> subprocess.CompletedProcess:
        """Corre un comando de PowerShell sin shell ni ventana; cualquier error sale con código 1."""
        return self.ejecutar(
            [
                "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                f"$ErrorActionPreference = 'Stop'; {comando}",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_POWERSHELL_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def _consultar(self, comando: str) -> tuple[str | None, str | None]:
        """(salida, None) si el comando terminó bien; (None, motivo) si no."""
        try:
            res = self._powershell(comando)
        except (OSError, subprocess.SubprocessError) as exc:
            return None, str(exc) or type(exc).__name__
        if res.returncode != 0:
            return None, _corto(res.stderr)
        return (res.stdout or "").strip(), None

    def _foto(self, tarea: str) -> tuple[Foto | None, str | None]:
        salida, error = self._consultar(_script_foto(tarea))
        if error is not None:
            return None, error
        lineas = [linea for linea in (salida or "").splitlines() if linea.strip()]
        partes = lineas[-1].strip().split("|") if lineas else []
        if len(partes) != 3:
            return None, f"respuesta inesperada de PowerShell: {_corto(salida)}"
        return Foto(*partes), None

    def _vuelta(self, nombre: str, renovar: Callable[[], Any], avisos: list[bool]) -> None:
        """Espera una vuelta y renueva el candado; avisa una vez por espera si no se pudo."""
        self.dormir(self.intervalo_s)
        if renovar() is False and not avisos:
            avisos.append(True)
            log.warning("No se pudo renovar el candado del robot mientras espero la tarea %s "
                        "(ya no es de este proceso o no se pudo escribir).", nombre)

    def _juzgar(self, nombre: str, foto: Foto) -> Resultado:
        if foto.resultado != "0":
            return Resultado(f"La tarea {nombre} terminó con código {foto.resultado or '?'}")
        log.info("La tarea %s terminó bien.", nombre)
        return Resultado()

    def correr(self, nombre: str, limite: timedelta, *, renovar: Callable[[], Any] = _nada) -> Resultado:
        """Lanza la tarea `nombre` y espera hasta `limite` a que termine.

        Nunca lanza excepciones: un fallo de PowerShell también es un motivo. Si se acaba el
        límite con la tarea corriendo, o no se puede saber si corre, el resultado lo dice
        (`sigue_corriendo`): para seguir esperándola, esperar_fin().
        """
        tarea = _literal(nombre)
        antes, error = self._foto(tarea)
        if error is not None or antes is None:
            return Resultado(f"No se pudo leer la última corrida de la tarea {nombre}: {error}")
        _, error = self._consultar(_script_inicio(tarea))
        if error is not None:
            return Resultado(f"No se pudo lanzar la tarea {nombre}: {error}")
        log.info("Tarea %s lanzada; espero a que termine.", nombre)

        inicio = self.reloj()
        avisos: list[bool] = []
        arranco = False
        while True:
            # Se espera antes de la primera revisión para dar tiempo a que arranque.
            self._vuelta(nombre, renovar, avisos)
            foto, error = self._foto(tarea)
            if error is not None or foto is None:
                # Ya se lanzó: sin poder revisarla, puede estar corriendo.
                return Resultado(f"No se pudo revisar la tarea {nombre}: {error}", sigue_corriendo=True)
            if foto.corriendo:
                arranco = True
            elif arranco or foto.ultima != antes.ultima:
                # Terminó después de verla correr, o corrió entera entre dos revisiones.
                return self._juzgar(nombre, foto)
            if self.reloj() - inicio >= limite.total_seconds():
                if arranco:
                    return Resultado(
                        f"La tarea {nombre} sigue corriendo después de {_minutos(limite)} minutos",
                        sigue_corriendo=True,
                    )
                return self._ultima_revision(nombre, tarea, antes, limite, renovar, avisos)

    def _ultima_revision(
        self, nombre: str, tarea: str, antes: Foto, limite: timedelta,
        renovar: Callable[[], Any], avisos: list[bool],
    ) -> Resultado:
        """Una vuelta más antes de dar la tarea por no arrancada: pudo arrancar a última hora."""
        self._vuelta(nombre, renovar, avisos)
        foto, error = self._foto(tarea)
        if error is not None or foto is None:
            return Resultado(f"La tarea {nombre} no arrancó en {_minutos(limite)} minutos y no se pudo "
                             f"revisar otra vez: {error}", sigue_corriendo=True)
        if foto.corriendo:
            return Resultado(f"La tarea {nombre} arrancó tarde, después de {_minutos(limite)} minutos, "
                             "y sigue corriendo", sigue_corriendo=True)
        if foto.ultima != antes.ultima:
            return self._juzgar(nombre, foto)
        return Resultado(f"La tarea {nombre} no arrancó en {_minutos(limite)} minutos")

    def esperar_fin(self, nombre: str, maximo: timedelta, *, renovar: Callable[[], Any] = _nada) -> Resultado:
        """Sigue esperando, hasta `maximo` más, a una tarea que correr() dejó corriendo.

        Revisa cada `intervalo_s` (renovando en cada vuelta) y deja una línea en el log cada
        AVISO_CADA_VUELTAS vueltas. Cuando deja de correr, da su resultado.
        """
        tarea = _literal(nombre)
        inicio = self.reloj()
        avisos: list[bool] = []
        vueltas = 0
        while True:
            self._vuelta(nombre, renovar, avisos)
            vueltas += 1
            foto, error = self._foto(tarea)
            if error is not None or foto is None:
                return Resultado(f"No se pudo revisar la tarea {nombre}: {error}", sigue_corriendo=True)
            if not foto.corriendo:
                return self._juzgar(nombre, foto)
            if self.reloj() - inicio >= maximo.total_seconds():
                return Resultado(
                    f"La tarea {nombre} sigue corriendo después de {_minutos(maximo)} minutos más",
                    sigue_corriendo=True,
                )
            if vueltas % AVISO_CADA_VUELTAS == 0:
                log.warning("La tarea %s sigue corriendo (%s minutos más).", nombre,
                            int((self.reloj() - inicio) // 60))
