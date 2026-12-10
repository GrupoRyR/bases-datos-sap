"""Tareas programadas de los otros robots: se lanzan por nombre y se espera a que terminen."""
from __future__ import annotations

import logging
import subprocess
from datetime import timedelta

import pytest

from tareas import Resultado, TareasWindows

UNA_HORA = timedelta(minutes=60)
ANTES = "2026-12-09T10:00:00.0000000Z"   # LastRunTime de la corrida anterior
DESPUES = "2026-12-10T08:45:30.0000000Z"  # LastRunTime de la corrida que se lanzó
CORRIENDO = "267009"  # SCHED_S_TASK_RUNNING

# Fotos (State, LastRunTime, LastTaskResult).
QUIETA = ("Ready", ANTES, "0")            # antes de lanzarla: la corrida de ayer, bien
CORRE = ("Running", DESPUES, CORRIENDO)
TERMINO = ("Ready", DESPUES, "0")

FOTO = "foto"
INICIO = "inicio"


class PowerShellFalso:
    """Reemplaza subprocess.run: anota cada comando y responde según lo que pide.

    `fotos` son las respuestas de la foto (estado, última corrida y resultado en una sola
    llamada), una por consulta; la última se repite. La primera es la de antes de lanzar.
    """

    def __init__(
        self,
        *,
        fotos: list[tuple[str, str, str]] | None = None,
        inicio: tuple[int, str] = (0, ""),
        error: Exception | None = None,
    ) -> None:
        self.fotos = list(fotos or [QUIETA, CORRE, TERMINO])
        self.inicio = inicio
        self.error = error
        self.comandos: list[list[str]] = []
        self.opciones: list[dict] = []

    def __call__(self, cmd: list[str], **opciones: object) -> subprocess.CompletedProcess:
        self.comandos.append(list(cmd))
        self.opciones.append(opciones)
        if self.error is not None:
            raise self.error
        script = cmd[-1]
        if "Start-ScheduledTask" in script:
            codigo, error = self.inicio
            return subprocess.CompletedProcess(cmd, codigo, "", error)
        if "Get-ScheduledTaskInfo" in script:
            foto = self.fotos.pop(0) if len(self.fotos) > 1 else self.fotos[0]
            return subprocess.CompletedProcess(cmd, 0, "|".join(foto) + "\r\n", "")
        raise AssertionError(f"Comando inesperado: {script}")

    def pedidos(self) -> list[str]:
        return [INICIO if "Start-ScheduledTask" in c[-1] else FOTO for c in self.comandos]


class Renovaciones:
    def __init__(self, respuesta: bool = True) -> None:
        self.veces = 0
        self.respuesta = respuesta

    def __call__(self) -> bool:
        self.veces += 1
        return self.respuesta


def _tareas(ps: PowerShellFalso, reloj) -> TareasWindows:
    return TareasWindows(ejecutar=ps, dormir=reloj.sleep, reloj=reloj.monotonic)


def test_lanza_la_tarea_espera_a_que_termine_y_lee_su_resultado(reloj):
    ps = PowerShellFalso(fotos=[QUIETA, CORRE, ("Queued", DESPUES, CORRIENDO), TERMINO])
    renovar = Renovaciones()

    assert _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA, renovar=renovar) == Resultado()

    # Antes de lanzarla toma una foto; después, una cada 30 segundos y, como la vio
    # corriendo, acepta el resultado de la foto en que dejó de correr.
    assert ps.pedidos() == [FOTO, INICIO, FOTO, FOTO, FOTO]
    assert reloj.esperas == [30, 30, 30]
    # El candado del robot se renueva en cada vuelta de la espera.
    assert renovar.veces == 3


def test_estado_resultado_y_ultima_corrida_salen_de_una_sola_llamada(reloj):
    ps = PowerShellFalso()

    _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA)

    foto = ps.comandos[0][-1]
    assert "Get-ScheduledTaskInfo" in foto
    assert ".State" in foto and "LastRunTime" in foto and "LastTaskResult" in foto


def test_si_la_foto_la_pilla_arrancando_no_lo_toma_como_fallo(reloj):
    # El estado se leyó justo antes de que arrancara (Ready), pero la última corrida ya es
    # la nueva y el resultado es 267009 (corriendo): sigue esperando, no es un fallo.
    ps = PowerShellFalso(fotos=[QUIETA, ("Ready", DESPUES, CORRIENDO), CORRE, TERMINO])

    assert _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA) == Resultado()
    assert ps.pedidos() == [FOTO, INICIO, FOTO, FOTO, FOTO]


def test_con_267009_al_acabarse_el_limite_sigue_corriendo(reloj):
    ps = PowerShellFalso(fotos=[QUIETA, ("Ready", DESPUES, CORRIENDO)])

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", timedelta(minutes=5))

    assert resultado == Resultado("La tarea SAP HANA - todo sigue corriendo después de 5 minutos",
                                  sigue_corriendo=True)


def test_no_acepta_el_resultado_viejo_si_la_tarea_todavia_no_arranca(reloj):
    # Los primeros 60 segundos la tarea sigue quieta con la corrida de ayer: su resultado 0
    # es el de ayer. Se espera hasta verla correr.
    ps = PowerShellFalso(fotos=[QUIETA, QUIETA, QUIETA, CORRE, ("Ready", DESPUES, "1")])

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA)

    assert resultado == Resultado("La tarea SAP HANA - todo terminó con código 1")
    assert ps.pedidos() == [FOTO, INICIO, FOTO, FOTO, FOTO, FOTO]


def test_acepta_el_resultado_si_corrio_entera_entre_dos_revisiones(reloj):
    # Nunca se la vio corriendo, pero su última corrida ya es posterior al lanzamiento.
    ps = PowerShellFalso(fotos=[QUIETA, TERMINO])

    assert _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA) == Resultado()


def test_si_no_arranca_dentro_del_limite_revisa_una_vez_mas_y_da_el_motivo(reloj):
    ps = PowerShellFalso(fotos=[QUIETA])

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", timedelta(minutes=5))

    assert resultado == Resultado("La tarea SAP HANA - todo no arrancó en 5 minutos")
    # 5 minutos de vueltas y una vuelta más antes de rendirse.
    assert sum(reloj.esperas) == 5 * 60 + 30


def test_si_arranca_en_la_ultima_revision_sigue_corriendo(reloj):
    # 10 vueltas quieta (5 minutos) y arranca justo en la revisión final.
    ps = PowerShellFalso(fotos=[QUIETA] * 11 + [CORRE])

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", timedelta(minutes=5))

    assert resultado == Resultado(
        "La tarea SAP HANA - todo arrancó tarde, después de 5 minutos, y sigue corriendo",
        sigue_corriendo=True)


def test_si_corrio_entera_en_la_ultima_revision_da_su_resultado(reloj):
    ps = PowerShellFalso(fotos=[QUIETA] * 11 + [TERMINO])

    assert _tareas(ps, reloj).correr("SAP HANA - todo", timedelta(minutes=5)) == Resultado()


def test_si_no_puede_hacer_la_ultima_revision_no_se_sabe_y_sigue_corriendo(reloj):
    class FallaAlFinal(PowerShellFalso):
        def __call__(self, cmd, **opciones):
            if len(self.comandos) == 12:  # foto de antes, inicio y 10 vueltas: la última falla
                self.comandos.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 1, "", "Acceso denegado.")
            return super().__call__(cmd, **opciones)

    resultado = _tareas(FallaAlFinal(fotos=[QUIETA]), reloj).correr("SAP HANA - todo", timedelta(minutes=5))

    assert resultado == Resultado(
        "La tarea SAP HANA - todo no arrancó en 5 minutos y no se pudo revisar otra vez: Acceso denegado.",
        sigue_corriendo=True)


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

    assert all("-TaskName 'Robot de l''IA'" in c[-1] for c in ps.comandos)


def test_exige_una_sola_tarea_con_ese_nombre_al_revisar_y_al_lanzar(reloj):
    ps = PowerShellFalso()

    _tareas(ps, reloj).correr("Publicador", UNA_HORA)

    # Sin -TaskPath, el nombre puede estar en dos carpetas: con otra cantidad, falla.
    assert all("$t.Count -ne 1" in c[-1] for c in ps.comandos)
    assert "$t[0] | Start-ScheduledTask" in ps.comandos[1][-1]


def test_si_el_nombre_esta_repetido_no_lanza_nada(reloj):
    class Repetida(PowerShellFalso):
        def __call__(self, cmd, **opciones):
            self.comandos.append(list(cmd))
            return subprocess.CompletedProcess(
                cmd, 1, "", "Hay 2 tareas con ese nombre en el Programador de tareas; deja una sola\r\n")

    repetida = Repetida()
    resultado = _tareas(repetida, reloj).correr("Publicador", UNA_HORA)

    assert resultado == Resultado(
        "No se pudo leer la última corrida de la tarea Publicador: "
        "Hay 2 tareas con ese nombre en el Programador de tareas; deja una sola")
    assert len(repetida.comandos) == 1


def test_si_no_se_puede_lanzar_da_el_motivo(reloj):
    ps = PowerShellFalso(inicio=(1, "Start-ScheduledTask : No se encuentra la tarea.\r\n   en línea:1\r\n"))

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", UNA_HORA)

    assert resultado == Resultado(
        "No se pudo lanzar la tarea SAP HANA - todo: Start-ScheduledTask : No se encuentra la tarea.")
    assert ps.pedidos() == [FOTO, INICIO]


def test_si_sigue_corriendo_pasado_el_limite_lo_dice(reloj):
    ps = PowerShellFalso(fotos=[QUIETA, CORRE])

    resultado = _tareas(ps, reloj).correr("SAP HANA - todo", timedelta(minutes=5))

    assert resultado == Resultado("La tarea SAP HANA - todo sigue corriendo después de 5 minutos",
                                  sigue_corriendo=True)
    assert sum(reloj.esperas) == 5 * 60


def test_un_resultado_distinto_de_cero_da_el_motivo(reloj):
    ps = PowerShellFalso(fotos=[QUIETA, CORRE, ("Ready", DESPUES, "2147942401")])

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
    assert not resultado.sigue_corriendo
    assert len(ps.comandos) == 1  # sin la foto de antes no se lanza


def test_una_respuesta_rara_de_powershell_es_un_motivo(reloj):
    class Rara(PowerShellFalso):
        def __call__(self, cmd, **opciones):
            self.comandos.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, "Ready\r\n", "")

    resultado = _tareas(Rara(), reloj).correr("Publicador", UNA_HORA)

    assert resultado == Resultado(
        "No se pudo leer la última corrida de la tarea Publicador: respuesta inesperada de PowerShell: Ready")


def test_si_no_puede_revisarla_despues_de_lanzarla_puede_seguir_corriendo(reloj):
    class SinFoto(PowerShellFalso):
        def __call__(self, cmd, **opciones):
            if len(self.comandos) >= 2:  # después de la foto de antes y del inicio
                self.comandos.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 1, "", "Acceso denegado.")
            return super().__call__(cmd, **opciones)

    resultado = _tareas(SinFoto(), reloj).correr("Publicador", UNA_HORA)

    assert resultado == Resultado("No se pudo revisar la tarea Publicador: Acceso denegado.", sigue_corriendo=True)


def test_si_falla_la_revision_despues_de_verla_corriendo_sigue_corriendo(reloj):
    # Se la vio en Running y luego PowerShell falla: quien la lanzó no debe soltar el candado.
    class FallaTrasCorrer(PowerShellFalso):
        def __call__(self, cmd, **opciones):
            if len(self.comandos) >= 3:  # foto de antes, inicio y una foto en Running
                self.comandos.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 1, "", "El servicio Programador de tareas no responde.")
            return super().__call__(cmd, **opciones)

    resultado = _tareas(FallaTrasCorrer(fotos=[QUIETA, CORRE]), reloj).correr("Publicador", UNA_HORA)

    assert resultado == Resultado(
        "No se pudo revisar la tarea Publicador: El servicio Programador de tareas no responde.",
        sigue_corriendo=True)


def test_avisa_una_vez_si_no_puede_renovar_el_candado(reloj, caplog):
    ps = PowerShellFalso(fotos=[QUIETA, CORRE, CORRE, CORRE, TERMINO])
    renovar = Renovaciones(respuesta=False)

    with caplog.at_level(logging.WARNING):
        assert _tareas(ps, reloj).correr("Publicador", UNA_HORA, renovar=renovar) == Resultado()

    assert renovar.veces == 4
    avisos = [r for r in caplog.records if "No se pudo renovar el candado del robot" in r.getMessage()]
    assert len(avisos) == 1
    assert "Publicador" in avisos[0].getMessage()


def test_sin_candado_que_renovar_no_avisa(reloj, caplog):
    # El renovar por defecto no devuelve nada (None): no es un fallo.
    with caplog.at_level(logging.WARNING):
        _tareas(PowerShellFalso(), reloj).correr("Publicador", UNA_HORA)

    assert not [r for r in caplog.records if "renovar" in r.getMessage()]


# --- esperar_fin: la tarea siguió corriendo después de su límite -------------------------


def test_esperar_fin_espera_mientras_corre_renueva_y_lee_el_resultado(reloj):
    ps = PowerShellFalso(fotos=[CORRE, CORRE, TERMINO])
    renovar = Renovaciones()

    resultado = _tareas(ps, reloj).esperar_fin("SAP HANA - todo", timedelta(hours=6), renovar=renovar)

    assert resultado == Resultado()
    assert ps.pedidos() == [FOTO] * 3
    assert reloj.esperas == [30, 30, 30] and renovar.veces == 3


def test_esperar_fin_con_267009_sigue_esperando(reloj):
    ps = PowerShellFalso(fotos=[("Ready", DESPUES, CORRIENDO), TERMINO])

    assert _tareas(ps, reloj).esperar_fin("SAP HANA - todo", timedelta(hours=6)) == Resultado()
    assert ps.pedidos() == [FOTO] * 2


def test_esperar_fin_da_el_codigo_si_termino_mal(reloj):
    ps = PowerShellFalso(fotos=[("Ready", DESPUES, "1")])

    resultado = _tareas(ps, reloj).esperar_fin("Publicador", timedelta(hours=6))

    assert resultado == Resultado("La tarea Publicador terminó con código 1")


def test_esperar_fin_se_rinde_pasado_el_maximo(reloj):
    ps = PowerShellFalso(fotos=[CORRE])

    resultado = _tareas(ps, reloj).esperar_fin("Publicador", timedelta(minutes=10))

    assert resultado == Resultado("La tarea Publicador sigue corriendo después de 10 minutos más",
                                  sigue_corriendo=True)
    assert sum(reloj.esperas) == 10 * 60


def test_esperar_fin_sin_poder_revisarla_no_sabe_si_corre(reloj):
    class SinFoto(PowerShellFalso):
        def __call__(self, cmd, **opciones):
            self.comandos.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 1, "", "Acceso denegado.")

    resultado = _tareas(SinFoto(), reloj).esperar_fin("Publicador", timedelta(hours=6))

    assert resultado == Resultado("No se pudo revisar la tarea Publicador: Acceso denegado.", sigue_corriendo=True)
