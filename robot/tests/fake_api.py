"""API falsa del lado del servidor, fiel a docs/contrato-robot.md.

Se usa como transporte de ApiCliente: `ApiCliente(cfg, transporte=ApiFalsa(...))`.
Verifica la firma con su propia copia del secreto (no usa firma.py, para no
repetir un error del cliente), descomprime, valida y guarda el estado de las
corridas para que las pruebas revisen qué llegó a la "API".
"""
from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from api import ErrorRed, Respuesta
from config import BOGOTA

RUTA_BASE = "/api/robot/v1"
HORA_INICIAL = 1_792_152_000.0
TOLERANCIA_S = 300
MAX_FILAS = 1000
LIMITE_BYTES = 10 * 1000 * 1000

PARTES = {
    "MAESTROS": (
        "clientes", "proveedores", "direcciones", "contactos", "articulos",
        "grupos_articulos", "marcas", "precios", "vendedores", "grupos_clientes",
        "condiciones_pago", "municipios",
    ),
    "CARTERA": ("cartera",),
    "VENTAS": ("ventas",),
    "PEDIDOS": ("pedidos",),
    "PRODUCCION": (
        "produccion_terminado", "produccion_carga_planta", "produccion_costos",
        "produccion_despiece", "produccion_rutas", "produccion_costeo_teorico",
    ),
    "CUENTAS_POR_PAGAR": ("cuentas_por_pagar", "saldos_favor"),
    "TESORERIA": ("beneficiarios", "cuentas_bancarias"),
}
# Contrato §14.3: partes todo que pueden cerrar sin filas.
PUEDEN_LLEGAR_VACIAS = frozenset({"saldos_favor"})
# Contrato §4.1, §6 y §14.3: conjuntos con fecha_corte; en los demás, 422.
CONJUNTOS_CON_FECHA_CORTE = ("CARTERA", "CUENTAS_POR_PAGAR")
# Contrato §10.1 y §12: conjuntos con ventana_desde y la columna que filtra cada parte.
CONJUNTOS_CON_VENTANA = ("VENTAS", "PRODUCCION")
COLUMNA_VENTANA = {
    "ventas": "fecha_contabilizacion",
    "produccion_terminado": "fecha", "produccion_carga_planta": "fecha", "produccion_costos": "fecha",
}
# Contrato §10.5: la corrida `complemento` de VENTAS llena kilos y codigo_envio en líneas ya
# cargadas y, si el encabezado las trae, ciudad_envio, familia_gsp, entrega y unidad_medida. La
# parte ventas en modo todo, el rango del tramo como un histórico (desde 2025-01-01), lotes con
# estas seis columnas y cualquiera de las opcionales, en cualquier orden (salvo la llave y la
# fecha, todas pueden ir null), y conteo_sap al cerrar.
# Copia propia, para no repetir un error del cliente.
COLUMNAS_COMPLEMENTO = frozenset(
    {"tipo_objeto", "doc_entry", "linea", "fecha_contabilizacion", "kilos", "codigo_envio"}
)
OPCIONALES_COMPLEMENTO = frozenset({"ciudad_envio", "familia_gsp", "entrega", "unidad_medida"})
PRIMER_DIA_COMPLEMENTO = "2025-01-01"
_LLAVE_Y_FECHA = frozenset({"tipo_objeto", "doc_entry", "linea", "fecha_contabilizacion"})
# Tipos que llevan un rango (ventana_hasta) y no atienden solicitudes.
TIPOS_CON_RANGO = ("historico", "complemento")
# Contrato §7.1: partes que trae una corrida según la parte pedida.
PARTES_POR_SOLICITUD = {
    ("CARTERA", None): {"cartera"},
    ("VENTAS", None): {"ventas"},
    ("PEDIDOS", None): {"pedidos"},
    ("PRODUCCION", None): set(PARTES["PRODUCCION"]),
    ("CUENTAS_POR_PAGAR", None): set(PARTES["CUENTAS_POR_PAGAR"]),
    ("TESORERIA", None): set(PARTES["TESORERIA"]),
    ("MAESTROS", None): set(PARTES["MAESTROS"]),
    ("MAESTROS", "clientes"): {"clientes", "direcciones", "contactos"},
    ("MAESTROS", "proveedores"): {"proveedores", "direcciones", "contactos"},
    ("MAESTROS", "articulos"): {"articulos", "grupos_articulos", "marcas"},
    ("MAESTROS", "precios"): {"precios"},
    ("MAESTROS", "vendedores"): {"vendedores"},
    ("MAESTROS", "catalogos"): {"grupos_clientes", "condiciones_pago", "municipios"},
}



def _partes_que_necesita(conjunto: str, parte: str | None, omitibles: set[str]) -> set[str]:
    """Partes que la corrida debe traer para una solicitud (§7.1). Pedir todo el conjunto
    no exige las partes que la empresa puede omitir (§4.1); pedir solo esas sí."""
    pedidas = PARTES_POR_SOLICITUD[(conjunto, parte)]
    return pedidas - omitibles if len(pedidas) > 1 else pedidas


_RE_KEY = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_RE_NONCE = re.compile(r"^[0-9a-f]{32}$")
_RE_FIRMA = re.compile(r"^sha256=[0-9a-f]{64}$")
_RE_LOTES = re.compile(r"^/corridas/(\d+)/lotes$")
_RE_CERRAR = re.compile(r"^/corridas/(\d+)/cerrar$")
_RE_FALLAR = re.compile(r"^/corridas/(\d+)/fallar$")
_RE_FECHA = re.compile(r"\d{4}-\d{2}-\d{2}")
# Contract §15.4: what the API checks in each row of cuentas_bancarias (own copy).
_RE_ULTIMOS4 = re.compile(r"[0-9]{4}")
_RE_HUELLA = re.compile(r"[0-9a-f]{64}")
_RE_FIRMADO_EN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_RE_SOLO_DIGITOS = re.compile(r"[0-9 -]+")
# In the `error` of a failed TESORERIA run: any stretch of 6 digits or more, even with spaces
# or hyphens in between (§15.4).
_RE_TRAMO_DE_DIGITOS = re.compile(r"[0-9](?:[ -]*[0-9]){5,}")
# Contract §13.2 and §13.3: datasets with totals and the limits of a comparison.
CONJUNTOS_CON_TOTALES = ("MAESTROS", "CARTERA", "VENTAS", "CUENTAS_POR_PAGAR", "TESORERIA")
# Contract §15.8: SHA-256 of the empty string, first 32 characters (no active accounts).
HUELLA_VACIA = hashlib.sha256(b"").hexdigest()[:32]
MAX_DIFERENCIAS = 500
LLAVES_DIFERENCIA = {"clave", "campo", "sap", "mysql"}
LARGOS_DIFERENCIA = {"clave": 20, "campo": 40, "sap": 40, "mysql": 40}


@dataclass
class Peticion:
    nombre: str  # tomar, iniciar, lote, cerrar, fallar, version, totales, comparaciones o desconocida
    ruta: str  # desde la raíz de la app: /api/robot/v1/...
    url: str
    headers: dict[str, str]
    cuerpo: bytes  # tal como viajó
    datos: Any  # JSON decodificado, o None si no se llegó a leer
    status: int = 0


@dataclass
class Lote:
    batch: int
    parte: str
    columns: list[str]
    rows: list[list[Any]]
    sha256: str


@dataclass
class Corrida:
    run_id: int
    conjunto: str
    empresa: str
    tipo: str
    partes: dict[str, str]
    solicitudes: list[int]
    fecha_corte: str | None
    extraida_en: str
    estado: str = "abierta"
    lotes: dict[int, Lote] = field(default_factory=dict)
    conteo_sap: dict[str, int] | None = None
    error: str | None = None
    ventana_desde: str | None = None  # solo VENTAS (contrato §10.1)
    ventana_hasta: str | None = None  # solo una corrida historico (contrato §10.4)

    def filas(self, parte: str) -> list[dict[str, Any]]:
        """Filas recibidas de una parte, como dicts columna -> valor, en orden de lote."""
        return [
            dict(zip(lote.columns, fila))
            for _, lote in sorted(self.lotes.items())
            if lote.parte == parte
            for fila in lote.rows
        ]

    def total_filas(self) -> dict[str, int]:
        totales = {parte: 0 for parte in self.partes}
        for lote in self.lotes.values():
            totales[lote.parte] = totales.get(lote.parte, 0) + len(lote.rows)
        return totales


@dataclass
class _Falla:
    status: int = 503
    headers: dict[str, str] = field(default_factory=dict)
    datos: Any = None
    red: bool = False
    # True: la API procesa la petición y luego se pierde la respuesta.
    despues: bool = False


class _Error(Exception):
    def __init__(self, status: int, datos: dict[str, Any]) -> None:
        super().__init__(status)
        self.status = status
        self.datos = datos


def _hora_iso(segundos: float) -> str:
    return datetime.fromtimestamp(segundos, BOGOTA).isoformat(timespec="seconds")


def _rechazo(mensaje: str, campo: str = "datos") -> _Error:
    return _Error(422, {"message": mensaje, "errors": {campo: [mensaje]}})


def _agregado(cuentas: list[dict[str, Any]]) -> str:
    """Contract §15.8, own copy: the active accounts' lines, sorted by bytes, SHA-256, 32 chars."""
    lineas = sorted(f"{f['codigo_socio']}|{f['id_cuenta']}|{f['huella']}".encode("utf-8") for f in cuentas)
    return hashlib.sha256(b"\n".join(lineas)).hexdigest()[:32] if lineas else HUELLA_VACIA


def _de_base64(valor: Any) -> bytes | None:
    if not isinstance(valor, str):
        return None
    try:
        return base64.b64decode(valor, validate=True)
    except (binascii.Error, ValueError):
        return None


def _mensaje_firmado(empresa: str, fila: dict[str, Any], sellado: bytes) -> bytes:
    """The bytes the robot signs (contract §15.4), rebuilt from the row as the API would."""
    def texto(valor: Any) -> str:
        if valor is True or valor is False:
            return "true" if valor else "false"
        return "" if valor is None else str(valor)

    campos = ["TESORERIA-v1", empresa, fila["codigo_socio"], fila["id_cuenta"], fila["version_llave"],
              fila["banco_codigo"], fila["tipo_cuenta"], fila["por_defecto"], fila["activo"],
              fila["ultimos4"], fila["huella"], fila["firmado_en"]]
    return ("|".join(texto(c) for c in campos) + "|").encode("utf-8") + sellado


class ApiFalsa:
    def __init__(
        self,
        *,
        base_url: str = "https://bases.prueba.test",
        key_id: str = "r2026a",
        secret: str = "secreto-robot-de-prueba",
        reloj: Callable[[], float] | None = None,
        columnas_por_parte: dict[str, list[str]] | None = None,
        linea: list | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.llaves = {key_id: secret}
        self.hora = HORA_INICIAL
        self._reloj = reloj
        # Si se da, los lotes deben traer exactamente esas columnas (contrato §4.2).
        self.columnas_por_parte = columnas_por_parte
        # Línea de tiempo compartida con la VPN y la HANA falsas (fake_hana.revisar_fases).
        self.linea = linea
        self.peticiones: list[Peticion] = []
        self.corridas: dict[int, Corrida] = {}
        self.siguiente_run_id = 1
        self.cola_solicitudes: list[dict[str, Any]] = []
        self.solicitudes: dict[int, dict[str, Any]] = {}  # tomadas, por id
        self.estado_solicitudes: dict[int, str] = {}
        self._nonces: set[tuple[str, str]] = set()
        self._fallas: dict[str, list[_Falla]] = {}
        # Contrato §10.5: (empresa, ventana_desde) -> (sobran, faltan) de una corrida complemento cuyas
        # llaves no cuadran con MySQL; su cierre responde 422 en filas.ventas. Las pruebas lo llenan.
        self.descuadres_complemento: dict[tuple[str, str], tuple[int, int]] = {}
        # Días con VENTAS ya cargadas por empresa (fecha_contabilizacion): una corrida historico
        # con alguno en su rango responde 409 sin abrir nada (contrato §10.4). Las pruebas
        # pueden llenarlo; cada corrida de VENTAS cerrada suma los suyos.
        self.ventas_cargadas: dict[str, set[str]] = {}
        # POST /version (§13.1): what the server answers as the deployed commit.
        self.commit_desplegado: Any = None
        # POST /totales (§13.2): (conjunto, empresa) -> the `grupos` to answer, as given (any
        # value, to test bad shapes). Without an entry, they are computed from what the closed
        # runs loaded, as the server would from MySQL (_totales_cargados).
        self.totales: dict[tuple[str, str], Any] = {}
        # POST /comparaciones (§13.3): the bodies saved, in order; the id is the position + 1.
        self.comparaciones: list[dict[str, Any]] = []
        # Contract §15.4: the robot's public verification key (32 bytes). With it, every row of
        # cuentas_bancarias must carry a signature that verifies; without it, only the shape.
        self.llave_verificacion: bytes | None = None

    # ------------------------------------------------------------ para pruebas
    def reloj(self) -> float:
        return self._reloj() if self._reloj else self.hora

    def encolar_solicitud(self, solicitud: dict[str, Any]) -> None:
        """Deja una solicitud lista para que `tomar` la entregue."""
        self.cola_solicitudes.append(solicitud)

    def programar_fallas(
        self,
        nombre: str,
        veces: int = 1,
        *,
        status: int = 503,
        headers: dict[str, str] | None = None,
        datos: Any = None,
        red: bool = False,
        despues: bool = False,
    ) -> None:
        """Las próximas `veces` llamadas a la ruta `nombre` responden `status` o, con red=True, lanzan ErrorRed.

        Con despues=True la API procesa la petición antes de fallar: la respuesta se pierde.
        """
        falla = _Falla(status, {k.lower(): v for k, v in (headers or {}).items()}, datos, red, despues)
        self._fallas.setdefault(nombre, []).extend([falla] * veces)

    def peticiones_a(self, nombre: str) -> list[Peticion]:
        return [p for p in self.peticiones if p.nombre == nombre]

    def inicio_ventana_nocturna(self) -> str:
        """Primer día de la ventana nocturna con la fórmula de §10.1 y la fecha de la API."""
        hoy = datetime.fromtimestamp(self.reloj(), BOGOTA).date()
        return (hoy - timedelta(days=6 + hoy.day)).isoformat()

    # ------------------------------------------------------------- transporte
    def __call__(
        self, url: str, headers: dict[str, str], cuerpo: bytes, timeout: float
    ) -> Respuesta:
        headers = {k.lower(): v for k, v in headers.items()}
        ruta = url[len(self.base_url):] if url.startswith(self.base_url + "/") else url
        relativa = ruta[len(RUTA_BASE):] if ruta.startswith(RUTA_BASE + "/") else None
        peticion = Peticion(self._nombre(relativa), ruta, url, headers, cuerpo, None)
        self.peticiones.append(peticion)
        if self.linea is not None:
            self.linea.append(("api", peticion.nombre))

        fallas = self._fallas.get(peticion.nombre)
        if fallas:
            falla = fallas.pop(0)
            if falla.despues:
                self._procesar(peticion, ruta, relativa, headers, cuerpo)
            if falla.red:
                peticion.status = -1
                raise ErrorRed("Falla de red simulada.")
            return self._responder(peticion, falla.status, falla.datos or {"message": "Falla simulada."}, falla.headers)

        return self._procesar(peticion, ruta, relativa, headers, cuerpo)

    def _procesar(
        self, peticion: Peticion, ruta: str, relativa: str | None, headers: dict[str, str], cuerpo: bytes
    ) -> Respuesta:
        try:
            if len(cuerpo) > LIMITE_BYTES:
                raise _Error(413, {"message": "Cuerpo demasiado grande."})
            self._verificar_firma(ruta, headers, cuerpo)
            if relativa is None or peticion.nombre == "desconocida":
                raise _Error(404, {"message": "No encontrado."})
            peticion.datos = datos = self._decodificar(headers, cuerpo)
            status, respuesta = self._despachar(relativa, datos, cuerpo)
        except _Error as e:
            return self._responder(peticion, e.status, e.datos)
        return self._responder(peticion, status, respuesta)

    # ---------------------------------------------------------------- interno
    @staticmethod
    def _nombre(relativa: str | None) -> str:
        if relativa == "/solicitudes/tomar":
            return "tomar"
        if relativa == "/corridas":
            return "iniciar"
        if relativa == "/version":
            return "version"
        if relativa == "/totales":
            return "totales"
        if relativa == "/comparaciones":
            return "comparaciones"
        for nombre, patron in (("lote", _RE_LOTES), ("cerrar", _RE_CERRAR), ("fallar", _RE_FALLAR)):
            if relativa and patron.match(relativa):
                return nombre
        return "desconocida"

    @staticmethod
    def _responder(
        peticion: Peticion, status: int, datos: Any, headers: dict[str, str] | None = None
    ) -> Respuesta:
        peticion.status = status
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        return Respuesta(status, {"content-type": "application/json", **(headers or {})}, cuerpo)

    def _verificar_firma(self, ruta: str, headers: dict[str, str], cuerpo: bytes) -> None:
        invalida = _Error(401, {"message": "Firma inválida."})
        key = headers.get("x-robot-key", "")
        ts = headers.get("x-robot-timestamp", "")
        nonce = headers.get("x-robot-nonce", "")
        firma = headers.get("x-robot-signature", "")
        if not (_RE_KEY.match(key) and ts.isdigit() and _RE_NONCE.match(nonce) and _RE_FIRMA.match(firma)):
            raise invalida
        secret = self.llaves.get(key)
        if secret is None or abs(int(ts) - self.reloj()) > TOLERANCIA_S:
            raise invalida
        cadena = "\n".join((ts, nonce, "POST", ruta, hashlib.sha256(cuerpo).hexdigest()))
        esperada = "sha256=" + hmac.new(secret.encode(), cadena.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(esperada, firma) or (key, nonce) in self._nonces:
            raise invalida
        self._nonces.add((key, nonce))

    @staticmethod
    def _decodificar(headers: dict[str, str], cuerpo: bytes) -> Any:
        try:
            if headers.get("content-encoding", "").lower() == "gzip":
                cuerpo = gzip.decompress(cuerpo)
            return json.loads(cuerpo.decode("utf-8"))
        except (OSError, EOFError, UnicodeDecodeError, json.JSONDecodeError) as e:
            raise _Error(400, {"message": "Cuerpo JSON inválido."}) from e

    def _despachar(self, relativa: str, datos: Any, cuerpo: bytes) -> tuple[int, dict[str, Any]]:
        if not isinstance(datos, dict):
            raise _rechazo("El cuerpo debe ser un objeto JSON.")
        if relativa == "/solicitudes/tomar":
            return self._tomar(datos)
        if relativa == "/corridas":
            return self._iniciar(datos)
        if relativa == "/version":
            return self._version(datos)
        if relativa == "/totales":
            return self._totales(datos)
        if relativa == "/comparaciones":
            return self._comparar(datos)
        for patron, accion in ((_RE_LOTES, self._lote), (_RE_CERRAR, self._cerrar), (_RE_FALLAR, self._fallar)):
            m = patron.match(relativa)
            if m:
                return accion(self._corrida_abierta(int(m.group(1))), datos, cuerpo)
        raise _Error(404, {"message": "No encontrado."})

    def _corrida_abierta(self, run_id: int) -> Corrida:
        corrida = self.corridas.get(run_id)
        if corrida is None:
            raise _Error(404, {"message": "Corrida no encontrada."})
        if corrida.estado != "abierta":
            raise _Error(409, {"message": "La corrida ya no está abierta.", "estado": corrida.estado})
        return corrida

    def _tomar(self, datos: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        maximo = datos.get("max")
        if not isinstance(maximo, int) or isinstance(maximo, bool) or maximo < 1:
            raise _rechazo("max debe ser un entero mayor que 0.", "max")
        tomadas, self.cola_solicitudes = self.cola_solicitudes[:maximo], self.cola_solicitudes[maximo:]
        for solicitud in tomadas:
            self.solicitudes[solicitud["id"]] = solicitud
            self.estado_solicitudes[solicitud["id"]] = "tomada"
        return 200, {"solicitudes": tomadas}

    def _version(self, datos: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        # Contract §13.1: the commit the server reports as deployed, or null. The tests set commit_desplegado (any value, to test bad ones).
        if datos:
            raise _rechazo("El cuerpo de /version va vacío.")
        return 200, {"commit": self.commit_desplegado}

    # --- §13.2 and §13.3 -----------------------------------------------------------------
    @staticmethod
    def _consulta(datos: dict[str, Any], errores: dict[str, list[str]]) -> tuple[Any, Any, Any, Any]:
        """conjunto, empresa, desde and hasta of /totales or /comparaciones, with the errors of §13.2."""
        conjunto, empresa = datos.get("conjunto"), datos.get("empresa")
        if conjunto not in CONJUNTOS_CON_TOTALES:
            errores["conjunto"] = ["Conjunto desconocido o sin totales."]
        if empresa not in ("SGX", "SDC"):
            errores["empresa"] = ["Empresa desconocida."]
        fechas: dict[str, date | None] = {}
        for campo in ("desde", "hasta"):
            valor = datos.get(campo)
            fechas[campo] = None
            if valor is None:
                continue
            if conjunto in ("MAESTROS", "CARTERA", "CUENTAS_POR_PAGAR", "TESORERIA"):
                errores[campo] = [f"{campo} va solo en VENTAS."]
                continue
            try:
                if not isinstance(valor, str) or not _RE_FECHA.fullmatch(valor):
                    raise ValueError
                fechas[campo] = date.fromisoformat(valor)
            except ValueError:
                errores[campo] = [f"{campo} debe ser una fecha AAAA-MM-DD."]
        if fechas["desde"] and fechas["hasta"] and fechas["desde"] > fechas["hasta"]:
            errores["hasta"] = ["hasta va antes de desde."]
        return conjunto, empresa, fechas["desde"], fechas["hasta"]

    def _totales(self, datos: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        errores: dict[str, list[str]] = {}
        conjunto, empresa, desde, hasta = self._consulta(datos, errores)
        if errores:
            raise _Error(422, {"message": "La consulta no cumple el contrato.", "errors": errores})
        if (conjunto, empresa) in self.totales:
            grupos = self.totales[(conjunto, empresa)]
        else:
            grupos = self._totales_cargados(conjunto, empresa, desde, hasta)
        return 200, {"conjunto": conjunto, "empresa": empresa, "grupos": grupos}

    def _ultima_completa(self, conjunto: str, empresa: str) -> Corrida | None:
        cerradas = [c for c in self.corridas.values()
                    if (c.conjunto, c.empresa, c.tipo, c.estado) == (conjunto, empresa, "completa", "cerrada")]
        return max(cerradas, key=lambda c: c.run_id) if cerradas else None

    def _totales_cargados(self, conjunto: str, empresa: str, desde: date | None, hasta: date | None) -> list[dict]:
        """Totals of what the closed runs left, as the server computes them (own copy of §13.2)."""
        def suma(valores: list[Any], decimales: int) -> str:
            total = sum((Decimal(v) for v in valores), Decimal(0))
            return f"{abs(total) if total == 0 else total:.{decimales}f}"

        if conjunto == "MAESTROS":
            corrida = self._ultima_completa(conjunto, empresa)
            grupos = []
            for parte in PARTES["MAESTROS"]:
                filas = corrida.filas(parte) if corrida and parte in corrida.partes else []
                activas = sum(1 for f in filas if f.get("activo", True) is True)
                grupos.append({"clave": parte, "filas": activas, "sumas": {}, "nulos": {}})
            return grupos
        if conjunto == "TESORERIA":
            # §15.8: beneficiarios and cuentas_bancarias, active rows, empty sums and nulls and
            # huellas. Every closed run of TESORERIA brings both parts whole (§15.1).
            cerradas = [c for c in self.corridas.values()
                        if (c.conjunto, c.empresa, c.estado) == (conjunto, empresa, "cerrada")]
            corrida = max(cerradas, key=lambda c: c.run_id) if cerradas else None
            beneficiarios = corrida.filas("beneficiarios") if corrida else []
            cuentas = [f for f in (corrida.filas("cuentas_bancarias") if corrida else []) if f.get("activo") is True]
            return [
                {"clave": "beneficiarios", "filas": sum(1 for f in beneficiarios if f.get("activo") is True),
                 "sumas": {}, "nulos": {}, "huellas": {}},
                {"clave": "cuentas_bancarias", "filas": len(cuentas), "sumas": {}, "nulos": {},
                 "huellas": {"cuentas": _agregado(cuentas)}},
            ]
        if conjunto == "CUENTAS_POR_PAGAR":
            # §14.3 and §14.5: every closed run replaces both parts; one group per part and account.
            cerradas = [c for c in self.corridas.values()
                        if (c.conjunto, c.empresa, c.estado) == (conjunto, empresa, "cerrada")]
            ultima = max(cerradas, key=lambda c: c.run_id) if cerradas else None
            por_grupo: dict[str, list[dict[str, Any]]] = {}
            for parte, prefijo in (("cuentas_por_pagar", "cxp"), ("saldos_favor", "sf")):
                for f in (ultima.filas(parte) if ultima else []):
                    por_grupo.setdefault(f"{prefijo}-{f['cuenta']}", []).append(f)
            return [{"clave": clave, "filas": len(filas), "sumas": {"saldo": suma([f["saldo"] for f in filas], 2)},
                     "nulos": {"fecha_vencimiento": sum(1 for f in filas if f["fecha_vencimiento"] is None)}}
                    for clave, filas in sorted(por_grupo.items())]
        if conjunto == "CARTERA":
            corrida = self._ultima_completa(conjunto, empresa)
            filas = corrida.filas("cartera") if corrida else []
            return [{"clave": "actual", "filas": len(filas),
                     "sumas": {"saldo": suma([f["saldo"] for f in filas], 2)}, "nulos": {}}]
        lineas: dict[tuple, dict[str, Any]] = {}
        for c in sorted(self.corridas.values(), key=lambda c: c.run_id):
            if (c.conjunto, c.empresa, c.estado) != ("VENTAS", empresa, "cerrada"):
                continue
            recibidas = {(f["tipo_objeto"], f["doc_entry"], f["linea"]): f for f in c.filas("ventas")}
            if c.tipo == "complemento":  # only the filled columns of lines it already has (§10.5)
                for llave, f in recibidas.items():
                    if llave in lineas:
                        lineas[llave].update({k: v for k, v in f.items() if k not in _LLAVE_Y_FECHA})
                continue
            if c.tipo != "historico":  # the nightly run replaces its window (§10.2)
                lineas = {k: v for k, v in lineas.items() if v["fecha_contabilizacion"] < (c.ventana_desde or "")}
            lineas.update({llave: dict(f) for llave, f in recibidas.items()})
        por_mes: dict[str, list[dict[str, Any]]] = {}
        for f in lineas.values():
            dia = date.fromisoformat(f["fecha_contabilizacion"])
            if (desde is None or desde <= dia) and (hasta is None or dia <= hasta):
                por_mes.setdefault(f["fecha_contabilizacion"][:7], []).append(f)
        return [
            {"clave": mes, "filas": len(filas),
             "sumas": {"total": suma([f["total"] for f in filas], 2),
                       "cantidad": suma([f["cantidad"] for f in filas], 6)},
             "nulos": {n: sum(1 for f in filas if f.get(n) is None) for n in ("kilos", "codigo_envio")}}
            for mes, filas in sorted(por_mes.items())
        ]

    def _comparar(self, datos: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        errores: dict[str, list[str]] = {}
        self._consulta(datos, errores)
        comparada_en = datos.get("comparada_en")
        try:
            momento = datetime.fromisoformat(comparada_en) if isinstance(comparada_en, str) else None
        except ValueError:
            momento = None
        if momento is None or momento.tzinfo is None:
            errores["comparada_en"] = ["comparada_en debe ser una hora con zona."]
        cuadra, diferencias = datos.get("cuadra"), datos.get("diferencias")
        if not isinstance(cuadra, bool):
            errores["cuadra"] = ["cuadra debe ser booleano."]
        if not isinstance(diferencias, list) or len(diferencias) > MAX_DIFERENCIAS:
            errores["diferencias"] = [f"diferencias debe ser una lista de hasta {MAX_DIFERENCIAS}."]
        else:
            if isinstance(cuadra, bool) and cuadra == bool(diferencias):
                errores["diferencias"] = ["cuadra true va sin diferencias y false con al menos una."]
            for i, d in enumerate(diferencias):
                if not isinstance(d, dict) or set(d) != LLAVES_DIFERENCIA:
                    errores[f"diferencias.{i}"] = ["Una diferencia lleva clave, campo, sap y mysql."]
                    continue
                for llave, largo in LARGOS_DIFERENCIA.items():
                    valor = d[llave]
                    if valor is None and llave in ("sap", "mysql"):
                        continue
                    minimo = 1 if llave in ("clave", "campo") else 0
                    if not isinstance(valor, str) or not minimo <= len(valor) <= largo:
                        errores[f"diferencias.{i}.{llave}"] = [f"{llave} es texto de hasta {largo} caracteres."]
        if errores:
            raise _Error(422, {"message": "La comparación no cumple el contrato.",
                               "errors": dict(list(errores.items())[:50])})
        self.comparaciones.append(datos)
        return 201, {"id": len(self.comparaciones)}

    def _iniciar(self, datos: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        conjunto, empresa, tipo = datos.get("conjunto"), datos.get("empresa"), datos.get("tipo")
        partes = datos.get("partes")
        solicitudes = datos.get("solicitudes")
        if conjunto not in PARTES:
            raise _rechazo("Conjunto desconocido.", "conjunto")
        if empresa not in ("SGX", "SDC"):
            raise _rechazo("Empresa desconocida.", "empresa")
        if tipo not in ("completa", "solicitud", *TIPOS_CON_RANGO):
            raise _rechazo("Tipo inválido.", "tipo")
        if tipo in TIPOS_CON_RANGO and conjunto != "VENTAS":
            raise _rechazo(f"Solo VENTAS tiene corridas {tipo}.", "tipo")
        if not isinstance(partes, dict) or not partes:
            raise _rechazo("partes es obligatorio.", "partes")
        for parte, modo in partes.items():
            if parte not in PARTES[conjunto] or modo not in ("todo", "cambios"):
                raise _rechazo(f"Parte o modo inválido: {parte}.", f"partes.{parte}")
        # Contrato §4.1: Derivados no tiene lista de precios pública y puede omitir precios.
        omitibles = {"precios"} if (empresa, conjunto) == ("SDC", "MAESTROS") else set()
        if tipo in ("completa", *TIPOS_CON_RANGO) and (
            not set(PARTES[conjunto]) - omitibles <= set(partes) or set(partes.values()) != {"todo"}
        ):
            raise _rechazo("Una corrida completa lleva todas las partes en modo todo.", "partes")
        if not isinstance(solicitudes, list):
            raise _rechazo("solicitudes debe ser una lista.", "solicitudes")
        if tipo in TIPOS_CON_RANGO and solicitudes:
            raise _rechazo(f"Una corrida {tipo} no atiende solicitudes.", "solicitudes")
        for sid in solicitudes:
            solicitud = self.solicitudes.get(sid)
            if (
                solicitud is None
                or self.estado_solicitudes.get(sid) != "tomada"
                or (solicitud["empresa"], solicitud["conjunto"]) != (empresa, conjunto)
                or not _partes_que_necesita(conjunto, solicitud.get("parte"), omitibles) <= set(partes)
            ):
                raise _rechazo(f"La solicitud {sid} no corresponde a esta corrida.", "solicitudes")
        fecha_corte = datos.get("fecha_corte")
        if (conjunto in CONJUNTOS_CON_FECHA_CORTE) != (fecha_corte is not None):
            raise _rechazo("fecha_corte va solo, y siempre, en CARTERA y CUENTAS_POR_PAGAR.", "fecha_corte")
        if not datos.get("extraida_en"):
            raise _rechazo("extraida_en es obligatorio.", "extraida_en")
        # Contrato §4.1 y §12: ventana_desde va solo, y siempre, en VENTAS y PRODUCCION. El
        # robot ni siquiera manda la llave en los demás conjuntos.
        ventana_desde = datos.get("ventana_desde")
        if conjunto in CONJUNTOS_CON_VENTANA:
            if not isinstance(ventana_desde, str) or not _RE_FECHA.fullmatch(ventana_desde):
                raise _rechazo(f"{conjunto} lleva ventana_desde AAAA-MM-DD.", "ventana_desde")
        elif "ventana_desde" in datos:
            raise _rechazo("Solo VENTAS y PRODUCCION llevan ventana_desde.", "ventana_desde")
        if conjunto == "PRODUCCION" and empresa != "SGX":
            raise _rechazo("PRODUCCION es solo de SGX.", "empresa")
        ventana_hasta = self._ventana_hasta(tipo, datos, ventana_desde)
        if tipo == "historico":
            # Contrato §10.4: solo un rango vacío; si no, 409 sin run_id y no abre nada.
            cargadas = self.ventas_cargadas.get(empresa, ())
            if any(ventana_desde <= dia <= ventana_hasta for dia in cargadas):
                raise _Error(409, {"message": f"La empresa ya tiene ventas entre {ventana_desde} y "
                                              f"{ventana_hasta}: ese rango no se vuelve a cargar."})

        for corrida in self.corridas.values():
            if (corrida.conjunto, corrida.empresa, corrida.estado) == (conjunto, empresa, "abierta"):
                raise _Error(409, {"message": "Ya hay una corrida abierta.", "run_id": corrida.run_id})

        run_id = self.siguiente_run_id
        self.siguiente_run_id += 1
        self.corridas[run_id] = Corrida(
            run_id, conjunto, empresa, tipo, dict(partes), list(solicitudes),
            fecha_corte, datos["extraida_en"], ventana_desde=ventana_desde, ventana_hasta=ventana_hasta,
        )
        return 201, {"run_id": run_id, "estado": "abierta", "abierta_hasta": _hora_iso(self.reloj() + 1800)}

    def _ventana_hasta(self, tipo: str, datos: dict[str, Any], ventana_desde: str) -> str | None:
        """Contrato §4.1, §10.4 y §10.5: ventana_hasta va solo, y siempre, en una corrida
        historico o complemento, con las mismas reglas."""
        if tipo not in TIPOS_CON_RANGO:
            if "ventana_hasta" in datos:
                raise _rechazo("Solo una corrida historico o complemento lleva ventana_hasta.", "ventana_hasta")
            return None
        if not ventana_desde.endswith("-01"):
            raise _rechazo(f"En una corrida {tipo} es el primer día de un mes.", "ventana_desde")
        if tipo == "complemento" and ventana_desde < PRIMER_DIA_COMPLEMENTO:
            raise _rechazo(f"Una corrida complemento va desde {PRIMER_DIA_COMPLEMENTO}.", "ventana_desde")
        hasta = datos.get("ventana_hasta")
        if not isinstance(hasta, str) or not _RE_FECHA.fullmatch(hasta):
            raise _rechazo(f"Una corrida {tipo} lleva ventana_hasta AAAA-MM-DD.", "ventana_hasta")
        if hasta < ventana_desde or hasta[:7] != ventana_desde[:7]:
            raise _rechazo("Debe estar en el mismo mes de ventana_desde, desde ese día.", "ventana_hasta")
        if hasta >= self.inicio_ventana_nocturna():
            raise _rechazo("Debe ser anterior al inicio de la ventana nocturna.", "ventana_hasta")
        return hasta

    def _lote(self, corrida: Corrida, datos: dict[str, Any], cuerpo: bytes) -> tuple[int, dict[str, Any]]:
        batch, parte = datos.get("batch"), datos.get("parte")
        columns, rows = datos.get("columns"), datos.get("rows")
        if not isinstance(batch, int) or isinstance(batch, bool) or batch < 1:
            raise _rechazo("batch debe ser un entero desde 1.", "batch")
        sha = hashlib.sha256(cuerpo).hexdigest()
        previo = corrida.lotes.get(batch)
        if previo is not None:
            if previo.sha256 == sha:
                return 200, {"batch": batch, "rows": len(previo.rows), "duplicate": True}
            raise _Error(409, {"message": "El lote ya llegó con otro cuerpo.", "estado": corrida.estado})
        if parte not in corrida.partes:
            raise _rechazo("La parte no está en la corrida.", "parte")
        if not isinstance(columns, list) or not columns or len(set(columns)) != len(columns):
            raise _rechazo("columns inválidas.", "columns")
        if corrida.tipo == "complemento":
            if not COLUMNAS_COMPLEMENTO <= set(columns) <= COLUMNAS_COMPLEMENTO | OPCIONALES_COMPLEMENTO:
                raise _rechazo("Una corrida complemento lleva la llave, fecha_contabilizacion, kilos, "
                               "codigo_envio y, si quiere, ciudad_envio, familia_gsp, entrega y "
                               "unidad_medida.", "columns")
        elif self.columnas_por_parte and set(columns) != set(self.columnas_por_parte[parte]):
            raise _rechazo("columns no son las de la parte.", "columns")
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_FILAS:
            raise _rechazo(f"Un lote lleva de 1 a {MAX_FILAS} filas.", "rows")
        for i, fila in enumerate(rows):
            if not isinstance(fila, list) or len(fila) != len(columns):
                raise _rechazo("La fila no tiene un valor por columna.", f"rows.{i}")
        # Contrato §10.1 y §12: una fila anterior a ventana_desde hace rechazar el lote.
        columna = COLUMNA_VENTANA.get(parte)
        if corrida.ventana_desde is not None and columna in columns:
            posicion = columns.index(columna)
            for i, fila in enumerate(rows):
                if not isinstance(fila[posicion], str) or fila[posicion] < corrida.ventana_desde:
                    raise _rechazo("Fila anterior a ventana_desde.", f"rows.{i}.{columna}")
                if corrida.ventana_hasta is not None and fila[posicion] > corrida.ventana_hasta:
                    raise _rechazo("Fila posterior a ventana_hasta.", f"rows.{i}.{columna}")
        if parte == "cuentas_bancarias":
            self._revisar_cuentas(corrida, columns, rows)
        corrida.lotes[batch] = Lote(batch, parte, list(columns), rows, sha)
        return 201, {"batch": batch, "rows": len(rows)}

    def _revisar_cuentas(self, corrida: Corrida, columns: list[str], rows: list[list[Any]]) -> None:
        """Contract §15.4, «Validación de la API»: 422 with the row and the column, never the
        value. Own copy of the signed bytes, so as not to repeat a mistake of the robot."""
        for i, fila in enumerate(rows):
            f = dict(zip(columns, fila))

            def rechazar(columna: str, mensaje: str) -> _Error:
                return _rechazo(mensaje, f"rows.{i}.{columna}")

            if not isinstance(f["ultimos4"], str) or not _RE_ULTIMOS4.fullmatch(f["ultimos4"]):
                raise rechazar("ultimos4", "ultimos4 son exactamente 4 dígitos.")
            if not isinstance(f["huella"], str) or not _RE_HUELLA.fullmatch(f["huella"]):
                raise rechazar("huella", "huella son 64 hexadecimales en minúscula.")
            sellado, firma = _de_base64(f["cifrado"]), _de_base64(f["firma"])
            if sellado is None or len(sellado) < 49:
                raise rechazar("cifrado", "cifrado no es un sobre en base64.")
            if firma is None or len(firma) != 64:
                raise rechazar("firma", "firma no es base64 de 64 bytes.")
            version = f["version_llave"]
            if not isinstance(version, int) or isinstance(version, bool) or version < 1:
                raise rechazar("version_llave", "version_llave es un entero positivo.")
            if not isinstance(f["firmado_en"], str) or not _RE_FIRMADO_EN.fullmatch(f["firmado_en"]):
                raise rechazar("firmado_en", "firmado_en es una hora UTC con Z y segundos enteros.")
            for columna in ("codigo_socio", "banco_codigo", "tipo_cuenta"):
                if isinstance(f[columna], str) and "|" in f[columna]:
                    raise rechazar(columna, f"{columna} no puede traer |.")
            for columna in ("cifrado", "tipo_cuenta", "banco_nombre"):
                valor = f[columna]
                if (isinstance(valor, str) and _RE_SOLO_DIGITOS.fullmatch(valor)
                        and sum(c.isdigit() for c in valor) >= 6):
                    raise rechazar(columna, f"{columna} parece un número de cuenta en claro.")
            if self.llave_verificacion is not None:
                try:
                    VerifyKey(self.llave_verificacion).verify(_mensaje_firmado(corrida.empresa, f, sellado), firma)
                except BadSignatureError:
                    raise rechazar("firma", "La firma no verifica.") from None

    def _cerrar(self, corrida: Corrida, datos: dict[str, Any], cuerpo: bytes) -> tuple[int, dict[str, Any]]:
        batches, filas = datos.get("batches"), datos.get("filas")
        if not isinstance(batches, int) or isinstance(batches, bool) or batches < 0:
            raise _rechazo("batches debe ser un entero.", "batches")
        if not isinstance(filas, dict) or not set(filas) <= set(corrida.partes):
            raise _rechazo("filas inválidas.", "filas")
        con_conteo = corrida.tipo in ("completa", *TIPOS_CON_RANGO)
        if con_conteo and not isinstance(datos.get("conteo_sap"), dict):
            raise _rechazo("conteo_sap es obligatorio en una corrida completa, historico o complemento.", "conteo_sap")
        if not con_conteo and "conteo_sap" in datos:
            raise _rechazo("conteo_sap solo va en una corrida completa, historico o complemento.", "conteo_sap")

        faltan = [n for n in range(1, batches + 1) if n not in corrida.lotes]
        recibidas = corrida.total_filas()
        sobran = [n for n in corrida.lotes if n > batches]
        if faltan or sobran or any(recibidas.get(p, 0) != filas.get(p, 0) for p in corrida.partes):
            raise _Error(409, {"message": "Faltan lotes o las filas no cuadran.", "faltan": faltan})
        vacias = [p for p, modo in corrida.partes.items()
                  if modo == "todo" and recibidas.get(p, 0) == 0 and p not in PUEDEN_LLEGAR_VACIAS]
        if vacias:
            self._terminar(corrida, "fallida", f"Parte todo sin filas: {', '.join(vacias)}")
            raise _rechazo("Una parte todo llegó sin filas.", f"filas.{vacias[0]}")

        if corrida.tipo == "complemento":
            self._revisar_complemento(corrida, datos.get("conteo_sap") or {}, recibidas)
        corrida.conteo_sap = datos.get("conteo_sap")
        self._terminar(corrida, "cerrada")
        if corrida.conjunto == "VENTAS" and corrida.tipo != "complemento":  # no carga ventas nuevas
            self.ventas_cargadas.setdefault(corrida.empresa, set()).update(
                f["fecha_contabilizacion"] for f in corrida.filas("ventas")
            )
        respuesta: dict[str, Any] = {
            "run_id": corrida.run_id,
            "estado": "cerrada",
            "aplicada_en": _hora_iso(self.reloj()),
        }
        if con_conteo:
            conteo_sap = corrida.conteo_sap or {}
            respuesta["conteo"] = {
                p: {
                    "sap": conteo_sap.get(p),
                    "recibidas": recibidas[p],
                    "activas_mysql": recibidas[p],
                    "cuadra": conteo_sap.get(p) == recibidas[p],
                }
                for p in corrida.partes
            }
        return 200, respuesta

    def _revisar_complemento(self, corrida: Corrida, conteo_sap: dict[str, Any], recibidas: dict[str, int]) -> None:
        """Contrato §10.5: el conteo de SAP y las llaves de MySQL deben cuadrar; si no, 422 y
        la corrida queda fallida sin cambiar nada."""
        if conteo_sap.get("ventas") != recibidas.get("ventas", 0):
            self._terminar(corrida, "fallida", "conteo_sap no cuadra")
            raise _rechazo("conteo_sap no es igual a las filas recibidas.", "conteo_sap.ventas")
        descuadre = self.descuadres_complemento.get((corrida.empresa, corrida.ventana_desde or ""))
        if descuadre:
            sobran, faltan = descuadre
            self._terminar(corrida, "fallida", "las líneas no cuadran con MySQL")
            mensaje = f"Las líneas no cuadran con MySQL: sobran {sobran} y faltan {faltan}."
            raise _Error(422, {"message": mensaje, "errors": {"filas.ventas": [mensaje]},
                               "sobran": sobran, "faltan": faltan})

    def _fallar(self, corrida: Corrida, datos: dict[str, Any], cuerpo: bytes) -> tuple[int, dict[str, Any]]:
        error = datos.get("error")
        if not isinstance(error, str) or not error or len(error) > 1000:
            raise _rechazo("error va de 1 a 1.000 caracteres.", "error")
        if corrida.conjunto == "TESORERIA" and _RE_TRAMO_DE_DIGITOS.search(error):
            # §15.4: the panel shows the runs, so no stretch of 6 digits or more.
            raise _rechazo("error parece traer un número de cuenta.", "error")
        self._terminar(corrida, "fallida", error)
        return 200, {"run_id": corrida.run_id, "estado": "fallida"}

    def _terminar(self, corrida: Corrida, estado: str, error: str | None = None) -> None:
        corrida.estado = estado
        corrida.error = error
        for sid in corrida.solicitudes:
            self.estado_solicitudes[sid] = "terminada" if estado == "cerrada" else "fallida"
