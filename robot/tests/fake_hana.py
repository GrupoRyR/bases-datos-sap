"""HANA y VPN falsas para probar la extracción y el robot completo sin red.

HanaFalsa.conectar tiene la firma de hana.conectar(cfg_hana, empresa). El
cursor reconoce la parte buscando dentro del SQL ejecutado el texto real de
cada archivo de robot/queries (vía consultas.leer), y aplica la semántica de
los envoltorios de consultas.py:

- `SELECT COUNT(*) FROM (...)`         -> una fila con el conteo;
- `X."actualizado_en_sap" >= ?`       -> filas con esa hora o posterior;
- `X."codigo_socio" IN (?, ...)`      -> filas de esos socios;
- `X."lista_codigo" = N`              -> filas de la lista de precios N;
- `<col> BETWEEN TO_DATE(...) AND TO_DATE(...)` (consultas.sql_rango, histórico de
  VENTAS)                              -> filas con la columna de la ventana en el rango;
- `SELECT X."a", X."b" FROM (...) X` (consultas.sql_complemento) -> solo esas columnas,
  sacadas de las filas por su etiqueta (tipo "complemento"). Una etiqueta que la consulta de adentro no
  tiene falla como en HANA (invalid column name).
- TESORERIA: la consulta trae otras columnas que las del contrato (los correos crudos, sin
  `tipo`; tesoreria.py prepara las filas), así que sus filas van con los alias de la consulta
  y salen en las columnas que lista su SELECT (columnas_select).
- CUENTAS_POR_PAGAR (consultas.sql_cxp): `X."Cuenta visible" IN (...)` -> filas de esas
  cuentas; `X."trans_id" NOT IN (...)` -> sin esos asientos; y el filtro de prefijos de
  adentro (`(T1."CardCode" LIKE 'PN%' OR ...)`, consultas.sql_prefijos_cxp) -> filas cuyo
  "Código SN" empieza por uno de esos prefijos. La parte se reconoce con ese filtro de
  vuelta al texto del archivo.

Los kilos y la familia GSP de VENTAS salen de las filas (`Kilos`, `Familia GSP`) salvo
cuando la consulta trae su NULL (consultas.KILOS_NULO en Segurex, el de
consultas.FAMILIA_GSP_VENTAS en Derivados): ahí van en None, como en HANA.

La consulta de la ventana de VENTAS (consultas.SQL_VENTANA) devuelve, por empresa, los
días de `HanaFalsa.ventanas[empresa]` en orden y, cuando se acaban, `HanaFalsa.ventana`
(2026-09-24: el primer día de la ventana el 26 de octubre). Cada ejecución anota el
número de la conexión en la que corrió (`Ejecucion.conexion`).

Las consultas del archivo, del catálogo y del diagnóstico (robot/queries/archivo,
catalogo y diagnostico) también se reconocen por su texto; sus filas salen de
`HanaFalsa.archivo[empresa][clave]` (clave = ruta sin .sql, ej:
"archivo/AUDITORIA/USR5"), con las columnas que lista el SELECT del archivo, y
se aplica el envoltorio de los registros de archivo.py:

- `X."<col>" >= ? AND X."<col>" < ?`  -> filas con desde <= col < hasta;
- `X."<col>" < ?`                     -> filas con col < hasta.

Una columna marcada (`-- @marca`) que el robot cambia por `NULL AS "<etiqueta>"`
(diagnostico.sql_sin_campo, como sql_sin_correo_fe) se reconoce con la línea del archivo de vuelta, y esa etiqueta
sale en None. `HanaFalsa.campos_que_faltan[(empresa, clave)]` simula campos que no existen en
la empresa: una consulta que los nombra falla como en HANA (invalid column name).

Un SELECT armado por el robot para una tabla @HBT_* se reconoce por su FROM y
devuelve solo las columnas que pide (clave = nombre de la tabla).

Las pruebas deben apuntar config.QUERIES_DIR a robot/queries (QUERIES), porque
conftest lo mueve a tmp.

La VPN falsa, la HANA falsa y ApiFalsa (fake_api.py) escriben en una misma
`linea` de tiempo; revisar_fases() comprueba con ella las dos fases.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

import consultas
import esquema
from config import (
    CUENTAS_CARTERA_POR_DEFECTO,
    CUENTAS_CXP_POR_DEFECTO,
    CXP_EXCLUIR_ASIENTOS_POR_DEFECTO,
    CXP_PREFIJOS_POR_DEFECTO,
    AlertaConfig,
    ApiConfig,
    Config,
    EmpresaHana,
    HanaConfig,
    VpnConfig,
)
from hana import HanaError
from vpn import VpnError

QUERIES = Path(__file__).resolve().parent.parent / "queries"
ESQUEMAS = {"SGX": "SEGUREX", "SDC": "HBT_SDERIVADOS"}


@dataclass(frozen=True)
class Ejecucion:
    empresa: str
    tipo: str  # todo | cambios | socios | contar | registro
    parte: str  # parte, clave de archivo/catálogo/diagnóstico o tabla @HBT_*
    params: tuple
    sql: str = field(default="", compare=False, repr=False)
    conexion: int = field(default=0, compare=False)


OTRAS_CARPETAS = ("archivo", "catalogo", "diagnostico")
_RE_HBT = re.compile(r'FROM "(@HBT\w*)" T0')
_RE_REGISTRO_DESDE = re.compile(r'X\."([^"]+)" >= \? AND X\."\1" < \?')
_RE_REGISTRO_HASTA = re.compile(r'X\."([^"]+)" < \?')
# Una columna marcada (-- @marca) cambiada por NULL, y cualquier línea con una etiqueta y una marca.
_RE_NULO_MARCADO = re.compile(r'^[ \t]*NULL[ \t]+AS[ \t]+"([^"]+)"[^\n]*--[ \t]*@(\w+)\b[^\n]*$', re.M)
_RE_ETIQUETA_MARCADA = re.compile(r'^[^\n]*\bAS[ \t]+"([^"]+)"[^\n]*--[ \t]*@(\w+)\b[^\n]*$', re.M)
_RE_LISTA_PRECIOS = re.compile(r'X\."lista_codigo" = (\d+)')
# CUENTAS_POR_PAGAR (consultas.sql_cxp): las cuentas de la empresa y los asientos excluidos.
_RE_CUENTAS_CXP = re.compile(r'X\."Cuenta visible" IN \(([^)]*)\)')
_RE_EXCLUIR_CXP = re.compile(r'X\."trans_id" NOT IN \(([^)]*)\)')
# El filtro de prefijos del código del socio, dentro de la consulta, y como lo trae el archivo.
_RE_PREFIJOS_CXP = re.compile(r"""\(T1\."CardCode" LIKE '[^'%]*%'(?: OR T1\."CardCode" LIKE '[^'%]*%')*\)""")
_RE_PREFIJO_CXP = re.compile(r"""LIKE '([^'%]*)%'""")
_PREFIJOS_DEL_ARCHIVO = """(T1."CardCode" LIKE 'PN%' OR T1."CardCode" LIKE 'PI%')"""
_RE_VENTANA_FIJA = re.compile(r"TO_DATE\('\d{4}-\d{2}-\d{2}', 'YYYY-MM-DD'\)")
_RE_PROYECCION = re.compile(r'^SELECT ((?:X\."[^"]+"(?:, )?)+) FROM \(\n')
_RE_RANGO = re.compile(
    r"BETWEEN TO_DATE\('(\d{4}-\d{2}-\d{2})', 'YYYY-MM-DD'\) AND TO_DATE\('(\d{4}-\d{2}-\d{2})', 'YYYY-MM-DD'\)"
)
# Columnas de VENTAS que la consulta de una empresa puede traer en NULL: (patrón, etiqueta).
_NULOS_VENTAS = tuple(
    (re.compile(re.escape(campo.nulo) + r'\s+AS\s+"' + re.escape(campo.alias) + '"'), campo.alias)
    for campo in (consultas.KILOS_VENTAS, consultas.FAMILIA_GSP_VENTAS)
)


def columnas_select(sql: str) -> list[str]:
    """Columnas del SELECT de un archivo simple: el último identificador entre comillas
    de cada elemento entre SELECT y FROM. Los elementos se separan por las comas de afuera
    de los paréntesis (ROUND(SUM(...), 2) es uno solo)."""
    codigo = re.sub(r"--[^\n]*", "", sql)
    m = re.search(r"\bSELECT\b(.*?)\bFROM\b", codigo, flags=re.IGNORECASE | re.DOTALL)
    assert m, f"Sin SELECT ... FROM: {sql[:80]!r}"
    elementos, actual, nivel = [], "", 0
    for caracter in m.group(1):
        nivel += {"(": 1, ")": -1}.get(caracter, 0)
        if caracter == "," and nivel == 0:
            elementos.append(actual)
            actual = ""
        else:
            actual += caracter
    elementos.append(actual)
    return [re.findall(r'"([^"]+)"', item)[-1] for item in elementos]


def datos_archivo(empresa: str) -> dict[str, list[dict]]:
    """Filas de ejemplo del archivo, el catálogo y el diagnóstico (AHORA = 2026-10-26)."""
    def ingreso(dia: date, n: int) -> dict[str, Any]:
        return {"UserCode": f"u{empresa}{n}", "Date": dia, "Time": 800 + n, "Action": "I",
                "ClientName": f"PC{n}"}

    def columna(tabla: str, nombre: str, posicion: int) -> dict[str, Any]:
        return {"TABLE_NAME": tabla, "COLUMN_NAME": nombre, "POSITION": posicion}

    return {
        "archivo/AUDITORIA/USR5": [
            ingreso(date(2026, 9, 30), 1), ingreso(date(2026, 10, 24), 2),
            ingreso(date(2026, 10, 25), 3), ingreso(date(2026, 10, 26), 4),  # hoy: no se toma
        ],
        "archivo/CONTABILIDAD/ORTT": [
            {"RateDate": date(2026, 10, 25), "Currency": "USD", "Rate": Decimal("4100.5000")},
            {"RateDate": date(2026, 10, 26), "Currency": "USD", "Rate": Decimal("4101")},
        ],
        "archivo/USUARIOS_Y_PERMISOS/OUSR": [
            {"USERID": 1, "USER_CODE": "manager", "U_NAME": "Gerente", "E_Mail": "g@prueba.local",
             "SUPERUSER": "Y", "Locked": "N", "Department": -2, "Branch": -2},
        ],
        "archivo/hbt_tablas": [{"TABLE_NAME": "@HBT_CONFIG"}, {"TABLE_NAME": "@HBT_MUNICIPIO"}],
        "archivo/hbt_columnas": [
            columna("@HBT_CONFIG", "U_Valor", 4), columna("@HBT_CONFIG", "Code", 1),
            columna("@HBT_CONFIG", "Name", 2), columna("@HBT_CONFIG", "U_PASSWORD", 3),
            columna("@HBT_CONFIG", "U_ClaveApi", 5),
            columna("@HBT_MUNICIPIO", "Code", 1), columna("@HBT_MUNICIPIO", "Name", 2),
        ],
        "@HBT_CONFIG": [{"Code": "1", "Name": "Ajuste", "U_PASSWORD": "no-debe-salir",
                         "U_Valor": "10", "U_ClaveApi": "tampoco"}],
        "@HBT_MUNICIPIO": [{"Code": "05001", "Name": "Medellín"}],
        "catalogo/tablas": [
            {"TABLE_NAME": "OCRD", "RECORD_COUNT": 120, "TABLE_SIZE": 4096, "IS_COLUMN_TABLE": "TRUE"},
            {"TABLE_NAME": "ADOC", "RECORD_COUNT": 9000000, "TABLE_SIZE": 2 ** 31,
             "IS_COLUMN_TABLE": "TRUE"},
        ],
        "catalogo/campos_usuario": [{"TableID": "OCRD", "FieldID": 0, "AliasID": "Canal"}],
        "catalogo/tablas_usuario": [{"TableName": "HBT_CONFIG", "Descr": "Configuración"}],
        "catalogo/columnas": [
            columna("OCRD", "CardCode", 1), columna("OINV", "DocTotal", 30),
            columna("ZZZ_AJENA", "Algo", 1), columna("@HBT_CONFIG", "Code", 1),
            columna("USR5", "UserCode", 1), columna("OCRB", "Account", 4),
        ],
        "diagnostico/listas_precios": [
            {"ListNum": 1, "ListName": "PÚBLICA", "BASE_NUM": 1, "Factor": Decimal("1"), "ValidFor": "Y"},
        ],
        # Saldos abiertos de proveedores por cuenta, tipo de transacción, moneda y prefijo.
        "diagnostico/cxp_por_cuenta": [
            {"cuenta": c, "tipo_transaccion": t, "moneda": m, "prefijo": p, "lineas": n,
             "proveedores": s, "saldo": Decimal(v)} for c, t, m, p, n, s, v in (
                ("22050550", "18", "LOCAL", "PN", 40, 12, "-1500000.00"),
                ("22050550", "46", "LOCAL", "PN", 31, 9, "2500000.00"),
                ("22050595", "30", "LOCAL", "PN", 17, 5, "-300.00"),
                ("22100505", "18", "USD", "PI", 3, 2, "-900.50"),
            )
        ],
        # Cuentas bancarias (OCRB): solo conteos por grupo del socio, inventados.
        "diagnostico/cuentas_bancarias": [
            dict(zip(("grupo", "socios", "socios_con_cuenta", "socios_varias_cuentas", "cuentas",
                      "cuentas_con_numero", "socios_con_defecto", "socios_con_defecto_cifrada"), f))
            for f in (
                ("EM", 50, 45, 3, 48, 48, 40, 0),
                ("NO_PROVEEDOR", 2, 2, 0, 2, 2, 1, 0),
                ("PN", 200, 150, 20, 172, 170, 130, 0),
            )
        ],
        "diagnostico/cuentas_bancarias_cifradas": [
            {"grupo": g, "cuentas": n, "cuentas_cifradas": c}
            for g, n, c in (("EM", 48, 0), ("NO_PROVEEDOR", 2, 0), ("PN", 172, 0))
        ],
        # Cuentas de empleados (OHEM): una fila de conteos inventados.
        "diagnostico/cuentas_empleados": [
            dict(zip(("empleados", "activos", "retirados", "con_cuenta", "con_cuenta_cifrada", "con_banco",
                      "con_bplink", "bplink_proveedor_em", "bplink_otro_socio", "bplink_sin_socio",
                      "con_codigo_hbt", "codigo_hbt_proveedor_em", "codigo_hbt_otro_socio",
                      "codigo_hbt_sin_socio", "proveedores_em_activos", "proveedores_em_sin_empleado"),
                     (120, 95, 25, 90, 0, 88, 30, 28, 1, 1, 40, 35, 3, 2, 60, 20))),
        ],
        # Ventas del robot frente al reporte VENTAS_DETALLADAS, por mes y canal (sumas inventadas).
        "diagnostico/ventas_vs_reporte": [
            dict(zip(("mes", "canal", "lineas", "total_robot", "lineas_sin_fila_en_reporte",
                      "total_robot_sin_fila_en_reporte", "lineas_repetidas_en_reporte",
                      "total_extra_por_repeticion", "total_formula_reporte", "filas_reporte", "total_reporte",
                      "lineas_solo_impuesto", "total_formula_solo_impuesto", "lineas_sin_fila_servicio",
                      "total_robot_sin_fila_servicio"), f))
            for f in (
                ("2026-10", "CONS. INSTITUCIONAL", 120, Decimal("887000.00"), 3, Decimal("1000.00"), 15,
                 Decimal("460000.00"), Decimal("887000.00"), 132, Decimal("1346000.00"),
                 2, Decimal("300.00"), 1, Decimal("-800.00")),
                ("2026-10", "DISTRIBUCION", 900, Decimal("1626000.00"), 10, Decimal("500.00"), 40,
                 Decimal("136500.00"), Decimal("1626000.00"), 930, Decimal("1762000.00"),
                 0, Decimal("0.00"), 4, Decimal("-200.00")),
            )
        ],
        # Ciudad de envío: conteos por tipo de documento, inventados.
        "diagnostico/ciudad_envio": [
            dict(zip(("tipo", "documentos", "con_fila_direccion", "con_citys", "con_municipio",
                      "municipio_con_nombre", "citys_igual_municipio"), f))
            for f in (("factura", 500, 480, 0, 470, 465, 0), ("nota_credito", 40, 38, 0, 30, 30, 0))
        ],
        # País de origen de los artículos activos: una fila de conteos, inventados.
        "diagnostico/pais_origen": [
            dict(zip(("articulos_activos", "con_pais", "sin_pais", "paises_distintos"), (120, 90, 30, 7)))
        ],
        # Entregas y unidades de D1 (orden 20261211-bases-sap-050): series, conteos y unidades
        # inventados. Una serie sin nombre en NNM1 y una unidad NULL.
        "diagnostico/entregas_series": [
            {"serie": 25, "nombre_serie": "Primaria", "entregas": 340, "entregas_d1": 30},
            {"serie": 77, "nombre_serie": None, "entregas": 12, "entregas_d1": 2},
        ],
        "diagnostico/entregas_repetidas": [
            {"alcance": "todas", "numeros_repetidos": 5}, {"alcance": "d1", "numeros_repetidos": 1},
        ],
        "diagnostico/unidades_d1": [
            {"unidad_medida": "Caja", "lineas": 80}, {"unidad_medida": "UND", "lineas": 15},
            {"unidad_medida": None, "lineas": 2},
        ],
        # Correos de los proveedores (orden 20261211-bases-sap-052): conteos inventados.
        "diagnostico/correos_proveedores": [
            dict(zip(("alcance", "proveedores", "con_correo", "con_correo_valido", "con_varios",
                      "solo_contacto", "con_correo_fe", "sin_ninguno"), f))
            for f in (("todos", 40, 30, 27, 3, 4, 25, 6), ("activos", 32, 26, 24, 2, 3, 22, 3))
        ],
        # Pagos efectuados (orden 20261214-bases-sap-053): conteos, sumas, cuentas de mayor y una
        # muestra inventados. La muestra no trae total.
        "diagnostico/pagos_efectuados": [
            {"seccion": s, "clave": c, "pagos": n, "total": t} for s, c, n, t in (
                ("doc_type", "A", 4, 2000000), ("doc_type", "C", 1, 50000), ("doc_type", "S", 20, 90000000),
                ("cruce", "a_cuenta", 3, 1500000), ("cruce", "con_facturas", 16, 87000000),
                ("cruce", "solo_otras_lineas", 1, 1500000), ("cruce", "mixto", 2, 8000000),
                ("medio", "cheque", 1, 500000), ("medio", "transferencia", 24, 91550000),
                ("cuenta_transferencia", "11100505|A", 4, 2000000),
                ("cuenta_transferencia", "11100505|S", 15, 80000000),
                ("cuenta_transferencia", "11200510|S", 5, 9550000),
                ("muestra", "a_cuenta|1201|2026-10-20|S|N", 1, None),
                ("muestra", "con_facturas|1205|2026-10-25|S|Y", 1, None),
            )
        ],
        # NIT de los proveedores (tarea BC-01 de bases-compras): conteos inventados por grupo, alcance,
        # tipo de documento y patrón del NIT. Ningún código, nombre ni NIT.
        "diagnostico/nit_proveedores": [
            {"seccion": s, "clave": c, "cantidad": n} for s, c, n in (
                ("tipo_documento", "EM|activos|CC", 24), ("tipo_documento", "EM|activos|CE", 1),
                ("tipo_documento", "EM|todos|CC", 29), ("tipo_documento", "EM|todos|CE", 1),
                ("tipo_documento", "resto|activos|(vacio)", 2), ("tipo_documento", "resto|activos|CE", 3),
                ("tipo_documento", "resto|activos|NIT", 90), ("tipo_documento", "resto|activos|PA", 5),
                ("tipo_documento", "resto|todos|(vacio)", 4), ("tipo_documento", "resto|todos|CE", 3),
                ("tipo_documento", "resto|todos|NIT", 106), ("tipo_documento", "resto|todos|PA", 7),
                ("patron_nit", "EM|activos|solo_digitos", 25), ("patron_nit", "EM|todos|solo_digitos", 29),
                ("patron_nit", "EM|todos|vacio_o_na", 1),
                ("patron_nit", "resto|activos|digitos_guion_dv", 80),
                ("patron_nit", "resto|activos|guion_no_ascii", 2),
                ("patron_nit", "resto|activos|letras_o_prefijo", 4),
                ("patron_nit", "resto|activos|otra_puntuacion", 3), ("patron_nit", "resto|activos|puntos_miles", 2),
                ("patron_nit", "resto|activos|solo_digitos", 7), ("patron_nit", "resto|activos|vacio_o_na", 2),
                ("patron_nit", "resto|todos|digitos_guion_dv", 92), ("patron_nit", "resto|todos|guion_no_ascii", 2),
                ("patron_nit", "resto|todos|letras_o_prefijo", 6), ("patron_nit", "resto|todos|otra_puntuacion", 5),
                ("patron_nit", "resto|todos|puntos_miles", 3),
                ("patron_nit", "resto|todos|solo_digitos", 8), ("patron_nit", "resto|todos|vacio_o_na", 4),
                ("patron_por_tipo", "resto|activos|digitos_guion_dv|NIT", 80),
                ("patron_por_tipo", "resto|activos|letras_o_prefijo|PA", 5),
                ("patron_por_tipo", "resto|todos|vacio_o_na|(vacio)", 4),
            )
        ],
        # Campos de las órdenes de compra (OPOR): una fila de conteos inventados.
        "diagnostico/opor_campos": [
            dict(zip(("ordenes", "id_pedido_app_lleno", "id_pedido_app_vacio", "pedido_interno_lleno",
                      "pedido_interno_vacio"), (500, 0, 500, 120, 380)))
        ],
        # Ventas frente a contabilidad: Crédito - Débito por mes y cuenta de ingreso, inventados.
        "diagnostico/ventas_vs_contabilidad": [
            dict(zip(("mes", "cuenta", "nombre_cuenta", "clase", "neto", "neto_factura", "neto_nota_credito",
                      "neto_asiento_manual", "neto_otros", "neto_por_fecha_documento", "ventas_neta_mes"), f))
            for f in (
                ("2026-09", "41350501", "VENTAS", "venta", Decimal("1000.00"), Decimal("1000.00"),
                 Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("1000.00"), Decimal("1000.00")),
                ("2026-10", "41350501", "VENTAS", "venta", Decimal("2000.00"), Decimal("2000.00"),
                 Decimal("0.00"), Decimal("0.00"), Decimal("0.00"), Decimal("2000.00"), Decimal("1950.00")),
                ("2026-10", "41750501", "DEVOLUCIONES", "devolucion", Decimal("-100.00"), Decimal("0.00"),
                 Decimal("-100.00"), Decimal("0.00"), Decimal("0.00"), Decimal("-100.00"), Decimal("1950.00")),
                ("2026-10", "42100501", "FINANCIEROS", "no_operacional", Decimal("7.00"), Decimal("0.00"),
                 Decimal("0.00"), Decimal("0.00"), Decimal("7.00"), Decimal("7.00"), Decimal("1950.00")),
            )
        ],
        # Configuración de pagos (pedido de Tesorería 20261204-tesoreria-008), inventada.
        "diagnostico/series_pago_efectuado": [
            {"serie": 101, "nombre_serie": "Primaria", "indicador": "2026", "bloqueada": "N"},
            {"serie": 102, "nombre_serie": "Manual", "indicador": "Default", "bloqueada": "Y"},
        ],
        "diagnostico/series_pago_efectuado_defecto": [{"serie_por_defecto": 101}],
        "diagnostico/bancos_propios": [
            {"banco": "BCO1", "nombre_banco": "Banco Uno", "cuenta_mayor": "11100501",
             "nombre_cuenta_mayor": "Banco Uno corriente", "cuentas": 1},
            {"banco": "BCO2", "nombre_banco": "Banco Dos", "cuenta_mayor": "11100502",
             "nombre_cuenta_mayor": "Banco Dos ahorros", "cuentas": 2},
        ],
        # Solo conteos por caso; sin fila de "otra" (no hubo ninguna).
        "diagnostico/produccion_fechas": [
            {"relacion": "igual", "documentos": 4}, {"relacion": "un_dia_antes", "documentos": 21},
        ],
        # Por fuente y relación; las combinaciones sin documentos no salen.
        "diagnostico/produccion_fecha_real": [
            {"fuente": f, "relacion": r, "documentos": n} for f, r, n in (
                ("arbzeit_docdate", "igual", 23), ("arbzeit_docdate", "sin_dato", 2),
                ("arbzeit_fin", "despues", 5), ("arbzeit_fin", "igual", 18), ("arbzeit_fin", "sin_dato", 2),
                ("arbzeit_inicio", "antes_mas", 3), ("arbzeit_inicio", "sin_dato", 2),
                ("arbzeit_inicio", "un_dia_antes", 20), ("oign_taxdate", "igual", 25),
            )
        ],
    }


# --- Datos de prueba ---------------------------------------------------------


def _valor(columna: esquema.Columna, i: int) -> Any:
    if columna.tipo == esquema.ENTERO:
        return i
    if columna.tipo == esquema.MONTO:
        return Decimal(f"{1000 * i}.50")
    if columna.tipo == esquema.CANTIDAD:
        return Decimal(f"{i}.5")
    if columna.tipo == esquema.FECHA:
        return date(2026, 10, 1)
    if columna.tipo == esquema.HORA:
        return datetime(2026, 10, 20, 8, 0, 0)
    if columna.tipo == esquema.BOOL:
        return "Y"
    return f"{columna.nombre}-{i}"


def fila(parte: str, i: int, **valores: Any) -> dict[str, Any]:
    """Fila de HANA (llaves = alias del SQL) con valores de ejemplo de cada tipo."""
    columnas = esquema.PARTES[parte].columnas
    datos = {c.hana: _valor(c, i) for c in columnas}
    por_nombre = {c.nombre: c.hana for c in columnas}
    for nombre, valor in valores.items():
        datos[por_nombre.get(nombre, nombre)] = valor
    return datos


def datos_empresa(empresa: str, clientes: int = 3, proveedores: int = 2) -> dict[str, list[dict]]:
    """Filas por parte de una empresa. Los códigos llevan la empresa (CSGX001...).

    El cliente i se actualizó el 10+i de octubre de 2026 a las 09:00 (naive, hora de Bogotá).
    """
    def socio(parte: str, letra: str, i: int) -> dict[str, Any]:
        return fila(
            parte, i,
            codigo=f"{letra}{empresa}{i:03d}",
            nombre=f"Socio {letra}{i}",
            limite_credito=Decimal("1500000.505"),
            activo="Y" if i % 2 else "N",
            actualizado_en_sap=datetime(2026, 10, min(10 + i, 28), 9, 0, 0),
        )

    datos: dict[str, list[dict]] = {
        "clientes": [socio("clientes", "C", i) for i in range(1, clientes + 1)],
        "proveedores": [socio("proveedores", "P", i) for i in range(1, proveedores + 1)],
    }
    codigos = [f["codigo"] for f in datos["clientes"] + datos["proveedores"]]
    datos["direcciones"] = [
        fila("direcciones", n, codigo_socio=codigo, tipo=tipo, nombre=nombre)
        for n, (codigo, tipo, nombre) in enumerate(
            ((c, t, nom) for c in codigos for t, nom in (("B", "Principal"), ("S", "Bodega"))),
            start=1,
        )
    ]
    datos["contactos"] = [
        fila("contactos", n, contacto_id=n, codigo_socio=codigo)
        for n, codigo in enumerate(codigos, start=1)
    ]
    for parte in esquema.PARTES:
        if parte not in datos:
            datos[parte] = [fila(parte, i) for i in (1, 2)]
    # Dos artículos en la lista 1 (la pública de la prueba) y uno en otra lista.
    datos["precios"] = [
        fila("precios", 1, lista_codigo=1), fila("precios", 2, lista_codigo=1),
        fila("precios", 3, lista_codigo=2),
    ]
    datos["cartera"] = [fila("cartera", i) for i in (1, 2, 3)]
    # CUENTAS_POR_PAGAR: dos facturas por pagar (saldo negativo) y un saldo a favor, en las
    # cuentas de la empresa (config.CUENTAS_CXP_POR_DEFECTO).
    cuentas = CUENTAS_CXP_POR_DEFECTO[empresa]
    datos["cuentas_por_pagar"] = [
        fila("cuentas_por_pagar", i, codigo_sn=f"PN{empresa}{i:03d}", cuenta=cuentas[i % 2],
             saldo=Decimal(f"-{100 * i}.25"), por_pagar=Decimal(f"{100 * i}.25"), trans_id=500 + i)
        for i in (1, 2)
    ]
    datos["saldos_favor"] = [
        fila("saldos_favor", 3, codigo_sn=f"PI{empresa}003", cuenta=cuentas[0], saldo=Decimal("40.5"),
             por_pagar=Decimal("-40.5"), trans_id=503)
    ]
    # TESORERIA (contrato §15.3), con los alias de su consulta: un proveedor, uno congelado con
    # el correo de su contacto y un empleado. Valores inventados.
    datos["beneficiarios"] = [
        beneficiario(f"PN{empresa}001", "Proveedor uno", correo_socio="proveedor@example.com"),
        beneficiario(f"PN{empresa}002", "Proveedor dos", correo_socio=None,
                     correo_contacto="contacto@example.com", activo="N"),
        beneficiario(f"EM{empresa}003", "Empleado tres", correo_socio="empleado@example.com"),
    ]
    return datos


def beneficiario(codigo: str, nombre: str, *, documento: str | None = "000000001",
                 tipo_documento: str | None = "31", correo_socio: str | None = None,
                 correo_contacto: str | None = None, activo: str = "Y") -> dict[str, Any]:
    """Fila de tesoreria/beneficiarios.sql (llaves = alias de la consulta), con valores inventados."""
    return {"codigo": codigo, "nombre": nombre, "documento": documento, "tipo_documento": tipo_documento,
            "correo_socio": correo_socio, "correo_contacto": correo_contacto, "activo": activo}


def config_de_prueba(csv_dir: Path) -> Config:
    return Config(
        vpn=VpnConfig(Path("sccli.exe"), "vpn-de-prueba", "u", "clave-vpn-prueba", 5, True),
        hana=HanaConfig(
            host="hana.prueba.local",
            port=30015,
            timeout=60,
            empresas={
                codigo: EmpresaHana(
                    codigo, f"usuario-{codigo}", f"clave-{codigo}-prueba", esquema_db, lista_precios=1,
                    cuentas_cartera=CUENTAS_CARTERA_POR_DEFECTO[codigo],
                    cuentas_cxp=CUENTAS_CXP_POR_DEFECTO[codigo],
                    cxp_excluir_asientos=CXP_EXCLUIR_ASIENTOS_POR_DEFECTO[codigo],
                    cxp_prefijos=CXP_PREFIJOS_POR_DEFECTO[codigo],
                )
                for codigo, esquema_db in ESQUEMAS.items()
            },
        ),
        api=ApiConfig("https://bases.prueba.test", "r2026a", "secreto-robot-de-prueba"),
        csv_dir=csv_dir,
        franjas=["00:00"],
        margen_franja_min=15,
        historial_documentos=False,
        alertas=AlertaConfig("", 587, "", ""),
    )


# --- VPN ---------------------------------------------------------------------


class VpnFalsa:
    """Mismos métodos que RobotVPN: conectar(), desconectar(), esta_conectado() y
    forzar_desconexion()."""

    def __init__(self, linea: list, *, fallar: bool = False) -> None:
        self.linea = linea
        self.fallar = fallar
        self.arriba = False
        self.conexiones = 0

    def conectar(self) -> None:
        self.conexiones += 1
        self.linea.append(("vpn", "conectar"))
        if self.fallar:
            raise VpnError("No se pudo conectar la VPN tras 3 intentos.")
        self.arriba = True
        self.linea.append(("vpn", "arriba"))

    def desconectar(self) -> None:
        self.arriba = False
        self.linea.append(("vpn", "abajo"))

    def esta_conectado(self) -> bool:
        return self.arriba

    def forzar_desconexion(self) -> None:
        """Como RobotVPN.forzar_desconexion: baja el túnel aunque no lo hayamos subido."""
        self.arriba = False
        self.linea.append(("vpn", "forzada"))


# --- HANA --------------------------------------------------------------------


class _Cursor:
    def __init__(self, hana: "HanaFalsa", empresa: str, esquema_db: str, conexion: int = 0) -> None:
        self.hana = hana
        self.empresa = empresa
        self.esquema = esquema_db
        self.conexion = conexion
        self.description: list[tuple] | None = None
        self._filas: list[tuple] = []

    def execute(self, sql: str, params: Any = None) -> None:
        h = self.hana
        if h.vpn is not None and not h.vpn.arriba:
            raise AssertionError("Consulta a HANA con la VPN abajo.")
        if sql.strip() == consultas.SQL_VENTANA:
            self._ventana(sql)
            return
        # La carga inicial de PRODUCCION fija la ventana (consultas.sql_desde_fecha) y el
        # histórico de VENTAS la cambia por un rango (consultas.sql_rango): se reconoce el
        # archivo con la expresión de vuelta en su lugar.
        rango = _RE_RANGO.search(sql)
        original = _RE_RANGO.sub(f">= {consultas.EXPRESION_VENTANA}", sql)
        original = _RE_VENTANA_FIJA.sub(consultas.EXPRESION_VENTANA, original)
        # CUENTAS_POR_PAGAR cambia por empresa el filtro de prefijos (consultas.sql_prefijos_cxp):
        # se reconoce el archivo con el filtro de vuelta como lo trae.
        prefijos_cxp = _RE_PREFIJOS_CXP.search(sql)
        original = _RE_PREFIJOS_CXP.sub(lambda _: _PREFIJOS_DEL_ARCHIVO, original)
        # Columnas marcadas que el robot cambió por NULL: la línea del archivo, de vuelta.
        nulas = tuple(m.group(1) for m in _RE_NULO_MARCADO.finditer(sql))
        original = _RE_NULO_MARCADO.sub(lambda m: h.lineas_marcadas[(m.group(1), m.group(2))], original)
        parte = h.identificar(original, self.esquema, self.empresa)
        params = tuple(params or ())
        if parte not in esquema.PARTES:
            self._otra(sql, parte, params, nulas)
            return
        proyeccion = _RE_PROYECCION.match(sql.lstrip())
        if sql.lstrip().upper().startswith("SELECT COUNT(*)"):
            tipo = "contar"
        elif proyeccion:
            tipo = "complemento"
        elif 'X."actualizado_en_sap" >= ?' in sql:
            tipo = "cambios"
        elif 'X."codigo_socio" IN (' in sql:
            tipo = "socios"
        else:
            tipo = "todo"
        h.ejecutadas.append(Ejecucion(self.empresa, tipo, parte, params, sql, self.conexion))
        h.linea.append(("hana", "consulta", self.empresa, parte, tipo))
        if (self.empresa, parte) in h.partes_que_fallan:
            raise RuntimeError(h.texto_de_falla)

        filas = list(h.datos.get(self.empresa, {}).get(parte, []))
        if 'X."actualizado_en_sap" >= ?' in sql:
            filas = [f for f in filas if f["actualizado_en_sap"] >= params[0]]
        if 'X."codigo_socio" IN (' in sql:
            codigos = set(params)
            filas = [f for f in filas if f["codigo_socio"] in codigos]
        lista = _RE_LISTA_PRECIOS.search(sql)
        if lista:
            filas = [f for f in filas if f["lista_codigo"] == int(lista.group(1))]
        if esquema.PARTES[parte].conjunto == "CUENTAS_POR_PAGAR":
            cuentas = _RE_CUENTAS_CXP.search(sql)
            if not cuentas:
                raise AssertionError("CUENTAS_POR_PAGAR sin el filtro de cuentas de la empresa.")
            permitidas = {c.strip().strip("'") for c in cuentas.group(1).split(",")}
            excluir = _RE_EXCLUIR_CXP.search(sql)
            excluidos = {int(x) for x in excluir.group(1).split(",")} if excluir else set()
            filas = [f for f in filas if f["Cuenta visible"] in permitidas and f["trans_id"] not in excluidos]
            if not prefijos_cxp:
                raise AssertionError("CUENTAS_POR_PAGAR sin el filtro de prefijos del código del socio.")
            prefijos = tuple(_RE_PREFIJO_CXP.findall(prefijos_cxp.group(0)))
            filas = [f for f in filas if str(f["Código SN"]).startswith(prefijos)]
        if rango:
            desde, hasta = (date.fromisoformat(d) for d in rango.groups())
            columna = esquema.PARTES[parte].columna_ventana
            [alias] = [c.hana for c in esquema.PARTES[parte].columnas if c.nombre == columna]
            filas = [f for f in filas if desde <= f[alias] <= hasta]

        if tipo == "contar":
            self.description = [("COUNT(*)",)]
            self._filas = [(len(filas),)]
            return
        for patron, etiqueta in _NULOS_VENTAS:
            if patron.search(sql):
                filas = [{**f, etiqueta: None} for f in filas]
        if proyeccion:
            alias = re.findall(r'X\."([^"]+)"', proyeccion.group(1))
            adentro = sql[proyeccion.end():]
            for etiqueta in alias:
                if f'AS "{etiqueta}"' not in adentro:
                    raise RuntimeError(f'invalid column name: "{etiqueta}"')
            self.description = [(a,) for a in alias]
            self._filas = [tuple(f.get(a) for a in alias) for f in filas]
            return
        quitar = h.columnas_que_faltan.get((self.empresa, parte), set())
        if esquema.PARTES[parte].conjunto == "TESORERIA":
            columnas_consulta = columnas_select(consultas.leer(esquema.PARTES[parte].consulta, self.esquema))
            alias = [a for a in columnas_consulta if a not in quitar]
        else:
            alias = [c.hana for c in esquema.PARTES[parte].columnas if c.nombre not in quitar]
        self.description = [(a,) for a in alias]
        self._filas = [tuple(f.get(a) for a in alias) for f in filas]

    def _ventana(self, sql: str) -> None:
        h = self.hana
        h.ejecutadas.append(Ejecucion(self.empresa, "ventana", "ventana", (), sql, self.conexion))
        h.linea.append(("hana", "consulta", self.empresa, "ventana", "ventana"))
        pendientes = h.ventanas.get(self.empresa) or []
        dia = pendientes.pop(0) if pendientes else h.ventana
        self.description = [("ADD_DAYS(CURRENT_DATE,-6-DAYOFMONTH(CURRENT_DATE))",)]
        self._filas = [(dia,)]

    def _otra(self, sql: str, clave: str, params: tuple, nulas: tuple[str, ...] = ()) -> None:
        """Consultas del archivo, del catálogo, del diagnóstico y de tablas @HBT_*."""
        h = self.hana
        desde = _RE_REGISTRO_DESDE.search(sql)
        hasta = _RE_REGISTRO_HASTA.search(sql)
        tipo = "registro" if (desde or hasta) else "todo"
        h.ejecutadas.append(Ejecucion(self.empresa, tipo, clave, params, sql))
        h.linea.append(("hana", "consulta", self.empresa, clave, tipo))
        if (self.empresa, clave) in h.partes_que_fallan:
            raise RuntimeError(h.texto_de_falla)
        codigo = re.sub(r"--[^\n]*", "", sql)
        for campo in sorted(h.campos_que_faltan.get((self.empresa, clave), set())):
            if f'"{campo}"' in codigo:
                raise RuntimeError(f"invalid column name: {campo}")
        filas = [{**f, **dict.fromkeys(nulas)} for f in h.archivo.get(self.empresa, {}).get(clave, [])]
        if desde:
            col = desde.group(1)
            filas = [f for f in filas if col in f and params[0] <= f[col] < params[1]]
        elif hasta:
            col = hasta.group(1)
            filas = [f for f in filas if col in f and f[col] < params[0]]
        columnas = columnas_select(sql if clave.startswith("@") else h.otras[clave])
        self.description = [(c,) for c in columnas]
        self._filas = [tuple(f.get(c) for c in columnas) for f in filas]

    def fetchmany(self, n: int) -> list[tuple]:
        lote, self._filas = self._filas[:n], self._filas[n:]
        return lote

    def close(self) -> None:
        pass


class ConexionFalsa:
    def __init__(self, hana: "HanaFalsa", empresa: str, esquema_db: str, numero: int = 0) -> None:
        self.hana = hana
        self.empresa = empresa
        self.esquema = esquema_db
        self.numero = numero

    def cursor(self) -> _Cursor:
        return _Cursor(self.hana, self.empresa, self.esquema, self.numero)


@dataclass
class HanaFalsa:
    datos: dict[str, dict[str, list[dict]]]  # empresa -> parte -> filas
    linea: list = field(default_factory=list)
    vpn: VpnFalsa | None = None  # si se da, consultar con la VPN abajo es un error
    ejecutadas: list[Ejecucion] = field(default_factory=list)
    empresas_que_fallan: set[str] = field(default_factory=set)
    partes_que_fallan: set[tuple[str, str]] = field(default_factory=set)
    texto_de_falla: str = "falla simulada de la consulta"  # texto del driver en una falla
    columnas_que_faltan: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    archivo: dict[str, dict[str, list[dict]]] = field(default_factory=dict)  # empresa -> clave -> filas
    # (empresa, clave del archivo) -> campos de SAP que no existen en esa empresa.
    campos_que_faltan: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    _textos: dict[tuple[str, str], dict[str, str]] = field(default_factory=dict)
    _otras: dict[str, str] = field(default_factory=dict)
    ventanas: dict[str, list[date]] = field(default_factory=dict)  # empresa -> días, en orden
    ventana: date = date(2026, 9, 24)  # ADD_DAYS(CURRENT_DATE, -6 - DAYOFMONTH(...)) el 26/10
    conexiones: int = 0  # conexiones abiertas: la última es la de número `conexiones`

    @property
    def otras(self) -> dict[str, str]:
        """Texto de cada consulta del archivo, el catálogo y el diagnóstico, por clave."""
        if not self._otras:
            for carpeta in OTRAS_CARPETAS:
                for ruta in sorted((QUERIES / carpeta).rglob("*.sql")):
                    clave = ruta.relative_to(QUERIES).with_suffix("").as_posix()
                    self._otras[clave] = consultas.leer(f"{clave}.sql", "")
        return self._otras

    @property
    def lineas_marcadas(self) -> dict[tuple[str, str], str]:
        """(etiqueta, marca) -> la línea del archivo que la trae, de todas las consultas."""
        return {
            (m.group(1), m.group(2)): m.group(0)
            for texto in self.otras.values() for m in _RE_ETIQUETA_MARCADA.finditer(texto)
        }

    @contextmanager
    def conectar(self, cfg_hana: HanaConfig, empresa: EmpresaHana) -> Iterator[ConexionFalsa]:
        if self.vpn is not None and not self.vpn.arriba:
            raise AssertionError("Conexión a HANA con la VPN abajo.")
        self.linea.append(("hana", "conectar", empresa.codigo))
        if empresa.codigo in self.empresas_que_fallan:
            raise HanaError(f"No se pudo conectar a HANA ({empresa.codigo}) tras 3 intentos: simulado")
        try:
            self.conexiones += 1
            yield ConexionFalsa(self, empresa.codigo, empresa.esquema, self.conexiones)
        finally:
            self.linea.append(("hana", "cerrar", empresa.codigo))

    def identificar(self, sql: str, esquema_db: str, empresa: str = "") -> str:
        # Ventas y pedidos cambian por empresa (consultas.sql_de_empresa): se busca su texto ya cambiado.
        if (esquema_db, empresa) not in self._textos:
            textos_empresa: dict[str, str] = {}
            for nombre, parte in esquema.PARTES.items():
                texto = consultas.leer(parte.consulta, esquema_db)
                if empresa:
                    texto = consultas.sql_de_empresa(parte, texto, empresa)
                textos_empresa[nombre] = texto
            self._textos[(esquema_db, empresa)] = textos_empresa
        textos = {**self.otras, **self._textos[(esquema_db, empresa)]}
        encontradas = [n for n, texto in textos.items() if texto in sql]
        if not encontradas:
            m = _RE_HBT.search(sql)
            if m:
                return m.group(1)
            raise AssertionError(f"SQL que no sale de ningún archivo de robot/queries: {sql[:80]!r}")
        return max(encontradas, key=lambda n: len(textos[n]))

    def de(self, empresa: str, tipo: str | None = None, parte: str | None = None) -> list[Ejecucion]:
        return [
            e for e in self.ejecutadas
            if e.empresa == empresa and (tipo is None or e.tipo == tipo) and (parte is None or e.parte == parte)
        ]


def revisar_fases(linea: list) -> None:
    """Con la VPN arriba solo hay HANA; con la VPN abajo, nunca HANA. Termina abajo."""
    arriba = False
    for evento in linea:
        if evento[0] == "vpn":
            if evento[1] == "arriba":
                arriba = True
            elif evento[1] == "abajo":
                arriba = False
        elif evento[0] in ("api", "csv"):
            assert not arriba, f"{evento} con la VPN arriba"
        elif evento[0] == "hana":
            assert arriba, f"{evento} con la VPN abajo"
    assert not arriba, "La VPN quedó arriba"
