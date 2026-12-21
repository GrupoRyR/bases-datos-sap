"""Diagnóstico (--diagnostico): lo corre el usuario para ver cifras antes de cargar.

Por empresa extrae cada parte de MAESTROS (completa), CARTERA, VENTAS y PEDIDOS con su
COUNT(*), la lista de listas de precios (OPLN) y en qué cuentas están las líneas abiertas
de los proveedores, sin filtro de cuentas (cxp_por_cuenta: líneas, proveedores y saldo por
cuenta, tipo de transacción, moneda y prefijo; en el log, solo cuentas y líneas) y cómo guarda
SAP las cuentas bancarias de los socios (OCRB, pedido de Tesorería 20261203-tesoreria-008):
por grupo del socio (proveedores activos por prefijo EM, PN, PE u OTRO; INACTIVO; NO_PROVEEDOR),
cuántos socios y cuentas hay, cuántas con número, cuántos con varias o con cuenta por defecto
(cuentas_bancarias) y cuántas con la columna cifrada llena (cuentas_bancarias_cifradas, aparte
porque el nombre de esa columna no está confirmado). Solo conteos: ningún número, banco ni
código de socio. También cuenta cómo están las cuentas de los empleados en OHEM
(cuentas_empleados, orden 20261204-bases-sap-031): empleados, activos y retirados, cuántos
con cuenta en claro o cifrada y con banco, cuántos ligados a un socio por BPLink o
U_HBT_CardCode (a un proveedor EM, a otro socio o a un código sin socio) y cuántos
proveedores EM activos no tienen empleado. Solo conteos: ni cuenta, ni cédula, ni nombre,
ni código. Para el Panel (orden 20261204-bases-sap-036) suma por mes y canal las ventas del
robot frente al reporte VENTAS_DETALLADAS de SAP, con lo que ese reporte deja fuera y lo que
repite por sus uniones (ventas_vs_reporte), y cuenta por tipo de documento si las facturas y
notas crédito traen la ciudad de envío (ciudad_envio). Para comprobar VENTAS neta contra
contabilidad (orden 20261204-bases-sap-037, punto A.5) suma por mes y cuenta de ingreso el
Crédito - Débito del libro mayor, por tipo de transacción y por fecha del documento, junto a
VENTAS neta del mes (ventas_vs_contabilidad). Para la plantilla DTW de pago efectuado
de Tesorería (pedido 20261204-tesoreria-008, orden 20261204-bases-sap-037) trae la
configuración de pagos: las series del objeto 46 en NNM1 (series_pago_efectuado: serie, nombre,
indicador y bloqueo), su serie por defecto en ONNM (series_pago_efectuado_defecto, aparte porque
ONNM no está confirmada en el catálogo) y los bancos propios de DSC1 con su cuenta de mayor
(bancos_propios: banco, nombre, cuenta de mayor, su nombre y cuántas cuentas), sin el número de
cuenta bancaria. Para el Panel (orden 20261209-bases-sap-044) cuenta los artículos activos
con y sin país de origen (OITM.CountryOrg) y cuántos países distintos hay (pais_origen), sin
códigos ni nombres. Para la pregunta del Panel 20261210-panel-002 (orden 20261211-bases-sap-050)
lista los textos de unidad de medida (unitMsr) de las líneas de facturas y notas crédito de D1
(SOCIO_D1) desde DESDE_D1, con cuántas líneas trae cada uno (unidades_d1, las dos empresas), y en
Derivados las series de las entregas de esa ventana con cuántas son base de facturas de D1
(entregas_series) y cuántos números de entrega se repiten entre series (entregas_repetidas); solo
conteos, textos de unidad y nombres de serie. Para el maestro de beneficiarios de Tesorería (orden
20261211-bases-sap-052, tarea TB-01) cuenta, en todos los proveedores sin EM y en los activos, cuántos
tienen correo en OCRD.E_Mail, si parece válido o trae varios, cuántos solo lo tienen en su contacto
por defecto (OCPR.E_MailL), cuántos no tienen ninguno y, para comparar, cuántos tienen el correo de
factura electrónica (U_HBT_MailRecep_FE; si el campo no existe en la empresa, la consulta se repite
con esa columna en NULL y el log lo dice) (correos_proveedores); solo conteos. Para la pregunta
de Tesorería 20261214-tesoreria-013 (orden 20261214-bases-sap-053) cuenta y suma los pagos
efectuados no cancelados de los últimos DIAS_PAGOS días (OVPM y sus líneas VPM2): por DocType, si
los de proveedor se cruzan con facturas o quedan a cuenta, por medio de pago y por cuenta de mayor
de la transferencia, con una muestra de hasta 3 pagos por caso y DocType (número y fecha del
pago, nada del tercero) (pagos_efectuados); en el log, solo conteos. Para Compras y la app
contable (tarea BC-01 de bases-compras) cuenta los proveedores (OCRD con CardType S) por grupo (EM o
resto) y alcance (activos o todos): por U_HBT_TipDoc, por patrón del NIT (LicTradNum, clasificado
dentro de HANA) y por los dos cruzados (nit_proveedores), y cuántas órdenes de compra (OPOR) tienen
llenos U_SGX_IdPedidoApp y U_hbt_NumPedidoInterno (opor_campos; si un campo no existe en la empresa,
la consulta se repite con NULL en sus columnas y el log lo dice); solo conteos, ningún código,
nombre ni NIT. En Segurex (la
empresa de PRODUCCION) cuenta además cómo se fechan las entradas de producto terminado de los
últimos 30 días
(produccion_fechas: DocDate igual a CreateDate, un día antes u otra diferencia) y, sobre
las mismas entradas, si otra fecha (TaxDate o los reportes de tiempo de BEAS_ARBZEIT)
guarda el día real del trabajo frente al DocDate (produccion_fecha_real); solo conteos,
que también quedan en el log. Nunca envía nada a la API:
este módulo no importa el cliente de la API y no necesita su configuración.

VENTAS pide su ventana a HANA antes y después de la consulta, como la corrida
real (contrato §10.1), y la deja en la columna ventana_desde del resumen. Si
cambió, o si una fila cae antes de ella, queda como error de la parte: aquí no
se repite la consulta, basta con volver a correr el diagnóstico.

    _DIAGNOSTICO\\<EMPRESA>\\<parte>\\aaaa-mm-dd_hhmm.csv
    _DIAGNOSTICO\\<EMPRESA>\\listas_precios\\aaaa-mm-dd_hhmm.csv
    _DIAGNOSTICO\\<EMPRESA>\\cxp_por_cuenta\\aaaa-mm-dd_hhmm.csv
        cuenta;tipo_transaccion;moneda;prefijo;lineas;proveedores;saldo
    _DIAGNOSTICO\\<EMPRESA>\\cuentas_bancarias\\aaaa-mm-dd_hhmm.csv
        grupo;socios;socios_con_cuenta;socios_varias_cuentas;cuentas;cuentas_con_numero;
        socios_con_defecto;socios_con_defecto_cifrada
    _DIAGNOSTICO\\<EMPRESA>\\cuentas_bancarias_cifradas\\aaaa-mm-dd_hhmm.csv  grupo;cuentas;cuentas_cifradas
    _DIAGNOSTICO\\<EMPRESA>\\cuentas_empleados\\aaaa-mm-dd_hhmm.csv
        una fila con los conteos de queries/diagnostico/cuentas_empleados.sql
    _DIAGNOSTICO\\<EMPRESA>\\ventas_vs_reporte\\aaaa-mm-dd_hhmm.csv
        mes;canal y las sumas de queries/diagnostico/ventas_vs_reporte.sql
    _DIAGNOSTICO\\<EMPRESA>\\ciudad_envio\\aaaa-mm-dd_hhmm.csv
        tipo y los conteos de queries/diagnostico/ciudad_envio.sql
    _DIAGNOSTICO\\<EMPRESA>\\ventas_vs_contabilidad\\aaaa-mm-dd_hhmm.csv
        mes;cuenta y las sumas de queries/diagnostico/ventas_vs_contabilidad.sql
    _DIAGNOSTICO\\<EMPRESA>\\series_pago_efectuado\\aaaa-mm-dd_hhmm.csv  serie;nombre_serie;indicador;bloqueada
    _DIAGNOSTICO\\<EMPRESA>\\series_pago_efectuado_defecto\\aaaa-mm-dd_hhmm.csv  serie_por_defecto
    _DIAGNOSTICO\\<EMPRESA>\\bancos_propios\\aaaa-mm-dd_hhmm.csv
        banco;nombre_banco;cuenta_mayor;nombre_cuenta_mayor;cuentas
    _DIAGNOSTICO\\<EMPRESA>\\pais_origen\\aaaa-mm-dd_hhmm.csv
        articulos_activos;con_pais;sin_pais;paises_distintos
    _DIAGNOSTICO\\<EMPRESA>\\unidades_d1\\aaaa-mm-dd_hhmm.csv       unidad_medida;lineas
    _DIAGNOSTICO\\<EMPRESA>\\correos_proveedores\\aaaa-mm-dd_hhmm.csv
        alcance;proveedores;con_correo;con_correo_valido;con_varios;solo_contacto;con_correo_fe;
        sin_ninguno
    _DIAGNOSTICO\\<EMPRESA>\\pagos_efectuados\\aaaa-mm-dd_hhmm.csv    seccion;clave;pagos;total
    _DIAGNOSTICO\\<EMPRESA>\\nit_proveedores\\aaaa-mm-dd_hhmm.csv     seccion;clave;cantidad
        tipo_documento   <grupo>|<alcance>|<U_HBT_TipDoc o (vacio)>
        patron_nit       <grupo>|<alcance>|<patrón de PATRONES_NIT>
        patron_por_tipo  <grupo>|<alcance>|<patrón>|<U_HBT_TipDoc o (vacio)>
        (grupo EM o resto; alcance activos o todos)
    _DIAGNOSTICO\\<EMPRESA>\\opor_campos\\aaaa-mm-dd_hhmm.csv
        ordenes;id_pedido_app_lleno;id_pedido_app_vacio;pedido_interno_lleno;pedido_interno_vacio
        (las dos de un campo que no existe en la empresa, vacías)
    _DIAGNOSTICO\\SDC\\entregas_series\\aaaa-mm-dd_hhmm.csv         serie;nombre_serie;entregas;entregas_d1
    _DIAGNOSTICO\\SDC\\entregas_repetidas\\aaaa-mm-dd_hhmm.csv      alcance;numeros_repetidos
    _DIAGNOSTICO\\SGX\\produccion_fechas\\aaaa-mm-dd_hhmm.csv      relacion;documentos
    _DIAGNOSTICO\\SGX\\produccion_fecha_real\\aaaa-mm-dd_hhmm.csv  fuente;relacion;documentos
    _DIAGNOSTICO\\resumen\\aaaa-mm-dd_hhmm.csv
        empresa;conjunto;parte;filas;conteo_sap;activos;inactivos;ventana_desde;error

Una parte que falla no detiene a las demás: su error (corto y sin valores de
SAP) queda en el resumen. Retención: 90 días. Dos fases: `Diagnostico.__call__`
lee con la VPN arriba y `Diagnostico.escribir()` guarda con la VPN abajo.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable

import consultas
import esquema
import hana
from carpeta import DIAGNOSTICO, Carpeta, texto_crudo
from config import Config, EmpresaHana
from extraccion import FalloTrabajo, leer_ventana, mensaje_seguro, revisar_ventana
from registro import obtener

log = obtener("diagnostico")

LISTAS_PRECIOS = "listas_precios"
CONSULTA_LISTAS = "diagnostico/listas_precios.sql"
CXP_POR_CUENTA = "cxp_por_cuenta"
CONSULTA_CXP_POR_CUENTA = "diagnostico/cxp_por_cuenta.sql"
CUENTAS_BANCARIAS = "cuentas_bancarias"
CONSULTA_CUENTAS_BANCARIAS = "diagnostico/cuentas_bancarias.sql"
CUENTAS_CIFRADAS = "cuentas_bancarias_cifradas"
CONSULTA_CUENTAS_CIFRADAS = "diagnostico/cuentas_bancarias_cifradas.sql"
CUENTAS_EMPLEADOS = "cuentas_empleados"
CONSULTA_CUENTAS_EMPLEADOS = "diagnostico/cuentas_empleados.sql"
VENTAS_VS_REPORTE = "ventas_vs_reporte"
CONSULTA_VENTAS_VS_REPORTE = "diagnostico/ventas_vs_reporte.sql"
# Sumas de ventas_vs_reporte que el log muestra para toda la ventana.
SUMAS_VENTAS_VS_REPORTE = (
    "total_robot", "total_reporte", "total_robot_sin_fila_en_reporte", "total_extra_por_repeticion",
    "total_formula_solo_impuesto", "total_robot_sin_fila_servicio",
)
CIUDAD_ENVIO = "ciudad_envio"
CONSULTA_CIUDAD_ENVIO = "diagnostico/ciudad_envio.sql"
VENTAS_VS_CONTABILIDAD = "ventas_vs_contabilidad"
CONSULTA_VENTAS_VS_CONTABILIDAD = "diagnostico/ventas_vs_contabilidad.sql"
# Clases de cuenta de ventas_vs_contabilidad que se comparan con VENTAS neta.
CLASES_DE_VENTA = ("venta", "devolucion", "otro_operacional")
# Diferencia mensual (en %) por encima de la cual el log nombra el mes.
MARGEN_CONTABILIDAD = Decimal("0.5")
SERIES_PAGO = "series_pago_efectuado"
CONSULTA_SERIES_PAGO = "diagnostico/series_pago_efectuado.sql"
SERIES_PAGO_DEFECTO = "series_pago_efectuado_defecto"
CONSULTA_SERIES_PAGO_DEFECTO = "diagnostico/series_pago_efectuado_defecto.sql"
BANCOS_PROPIOS = "bancos_propios"
CONSULTA_BANCOS_PROPIOS = "diagnostico/bancos_propios.sql"
PAIS_ORIGEN = "pais_origen"
CONSULTA_PAIS_ORIGEN = "diagnostico/pais_origen.sql"
# D1 y su ventana (orden 20261211-bases-sap-050, pregunta del Panel 20261210-panel-002). Las
# consultas los traen como literales marcados (-- @socio_d1, -- @desde_d1) para correr tal cual en
# el Query Manager; sql_d1 los cambia por estos valores, que son los que valen.
SOCIO_D1 = "CN1046AS"
DESDE_D1 = date(2025, 1, 1)
_RE_SOCIO_D1 = re.compile(r"'[^'\n]*'(?=[ \t]*--[ \t]*@socio_d1\b)")
_RE_DESDE_D1 = re.compile(r"'\d{4}-\d{2}-\d{2}'(?=[ \t]*--[ \t]*@desde_d1\b)")
ENTREGAS_SERIES = "entregas_series"
CONSULTA_ENTREGAS_SERIES = "diagnostico/entregas_series.sql"
ENTREGAS_REPETIDAS = "entregas_repetidas"
CONSULTA_ENTREGAS_REPETIDAS = "diagnostico/entregas_repetidas.sql"
# Alcances de entregas_repetidas.sql, en el orden del log; uno que no sale va en 0.
ALCANCES_REPETIDAS = ("todas", "d1")
# Empresas con entregas de D1 (las «mulas» del Panel son de Derivados).
EMPRESAS_ENTREGAS = ("SDC",)
UNIDADES_D1 = "unidades_d1"
CONSULTA_UNIDADES_D1 = "diagnostico/unidades_d1.sql"
CORREOS_PROVEEDORES = "correos_proveedores"
CONSULTA_CORREOS_PROVEEDORES = "diagnostico/correos_proveedores.sql"
# Alcances de correos_proveedores.sql, en el orden del log.
ALCANCES_CORREOS = ("todos", "activos")
# Campo de usuario del correo de factura electrónica: puede no existir en una empresa. Su columna
# va marcada (-- @correo_fe) para que sql_sin_correo_fe la cambie por NULL.
CAMPO_CORREO_FE = "U_HBT_MailRecep_FE"
COLUMNA_CORREO_FE = "con_correo_fe"
PAGOS_EFECTUADOS = "pagos_efectuados"
CONSULTA_PAGOS_EFECTUADOS = "diagnostico/pagos_efectuados.sql"
# Ventana de pagos_efectuados.sql (ADD_DAYS(CURRENT_DATE, -182)), para el texto del log.
DIAS_PAGOS = 182
# Secciones de pagos_efectuados.sql; los casos de cruce y los medios van en este orden en el log y
# uno sin pagos va en 0.
SECCIONES_PAGOS = ("doc_type", "cruce", "medio", "cuenta_transferencia", "muestra")
CASOS_CRUCE = ("con_facturas", "solo_otras_lineas", "a_cuenta", "mixto")
MEDIOS_PAGO = ("transferencia", "efectivo", "cheque", "tarjeta")
NIT_PROVEEDORES = "nit_proveedores"
CONSULTA_NIT_PROVEEDORES = "diagnostico/nit_proveedores.sql"
# Secciones, grupos, alcances y patrones del NIT de nit_proveedores.sql, en el orden del log; un
# patrón sin proveedores va en 0.
SECCIONES_NIT = ("tipo_documento", "patron_nit", "patron_por_tipo")
GRUPOS_NIT = ("resto", "EM")
ALCANCES_NIT = ("activos", "todos")
PATRONES_NIT = ("vacio_o_na", "digitos_guion_dv", "solo_digitos", "guion_no_ascii", "puntos_miles",
                "letras_o_prefijo", "otra_puntuacion")
OPOR_CAMPOS = "opor_campos"
CONSULTA_OPOR_CAMPOS = "diagnostico/opor_campos.sql"
# Campos de usuario de OPOR que pueden no existir en una empresa -> su marca (-- @marca) en las dos
# columnas que los nombran, en el orden del log; sql_sin_campo las cambia por NULL.
CAMPOS_OPOR = {"U_SGX_IdPedidoApp": "opor_id_pedido_app", "U_hbt_NumPedidoInterno": "opor_pedido_interno"}
COLUMNAS_CAMPOS_OPOR = {
    "U_SGX_IdPedidoApp": ("id_pedido_app_lleno", "id_pedido_app_vacio"),
    "U_hbt_NumPedidoInterno": ("pedido_interno_lleno", "pedido_interno_vacio"),
}
PRODUCCION_FECHAS = "produccion_fechas"
CONSULTA_FECHAS = "diagnostico/produccion_fechas.sql"
# Casos de produccion_fechas.sql, en el orden del log; uno sin documentos va en 0.
CASOS_FECHAS = ("igual", "un_dia_antes", "otra")
PRODUCCION_FECHA_REAL = "produccion_fecha_real"
CONSULTA_FECHA_REAL = "diagnostico/produccion_fecha_real.sql"
# Fuentes y relaciones de produccion_fecha_real.sql, en el orden del log; una combinación
# sin documentos va en 0.
FUENTES_FECHA_REAL = ("oign_taxdate", "arbzeit_inicio", "arbzeit_fin", "arbzeit_docdate")
RELACIONES_FECHA_REAL = ("igual", "un_dia_antes", "antes_mas", "despues", "sin_dato")
COLUMNAS_RESUMEN = [
    "empresa", "conjunto", "parte", "filas", "conteo_sap", "activos", "inactivos", "ventana_desde", "error",
]


def sql_d1(sql: str) -> str:
    """La consulta con SOCIO_D1 y DESDE_D1 en lugar de sus literales marcados. Falla si no trae
    los dos marcadores: así nunca corre con un socio o una fecha que no son los de aquí."""
    if not re.fullmatch(r"[A-Za-z0-9]+", SOCIO_D1):
        raise ValueError(f"SOCIO_D1 no es un código de socio válido: {SOCIO_D1!r}")
    sql, socios = _RE_SOCIO_D1.subn(f"'{SOCIO_D1}'", sql)
    sql, fechas = _RE_DESDE_D1.subn(f"'{DESDE_D1.isoformat()}'", sql)
    if not socios or not fechas:
        raise ValueError("La consulta de D1 no trae los marcadores -- @socio_d1 y -- @desde_d1.")
    return sql


def sql_sin_campo(sql: str, campo: str, marca: str) -> str:
    """La consulta con NULL en lugar de cada columna marcada -- @<marca> (la expresión de la línea,
    hasta su AS "<etiqueta>"). Falla si no trae la marca o si el campo sigue en el código: así la
    repetición nunca lo vuelve a pedir."""
    patron = re.compile(
        r'^([ \t]*)(?!--)\S[^\n]*?([ \t]+AS[ \t]+"[^"]+")(?=[^\n]*--[ \t]*@' + re.escape(marca) + r'\b)', re.M
    )
    sql, marcadas = patron.subn(r"\1NULL\2", sql)
    if not marcadas or campo in re.sub(r"--[^\n]*", "", sql):
        raise ValueError(f"La consulta no trae {campo} solo en columnas marcadas -- @{marca}.")
    return sql


def sql_sin_correo_fe(sql: str) -> str:
    """La consulta con NULL en lugar de cada columna marcada -- @correo_fe (sql_sin_campo)."""
    return sql_sin_campo(sql, CAMPO_CORREO_FE, "correo_fe")


@dataclass
class ParteDiagnostico:
    empresa: str
    conjunto: str
    parte: str
    columnas: list[str] = field(default_factory=list)
    filas: list[list[Any]] | None = None  # None: la consulta no llegó a traer filas
    conteo_sap: int | None = None
    activos: int | None = None
    inactivos: int | None = None
    ventana_desde: str | None = None  # solo las partes con ventana: la que dio HANA
    error: str | None = None

    def resumen(self) -> list[Any]:
        return [
            self.empresa, self.conjunto, self.parte,
            "" if self.filas is None else len(self.filas),
            "" if self.conteo_sap is None else self.conteo_sap,
            "" if self.activos is None else self.activos,
            "" if self.inactivos is None else self.inactivos,
            self.ventana_desde or "",
            self.error or "",
        ]


@dataclass
class Diagnostico:
    cfg: Config
    momento: datetime  # hora de Bogotá de la ejecución: nombre de los CSV
    carpeta: Carpeta | None = None
    partes: list[ParteDiagnostico] = field(default_factory=list)
    fallos: list[tuple[str, str]] = field(default_factory=list)
    # Empresa -> documentos por caso de produccion_fechas (solo si la consulta salió bien).
    fechas_produccion: dict[str, dict[str, int]] = field(default_factory=dict)
    # Empresa -> fuente -> documentos por relación de produccion_fecha_real (si salió bien).
    fecha_real_produccion: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    # Empresa -> cuenta -> líneas abiertas de proveedores de cxp_por_cuenta (si salió bien).
    cxp_por_cuenta: dict[str, dict[str, int]] = field(default_factory=dict)
    # Empresa -> grupo del socio -> filas de OCRB de cuentas_bancarias (si salió bien).
    cuentas_bancarias: dict[str, dict[str, int]] = field(default_factory=dict)
    # Empresa -> (cuentas con la columna cifrada llena, cuentas) de cuentas_bancarias_cifradas.
    cuentas_cifradas: dict[str, tuple[int, int]] = field(default_factory=dict)
    # Empresa -> columna -> conteo de cuentas_empleados (si salió bien).
    cuentas_empleados: dict[str, dict[str, int]] = field(default_factory=dict)
    # Empresa -> meses y sumas de toda la ventana de ventas_vs_reporte (si salió bien).
    ventas_vs_reporte: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Empresa -> tipo de documento -> conteos de ciudad_envio (si salió bien).
    ciudad_envio: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    # Empresa -> mes -> (neto contable de CLASES_DE_VENTA, VENTAS neta) (si salió bien).
    ventas_vs_contabilidad: dict[str, dict[str, tuple[Decimal, Decimal]]] = field(default_factory=dict)
    # Empresa -> series del pago efectuado: (serie, nombre, indicador, bloqueada) (si salió bien).
    series_pago: dict[str, list[tuple[str, ...]]] = field(default_factory=dict)
    # Empresa -> series por defecto del pago efectuado en ONNM (si salió bien).
    series_pago_defecto: dict[str, list[str]] = field(default_factory=dict)
    # Empresa -> (banco, cuenta de mayor, cuentas) de bancos_propios (si salió bien).
    bancos_propios: dict[str, list[tuple[str, str, int]]] = field(default_factory=dict)
    # Empresa -> columna -> conteo de pais_origen (si salió bien).
    pais_origen: dict[str, dict[str, int]] = field(default_factory=dict)
    # Empresa -> (serie, nombre, entregas, entregas de D1) de entregas_series (si salió bien).
    entregas_series: dict[str, list[tuple[str, str, int, int]]] = field(default_factory=dict)
    # Empresa -> alcance -> números de entrega repetidos entre series (si salió bien).
    entregas_repetidas: dict[str, dict[str, int]] = field(default_factory=dict)
    # Empresa -> (texto de unidad, líneas) de unidades_d1, de más a menos líneas (si salió bien).
    unidades_d1: dict[str, list[tuple[str, int]]] = field(default_factory=dict)
    # Empresa -> alcance -> columna -> conteo de correos_proveedores (con_correo_fe None si el
    # campo no se pudo leer) (si salió bien).
    correos_proveedores: dict[str, dict[str, dict[str, int | None]]] = field(default_factory=dict)
    # Empresa -> error de la consulta con CAMPO_CORREO_FE, si se repitió sin él. Texto completo
    # del driver, como en _fallo: solo va al log local, nunca al resumen.
    sin_correo_fe: dict[str, str] = field(default_factory=dict)
    # Empresa -> sección -> clave -> pagos de pagos_efectuados (si salió bien).
    pagos_efectuados: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    # Empresa -> sección -> clave -> proveedores de nit_proveedores (si salió bien).
    nit_proveedores: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)
    # Empresa -> columna -> conteo de opor_campos (None en las de un campo que no existe) (si salió bien).
    opor_campos: dict[str, dict[str, int | None]] = field(default_factory=dict)
    # Empresa -> (campos de CAMPOS_OPOR que no se pudieron leer, error de la consulta tal cual), si se
    # repitió sin ellos. Texto completo del driver, como en _fallo: solo va al log local.
    opor_sin_campos: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.carpeta = self.carpeta or Carpeta(self.cfg.csv_dir)

    # --- FASE 1 -----------------------------------------------------------

    def __call__(self, conn: Any, empresa: str) -> None:
        empresa_cfg = self.cfg.hana.empresas[empresa]
        esquema_db = empresa_cfg.esquema
        for parte in esquema.PARTES.values():
            if not esquema.es_de_la_empresa(parte.conjunto, empresa):
                continue  # PRODUCCION es solo de Segurex (contrato §12)
            if parte.conjunto in esquema.CONJUNTOS_SIN_CSV:
                continue  # TESORERIA: ni se lee ni va a _DIAGNOSTICO (contrato §15.2)
            p = ParteDiagnostico(empresa, parte.conjunto, parte.nombre)
            self.partes.append(p)
            if parte.nombre == esquema.PRECIOS and empresa_cfg.sin_precios:
                # Como en la corrida real (contrato §4.1): no se pide y no es un fallo.
                p.error = (f"Omitida: {empresa} no tiene lista de precios pública "
                           f"({empresa_cfg.variable_lista_precios}).")
                continue
            try:
                if parte.columna_ventana:
                    self._leer_en_ventana(conn, empresa_cfg, parte, p)
                else:
                    self._leer_parte(conn, empresa_cfg, parte, p)
            except Exception as exc:
                self._fallo(p, exc)
        p = ParteDiagnostico(empresa, "DIAGNOSTICO", LISTAS_PRECIOS)
        self.partes.append(p)
        try:
            columnas, datos = hana.ejecutar(
                conn, consultas.leer(CONSULTA_LISTAS, esquema_db), f"{empresa} {LISTAS_PRECIOS}", esquema_db
            )
            p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
        except Exception as exc:
            self._fallo(p, exc)
        self._leer_cxp_por_cuenta(conn, empresa, esquema_db)
        self._leer_cuentas_bancarias(conn, empresa, esquema_db)
        self._leer_cuentas_empleados(conn, empresa, esquema_db)
        self._leer_ventas_vs_reporte(conn, empresa, esquema_db)
        self._leer_ciudad_envio(conn, empresa, esquema_db)
        self._leer_ventas_vs_contabilidad(conn, empresa, esquema_db)
        self._leer_configuracion_pagos(conn, empresa, esquema_db)
        self._leer_pais_origen(conn, empresa, esquema_db)
        self._leer_unidades_d1(conn, empresa, esquema_db)
        self._leer_correos_proveedores(conn, empresa, esquema_db)
        self._leer_pagos_efectuados(conn, empresa, esquema_db)
        self._leer_nit_proveedores(conn, empresa, esquema_db)
        self._leer_opor_campos(conn, empresa, esquema_db)
        if empresa in EMPRESAS_ENTREGAS:
            self._leer_entregas(conn, empresa, esquema_db)
        if esquema.es_de_la_empresa("PRODUCCION", empresa):
            self._leer_fechas_produccion(conn, empresa, esquema_db)
            self._leer_fecha_real_produccion(conn, empresa, esquema_db)

    def _leer_cxp_por_cuenta(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """En qué cuentas están las líneas abiertas de los proveedores, sin el filtro de
        cuentas ni de asientos de CUENTAS_POR_PAGAR, para decidir qué cuentas agregar."""
        p = ParteDiagnostico(empresa, "DIAGNOSTICO", CXP_POR_CUENTA)
        self.partes.append(p)
        try:
            columnas, datos = hana.ejecutar(
                conn, consultas.leer(CONSULTA_CXP_POR_CUENTA, esquema_db), f"{empresa} {CXP_POR_CUENTA}",
                esquema_db,
            )
            p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
            cuenta, lineas = columnas.index("cuenta"), columnas.index("lineas")
            por_cuenta: dict[str, int] = {}
            for f in datos:
                por_cuenta[str(f[cuenta])] = por_cuenta.get(str(f[cuenta]), 0) + int(f[lineas])
            self.cxp_por_cuenta[empresa] = dict(sorted(por_cuenta.items()))
        except Exception as exc:
            self._fallo(p, exc)

    def _leer_conteos(
        self, conn: Any, empresa: str, esquema_db: str, parte: str, consulta: str,
        procesar: Callable[[list[str], list[tuple]], None], preparar: Callable[[str], str] | None = None,
    ) -> None:
        """Una consulta de conteos del diagnóstico: guarda su parte y pasa columnas y filas a
        `procesar`. Si la consulta falla, o su respuesta no es la esperada (otra columna, un
        conteo que no es número), queda como error de la parte y lo demás sigue. `preparar`
        cambia el texto antes de correrlo (sql_d1 en las de D1)."""
        p = ParteDiagnostico(empresa, "DIAGNOSTICO", parte)
        self.partes.append(p)
        try:
            sql = consultas.leer(consulta, esquema_db)
            if preparar is not None:
                sql = preparar(sql)
            columnas, datos = hana.ejecutar(conn, sql, f"{empresa} {parte}", esquema_db)
            p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
            procesar(columnas, datos)
        except Exception as exc:
            self._fallo(p, exc)

    def _leer_cuentas_bancarias(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cuántas cuentas bancarias de socios (OCRB) hay por grupo del socio y cuántas tienen
        el número cifrado (pedido de Tesorería 20261203-tesoreria-008). Dos consultas: si la
        columna cifrada no existe con ese nombre, la primera igual sale."""

        def por_grupo(columnas: list[str], datos: list[tuple]) -> None:
            grupo, cuentas = columnas.index("grupo"), columnas.index("cuentas")
            self.cuentas_bancarias[empresa] = dict(sorted((str(f[grupo]), int(f[cuentas])) for f in datos))

        def cifradas(columnas: list[str], datos: list[tuple]) -> None:
            cuentas, llenas = columnas.index("cuentas"), columnas.index("cuentas_cifradas")
            self.cuentas_cifradas[empresa] = (
                sum(int(f[llenas]) for f in datos), sum(int(f[cuentas]) for f in datos)
            )

        self._leer_conteos(conn, empresa, esquema_db, CUENTAS_BANCARIAS, CONSULTA_CUENTAS_BANCARIAS, por_grupo)
        self._leer_conteos(conn, empresa, esquema_db, CUENTAS_CIFRADAS, CONSULTA_CUENTAS_CIFRADAS, cifradas)

    def _leer_cuentas_empleados(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cómo están las cuentas de los empleados en OHEM y cómo se ligan a su proveedor EM
        (orden 20261204-bases-sap-031). Una fila de conteos; ningún valor de OHEM."""

        def conteos(columnas: list[str], datos: list[tuple]) -> None:
            [fila] = datos
            self.cuentas_empleados[empresa] = {c: int(v) for c, v in zip(columnas, fila)}

        self._leer_conteos(conn, empresa, esquema_db, CUENTAS_EMPLEADOS, CONSULTA_CUENTAS_EMPLEADOS, conteos)

    def _leer_ventas_vs_reporte(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Las ventas del robot frente al reporte VENTAS_DETALLADAS de SAP, por mes y canal, con
        lo que el reporte deja fuera y lo que repite (pedido del Panel 20261204-panel-005)."""

        def sumas(columnas: list[str], datos: list[tuple]) -> None:
            filas = [dict(zip(columnas, f)) for f in datos]
            totales = {c: Decimal(0) for c in SUMAS_VENTAS_VS_REPORTE}
            for f in filas:
                for c in SUMAS_VENTAS_VS_REPORTE:
                    totales[c] += Decimal(str(f[c] or 0))
            self.ventas_vs_reporte[empresa] = {"meses": len({f["mes"] for f in filas}), **totales}

        self._leer_conteos(conn, empresa, esquema_db, VENTAS_VS_REPORTE, CONSULTA_VENTAS_VS_REPORTE, sumas)

    def _leer_ciudad_envio(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Si las facturas y notas crédito traen la ciudad de envío (CityS o el municipio de
        usuario U_HBT_MunMedS), por tipo de documento (pedido del Panel 20261204-panel-004)."""

        def conteos(columnas: list[str], datos: list[tuple]) -> None:
            tipo = columnas.index("tipo")
            self.ciudad_envio[empresa] = {
                str(f[tipo]): {c: int(v) for c, v in zip(columnas, f) if c != "tipo"} for f in datos
            }

        self._leer_conteos(conn, empresa, esquema_db, CIUDAD_ENVIO, CONSULTA_CIUDAD_ENVIO, conteos)

    def _leer_pais_origen(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cuántos artículos activos tienen país de origen (OITM.CountryOrg) y cuántos países
        distintos hay (pedido del Panel 20261209-panel-003). Una fila, solo conteos."""

        def conteos(columnas: list[str], datos: list[tuple]) -> None:
            [fila] = datos
            self.pais_origen[empresa] = {c: int(v) for c, v in zip(columnas, fila)}

        self._leer_conteos(conn, empresa, esquema_db, PAIS_ORIGEN, CONSULTA_PAIS_ORIGEN, conteos)

    def _leer_entregas(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Por serie, las entregas desde DESDE_D1 (por su fecha) y las de D1 (base de facturas de D1
        desde DESDE_D1, por la fecha de la factura, como el Panel saca la entrega), y cuántos
        números de entrega se repiten entre series (orden 20261211-bases-sap-050, pregunta del
        Panel 20261210-panel-002). Solo conteos y nombres de serie."""

        def series(columnas: list[str], datos: list[tuple]) -> None:
            i = [columnas.index(c) for c in ("serie", "nombre_serie", "entregas", "entregas_d1")]
            self.entregas_series[empresa] = [
                (texto_crudo(f[i[0]]), texto_crudo(f[i[1]]), int(f[i[2]]), int(f[i[3]])) for f in datos
            ]

        def repetidas(columnas: list[str], datos: list[tuple]) -> None:
            alcance, numeros = columnas.index("alcance"), columnas.index("numeros_repetidos")
            conteos = dict.fromkeys(ALCANCES_REPETIDAS, 0)
            conteos.update({str(f[alcance]): int(f[numeros]) for f in datos})
            self.entregas_repetidas[empresa] = conteos

        self._leer_conteos(conn, empresa, esquema_db, ENTREGAS_SERIES, CONSULTA_ENTREGAS_SERIES, series, sql_d1)
        self._leer_conteos(conn, empresa, esquema_db, ENTREGAS_REPETIDAS, CONSULTA_ENTREGAS_REPETIDAS, repetidas,
                           sql_d1)

    def _leer_unidades_d1(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Los textos distintos de unitMsr en las líneas de facturas y notas crédito de D1 desde
        DESDE_D1, con cuántas líneas trae cada uno (orden 20261211-bases-sap-050)."""

        def unidades(columnas: list[str], datos: list[tuple]) -> None:
            unidad, lineas = columnas.index("unidad_medida"), columnas.index("lineas")
            self.unidades_d1[empresa] = [(texto_crudo(f[unidad]), int(f[lineas])) for f in datos]

        self._leer_conteos(conn, empresa, esquema_db, UNIDADES_D1, CONSULTA_UNIDADES_D1, unidades, sql_d1)

    def _leer_correos_proveedores(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cuántos proveedores tienen correo en OCRD.E_Mail o en su contacto por defecto (orden
        20261211-bases-sap-052, tarea TB-01). Si la consulta falla tal cual y sale con
        CAMPO_CORREO_FE en NULL (sql_sin_correo_fe), el que faltaba era ese campo: con_correo_fe
        queda en None y el log lo dice. Si falla también así, ese es el error de la parte."""
        p = ParteDiagnostico(empresa, "DIAGNOSTICO", CORREOS_PROVEEDORES)
        self.partes.append(p)
        etiqueta = f"{empresa} {CORREOS_PROVEEDORES}"
        try:
            sql = consultas.leer(CONSULTA_CORREOS_PROVEEDORES, esquema_db)
            try:
                columnas, datos = hana.ejecutar(conn, sql, etiqueta, esquema_db)
            except Exception as exc:
                columnas, datos = hana.ejecutar(conn, sql_sin_correo_fe(sql), f"{etiqueta} sin {CAMPO_CORREO_FE}",
                                                esquema_db)
                self.sin_correo_fe[empresa] = str(exc)
            p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
            alcance = columnas.index("alcance")
            self.correos_proveedores[empresa] = {
                str(f[alcance]): {
                    c: None if v is None and c == COLUMNA_CORREO_FE else int(v)
                    for c, v in zip(columnas, f) if c != "alcance"
                }
                for f in datos
            }
        except Exception as exc:
            self._fallo(p, exc)

    def _leer_pagos_efectuados(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cómo se registran los pagos efectuados de los últimos DIAS_PAGOS días (orden
        20261214-bases-sap-053, pregunta de Tesorería 20261214-tesoreria-013). Una sección que no es
        de SECCIONES_PAGOS, un conteo o una suma que no es número dejan la parte en error."""

        def conteos(columnas: list[str], datos: list[tuple]) -> None:
            seccion, clave, pagos, total = (columnas.index(c) for c in ("seccion", "clave", "pagos", "total"))
            por_seccion: dict[str, dict[str, int]] = {s: {} for s in SECCIONES_PAGOS}
            for f in datos:
                if str(f[seccion]) not in por_seccion:
                    raise ValueError(f"{PAGOS_EFECTUADOS} trae una sección que no es de SECCIONES_PAGOS.")
                if f[total] is not None:
                    int(f[total])
                por_seccion[str(f[seccion])][texto_crudo(f[clave])] = int(f[pagos])
            self.pagos_efectuados[empresa] = por_seccion

        self._leer_conteos(conn, empresa, esquema_db, PAGOS_EFECTUADOS, CONSULTA_PAGOS_EFECTUADOS, conteos)

    def _leer_nit_proveedores(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cuántos proveedores hay por U_HBT_TipDoc y por patrón del NIT, por grupo y alcance (tarea
        BC-01 de bases-compras). Una sección, un grupo, un alcance o un patrón que no son los de aquí,
        o una cantidad que no es número, dejan la parte en error."""

        def conteos(columnas: list[str], datos: list[tuple]) -> None:
            seccion, clave, cantidad = (columnas.index(c) for c in ("seccion", "clave", "cantidad"))
            por_seccion: dict[str, dict[str, int]] = {s: {} for s in SECCIONES_NIT}
            for f in datos:
                s, k = str(f[seccion]), texto_crudo(f[clave])
                if s not in por_seccion:
                    raise ValueError(f"{NIT_PROVEEDORES} trae una sección que no es de SECCIONES_NIT.")
                partes = k.split("|", 3 if s == "patron_por_tipo" else 2)
                if (len(partes) != (4 if s == "patron_por_tipo" else 3) or partes[0] not in GRUPOS_NIT
                        or partes[1] not in ALCANCES_NIT or (s != "tipo_documento" and partes[2] not in PATRONES_NIT)):
                    raise ValueError(f"{NIT_PROVEEDORES} trae una clave que no es <grupo>|<alcance>|... ({s}).")
                por_seccion[s][k] = int(f[cantidad])
            self.nit_proveedores[empresa] = por_seccion

        self._leer_conteos(conn, empresa, esquema_db, NIT_PROVEEDORES, CONSULTA_NIT_PROVEEDORES, conteos)

    def _leer_opor_campos(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cuántas órdenes de compra tienen llenos los campos de CAMPOS_OPOR (tarea BC-01 de
        bases-compras). Si la consulta falla tal cual, se repite con NULL en lugar de cada campo y
        después de los dos (sql_sin_campo): la primera que sale dice qué campos no existen en la
        empresa, y el log lo dice. Si falla también así, el error de la parte es el de la consulta
        tal cual."""
        p = ParteDiagnostico(empresa, "DIAGNOSTICO", OPOR_CAMPOS)
        self.partes.append(p)
        etiqueta = f"{empresa} {OPOR_CAMPOS}"
        try:
            sql = consultas.leer(CONSULTA_OPOR_CAMPOS, esquema_db)
            # Sin cada campo y sin todos; se arman antes, así una marca que falta no se confunde
            # con un campo que no existe.
            intentos: list[tuple[tuple[str, ...], str]] = []
            for sin_campos in [(c,) for c in CAMPOS_OPOR] + [tuple(CAMPOS_OPOR)]:
                sin = sql
                for campo in sin_campos:
                    sin = sql_sin_campo(sin, campo, CAMPOS_OPOR[campo])
                intentos.append((sin_campos, sin))
            faltan: tuple[str, ...] = ()
            try:
                columnas, datos = hana.ejecutar(conn, sql, etiqueta, esquema_db)
            except Exception as exc:
                for faltan, sin in intentos:
                    try:
                        columnas, datos = hana.ejecutar(conn, sin, f"{etiqueta} sin {', '.join(faltan)}", esquema_db)
                        break
                    except Exception:
                        continue
                else:
                    raise exc
                self.opor_sin_campos[empresa] = (faltan, str(exc))
            p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
            [fila] = datos
            nulas = {c for campo in faltan for c in COLUMNAS_CAMPOS_OPOR[campo]}
            self.opor_campos[empresa] = {
                c: None if c in nulas and v is None else int(v) for c, v in zip(columnas, fila)
            }
        except Exception as exc:
            self.opor_sin_campos.pop(empresa, None)
            self._fallo(p, exc)

    def _leer_ventas_vs_contabilidad(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """VENTAS neta frente al libro mayor, por mes y cuenta de ingreso (orden
        20261204-bases-sap-037, punto A.5). Solo sumas; ningún socio ni documento."""

        def por_mes(columnas: list[str], datos: list[tuple]) -> None:
            meses: dict[str, tuple[Decimal, Decimal]] = {}
            for f in (dict(zip(columnas, fila)) for fila in datos):
                contable, ventas = meses.get(str(f["mes"]), (Decimal(0), Decimal(0)))
                if f["clase"] in CLASES_DE_VENTA:
                    contable += Decimal(str(f["neto"] or 0))
                # VENTAS neta es la misma en todas las cuentas del mes.
                meses[str(f["mes"])] = (contable, Decimal(str(f["ventas_neta_mes"] or ventas)))
            self.ventas_vs_contabilidad[empresa] = dict(sorted(meses.items()))

        self._leer_conteos(
            conn, empresa, esquema_db, VENTAS_VS_CONTABILIDAD, CONSULTA_VENTAS_VS_CONTABILIDAD, por_mes
        )

    def _leer_configuracion_pagos(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Series del pago efectuado (objeto 46) y bancos propios con su cuenta de mayor, para
        la plantilla DTW de Tesorería (pedido 20261204-tesoreria-008). Solo configuración:
        ningún número de cuenta bancaria. Tres consultas: si una falla, las otras salen."""

        def series(columnas: list[str], datos: list[tuple]) -> None:
            i = [columnas.index(c) for c in ("serie", "nombre_serie", "indicador", "bloqueada")]
            self.series_pago[empresa] = [tuple(texto_crudo(f[j]) for j in i) for f in datos]

        def defecto(columnas: list[str], datos: list[tuple]) -> None:
            i = columnas.index("serie_por_defecto")
            self.series_pago_defecto[empresa] = [texto_crudo(f[i]) for f in datos]

        def bancos(columnas: list[str], datos: list[tuple]) -> None:
            banco, mayor, cuentas = (columnas.index(c) for c in ("banco", "cuenta_mayor", "cuentas"))
            self.bancos_propios[empresa] = [
                (texto_crudo(f[banco]), texto_crudo(f[mayor]), int(f[cuentas])) for f in datos
            ]

        self._leer_conteos(conn, empresa, esquema_db, SERIES_PAGO, CONSULTA_SERIES_PAGO, series)
        self._leer_conteos(conn, empresa, esquema_db, SERIES_PAGO_DEFECTO, CONSULTA_SERIES_PAGO_DEFECTO, defecto)
        self._leer_conteos(conn, empresa, esquema_db, BANCOS_PROPIOS, CONSULTA_BANCOS_PROPIOS, bancos)

    def _leer_fechas_produccion(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cuántas entradas de producto terminado tienen DocDate igual, un día antes u otra
        diferencia frente a su CreateDate (ticket del Panel 20261130-panel-003)."""
        p = ParteDiagnostico(empresa, "DIAGNOSTICO", PRODUCCION_FECHAS)
        self.partes.append(p)
        try:
            columnas, datos = hana.ejecutar(
                conn, consultas.leer(CONSULTA_FECHAS, esquema_db), f"{empresa} {PRODUCCION_FECHAS}", esquema_db
            )
            p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
            conteos = dict.fromkeys(CASOS_FECHAS, 0)
            conteos.update({str(caso): int(documentos) for caso, documentos in datos})
            self.fechas_produccion[empresa] = conteos
        except Exception as exc:
            self._fallo(p, exc)

    def _leer_fecha_real_produccion(self, conn: Any, empresa: str, esquema_db: str) -> None:
        """Cuántas de esas entradas tienen otra fecha candidata a la del trabajo real (TaxDate
        y los reportes de tiempo de BEAS) igual, antes o después de su DocDate, o sin dato
        (ticket del Panel 20261201-panel-001)."""
        p = ParteDiagnostico(empresa, "DIAGNOSTICO", PRODUCCION_FECHA_REAL)
        self.partes.append(p)
        try:
            columnas, datos = hana.ejecutar(
                conn, consultas.leer(CONSULTA_FECHA_REAL, esquema_db), f"{empresa} {PRODUCCION_FECHA_REAL}",
                esquema_db,
            )
            p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
            conteos = {fuente: dict.fromkeys(RELACIONES_FECHA_REAL, 0) for fuente in FUENTES_FECHA_REAL}
            for fuente, relacion, documentos in datos:
                conteos.setdefault(str(fuente), {})[str(relacion)] = int(documentos)
            self.fecha_real_produccion[empresa] = conteos
        except Exception as exc:
            self._fallo(p, exc)

    def _leer_en_ventana(
        self, conn: Any, empresa_cfg: EmpresaHana, parte: esquema.Parte, p: ParteDiagnostico
    ) -> None:
        """Parte con ventana: se pide a HANA antes y después, en la misma conexión."""
        antes = p.ventana_desde = leer_ventana(conn, p.empresa)
        self._leer_parte(conn, empresa_cfg, parte, p)
        despues = p.ventana_desde = leer_ventana(conn, p.empresa)
        if despues != antes:
            raise FalloTrabajo(
                "VALIDACION",
                f"La ventana cambió durante la consulta (de {antes} a {despues}); vuelve a correr el diagnóstico.",
            )
        revisar_ventana(parte, p.filas or [], despues)

    def _leer_parte(self, conn: Any, empresa_cfg: EmpresaHana, parte: esquema.Parte, p: ParteDiagnostico) -> None:
        etiqueta = f"{p.empresa} {parte.nombre} (diagnóstico)"
        sql = consultas.leer_parte(parte, empresa_cfg)
        columnas, datos = hana.ejecutar(conn, sql, etiqueta, empresa_cfg.esquema)
        # Si la validación falla, igual se guardan las filas crudas para revisarlas.
        p.columnas, p.filas = columnas, [[texto_crudo(v) for v in f] for f in datos]
        p.conteo_sap = hana.contar(conn, consultas.sql_contar(sql), f"{etiqueta} conteo")
        filas = esquema.preparar_filas(parte, columnas, datos)
        p.columnas, p.filas = parte.nombres, filas
        if "activo" in parte.nombres:
            posicion = parte.nombres.index("activo")
            p.activos = sum(1 for f in filas if f[posicion] is True)
            p.inactivos = sum(1 for f in filas if f[posicion] is False)

    def _fallo(self, p: ParteDiagnostico, exc: BaseException) -> None:
        p.error = mensaje_seguro(exc)
        log.error("Diagnóstico %s %s: %s", p.empresa, p.parte, exc)
        self.fallos.append(("DIAGNOSTICO", f"{p.empresa} {p.parte}: {p.error}"))

    # --- FASE 2 -----------------------------------------------------------

    def escribir(self) -> list[tuple[str, str]]:
        """Guarda los datos y el resumen, lo muestra en el log y aplica la retención."""
        for p in self.partes:
            if p.filas is None:
                continue
            try:
                self.carpeta.guardar_corrida(DIAGNOSTICO, p.empresa, p.parte, p.columnas, p.filas, self.momento)
            except OSError as exc:
                log.error("Diagnóstico %s %s: no se pudo guardar el CSV: %s", p.empresa, p.parte, exc)
                self.fallos.append(("CARPETA", f"{p.empresa} {p.parte}: No se pudo guardar el CSV: {exc}"))
        if self.partes:
            filas = [p.resumen() for p in self.partes]
            try:
                ruta = self.carpeta.guardar_resumen_diagnostico(COLUMNAS_RESUMEN, filas, self.momento)
                log.info("Resumen del diagnóstico: %s", ruta)
            except OSError as exc:
                log.error("No se pudo guardar el resumen del diagnóstico: %s", exc)
                self.fallos.append(("CARPETA", f"No se pudo guardar el resumen del diagnóstico: {exc}"))
            self._mostrar(filas)
        for empresa, por_cuenta in self.cxp_por_cuenta.items():
            # Solo cuentas y líneas: los saldos quedan en el CSV, nunca en el log.
            log.info(
                "Cuentas por pagar por cuenta %s (líneas abiertas de proveedores, sin filtro de cuentas ni "
                "de asientos): %d cuentas, %d líneas (%s).",
                empresa, len(por_cuenta), sum(por_cuenta.values()),
                ", ".join(f"{c}={n}" for c, n in por_cuenta.items()),
            )
        for empresa in self.cfg.hana.empresas:
            # Solo conteos por grupo del socio: ningún número, banco ni código.
            por_grupo = self.cuentas_bancarias.get(empresa)
            if por_grupo is not None:
                log.info(
                    "Cuentas bancarias %s (filas de OCRB por grupo del socio; proveedores activos por "
                    "prefijo): %d cuentas (%s).",
                    empresa, sum(por_grupo.values()), ", ".join(f"{g}={n}" for g, n in por_grupo.items()),
                )
            if empresa in self.cuentas_cifradas:
                cifradas, total = self.cuentas_cifradas[empresa]
                log.info(
                    "Cuentas bancarias cifradas %s (filas de OCRB con la columna cifrada no vacía): "
                    "%d de %d cuentas.", empresa, cifradas, total,
                )
            if empresa in self.cuentas_empleados:
                log.info(
                    "Cuentas de empleados %s (OHEM, solo conteos): %s.",
                    empresa, ", ".join(f"{c}={n}" for c, n in self.cuentas_empleados[empresa].items()),
                )
            if empresa in self.ventas_vs_reporte:
                # Solo sumas de toda la ventana; el detalle por mes y canal queda en el CSV.
                v = self.ventas_vs_reporte[empresa]
                log.info(
                    "Ventas frente al reporte VENTAS_DETALLADAS %s (por mes de DocDate y canal): %d meses; "
                    "robot=%.2f; reporte=%.2f; fuera del reporte=%.2f; extra por filas repetidas=%.2f; "
                    "solo impuesto (fórmula del reporte)=%.2f; fuera del reporte de documentos de servicio=%.2f.",
                    empresa, v["meses"], v["total_robot"], v["total_reporte"],
                    v["total_robot_sin_fila_en_reporte"], v["total_extra_por_repeticion"],
                    v["total_formula_solo_impuesto"], v["total_robot_sin_fila_servicio"],
                )
            for tipo, conteos in self.ciudad_envio.get(empresa, {}).items():
                log.info(
                    "Ciudad de envío %s, %s: %s.",
                    empresa, tipo, ", ".join(f"{c}={n}" for c, n in conteos.items()),
                )
            self._mostrar_ventas_vs_contabilidad(empresa)
            self._mostrar_configuracion_pagos(empresa)
            if empresa in self.pais_origen:
                log.info(
                    "País de origen %s (artículos activos de OITM, CountryOrg): %s.",
                    empresa, ", ".join(f"{c}={n}" for c, n in self.pais_origen[empresa].items()),
                )
            self._mostrar_entregas(empresa)
            self._mostrar_unidades_d1(empresa)
            self._mostrar_correos_proveedores(empresa)
            self._mostrar_pagos_efectuados(empresa)
            self._mostrar_nit_proveedores(empresa)
            self._mostrar_opor_campos(empresa)
        for empresa, conteos in self.fechas_produccion.items():
            log.info(
                "Fechas de producción %s (entradas de producto terminado creadas en los últimos 30 días): %s.",
                empresa, ", ".join(f"{caso}={conteos[caso]}" for caso in CASOS_FECHAS),
            )
        for empresa, por_fuente in self.fecha_real_produccion.items():
            for fuente in FUENTES_FECHA_REAL:
                log.info(
                    "Fecha real de producción %s, %s (frente al DocDate de las entradas de producto "
                    "terminado creadas en los últimos 30 días): %s.",
                    empresa, fuente,
                    ", ".join(f"{r}={por_fuente[fuente][r]}" for r in RELACIONES_FECHA_REAL),
                )
        try:
            self.carpeta.purgar_diagnostico(self.momento.date())
        except OSError as exc:
            log.error("Falló la retención del diagnóstico: %s", exc)
            self.fallos.append(("CARPETA", f"Falló la retención del diagnóstico: {exc}"))
        return list(self.fallos)

    def _mostrar_ventas_vs_contabilidad(self, empresa: str) -> None:
        """Totales de la ventana y los meses cuya VENTAS neta se aparta más de MARGEN_CONTABILIDAD
        de la contabilidad; el detalle por cuenta y tipo queda en el CSV."""
        meses = self.ventas_vs_contabilidad.get(empresa)
        if meses is None:
            return
        fuera = []
        for mes, (contable, ventas) in meses.items():
            if contable == 0:
                if ventas != 0:
                    fuera.append(f"{mes} (sin contabilidad)")
            elif abs(ventas - contable) * 100 / abs(contable) > MARGEN_CONTABILIDAD:
                fuera.append(f"{mes} ({(ventas - contable) * 100 / abs(contable):+.2f} %)")
        log.info(
            "Ventas frente a contabilidad %s (Crédito - Débito por RefDate de las cuentas de venta, "
            "devoluciones y otros ingresos operacionales; VENTAS neta por DocDate): %d meses; "
            "contabilidad=%.2f; ventas=%.2f; meses con más de 0,5 %% de diferencia: %s.",
            empresa, len(meses), sum(c for c, _ in meses.values()), sum(v for _, v in meses.values()),
            ", ".join(fuera) or "ninguno",
        )

    def _mostrar_configuracion_pagos(self, empresa: str) -> None:
        """Series y bancos propios en el log: configuración, nunca números de cuenta bancaria."""
        if empresa in self.series_pago:
            log.info(
                "Series de pago efectuado %s (NNM1, objeto 46): %s.", empresa,
                ", ".join(f"{s} {n} (indicador {i}, bloqueada {b})" for s, n, i, b in self.series_pago[empresa])
                or "ninguna",
            )
        if empresa in self.series_pago_defecto:
            log.info(
                "Serie por defecto de pago efectuado %s (ONNM, objeto 46): %s.", empresa,
                ", ".join(self.series_pago_defecto[empresa]) or "ninguna",
            )
        if empresa in self.bancos_propios:
            filas = self.bancos_propios[empresa]
            log.info(
                "Bancos propios %s (DSC1, sin número de cuenta): %d cuentas; banco y cuenta de mayor: %s.",
                empresa, sum(n for _, _, n in filas),
                ", ".join(f"{b}={m or 'sin cuenta de mayor'}" for b, m, _ in filas) or "ninguno",
            )

    def _mostrar_entregas(self, empresa: str) -> None:
        """Una línea con las series de entrega y los números repetidos: solo conteos y nombres de
        serie, ningún número de documento."""
        series = self.entregas_series.get(empresa)
        repetidas = self.entregas_repetidas.get(empresa)
        if series is None and repetidas is None:
            return
        partes = []
        if series is not None:
            partes.append(
                f"{len(series)} series, {sum(s[2] for s in series)} entregas, "
                f"{sum(s[3] for s in series)} de D1 ("
                + (", ".join(f"serie {s} {n or 'sin nombre'}={e}/{d}" for s, n, e, d in series) or "ninguna")
                + ")"
            )
        if repetidas is not None:
            partes.append("números repetidos entre series: "
                          + ", ".join(f"{a}={repetidas[a]}" for a in ALCANCES_REPETIDAS))
        log.info(
            "Entregas %s (ODLN no canceladas; por serie, entregas desde %s por su fecha / de D1 = %s, base de "
            "sus facturas desde %s): %s.", empresa, DESDE_D1.isoformat(), SOCIO_D1, DESDE_D1.isoformat(),
            "; ".join(partes),
        )

    def _mostrar_unidades_d1(self, empresa: str) -> None:
        """Los textos de unidad de D1 con sus líneas; sin líneas de D1, lo dice."""
        unidades = self.unidades_d1.get(empresa)
        if unidades is None:
            return
        if not unidades:
            log.info("Unidades de medida de D1 %s (%s, facturas y notas crédito desde %s): sin líneas de D1.",
                     empresa, SOCIO_D1, DESDE_D1.isoformat())
            return
        log.info(
            "Unidades de medida de D1 %s (%s, unitMsr de facturas y notas crédito desde %s): %d textos, "
            "%d líneas (%s).", empresa, SOCIO_D1, DESDE_D1.isoformat(), len(unidades),
            sum(n for _, n in unidades), ", ".join(f"{u!r}={n}" for u, n in unidades),
        )

    def _mostrar_correos_proveedores(self, empresa: str) -> None:
        """Los conteos de correos por alcance; si CAMPO_CORREO_FE no se pudo leer, un aviso con
        el error de HANA, que va al log local como en _fallo."""
        por_alcance = self.correos_proveedores.get(empresa)
        if por_alcance is None:
            return
        if empresa in self.sin_correo_fe:
            log.warning(
                "Correos de proveedores %s: no se pudo leer %s (¿no existe en la empresa?); la consulta se "
                "repitió sin él y %s=null. Error de la consulta con el campo: %s",
                empresa, CAMPO_CORREO_FE, COLUMNA_CORREO_FE, self.sin_correo_fe[empresa],
            )
        log.info(
            "Correos de proveedores %s (proveedores sin EM; OCRD.E_Mail y, si está vacío, el E_MailL del "
            "contacto por defecto; %s = %s, solo para comparar): %s.", empresa, COLUMNA_CORREO_FE, CAMPO_CORREO_FE,
            "; ".join(
                f"{a}: " + ", ".join(f"{c}={'null' if n is None else n}" for c, n in por_alcance[a].items())
                for a in ALCANCES_CORREOS if a in por_alcance
            ) or "sin filas",
        )

    def _mostrar_pagos_efectuados(self, empresa: str) -> None:
        """Solo conteos de pagos: las sumas, las cuentas y la muestra quedan en el CSV."""
        secciones = self.pagos_efectuados.get(empresa)
        if secciones is None:
            return
        cruce, medio = secciones["cruce"], secciones["medio"]
        log.info(
            "Pagos efectuados %s (OVPM no cancelados con DocDate de los últimos %d días; solo conteos, las "
            "sumas quedan en el CSV): por DocType: %s; cruce de los S: %s; por medio: %s; cuentas de "
            "transferencia: %d; muestra: %d pagos.", empresa, DIAS_PAGOS,
            ", ".join(f"{t}={n}" for t, n in secciones["doc_type"].items()) or "ninguno",
            ", ".join(f"{c}={cruce.get(c, 0)}" for c in CASOS_CRUCE),
            ", ".join(f"{m}={medio.get(m, 0)}" for m in MEDIOS_PAGO),
            len(secciones["cuenta_transferencia"]), len(secciones["muestra"]),
        )

    def _mostrar_nit_proveedores(self, empresa: str) -> None:
        """Totales por grupo y alcance, y los patrones y tipos de los activos sin EM: solo conteos;
        el detalle por tipo, patrón y su cruce queda en el CSV."""
        secciones = self.nit_proveedores.get(empresa)
        if secciones is None:
            return
        contexto = ("OCRD con CardType S; activos: ni validFor = 'N' ni frozenFor = 'Y'; solo conteos, el detalle "
                    "queda en el CSV")
        patrones = secciones["patron_nit"]
        if not patrones:
            log.info("NIT de proveedores %s (%s): sin proveedores.", empresa, contexto)
            return

        def de(seccion: str, grupo: str, alcance: str) -> dict[str, int]:
            inicio = f"{grupo}|{alcance}|"
            return {k[len(inicio):]: n for k, n in secciones[seccion].items() if k.startswith(inicio)}

        totales = "; ".join(
            f"{g}: " + ", ".join(f"{a}={sum(de('patron_nit', g, a).values())}" for a in ALCANCES_NIT)
            for g in GRUPOS_NIT
        )
        resto_activos = de("patron_nit", "resto", "activos")
        log.info(
            "NIT de proveedores %s (%s): %s; patrón del NIT de resto activos: %s; tipo de documento de resto "
            "activos: %s.", empresa, contexto, totales,
            ", ".join(f"{p}={resto_activos.get(p, 0)}" for p in PATRONES_NIT),
            ", ".join(f"{t}={n}" for t, n in de("tipo_documento", "resto", "activos").items()) or "ninguno",
        )

    def _mostrar_opor_campos(self, empresa: str) -> None:
        """Los conteos de OPOR; si un campo no se pudo leer, lo dice en su lugar y un aviso trae el
        error de HANA, que va al log local como en _fallo."""
        conteos = self.opor_campos.get(empresa)
        if conteos is None:
            return
        faltan, error = self.opor_sin_campos.get(empresa, ((), ""))
        if faltan:
            log.warning(
                "Campos de órdenes de compra %s: no se pudo leer %s (¿no existe en la empresa?); la consulta se "
                "repitió con NULL en su lugar y sus columnas salen vacías en el CSV. Error de la consulta tal "
                "cual: %s", empresa, " ni ".join(faltan), error,
            )
        campos = []
        for campo, (lleno, vacio) in COLUMNAS_CAMPOS_OPOR.items():
            if campo in faltan:
                campos.append(f"{campo}: no existe en la empresa")
            else:
                campos.append(f"{campo}: lleno={conteos[lleno]}, vacio={conteos[vacio]}")
        log.info(
            "Campos de órdenes de compra %s (OPOR, todas las órdenes; solo conteos): ordenes=%d; %s.",
            empresa, conteos["ordenes"], "; ".join(campos),
        )

    @staticmethod
    def _mostrar(filas: list[list[Any]]) -> None:
        log.info("%-4s %-11s %-17s %8s %10s %8s %9s %13s  %s", *COLUMNAS_RESUMEN)
        for f in filas:
            log.info("%-4s %-11s %-17s %8s %10s %8s %9s %13s  %s", *f)
