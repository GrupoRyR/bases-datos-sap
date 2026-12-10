"""Tareas programadas de los otros robots: se lanzan por nombre y se espera a que terminen."""
from __future__ import annotations

import subprocess
from datetime import timedelta

import pytest

from tareas import Resultado, TareasWindows

UNA_HORA = timedelta(minutes=60)
ANTES = "2026-12-09T10:00:00.0000000Z"   # LastRunTime de la corrida anterior
DESPUES = "2026-12-10T08:45:30.0000000Z"  # LastRunTime de la corrida que se lanzó


def _script(cmdlet: str, nombre: str = "SAP HANA - todo") -> str:
    return f"$ErrorActionPreference = 'Stop'; {cmdlet.format(n=nombre)}"


INICIO = "Start-ScheduledTask -TaskName '{n}'"
ESTADO = "(Get-ScheduledTask -TaskName '{n}').State"
ULTIMA = "(Get-ScheduledTaskInfo -TaskName '{n}').LastRunTime.ToUniversalTime().ToString('o')"
RESULTADO = "(Get-ScheduledTaskInfo -TaskName '{n}').LastTaskResult"


class PowerShellFalso:
    """Reemplaza subprocess.run: anota cada comando y responde según el cmdlet.

    `estados` son las respuestas de `.State` y `ultimas` las de `.LastRunTime`, una por
    consulta (la última se repite).
    """

    def __init__(
        self,
        *,
        estados: list[str] | None = None,
        ultimas: list[str] | None = None,
        resultado: str = "0",
        inicio: tuple[int, str] = (0, ""),
        error: Exception | None = None,
    ) -> None:
        self.estados = list(estados or ["Running", "Ready"])
        self.ultimas = list(ultimas or [ANTES])
        self.resultado = resultado
        self.inicio = inicio
        self.error = error
        self.comandos: list[list[str]] = []
        self.opciones: list[dict] = []

    @staticmethod
    def _siguiente(respuestas: list[str]) -> str:
        return respuestas.pop(0) if len(respuestas) > 1 else respuestas[0]

    def __call__(self, cmd: list[str], **opciones: object) -> subprocess.CompletedProcess:
        self.comandos.append(list(cmd))
        self.opciones.append(opciones)
        if self.error is not None:
            raise self.error
        script = cmd[-1]
        if "Start-ScheduledTask" in script:
            codigo, error = self.inicio
            return subprocess.CompletedProcess(cmd, codigo, "", error)
        if "LastRunTime" in script:
            return subprocess.CompletedProcess(cmd, 0, f"{self._siguiente(self.ultimas)}\r\n", "")
        if "LastTaskResult" in script:
            return subprocess.CompletedProcess(cmd, 0, f"{self.resultado}\r\n", "")
        if "Get-ScheduledTask" in script:
            return subprocess.CompletedProcess(cmd, 0, f"{self._siguiente(self.estados)}\r\n", "")
        raise AssertionError(f"Comando inesperado: {script}")

    def scripts(self) -> list[str]:
        return [c[-1] for c in self.comandos]


class Renovaciones:
    def __init__(self) -> None:
        self.veces = 0

    def __call__(self) -> bool:
        self.veces += 1
        return True


def _tareas(ps: PowerShellFalso, reloj) -> TareasWindows:
    return TareasWindows(ejecutar=ps, dormir=reloj.sleep, reloj=reloj.monotonic)


def test_lanza_la_tarea_espera_a_que_termine_y_lee_su_resultado(reloj):
    ps = PowerShellFalso(estados=["Running", "Queued", "Ready"])
    renovar = Renovaciones()

    assert _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA, renovar=renovar) == Resultado()

    # Antes de lanzarla lee su última corrida; después revisa el estado cada 30 segundos y,
    # como la vio corriendo, acepta el resultado en cuanto deja de correr.
    assert ps.scripts() == [
        _script(ULTIMA), _script(INICIO), _script(ESTADO), _script(ESTADO), _script(ESTADO), _script(RESULTADO),
    ]
    assert reloj.esperas == [30, 30, 30]
    # El candado del robot se renueva en cada vuelta de la espera.
    assert renovar.veces == 3


def test_no_acepta_el_resultado_viejo_si_la_tarea_todavia_no_arranca(reloj):
    # Los primeros 30 segundos la tarea sigue en Ready con la última corrida de antes: su
    # LastTaskResult es el de ayer. Se espera hasta verla correr.
    ps = PowerShellFalso(estados=["Ready", "Ready", "Running", "Ready"], ultimas=[ANTES])

    assert _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA) == Resultado()

    assert ps.scripts() == [
        _script(ULTIMA), _script(INICIO),
        _script(ESTADO), _script(ULTIMA),
        _script(ESTADO), _script(ULTIMA),
        _script(ESTADO), _script(ESTADO), _script(RESULTADO),
    ]


def test_acepta_el_resultado_si_corrio_entera_entre_dos_revisiones(reloj):
    # Nunca se la vio en Running, pero su última corrida ya es posterior al lanzamiento.
    ps = PowerShellFalso(estados=["Ready"], ultimas=[ANTES, DESPUES])

    assert _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA) == Resultado()

    assert ps.scripts()[-1] == _script(RESULTADO)


def test_si_no_arranca_dentro_del_limite_da_el_motivo_sin_leer_el_resultado_viejo(reloj):
    ps = PowerShellFalso(estados=["Ready"], ultimas=[ANTES])

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", timedelta(minutes=5))

    assert resultado == Resultado("La tarea SAP HANA - todo no arrancó en 5 minutos")
    assert sum(reloj.esperas) == 5 * 60
    assert _script(RESULTADO) not in ps.scripts()


def test_corre_powershell_sin_shell_ni_ventana(reloj):
    ps = PowerShellFalso()

    _tareas(ps, reloj).correr("Publicador", UNA_HORA)

    assert ps.comandos[0][:4] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
    assert all("shell" not in opciones for opciones in ps.opciones)
    assert all(opciones["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0) for opciones in ps.opciones)
    assert all(opciones["timeout"] for opciones in ps.opciones)


def test_escapa_las_comillas_del_nombre(reloj):
    ps = PowerShellFalso()

    _tareas(ps, reloj).correr("Robot de l'IA", UNA_HORA)

    assert all("-TaskName 'Robot de l''IA'" in script for script in ps.scripts())


def test_si_no_se_puede_lanzar_da_el_motivo(reloj):
    ps = PowerShellFalso(inicio=(1, "Start-ScheduledTask : No se encuentra la tarea.\r\n   en línea:1\r\n"))

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA)

    assert resultado == Resultado(
        "No se pudo lanzar la tarea SAP HANA - todo: Start-ScheduledTask : No se encuentra la tarea.")
    assert ps.scripts() == [_script(ULTIMA), _script(INICIO)]


def test_si_sigue_corriendo_pasado_el_limite_lo_dice(reloj):
    ps = PowerShellFalso(estados=["Running"])

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", timedelta(minutes=5))

    assert resultado == Resultado("La tarea SAP HANA - todo sigue corriendo después de 5 minutos",
                                  sigue_corriendo=True)
    assert sum(reloj.esperas) == 5 * 60
    assert _script(RESULTADO) not in ps.scripts()


def test_un_resultado_distinto_de_cero_da_el_motivo(reloj):
    ps = PowerShellFalso(resultado="2147942401")

    resultado = _tareas(ps, reloj).correr("Publicador", UNA_HORA)

    assert resultado == Resultado("La tarea Publicador terminó con código 2147942401")


@pytest.mark.parametrize("error", [
    OSError("powershell.exe no existe"),
    subprocess.TimeoutExpired(["powershell.exe"], 60),
])
def test_si_powershell_falla_da_el_motivo_sin_reventar(reloj, error):
    ps = PowerShellFalso(error=error)

    resultado = _tareas(ps, reloj).correr("Publicador", UNA_HORA)

    assert resultado.motivo is not None
    assert resultado.motivo.startswith("No se pudo leer la última corrida de la tarea Publicador: ")
    assert len(ps.comandos) == 1  # sin saber su última corrida no se lanza


def test_si_no_puede_leer_el_estado_da_el_motivo(reloj):
    class SinEstado(PowerShellFalso):
        def __call__(self, cmd, **opciones):
            if "(Get-ScheduledTask " in cmd[-1]:
                self.comandos.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 1, "", "Acceso denegado.")
            return super().__call__(cmd, **opciones)

    resultado = _tareas(SinEstado(), reloj).correr("Publicador", UNA_HORA)

    assert resultado == Resultado("No se pudo revisar la tarea Publicador: Acceso denegado.")


# --- esperar_fin: la tarea siguió corriendo después de su límite -------------------------


def test_esperar_fin_espera_mientras_corre_renueva_y_lee_el_resultado(reloj):
    ps = PowerShellFalso(estados=["Running", "Running", "Ready"])
    renovar = Renovaciones()

    resultado = _tareas(ps, reloj).esperar_fin("SAP HANA - todo", timedelta(hours=6), renovar=renovar)

    assert resultado == Resultado()
    assert ps.scripts() == [_script(ESTADO)] * 3 + [_script(RESULTADO)]
    assert reloj.esperas == [30, 30, 30] and renovar.veces == 3


def test_esperar_fin_da_el_codigo_si_termino_mal(reloj):
    ps = PowerShellFalso(estados=["Ready"], resultado="1")

    resultado = _tareas(ps, reloj).esperar_fin("Publicador", timedelta(hours=6))

    assert resultado == Resultado("La tarea Publicador terminó con código 1")


def test_esperar_fin_se_rinde_pasado_el_maximo(reloj):
    ps = PowerShellFalso(estados=["Running"])

    resultado = _tareas(ps, reloj).esperar_fin("Publicador", timedelta(minutes=10))

    assert resultado == Resultado("La tarea Publicador sigue corriendo después de 10 minutos más",
                                  sigue_corriendo=True)
    assert sum(reloj.esperas) == 10 * 60
