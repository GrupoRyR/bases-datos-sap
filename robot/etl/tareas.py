"""Tareas programadas de Windows de los otros robots: lanzarlas y esperar a que terminen.

El vigilante las usa para la cadena de los otros robots («SAP HANA - todo» y el
publicador del panel). Solo las lanza por nombre con los cmdlets del módulo
ScheduledTasks de PowerShell; nunca toca sus scripts ni su programación.

    (Get-ScheduledTaskInfo -TaskName '<n>').LastRunTime     -> última corrida, antes de lanzar
    Start-ScheduledTask   -TaskName '<n>'                   -> lanzar
    (Get-ScheduledTask     -TaskName '<n>').State           -> Running / Queued mientras corre
    (Get-ScheduledTaskInfo -TaskName '<n>').LastTaskResult  -> 0 si terminó bien

El resultado solo se acepta si la corrida lanzada de verdad arrancó: se la vio en
Running o Queued, o su LastRunTime cambió desde antes de lanzarla. Si no, el
LastTaskResult todavía es el de la corrida anterior (la tarea puede tardar en arrancar).

Cada vuelta de la espera llama a `renovar` (el candado del robot): una tarea larga no
deja vencer el candado mientras el robot la espera.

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
TIMEOUT_POWERSHELL_S = 120
AVISO_CADA_VUELTAS = 10  # en esperar_fin, una línea del log cada 10 vueltas (5 minutos)


@dataclass(frozen=True)
class Resultado:
    """Cómo terminó la espera de una tarea. `motivo` es None si terminó bien.

    `sigue_corriendo` dice que se acabó el tiempo con la tarea todavía en Running o
    Queued: quien la lanzó no debe soltar lo que la protege (el candado del robot).
    """

    motivo: str | None = None
    sigue_corriendo: bool = False

    @property
    def ok(self) -> bool:
        return self.motivo is None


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

    def _vuelta(self, renovar: Callable[[], Any]) -> None:
        self.dormir(self.intervalo_s)
        renovar()

    def _ultima_corrida(self, tarea: str) -> tuple[str | None, str | None]:
        return self._consultar(
            f"(Get-ScheduledTaskInfo -TaskName {tarea}).LastRunTime.ToUniversalTime().ToString('o')"
        )

    def _resultado(self, nombre: str, tarea: str) -> Resultado:
        resultado, error = self._consultar(f"(Get-ScheduledTaskInfo -TaskName {tarea}).LastTaskResult")
        if error is not None:
            return Resultado(f"No se pudo leer el resultado de la tarea {nombre}: {error}")
        if resultado != "0":
            return Resultado(f"La tarea {nombre} terminó con código {resultado or '?'}")
        log.info("La tarea %s terminó bien.", nombre)
        return Resultado()

    def correr(self, nombre: str, limite: timedelta, *, renovar: Callable[[], Any] = _nada) -> Resultado:
        """Lanza la tarea `nombre` y espera hasta `limite` a que termine.

        Nunca lanza excepciones: un fallo de PowerShell también es un motivo. Si se acaba el
        límite con la tarea corriendo, el resultado lo dice (`sigue_corriendo`): para seguir
        esperándola, esperar_fin().
        """
        tarea = _literal(nombre)
        antes, error = self._ultima_corrida(tarea)
        if error is not None:
            return Resultado(f"No se pudo leer la última corrida de la tarea {nombre}: {error}")
        _, error = self._consultar(f"Start-ScheduledTask -TaskName {tarea}")
        if error is not None:
            return Resultado(f"No se pudo lanzar la tarea {nombre}: {error}")
        log.info("Tarea %s lanzada; espero a que termine.", nombre)

        inicio = self.reloj()
        arranco = False
        while True:
            # Se espera antes de la primera revisión para dar tiempo a que arranque.
            self._vuelta(renovar)
            estado, error = self._consultar(f"(Get-ScheduledTask -TaskName {tarea}).State")
            if error is not None:
                return Resultado(f"No se pudo revisar la tarea {nombre}: {error}")
            if estado in CORRIENDO:
                arranco = True
            elif arranco:
                break
            else:
                # Sin verla correr, solo vale si su última corrida ya es otra: corrió entera
                # entre dos revisiones. Si no, todavía no arranca.
                ultima, error = self._ultima_corrida(tarea)
                if error is not None:
                    return Resultado(f"No se pudo revisar la tarea {nombre}: {error}")
                if ultima != antes:
                    break
            if self.reloj() - inicio >= limite.total_seconds():
                if arranco:
                    return Resultado(
                        f"La tarea {nombre} sigue corriendo después de {_minutos(limite)} minutos",
                        sigue_corriendo=True,
                    )
                return Resultado(f"La tarea {nombre} no arrancó en {_minutos(limite)} minutos")
        return self._resultado(nombre, tarea)

    def esperar_fin(self, nombre: str, maximo: timedelta, *, renovar: Callable[[], Any] = _nada) -> Resultado:
        """Sigue esperando, hasta `maximo` más, a una tarea que correr() dejó corriendo.

        Revisa cada `intervalo_s` (renovando en cada vuelta) y deja una línea en el log cada
        AVISO_CADA_VUELTAS vueltas. Cuando deja de correr, da su resultado.
        """
        tarea = _literal(nombre)
        inicio = self.reloj()
        vueltas = 0
        while True:
            self._vuelta(renovar)
            vueltas += 1
            estado, error = self._consultar(f"(Get-ScheduledTask -TaskName {tarea}).State")
            if error is not None:
                return Resultado(f"No se pudo revisar la tarea {nombre}: {error}")
            if estado not in CORRIENDO:
                return self._resultado(nombre, tarea)
            if self.reloj() - inicio >= maximo.total_seconds():
                return Resultado(
                    f"La tarea {nombre} sigue corriendo después de {_minutos(maximo)} minutos más",
                    sigue_corriendo=True,
                )
            if vueltas % AVISO_CADA_VUELTAS == 0:
                log.warning("La tarea %s sigue corriendo (%s minutos más).", nombre,
                            int((self.reloj() - inicio) // 60))
