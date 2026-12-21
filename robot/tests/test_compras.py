"""COMPRAS (contrato §16.3): órdenes de compra de las dos empresas, con ventana por DocDate o UpdateDate."""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

import comparar
import config
import consultas
import esquema
import extraccion
import run_robot
from esquema import BOOL, ENTERO, FECHA, HORA, PARTES, TEXTO
from fake_hana import fila, revisar_fases
from test_run_robot import _corridas, _estado, _main
from trabajos import Trabajo, TrabajoInvalido, trabajo_carga_compras, trabajos_completos, trabajos_de_solicitudes

HOY = date(2026, 10, 26)
QUERIES = Path(__file__).resolve().parent.parent / "queries"
ORDENES = QUERIES / "compras" / "ordenes_compra.sql"
# Contrato §16.3, en ese orden.
COLUMNAS = [
    "doc_entry", "numero_documento", "fecha", "codigo_proveedor", "estado", "cancelada",
    "referencia_app", "actualizado_en_sap",
]
# Después de las 02:00 del 21/12/2026, fuera de las franjas de los otros robots.
DICIEMBRE = datetime(2026, 12, 21, 10, 0, 0, tzinfo=config.BOGOTA)


def _sin_comentarios(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


# --- esquema --------------------------------------------------------------------------


def test_ordenes_compra_es_la_parte_de_compras_con_las_columnas_del_contrato():
    parte = PARTES["ordenes_compra"]
    assert esquema.PARTES_POR_CONJUNTO["COMPRAS"] == ("ordenes_compra",)
    assert list(PARTES)[-1] == "ordenes_compra"  # al final, como en el contrato §1
    assert (parte.conjunto, parte.consulta, parte.llave) == ("COMPRAS", "compras/ordenes_compra.sql", ("doc_entry",))
    assert (parte.modo_solicitud, parte.incremental) == ("todo", False)
    assert parte.nombres == COLUMNAS
    assert all(c.hana == c.nombre for c in parte.columnas)
    assert {c.nombre: c.tipo for c in parte.columnas} == {
        "doc_entry": ENTERO, "numero_documento": ENTERO, "fecha": FECHA, "codigo_proveedor": TEXTO,
        "estado": TEXTO, "cancelada": BOOL, "referencia_app": TEXTO, "actualizado_en_sap": HORA,
    }
    assert {c.nombre for c in parte.columnas if c.requerida} == set(COLUMNAS) - {"referencia_app"}


def test_compras_tiene_ventana_pero_no_revisa_la_fecha_de_cada_fila():
    # Contrato §16.3: ventana_desde obligatoria, pero una fila con fecha anterior vale (llega por
    # UpdateDate), así que no hay columna que revisar.
    parte = PARTES["ordenes_compra"]
    assert "COMPRAS" in esquema.CONJUNTOS_CON_VENTANA
    assert parte.columna_ventana == "" and parte.con_ventana
    assert "ordenes_compra" in esquema.PARTES_QUE_PUEDEN_LLEGAR_VACIAS
    assert esquema.es_de_la_empresa("COMPRAS", "SGX") and esquema.es_de_la_empresa("COMPRAS", "SDC")
    assert "COMPRAS" not in esquema.CONJUNTOS_SIN_CSV


# --- consulta -------------------------------------------------------------------------


def test_consulta_de_ordenes_compra_lee_solo_el_encabezado_con_los_alias_del_contrato():
    sql = ORDENES.read_text(encoding="utf-8")
    codigo = _sin_comentarios(sql)
    assert re.findall(r'\bAS\s+"([^"]+)"', codigo) == COLUMNAS
    assert re.findall(r'(?:FROM|JOIN)\s+"(\w+)"', codigo) == ["OPOR"]
    assert "?" not in sql and "WITH" not in codigo.upper().split()
    # Antes de la primera carga se valida OPOR.UpdateTS con --catalogo (contrato §16.5).
    assert "VALIDAR CON EL CATÁLOGO" in sql


def test_consulta_filtra_la_ventana_por_docdate_o_updatedate():
    codigo = _sin_comentarios(ORDENES.read_text(encoding="utf-8"))
    expresion = consultas.EXPRESION_VENTANA
    assert re.search(
        rf'T0\."DocDate" >= {re.escape(expresion)}\s+OR\s+T0\."UpdateDate" >= {re.escape(expresion)}', codigo
    )
    assert codigo.count(expresion) == 2


def test_referencia_app_va_en_null_con_su_marca():
    # Contrato §16.3: el campo de SAP todavía no existe; cambiar esta expresión es un PATCH.
    lineas = [l for l in ORDENES.read_text(encoding="utf-8").splitlines() if "@referencia_app" in l]
    assert len(lineas) == 1
    assert re.match(r'^\s*CAST\(NULL AS NVARCHAR\(50\)\)\s+AS "referencia_app",\s*-- @referencia_app$', lineas[0])


def _sqlite_con_ordenes() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.create_function("TO_DATE", 2, lambda d, formato: date.fromisoformat(d).isoformat())
    con.create_function("ADD_SECONDS", 2, lambda momento, segundos: (
        datetime.fromisoformat(momento) + timedelta(seconds=segundos)).isoformat(sep=" "))
    con.create_function("FLOOR", 1, lambda x: int(x // 1))
    con.create_function("MOD", 2, lambda a, b: a % b)
    con.execute('CREATE TABLE "OPOR" ("DocEntry" INT, "DocNum" INT, "DocDate" TEXT, "CardCode" TEXT, '
                '"DocStatus" TEXT, "CANCELED" TEXT, "UpdateDate" TEXT, "UpdateTS" INT, "CreateDate" TEXT)')
    # (DocEntry, DocDate, DocStatus, CANCELED, UpdateDate, UpdateTS); valores inventados.
    ordenes = [
        (1, "2026-11-05", "O", "N", "2026-11-05", 93015),  # nueva
        (2, "2026-10-15", "C", "N", "2026-11-03", None),   # vieja, cerrada en la ventana
        (3, "2026-09-01", "C", "N", "2026-09-02", 80000),  # vieja y sin cambios: no sale
        (4, "2026-11-10", "C", "Y", "2026-11-10", 120000),  # cancelada
        (5, "2026-11-20", "O", None, None, None),           # sin UpdateDate: CreateDate
    ]
    for entry, dia, estado, cancelada, actualizada, hora in ordenes:
        con.execute('INSERT INTO "OPOR" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (entry, 2000 + entry, dia, f"PN00000000{entry}", estado, cancelada, actualizada, hora, dia))
    return con


def _en_sqlite(con: sqlite3.Connection, sql: str) -> list[dict]:
    # SQLite no tiene TIMESTAMP: con ese CAST un texto de fecha queda en su número inicial.
    cursor = con.execute(sql.replace(" AS TIMESTAMP)", " AS TEXT)"))
    nombres = [d[0] for d in cursor.description]
    return [dict(zip(nombres, f)) for f in cursor.fetchall()]


def test_consulta_en_sqlite_trae_las_nuevas_y_las_viejas_que_cambiaron():
    sql = consultas.sql_desde_fecha(ORDENES.read_text(encoding="utf-8"), "2026-11-01")
    con = _sqlite_con_ordenes()
    filas = _en_sqlite(con, sql)
    assert [(f["doc_entry"], f["numero_documento"], f["fecha"], f["estado"], f["cancelada"]) for f in filas] == [
        (1, 2001, "2026-11-05", "abierto", "N"),
        (2, 2002, "2026-10-15", "cerrado", "N"),
        (4, 2004, "2026-11-10", "cerrado", "Y"),
        (5, 2005, "2026-11-20", "abierto", "N"),
    ]
    assert {f["referencia_app"] for f in filas} == {None}
    assert [f["actualizado_en_sap"] for f in filas] == [
        "2026-11-05 09:30:15", "2026-11-03 00:00:00", "2026-11-10 12:00:00", "2026-11-20 00:00:00",
    ]
    assert con.execute(consultas.sql_contar(sql)).fetchone() == (4,)


# --- trabajos -------------------------------------------------------------------------


@pytest.mark.parametrize("empresa", ["SGX", "SDC"])
def test_solicitud_de_compras_trae_ordenes_compra_sin_fecha_de_corte(empresa: str):
    [t] = trabajos_de_solicitudes([{"id": 40, "empresa": empresa, "conjunto": "COMPRAS", "parte": None}], HOY)
    assert t == Trabajo(
        empresa=empresa, conjunto="COMPRAS", tipo="solicitud", partes={"ordenes_compra": "todo"},
        desde={}, solicitudes=[40], fecha_corte=None,
    )


def test_solicitud_de_compras_con_parte_no_existe():
    with pytest.raises(TrabajoInvalido, match="Solicitud 41"):
        trabajos_de_solicitudes([{"id": 41, "empresa": "SGX", "conjunto": "COMPRAS", "parte": "ordenes_compra"}], HOY)


def test_la_nocturna_lleva_compras_de_las_dos_empresas_al_final():
    trabajos = trabajos_completos(["SGX", "SDC"], HOY, [])
    compras = [t for t in trabajos if t.conjunto == "COMPRAS"]
    assert [(t.empresa, t.tipo, t.partes, t.fecha_corte) for t in compras] == [
        ("SGX", "completa", {"ordenes_compra": "todo"}, None),
        ("SDC", "completa", {"ordenes_compra": "todo"}, None),
    ]
    assert [t.conjunto for t in trabajos if t.empresa == "SDC"][-1] == "COMPRAS"


def test_trabajo_de_la_carga_inicial_es_la_completa_desde_el_1_de_noviembre():
    assert trabajo_carga_compras("SDC", date(2026, 12, 21)) == Trabajo(
        empresa="SDC", conjunto="COMPRAS", tipo="completa", partes={"ordenes_compra": "todo"},
        ventana_fija="2026-11-01",
    )
    assert trabajo_carga_compras("SGX", HOY, "2026-10-01").ventana_fija == "2026-10-01"


@pytest.mark.parametrize("desde", ["2025-12-31", "2026-10-27", "2026-13-01", "01/11/2026", ""])
def test_desde_de_la_carga_fuera_de_lo_que_acepta_la_api_falla(desde: str):
    # La API acepta ventana_desde de COMPRAS entre 2026-01-01 y mañana (contrato §16.3); el robot
    # no deja pedir días que todavía no pasaron.
    with pytest.raises(TrabajoInvalido, match="--desde"):
        trabajo_carga_compras("SGX", HOY, desde)


# --- extracción -----------------------------------------------------------------------


def _compras(empresa: str = "SGX", **cambios) -> Trabajo:
    [t] = [t for t in trabajos_completos([empresa], HOY, []) if t.conjunto == "COMPRAS"]
    return Trabajo(**{**t.__dict__, **cambios})


def _extraer(e, trabajos):
    return extraccion.extraer(e.cfg, trabajos, robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)


def test_la_ventana_se_pide_a_hana_antes_y_despues_y_una_fila_vieja_vale(escenario):
    e = escenario
    # Una orden de agosto que cambió dentro de la ventana: llega por UpdateDate y no es un error.
    e.hana.datos["SGX"]["ordenes_compra"].append(fila("ordenes_compra", 3, fecha=date(2026, 8, 3)))
    [r] = _extraer(e, [_compras()])
    assert r.error is None
    assert r.ventana_desde == "2026-09-24"
    assert [x.tipo for x in e.hana.de("SGX")] == ["ventana", "todo", "contar", "ventana"]
    assert r.conteo_sap == {"ordenes_compra": 3} and len(r.filas["ordenes_compra"]) == 3


def test_ventana_que_cambia_repite_la_extraccion_una_vez(escenario):
    e = escenario
    e.hana.ventanas["SDC"] = [date(2026, 9, 23)]  # la primera vez cruzó la medianoche
    [r] = _extraer(e, [_compras("SDC")])
    assert (r.error, r.ventana_desde) == (None, "2026-09-24")
    assert len(e.hana.de("SDC", "todo", "ordenes_compra")) == 2


def test_compras_vacia_no_es_un_error(escenario):
    e = escenario
    e.hana.datos["SGX"]["ordenes_compra"] = []
    [r] = _extraer(e, [_compras()])
    assert (r.error, r.filas, r.conteo_sap) == (None, {"ordenes_compra": []}, {"ordenes_compra": 0})


# --- run_robot.py ---------------------------------------------------------------------


def test_la_nocturna_envia_compras_de_las_dos_empresas(entorno, correos):
    e = entorno
    e.hana.datos["SDC"]["ordenes_compra"] = []  # una ventana sin órdenes: se envía igual
    assert _main(e, "--completa") == 0
    compras = [c for c in e.servidor.corridas.values() if c.conjunto == "COMPRAS"]
    assert [(c.empresa, c.tipo, c.estado) for c in compras] == [
        ("SGX", "completa", "cerrada"), ("SDC", "completa", "cerrada"),
    ]
    for corrida, filas in zip(compras, (2, 0)):
        assert corrida.partes == {"ordenes_compra": "todo"}
        assert (corrida.ventana_desde, corrida.fecha_corte) == ("2026-09-24", None)
        assert corrida.conteo_sap == {"ordenes_compra": filas}
        assert corrida.total_filas().get("ordenes_compra", 0) == filas
        # Contrato §16.3: COMPRAS\<EMP>\ordenes_compra\aaaa-mm-dd_hhmm.csv.
        assert (e.csv_dir / "COMPRAS" / corrida.empresa / "ordenes_compra" / "2026-10-26_0200.csv").is_file()
    assert correos == []


def test_compras_no_tiene_totales_ni_comparacion():
    # Contrato §13.2 y §16.3: ni la comparación diaria ni --comparar --conjunto COMPRAS.
    assert "COMPRAS" not in comparar.CONJUNTOS
    with pytest.raises(SystemExit):
        run_robot._parser().parse_args(["--comparar", "--conjunto", "COMPRAS"])


def test_carga_inicial_envia_compras_de_las_dos_empresas_desde_el_1_de_noviembre(entorno, correos):
    e = entorno
    assert _main(e, "--carga-compras", ahora=lambda: DICIEMBRE) == 0
    revisar_fases(e.linea)
    assert _corridas(e) == [("COMPRAS", "SGX", "completa", "cerrada"), ("COMPRAS", "SDC", "completa", "cerrada")]
    assert {c.ventana_desde for c in e.servidor.corridas.values()} == {"2026-11-01"}
    for empresa in ("SGX", "SDC"):
        # La fecha no se pide a HANA: va en la consulta (las dos apariciones) y el conteo usa la misma.
        assert not e.hana.de(empresa, "ventana")
        for paso in e.hana.de(empresa, parte="ordenes_compra"):
            assert paso.sql.count("TO_DATE('2026-11-01', 'YYYY-MM-DD')") == 2
            assert consultas.EXPRESION_VENTANA not in paso.sql
    estado = _estado()
    assert (estado["estado"], estado["modo"], estado["trabajos"]) == ("OK", "carga compras", ["COMPRAS SGX", "COMPRAS SDC"])
    assert correos == []


def test_carga_inicial_de_una_empresa_con_otra_fecha(entorno, correos):
    e = entorno
    assert _main(e, "--carga-compras", "--empresa", "SDC", "--desde", "2026-10-01") == 0
    assert _corridas(e) == [("COMPRAS", "SDC", "completa", "cerrada")]
    [corrida] = e.servidor.corridas.values()
    assert corrida.ventana_desde == "2026-10-01"
    assert not e.hana.de("SGX")


@pytest.mark.parametrize("argumentos", [
    ["--carga-compras"],  # hoy es 2026-10-26: el 1 de noviembre todavía no pasó
    ["--carga-compras", "--desde", "2025-12-31"],
    ["--carga-compras", "--hasta", "2026-11"],
])
def test_argumentos_invalidos_de_la_carga_no_corren(entorno, argumentos):
    with pytest.raises(SystemExit) as exc:
        _main(entorno, *argumentos)
    assert exc.value.code == 2
    assert entorno.servidor.corridas == {} and entorno.hana.ejecutadas == []
    assert not (config.STATE_DIR / "ultima_ejecucion.json").exists()
