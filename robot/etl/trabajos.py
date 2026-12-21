"""Trabajos del robot: qué corrida armar para cada empresa y conjunto.

Un Trabajo es una corrida por hacer (contrato §4.1). Sale de las solicitudes
tomadas (§7.3) o de la corrida completa nocturna. Las partes van en el orden
de envío: socios primero, luego direcciones y contactos (dependen de los
socios extraídos), luego el resto; es el orden de esquema.PARTES.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Collection, Iterable

import config
import esquema
from config import BOGOTA, EMPRESAS


class TrabajoInvalido(ValueError):
    """Una solicitud con empresa, conjunto, parte o desde que el contrato no admite."""


@dataclass
class Trabajo:
    empresa: str
    conjunto: str
    tipo: str  # completa | solicitud | historico | complemento (complemento.py)
    partes: dict[str, str]  # parte -> todo | cambios, en orden de envío
    desde: dict[str, str | None] = field(default_factory=dict)
    solicitudes: list[int] = field(default_factory=list)
    fecha_corte: str | None = None  # CONJUNTOS_CON_FECHA_CORTE. VENTAS lleva su ventana_desde, que sale de HANA
    # al extraer (extraccion.Resultado.ventana_desde), no del trabajo.
    # Solo las cargas iniciales de PRODUCCION y COMPRAS y el histórico de VENTAS: el primer día
    # de la ventana, fijado a mano (--desde). Reemplaza al que daría HANA, en la consulta y en
    # ventana_desde.
    ventana_fija: str | None = None
    # Solo el histórico de VENTAS (contrato §10.4): el último día del rango. Con él, la
    # consulta trae de ventana_fija a ventana_hasta (consultas.sql_rango).
    ventana_hasta: str | None = None

    @property
    def nombre(self) -> str:
        return f"{self.conjunto} {self.empresa}"


_ORDEN = list(esquema.PARTES)

# Conjuntos que llevan fecha_corte: en la completa nocturna, ayer (la fecha de la foto diaria);
# en una solicitud, hoy. CARTERA (contrato §6) y CUENTAS_POR_PAGAR, «como CARTERA» (§14.3).
CONJUNTOS_CON_FECHA_CORTE = ("CARTERA", "CUENTAS_POR_PAGAR")
# Conjuntos que la nocturna lleva solo con su interruptor encendido (config.INTERRUPTORES y
# config.ENCENDIDO_POR_DEFECTO).
CONJUNTOS_CON_INTERRUPTOR = tuple(config.INTERRUPTORES)
# Conjuntos que, con su interruptor apagado, el robot no conoce: una solicitud suya es inválida
# como la de un conjunto desconocido. TESORERIA (contrato §15.1); CUENTAS_POR_PAGAR no: sus
# solicitudes corren aunque esté apagado.
CONJUNTOS_SOLO_ENCENDIDOS = ("TESORERIA",)

# Contrato §4.3: las corridas que cierran con el COUNT(*) de SAP (conteo_sap). La forma de
# la corrida complemento (§10.5) está en complemento.py.
TIPOS_CON_CONTEO = ("completa", "historico", "complemento")

# Contrato §12: la API acepta ventana_desde de PRODUCCION desde este día hasta mañana.
PRIMER_DIA_PRODUCCION = date(2026, 1, 1)
# Contrato §16.3: lo mismo en COMPRAS, y su carga inicial va desde el 1 de noviembre de 2026.
PRIMER_DIA_COMPRAS = date(2026, 1, 1)
CARGA_INICIAL_COMPRAS = "2026-11-01"


def trabajo_historico_ventas(empresa: str, desde: date, hasta: date) -> Trabajo:
    """Un tramo del histórico de VENTAS (contrato §10.4): la corrida `historico` de una
    empresa con el rango de `desde` a `hasta` (historico.tramos), su única parte en `todo`."""
    return Trabajo(
        empresa=empresa,
        conjunto="VENTAS",
        tipo="historico",
        partes={p: "todo" for p in esquema.PARTES_POR_CONJUNTO["VENTAS"]},
        ventana_fija=desde.isoformat(),
        ventana_hasta=hasta.isoformat(),
    )


def trabajo_carga_produccion(desde: str, hoy: date) -> Trabajo:
    """La carga inicial de PRODUCCION: la completa de Segurex desde `desde` (contrato §12).

    Va una vez, a mano (run_robot.py --carga-produccion --desde AAAA-MM-DD), para que el
    panel tenga desde el primer día los meses que ya usa. `desde` va del 1 de enero de
    2026 a hoy: un día que todavía no pasó no trae nada.
    """
    dia = _dia_de_carga(desde, PRIMER_DIA_PRODUCCION, hoy)
    empresa, = esquema.EMPRESAS_POR_CONJUNTO["PRODUCCION"]
    return _carga(empresa, "PRODUCCION", dia)


def trabajo_carga_compras(empresa: str, hoy: date, desde: str = CARGA_INICIAL_COMPRAS) -> Trabajo:
    """La carga inicial de COMPRAS de una empresa: su completa desde `desde` (contrato §16.3).

    Va una vez por empresa, a mano (run_robot.py --carga-compras), con ventana_desde el 1 de
    noviembre de 2026; `--desde` la cambia, del 1 de enero de 2026 a hoy. La consulta trae las
    órdenes con DocDate o UpdateDate desde ese día.
    """
    return _carga(empresa, "COMPRAS", _dia_de_carga(desde, PRIMER_DIA_COMPRAS, hoy))


def _dia_de_carga(desde: str, primero: date, hoy: date) -> date:
    """El primer día de una carga inicial: una fecha AAAA-MM-DD real de `primero` a hoy (un día
    que todavía no pasó no trae nada)."""
    try:
        dia = date.fromisoformat(desde)
    except ValueError:
        dia = None
    if dia is None or dia.isoformat() != desde or not primero <= dia <= hoy:
        raise TrabajoInvalido(
            f"--desde debe ser una fecha AAAA-MM-DD entre {primero.isoformat()} "
            f"y hoy ({hoy.isoformat()}); llegó {desde!r}."
        )
    return dia


def _carga(empresa: str, conjunto: str, dia: date) -> Trabajo:
    """La completa de un conjunto con ventana, todas sus partes en `todo`, desde `dia` y no
    desde la ventana de HANA (extraccion._extraer_con_ventana_fija)."""
    return Trabajo(
        empresa=empresa,
        conjunto=conjunto,
        tipo="completa",
        partes={p: "todo" for p in esquema.PARTES_POR_CONJUNTO[conjunto]},
        ventana_fija=dia.isoformat(),
    )


def _ordenar(partes: Iterable[str]) -> list[str]:
    return sorted(set(partes), key=_ORDEN.index)


def _momento(valor: str, id_solicitud: Any, parte: str) -> datetime:
    try:
        momento = datetime.fromisoformat(str(valor).strip())
    except ValueError:
        raise TrabajoInvalido(
            f"Solicitud {id_solicitud}: el desde de {parte} no es una hora ISO 8601."
        ) from None
    # Una hora sin zona se toma como de Bogotá (igual que consultas.desde_a_parametro).
    return momento if momento.tzinfo else momento.replace(tzinfo=BOGOTA)


def _partes_de(solicitud: dict[str, Any], encendidos: Collection[str] = ()) -> tuple[str, ...]:
    id_ = solicitud.get("id")
    empresa = solicitud.get("empresa")
    conjunto = solicitud.get("conjunto")
    parte = solicitud.get("parte")
    if empresa not in EMPRESAS:
        raise TrabajoInvalido(f"Solicitud {id_}: empresa desconocida {empresa!r}.")
    partes = esquema.PARTES_POR_SOLICITUD.get((conjunto, parte))
    if conjunto in CONJUNTOS_SOLO_ENCENDIDOS and conjunto not in encendidos:
        partes = None  # apagado: como un conjunto que no existe
    if partes is None:
        raise TrabajoInvalido(
            f"Solicitud {id_}: conjunto {conjunto!r} con parte {parte!r} no existe en el contrato (§7.1)."
        )
    if not esquema.es_de_la_empresa(conjunto, empresa):
        de = ", ".join(esquema.EMPRESAS_POR_CONJUNTO[conjunto])
        raise TrabajoInvalido(f"Solicitud {id_}: {conjunto} es solo de {de}, no de {empresa}.")
    return partes


def _modos(partes: list[str]) -> dict[str, str]:
    """Modo de cada parte en una corrida de solicitud (contrato §5.1)."""
    socios_en_cambios = any(
        esquema.PARTES[p].modo_solicitud == "cambios" for p in partes if p in esquema.SOCIOS
    )
    modos: dict[str, str] = {}
    for nombre in partes:
        modo = esquema.PARTES[nombre].modo_solicitud
        if modo == "socio":  # direcciones y contactos siguen a su socio
            modo = "cambios" if socios_en_cambios else "todo"
        modos[nombre] = modo
    return modos


def _desde(grupo: list[tuple[dict[str, Any], tuple[str, ...]]], parte: str) -> str | None:
    """El desde más viejo de las solicitudes del grupo que traen la parte; None si alguna no tiene."""
    mas_viejo: tuple[datetime, str] | None = None
    for solicitud, partes in grupo:
        if parte not in partes:
            continue
        valor = (solicitud.get("desde") or {}).get(parte)
        if valor is None:
            return None
        momento = _momento(valor, solicitud.get("id"), parte)
        if mas_viejo is None or momento < mas_viejo[0]:
            mas_viejo = (momento, valor)
    return mas_viejo[1] if mas_viejo else None


def solo_precios(solicitud: dict[str, Any]) -> bool:
    """La solicitud pide únicamente la parte precios (no todo MAESTROS)."""
    return solicitud.get("conjunto") == "MAESTROS" and solicitud.get("parte") == esquema.PRECIOS


def sin_precios_en_la_corrida(empresa: str, conjunto: str, sin_precios: Collection[str]) -> bool:
    """Si la corrida de MAESTROS de esa empresa no lleva la parte precios (contrato §4.1)."""
    return conjunto == "MAESTROS" and empresa in sin_precios


def separar_solo_precios(
    solicitudes: list[dict[str, Any]], sin_precios: Collection[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(resto, solo_precios_sin_lista): las de solo precios de una empresa sin lista van aparte.

    Esas no caben en la corrida de su empresa, que va sin precios: llevan su propio
    trabajo, que falla con el aviso de qué variable falta sin arrastrar a las demás.
    """
    resto: list[dict[str, Any]] = []
    aparte: list[dict[str, Any]] = []
    for solicitud in solicitudes:
        sin_lista = solo_precios(solicitud) and solicitud.get("empresa") in sin_precios
        (aparte if sin_lista else resto).append(solicitud)
    return resto, aparte


def trabajos_de_solicitudes(
    solicitudes: list[dict[str, Any]], hoy: date, sin_precios: Collection[str] = (),
    encendidos: Collection[str] = (),
) -> list[Trabajo]:
    """Agrupa las solicitudes tomadas por empresa y conjunto: una corrida por grupo (§7.3).

    Una empresa sin lista de precios pública (`sin_precios`) no pide precios en una
    solicitud de todo MAESTROS. Una de solo precios va en su propio trabajo. Una de un
    conjunto de CONJUNTOS_SOLO_ENCENDIDOS que no está en `encendidos` es inválida.
    """
    resto, aparte = separar_solo_precios(solicitudes, sin_precios)
    return _agrupar(resto, hoy, sin_precios, encendidos) + _agrupar(aparte, hoy, (), encendidos)


def _agrupar(
    solicitudes: list[dict[str, Any]], hoy: date, sin_precios: Collection[str],
    encendidos: Collection[str] = (),
) -> list[Trabajo]:
    grupos: dict[tuple[str, str], list[tuple[dict[str, Any], tuple[str, ...]]]] = {}
    for solicitud in solicitudes:
        partes = _partes_de(solicitud, encendidos)
        clave = (solicitud["empresa"], solicitud["conjunto"])
        grupos.setdefault(clave, []).append((solicitud, partes))

    trabajos: list[Trabajo] = []
    for (empresa, conjunto), grupo in grupos.items():
        partes = _ordenar(p for _, ps in grupo for p in ps)
        if sin_precios_en_la_corrida(empresa, conjunto, sin_precios):
            partes = [p for p in partes if p != esquema.PRECIOS]
        modos = _modos(partes)
        desde = {
            p: _desde(grupo, p)
            for p in partes
            if modos[p] == "cambios" and esquema.PARTES[p].incremental
        }
        trabajos.append(Trabajo(
            empresa=empresa,
            conjunto=conjunto,
            tipo="solicitud",
            partes=modos,
            desde=desde,
            solicitudes=[s["id"] for s, _ in grupo],
            fecha_corte=hoy.isoformat() if conjunto in CONJUNTOS_CON_FECHA_CORTE else None,
        ))
    return trabajos


def trabajos_completos(
    empresas: Iterable[str],
    hoy: date,
    solicitudes_tomadas: list[dict[str, Any]],
    sin_precios: Collection[str] = (),
    encendidos: Collection[str] = (),
) -> list[Trabajo]:
    """Corrida nocturna: por empresa, MAESTROS, CARTERA, VENTAS, PEDIDOS, solo en Segurex
    PRODUCCION (contrato §12), si su interruptor está en `encendidos`, CUENTAS_POR_PAGAR
    (§14) y TESORERIA (§15), y COMPRAS (§16.3), todo en modo `todo`.

    Las solicitudes tomadas de la misma empresa y conjunto van en la corrida
    completa (§7.3); las de otras empresas quedan como trabajos de solicitud.
    Una empresa sin lista de precios pública (`sin_precios`) manda su MAESTROS sin la
    parte precios (§4.1). Las solicitudes de solo precios de esa empresa no caben en
    esa corrida: quien las toma las separa antes con `separar_solo_precios`.
    """
    empresas = list(dict.fromkeys(empresas))
    por_grupo = {
        (t.empresa, t.conjunto): t for t in _agrupar(solicitudes_tomadas, hoy, sin_precios, encendidos)
    }
    ayer = (hoy - timedelta(days=1)).isoformat()

    trabajos: list[Trabajo] = []
    for empresa in empresas:
        for conjunto in esquema.PARTES_POR_CONJUNTO:  # en el orden de §1
            if not esquema.es_de_la_empresa(conjunto, empresa):
                continue
            if conjunto in CONJUNTOS_CON_INTERRUPTOR and conjunto not in encendidos:
                continue
            de_solicitud = por_grupo.pop((empresa, conjunto), None)
            trabajos.append(Trabajo(
                empresa=empresa,
                conjunto=conjunto,
                tipo="completa",
                partes={
                    p: "todo" for p in esquema.PARTES_POR_CONJUNTO[conjunto]
                    if not (p == esquema.PRECIOS and sin_precios_en_la_corrida(empresa, conjunto, sin_precios))
                },
                solicitudes=list(de_solicitud.solicitudes) if de_solicitud else [],
                fecha_corte=ayer if conjunto in CONJUNTOS_CON_FECHA_CORTE else None,
            ))
    trabajos.extend(por_grupo.values())
    return trabajos
