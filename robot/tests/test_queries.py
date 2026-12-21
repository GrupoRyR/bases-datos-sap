"""Revisión estática de robot/queries: reglas del plan §5 y columnas del contrato."""
from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

import config
import consultas
from esquema import PARTES, PARTES_POR_CONJUNTO

QUERIES = Path(__file__).resolve().parent.parent / "queries"
ARCHIVOS = sorted(QUERIES.rglob("*.sql"))
ESQUEMAS = ("SEGUREX", "HBT_SDERIVADOS")
VALIDAR = "VALIDAR CON DATOS REALES"
# Las únicas consultas que leen las cuentas bancarias de los socios (OCRB): diagnósticos de
# solo conteos (orden 20261204-bases-sap-030). Ningún valor de OCRB sale de HANA; lo revisa
# test_diagnostico.py.
CONSULTAS_CON_OCRB = frozenset({
    "diagnostico/cuentas_bancarias.sql",
    "diagnostico/cuentas_bancarias_cifradas.sql",
})


def _id(ruta: Path) -> str:
    return ruta.relative_to(QUERIES).as_posix()


def _texto(ruta: Path) -> str:
    return ruta.read_text(encoding="utf-8")


def _sin_comentarios(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


def _alias(sql: str) -> list[str]:
    return re.findall(r'\bAS\s+"([^"]+)"', _sin_comentarios(sql), flags=re.IGNORECASE)


def test_hay_consultas():
    assert len(ARCHIVOS) >= 19


@pytest.mark.parametrize("ruta", ARCHIVOS, ids=_id)
def test_reglas_de_cada_archivo(ruta: Path):
    sql = _texto(ruta)
    codigo = _sin_comentarios(sql)
    assert not re.search(r"SELECT\s+(\w+\s*\.\s*)?\*", sql, re.IGNORECASE), "SELECT *"
    assert not re.search(r"\.\s*\*", sql), "columna.* en vez de columnas listadas"
    assert "?" not in sql, "sin parámetros: debe correr tal cual en el Query Manager"
    if _id(ruta) not in CONSULTAS_CON_OCRB:
        assert not re.search(r"\bOCRB\b", sql, re.IGNORECASE)
    assert not re.search(r"password", sql, re.IGNORECASE)
    for esquema in ESQUEMAS:
        assert f'"{esquema}".' not in codigo and f"{esquema}." not in codigo, (
            "tablas sin esquema: lo pone la conexión"
        )


def _parte_de(ruta: Path) -> str:
    return ruta.stem


MAESTROS = sorted((QUERIES / "maestros").rglob("*.sql"))


@pytest.mark.parametrize("ruta", MAESTROS, ids=_id)
def test_alias_de_maestros_son_las_columnas_del_contrato(ruta: Path):
    parte = PARTES[_parte_de(ruta)]
    alias = _alias(_texto(ruta))
    assert len(alias) == len(set(alias)), "alias repetido"
    assert set(alias) == set(parte.nombres)


@pytest.mark.parametrize("parte, nuevas", [
    ("clientes", [('T0."CntctPrsn"', "contacto_principal"), ('T0."U_HBT_TipDoc"', "tipo_documento")]),
    ("proveedores", [('T0."CntctPrsn"', "contacto_principal"), ('T0."U_HBT_TipDoc"', "tipo_documento"),
                     ("""CASE WHEN T0."frozenFor" = 'Y' THEN 'Y' ELSE 'N' END""", "bloqueado"),
                     ("C.CORREO", "correo_contacto")]),
    ("contactos", [('T0."Tel2"', "telefono_2")]),
])
def test_columnas_nuevas_de_maestros_van_al_final(parte, nuevas):
    # Contrato §5.2: van al final, en el orden en que llegaron, para no correr
    # las posiciones de las demás.
    sql = _sin_comentarios(_texto(QUERIES / "maestros" / f"{parte}.sql"))
    assert _alias(sql)[-len(nuevas):] == [alias for _, alias in nuevas]
    for origen, alias in nuevas:
        assert re.search(rf'{re.escape(origen)}\s+AS\s+"{alias}"', sql)


def test_cada_parte_de_maestros_tiene_consulta_en_cada_esquema(monkeypatch):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    for nombre in PARTES_POR_CONJUNTO["MAESTROS"]:
        for esquema in ESQUEMAS:
            assert consultas.leer(PARTES[nombre].consulta, esquema)
    for esquema in ESQUEMAS:
        ruta = consultas.ruta_consulta("maestros/precios.sql", esquema)
        assert ruta == QUERIES / "maestros" / "precios.sql"
        assert not (QUERIES / "maestros" / esquema / "precios.sql").exists()


def test_precios_trae_todas_las_listas_y_no_filtra_por_nombre():
    # La lista pública se elige por número desde el robot (consultas.leer_parte).
    sql = _sin_comentarios(_texto(QUERIES / "maestros" / "precios.sql"))
    assert "WHERE" not in sql.upper()
    assert "ListName" in sql  # solo como columna lista_nombre


# --- Compras (contrato §16.1 y §16.2): catálogos y columnas nuevas de proveedores ---------

VALIDAR_CATALOGO = "VALIDAR CON EL CATÁLOGO"
# Tabla y columnas de SAP que lee cada catálogo de Compras: solo las de §5.2, nunca saldos.
CATALOGOS_COMPRAS = {
    "cuentas_contables": ("OACT", {"AcctCode", "AcctName", "FormatCode", "Postable", "Levels",
                                   "FatherNum", "Frozen"}),
    "centros_costo": ("OPRC", {"PrcCode", "PrcName", "DimCode", "ValidFrom", "ValidTo", "Active"}),
    "unidades_medida": ("OUOM", {"UomCode", "UomName", "UomEntry", "Locked"}),
}


def test_proveedores_lleva_bloqueado_y_correo_contacto_al_final_y_clientes_no():
    # Contrato §5.2 y §16.2: después de tipo_documento, en ese orden; clientes no las lleva.
    proveedores = _alias(_texto(QUERIES / "maestros" / "proveedores.sql"))
    assert proveedores[-3:] == ["tipo_documento", "bloqueado", "correo_contacto"]
    clientes = _alias(_texto(QUERIES / "maestros" / "clientes.sql"))
    assert clientes[-1] == "tipo_documento"
    assert not {"bloqueado", "correo_contacto"} & set(clientes)
    assert "OCPR" not in _sin_comentarios(_texto(QUERIES / "maestros" / "clientes.sql"))


@pytest.mark.parametrize("parte", list(CATALOGOS_COMPRAS))
def test_catalogos_de_compras_leen_solo_las_columnas_del_contrato(parte: str):
    tabla, columnas = CATALOGOS_COMPRAS[parte]
    sql = _texto(QUERIES / "maestros" / f"{parte}.sql")
    assert set(_columnas(sql)) == columnas
    assert re.findall(r'FROM\s+"(\w+)"', _sin_comentarios(sql)) == [tabla]
    assert "WITH" not in _sin_comentarios(sql).upper().split()
    # Las columnas sin confirmar las valida el coordinador con --catalogo (contrato §16.1).
    assert VALIDAR_CATALOGO in sql


def _sqlite_con_socios() -> sqlite3.Connection:
    """OCRD y OCPR en SQLite, con las funciones de HANA que usa la consulta de socios."""
    con = sqlite3.connect(":memory:")
    con.create_function("ADD_SECONDS", 2, lambda momento, segundos: momento)
    con.create_function("FLOOR", 1, math.floor)
    con.create_function("MOD", 2, lambda a, b: a % b)
    con.executescript("""
        CREATE TABLE "OCRD" ("CardCode" TEXT, "CardType" TEXT, "CardName" TEXT, "CardFName" TEXT,
            "LicTradNum" TEXT, "GroupCode" INT, "SlpCode" INT, "GroupNum" INT, "ListNum" INT,
            "Phone1" TEXT, "Phone2" TEXT, "Cellular" TEXT, "E_Mail" TEXT, "City" TEXT,
            "CreditLine" REAL, "ConnBP" TEXT, "validFor" TEXT, "frozenFor" TEXT, "UpdateDate" TEXT,
            "UpdateTS" INT, "CreateDate" TEXT, "CntctPrsn" TEXT, "U_HBT_TipDoc" TEXT);
        CREATE TABLE "OCPR" ("CardCode" TEXT, "Name" TEXT, "E_MailL" TEXT);
    """)
    # (CardCode, CardType, validFor, frozenFor, CntctPrsn); valores inventados.
    socios = [
        ("PN000000001", "S", "Y", "Y", "Ana"),         # congelado: bloqueado e inactivo
        ("PN000000002", "S", "N", "N", "Sin correo"),  # inactivo, no bloqueado
        ("PN000000003", "S", "Y", "N", None),          # sin contacto por defecto
        ("PN000000004", "S", "Y", None, "Varios"),     # frozenFor vacío: no bloqueado
        ("CN000000005", "C", "Y", "Y", "Ana"),         # cliente: no sale
    ]
    for codigo, tipo, valido, congelado, contacto in socios:
        con.execute(
            'INSERT INTO "OCRD" ("CardCode", "CardType", "CardName", "validFor", "frozenFor", '
            '"UpdateDate", "UpdateTS", "CreateDate", "CntctPrsn") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (codigo, tipo, f"Socio {codigo}", valido, congelado, "2026-10-20", 93015, "2026-01-02", contacto),
        )
    contactos = [
        ("PN000000001", "Ana", "  "),                     # vacío: no cuenta
        ("PN000000001", "Ana", "zeta@example.com"),
        ("PN000000001", "Ana", "proveedor@example.com"),  # el menor de los no vacíos
        ("PN000000001", "Luis", "otro@example.com"),      # no es el contacto por defecto
        ("PN000000002", "Sin correo", ""),
        ("PN000000002", "Sin correo", None),
        ("PN000000003", "Ana", "nadie@example.com"),
        ("PN000000004", "Varios", "uno@example.com; dos@example.com"),
        ("CN000000005", "Ana", "cliente@example.com"),
    ]
    con.executemany('INSERT INTO "OCPR" VALUES (?, ?, ?)', contactos)
    return con


def _en_sqlite(con: sqlite3.Connection, sql: str) -> list[dict]:
    # SQLite no tiene TIMESTAMP: con ese CAST un texto de fecha queda en su número inicial.
    cursor = con.execute(sql.replace(" AS TIMESTAMP)", " AS TEXT)"))
    nombres = [d[0] for d in cursor.description]
    return [dict(zip(nombres, fila)) for fila in cursor.fetchall()]


def test_proveedores_en_sqlite_trae_bloqueado_y_el_correo_del_contacto_por_defecto():
    filas = _en_sqlite(_sqlite_con_socios(), _texto(QUERIES / "maestros" / "proveedores.sql"))
    # Una fila por proveedor: los contactos repetidos con el mismo nombre no la duplican.
    assert [(f["codigo"], f["activo"], f["bloqueado"], f["correo_contacto"]) for f in filas] == [
        ("PN000000001", "N", "Y", "proveedor@example.com"),
        ("PN000000002", "N", "N", None),
        ("PN000000003", "Y", "N", None),
        # Tal como llega de SAP: sin partir ni validar (contrato §16.2).
        ("PN000000004", "Y", "N", "uno@example.com; dos@example.com"),
    ]


def test_clientes_en_sqlite_sigue_igual_sin_las_columnas_de_compras():
    filas = _en_sqlite(_sqlite_con_socios(), _texto(QUERIES / "maestros" / "clientes.sql"))
    assert [f["codigo"] for f in filas] == ["CN000000005"]
    assert list(filas[0])[-2:] == ["contacto_principal", "tipo_documento"]


def test_catalogos_de_compras_en_sqlite_calculan_imputable_y_activo():
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE "OACT" ("AcctCode" TEXT, "AcctName" TEXT, "FormatCode" TEXT, "Postable" TEXT,
            "Levels" INT, "FatherNum" TEXT, "Frozen" TEXT);
        CREATE TABLE "OPRC" ("PrcCode" TEXT, "PrcName" TEXT, "DimCode" INT, "ValidFrom" TEXT,
            "ValidTo" TEXT, "Active" TEXT);
        CREATE TABLE "OUOM" ("UomEntry" INT, "UomCode" TEXT, "UomName" TEXT, "Locked" TEXT);
        INSERT INTO "OACT" VALUES ('1', 'Activo', '1', 'N', 1, NULL, 'N');
        INSERT INTO "OACT" VALUES ('1105050101', 'Caja general', '110505-01', 'Y', 5, '11050501', 'N');
        INSERT INTO "OACT" VALUES ('1105050102', 'Caja menor', '110505-02', 'Y', 5, '11050501', 'Y');
        INSERT INTO "OPRC" VALUES ('CC01', 'Planta', 1, '2026-01-01', NULL, 'Y');
        INSERT INTO "OPRC" VALUES ('CC02', 'Bodega', 2, '2025-01-01', '2025-12-31', 'N');
        INSERT INTO "OUOM" VALUES (7, 'CAJA', 'Caja x 12', 'N');
        INSERT INTO "OUOM" VALUES (8, 'ROLLO', 'Rollo', 'Y');
    """)
    cuentas = _en_sqlite(con, _texto(QUERIES / "maestros" / "cuentas_contables.sql"))
    assert [(c["codigo"], c["imputable"], c["nivel"], c["cuenta_padre"], c["activo"]) for c in cuentas] == [
        ("1", "N", 1, None, "Y"),
        ("1105050101", "Y", 5, "11050501", "Y"),
        ("1105050102", "Y", 5, "11050501", "N"),
    ]
    centros = _en_sqlite(con, _texto(QUERIES / "maestros" / "centros_costo.sql"))
    assert [(c["codigo"], c["dimension"], c["valido_hasta"], c["activo"]) for c in centros] == [
        ("CC01", 1, None, "Y"), ("CC02", 2, "2025-12-31", "N"),
    ]
    unidades = _en_sqlite(con, _texto(QUERIES / "maestros" / "unidades_medida.sql"))
    assert [(u["codigo"], u["numero_interno"], u["activo"]) for u in unidades] == [
        ("CAJA", 7, "Y"), ("ROLLO", 8, "N"),
    ]


CARTERA = QUERIES / "cartera" / "cartera.sql"
CUENTAS_DE_CARTERA = {
    "SGX": ("13050505", "13050510", "13051005"),
    "SDC": ("13050501", "13051005"),
}


def test_cartera_es_una_sola_consulta_para_todos_los_esquemas(monkeypatch):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    assert sorted(p.name for p in (QUERIES / "cartera").iterdir()) == ["cartera.sql"]
    for esquema in ESQUEMAS:
        assert consultas.ruta_consulta(PARTES["cartera"].consulta, esquema) == CARTERA


def test_cartera_trae_todas_las_etiquetas():
    sql = _texto(CARTERA)
    for columna in PARTES["cartera"].columnas:
        assert f'"{columna.hana}"' in sql, columna.hana
    assert "GESTOR_CARTERA/etl/queries/cartera.sql" in sql


def test_cartera_no_filtra_por_cuenta_y_trae_la_etiqueta_para_filtrar_afuera():
    codigo = _sin_comentarios(_texto(CARTERA))
    assert not re.search(r'"Account"\s+(IN|=)', codigo), "el filtro por cuenta lo pone el robot"
    assert 'T0."Account"                                      AS "Cuenta visible"' in codigo


# --- Cartera: filtrar por cuenta afuera da lo mismo que dentro ---------------------------
#
# La consulta única trae todas las cuentas y el robot se queda con las de la empresa
# (consultas.sql_cuentas). Se prueba contra los datos de un SQLite en memoria, con
# DAYS_BETWEEN de HANA como función propia, que la consulta de antes (con el
# `AND T0."Account" IN (...)` dentro del WHERE) y la de ahora dan las mismas filas.

_FILTRO_DE_ANTES = 'WHERE T1."CardType" = \'C\'\n'


def _sqlite_con_cartera() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.create_function(
        "DAYS_BETWEEN", 2, lambda a, b: (date.fromisoformat(b) - date.fromisoformat(a)).days
    )
    con.executescript("""
        CREATE TABLE "JDT1" ("TransId" INT, "Line_ID" INT, "Account" TEXT, "ShortName" TEXT,
            "TransType" INT, "BaseRef" TEXT, "Ref1" TEXT, "Ref2" TEXT, "RefDate" TEXT,
            "DueDate" TEXT, "TaxDate" TEXT, "Debit" REAL, "Credit" REAL,
            "BalDueDeb" REAL, "BalDueCred" REAL);
        CREATE TABLE "OCRD" ("CardCode" TEXT, "CardName" TEXT, "LicTradNum" TEXT, "CardType" TEXT,
            "GroupCode" INT, "SlpCode" INT, "City" TEXT, "CreditLine" REAL, "GroupNum" INT);
        CREATE TABLE "OCRG" ("GroupCode" INT, "GroupName" TEXT);
        CREATE TABLE "OSLP" ("SlpCode" INT, "SlpName" TEXT, "Email" TEXT);
        CREATE TABLE "OCTG" ("GroupNum" INT, "PymntGroup" TEXT);
        CREATE TABLE "OINV" ("TransId" INT, "DocTotal" REAL, "VatSum" REAL);
        CREATE TABLE "ORIN" ("TransId" INT, "DocTotal" REAL, "VatSum" REAL);
        INSERT INTO "OCRG" VALUES (1, 'Mayoristas');
        INSERT INTO "OSLP" VALUES (7, 'Ana', 'ANA@PRUEBA.TEST');
        INSERT INTO "OCTG" VALUES (1, 'Neto 30');
        INSERT INTO "OCRD" VALUES ('C1', 'Cliente uno', '900', 'C', 1, 7, 'Bogotá', 1000, 1);
        INSERT INTO "OCRD" VALUES ('C2', 'Cliente dos', '901', 'C', 1, NULL, 'Cali', 0, 1);
        INSERT INTO "OCRD" VALUES ('P1', 'Proveedor', '902', 'S', 1, NULL, 'Cali', 0, 1);
        INSERT INTO "OINV" VALUES (100, 119, 19);
        INSERT INTO "ORIN" VALUES (101, 119, 19);
    """)
    # (TransId, cuenta, socio, debe, haber, saldo debe, saldo haber, vence)
    asientos = [
        (100, "13050505", "C1", 119, 0, 119, 0, "2026-08-01"),  # solo Segurex
        (101, "13050505", "C2", 0, 119, 0, 119, "2026-09-15"),  # nota crédito, solo Segurex
        (102, "13050501", "C1", 50, 0, 50, 0, "2026-07-01"),    # solo Derivados
        (103, "13050501", "C2", 70, 0, 20, 0, "2026-10-30"),
        (104, "13051005", "C1", 30, 0, 30, 0, "2026-06-01"),    # las dos empresas
        (105, "13051005", "C2", 40, 0, 0, 0, "2026-06-01"),     # sin saldo: no sale
        (106, "13059999", "C1", 10, 0, 10, 0, "2026-06-01"),    # otra cuenta por cobrar
        (107, "13050505", "P1", 10, 0, 10, 0, "2026-06-01"),    # de un proveedor: no sale
    ]
    for linea, (trans, cuenta, socio, debe, haber, saldo_debe, saldo_haber, vence) in enumerate(asientos):
        con.execute(
            'INSERT INTO "JDT1" VALUES (?, ?, ?, ?, 13, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (trans, linea, cuenta, socio, f"B{trans}", f"R{trans}", f"X{trans}", "2026-05-01",
             vence, "2026-05-01", debe, haber, saldo_debe, saldo_haber),
        )
    return con


def _filas(con: sqlite3.Connection, sql: str) -> list[tuple]:
    return sorted(con.execute(sql).fetchall(), key=repr)


@pytest.mark.parametrize("empresa, cuentas", CUENTAS_DE_CARTERA.items())
def test_filtrar_las_cuentas_afuera_da_lo_mismo_que_dentro(empresa: str, cuentas: tuple[str, ...]):
    sql = _texto(CARTERA).rstrip()
    lista = ", ".join(f"'{c}'" for c in cuentas)
    assert _FILTRO_DE_ANTES in sql
    de_antes = sql.replace(_FILTRO_DE_ANTES, f'{_FILTRO_DE_ANTES}      AND T0."Account" IN ({lista})\n')
    con = _sqlite_con_cartera()

    de_ahora = _filas(con, consultas.sql_cuentas(sql, cuentas))

    assert de_ahora == _filas(con, de_antes)
    assert de_ahora, "la prueba necesita filas"
    posicion = [d[0] for d in con.execute(de_antes).description].index("Cuenta visible")
    assert {fila[posicion] for fila in de_ahora} <= set(cuentas)


def test_las_dos_empresas_ven_cuentas_distintas_en_la_misma_consulta():
    sql, con = _texto(CARTERA).rstrip(), _sqlite_con_cartera()
    sgx = _filas(con, consultas.sql_cuentas(sql, CUENTAS_DE_CARTERA["SGX"]))
    sdc = _filas(con, consultas.sql_cuentas(sql, CUENTAS_DE_CARTERA["SDC"]))
    assert len(sgx) == 3 and len(sdc) == 3  # SGX: 100, 101, 104; SDC: 102, 103, 104
    assert set(sgx) & set(sdc) == {fila for fila in sgx if "13051005" in fila}


# --- Ventas: la consulta del gestor, copiada tal cual (contrato §10) ---------------------

VENTAS = QUERIES / "ventas" / "ventas.sql"
# Id del blob de etl/queries/ventas.sql en el gestor de cartera, main 9e2f877:
#   git -C GESTOR_CARTERA rev-parse 9e2f877:etl/queries/ventas.sql
BLOB_VENTAS_GESTOR = "c768a24e9a66cda617be8be6381ce26478e3bcd0"


# Lo único propio que lleva la consulta sobre la copia del gestor: la ganancia bruta.
NOTA_GANANCIA = (
    "--\n"
    '-- "Ganancia bruta" (GrssProfit de INV1/RIN1, con signo) es la unica columna\n'
    "-- propia que se agrega a la copia de la consulta del gestor de cartera. Cuadra\n"
    "-- con la «Ganancia bruta» del Analisis de ventas de SAP al peso; el costo de\n"
    "-- inventario (StockPrice) se desvia cerca de 0,5 %.\n"
)
COLUMNA_GANANCIA = (
    '    ROUND(X."GrssProfit", 2) * X."Signo"                       AS "Ganancia bruta",\n'
)
SUBCONSULTA_GANANCIA = 'T1."VatSum", T1."GrssProfit",\n'
# Los kilos (orden 016): después de "Comentarios", con su coma antes y su nota. La expresión
# es «Tot KG» de «AnálisisVentas-1» (Derivados); en Segurex va un NULL.
COLUMNA_KILOS = (
    '    CAST(X."Quantity" * T4."NumInSale" * X."Signo" AS DECIMAL(19, 6)) AS "Kilos", -- @kilos'
)
ADICION_KILOS = (
    ",\n"
    "    -- Kilos: «Tot KG» de la consulta guardada «AnálisisVentas-1» de Derivados\n"
    '    -- (Quantity * OITM.NumInSale), con el signo de "Cantidad". Sin articulo o sin\n'
    "    -- NumInSale sale NULL. Solo Derivados: en Segurex el robot cambia la expresion\n"
    "    -- marcada por un NULL, porque alli no esta confirmado que NumInSale sean kilos.\n"
    + COLUMNA_KILOS
)
# El código de envío (contrato §10): la última columna, con su nota, y ShipToCode en las dos
# subconsultas.
COLUMNA_ENVIO = '    X."ShipToCode"                                             AS "Código envío"'
ADICION_ENVIO = (
    "\n"
    "    -- Codigo de la direccion de envio del documento (ShipToCode de OINV/ORIN); en\n"
    "    -- Derivados es el CEDI. Lo tienen las dos empresas.\n"
    + COLUMNA_ENVIO
)
SUBCONSULTA_ENVIO = 'T0."Comments", T0."ShipToCode",\n'
# Familia GSP, entrega y unidad de medida (orden 20261209-bases-sap-044): las tres últimas
# columnas, después del código de envío, y unitMsr en las dos subconsultas.
COLUMNA_FAMILIA_GSP = '    CAST(T4."U_GSP_FAMILIA" AS NVARCHAR(255)) AS "Familia GSP", -- @familia_gsp\n'
COLUMNA_ENTREGA = (
    '    CASE WHEN X."ObjType" = 13 AND X."BaseType" = 15 THEN X."BaseRef" END AS "Entrega",\n'
)
COLUMNA_UNIDAD = '    X."UnidadMedida"                                           AS "Unidad medida"'
ADICION_044 = (
    ",\n"
    "    -- Familia GSP (orden 20261209-bases-sap-044): OITM.U_GSP_FAMILIA del articulo de\n"
    "    -- la linea, la «Familia» del informe gerencial de ventas. No es \"Familia\" (el\n"
    "    -- grupo del articulo). Solo Segurex: en Derivados el campo no existe y el robot\n"
    "    -- cambia la expresion marcada al final de la linea por un NULL (consultas.py).\n"
    + COLUMNA_FAMILIA_GSP
    + "    -- Entrega: el numero de la entrega de la que sale la linea de factura (BaseRef\n"
    "    -- con BaseType 15). NULL si la linea no sale de una entrega y en las notas credito.\n"
    + COLUMNA_ENTREGA
    + "    -- Unidad de venta de la linea tal como la muestra SAP (unitMsr de INV1/RIN1).\n"
    + COLUMNA_UNIDAD
)
SUBCONSULTA_UNIDAD = 'T1."BaseRef", T1."unitMsr" AS "UnidadMedida",\n'
# La ciudad de envío (orden 20261204-bases-sap-037): el nombre del municipio de envío del
# documento y, si falta, CityS. Reemplaza el NULL del gestor, con la dirección del documento
# (INV12/RIN12) unida en cada subconsulta y @HBT_MUNICIPIO afuera.
CIUDAD_GESTOR = (
    "    -- VALIDAR CON DATOS REALES: la ciudad de envio no esta separada en el\n"
    "    -- encabezado (Address2 es la direccion completa). Candidata: INV12/RIN12\n"
    '    -- columna "CityS". Va en NULL hasta confirmarla.\n'
    '    CAST(NULL AS NVARCHAR(100))                                AS "Ciudad envío",\n'
)
COLUMNA_CIUDAD = (
    '    CAST(COALESCE(T8."Name", NULLIF(TRIM(X."CiudadEnvio"), \'\')) AS NVARCHAR(100)) AS "Ciudad envío",\n'
)
CIUDAD = (
    "    -- Ciudad de envio (orden 20261204-bases-sap-037): el nombre del municipio de\n"
    '    -- envio del documento (INV12/RIN12."U_HBT_MunMedS" en @HBT_MUNICIPIO), el que\n'
    "    -- muestra el reporte VENTAS_DETALLADAS de gerencia, y si falta, la ciudad de\n"
    '    -- envio estandar de SAP ("CityS", texto libre). Las dos empresas.\n'
    + COLUMNA_CIUDAD
)
SUBCONSULTA_CIUDAD = '        T12."CityS" AS "CiudadEnvio", T12."U_HBT_MunMedS" AS "MunicipioEnvio",\n'
UNION_DIRECCION = {
    "INV1": '    LEFT JOIN "INV12" T12 ON T12."DocEntry" = T0."DocEntry"\n',
    "RIN1": '    LEFT JOIN "RIN12" T12 ON T12."DocEntry" = T0."DocEntry"\n',
}
UNION_MUNICIPIO = 'LEFT JOIN "@HBT_MUNICIPIO" T8 ON T8."Code" = X."MunicipioEnvio"\n'


def test_ventas_es_la_consulta_del_gestor_mas_sus_columnas_propias():
    texto = _texto(VENTAS)
    # Cada adición aparece donde debe y una sola vez (la columna, la nota y las dos subconsultas;
    # los kilos y el código de envío, en ese orden, después de "Comentarios" y antes del FROM).
    assert texto.count(NOTA_GANANCIA) == 1
    assert texto.count(COLUMNA_GANANCIA) == 1
    assert texto.count(SUBCONSULTA_GANANCIA) == 2
    assert texto.count(SUBCONSULTA_ENVIO) == 2
    assert texto.count('AS "Comentarios"' + ADICION_KILOS + ADICION_ENVIO + ADICION_044 + "\nFROM (\n") == 1
    assert texto.count(SUBCONSULTA_UNIDAD) == 2
    assert texto.count(CIUDAD) == 1
    assert texto.count(SUBCONSULTA_CIUDAD) == 2
    for union in UNION_DIRECCION.values():
        assert texto.count(union) == 1
    assert texto.count(UNION_MUNICIPIO) == 1
    # Quitadas esas adiciones, queda exactamente la consulta del gestor.
    gestor = (
        texto.replace(CIUDAD, CIUDAD_GESTOR)
        .replace(SUBCONSULTA_CIUDAD, "")
        .replace(UNION_DIRECCION["INV1"], "")
        .replace(UNION_DIRECCION["RIN1"], "")
        .replace(UNION_MUNICIPIO, "")
        .replace(NOTA_GANANCIA, "")
        .replace(ADICION_KILOS + ADICION_ENVIO + ADICION_044, "")
        .replace(SUBCONSULTA_UNIDAD, 'T1."BaseRef",\n')
        .replace(SUBCONSULTA_ENVIO, 'T0."Comments",\n')
        .replace(COLUMNA_GANANCIA, "")
        .replace(SUBCONSULTA_GANANCIA, 'T1."VatSum",\n')
        .encode("utf-8")
    )
    blob = hashlib.sha1(b"blob %d\0" % len(gestor) + gestor).hexdigest()
    assert blob == BLOB_VENTAS_GESTOR
    assert sorted(p.name for p in (QUERIES / "ventas").iterdir()) == ["ventas.sql"]


def test_ventas_ganancia_bruta_va_despues_del_iva_y_con_signo():
    codigo = _sin_comentarios(_texto(VENTAS))
    alias = _alias(codigo)
    assert alias.index("Ganancia bruta") == alias.index("IVA") + 1
    # Las notas crédito restan: el signo (-1 en RIN1) multiplica la ganancia, como el IVA.
    assert 'ROUND(X."GrssProfit", 2) * X."Signo"' in codigo
    assert 'ROUND(X."VatSum", 2) * X."Signo"' in codigo
    assert codigo.count('13 AS "ObjType", 1 AS "Signo"') == 1
    assert codigo.count('14 AS "ObjType", -1 AS "Signo"') == 1


def test_ventas_trae_las_etiquetas_del_esquema_y_un_solo_marcador():
    sql = _texto(VENTAS)
    alias = _alias(sql)
    for columna in PARTES["ventas"].columnas:
        assert columna.hana in alias, columna.hana
    assert sql.count("-- @id_pedido_app") == 1
    assert 'CAST(T0."U_SGX_IdPedidoApp" AS NVARCHAR(254)) AS "IdPedidoApp" -- @id_pedido_app' in sql


def test_ventas_kilos_va_antes_del_envio_con_el_signo_de_la_cantidad():
    sql = _texto(VENTAS)
    assert _alias(sql[:sql.index("\nFROM (\n")])[-5:-3] == ["Kilos", "Código envío"]  # SELECT de afuera
    assert sql.count("@kilos") == 1
    assert sql.count(COLUMNA_KILOS + "\n") == 1
    # OITM ya está unida una vez como T4 (LEFT JOIN, después del UNION: no se pierde ninguna
    # línea) y el signo es el de "Cantidad". Sin IFNULL: sin artículo o sin NumInSale, NULL.
    codigo = _sin_comentarios(sql)
    assert codigo.count('LEFT JOIN "OITM" T4 ON T4."ItemCode"   = X."ItemCode"') == 1
    assert codigo.count('"OITM"') == 1
    assert 'IFNULL(X."Quantity", 0) * X."Signo"' in codigo
    assert codigo.count('T4."NumInSale"') == 1
    # Sin filtro de series: la consulta no mira la serie del documento.
    assert '"Series"' not in codigo


def test_ventas_codigo_envio_es_el_ship_to_code_del_documento_en_las_dos_empresas():
    sql = _texto(VENTAS)
    codigo = _sin_comentarios(sql)
    # Una columna del encabezado (T0), tal cual, en facturas y notas crédito; sin marcador:
    # no cambia por empresa.
    assert codigo.count('T0."ShipToCode"') == 2
    assert codigo.count('X."ShipToCode"') == 1
    assert sql.count(COLUMNA_ENVIO + ",\n") == 1


def test_ventas_ciudad_envio_une_la_direccion_de_cada_documento_y_el_municipio():
    codigo = _sin_comentarios(_texto(VENTAS))
    # Cada subconsulta une la dirección de su propio documento (una fila por DocEntry), con
    # LEFT JOIN para no perder líneas; el municipio se une una sola vez, afuera del UNION.
    assert codigo.count('INNER JOIN "INV1" T1 ON T1."DocEntry" = T0."DocEntry"\n' + UNION_DIRECCION["INV1"]) == 1
    assert codigo.count('INNER JOIN "RIN1" T1 ON T1."DocEntry" = T0."DocEntry"\n' + UNION_DIRECCION["RIN1"]) == 1
    assert codigo.count('"@HBT_MUNICIPIO"') == 1
    # Sin marcador: la misma expresión en las dos empresas (las dos tienen el campo y la tabla).
    assert "--" not in COLUMNA_CIUDAD


def test_ventas_filtra_la_ventana_con_la_expresion_que_usa_el_robot():
    codigo = _sin_comentarios(_texto(VENTAS))
    expresion = consultas.SQL_VENTANA.removeprefix("SELECT ").removesuffix(" FROM DUMMY")
    assert codigo.count(f'T0."DocDate" >= {expresion}') == 2  # facturas y notas crédito


@pytest.mark.parametrize("archivo", [
    "ventas/ventas.sql",
    "maestros/articulos.sql",
    "maestros/precios.sql",
    "maestros/municipios.sql",
    "maestros/direcciones.sql",
    "maestros/contactos.sql",
    "maestros/clientes.sql",
    "maestros/proveedores.sql",
    "cartera/cartera.sql",
    "cuentas_por_pagar/cuentas_por_pagar.sql",
    "cuentas_por_pagar/saldos_favor.sql",
    "pedidos/pedidos.sql",
    "diagnostico/listas_precios.sql",
    "diagnostico/produccion_fechas.sql",
])
def test_lo_no_confirmado_esta_marcado(archivo: str):
    assert VALIDAR in _texto(QUERIES / archivo)


def test_catalogo_y_diagnostico_existen():
    for archivo in ("catalogo/tablas.sql", "catalogo/campos_usuario.sql",
                    "catalogo/tablas_usuario.sql", "catalogo/columnas.sql",
                    "diagnostico/listas_precios.sql", "diagnostico/produccion_fechas.sql"):
        assert (QUERIES / archivo).is_file(), archivo


# --- Pedidos: líneas abiertas de pedidos de clientes (contrato §11) --------------------

PEDIDOS = QUERIES / "pedidos" / "pedidos.sql"
TABLAS_PROHIBIDAS_EN_PEDIDOS = ("CRD1", "OITW", "ITM1", "OPLN", "RDR12")


def test_pedidos_es_una_sola_consulta_con_los_alias_del_contrato(monkeypatch):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    assert sorted(p.name for p in (QUERIES / "pedidos").iterdir()) == ["pedidos.sql"]
    for esquema in ESQUEMAS:
        assert consultas.ruta_consulta(PARTES["pedidos"].consulta, esquema) == PEDIDOS
    # El orden del SELECT es el del contrato §11.2 (el CSV y el lote salen en ese orden).
    assert _alias(_texto(PEDIDOS)) == PARTES["pedidos"].nombres


def test_pedidos_filtra_las_lineas_abiertas_y_solo_une_las_tablas_permitidas():
    codigo = _sin_comentarios(_texto(PEDIDOS))
    for condicion in ('T0."DocStatus" = \'O\'', 'T0."CANCELED" = \'N\'',
                      'T1."LineStatus" = \'O\'', 'T1."OpenCreQty" > 0'):
        assert condicion in codigo, condicion
    assert re.search(
        r'FROM\s+"ORDR"\s+T0\s+INNER\s+JOIN\s+"RDR1"\s+T1\s+ON\s+T1\."DocEntry"\s*=\s*T0\."DocEntry"', codigo
    )
    unidas = re.findall(r'\bLEFT\s+JOIN\s+"(\w+)"', codigo)
    assert sorted(unidas) == ["OCRD", "OCRG", "OITB", "OITM", "OMRC", "OSLP"]
    assert len(re.findall(r"\bJOIN\b", codigo)) == 7  # RDR1 y las seis de arriba
    for tabla in TABLAS_PROHIBIDAS_EN_PEDIDOS:
        assert not re.search(rf"\b{tabla}\b", codigo), tabla
    # OpenInvQty va en unidades de inventario: nunca sirve para valorar (§11.1).
    assert "OpenInvQty" not in codigo


def test_pedidos_marca_una_vez_el_id_de_la_app_y_la_familia():
    sql = _texto(PEDIDOS)
    assert sql.count("@id_pedido_app") == 1 and sql.count("@familia") == 1
    assert re.search(r'CAST\(T0\."U_SGX_IdPedidoApp" AS NVARCHAR\(254\)\)\s+AS "id_pedido_app",'
                     r'[ \t]*--[ \t]*@id_pedido_app\n', sql)
    assert re.search(r'CAST\(T4\."U_GSP_FAMILIA" AS NVARCHAR\(100\)\)\s+AS "familia",'
                     r'[ \t]*--[ \t]*@familia\n', sql)


def test_pedidos_deja_marcado_lo_que_se_valida_con_sap():
    # Contrato §11.5: cada punto lleva su VALIDAR CON DATOS REALES en un comentario.
    sql = _texto(PEDIDOS)
    assert sql.count(VALIDAR) >= 4
    comentarios = " ".join(re.findall(r"--([^\n]*)", sql))
    for dato in ("U_SGX_IdPedidoApp", "U_GSP_FAMILIA", "GrssProfit", "unitMsr"):
        assert dato in comentarios, dato


def _sqlite_con_pedidos(hoy: date) -> sqlite3.Connection:
    """ORDR/RDR1 y sus tablas de nombres en SQLite, con DAYS_BETWEEN de HANA como función.

    `hoy` debe ser el CURRENT_DATE de SQLite (fecha UTC): los días se arman contra él.
    """
    def dia(dias_atras: int) -> str:
        return (hoy - timedelta(days=dias_atras)).isoformat()

    con = sqlite3.connect(":memory:")
    con.create_function(
        "DAYS_BETWEEN", 2, lambda a, b: (date.fromisoformat(b) - date.fromisoformat(a)).days
    )
    con.executescript("""
        CREATE TABLE "ORDR" ("DocEntry" INT, "DocNum" INT, "DocDate" TEXT, "DocDueDate" TEXT,
            "DocStatus" TEXT, "CANCELED" TEXT, "SlpCode" INT, "CardCode" TEXT, "CardName" TEXT,
            "U_SGX_IdPedidoApp" TEXT, "NumAtCard" TEXT, "Address2" TEXT, "Comments" TEXT,
            "DiscPrcnt" REAL, "DocCur" TEXT, "DocRate" REAL);
        CREATE TABLE "RDR1" ("DocEntry" INT, "LineNum" INT, "LineStatus" TEXT, "ShipDate" TEXT,
            "ItemCode" TEXT, "Dscription" TEXT, "WhsCode" TEXT, "unitMsr" TEXT, "Quantity" REAL,
            "OpenCreQty" REAL, "OpenQty" REAL, "OpenInvQty" REAL, "PriceBefDi" REAL, "Price" REAL,
            "LineTotal" REAL, "GrssProfit" REAL, "TaxOnly" TEXT);
        CREATE TABLE "OCRD" ("CardCode" TEXT, "LicTradNum" TEXT, "City" TEXT, "GroupCode" INT);
        CREATE TABLE "OCRG" ("GroupCode" INT, "GroupName" TEXT);
        CREATE TABLE "OSLP" ("SlpCode" INT, "SlpName" TEXT);
        CREATE TABLE "OITM" ("ItemCode" TEXT, "ItmsGrpCod" INT, "FirmCode" INT, "U_GSP_FAMILIA" TEXT);
        CREATE TABLE "OITB" ("ItmsGrpCod" INT, "ItmsGrpNam" TEXT);
        CREATE TABLE "OMRC" ("FirmCode" INT, "FirmName" TEXT);
        INSERT INTO "OCRG" VALUES (1, 'Distribuidores');
        INSERT INTO "OSLP" VALUES (7, 'Ana');
        INSERT INTO "OCRD" VALUES ('C1', '900', 'Bogotá', 1);
        INSERT INTO "OITM" VALUES ('A1', 10, 3, 'GUANTES');
        INSERT INTO "OITB" VALUES (10, 'Proteccion manos');
        INSERT INTO "OMRC" VALUES (3, 'Marca uno');
    """)
    # (DocEntry, días desde el pedido, días desde el compromiso, estado, anulado, descuento %)
    pedidos = [
        (1, 30, -5, "O", "N", 10.0),   # Hasta 30 dias, aún no vence
        (2, 31, 1, "O", "N", None),    # De 31 a 60 dias, descuento NULL
        (3, 61, 20, "O", "N", 0.0),    # De 61 a 90 dias
        (4, 91, 60, "O", "N", 0.0),    # Mas de 90 dias, sin vendedor
        (5, 5, 0, "C", "N", 0.0),      # cerrado: no sale
        (6, 5, 0, "O", "Y", 0.0),      # anulado: no sale
    ]
    for entry, dias, atraso, estado, anulado, descuento in pedidos:
        con.execute(
            'INSERT INTO "ORDR" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (entry, 3800 + entry, dia(dias), dia(atraso), estado, anulado, None if entry == 4 else 7,
             "C1", "Cliente uno", f"APP-{entry}", f"OC{entry}", "Calle 1", None, descuento, "COP", 1.0),
        )
    # (DocEntry, LineNum, estado, cantidad, abierta, total de la línea, ganancia, solo impuesto)
    lineas = [
        (1, 0, "O", 400, 100, 1000.0, 300.0, "N"),   # una cuarta parte abierta, 10 % de descuento
        (1, 1, "C", 10, 0, 50.0, 5.0, "N"),          # línea cerrada: no sale
        (1, 2, "O", 10, 0, 50.0, 5.0, "N"),          # abierta sin cantidad pendiente: no sale
        (2, 0, "O", 3, 3, 90.0, 30.0, "N"),
        (3, 0, "O", 2, 1, 80.0, 20.0, "Y"),          # solo impuesto: total y ganancia en 0
        (4, 0, "O", 0, 1, 80.0, 20.0, "N"),          # cantidad 0: total y ganancia en 0
        (5, 0, "O", 1, 1, 10.0, 1.0, "N"),
        (6, 0, "O", 1, 1, 10.0, 1.0, "N"),
    ]
    for entry, numero, estado, cantidad, abierta, total, ganancia, solo_impuesto in lineas:
        con.execute(
            'INSERT INTO "RDR1" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (entry, numero, estado, dia(0), "A1", "Guante", "PT", "Caja", cantidad, abierta,
             abierta, abierta * 25, 12.5, 10.0, total, ganancia, solo_impuesto),
        )
    return con


def _pedidos_en_sqlite(sql: str) -> list[dict]:
    con = sqlite3.connect(":memory:")
    hoy = date.fromisoformat(con.execute("SELECT CURRENT_DATE").fetchone()[0])
    con = _sqlite_con_pedidos(hoy)
    cursor = con.execute(sql)
    nombres = [d[0] for d in cursor.description]
    return [dict(zip(nombres, fila)) for fila in cursor.fetchall()]


def test_pedidos_trae_solo_las_lineas_abiertas_con_cantidad_pendiente():
    sql = _texto(PEDIDOS).rstrip()
    filas = _pedidos_en_sqlite(sql)
    assert [(f["doc_entry"], f["linea"]) for f in filas] == [(1, 0), (2, 0), (3, 0), (4, 0)]
    # conteo_sap: el COUNT(*) de la misma consulta (contrato §11.3).
    [conteo] = _pedidos_en_sqlite(consultas.sql_contar(sql))
    assert list(conteo.values()) == [len(filas)]


def test_pedidos_calcula_dias_rango_atraso_y_valores_pendientes():
    filas = {f["doc_entry"]: f for f in _pedidos_en_sqlite(_texto(PEDIDOS))}
    assert [(filas[n]["dias"], filas[n]["rango"], filas[n]["dias_atraso"]) for n in (1, 2, 3, 4)] == [
        (30, "Hasta 30 dias", -5), (31, "De 31 a 60 dias", 1),
        (61, "De 61 a 90 dias", 20), (91, "Mas de 90 dias", 60),
    ]
    uno = filas[1]
    # 1.000 * 100 / 400 * (1 - 10 / 100) = 225; ganancia 300 * 100 / 400 = 75.
    assert (uno["total_pendiente"], uno["ganancia_bruta_pendiente"]) == (225.0, 75.0)
    assert (uno["cantidad_pedida"], uno["cantidad_pendiente"]) == (400, 100)
    assert (uno["slp_code"], uno["vendedor"], uno["canal"]) == (7, "Ana", "Distribuidores")
    assert (uno["linea_articulo"], uno["familia"], uno["marca"]) == ("Proteccion manos", "GUANTES", "Marca uno")
    assert (uno["id_pedido_app"], uno["numero_pedido"], uno["descuento_documento"]) == ("APP-1", 3801, 10.0)
    assert filas[2]["total_pendiente"] == 90.0  # descuento NULL = sin descuento
    for n in (3, 4):  # solo impuesto y cantidad 0
        assert (filas[n]["total_pendiente"], filas[n]["ganancia_bruta_pendiente"]) == (0, 0)
    assert (filas[4]["slp_code"], filas[4]["vendedor"]) == (-1, None)


def test_pedidos_de_derivados_corre_sin_los_campos_de_segurex():
    filas = _pedidos_en_sqlite(consultas.sql_pedidos(_texto(PEDIDOS), "SDC"))
    assert len(filas) == 4
    assert {(f["id_pedido_app"], f["familia"]) for f in filas} == {(None, None)}


# --- Archivo (plan §5) --------------------------------------------------------------

ARCHIVO = sorted((QUERIES / "archivo").rglob("*.sql"))
TABLAS_ARCHIVO = [r for r in ARCHIVO if r.parent != QUERIES / "archivo"]
CABECERA_ARCHIVO = (
    "VALIDAR CON DATOS REALES: columnas tomadas de la documentación de SAP B1; "
    r"confirmarlas con _CATALOGO\<empresa>\columnas antes de la primera extracción"
)
# Consultas ya confirmadas con el catálogo de Segurex (17/11/2026): llevan esa nota en
# vez de la cabecera de «VALIDAR CON DATOS REALES». Columnas exactas, en minúscula
# o mayúscula tal como las guarda HANA.
CONFIRMADAS_CON_CATALOGO = "Columnas confirmadas con _CATALOGO\\"
COLUMNAS_CONFIRMADAS = {
    "OSUL": ["ID", "RealName", "LogReason", "LogDetail", "Mac", "Machine",
             "StartDate", "StartTime", "EndDate", "EndTime"],
    "AUSR": ["logInstanc", "USERID", "USER_CODE", "U_NAME", "E_Mail", "SUPERUSER",
             "Locked", "updateDate"],
    # From the 2026-11-29 catalog, the same in SGX and SDC: the names taken from the
    # SAP B1 docs (GroupId, Father, AbsId in UPT1, IndCode) failed with error 260.
    "UGR1": ["GroupLink", "PermId", "Permission"],
    "OUPT": ["AbsId", "Name", "Options", "FathId", "VisOrder", "Levels", "IsItem", "Action",
             "UserSign"],
    "UPT1": ["PermId", "FormId", "VisOrder"],
    "OIND": ["Code", "Name", "UserSign"],
}
OHEM_PERMITIDAS = {"empID", "firstName", "middleName", "lastName", "jobTitle", "position", "dept", "email"}
RE_CLAVE = re.compile(r"PASS|PWD|CLAVE", re.IGNORECASE)


def _columnas(sql: str) -> list[str]:
    """Columnas T0."X" / T1."X" del SELECT (sin comentarios)."""
    seleccion = re.search(r"\bSELECT\b(.*?)\bFROM\b", _sin_comentarios(sql), re.DOTALL | re.IGNORECASE)
    assert seleccion
    return re.findall(r'\bT\d\."([^"]+)"', seleccion.group(1))


def test_hay_consultas_de_archivo():
    assert len(TABLAS_ARCHIVO) == 55
    assert {r.name for r in ARCHIVO if r.parent == QUERIES / "archivo"} == {
        "hbt_tablas.sql", "hbt_columnas.sql",
    }


@pytest.mark.parametrize("ruta", TABLAS_ARCHIVO, ids=_id)
def test_cada_archivo_lee_su_tabla_con_columnas_listadas(ruta: Path):
    sql = _texto(ruta)
    if ruta.stem in COLUMNAS_CONFIRMADAS:
        assert CONFIRMADAS_CON_CATALOGO in sql
    else:
        assert CABECERA_ARCHIVO in sql
    codigo = _sin_comentarios(sql)
    assert re.search(rf'FROM "{re.escape(ruta.stem)}" T0\b', codigo)
    columnas = _columnas(sql)
    assert columnas and len(columnas) == len(set(columnas)), "columnas repetidas"
    assert "ORDER BY" in codigo


@pytest.mark.parametrize("tabla", ["OUSR", "AUSR"])
def test_usuarios_sin_columnas_de_claves(tabla: str):
    [ruta] = [r for r in TABLAS_ARCHIVO if r.stem == tabla]
    for columna in _columnas(_texto(ruta)):
        assert not RE_CLAVE.search(columna), columna


@pytest.mark.parametrize("tabla", list(COLUMNAS_CONFIRMADAS))
def test_las_tablas_confirmadas_traen_solo_las_columnas_del_catalogo(tabla: str):
    [ruta] = [r for r in TABLAS_ARCHIVO if r.stem == tabla]
    # Lista cerrada: una columna nueva (contraseñas, llaves, hashes como ChkHash) falla aquí.
    assert _columnas(_texto(ruta)) == COLUMNAS_CONFIRMADAS[tabla]


def test_la_columna_de_fecha_de_cada_registro_esta_en_su_consulta():
    import archivo

    for tabla in archivo.TABLAS:
        if tabla.modo == "registro":
            columnas = _columnas(_texto(QUERIES / tabla.consulta))
            assert tabla.columna_fecha in columnas, tabla.tabla


def test_ohem_solo_nombre_cargo_area_y_correo():
    sql = _texto(QUERIES / "archivo" / "ORGANIZACION" / "OHEM.sql")
    assert set(_columnas(sql)) == OHEM_PERMITIDAS


# --- Columnas sensibles de empleados y usuarios (plan §5) ----------------------------
#
# Lista negra sobre CUALQUIER consulta, no solo la del archivo: si una consulta lee
# OHEM (empleados) no puede traer cédula, pasaporte, salario, banco, teléfono o
# dirección de la casa ni fecha de nacimiento; si lee OUSR o AUSR, ninguna columna
# con PASSWORD en el nombre.
OHEM_PROHIBIDAS = (
    "govID", "passportNo", "salary", "salaryUnit", "bankCode", "bankBranch",
    "bankAcount", "homeTel", "homeStreet", "birthDate",
    # Las versiones cifradas de esos datos (catálogo del 2026-12-04) y su vector de cifrado.
    "EnGovID", "EnPassport", "EnInsurNum", "EnBnkAcct", "EnRligion", "EnRligionP", "EncryptIV",
)
# Bancos propios (orden 20261204-bases-sap-037, pedido 20261204-tesoreria-008): el número de
# cuenta bancaria de la empresa (DSC1."Account", y el de la cuenta por defecto del banco en
# ODSC), en claro o cifrado, su IBAN y el vector de cifrado. "GLAccount" (la cuenta de mayor)
# no es el número de cuenta y sí se permite.
DSC1_PROHIBIDAS = ("Account", "EnAccount", "IBAN", "EncryptIV")
ODSC_PROHIBIDAS = ("DfltAcct", "EnDfltAcct", "IBAN", "EncryptIV")


def _una_de(nombres: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(nombres) + r")\b", re.IGNORECASE)


PROHIBIDAS_POR_TABLA: dict[str, re.Pattern[str]] = {
    "OHEM": _una_de(OHEM_PROHIBIDAS),
    "OUSR": re.compile(r"\w*PASSWORD\w*", re.IGNORECASE),
    "AUSR": re.compile(r"\w*PASSWORD\w*", re.IGNORECASE),
    "DSC1": _una_de(DSC1_PROHIBIDAS),
    "ODSC": _una_de(ODSC_PROHIBIDAS),
}


def _tablas_leidas(sql: str) -> set[str]:
    """Tablas de los FROM y JOIN (sin comentarios), en mayúsculas; con el esquema
    delante ("SEGUREX"."OHEM") cuenta la tabla."""
    return {
        t.upper()
        for t in re.findall(
            r'\b(?:FROM|JOIN)\s+(?:"?[\w@]+"?\.)?"?([\w@]+)"?', _sin_comentarios(sql), re.IGNORECASE
        )
    }


def columnas_sensibles(sql: str) -> list[str]:
    """Columnas prohibidas que trae la consulta según las tablas que lee."""
    codigo = _sin_comentarios(sql)
    encontradas: list[str] = []
    for tabla in sorted(_tablas_leidas(sql) & PROHIBIDAS_POR_TABLA.keys()):
        encontradas += PROHIBIDAS_POR_TABLA[tabla].findall(codigo)
    return encontradas


# Dos excepciones, cada una con sus columnas:
# - el diagnóstico de cuentas de empleados (orden 20261204-bases-sap-031) mide dentro de HANA
#   si el banco y la cuenta (en claro o cifrada) de OHEM están llenos; solo conteos salen.
#   Cédula, salario y lo demás siguen prohibidos ahí también (y test_diagnostico.py revisa que
#   no nombre govID ni EnGovID);
# - el archivo de cuentas bancarias propias (carpeta BANCOS, plan §5), que ya guardaba el número
#   de cuenta de la empresa en BASES_SAP_CSV_DIR antes de la regla de DSC1; nunca va a la API.
CUENTA_DE_EMPLEADOS = frozenset({"bankCode", "bankAcount", "EnBnkAcct"})
CUENTA_PROPIA_DEL_ARCHIVO = frozenset({"Account"})
PERMITIDAS_POR_CONSULTA: dict[str, frozenset[str]] = {
    "diagnostico/cuentas_empleados.sql": CUENTA_DE_EMPLEADOS,
    "archivo/BANCOS/DSC1.sql": CUENTA_PROPIA_DEL_ARCHIVO,
}


@pytest.mark.parametrize("ruta", ARCHIVOS, ids=_id)
def test_ninguna_consulta_trae_columnas_sensibles_de_empleados_usuarios_o_bancos(ruta: Path):
    permitidas = PERMITIDAS_POR_CONSULTA.get(_id(ruta), frozenset())
    assert [c for c in columnas_sensibles(_texto(ruta)) if c not in permitidas] == []


@pytest.mark.parametrize("consulta, permitidas", [
    ("diagnostico/cuentas_empleados.sql", CUENTA_DE_EMPLEADOS),
    ("archivo/BANCOS/DSC1.sql", CUENTA_PROPIA_DEL_ARCHIVO),
])
def test_cada_excepcion_solo_permite_sus_columnas(consulta: str, permitidas: frozenset[str]):
    assert PERMITIDAS_POR_CONSULTA[consulta] == permitidas
    # Sin la excepción, el guardián sí las ve en esa consulta.
    assert set(columnas_sensibles(_texto(QUERIES / consulta))) == permitidas


def test_solo_hay_dos_excepciones():
    assert list(PERMITIDAS_POR_CONSULTA) == ["diagnostico/cuentas_empleados.sql", "archivo/BANCOS/DSC1.sql"]


def test_el_numero_de_cuenta_propia_esta_prohibido_fuera_del_archivo():
    # DSC1."Account" (y su versión cifrada, el IBAN y los de ODSC) no pasan en ninguna otra
    # consulta (lo revisa el guardián de arriba sobre cada archivo); la cuenta de mayor
    # ("GLAccount") sí.
    assert columnas_sensibles('SELECT T0."BankCode", T0."Account"\nFROM "DSC1" T0') == ["Account"]
    assert columnas_sensibles('SELECT T0."GLAccount"\nFROM "DSC1" T0') == []
    for columna in DSC1_PROHIBIDAS:
        assert columnas_sensibles(f'SELECT T0."{columna}"\nFROM "DSC1" T0') == [columna]
    for columna in ODSC_PROHIBIDAS:
        assert columnas_sensibles(f'SELECT T0."{columna}"\nFROM "ODSC" T0') == [columna]


def test_la_cuenta_cifrada_de_empleados_sigue_prohibida_en_las_demas_consultas():
    # La misma lectura que hace cuentas_empleados.sql, en cualquier otro archivo, no pasa.
    sql = 'SELECT CASE WHEN LENGTH(T0."EnBnkAcct") > 0 THEN 1 ELSE 0 END AS "n"\nFROM "OHEM" T0'
    assert columnas_sensibles(sql) == ["EnBnkAcct"]
    for ruta in ARCHIVOS:
        if _id(ruta) not in PERMITIDAS_POR_CONSULTA:
            assert "EnBnkAcct" not in columnas_sensibles(_texto(ruta)), _id(ruta)
    for cifrada in ("EnGovID", "EnPassport", "EnInsurNum", "EnRligion", "EnRligionP", "EncryptIV"):
        assert columnas_sensibles(f'SELECT T0."{cifrada}"\nFROM "OHEM" T0') == [cifrada]


@pytest.mark.parametrize("sql, esperadas", [
    ('SELECT T0."empID", T0."govID", T0."salary"\nFROM "OHEM" T0', ["govID", "salary"]),
    ('SELECT T0."empID", T1."bankAcount"\nFROM "OUSR" T0\nJOIN "OHEM" T1 ON 1 = 1', ["bankAcount"]),
    ('SELECT T0."USERID", T0."PASSWORD4"\nFROM "OUSR" T0', ["PASSWORD4"]),
    ('SELECT T0."USERID", T0."U_Password"\nFROM "AUSR" T0', ["U_Password"]),
    # Sin falsos positivos: otra tabla, otra columna parecida o solo en un comentario.
    ('SELECT T0."salary"\nFROM "OCRD" T0', []),
    ('SELECT T0."salaryHistory", T0."birthDateText"\nFROM "OHEM" T0', []),
    ('-- nunca T0."govID" ni PASSWORD\nSELECT T0."empID"\nFROM "OHEM" T0', []),
    # Con el esquema delante también cuenta la tabla, no el esquema.
    ('SELECT T0."govID"\nFROM "SEGUREX"."OHEM" T0', ["govID"]),
])
def test_columnas_sensibles_detecta_solo_las_prohibidas(sql: str, esperadas: list[str]):
    assert columnas_sensibles(sql) == esperadas


def test_hbt_descubre_tablas_y_columnas_sin_parametros():
    for nombre in ("hbt_tablas.sql", "hbt_columnas.sql"):
        codigo = _sin_comentarios(_texto(QUERIES / "archivo" / nombre))
        assert "CURRENT_SCHEMA" in codigo
        assert "LIKE '@HBT%'" in codigo
    assert '"POSITION"' in _texto(QUERIES / "archivo" / "hbt_columnas.sql")


# --- Cuentas por pagar: la consulta de CxPWeb con dos cambios (contrato §14.1) -----------------
#
# Cada archivo es la consulta de CxPWeb (etl/queries/cxp.sql y saldos_favor.sql) con una
# cabecera, sin el filtro de cuentas ni el del asiento excluido (los pone el robot afuera,
# consultas.sql_cxp) y con trans_id al final. Quitando esos cambios queda el archivo de CxPWeb
# byte por byte: se compara su blob de git (git hash-object, 2026-11-30).

CXP = QUERIES / "cuentas_por_pagar"
BLOBS_CXPWEB = {
    "cuentas_por_pagar": "36961225bc288d2d927c0ba1c25f8818c6a1c721",  # etl/queries/cxp.sql
    "saldos_favor": "065c581d2661fdd233a8a7b0b903c771128a4095",       # etl/queries/saldos_favor.sql
}
SEPARADOR_CABECERA = "-- " + "=" * 76 + "\n"
_TRANS_ID_AFUERA = ('    X."Documento original",\n    X."trans_id"\nFROM (', '    X."Documento original"\nFROM (')
_TRANS_ID_ADENTRO = (
    'AS "Documento original",\n        T0."TransId"'
    '                                      AS "trans_id"\n    FROM "JDT1" T0',
    'AS "Documento original"\n    FROM "JDT1" T0',
)
_SOCIOS = "      AND (T1.\"CardCode\" LIKE 'PN%' OR T1.\"CardCode\" LIKE 'PI%')\n"
_SALDO = {"cuentas_por_pagar": '      AND (T0."BalDueDeb" - T0."BalDueCred") < 0\n',
          "saldos_favor": '      AND (T0."BalDueDeb" - T0."BalDueCred") > 0\n'}
CUENTAS_CXP = {"SGX": ("22050505", "22100505"), "SDC": ("22050550", "22100505")}
EXCLUIDOS_CXP = {"SGX": ("143851",), "SDC": ()}
CAMPOS_BANCARIOS = ("OCRB", "IBAN", "DflAccount", "TrsfrAcct", "TrsfrRef", "BankCode", "DflBankCode")


def _cuerpo_cxp(parte: str) -> str:
    """El archivo sin su cabecera: la consulta tal como la corre el robot."""
    cabecera_y_cuerpo = _texto(CXP / f"{parte}.sql").split(SEPARADOR_CABECERA, 2)
    assert len(cabecera_y_cuerpo) == 3, "la cabecera va entre dos líneas de ===="
    return cabecera_y_cuerpo[2]


def _como_cxpweb(parte: str, cuentas=CUENTAS_CXP["SGX"], excluidos=EXCLUIDOS_CXP["SGX"]) -> str:
    """La consulta de CxPWeb: sin trans_id y con los dos filtros dentro del WHERE."""
    sql = _cuerpo_cxp(parte)
    for ahora, antes in (_TRANS_ID_AFUERA, _TRANS_ID_ADENTRO):
        assert sql.count(ahora) == 1
        sql = sql.replace(ahora, antes)
    lista = ", ".join(f"'{c}'" for c in cuentas)
    assert sql.count(_SOCIOS) == 1 and sql.count(_SALDO[parte]) == 1
    sql = sql.replace(_SOCIOS, f'{_SOCIOS}      AND T0."Account" IN ({lista})\n')
    excluir = "".join(f'      AND T0."TransId" <> {t}\n' for t in excluidos)
    return sql.replace(_SALDO[parte], _SALDO[parte] + excluir)


def _blob(texto: str) -> str:
    datos = texto.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(datos) + datos).hexdigest()


@pytest.mark.parametrize("parte", BLOBS_CXPWEB)
def test_cxp_es_la_consulta_de_cxpweb_sin_sus_filtros_y_con_trans_id(parte: str):
    assert _blob(_como_cxpweb(parte)) == BLOBS_CXPWEB[parte]


def test_cxp_son_dos_archivos_iguales_salvo_el_signo_del_saldo(monkeypatch):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    assert sorted(p.name for p in CXP.iterdir()) == ["cuentas_por_pagar.sql", "saldos_favor.sql"]
    for parte in BLOBS_CXPWEB:
        for esquema in ESQUEMAS:
            assert consultas.ruta_consulta(PARTES[parte].consulta, esquema) == CXP / f"{parte}.sql"
    def codigo(sql: str) -> list[str]:  # sin comentarios ni líneas vacías: los comentarios cambian
        return [linea.rstrip() for linea in _sin_comentarios(sql).splitlines() if linea.strip()]

    cxp, sf = (_cuerpo_cxp(p) for p in BLOBS_CXPWEB)
    assert codigo(cxp.replace(_SALDO["cuentas_por_pagar"], _SALDO["saldos_favor"])) == codigo(sf)
    assert codigo(cxp) != codigo(sf)


@pytest.mark.parametrize("parte", BLOBS_CXPWEB)
def test_cxp_trae_las_etiquetas_del_esquema_con_trans_id_al_final(parte: str):
    sql = _texto(CXP / f"{parte}.sql")
    for columna in PARTES[parte].columnas:
        assert f'"{columna.hana}"' in sql, columna.hana
    assert PARTES[parte].columnas[-1].hana == "trans_id"
    assert _alias(sql)[-1] == "trans_id"  # la última columna de la subconsulta
    assert re.search(r'X\."Documento original",\s*X\."trans_id"\s*FROM \(', sql)
    assert "CUENTAS_POR_PAGAR_WEB/etl/queries/" in sql


@pytest.mark.parametrize("parte", BLOBS_CXPWEB)
def test_cxp_no_trae_datos_bancarios_ni_filtra_cuentas_o_asientos_adentro(parte: str):
    sql = _texto(CXP / f"{parte}.sql")
    codigo = _sin_comentarios(sql)
    for campo in CAMPOS_BANCARIOS:
        assert campo.lower() not in sql.lower(), campo
    assert not re.search(r'"Account"\s+(IN|=)', codigo), "el filtro por cuenta lo pone el robot"
    assert not re.search(r'"TransId"\s*(<>|NOT\s+IN|!=)', codigo), "los asientos excluidos los pone el robot"
    assert "143851" not in codigo


def _sqlite_con_cxp() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.create_function(
        "DAYS_BETWEEN", 2, lambda a, b: (date.fromisoformat(b) - date.fromisoformat(a)).days
    )
    con.executescript("""
        CREATE TABLE "JDT1" ("TransId" INT, "Line_ID" INT, "Account" TEXT, "ShortName" TEXT,
            "TransType" INT, "BaseRef" TEXT, "Ref1" TEXT, "Ref2" TEXT, "RefDate" TEXT,
            "DueDate" TEXT, "TaxDate" TEXT, "Debit" REAL, "Credit" REAL,
            "BalDueDeb" REAL, "BalDueCred" REAL);
        CREATE TABLE "OCRD" ("CardCode" TEXT, "CardName" TEXT, "LicTradNum" TEXT, "CardType" TEXT,
            "GroupCode" INT, "SlpCode" INT, "City" TEXT, "CreditLine" REAL, "GroupNum" INT);
        CREATE TABLE "OCRG" ("GroupCode" INT, "GroupName" TEXT);
        CREATE TABLE "OSLP" ("SlpCode" INT, "SlpName" TEXT);
        CREATE TABLE "OCTG" ("GroupNum" INT, "PymntGroup" TEXT);
        CREATE TABLE "OPCH" ("TransId" INT, "NumAtCard" TEXT, "Series" INT, "GroupNum" INT);
        CREATE TABLE "ORPC" ("TransId" INT, "NumAtCard" TEXT, "Series" INT, "GroupNum" INT);
        CREATE TABLE "OVPM" ("TransId" INT, "Series" INT);
        CREATE TABLE "OJDT" ("TransId" INT, "Series" INT);
        CREATE TABLE "NNM1" ("Series" INT, "SeriesName" TEXT);
        INSERT INTO "OCRG" VALUES (1, 'Nacionales');
        INSERT INTO "OSLP" VALUES (7, 'Compras');
        INSERT INTO "OCTG" VALUES (1, 'Neto 30');
        INSERT INTO "NNM1" VALUES (10, 'FactProv'), (11, 'AsieCont');
        INSERT INTO "OCRD" VALUES ('PN1', 'Proveedor uno', '900', 'S', 1, 7, 'Bogotá', 0, 1);
        INSERT INTO "OCRD" VALUES ('PI2', 'Proveedor dos', '901', 'S', 1, NULL, 'Miami', 0, 1);
        INSERT INTO "OCRD" VALUES ('EM3', 'Empleado', '902', 'S', 1, NULL, 'Cali', 0, 1);
        INSERT INTO "OCRD" VALUES ('C4', 'Cliente', '903', 'C', 1, NULL, 'Cali', 0, 1);
        INSERT INTO "OCRD" VALUES ('PE5', 'Proveedor extranjero', '904', 'S', 1, NULL, 'Houston', 0, 1);
        INSERT INTO "OPCH" VALUES (200, 'F-200', 10, 1);
        INSERT INTO "OJDT" VALUES (203, 11);
    """)
    # (TransId, cuenta, socio, debe, haber, saldo debe, saldo haber)
    asientos = [
        (200, "22050505", "PN1", 0, 100, 0, 100),   # factura de Segurex
        (201, "22100505", "PI2", 0, 80, 0, 30),     # Segurex y Derivados, abonada
        (202, "22050550", "PN1", 0, 70, 0, 70),     # factura de Derivados
        (203, "22050505", "PN1", 40, 0, 40, 0),     # anticipo: saldo a favor
        (204, "22100505", "PI2", 25, 0, 25, 0),     # nota crédito sin cruzar: saldo a favor
        (143851, "22100505", "PI2", 0, 9, 0, 9),    # el asiento que Segurex excluye
        (206, "22050505", "EM3", 0, 50, 0, 50),     # no es PN ni PI: no sale
        (207, "22050505", "C4", 0, 50, 0, 50),      # cliente: no sale
        (208, "22059999", "PN1", 0, 10, 0, 10),     # otra cuenta 22: no sale
        (209, "22050505", "PN1", 0, 60, 0, 0),      # pagada: no sale
        (210, "22050550", "PE5", 0, 500, 0, 500),   # factura en USD de un extranjero de Derivados
        (211, "22100505", "PE5", 0, 300, 0, 300),   # otra, en la cuenta del exterior
        (212, "22100505", "PE5", 120, 0, 120, 0),   # pago a cuenta del extranjero: saldo a favor
        (213, "13300504", "PN1", 200, 0, 200, 0),   # anticipo a proveedor (pago efectuado)
        (214, "13301505", "PI2", 90, 0, 90, 0),     # anticipo por asiento
        (215, "23700505", "PN1", 0, 45, 0, 45),     # aporte de nómina: nunca sale
    ]
    for linea, (trans, cuenta, socio, debe, haber, saldo_debe, saldo_haber) in enumerate(asientos):
        con.execute(
            'INSERT INTO "JDT1" VALUES (?, ?, ?, ?, 18, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (trans, linea, cuenta, socio, f"B{trans}", f"R{trans}", f"X{trans}", "2026-05-01",
             "2026-06-01", "2026-05-01", debe, haber, saldo_debe, saldo_haber),
        )
    return con


@pytest.mark.parametrize("empresa", CUENTAS_CXP)
@pytest.mark.parametrize("parte", BLOBS_CXPWEB)
def test_cxp_filtrar_afuera_da_lo_mismo_que_la_consulta_de_cxpweb(parte: str, empresa: str):
    con = _sqlite_con_cxp()
    robot = consultas.sql_cxp(_cuerpo_cxp(parte).rstrip(), CUENTAS_CXP[empresa], EXCLUIDOS_CXP[empresa])
    cxpweb = _como_cxpweb(parte, CUENTAS_CXP[empresa], EXCLUIDOS_CXP[empresa])

    de_ahora = _filas(con, robot)

    assert sorted((fila[:-1] for fila in de_ahora), key=repr) == _filas(con, cxpweb)  # CxPWeb no trae trans_id
    assert de_ahora, "la prueba necesita filas"


def test_cxp_cada_empresa_ve_sus_cuentas_y_sus_asientos():
    con = _sqlite_con_cxp()

    def trans_ids(parte: str, empresa: str) -> list[int]:
        sql = consultas.sql_cxp(_cuerpo_cxp(parte).rstrip(), CUENTAS_CXP[empresa], EXCLUIDOS_CXP[empresa])
        return sorted(fila[-1] for fila in con.execute(sql).fetchall())

    assert trans_ids("cuentas_por_pagar", "SGX") == [200, 201]
    assert trans_ids("cuentas_por_pagar", "SDC") == [201, 202, 143851]
    assert trans_ids("saldos_favor", "SGX") == [203, 204]
    assert trans_ids("saldos_favor", "SDC") == [204]


def test_cxp_con_la_configuracion_por_defecto_derivados_trae_sus_pe_y_sus_anticipos():
    # Decision of 2026-12-02: SDC adds the PE prefix and the advance accounts 13300504 and
    # 13301505; the sign split sends the advances to saldos_favor. 2370xxxx never enters.
    con = _sqlite_con_cxp()

    def trans_ids(parte: str, empresa: str) -> list[int]:
        sql = consultas.sql_cxp(
            _cuerpo_cxp(parte).rstrip(), config.CUENTAS_CXP_POR_DEFECTO[empresa],
            config.CXP_EXCLUIR_ASIENTOS_POR_DEFECTO[empresa], config.CXP_PREFIJOS_POR_DEFECTO[empresa],
        )
        return sorted(fila[-1] for fila in con.execute(sql).fetchall())

    assert trans_ids("cuentas_por_pagar", "SGX") == [200, 201]  # as before: PE5 is not SGX's
    assert trans_ids("saldos_favor", "SGX") == [203, 204]
    assert trans_ids("cuentas_por_pagar", "SDC") == [201, 202, 210, 211, 143851]
    assert trans_ids("saldos_favor", "SDC") == [204, 212, 213, 214]


def test_ventas_termina_con_familia_gsp_entrega_y_unidad_de_medida():
    sql = _texto(VENTAS)
    assert _alias(sql[:sql.index("\nFROM (\n")])[-4:] == [
        "Código envío", "Familia GSP", "Entrega", "Unidad medida"]
    assert sql.count(COLUMNA_UNIDAD + "\nFROM (\n") == 1
    codigo = _sin_comentarios(sql)
    # Familia GSP: el campo de usuario del artículo ya unido como T4, con un solo marcador para
    # que Derivados, que no lo tiene, lo reciba en NULL (nunca '').
    assert sql.count("@familia_gsp") == 1
    assert codigo.count('T4."U_GSP_FAMILIA"') == 1
    # Entrega: solo en facturas (objeto 13) cuya línea sale de una entrega (BaseType 15).
    assert codigo.count(COLUMNA_ENTREGA.strip()) == 1
    # Unidad de medida: unitMsr de la línea en las dos subconsultas, sin marcador.
    assert codigo.count('T1."unitMsr"') == 2
    assert "--" not in COLUMNA_UNIDAD and "--" not in COLUMNA_ENTREGA
