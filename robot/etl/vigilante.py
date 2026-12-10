"""Vigilante del robot (`run_robot.py --vigilar`): Bases SAP con la completa de hoy.

Lo corre la tarea BasesSAP-Vigilante a las 03:45 y a las 07:00, en este orden:

1. Red: prueba que la API responda por HTTPS, hasta 3 veces con un minuto entre
   intentos. Sin salida a internet no corre nada más: avisa (etapa RED). El panel
   (VIGILANTE_PANEL_URL), si está, se prueba una vez y solo deja un aviso en el log:
   la que decide es la API.
   - VPN pegada (solo con VIGILANTE_REINICIAR_VPN, apagado por defecto): si no hay
     red y la VPN Sophos sigue conectada, fuera de las franjas bloqueadas, la baja
     con sccli, espera 30 segundos y vuelve a probar la red.
2. Completa de hoy: si ya hay una completa buena de hoy (registro propio,
   robot/state/ultima_completa.json), no hace nada. Si no, corre la completa
   una vez, dentro del mismo candado, solo si su fase con VPN (ESTIMADO_COMPLETA)
   cabe antes de la siguiente franja bloqueada; si no cabe, no la corre y avisa
   (etapa COMPLETA): la repara el vigilante siguiente o se corre a mano.
3. Cadena de los otros robots (apagada hasta que se configuren sus variables
   VIGILANTE_IA_* y VIGILANTE_PUBLICADOR_*): con Bases SAP al día, lanza por
   nombre la tarea de «SAP HANA - todo» si sus archivos ia_* están viejos, y
   luego la del publicador del panel si su archivo está viejo o si se acaba de
   relanzar «SAP HANA - todo». Un archivo de ayer solo está viejo desde la hora
   de su robot (VIGILANTE_IA_HORA, VIGILANTE_PUBLICADOR_HORA): antes, su corrida
   de hoy todavía no toca. Una tarea a la vez, esperando a que termine cada una,
   solo si su límite (VIGILANTE_LIMITE_TAREA_MIN) cabe antes de la siguiente
   franja bloqueada, y con el candado del robot tomado y renovado. Si hay que
   esperar el hueco, no la lanza cuando el hueco llega después de la hora de su
   propia corrida, y después de esperar vuelve a juzgar si su archivo sigue viejo
   (su robot pudo correr mientras tanto). --forzar no salta estas esperas ni la
   revisión de la completa de reparación: solo la espera de run_robot al
   arrancar dentro de una franja. Si una tarea
   sigue corriendo al acabarse su límite, el candado no se suelta mientras corra
   (hasta ESPERA_MAXIMA_TRAS_LIMITE más): así nadie sube la VPN debajo de ella.
   Si una falla, no lanza la siguiente (etapa CADENA). Si la completa de
   reparación falló, no corre la cadena: depende de los datos de Bases SAP.
4. Aviso: si algo falla, avisa una sola vez (etapas RED, COMPLETA o CADENA);
   run_robot guarda el estado y manda el correo.

- `guardar_completa()` / `completa_buena_de_hoy()`: registro propio de la última
  completa. `ultima_ejecucion.json` no sirve para esto: lo sobrescribe cada
  revisión de solicitudes.

Este módulo nunca importa run_robot (run_robot lo importa a él).
"""
from __future__ import annotations

import http.client
import json
import socket
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol
from urllib.parse import urlsplit

import bloqueo
import config
from config import Config
from registro import obtener
from tareas import Resultado
from vpn import VpnError

ARCHIVO_COMPLETA = "ultima_completa.json"
INTENTOS_RED = 3
ESPERA_RED_S = 60
ESPERA_VPN_S = 30  # tras bajar la VPN, antes de volver a probar la red
TIMEOUT_RED_S = 15
AGENTE = "bases-sap-robot/1"
# Fase con VPN de la completa de reparación, con holgura: en la nocturna de 12/2026 la VPN
# estuvo arriba de 2 a 3 minutos.
ESTIMADO_COMPLETA = timedelta(minutes=15)
# Con el candado tomado, una espera larga va por tramos y lo renueva entre uno y otro.
TRAMO_ESPERA_S = 600
# Cuánto más se espera, con el candado, a una tarea que sigue corriendo pasado su límite.
ESPERA_MAXIMA_TRAS_LIMITE = timedelta(hours=6)
# Esperas de hueco seguidas antes de rendirse con una tarea (una basta si el reloj avanza).
MAX_ESPERAS_HUECO = 4

log = obtener("vigilante")


# --- Registro de la última completa -----------------------------------------------------


def _ruta_completa() -> Path:
    # config.STATE_DIR se lee al llamar (no al importar) para que las pruebas lo cambien.
    return config.STATE_DIR / ARCHIVO_COMPLETA


def guardar_completa(*, fecha: date, estado: str, empresas: list[str], etapas: list[str]) -> None:
    """Registra cómo terminó la completa del día `fecha` (Bogotá).

    `etapas` son solo los nombres de las etapas que fallaron, sin repetir: nunca
    mensajes ni datos de SAP. Si no se puede escribir, queda un aviso en el log.
    """
    datos = {
        "fecha": fecha.isoformat(),
        "estado": estado,
        "empresas": list(empresas),
        "etapas": list(dict.fromkeys(etapas)),
        "terminada_en": datetime.now(timezone.utc).isoformat(),
    }
    try:
        ruta = _ruta_completa()
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(json.dumps(datos, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        log.warning("No se pudo guardar el registro de la completa.", exc_info=True)


def leer_completa() -> dict[str, Any] | None:
    """El registro de la última completa, o None si no existe o no se puede leer."""
    try:
        datos = json.loads(_ruta_completa().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return datos if isinstance(datos, dict) else None


def completa_buena_de_hoy(hoy: date) -> bool:
    """True solo si la última completa es de `hoy`, terminó OK y trajo todas las empresas."""
    datos = leer_completa()
    if datos is None:
        return False
    empresas = datos.get("empresas")
    if not isinstance(empresas, list) or not all(isinstance(e, str) for e in empresas):
        return False
    return (
        datos.get("estado") == "OK"
        and datos.get("fecha") == hoy.isoformat()
        and set(config.EMPRESAS) <= set(empresas)
    )


def _por_que_no_hay_completa(datos: dict[str, Any] | None, hoy: date) -> str:
    """Motivo corto, para el log, de que no haya una completa buena de hoy."""
    if datos is None:
        return "no hay registro de ninguna completa"
    if datos.get("fecha") != hoy.isoformat():
        return f"la última es del {datos.get('fecha', '?')}"
    if datos.get("estado") != "OK":
        return "la de hoy terminó con fallos"
    return "la de hoy no trajo todas las empresas"


# --- Prueba de la red ---------------------------------------------------------------------


def _abrir(url: str, timeout: float) -> None:
    """HEAD por HTTPS. Una respuesta HTTP de error llega como urllib.error.HTTPError."""
    peticion = urllib.request.Request(url, method="HEAD", headers={"User-Agent": AGENTE})
    with urllib.request.urlopen(peticion, timeout=timeout):
        pass


def probar_url(
    url: str,
    *,
    resolver: Callable[..., Any] = socket.getaddrinfo,
    abrir: Callable[[str, float], None] = _abrir,
    timeout: float = TIMEOUT_RED_S,
) -> str | None:
    """None si el servidor de `url` responde por HTTPS; si no, un motivo corto.

    Primero resuelve el nombre y luego hace un HEAD a la raíz del servidor, en el
    puerto de la URL (443 si no trae): el motivo nunca lleva la ruta ni la consulta
    de la URL. Cualquier respuesta HTTP, aunque sea un error (404, 401, 503), prueba
    que hay salida a internet.
    """
    try:
        partes = urlsplit(url)
        host, puerto = partes.hostname, partes.port
    except ValueError:
        host, puerto = None, None
    if not host:
        return "URL sin servidor: revisa BASES_SAP_API_URL y VIGILANTE_PANEL_URL"
    servidor = f"{host}:{puerto}" if puerto else host
    try:
        resolver(host, puerto or 443)
    except OSError as exc:
        return f"DNS de {host}: {exc}"
    try:
        abrir(f"https://{servidor}/", timeout)
    except urllib.error.HTTPError:
        return None  # el servidor contestó
    except urllib.error.URLError as exc:
        return f"HTTPS de {host}: {exc.reason}"
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return f"HTTPS de {host}: {exc}"
    return None


def probar_red(
    urls: Iterable[str],
    *,
    probar: Callable[[str], str | None] = probar_url,
    dormir: Callable[[float], None] = time.sleep,
    intentos: int = INTENTOS_RED,
    espera: float = ESPERA_RED_S,
) -> list[str]:
    """[] en cuanto todas las URL responden; si no, los motivos del último intento.

    Espera `espera` segundos entre intentos (no después del último).
    """
    urls = list(urls)
    errores: list[str] = []
    for intento in range(1, intentos + 1):
        errores = [motivo for motivo in (probar(url) for url in urls) if motivo is not None]
        if not errores:
            return []
        log.warning("Sin salida a internet (intento %s de %s): %s.", intento, intentos, "; ".join(errores))
        if intento < intentos:
            dormir(espera)
    return errores


# --- VPN pegada -----------------------------------------------------------------------------


def _reiniciar_vpn(
    cfg: Config,
    errores: list[str],
    urls: list[str],
    *,
    fabrica_vpn: Callable[[Any], Any] | None,
    ahora: Callable[[], datetime],
    dormir: Callable[[float], None],
    probar: Callable[[str], str | None],
) -> str | None:
    """Sin salida a internet: si la VPN quedó conectada, la baja y vuelve a probar.

    None si la red volvió; si no, el mensaje del fallo RED. Solo con
    VIGILANTE_REINICIAR_VPN y con la VPN gestionada por el robot (sin --sin-vpn).
    Nunca dentro de una franja bloqueada: ahí el túnel puede ser de otro robot.
    El candado del robot ya está tomado (corre dentro de run_robot._ejecutar).
    """
    mensaje = "Sin salida a internet: " + "; ".join(errores)
    if not cfg.vigilante.reiniciar_vpn or fabrica_vpn is None:
        return mensaje

    robot_vpn = fabrica_vpn(cfg.vpn)
    try:
        conectada = robot_vpn.esta_conectado()
    except VpnError as exc:
        log.warning("No se pudo saber si la VPN está conectada; no se toca: %s", exc)
        conectada = False
    if not conectada:
        log.info("La VPN no está conectada: la falta de red no es por ella.")
        return mensaje

    franja = bloqueo.en_franja(ahora(), cfg.franjas, cfg.margen_franja_min)
    if franja:
        return (f"{mensaje}; la VPN quedó arriba porque estamos en la franja de las {franja}, "
                "en que la pueden estar usando los otros robots")

    log.warning("La VPN sigue conectada y no hay salida a internet: la bajo y vuelvo a probar.")
    try:
        robot_vpn.forzar_desconexion()
    except VpnError as exc:
        return f"{mensaje}; no se pudo bajar la VPN: {exc}"
    dormir(ESPERA_VPN_S)
    errores = probar_red(urls, probar=probar, dormir=dormir)
    if errores:
        return "Sin salida a internet: " + "; ".join(errores) + "; se bajó la VPN y la red no volvió"
    log.info("La red volvió después de bajar la VPN.")
    return None


# --- Esperas con el candado tomado ----------------------------------------------------------


def _esperar_con_candado(segundos: float, *, dormir: Callable[[float], None], renovar: Callable[[], Any]) -> None:
    """Duerme `segundos` por tramos de TRAMO_ESPERA_S, renovando el candado del robot después
    de cada uno: una espera larga no lo deja vencer (bloqueo.Bloqueo, 3 horas). Si `renovar`
    devuelve False (el candado ya no es nuestro o no se pudo escribir), avisa una vez."""
    avisado = False
    while segundos > 0:
        tramo = min(segundos, TRAMO_ESPERA_S)
        dormir(tramo)
        if renovar() is False and not avisado:
            avisado = True
            log.warning("No se pudo renovar el candado del robot mientras espero un hueco entre las franjas "
                        "(ya no es de este proceso o no se pudo escribir).")
        segundos -= tramo


def _proxima(momento: datetime, hora: str) -> datetime:
    """La siguiente vez, desde `momento` (incluido), que el reloj marca `hora` (HH:MM)."""
    horas, minutos = (int(x) for x in hora.split(":"))
    cuando = momento.replace(hour=horas, minute=minutos, second=0, microsecond=0)
    return cuando if cuando >= momento else cuando + timedelta(days=1)


def _nada() -> Any:
    return None


# --- Cadena de los otros robots -----------------------------------------------------------


class Tareas(Protocol):
    """Lo que la cadena necesita de tareas.TareasWindows."""

    def correr(self, nombre: str, limite: timedelta, *, renovar: Callable[[], Any]) -> Resultado: ...

    def esperar_fin(self, nombre: str, maximo: timedelta, *, renovar: Callable[[], Any]) -> Resultado: ...


def _fecha_de(momento: float) -> date:
    return datetime.fromtimestamp(momento, config.BOGOTA).date()


def fecha_ia(carpeta: Path) -> date | None:
    """Día (Bogotá) del archivo ia_* más nuevo de `carpeta`, o None si no hay ninguno."""
    momentos: list[float] = []
    try:
        for ruta in carpeta.glob("ia_*"):
            try:
                momentos.append(ruta.stat().st_mtime)
            except OSError:
                continue  # lo borraron mientras tanto
    except OSError:
        return None
    return _fecha_de(max(momentos)) if momentos else None


def _modificado(ruta: Path) -> float | None:
    """Momento (segundos desde 1970) en que se modificó `ruta`, o None si no se puede leer."""
    try:
        return ruta.stat().st_mtime
    except OSError:
        return None


def fecha_archivo(ruta: Path) -> date | None:
    """Día (Bogotá) en que se modificó `ruta`, o None si no existe o no se puede leer."""
    momento = _modificado(ruta)
    return _fecha_de(momento) if momento is not None else None


def _vieja(fecha: date | None, momento: datetime, hora: str) -> bool:
    """Si el archivo de un robot de la cadena está viejo a `momento` (Bogotá).

    El de hoy nunca. El de ayer, solo desde `hora` (HH:MM), la hora en que ya debería estar
    el de hoy: antes, su corrida de hoy todavía no toca. Uno más viejo, o ninguno, siempre.
    """
    if fecha is None:
        return True
    hoy = momento.date()
    if fecha >= hoy:
        return False
    if fecha < hoy - timedelta(days=1):
        return True
    horas, minutos = (int(x) for x in hora.split(":"))
    return momento.time().replace(tzinfo=None) >= dtime(horas, minutos)


def _de_hoy(fecha: date | None, momento: datetime) -> bool:
    return fecha is not None and fecha >= momento.date()


def _texto_fecha(fecha: date | None) -> str:
    return fecha.isoformat() if fecha is not None else "ninguna"


def _esperar_hueco_de_tarea(
    cfg: Config,
    nombre: str,
    hora: str,
    sigue_vieja: Callable[[datetime], bool],
    *,
    ahora: Callable[[], datetime],
    dormir: Callable[[float], None],
    renovar: Callable[[], Any],
) -> tuple[bool, str | None]:
    """Espera, con el candado, a que el límite de la tarea quepa antes de la siguiente franja
    (como el histórico y la comparación de run_robot). Da (lanzar, fallo).

    Después de cada espera vuelve a mirar la hora y el archivo de la tarea: mientras tanto su
    propio robot pudo correr. No la lanza (lanzar=False, sin fallo) si la espera llegaría a la
    hora en que su propia corrida ya debería haber terminado (`hora`), ni si después de
    esperar su archivo ya está al día. Fallo si ningún hueco del día es tan largo.
    """
    limite = timedelta(minutes=cfg.vigilante.limite_tarea_min)
    for _ in range(MAX_ESPERAS_HUECO):
        momento = ahora()
        try:
            inicio = bloqueo.inicio_hueco(momento, limite, cfg.franjas, cfg.margen_franja_min)
        except ValueError as exc:
            return False, f"La tarea {nombre}: {exc}"
        if inicio <= momento:
            return True, None
        if _proxima(momento, hora) <= inicio:
            log.warning("La tarea %s no cabe antes de la siguiente franja y el primer hueco (%s) llega "
                        "después de su propia corrida (su archivo de hoy va desde las %s): no la lanzo.",
                        nombre, f"{inicio:%H:%M}", hora)
            return False, None
        log.warning("La tarea %s tarda hasta %s minutos y no cabe antes de la siguiente franja: espero hasta "
                    "las %s.", nombre, cfg.vigilante.limite_tarea_min, f"{inicio:%H:%M}")
        _esperar_con_candado((inicio - momento).total_seconds(), dormir=dormir, renovar=renovar)
        if not sigue_vieja(ahora()):
            log.info("Después de la espera, la tarea %s ya está al día: no la lanzo.", nombre)
            return False, None
    return False, f"La tarea {nombre}: después de {MAX_ESPERAS_HUECO} esperas todavía no cabe antes de la siguiente franja"


def _lanzar(
    cfg: Config,
    nombre: str,
    hora: str,
    sigue_vieja: Callable[[datetime], bool],
    *,
    tareas: Tareas,
    ahora: Callable[[], datetime],
    dormir: Callable[[float], None],
    renovar: Callable[[], Any],
) -> tuple[bool, str | None]:
    """Lanza la tarea `nombre` y espera a que termine. Da (lanzada, fallo); fallo None si
    terminó bien o si no hizo falta lanzarla.

    Solo si su límite cabe antes de la siguiente franja bloqueada (los otros robots usan la
    VPN y estos también): si no cabe, se espera el hueco, renovando el candado, y se vuelve a
    juzgar si sigue vieja (_esperar_hueco_de_tarea). Si la tarea sigue corriendo al acabarse
    su límite, el candado no se suelta mientras corra, hasta ESPERA_MAXIMA_TRAS_LIMITE más:
    así ni la revisión de cada minuto ni la nocturna suben la VPN debajo de ella.
    """
    lanzar, fallo = _esperar_hueco_de_tarea(cfg, nombre, hora, sigue_vieja,
                                            ahora=ahora, dormir=dormir, renovar=renovar)
    if not lanzar:
        return False, fallo
    limite = timedelta(minutes=cfg.vigilante.limite_tarea_min)
    log.info("Lanzo la tarea %s.", nombre)
    resultado = tareas.correr(nombre, limite, renovar=renovar)
    if resultado.sigue_corriendo:
        log.warning("%s: mantengo el candado del robot mientras siga corriendo (hasta %s horas más), "
                    "para que nadie suba la VPN debajo de ella.",
                    resultado.motivo, int(ESPERA_MAXIMA_TRAS_LIMITE.total_seconds() // 3600))
        resultado = tareas.esperar_fin(nombre, ESPERA_MAXIMA_TRAS_LIMITE, renovar=renovar)
        if resultado.ok:
            log.warning("La tarea %s terminó bien, pero después de su límite de %s minutos.",
                        nombre, cfg.vigilante.limite_tarea_min)
        elif resultado.sigue_corriendo:
            log.error("%s: suelto el candado del robot.", resultado.motivo)
    return True, resultado.motivo


def correr_cadena(
    cfg: Config,
    *,
    tareas: Tareas,
    ahora: Callable[[], datetime],
    dormir: Callable[[float], None],
    renovar: Callable[[], Any] = _nada,
) -> list[tuple[str, str]]:
    """«SAP HANA - todo» y luego el publicador, si están viejos. Devuelve los fallos (CADENA).

    Bases SAP (el paso 1 de la cadena) ya está al día: es la completa del
    vigilante. Se corre una tarea a la vez, esperando a que termine la anterior,
    y si una falla no se lanza la siguiente. El candado del robot sigue tomado
    todo el tiempo, así que este robot no usa la VPN mientras tanto.
    """
    vig = cfg.vigilante
    ia_lista: float | None = None  # cuándo terminó la tarea de «SAP HANA - todo» que se lanzó

    if vig.ia_carpeta is not None and vig.ia_tarea:
        carpeta = vig.ia_carpeta
        fecha = fecha_ia(carpeta)
        if _vieja(fecha, ahora(), vig.ia_hora):
            log.warning("Los archivos ia_* están viejos (el más nuevo: %s; los de hoy van desde las %s): "
                        "corro la tarea %s.", _texto_fecha(fecha), vig.ia_hora, vig.ia_tarea)
            lanzada, fallo = _lanzar(
                cfg, vig.ia_tarea, vig.ia_hora, lambda m: _vieja(fecha_ia(carpeta), m, vig.ia_hora),
                tareas=tareas, ahora=ahora, dormir=dormir, renovar=renovar,
            )
            if fallo is not None:
                return _fallo_cadena(fallo, siguiente=vig.publicador_tarea if vig.publicador_configurado else "")
            if lanzada:
                fecha = fecha_ia(carpeta)
                if not _de_hoy(fecha, ahora()):
                    return _fallo_cadena(
                        f"La tarea {vig.ia_tarea} terminó, pero no renovó los archivos ia_* "
                        f"(el más nuevo: {_texto_fecha(fecha)})",
                        siguiente=vig.publicador_tarea if vig.publicador_configurado else "",
                    )
                ia_lista = ahora().timestamp()
        else:
            log.info("Los archivos ia_* están al día (%s; los de hoy van desde las %s).",
                     _texto_fecha(fecha), vig.ia_hora)

    if vig.publicador_archivo is not None and vig.publicador_tarea:
        archivo = vig.publicador_archivo
        fecha = fecha_archivo(archivo)
        if ia_lista is not None or _vieja(fecha, ahora(), vig.publicador_hora):
            motivo = ("se renovaron los archivos ia_*" if ia_lista is not None
                      else f"su archivo está viejo ({_texto_fecha(fecha)}; el de hoy va desde las "
                           f"{vig.publicador_hora})")
            log.warning("Corro la tarea %s: %s.", vig.publicador_tarea, motivo)

            def publicador_viejo(momento: datetime) -> bool:
                if ia_lista is not None:
                    # Tiene que publicar los ia_* nuevos: vale si su archivo es de después.
                    cambio = _modificado(archivo)
                    return cambio is None or cambio < ia_lista
                return _vieja(fecha_archivo(archivo), momento, vig.publicador_hora)

            lanzada, fallo = _lanzar(cfg, vig.publicador_tarea, vig.publicador_hora, publicador_viejo,
                                     tareas=tareas, ahora=ahora, dormir=dormir, renovar=renovar)
            if fallo is not None:
                return _fallo_cadena(fallo)
            if not lanzada:
                log.info("La cadena de los otros robots quedó al día.")
                return []
            fecha = fecha_archivo(archivo)
            if not _de_hoy(fecha, ahora()):
                return _fallo_cadena(
                    f"La tarea {vig.publicador_tarea} terminó, pero no renovó su archivo "
                    f"(fecha: {_texto_fecha(fecha)})"
                )
        else:
            log.info("El publicador está al día (%s; el de hoy va desde las %s).",
                     _texto_fecha(fecha), vig.publicador_hora)

    log.info("La cadena de los otros robots quedó al día.")
    return []


def _fallo_cadena(motivo: str, *, siguiente: str = "") -> list[tuple[str, str]]:
    log.error("%s.", motivo)
    if siguiente:
        log.warning("No lanzo la tarea %s.", siguiente)
    return [("CADENA", motivo)]


# --- Vigilante ------------------------------------------------------------------------------


def vigilar(
    cfg: Config,
    *,
    correr_completa: Callable[[], int],
    ahora: Callable[[], datetime],
    dormir: Callable[[float], None],
    probar: Callable[[str], str | None] = probar_url,
    fabrica_vpn: Callable[[Any], Any] | None = None,
    tareas: Tareas | None = None,
    renovar: Callable[[], Any] = _nada,
) -> list[tuple[str, str]]:
    """Red (-> VPN pegada) -> completa de hoy -> cadena -> aviso. Devuelve los fallos (etapa, mensaje).

    `correr_completa()` corre la completa de las dos empresas, sin avisar, y
    devuelve su código de salida. Nunca se corre si ya hay una completa buena de
    hoy: así no hay dos completas buenas el mismo día.

    `fabrica_vpn(cfg.vpn)` da el RobotVPN con que se baja un túnel pegado (solo con
    VIGILANTE_REINICIAR_VPN); None cuando el robot corre con --sin-vpn.

    `tareas` (tareas.TareasWindows) lanza las tareas de la cadena de los otros
    robots; solo se usa si la cadena está configurada y Bases SAP quedó al día.

    `renovar` renueva el candado del robot en las esperas largas (el hueco de la
    cadena y las tareas que corren).
    """
    urls = [cfg.api.url]
    errores = probar_red(urls, probar=probar, dormir=dormir)
    if errores:
        mensaje = _reiniciar_vpn(
            cfg, errores, urls, fabrica_vpn=fabrica_vpn, ahora=ahora, dormir=dormir, probar=probar,
        )
        if mensaje is not None:
            log.error("%s. No se corre la completa.", mensaje)
            return [("RED", mensaje)]
    log.info("Hay salida a internet.")
    if cfg.vigilante.panel_url:
        motivo = probar(cfg.vigilante.panel_url)
        if motivo is not None:
            # La API respondió: el panel caído no es falta de red. Solo queda en el log.
            log.warning("El panel no responde (%s); sigo, porque la API sí responde.", motivo)

    hoy = ahora().date()
    if completa_buena_de_hoy(hoy):
        log.info("Bases SAP está al día: la completa de hoy (%s) terminó bien.", hoy.isoformat())
    else:
        porque = _por_que_no_hay_completa(leer_completa(), hoy)
        no_cabe = _no_cabe_la_completa(cfg, ahora())
        if no_cabe is not None:
            mensaje = (f"Bases SAP no tiene una completa buena de hoy ({porque}), pero no corro la de "
                       f"reparación: {no_cabe}. La corre el vigilante siguiente, o córrela a mano.")
            log.error(mensaje)
            return [("COMPLETA", mensaje)]
        log.warning("Bases SAP no tiene una completa buena de hoy (%s): corro la completa.", porque)
        codigo = correr_completa()
        if codigo == 130:
            raise KeyboardInterrupt  # Ctrl+C durante la completa: se cancela todo, sin aviso
        if codigo != 0:
            datos = leer_completa() or {}
            etapas = datos.get("etapas") if datos.get("fecha") == hoy.isoformat() else None
            detalle = ", ".join(str(e) for e in etapas) if isinstance(etapas, list) and etapas else "sin detalle"
            mensaje = f"La completa de reparación terminó con fallos ({detalle}); el detalle está en el log."
            log.error(mensaje)
            if cfg.vigilante.cadena_configurada:
                log.warning("No corro la cadena de los otros robots: dependen de los datos de Bases SAP.")
            return [("COMPLETA", mensaje)]
        log.info("La completa de reparación terminó bien: Bases SAP quedó al día.")

    if not cfg.vigilante.cadena_configurada:
        return []
    if tareas is None:
        log.warning("La cadena de los otros robots está configurada, pero no hay con qué lanzar sus tareas.")
        return []
    return correr_cadena(cfg, tareas=tareas, ahora=ahora, dormir=dormir, renovar=renovar)


def _no_cabe_la_completa(cfg: Config, momento: datetime) -> str | None:
    """None si la fase con VPN de la completa de reparación (ESTIMADO_COMPLETA) termina antes
    de la siguiente franja bloqueada; si no, por qué no. No espera el hueco: con la red
    recién caída es mejor avisar ya y que la repare el vigilante siguiente."""
    try:
        inicio = bloqueo.inicio_hueco(momento, ESTIMADO_COMPLETA, cfg.franjas, cfg.margen_franja_min)
    except ValueError as exc:
        return str(exc)
    if inicio <= momento:
        return None
    margen = cfg.margen_franja_min
    actual = bloqueo.en_franja(momento, cfg.franjas, margen)
    if actual is not None:
        return f"son las {momento:%H:%M}, dentro de la franja de las {actual} (±{margen} minutos)"
    # Fuera de una franja y sin caber: hay una siguiente (inicio_hueco no la habría saltado).
    siguiente = bloqueo.proxima_franja(momento, cfg.franjas, margen)
    franja = bloqueo.en_franja(siguiente, cfg.franjas, margen) if siguiente else None
    minutos = int(ESTIMADO_COMPLETA.total_seconds() // 60)
    return (f"son las {momento:%H:%M} y su fase con VPN (hasta {minutos} minutos) no cabe antes de "
            f"la franja de las {franja or '?'} (±{margen} minutos)")
