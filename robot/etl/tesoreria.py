"""TESORERIA (docs/contrato-robot.md §15): interruptor, barrera de errores y beneficiarios.

- **Interruptor.** BASES_SAP_TESORERIA, apagado por defecto (config.ENCENDIDO_POR_DEFECTO).
  Encendido, el robot igual se niega mientras falte alguna parte de PARTES en esquema.PARTES:
  revisar_completo() lo apaga en la configuración recién cargada, con una línea en el log.
- **Barrera** (§15.2). Todo lo que toca una parte de TESORERIA durante la extracción (la
  lectura de HANA, la preparación de cada fila y el COUNT) corre dentro de proteger(): cualquier
  excepción se vuelve ErrorTesoreria con solo la clase del error, la parte y el número de fila.
  Se lanza fuera del `except`, así que no encadena la original (`__cause__` y `__context__` en
  None) y ninguna traza escrita con `exc_info` (registro.py) puede mostrar un valor.
- **Beneficiarios** (§15.3). La consulta trae los correos crudos del socio y de su contacto por
  defecto; aquí se calculan `tipo` y `correo` y cada fila queda en las columnas del contrato.

documento, tipo_documento y correo son datos personales (Ley 1581 de 2012): nunca van al log,
a un mensaje de error, al archivo de estado ni a un correo. TESORERIA tampoco escribe CSV
(esquema.CONJUNTOS_SIN_CSV).
"""
from __future__ import annotations

import dataclasses
import logging
import re
from typing import Any, Callable, Sequence, TypeVar

import esquema
import hana
from config import Config
from esquema import BOOL, TEXTO, Columna, Parte
from registro import obtener

log = obtener("tesoreria")

CONJUNTO = "TESORERIA"
# Las partes que toda corrida de TESORERIA lleva (contrato §15.1). Mientras alguna no exista en
# esquema.PARTES, el conjunto está incompleto y el robot lo trata como apagado.
PARTES = ("beneficiarios", "cuentas_bancarias")

# CardCode de los empleados (contrato §15.3): su correo siempre va en null.
PREFIJO_EMPLEADO = "EM"
EMPLEADO, PROVEEDOR = "empleado", "proveedor"
MAX_CORREO = 254
_SEPARADORES_CORREO = re.compile(r"[;,]")

T = TypeVar("T")


# --- Interruptor --------------------------------------------------------------------------------


def partes_que_faltan() -> list[str]:
    """Las partes de PARTES que todavía no existen en esquema.PARTES, en su orden."""
    return [p for p in PARTES if p not in esquema.PARTES]


def revisar_completo(cfg: Config, nivel: int = logging.WARNING) -> Config:
    """La configuración con TESORERIA apagado si está encendido pero incompleto.

    Se llama una vez, apenas se carga la configuración (run_robot.main y
    revisar_solicitudes.main). Deja una sola línea en el log, `TESORERIA incompleto: falta
    <partes>`, y nada más: ni HANA, ni la API, ni un fallo, ni un correo. La revisión de cada
    minuto la deja en DEBUG (`nivel`), para no escribir el log cada minuto.
    """
    if CONJUNTO not in cfg.conjuntos_encendidos:
        return cfg
    faltan = partes_que_faltan()
    if not faltan:
        return cfg
    log.log(nivel, "TESORERIA incompleto: falta %s", ", ".join(faltan))
    return dataclasses.replace(cfg, conjuntos_encendidos=cfg.conjuntos_encendidos - {CONJUNTO})


# --- Barrera (§15.2) ------------------------------------------------------------------------------


def _etapa_de(exc: BaseException) -> str:
    """La etapa del fallo según la clase original (la misma regla de extraccion._etapa)."""
    if isinstance(exc, (esquema.LlaveRepetida, esquema.ValorInvalido, esquema.ColumnasInesperadas)):
        return "VALIDACION"
    if isinstance(exc, hana.HanaError):
        return "HANA"
    return "EXTRACCION"


class ErrorTesoreria(RuntimeError):
    """Un fallo dentro de la barrera: solo la clase del error original, la parte y la fila."""

    def __init__(self, clase: str, parte: str, fila: int | None = None, etapa: str = "EXTRACCION") -> None:
        donde = f"Parte {parte}" if fila is None else f"Parte {parte}, fila {fila}"
        super().__init__(f"{donde}: {clase}.")
        self.clase = clase
        self.parte = parte
        self.fila = fila
        self.etapa = etapa


def proteger(parte: str, accion: Callable[[], T], fila: int | None = None) -> T:
    """Corre `accion()` detrás de la barrera de TESORERIA.

    Si falla, lanza ErrorTesoreria con la clase del error, `parte` y `fila` (None si el fallo es
    fuera de una fila). Se lanza después de salir del `except`: así no queda ningún vínculo con la
    excepción original, que puede llevar un valor en su texto (esquema.ValorInvalido lo hace).
    """
    fallo: tuple[str, str] | None = None
    try:
        return accion()
    except Exception as exc:  # cualquier error: ninguno sale con su texto
        fallo = (type(exc).__name__, _etapa_de(exc))
    clase, etapa = fallo
    raise ErrorTesoreria(clase, parte, fila, etapa)


# --- Beneficiarios (§15.3) ----------------------------------------------------------------------


# Columnas de tesoreria/beneficiarios.sql: los correos crudos del socio (OCRD.E_Mail) y de su
# contacto por defecto (OCPR.E_MailL); `tipo` se calcula aquí.
COLUMNAS_BENEFICIARIOS = (
    Columna("codigo", "codigo", TEXTO),
    Columna("nombre", "nombre", TEXTO),
    Columna("documento", "documento", TEXTO),
    Columna("tipo_documento", "tipo_documento", TEXTO),
    Columna("correo_socio", "correo_socio", TEXTO),
    Columna("correo_contacto", "correo_contacto", TEXTO),
    Columna("activo", "activo", BOOL),
)


def tipo_de(codigo: str | None) -> str:
    """`empleado` si el CardCode empieza por EM; si no, `proveedor`."""
    return EMPLEADO if (codigo or "").startswith(PREFIJO_EMPLEADO) else PROVEEDOR


def correo_valido(texto: str) -> bool:
    """La regla de §15.3, la misma de la API: una sola @, algo antes, un dominio con al menos un
    punto, sin espacios y hasta 254 caracteres."""
    if not texto or len(texto) > MAX_CORREO or any(c.isspace() for c in texto):
        return False
    if texto.count("@") != 1:
        return False
    local, dominio = texto.split("@")
    return bool(local) and "." in dominio


def primera_direccion(campo: Any) -> str | None:
    """La primera dirección del campo (separadas por `;` o `,`), sin espacios alrededor, si es
    válida; si no, None."""
    if campo is None:
        return None
    primera = _SEPARADORES_CORREO.split(str(campo), maxsplit=1)[0].strip()
    return primera if correo_valido(primera) else None


def correo_de(tipo: str, correo_socio: Any, correo_contacto: Any) -> str | None:
    """`correo` de un beneficiario: la primera dirección de OCRD.E_Mail si es válida; si no, la
    primera de OCPR.E_MailL del contacto por defecto; si tampoco, None. Siempre None en un
    empleado."""
    if tipo == EMPLEADO:
        return None
    return primera_direccion(correo_socio) or primera_direccion(correo_contacto)


def _beneficiario(parte: Parte, fila: Sequence[Any], posiciones: list[int]) -> list[Any]:
    crudo = {c.nombre: fila[p] for c, p in zip(COLUMNAS_BENEFICIARIOS, posiciones)}
    codigo = esquema.serializar(crudo["codigo"], TEXTO, "codigo")
    tipo = tipo_de(codigo)
    valores = {
        "codigo": codigo,
        "nombre": crudo["nombre"],
        "tipo": tipo,
        "documento": crudo["documento"],
        "tipo_documento": crudo["tipo_documento"],
        "correo": correo_de(tipo, crudo["correo_socio"], crudo["correo_contacto"]),
        "activo": crudo["activo"],
    }
    salida: list[Any] = []
    for columna in parte.columnas:
        valor = esquema.serializar(valores[columna.nombre], columna.tipo, columna.nombre)
        if valor is None and columna.requerida:
            raise esquema.ValorInvalido(f"La columna obligatoria {columna.nombre} llegó vacía.")
        salida.append(valor)
    return salida


def preparar_beneficiarios(
    parte: Parte, columnas_hana: Sequence[str], filas: Sequence[Sequence[Any]]
) -> list[list[Any]]:
    """Filas de la consulta -> filas del contrato, en el orden de `parte.columnas`, cada una
    detrás de la barrera con su número de fila. La llave repetida falla sin número de fila."""
    posiciones = proteger(parte.nombre, lambda: esquema.indices(columnas_hana, COLUMNAS_BENEFICIARIOS))
    salida: list[list[Any]] = []
    for numero, fila in enumerate(filas, start=1):
        salida.append(proteger(parte.nombre, lambda: _beneficiario(parte, fila, posiciones), numero))
    proteger(parte.nombre, lambda: esquema.revisar_llave(parte, salida))
    return salida


# Cómo se prepara cada parte de TESORERIA. La de cuentas_bancarias llega con su parte (PR 2).
PREPARAR: dict[str, Callable[[Parte, Sequence[str], Sequence[Sequence[Any]]], list[list[Any]]]] = {
    "beneficiarios": preparar_beneficiarios,
}


def preparar(parte: Parte, columnas_hana: Sequence[str], filas: Sequence[Sequence[Any]]) -> list[list[Any]]:
    """Las filas de una parte de TESORERIA, ya en las columnas del contrato."""
    return PREPARAR[parte.nombre](parte, columnas_hana, filas)
