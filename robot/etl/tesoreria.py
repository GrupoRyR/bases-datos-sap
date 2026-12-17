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
- **Cuentas bancarias** (§15.4). La consulta trae el número de cuenta y la cuenta por defecto del
  socio. Aquí, fila por fila y detrás de la barrera, el número se normaliza, se calculan
  `ultimos4`, `por_defecto` y `huella`, se sella hacia Tesorería (`cifrado`) y la fila se firma
  (`firma`) con las llaves de tesoreria_llaves.py. Las filas preparadas nunca traen el número, y
  extraccion.py vacía las filas crudas apenas se preparan.

documento, tipo_documento y correo son datos personales (Ley 1581 de 2012), y el número de cuenta
solo existe en la memoria del robot, entre la lectura de HANA y el sellado (§15.2): ninguno va al
log, a un mensaje de error, al archivo de estado ni a un correo. TESORERIA tampoco escribe CSV
(esquema.CONJUNTOS_SIN_CSV).
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Sequence, TypeVar

import config
import esquema
import hana
from config import Config
from esquema import BOOL, ENTERO, TEXTO, Columna, Parte
from registro import obtener
from tesoreria_llaves import PREFIJO, Llaves

log = obtener("tesoreria")

CONJUNTO = "TESORERIA"
# Las partes que toda corrida de TESORERIA lleva (contrato §15.1). Mientras alguna no exista en
# esquema.PARTES, el conjunto está incompleto y el robot lo trata como apagado.
PARTES = ("beneficiarios", "cuentas_bancarias")
# La parte que lleva números de cuenta y necesita las llaves (§15.4).
CUENTAS = "cuentas_bancarias"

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
    parte: Parte, columnas_hana: Sequence[str], filas: Sequence[Sequence[Any]],
    contexto: Contexto | None = None,
) -> list[list[Any]]:
    """Filas de la consulta -> filas del contrato, en el orden de `parte.columnas`, cada una
    detrás de la barrera con su número de fila. La llave repetida falla sin número de fila.
    No usa `contexto`: los beneficiarios no se sellan ni se firman."""
    posiciones = proteger(parte.nombre, lambda: esquema.indices(columnas_hana, COLUMNAS_BENEFICIARIOS))
    salida: list[list[Any]] = []
    for numero, fila in enumerate(filas, start=1):
        salida.append(proteger(parte.nombre, lambda: _beneficiario(parte, fila, posiciones), numero))
    proteger(parte.nombre, lambda: esquema.revisar_llave(parte, salida))
    return salida




# --- Cuentas bancarias (§15.4) ------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Contexto:
    """Lo que cuentas_bancarias necesita además de sus filas: la empresa de la corrida, las llaves
    ya leídas (tesoreria_llaves.cargar) y el reloj de `firmado_en`, que las pruebas cambian."""

    empresa: str
    llaves: Llaves | None = dataclasses.field(default=None, repr=False)
    reloj: Callable[[], datetime] = config.ahora


class SinLlaves(RuntimeError):
    """cuentas_bancarias llegó a prepararse sin las llaves: nunca debería pasar."""


class NumeroInvalido(esquema.ValorInvalido):
    """El número normalizado no termina en 4 dígitos (PENDIENTE del contrato: la corrida falla)."""


class CampoConSeparador(esquema.ValorInvalido):
    """codigo_socio, banco_codigo o tipo_cuenta traen `|`, que separa los campos firmados."""


# Columnas de tesoreria/cuentas_bancarias.sql. `numero` (OCRB) y `cuenta_defecto` (OCRD.DflAccount)
# son números de cuenta: solo se usan aquí, en memoria, y nunca salen en una fila preparada.
COLUMNAS_CUENTAS = (
    Columna("codigo_socio", "codigo_socio", TEXTO),
    Columna("id_cuenta", "id_cuenta", ENTERO),
    Columna("banco_codigo", "banco_codigo", TEXTO),
    Columna("banco_nombre", "banco_nombre", TEXTO),
    Columna("tipo_cuenta", "tipo_cuenta", TEXTO),
    Columna("numero", "numero", TEXTO),
    Columna("banco_defecto", "banco_defecto", TEXTO),
    Columna("cuenta_defecto", "cuenta_defecto", TEXTO),
    Columna("activo", "activo", BOOL),
)
SEPARADOR = "|"
_SIN_SEPARADORES = str.maketrans("", "", " -.")
_TERMINA_EN_4_DIGITOS = re.compile(r"[0-9]{4}\Z")


def necesita_llaves(trabajo: Any) -> bool:
    """True si el trabajo trae cuentas_bancarias: sin sus llaves no se puede extraer."""
    return CUENTAS in trabajo.partes


def limpiar_numero(valor: Any) -> str:
    """El número sin espacios, guiones ni puntos y en mayúscula (§15.4). Solo acepta texto: un
    número de HANA convertido a entero perdería los ceros de la izquierda."""
    if not isinstance(valor, str):
        raise TypeError("El número de cuenta no llegó como texto.")
    return valor.translate(_SIN_SEPARADORES).upper()


def normalizar_numero(valor: Any) -> str:
    """El número normalizado; falla si no termina en 4 dígitos (PENDIENTE del contrato), también
    si llegó vacío."""
    if valor is None:
        raise NumeroInvalido("El número de cuenta llegó vacío.")
    numero = limpiar_numero(valor)
    if not _TERMINA_EN_4_DIGITOS.search(numero):
        raise NumeroInvalido("El número de cuenta no termina en 4 dígitos.")
    return numero


def hora_firma(reloj: Callable[[], datetime]) -> str:
    """`firmado_en`: la hora UTC del reloj, en ISO 8601 con Z y segundos enteros."""
    momento = reloj()
    if momento.tzinfo is None:
        raise ValueError("El reloj de la firma no trae zona horaria.")
    return momento.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mensaje_huella(banco_codigo: str, tipo_cuenta: str | None, numero: str) -> bytes:
    """Los bytes de la huella (§15.4): un tipo_cuenta nulo va como cadena vacía."""
    return SEPARADOR.join((PREFIJO, banco_codigo, tipo_cuenta or "", numero)).encode("utf-8")


def sobre(empresa: str, codigo_socio: str, id_cuenta: int, banco_codigo: str, tipo_cuenta: str | None,
          numero: str, firmado_en: str) -> bytes:
    """El JSON que se sella hacia Tesorería (§15.4): estas llaves en este orden, sin espacios y en
    UTF-8; id_cuenta es un entero y un tipo_cuenta nulo va como null."""
    return json.dumps(
        {"empresa": empresa, "codigo_socio": codigo_socio, "id_cuenta": id_cuenta,
         "banco_codigo": banco_codigo, "tipo_cuenta": tipo_cuenta, "numero": numero,
         "firmado_en": firmado_en},
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")


def _texto_firma(valor: Any) -> str:
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if valor is None:
        return ""
    return str(valor)  # los enteros en decimal, sin ceros a la izquierda


def mensaje_firmado(empresa: str, codigo_socio: str, id_cuenta: int, version_llave: int, banco_codigo: str,
                    tipo_cuenta: str | None, por_defecto: bool, activo: bool, ultimos4: str, huella: str,
                    firmado_en: str, sellado: bytes) -> bytes:
    """Los bytes que firma el robot (§15.4): los campos separados por `|`, con `|` al final, y
    después los bytes de `cifrado`. Nunca el número en claro."""
    campos = (PREFIJO, empresa, codigo_socio, id_cuenta, version_llave, banco_codigo, tipo_cuenta,
              por_defecto, activo, ultimos4, huella, firmado_en)
    return (SEPARADOR.join(_texto_firma(c) for c in campos) + SEPARADOR).encode("utf-8") + sellado


def _base64(datos: bytes) -> str:
    return base64.b64encode(datos).decode("ascii")


def _cuenta(parte: Parte, fila: Sequence[Any], posiciones: list[int], contexto: Contexto,
            llaves: Llaves) -> list[Any]:
    """Una fila de la consulta -> una fila del contrato, con el número sellado y firmado."""
    crudo = {c.nombre: fila[p] for c, p in zip(COLUMNAS_CUENTAS, posiciones)}
    codigo_socio = esquema.serializar(crudo["codigo_socio"], TEXTO, "codigo_socio")
    id_cuenta = esquema.serializar(crudo["id_cuenta"], ENTERO, "id_cuenta")
    banco_codigo = esquema.serializar(crudo["banco_codigo"], TEXTO, "banco_codigo")
    banco_nombre = esquema.serializar(crudo["banco_nombre"], TEXTO, "banco_nombre")
    tipo_cuenta = esquema.serializar(crudo["tipo_cuenta"], TEXTO, "tipo_cuenta")
    activo = esquema.serializar(crudo["activo"], BOOL, "activo")
    obligatorias = {"codigo_socio": codigo_socio, "id_cuenta": id_cuenta, "banco_codigo": banco_codigo,
                    "activo": activo}
    for nombre, valor in obligatorias.items():
        if valor is None:
            raise esquema.ValorInvalido(f"La columna obligatoria {nombre} llegó vacía.")
    if id_cuenta <= 0:
        raise esquema.ValorInvalido("id_cuenta no es un entero positivo.")
    for nombre, valor in (("codigo_socio", codigo_socio), ("banco_codigo", banco_codigo),
                          ("tipo_cuenta", tipo_cuenta)):
        if valor is not None and SEPARADOR in valor:
            raise CampoConSeparador(f"{nombre} trae {SEPARADOR}.")

    numero = normalizar_numero(crudo["numero"])
    ultimos4 = numero[-4:]
    banco_defecto = esquema.serializar(crudo["banco_defecto"], TEXTO, "banco_defecto")
    cuenta_defecto = crudo["cuenta_defecto"]
    por_defecto = (banco_defecto == banco_codigo and cuenta_defecto is not None
                   and limpiar_numero(cuenta_defecto) == numero)
    huella = llaves.huella(mensaje_huella(banco_codigo, tipo_cuenta, numero))
    firmado_en = hora_firma(contexto.reloj)
    sellado = llaves.sellar(sobre(contexto.empresa, codigo_socio, id_cuenta, banco_codigo, tipo_cuenta,
                                  numero, firmado_en))
    firma = llaves.firmar(mensaje_firmado(contexto.empresa, codigo_socio, id_cuenta, llaves.version,
                                          banco_codigo, tipo_cuenta, por_defecto, activo, ultimos4, huella,
                                          firmado_en, sellado))
    valores = {
        "codigo_socio": codigo_socio,
        "id_cuenta": id_cuenta,
        "banco_codigo": banco_codigo,
        "banco_nombre": banco_nombre,
        "tipo_cuenta": tipo_cuenta,
        "por_defecto": por_defecto,
        "ultimos4": ultimos4,
        "huella": huella,
        "cifrado": _base64(sellado),
        "firma": _base64(firma),
        "version_llave": llaves.version,
        "firmado_en": firmado_en,
        "activo": activo,
    }
    return [valores[columna.nombre] for columna in parte.columnas]


def revisar_contexto(parte: Parte, contexto: Contexto | None) -> Llaves:
    """Las llaves del contexto; sin ellas, falla antes de leer HANA (etapa CONFIGURACION)."""
    if contexto is None or contexto.llaves is None:
        raise ErrorTesoreria(SinLlaves.__name__, parte.nombre, None, "CONFIGURACION")
    return contexto.llaves


def preparar_cuentas(
    parte: Parte, columnas_hana: Sequence[str], filas: Sequence[Sequence[Any]],
    contexto: Contexto | None = None,
) -> list[list[Any]]:
    """Filas de la consulta -> filas del contrato, cada una detrás de la barrera con su número
    de fila. Si una falla, se corta ahí: la fila cruda (con el número) no queda en la traza."""
    llaves = revisar_contexto(parte, contexto)
    assert contexto is not None
    posiciones = proteger(parte.nombre, lambda: esquema.indices(columnas_hana, COLUMNAS_CUENTAS))
    salida: list[list[Any]] = []
    fallo: ErrorTesoreria | None = None
    fila: Sequence[Any] | None = None
    for numero, fila in enumerate(filas, start=1):
        try:
            salida.append(proteger(parte.nombre, lambda: _cuenta(parte, fila, posiciones, contexto, llaves),
                                   numero))
        except ErrorTesoreria as exc:
            fallo = exc
            break
    fila = None  # la última fila cruda, también para el lambda que la cerró
    if fallo is not None:
        raise fallo
    proteger(parte.nombre, lambda: esquema.revisar_llave(parte, salida))
    return salida


# --- Agregado de las huellas (§15.8) -----------------------------------------------------------

# El agregado sin cuentas activas: los primeros 32 caracteres del SHA-256 de la cadena vacía.
AGREGADO_SIN_CUENTAS = hashlib.sha256(b"").hexdigest()[:32]


def agregado_cuentas(columnas: Sequence[str], filas: Sequence[Sequence[Any]]) -> str:
    """`huellas.cuentas` de /totales (§15.8): las líneas `codigo_socio|id_cuenta|huella` de las
    cuentas activas, ordenadas por bytes de menor a mayor y unidas por `\n` sin salto final;
    los primeros 32 caracteres de su SHA-256 en hexadecimal minúscula. Sale de las filas ya
    preparadas: nunca de un número, y ninguna huella suelta sale de aquí."""
    codigo, id_cuenta, huella, activo = (columnas.index(n) for n in ("codigo_socio", "id_cuenta", "huella", "activo"))
    lineas = sorted(f"{f[codigo]}{SEPARADOR}{f[id_cuenta]}{SEPARADOR}{f[huella]}".encode("utf-8")
                    for f in filas if f[activo] is True)
    return hashlib.sha256(b"\n".join(lineas)).hexdigest()[:32]


# Cómo se prepara cada parte de TESORERIA.
PREPARAR: dict[str, Callable[[Parte, Sequence[str], Sequence[Sequence[Any]], Contexto | None],
                             list[list[Any]]]] = {
    "beneficiarios": preparar_beneficiarios,
    CUENTAS: preparar_cuentas,
}


def preparar(parte: Parte, columnas_hana: Sequence[str], filas: Sequence[Sequence[Any]],
             contexto: Contexto | None = None) -> list[list[Any]]:
    """Las filas de una parte de TESORERIA, ya en las columnas del contrato."""
    return PREPARAR[parte.nombre](parte, columnas_hana, filas, contexto)
