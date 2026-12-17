"""FASE 1, con VPN: todas las lecturas de SAP de una ejecución.

Una sola sesión de VPN para todos los trabajos, una conexión de HANA por
empresa, y la VPN abajo en `finally`. Aquí no se escribe ningún CSV ni se
llama a la API: eso es la fase 2 (envio.py), con la VPN ya abajo.

Un error dentro de un trabajo hace fallar solo ese trabajo; un error al
conectar a HANA, solo los trabajos de esa empresa; un error de la VPN, todos.
Los mensajes de error no llevan valores de SAP: van a la API (/fallar) y al
correo de TI (contrato §4.4). Las partes de TESORERIA se leen, se preparan y se
cuentan detrás de la barrera de tesoreria.py (contrato §15.2): sus errores solo
dicen la clase, la parte y la fila. Las llaves de cuentas_bancarias (§15.4) se leen
una vez, antes de subir la VPN; si no se pueden leer, fallan solo esos trabajos, y las
filas crudas de esa parte (con los números de cuenta) se vacían apenas se preparan.
"""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable

import config
import consultas
import esquema
import hana
import tesoreria
import tesoreria_llaves
from config import Config, ConfigError, EmpresaHana
from registro import obtener
from tesoreria_llaves import Llaves
from trabajos import TIPOS_CON_CONTEO, Trabajo
from vpn import RobotVPN, VpnError

log = obtener("extraccion")

Extra = Callable[[Any, str], None]


@dataclass
class Resultado:
    trabajo: Trabajo
    columnas: dict[str, list[str]] = field(default_factory=dict)  # nombres del contrato
    filas: dict[str, list[list[Any]]] = field(default_factory=dict)  # ya serializadas
    conteo_sap: dict[str, int] | None = None  # solo en una corrida completa o historico
    extraida_en: str = ""  # hora de Bogotá con zona, al terminar la última consulta
    # Solo VENTAS y PRODUCCION: primer día de la ventana (AAAA-MM-DD), calculado por HANA
    # (contrato §10.1 y §12).
    # Si la extracción falla, queda el último que dio HANA: con él se abre y se falla la
    # corrida; sin él (la VPN o la conexión fallaron antes) la corrida no se puede abrir.
    ventana_desde: str | None = None
    error: str | None = None
    etapa: str | None = None

    def fallar(self, etapa: str, error: str) -> None:
        self.etapa = etapa
        self.error = error
        self.columnas, self.filas, self.conteo_sap = {}, {}, None


class FalloTrabajo(RuntimeError):
    def __init__(self, etapa: str, mensaje: str) -> None:
        super().__init__(mensaje)
        self.etapa = etapa


INTENTOS_VENTANA = 2  # la extracción con ventana se repite una vez si la ventana cambió


def leer_ventana(conn: Any, empresa: str) -> str:
    """Primer día de la ventana según HANA, en esta conexión (contrato §10.1 y §12).

    Nunca se calcula con el reloj del PC: la consulta filtra con CURRENT_DATE del
    servidor HANA y la ventana debe ser exactamente esa.
    """
    _, filas = hana.ejecutar(conn, consultas.SQL_VENTANA, f"{empresa} ventana")
    if len(filas) != 1 or len(filas[0]) != 1:
        raise hana.HanaError(
            f"La consulta de la ventana de {empresa} debía devolver una fila con una "
            f"columna y devolvió {len(filas)} filas."
        )
    dia = esquema.serializar(filas[0][0], esquema.FECHA, "ventana_desde")
    if dia is None:
        raise esquema.ValorInvalido(f"La ventana de {empresa} llegó vacía de HANA.")
    return dia


def revisar_ventana(
    parte: esquema.Parte, filas: list[list[Any]], ventana_desde: str, ventana_hasta: str | None = None
) -> None:
    """Falla si alguna fila trae su columna de ventana anterior a ventana_desde o, en el
    histórico de VENTAS, posterior a ventana_hasta.

    La API rechazaría el lote (contrato §10.1, §10.4 y §12); se corta antes de abrir la
    corrida. Una parte sin ventana (los maestros de PRODUCCION) no se revisa. Las fechas
    ya están serializadas (AAAA-MM-DD), así que se comparan como texto.
    """
    if not parte.columna_ventana:
        return
    posicion = parte.nombres.index(parte.columna_ventana)
    antes = sum(1 for fila in filas if fila[posicion] < ventana_desde)
    if antes:
        raise FalloTrabajo(
            "VALIDACION",
            f"Parte {parte.nombre}: {antes} filas con {parte.columna_ventana} anterior a "
            f"ventana_desde {ventana_desde}; la API las rechazaría.",
        )
    despues = 0 if ventana_hasta is None else sum(1 for fila in filas if fila[posicion] > ventana_hasta)
    if despues:
        raise FalloTrabajo(
            "VALIDACION",
            f"Parte {parte.nombre}: {despues} filas con {parte.columna_ventana} posterior a "
            f"ventana_hasta {ventana_hasta}; la API las rechazaría.",
        )


_RE_LLAVES = re.compile(r"^(Parte \w+: \d+ llaves repetidas \([^)]*\))")
_RE_TABLA = re.compile(r"^Consulta '([^']*)': HANA no encuentra una tabla")
_RE_ETIQUETA = re.compile(r"^(.*?'[^']*'): ")
_RE_CONEXION = re.compile(r"^(No se pudo conectar a HANA \(\w+\) tras \d+ intentos): ")
_VER_LOG = "revisa robot/logs/robot.log."


def _hana_seguro(texto: str) -> str:
    """Corta el texto del driver de un HanaError: puede citar valores de SAP.

    Queda solo el prefijo propio (la etiqueta de la consulta o la empresa); el
    texto completo sigue en el log local.
    """
    m = _RE_TABLA.match(texto)
    if m:
        return (f"Consulta '{m.group(1)}': HANA no encuentra una tabla; revisa "
                "HANA_SGX_SCHEMA / HANA_SDC_SCHEMA y robot/logs/robot.log.")
    m = _RE_ETIQUETA.match(texto) or _RE_CONEXION.match(texto)
    if m:
        return f"{m.group(1)}; {_VER_LOG}"
    return texto


def mensaje_seguro(exc: BaseException) -> str:
    """Texto del error sin valores de SAP: parte, columna, fila y texto propio."""
    if isinstance(exc, esquema.LlaveRepetida):
        m = _RE_LLAVES.match(str(exc))
        return m.group(1) if m else "Hay llaves repetidas."
    if isinstance(exc, esquema.ValorInvalido):
        # serializar() termina el mensaje con " (tipo valor)": se quita el valor.
        return str(exc).split(" (", 1)[0]
    if isinstance(exc, hana.HanaError):
        return _hana_seguro(str(exc).strip())
    if isinstance(exc, (esquema.ColumnasInesperadas, VpnError, FalloTrabajo, ConfigError,
                        tesoreria.ErrorTesoreria)):
        return str(exc).strip()
    return f"Error inesperado ({type(exc).__name__}); revisa robot/logs/robot.log."


def _etapa(exc: BaseException) -> str:
    if isinstance(exc, (FalloTrabajo, tesoreria.ErrorTesoreria)):
        return exc.etapa
    if isinstance(exc, ConfigError):
        return "CONFIGURACION"
    if isinstance(exc, (esquema.LlaveRepetida, esquema.ValorInvalido, esquema.ColumnasInesperadas)):
        return "VALIDACION"
    if isinstance(exc, hana.HanaError):
        return "HANA"
    return "EXTRACCION"


def _leer(conn: Any, esquema_db: str, empresa: str, parte: esquema.Parte, sql: str,
          params: list[Any] | None = None) -> tuple[list[str], list[tuple]]:
    return hana.ejecutar(conn, sql, f"{empresa} {parte.nombre}", esquema_db, params)


def _hijas(conn: Any, esquema_db: str, trabajo: Trabajo, parte: esquema.Parte, sql: str,
           codigos: list[str]) -> tuple[list[str] | None, list[tuple]]:
    """Direcciones o contactos de los socios extraídos en este trabajo (contrato §5.1)."""
    if not codigos:
        return None, []
    socios = [p for p in trabajo.partes if p in esquema.SOCIOS]
    if all(trabajo.partes[p] == "todo" for p in socios):
        # Todos los socios vinieron completos: una sola consulta y el filtro en Python.
        columnas, datos = _leer(conn, esquema_db, trabajo.empresa, parte, sql)
        [posicion] = esquema.indices(columnas, [c for c in parte.columnas if c.nombre == "codigo_socio"])
        enviados = set(codigos)
        return columnas, [
            f for f in datos if esquema.serializar(f[posicion], esquema.TEXTO) in enviados
        ]
    columnas: list[str] | None = None
    filas: list[tuple] = []
    for trozo in consultas.trozos(codigos):
        columnas, datos = _leer(
            conn, esquema_db, trabajo.empresa, parte, consultas.sql_por_socios(sql, len(trozo)), trozo
        )
        filas.extend(datos)
    return columnas, filas


def resultado_fallido(trabajo: Trabajo, exc: BaseException) -> Resultado:
    """Resultado de un trabajo que ya se sabe que falla, sin consultar HANA (envio lo reporta)."""
    r = Resultado(trabajo)
    r.fallar(_etapa(exc), mensaje_seguro(exc))
    return r


def _extraer_trabajo(conn: Any, empresa_cfg: EmpresaHana, r: Resultado, ahora: Callable[[], datetime],
                     llaves: Llaves | None = None) -> None:
    t = r.trabajo
    if t.ventana_fija:
        _extraer_con_ventana_fija(conn, empresa_cfg, r)
    elif t.conjunto in esquema.CONJUNTOS_CON_VENTANA:
        _extraer_en_ventana(conn, empresa_cfg, r)
    else:
        _extraer_partes(conn, empresa_cfg, r, llaves=llaves, ahora=ahora)
    r.extraida_en = ahora().isoformat(timespec="seconds")
    log.info(
        "%s extraído: %s%s%s.", t.nombre,
        ", ".join(f"{p} {len(f)}" for p, f in r.filas.items()),
        f"; ventana desde {r.ventana_desde}" if r.ventana_desde else "",
        f" hasta {t.ventana_hasta}" if t.ventana_hasta else "",
    )


def _extraer_en_ventana(conn: Any, empresa_cfg: EmpresaHana, r: Resultado) -> None:
    """VENTAS y PRODUCCION: la ventana se pide a HANA antes y después de las consultas
    (contrato §10.1 y §12).

    Si cambió (la extracción cruzó la medianoche del servidor HANA), se repite la
    extracción una vez; si vuelve a cambiar, el trabajo falla. El conteo de la
    completa va dentro, en la misma conexión, así que cuenta la misma ventana.
    """
    t = r.trabajo
    for intento in range(1, INTENTOS_VENTANA + 1):
        antes = r.ventana_desde = leer_ventana(conn, t.empresa)
        _extraer_partes(conn, empresa_cfg, r)
        despues = r.ventana_desde = leer_ventana(conn, t.empresa)
        if antes == despues:
            break
        log.warning(
            "%s: la ventana cambió de %s a %s durante la extracción (cruzó la medianoche); "
            "intento %d de %d.", t.nombre, antes, despues, intento, INTENTOS_VENTANA,
        )
    else:
        raise FalloTrabajo(
            "VALIDACION",
            f"La ventana de {t.nombre} cambió durante la extracción en {INTENTOS_VENTANA} intentos "
            f"(la última vez de {antes} a {despues}); no se envía.",
        )
    for nombre in t.partes:
        revisar_ventana(esquema.PARTES[nombre], r.filas[nombre], despues)


def _extraer_con_ventana_fija(conn: Any, empresa_cfg: EmpresaHana, r: Resultado) -> None:
    """Carga inicial de PRODUCCION e histórico de VENTAS: la ventana es la pedida, no la de HANA.

    Las consultas llevan esa fecha en vez de la expresión de la ventana
    (consultas.sql_desde_fecha) o, en el histórico, el rango hasta ventana_hasta
    (consultas.sql_rango), así que no hay nada que pedir antes ni después.
    """
    t = r.trabajo
    r.ventana_desde = t.ventana_fija
    _extraer_partes(conn, empresa_cfg, r)
    for nombre in t.partes:
        revisar_ventana(esquema.PARTES[nombre], r.filas[nombre], t.ventana_fija or "", t.ventana_hasta)


def _sql_con_ventana_fija(sql: str, t: Trabajo) -> str:
    if t.ventana_hasta:
        desde = date.fromisoformat(t.ventana_fija or "")
        return consultas.sql_rango(sql, desde, date.fromisoformat(t.ventana_hasta))
    return consultas.sql_desde_fecha(sql, t.ventana_fija or "")


def _extraer_partes(conn: Any, empresa_cfg: EmpresaHana, r: Resultado, *, llaves: Llaves | None = None,
                    ahora: Callable[[], datetime] = config.ahora) -> None:
    t = r.trabajo
    esquema_db = empresa_cfg.esquema
    con_conteo = t.tipo in TIPOS_CON_CONTEO
    r.columnas, r.filas = {}, {}
    r.conteo_sap = {} if con_conteo else None
    codigos: list[str] = []  # códigos de los socios extraídos, en orden

    for nombre, modo in t.partes.items():
        parte = esquema.PARTES[nombre]
        sql = consultas.leer_parte(parte, empresa_cfg)
        if t.ventana_fija and parte.columna_ventana:
            sql = _sql_con_ventana_fija(sql, t)
        if parte.conjunto == tesoreria.CONJUNTO:
            contexto = tesoreria.Contexto(t.empresa, llaves, ahora)
            filas = _parte_de_tesoreria(conn, esquema_db, r, parte, sql, con_conteo, contexto)
            _revisar_vacia(t, nombre, modo, filas)
            r.columnas[nombre], r.filas[nombre] = parte.nombres, filas
            continue
        if nombre in esquema.HIJAS_DE_SOCIO:
            columnas, datos = _hijas(conn, esquema_db, t, parte, sql, codigos)
        elif modo == "cambios" and t.desde.get(nombre) is not None:
            desde = consultas.desde_a_parametro(t.desde[nombre])
            columnas, datos = _leer(conn, esquema_db, t.empresa, parte, consultas.sql_cambios(sql), [desde])
        else:
            columnas, datos = _leer(conn, esquema_db, t.empresa, parte, sql)

        filas = esquema.preparar_filas(parte, columnas, datos) if columnas is not None else []
        if con_conteo:
            # COUNT(*) de la misma consulta, en la misma conexión (contrato §4.3).
            r.conteo_sap[nombre] = hana.contar(
                conn, consultas.sql_contar(sql), f"{t.empresa} {nombre} (conteo)"
            )
        _revisar_vacia(t, nombre, modo, filas)
        r.columnas[nombre] = parte.nombres
        r.filas[nombre] = filas
        if nombre in esquema.SOCIOS:
            posicion = parte.nombres.index("codigo")
            vistos = set(codigos)
            for f in filas:
                if f[posicion] not in vistos:
                    vistos.add(f[posicion])
                    codigos.append(f[posicion])


def _revisar_vacia(t: Trabajo, nombre: str, modo: str, filas: list[list[Any]]) -> None:
    """Falla si una parte en modo `todo` llegó sin filas de SAP.

    Un mes del histórico sin ventas no es un error: no se envía (historico.py). Tampoco una
    parte que puede quedar vacía, como saldos_favor (contrato §14.3): se envía sin filas.
    """
    if (modo == "todo" and not filas and t.tipo != "historico"
            and nombre not in esquema.PARTES_QUE_PUEDEN_LLEGAR_VACIAS):
        raise FalloTrabajo(
            "VALIDACION",
            f"La parte {nombre} llegó con 0 filas de SAP; no se envía para no vaciar la tabla.",
        )


def _parte_de_tesoreria(conn: Any, esquema_db: str, r: Resultado, parte: esquema.Parte, sql: str,
                        con_conteo: bool, contexto: tesoreria.Contexto) -> list[list[Any]]:
    """Una parte de TESORERIA (contrato §15): la lectura, la preparación de cada fila y el
    COUNT(*) van detrás de la barrera (tesoreria.proteger), así que un error solo dice la clase,
    la parte y la fila. Siempre en modo `todo`, sin ventana ni filtro de cambios.

    cuentas_bancarias sin llaves falla antes de leer HANA. Sus filas crudas traen los números
    de cuenta (§15.2): la lista se vacía apenas se preparan, también si la preparación falla.
    """
    t = r.trabajo
    if parte.nombre == tesoreria.CUENTAS:
        tesoreria.revisar_contexto(parte, contexto)
    columnas, datos = tesoreria.proteger(
        parte.nombre, lambda: _leer(conn, esquema_db, t.empresa, parte, sql)
    )
    try:
        filas = tesoreria.preparar(parte, columnas, datos, contexto)
    finally:
        datos.clear()
    if con_conteo and r.conteo_sap is not None:
        # COUNT(*) de la misma consulta, en la misma conexión (contrato §15.1).
        etiqueta = f"{t.empresa} {parte.nombre} (conteo)"
        r.conteo_sap[parte.nombre] = tesoreria.proteger(
            parte.nombre, lambda: hana.contar(conn, consultas.sql_contar(sql), etiqueta)
        )
    return filas


Extractor = Callable[[Any, EmpresaHana, Resultado, Callable[[], datetime]], None]


def extraer_resultados(
    conn: Any,
    empresa_cfg: EmpresaHana,
    resultados: list[Resultado],
    ahora: Callable[[], datetime],
    extraer: Extractor = _extraer_trabajo,
    llaves: Llaves | None = None,
) -> None:
    """Extrae cada resultado en esta conexión. Nunca lanza: un error falla solo su resultado.

    `extraer(conn, empresa_cfg, resultado, ahora)` llena un resultado; por defecto, el de
    las corridas de siempre. El complemento de ventas (complemento.py) pasa el suyo.
    `llaves` (las de TESORERIA, ya leídas) le llegan a `extraer` como `llaves=`.
    """
    if llaves is not None:
        extraer = functools.partial(extraer, llaves=llaves)
    for r in resultados:
        try:
            extraer(conn, empresa_cfg, r, ahora)
        except Exception as exc:
            r.fallar(_etapa(exc), mensaje_seguro(exc))
            log.error("Falló la extracción de %s: %s", r.trabajo.nombre, exc)


def _extraer_empresa(
    cfg: Config, empresa: str, resultados: list[Resultado], conectar: Callable[..., Any],
    ahora: Callable[[], datetime], extra: Extra | None, llaves: Llaves | None = None,
) -> None:
    empresa_cfg = cfg.hana.empresas.get(empresa)
    if empresa_cfg is None:
        for r in resultados:
            r.fallar("CONFIGURACION", f"Empresa sin configuración de HANA: {empresa}.")
        return
    try:
        with conectar(cfg.hana, empresa_cfg) as conn:
            extraer_resultados(conn, empresa_cfg, resultados, ahora, llaves=llaves)
            if extra is not None:
                try:
                    extra(conn, empresa)
                except Exception:
                    log.exception("Falló el paso adicional de %s (no afecta las corridas).", empresa)
    except Exception as exc:
        etapa = "HANA" if isinstance(exc, hana.HanaError) else "EXTRACCION"
        for r in resultados:
            if r.error is None and not r.extraida_en:
                r.fallar(etapa, mensaje_seguro(exc))
        log.error("No se pudo leer HANA de %s: %s", empresa, exc)


def sesion(
    cfg: Config,
    empresas: list[str],
    paso: Extra,
    *,
    robot_vpn: Any = None,
    conectar: Callable[..., Any] = hana.conectar,
    sin_vpn: bool = False,
) -> list[tuple[str, str]]:
    """Una sesión de VPN sin trabajos de la API (archivo, catálogo, diagnóstico).

    Sube la VPN, abre una conexión de HANA por empresa, corre `paso(conn, empresa)`
    y baja la VPN en `finally`. `paso` solo lee: escribir es de la fase 2. Devuelve
    los fallos de VPN y de conexión como (etapa, mensaje); los de cada tabla los
    lleva el propio paso.
    """
    fallos: list[tuple[str, str]] = []
    if not empresas:
        return fallos
    robot = None if sin_vpn else (robot_vpn or RobotVPN(cfg.vpn))
    try:
        if robot is None:
            log.info("Se omite la gestión de la VPN (--sin-vpn).")
        else:
            try:
                robot.conectar()
            except VpnError as exc:
                log.error("FALLO en la etapa VPN: %s", exc)
                return [("VPN", mensaje_seguro(exc))]
        for empresa in empresas:
            empresa_cfg = cfg.hana.empresas.get(empresa)
            if empresa_cfg is None:
                fallos.append(("CONFIGURACION", f"Empresa sin configuración de HANA: {empresa}."))
                continue
            try:
                with conectar(cfg.hana, empresa_cfg) as conn:
                    paso(conn, empresa)
            except Exception as exc:
                etapa = "HANA" if isinstance(exc, hana.HanaError) else "EXTRACCION"
                log.error("Falló la lectura de HANA de %s: %s", empresa, exc)
                fallos.append((etapa, f"{empresa}: {mensaje_seguro(exc)}"))
    finally:
        if robot is not None:
            try:
                robot.desconectar()
            except Exception:
                log.exception("Falló al desconectar la VPN (se ignora).")
    return fallos


def llaves_de_tesoreria(fallar: Callable[[str], None]) -> Llaves | None:
    """Las llaves de TESORERIA (tesoreria_llaves.cargar), o None si no se pueden leer: entonces
    `fallar(mensaje)` falla lo que las necesitaba, con un mensaje sin ruta ni bytes. Un error
    que no es ErrorLlaves solo deja su clase: su texto podría traer algo de una llave."""
    mensaje = ""
    try:
        return tesoreria_llaves.cargar()
    except tesoreria_llaves.ErrorLlaves as exc:
        mensaje = str(exc)
    except Exception as exc:
        mensaje = f"Llaves de TESORERIA: error inesperado al leerlas ({type(exc).__name__})."
    log.error("%s", mensaje)
    fallar(mensaje)
    return None


def _llaves_para(resultados: list[Resultado], llaves: Llaves | None) -> Llaves | None:
    """Contrato §15.4: si algún trabajo trae cuentas_bancarias, sus llaves se leen ahora, una
    vez y antes de la VPN. Si no se pueden leer, fallan solo esos trabajos (CONFIGURACION)."""
    con_cuentas = [r for r in resultados if tesoreria.necesita_llaves(r.trabajo)]
    if not con_cuentas or llaves is not None:
        return llaves

    def fallar(mensaje: str) -> None:
        for r in con_cuentas:
            r.fallar("CONFIGURACION", mensaje)

    return llaves_de_tesoreria(fallar)


def extraer(
    cfg: Config,
    trabajos: list[Trabajo],
    *,
    robot_vpn: Any = None,
    conectar: Callable[..., Any] = hana.conectar,
    sin_vpn: bool = False,
    extra: Extra | None = None,
    ahora: Callable[[], datetime] = config.ahora,
    llaves: Llaves | None = None,
) -> list[Resultado]:
    """Extrae todos los trabajos con una sola sesión de VPN. Nunca lanza por un trabajo.

    `extra(conn, empresa)` corre una vez por conexión de empresa después de sus
    trabajos (lo usa el archivo); sus errores quedan en el log. Las llaves de TESORERIA se
    leen antes de la VPN si algún trabajo las necesita (o llegan en `llaves`); si fallan, esos
    trabajos salen fallidos sin tocar SAP y los demás siguen.
    """
    resultados = [Resultado(t) for t in trabajos]
    if not resultados:
        return resultados
    llaves = _llaves_para(resultados, llaves)
    pendientes = [r for r in resultados if r.error is None]
    if not pendientes:
        return resultados

    robot = None if sin_vpn else (robot_vpn or RobotVPN(cfg.vpn))
    try:
        if robot is None:
            log.info("Se omite la gestión de la VPN (--sin-vpn).")
        else:
            try:
                robot.conectar()
            except VpnError as exc:
                log.error("FALLO en la etapa VPN: %s", exc)
                for r in pendientes:
                    r.fallar("VPN", mensaje_seguro(exc))
                return resultados

        por_empresa: dict[str, list[Resultado]] = {}
        for r in pendientes:
            por_empresa.setdefault(r.trabajo.empresa, []).append(r)
        for empresa, grupo in por_empresa.items():
            _extraer_empresa(cfg, empresa, grupo, conectar, ahora, extra, llaves)
    finally:
        if robot is not None:
            try:
                robot.desconectar()
            except Exception:
                log.exception("Falló al desconectar la VPN (se ignora).")
    return resultados
