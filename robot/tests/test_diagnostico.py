from __future__ import annotations

import csv
import logging
import re
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

import diagnostico
import esquema
import extraccion
import fake_hana
from fake_hana import fila, revisar_fases


def _correr(e, empresas=("SGX", "SDC")) -> tuple[diagnostico.Diagnostico, list]:
    d = diagnostico.Diagnostico(e.cfg, e.ahora())
    fallos = extraccion.sesion(e.cfg, list(empresas), d, robot_vpn=e.vpn, conectar=e.hana.conectar)
    return d, fallos + d.escribir()


def test_el_diagnostico_no_lee_ni_escribe_tesoreria(escenario):
    # Contract §15.2: TESORERIA leaves nothing in BASES_SAP_CSV_DIR and the diagnostic never reads
    # it, with its switch on or off (the diagnostic does not look at the switch).
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    tesoreria = [n for n, p in esquema.PARTES.items() if p.conjunto == "TESORERIA"]
    assert tesoreria == ["beneficiarios"]
    assert not [x for x in e.hana.ejecutadas if x.parte in tesoreria]
    escritos = [r.relative_to(e.csv_dir).as_posix() for r in e.csv_dir.rglob("*") if r.is_file()]
    assert escritos and not [r for r in escritos if any(n in r for n in tesoreria)]
    assert not [f for f in _resumen(e) if f["conjunto"] == "TESORERIA" or f["parte"] in tesoreria]
    for archivo in e.csv_dir.rglob("*.csv"):
        assert "@example.com" not in archivo.read_text(encoding="utf-8-sig")


def _resumen(e) -> list[dict[str, str]]:
    ruta = e.csv_dir / "_DIAGNOSTICO" / "resumen" / "2026-10-26_0200.csv"
    with open(ruta, encoding="utf-8-sig", newline="") as archivo:
        return list(csv.DictReader(archivo, delimiter=";"))


def _fila(resumen, empresa, parte):
    [f] = [f for f in resumen if f["empresa"] == empresa and f["parte"] == parte]
    return f


def test_resumen_con_filas_conteos_y_activos(escenario):
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    resumen = _resumen(e)
    assert list(resumen[0]) == diagnostico.COLUMNAS_RESUMEN
    # TESORERIA nunca entra al diagnóstico (contrato §15.2; test_el_diagnostico_no_lee_ni_escribe_tesoreria).
    con_csv = [n for n, p in esquema.PARTES.items() if p.conjunto not in esquema.CONJUNTOS_SIN_CSV]
    partes = [*con_csv, "listas_precios", "cxp_por_cuenta", "cuentas_bancarias",
              "cuentas_bancarias_cifradas", "cuentas_empleados", "ventas_vs_reporte", "ciudad_envio",
              "ventas_vs_contabilidad", "series_pago_efectuado", "series_pago_efectuado_defecto", "bancos_propios",
              "pais_origen", "unidades_d1", "correos_proveedores", "pagos_efectuados", "nit_proveedores",
              "opor_campos", "entregas_series",
              "entregas_repetidas", "produccion_fechas", "produccion_fecha_real"]
    # PRODUCCION y las fechas de producción son solo de SGX (contrato §12): Derivados no las consulta.
    # Las series de las entregas de D1 son solo de SDC (orden 20261211-bases-sap-050).
    assert [(f["empresa"], f["parte"]) for f in resumen] == [
        (emp, p) for emp in ("SGX", "SDC") for p in partes
        if (emp == "SGX" and not p.startswith("entregas_")) or (emp == "SDC" and not p.startswith("produccion_"))
    ]
    for parte in esquema.PARTES_POR_CONJUNTO["PRODUCCION"]:
        f = _fila(resumen, "SGX", parte)
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("PRODUCCION", "2", "2", "")
        # Solo las partes de movimiento llevan ventana; la piden a HANA antes y después.
        assert f["ventana_desde"] == ("2026-09-24" if esquema.PARTES[parte].columna_ventana else "")
    assert not e.hana.de("SDC", parte="produccion_terminado")
    clientes = _fila(resumen, "SGX", "clientes")
    assert clientes == {"empresa": "SGX", "conjunto": "MAESTROS", "parte": "clientes", "filas": "3",
                        "conteo_sap": "3", "activos": "2", "inactivos": "1", "ventana_desde": "",
                        "error": ""}
    cartera = _fila(resumen, "SDC", "cartera")
    assert (cartera["conjunto"], cartera["filas"], cartera["conteo_sap"], cartera["activos"]) == (
        "CARTERA", "3", "3", "")
    listas = _fila(resumen, "SGX", "listas_precios")
    assert (listas["filas"], listas["conteo_sap"], listas["error"]) == ("1", "", "")
    for empresa in ("SGX", "SDC"):
        ventas = _fila(resumen, empresa, "ventas")
        assert ventas == {"empresa": empresa, "conjunto": "VENTAS", "parte": "ventas", "filas": "2",
                          "conteo_sap": "2", "activos": "", "inactivos": "", "ventana_desde": "2026-09-24",
                          "error": ""}
        pedidos = _fila(resumen, empresa, "pedidos")
        assert pedidos == {"empresa": empresa, "conjunto": "PEDIDOS", "parte": "pedidos", "filas": "2",
                           "conteo_sap": "2", "activos": "", "inactivos": "", "ventana_desde": "",
                           "error": ""}
        # COMPRAS (contrato §16.3): con la ventana de HANA, aunque no revise la fecha de cada fila.
        compras = _fila(resumen, empresa, "ordenes_compra")
        assert compras == {"empresa": empresa, "conjunto": "COMPRAS", "parte": "ordenes_compra", "filas": "2",
                           "conteo_sap": "2", "activos": "", "inactivos": "", "ventana_desde": "2026-09-24",
                           "error": ""}
        # Los catálogos de Compras (contrato §16.1), como los demás de MAESTROS.
        for parte in ("cuentas_contables", "centros_costo", "unidades_medida"):
            f = _fila(resumen, empresa, parte)
            assert (f["conjunto"], f["filas"], f["activos"], f["error"]) == ("MAESTROS", "2", "2", "")
    datos = e.csv_dir / "_DIAGNOSTICO" / "SDC" / "pedidos" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines()[0].split(";") == esquema.PARTES["pedidos"].nombres
    revisar_fases(e.linea)


def test_ventas_del_diagnostico_pide_la_ventana_antes_y_despues_en_la_misma_conexion(escenario):
    e = escenario
    _, fallos = _correr(e, ("SDC",))
    assert fallos == []
    pasos = [x for x in e.hana.de("SDC") if x.parte in ("ventana", "ventas")]
    # Después, COMPRAS pide su propia ventana, antes y después (contrato §16.3).
    assert [x.tipo for x in pasos] == ["ventana", "todo", "contar", "ventana", "ventana", "ventana"]
    assert len({x.conexion for x in pasos}) == 1
    datos = (e.csv_dir / "_DIAGNOSTICO" / "SDC" / "ventas" / "2026-10-26_0200.csv")
    lineas = datos.read_text(encoding="utf-8-sig").splitlines()
    assert lineas[0].split(";") == esquema.PARTES["ventas"].nombres
    assert len(lineas) == 3


def test_ventana_que_cambia_en_el_diagnostico_queda_como_error(escenario):
    e = escenario
    e.hana.ventanas["SGX"] = [date(2026, 9, 23)]
    _, fallos = _correr(e, ("SGX",))
    assert [etapa for etapa, _ in fallos] == ["DIAGNOSTICO"]
    ventas = _fila(_resumen(e), "SGX", "ventas")
    assert "ventana" in ventas["error"] and "2026-09-23" in ventas["error"]
    assert ventas["ventana_desde"] == "2026-09-24"
    assert _fila(_resumen(e), "SGX", "cartera")["error"] == ""


def test_venta_anterior_a_la_ventana_queda_como_error_del_diagnostico(escenario):
    e = escenario
    e.hana.datos["SGX"]["ventas"].append(fila("ventas", 3, fecha_contabilizacion=date(2026, 9, 1)))
    _, fallos = _correr(e, ("SGX",))
    assert [etapa for etapa, _ in fallos] == ["DIAGNOSTICO"]
    ventas = _fila(_resumen(e), "SGX", "ventas")
    assert "anterior a ventana_desde" in ventas["error"]
    assert (ventas["filas"], ventas["conteo_sap"], ventas["ventana_desde"]) == ("3", "3", "2026-09-24")


def test_precios_del_diagnostico_son_solo_la_lista_de_la_empresa(escenario):
    e = escenario
    _, fallos = _correr(e, ("SGX",))
    assert fallos == []
    precios = _fila(_resumen(e), "SGX", "precios")
    assert (precios["filas"], precios["conteo_sap"], precios["error"]) == ("2", "2", "")


def test_empresa_sin_lista_de_precios_se_omite_sin_ser_un_fallo(escenario):
    e = escenario
    e.cfg.hana.empresas["SDC"] = replace(e.cfg.hana.empresas["SDC"], lista_precios=None)
    _, fallos = _correr(e, ("SDC",))
    assert fallos == []
    resumen = _resumen(e)
    precios = _fila(resumen, "SDC", "precios")
    assert precios["error"].startswith("Omitida") and "HANA_SDC_LISTA_PRECIOS" in precios["error"]
    assert (precios["filas"], precios["conteo_sap"]) == ("", "")
    assert not e.hana.de("SDC", parte="precios")
    # Las demás partes y las listas de OPLN (para elegir el número) siguen saliendo.
    assert _fila(resumen, "SDC", "cartera")["error"] == ""
    assert _fila(resumen, "SDC", "listas_precios")["filas"] == "1"


def test_archivos_de_datos_por_parte(escenario):
    e = escenario
    _correr(e, ("SGX",))
    base = e.csv_dir / "_DIAGNOSTICO" / "SGX"
    clientes = (base / "clientes" / "2026-10-26_0200.csv").read_text(encoding="utf-8-sig").splitlines()
    assert clientes[0].split(";") == esquema.PARTES["clientes"].nombres
    assert len(clientes) == 4
    assert (base / "cartera" / "2026-10-26_0200.csv").is_file()
    listas = (base / "listas_precios" / "2026-10-26_0200.csv").read_text(encoding="utf-8-sig").splitlines()
    assert listas == ["ListNum;ListName;BASE_NUM;Factor;ValidFor", "1;PÚBLICA;1;1;Y"]


def test_parte_que_falla_queda_en_el_resumen_y_las_demas_siguen(escenario):
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", "marcas"))
    e.hana.texto_de_falla = "invalid value 'MARCA-SECRETA'"
    _, fallos = _correr(e, ("SGX",))
    assert fallos == [("DIAGNOSTICO", "SGX marcas: Error ejecutando la consulta "
                                      "'SGX marcas (diagnóstico)'; revisa robot/logs/robot.log.")]
    resumen = _resumen(e)
    marcas = _fila(resumen, "SGX", "marcas")
    assert (marcas["filas"], marcas["conteo_sap"]) == ("", "")
    assert marcas["error"].startswith("Error ejecutando la consulta 'SGX marcas (diagnóstico)'")
    assert "MARCA-SECRETA" not in Path(e.csv_dir / "_DIAGNOSTICO" / "resumen" / "2026-10-26_0200.csv").read_text(
        encoding="utf-8-sig")
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "marcas").exists()
    assert _fila(resumen, "SGX", "vendedores")["error"] == ""


def test_parte_vacia_no_es_error(escenario):
    e = escenario
    e.hana.datos["SGX"]["marcas"] = []
    _, fallos = _correr(e, ("SGX",))
    assert fallos == []
    marcas = _fila(_resumen(e), "SGX", "marcas")
    assert (marcas["filas"], marcas["conteo_sap"], marcas["error"]) == ("0", "0", "")


def test_validacion_que_falla_guarda_las_filas_crudas(escenario):
    e = escenario
    e.hana.datos["SGX"]["vendedores"] = [fila("vendedores", 1), fila("vendedores", 1)]
    _, fallos = _correr(e, ("SGX",))
    assert [etapa for etapa, _ in fallos] == ["DIAGNOSTICO"]
    vendedores = _fila(_resumen(e), "SGX", "vendedores")
    assert vendedores["error"].startswith("Parte vendedores: 1 llaves repetidas")
    assert (vendedores["filas"], vendedores["conteo_sap"]) == ("2", "2")
    datos = (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "vendedores" / "2026-10-26_0200.csv")
    assert len(datos.read_text(encoding="utf-8-sig").splitlines()) == 3


def test_retencion_de_90_dias(escenario):
    e = escenario
    vieja = e.csv_dir / "_DIAGNOSTICO" / "SGX" / "clientes" / "2026-07-01_0900.csv"
    vieja.parent.mkdir(parents=True, exist_ok=True)
    vieja.write_text("x", encoding="utf-8")
    _correr(e, ("SGX",))
    assert not vieja.exists()


FECHAS = "diagnostico/produccion_fechas"


def _textos_del_log(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records]


def test_fechas_de_produccion_solo_en_segurex_con_su_csv_resumen_y_conteos_en_el_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    assert [x.tipo for x in e.hana.de("SGX", parte=FECHAS)] == ["todo"]
    assert not e.hana.de("SDC", parte=FECHAS)
    datos = e.csv_dir / "_DIAGNOSTICO" / "SGX" / "produccion_fechas" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines() == [
        "relacion;documentos", "igual;4", "un_dia_antes;21",
    ]
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SDC" / "produccion_fechas").exists()
    fechas = _fila(_resumen(e), "SGX", "produccion_fechas")
    assert (fechas["conjunto"], fechas["filas"], fechas["conteo_sap"], fechas["error"]) == (
        "DIAGNOSTICO", "2", "", "")
    # El caso sin documentos sale en 0; solo conteos, nunca cantidades ni artículos.
    assert ("Fechas de producción SGX (entradas de producto terminado creadas en los últimos 30 días): "
            "igual=4, un_dia_antes=21, otra=0.") in _textos_del_log(caplog)
    assert not [t for t in _textos_del_log(caplog) if t.startswith("Fechas de producción SDC")]
    revisar_fases(e.linea)


def test_fechas_de_produccion_que_fallan_quedan_en_el_resumen_y_lo_demas_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", FECHAS))
    e.hana.texto_de_falla = "invalid column name 'CreateDate'"
    _, fallos = _correr(e, ("SGX",))
    assert fallos == [("DIAGNOSTICO", "SGX produccion_fechas: Error ejecutando la consulta "
                                      "'SGX produccion_fechas'; revisa robot/logs/robot.log.")]
    resumen = _resumen(e)
    fechas = _fila(resumen, "SGX", "produccion_fechas")
    assert fechas["filas"] == "" and fechas["error"].startswith("Error ejecutando la consulta")
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "produccion_fechas").exists()
    assert _fila(resumen, "SGX", "listas_precios")["error"] == ""
    assert _fila(resumen, "SGX", "produccion_terminado")["error"] == ""
    assert not [t for t in _textos_del_log(caplog) if t.startswith("Fechas de producción SGX (")]


# --- produccion_fecha_real: ¿BEAS guarda la fecha real del trabajo? (ticket 20261201-panel-001)

FECHA_REAL = "diagnostico/produccion_fecha_real"
CONSULTAS = Path(__file__).resolve().parent.parent / "queries" / "diagnostico"
SQL_FECHA_REAL = CONSULTAS / "produccion_fecha_real.sql"
CONTEXTO_FECHA_REAL = "frente al DocDate de las entradas de producto terminado creadas en los últimos 30 días"


def _lineas_fecha_real(caplog) -> list[str]:
    return [t for t in _textos_del_log(caplog) if t.startswith("Fecha real de producción")]


def test_fecha_real_de_produccion_solo_en_segurex_con_su_csv_resumen_y_conteos_en_el_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    assert [x.tipo for x in e.hana.de("SGX", parte=FECHA_REAL)] == ["todo"]
    assert not e.hana.de("SDC", parte=FECHA_REAL)
    datos = e.csv_dir / "_DIAGNOSTICO" / "SGX" / "produccion_fecha_real" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines() == [
        "fuente;relacion;documentos",
        "arbzeit_docdate;igual;23", "arbzeit_docdate;sin_dato;2",
        "arbzeit_fin;despues;5", "arbzeit_fin;igual;18", "arbzeit_fin;sin_dato;2",
        "arbzeit_inicio;antes_mas;3", "arbzeit_inicio;sin_dato;2", "arbzeit_inicio;un_dia_antes;20",
        "oign_taxdate;igual;25",
    ]
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SDC" / "produccion_fecha_real").exists()
    real = _fila(_resumen(e), "SGX", "produccion_fecha_real")
    assert (real["conjunto"], real["filas"], real["conteo_sap"], real["error"]) == ("DIAGNOSTICO", "9", "", "")
    # Una línea por fuente, en orden fijo; la combinación sin documentos sale en 0.
    assert _lineas_fecha_real(caplog) == [
        f"Fecha real de producción SGX, oign_taxdate ({CONTEXTO_FECHA_REAL}): "
        "igual=25, un_dia_antes=0, antes_mas=0, despues=0, sin_dato=0.",
        f"Fecha real de producción SGX, arbzeit_inicio ({CONTEXTO_FECHA_REAL}): "
        "igual=0, un_dia_antes=20, antes_mas=3, despues=0, sin_dato=2.",
        f"Fecha real de producción SGX, arbzeit_fin ({CONTEXTO_FECHA_REAL}): "
        "igual=18, un_dia_antes=0, antes_mas=0, despues=5, sin_dato=2.",
        f"Fecha real de producción SGX, arbzeit_docdate ({CONTEXTO_FECHA_REAL}): "
        "igual=23, un_dia_antes=0, antes_mas=0, despues=0, sin_dato=2.",
    ]
    revisar_fases(e.linea)


def test_fecha_real_que_falla_queda_en_el_resumen_y_lo_demas_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", FECHA_REAL))
    e.hana.texto_de_falla = "invalid column name 'PostInDocEntry'"
    _, fallos = _correr(e, ("SGX",))
    assert fallos == [("DIAGNOSTICO", "SGX produccion_fecha_real: Error ejecutando la consulta "
                                      "'SGX produccion_fecha_real'; revisa robot/logs/robot.log.")]
    resumen = _resumen(e)
    real = _fila(resumen, "SGX", "produccion_fecha_real")
    assert real["filas"] == "" and real["error"].startswith("Error ejecutando la consulta")
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "produccion_fecha_real").exists()
    assert _fila(resumen, "SGX", "produccion_fechas")["error"] == ""
    assert _fila(resumen, "SGX", "produccion_terminado")["error"] == ""
    assert not _lineas_fecha_real(caplog)
    assert [t for t in _textos_del_log(caplog) if t.startswith("Fechas de producción SGX (")]


def _sin_comentarios(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


def _lineas_sql(codigo: str) -> list[str]:
    return [re.sub(r"\s+", " ", x).strip() for x in codigo.splitlines() if x.strip()]


def test_fecha_real_trae_solo_fuente_relacion_y_conteo_de_documentos():
    texto = SQL_FECHA_REAL.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado and "PostInDocEntry" in encabezado
    codigo = _sin_comentarios(texto)
    afuera = re.search(r"\bSELECT\b(.*?)\bFROM\b", codigo, flags=re.DOTALL)
    assert afuera
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera.group(1)) == ["fuente", "relacion", "documentos"]
    assert 'COUNT(DISTINCT R."doc_entry")' in codigo
    assert not re.search(r"SELECT\s+\*", codigo)
    for prohibida in ("Quantity", "LineTotal", "Dscription", "ItemName", "U_GSP_FAMILIA", "DocTotal",
                      "MENGE", "KOSTEN", "DisplayName"):
        assert prohibida not in codigo, prohibida
    for valor in ("'oign_taxdate'", "'arbzeit_inicio'", "'arbzeit_fin'", "'arbzeit_docdate'",
                  "'igual'", "'un_dia_antes'", "'antes_mas'", "'despues'", "'sin_dato'"):
        assert valor in codigo, valor
    lineas = _lineas_sql(codigo)
    assert 'LEFT JOIN "BEAS_ARBZEIT" Z ON Z."PostInDocEntry" = E."doc_entry"' in lineas
    assert 'AND Z."CANCEL" = 0' in lineas


def test_fecha_real_usa_las_mismas_entradas_de_produccion_fechas():
    fechas = _lineas_sql(_sin_comentarios((CONSULTAS / "produccion_fechas.sql").read_text(encoding="utf-8")))
    desde = fechas.index('FROM "OIGN" G0')
    hasta = next(i for i in range(desde, len(fechas)) if fechas[i].startswith(")"))
    filtros = fechas[desde:hasta]
    assert len(filtros) == 8  # FROM, tres JOIN, WHERE, el grupo y la ventana de CreateDate
    real = _lineas_sql(_sin_comentarios(SQL_FECHA_REAL.read_text(encoding="utf-8")))
    for linea in filtros:
        assert linea in real, linea


def _a_sqlite(sql: str) -> str:
    return re.sub(r"CAST\(([^()]*) AS DATE\)", r"DATE(\1)", sql)


def _dias_entre(desde: str | None, hasta: str | None) -> int | None:
    if desde is None or hasta is None:
        return None
    return (date.fromisoformat(hasta) - date.fromisoformat(desde)).days


def test_fecha_real_en_sqlite_compara_cada_fuente_con_el_docdate():
    con = sqlite3.connect(":memory:")
    con.create_function("ADD_DAYS", 2, lambda d, n: (date.fromisoformat(d) + timedelta(days=n)).isoformat())
    con.create_function("DAYS_BETWEEN", 2, _dias_entre)
    hoy = date.fromisoformat(con.execute("SELECT CURRENT_DATE").fetchone()[0])

    def dia(n: int, hora: str = "") -> str:
        return (hoy - timedelta(days=n)).isoformat() + (f" {hora}" if hora else "")

    con.executescript("""
        CREATE TABLE "DUMMY" ("X" TEXT); INSERT INTO "DUMMY" VALUES ('X');
        CREATE TABLE "OITM" ("ItemCode" TEXT, "ItmsGrpCod" INT);
        CREATE TABLE "OITB" ("ItmsGrpCod" INT, "ItmsGrpNam" TEXT);
        CREATE TABLE "OIGN" ("DocEntry" INT, "DocDate" TEXT, "TaxDate" TEXT, "CreateDate" TEXT);
        CREATE TABLE "IGN1" ("DocEntry" INT, "LineNum" INT, "ItemCode" TEXT, "U_beas_belnrid" INT);
        CREATE TABLE "BEAS_ARBZEIT" ("DocDate" TEXT, "ANFZEIT" TEXT, "ENDZEIT" TEXT,
            "PostInDocEntry" INT, "CANCEL" INT);
        INSERT INTO "OITB" VALUES (1, 'PRODUCTO TERMINADO SEGUREX'), (2, 'PIEZAS');
        INSERT INTO "OITM" VALUES ('PT1', 1), ('PZ1', 2);
    """)
    con.executemany('INSERT INTO "OIGN" VALUES (?, ?, ?, ?)', [
        (1, dia(1), dia(1), dia(1)),
        (2, dia(2), dia(3), dia(2)),
        (3, dia(5), dia(5), dia(5)),     # sin reportes de tiempo
        (4, dia(31), dia(31), dia(31)),  # creada antes de la ventana: no cuenta
        (5, dia(4), dia(4), dia(4)),     # solo piezas: no es producto terminado
        (6, dia(4), dia(4), dia(4)),     # producto terminado sin OT: no cuenta
        (7, dia(5), dia(4), dia(5)),     # TaxDate después del DocDate; solo un reporte anulado
    ])
    con.executemany('INSERT INTO "IGN1" VALUES (?, ?, ?, ?)', [
        (1, 0, "PT1", 20), (2, 0, "PT1", 20), (2, 1, "PT1", 21),  # dos líneas: cuenta una vez
        (3, 0, "PT1", 20), (4, 0, "PT1", 20), (5, 0, "PZ1", 10), (6, 0, "PT1", 0), (7, 0, "PT1", 20),
    ])
    con.executemany('INSERT INTO "BEAS_ARBZEIT" VALUES (?, ?, ?, ?, ?)', [
        (dia(1), dia(2, "07:00:00"), dia(2, "15:00:00"), 1, 0),
        (dia(1), dia(3, "08:00:00"), dia(2, "10:00:00"), 1, 0),  # empezó dos días antes
        (dia(0), dia(9, "08:00:00"), dia(0, "10:00:00"), 1, 1),  # anulado: no cuenta
        (dia(2), dia(3, "22:00:00"), dia(1, "06:00:00"), 2, 0),  # terminó después del DocDate
        (dia(31), dia(32, "08:00:00"), dia(31, "10:00:00"), 4, 0),
        (dia(5), dia(5, "08:00:00"), dia(5, "10:00:00"), 7, 1),
    ])
    filas = con.execute(_a_sqlite(SQL_FECHA_REAL.read_text(encoding="utf-8"))).fetchall()
    assert filas == [
        ("arbzeit_docdate", "igual", 2), ("arbzeit_docdate", "sin_dato", 2),
        ("arbzeit_fin", "despues", 1), ("arbzeit_fin", "sin_dato", 2), ("arbzeit_fin", "un_dia_antes", 1),
        ("arbzeit_inicio", "antes_mas", 1), ("arbzeit_inicio", "sin_dato", 2),
        ("arbzeit_inicio", "un_dia_antes", 1),
        ("oign_taxdate", "despues", 1), ("oign_taxdate", "igual", 2), ("oign_taxdate", "un_dia_antes", 1),
    ]


# --- cxp_por_cuenta: en qué cuentas están los saldos abiertos de proveedores (las dos empresas)

CXP_POR_CUENTA = "diagnostico/cxp_por_cuenta"
SQL_CXP_POR_CUENTA = CONSULTAS / "cxp_por_cuenta.sql"
CONTEXTO_CXP = "líneas abiertas de proveedores, sin filtro de cuentas ni de asientos"


def _lineas_cxp(caplog) -> list[str]:
    return [t for t in _textos_del_log(caplog) if t.startswith("Cuentas por pagar por cuenta")]


def test_cxp_por_cuenta_en_las_dos_empresas_con_su_csv_resumen_y_lineas_en_el_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=CXP_POR_CUENTA)] == ["todo"]
        datos = e.csv_dir / "_DIAGNOSTICO" / empresa / "cxp_por_cuenta" / "2026-10-26_0200.csv"
        assert datos.read_text(encoding="utf-8-sig").splitlines() == [
            "cuenta;tipo_transaccion;moneda;prefijo;lineas;proveedores;saldo",
            "22050550;18;LOCAL;PN;40;12;-1500000.00",
            "22050550;46;LOCAL;PN;31;9;2500000.00",
            "22050595;30;LOCAL;PN;17;5;-300.00",
            "22100505;18;USD;PI;3;2;-900.50",
        ]
        fila_resumen = _fila(_resumen(e), empresa, "cxp_por_cuenta")
        assert (fila_resumen["conjunto"], fila_resumen["filas"], fila_resumen["conteo_sap"],
                fila_resumen["error"]) == ("DIAGNOSTICO", "4", "", "")
    # Una línea por empresa con cuentas y líneas, en el orden de las cuentas; nunca montos.
    assert _lineas_cxp(caplog) == [
        f"Cuentas por pagar por cuenta {empresa} ({CONTEXTO_CXP}): 3 cuentas, 91 líneas "
        "(22050550=71, 22050595=17, 22100505=3)."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_cxp_por_cuenta_que_falla_queda_en_el_resumen_y_lo_demas_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SDC", CXP_POR_CUENTA))
    e.hana.texto_de_falla = "invalid column name 'FCCurrency'"
    _, fallos = _correr(e)
    assert fallos == [("DIAGNOSTICO", "SDC cxp_por_cuenta: Error ejecutando la consulta "
                                      "'SDC cxp_por_cuenta'; revisa robot/logs/robot.log.")]
    resumen = _resumen(e)
    cxp = _fila(resumen, "SDC", "cxp_por_cuenta")
    assert cxp["filas"] == "" and cxp["error"].startswith("Error ejecutando la consulta")
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SDC" / "cxp_por_cuenta").exists()
    assert _fila(resumen, "SGX", "cxp_por_cuenta")["error"] == ""
    assert _fila(resumen, "SDC", "listas_precios")["error"] == ""
    assert _fila(resumen, "SDC", "cuentas_por_pagar")["error"] == ""
    assert [t.split(" (")[0] for t in _lineas_cxp(caplog)] == ["Cuentas por pagar por cuenta SGX"]


def test_cxp_por_cuenta_agrupa_sin_datos_que_identifiquen_y_sin_filtro_de_cuentas():
    texto = SQL_CXP_POR_CUENTA.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado and "FCCurrency" in encabezado
    codigo = _sin_comentarios(texto)
    afuera = re.search(r"\bSELECT\b(.*?)\bFROM\b", codigo, flags=re.DOTALL)
    assert afuera
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera.group(1)) == [
        "cuenta", "tipo_transaccion", "moneda", "prefijo", "lineas", "proveedores", "saldo",
    ]
    assert not re.search(r"SELECT\s+\*", codigo)
    for prohibida in ("CardName", "LicTradNum", "BaseRef", "Ref1", "Ref2", "NumAtCard", "LineMemo"):
        assert prohibida not in codigo, prohibida
    # Sin filtro de cuentas ni de asientos: se ven todas las cuentas donde hay saldo abierto.
    assert not re.search(r'"Account"\s+(NOT\s+)?IN\b', codigo)
    assert not re.search(r'"TransId"\s*(<>|NOT\s+IN|IN\b)', codigo)
    lineas = _lineas_sql(codigo)
    assert "WHERE T1.\"CardType\" = 'S'" in lineas
    assert 'AND (T0."BalDueDeb" - T0."BalDueCred") <> 0' in lineas


def test_cxp_por_cuenta_en_sqlite_agrupa_las_lineas_abiertas_de_proveedores():
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE "OCRD" ("CardCode" TEXT, "CardName" TEXT, "CardType" TEXT);
        CREATE TABLE "JDT1" ("TransId" INT, "Line_ID" INT, "ShortName" TEXT, "Account" TEXT,
            "TransType" TEXT, "FCCurrency" TEXT, "BalDueDeb" REAL, "BalDueCred" REAL);
        INSERT INTO "OCRD" VALUES ('PN1', 'Uno', 'S'), ('PN2', 'Dos', 'S'), ('PI1', 'Exterior', 'S'),
            ('EM1', 'Empleado', 'S'), ('C1', 'Cliente', 'C');
    """)
    con.executemany('INSERT INTO "JDT1" VALUES (?, ?, ?, ?, ?, ?, ?, ?)', [
        (1, 0, "PN1", "22050550", "18", None, 0, 100.004),
        (2, 0, "PN2", "22050550", "18", "", 0, 50),          # FCCurrency vacío: moneda local
        (3, 0, "PN1", "22050550", "18", None, 0, 25),
        (4, 0, "PN1", "22050550", "46", None, 30, 0),        # pago a cuenta: saldo a favor
        (5, 0, "PI1", "22100505", "18", "USD", 0, 4000),
        (6, 0, "PI1", "22050595", "18", "USD", 0, 4000),     # otra cuenta, fuera de las por defecto
        (7, 0, "EM1", "22050595", "30", None, 0, 10),        # prefijo que la consulta CXP no trae
        (8, 0, "PN1", "22050550", "18", None, 70, 70),       # cruzada: saldo 0, no cuenta
        (9, 0, "C1", "13050505", "13", None, 500, 0),        # cliente: no cuenta
        (10, 0, "PN9", "22050550", "18", None, 0, 5),        # sin socio en OCRD: no cuenta
    ])
    filas = con.execute(SQL_CXP_POR_CUENTA.read_text(encoding="utf-8")).fetchall()
    assert filas == [
        ("22050550", "18", "LOCAL", "PN", 3, 2, -175.0),
        ("22050550", "46", "LOCAL", "PN", 1, 1, 30.0),
        ("22050595", "18", "USD", "PI", 1, 1, -4000.0),
        ("22050595", "30", "LOCAL", "EM", 1, 1, -10.0),
        ("22100505", "18", "USD", "PI", 1, 1, -4000.0),
    ]


# --- cuentas_bancarias: cómo guarda SAP las cuentas de los socios (OCRB), solo conteos
# (pedido 20261203-tesoreria-008, orden 20261204-bases-sap-030). Las dos empresas.

CUENTAS_BANCARIAS = "diagnostico/cuentas_bancarias"
CUENTAS_CIFRADAS = "diagnostico/cuentas_bancarias_cifradas"
SQL_CUENTAS_BANCARIAS = CONSULTAS / "cuentas_bancarias.sql"
SQL_CUENTAS_CIFRADAS = CONSULTAS / "cuentas_bancarias_cifradas.sql"
CONTEXTO_CUENTAS = "filas de OCRB por grupo del socio; proveedores activos por prefijo"
CONTEXTO_CIFRADAS = "filas de OCRB con la columna cifrada no vacía"
COLUMNAS_CUENTAS = [
    "grupo", "socios", "socios_con_cuenta", "socios_varias_cuentas", "cuentas", "cuentas_con_numero",
    "socios_con_defecto", "socios_con_defecto_cifrada",
]
# Datos del socio o de la cuenta que nunca salen ni se nombran en el código de las consultas.
PROHIBIDAS_CUENTAS = ("CardName", "LicTradNum", "BankCode", "BankName", "AcctName", "IBAN", "BIC",
                      "SwiftNum", "Branch", "UsrNumber")


def _lineas_cuentas(caplog) -> list[str]:
    return [t for t in _textos_del_log(caplog) if t.startswith("Cuentas bancarias")]


def test_cuentas_bancarias_en_las_dos_empresas_con_sus_csv_resumen_y_conteos_en_el_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=CUENTAS_BANCARIAS)] == ["todo"]
        assert [x.tipo for x in e.hana.de(empresa, parte=CUENTAS_CIFRADAS)] == ["todo"]
        base = e.csv_dir / "_DIAGNOSTICO" / empresa
        assert (base / "cuentas_bancarias" / "2026-10-26_0200.csv").read_text(
            encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_CUENTAS),
            "EM;50;45;3;48;48;40;0",
            "NO_PROVEEDOR;2;2;0;2;2;1;0",
            "PN;200;150;20;172;170;130;0",
        ]
        assert (base / "cuentas_bancarias_cifradas" / "2026-10-26_0200.csv").read_text(
            encoding="utf-8-sig").splitlines() == [
            "grupo;cuentas;cuentas_cifradas", "EM;48;0", "NO_PROVEEDOR;2;0", "PN;172;0",
        ]
        resumen = _resumen(e)
        for parte in ("cuentas_bancarias", "cuentas_bancarias_cifradas"):
            f = _fila(resumen, empresa, parte)
            assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "3", "", "")
    # Por empresa: las cuentas por grupo y cuántas tienen la columna cifrada; solo conteos.
    assert _lineas_cuentas(caplog) == [
        texto for empresa in ("SGX", "SDC") for texto in (
            f"Cuentas bancarias {empresa} ({CONTEXTO_CUENTAS}): 222 cuentas (EM=48, NO_PROVEEDOR=2, PN=172).",
            f"Cuentas bancarias cifradas {empresa} ({CONTEXTO_CIFRADAS}): 0 de 222 cuentas.",
        )
    ]
    revisar_fases(e.linea)


def test_columna_cifrada_que_no_existe_no_tumba_los_demas_conteos_de_cuentas(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", CUENTAS_CIFRADAS))
    e.hana.texto_de_falla = "invalid column name 'EnAccount'"
    _, fallos = _correr(e, ("SGX",))
    assert fallos == [("DIAGNOSTICO", "SGX cuentas_bancarias_cifradas: Error ejecutando la consulta "
                                      "'SGX cuentas_bancarias_cifradas'; revisa robot/logs/robot.log.")]
    resumen = _resumen(e)
    cifradas = _fila(resumen, "SGX", "cuentas_bancarias_cifradas")
    assert cifradas["filas"] == "" and cifradas["error"].startswith("Error ejecutando la consulta")
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "cuentas_bancarias_cifradas").exists()
    assert _fila(resumen, "SGX", "cuentas_bancarias")["error"] == ""
    assert _fila(resumen, "SGX", "cxp_por_cuenta")["error"] == ""
    assert [t.split(" (")[0] for t in _lineas_cuentas(caplog)] == ["Cuentas bancarias SGX"]


def _revisar_solo_conteos(ruta: Path, columnas: list[str]) -> str:
    texto = ruta.read_text(encoding="utf-8")
    codigo = _sin_comentarios(texto)
    afuera = re.search(r"\bSELECT\b(.*?)\bFROM\b", codigo, flags=re.DOTALL)
    assert afuera
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera.group(1)) == columnas
    assert not re.search(r"SELECT\s+\*", codigo)
    for prohibida in PROHIBIDAS_CUENTAS:
        assert prohibida not in codigo, prohibida
    # El código del socio y el número solo se usan adentro; afuera, solo el grupo y conteos.
    assert '"CardCode"' not in afuera.group(1) and '"Account"' not in afuera.group(1)
    return texto


def test_cuentas_bancarias_solo_cuentan_y_no_tocan_la_columna_cifrada_de_ocrb():
    texto = _revisar_solo_conteos(SQL_CUENTAS_BANCARIAS, COLUMNAS_CUENTAS)
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado and '"Account"' in encabezado
    # La columna cifrada de OCRB va aparte: si su nombre no es ese, esta consulta igual sale.
    assert "EnAccount" not in _sin_comentarios(texto)
    lineas = _lineas_sql(_sin_comentarios(texto))
    assert "WHERE T0.\"CardType\" = 'S'" in lineas


def test_cuentas_bancarias_cifradas_solo_cuentan():
    texto = _revisar_solo_conteos(SQL_CUENTAS_CIFRADAS, ["grupo", "cuentas", "cuentas_cifradas"])
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado and '"EnAccount"' in encabezado


def _sap_de_cuentas_en_sqlite() -> sqlite3.Connection:
    """Socios y cuentas inventados: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE "OCRD" ("CardCode" TEXT, "CardName" TEXT, "CardType" TEXT, "validFor" TEXT,
            "frozenFor" TEXT, "DflAccount" TEXT, "EnDflAccnt" TEXT);
        CREATE TABLE "OCRB" ("AbsEntry" INT, "CardCode" TEXT, "BankCode" TEXT, "Account" TEXT,
            "EnAccount" TEXT);
    """)
    con.executemany('INSERT INTO "OCRD" VALUES (?, ?, ?, ?, ?, ?, ?)', [
        ("EM1", "Empleado uno", "S", "Y", "N", "cta-em1", None),
        ("EM2", "Empleado dos", "S", "Y", "N", None, None),        # sin cuentas
        ("PN1", "Nacional", "S", "Y", "N", "", "cifrado-pn1"),     # por defecto solo cifrada
        ("PE1", "Exterior", "S", "Y", "N", None, None),
        ("PI1", "Otro prefijo", "S", "Y", "N", None, None),
        ("PN2", "Inactivo", "S", "N", "N", "cta-pn2", None),       # validFor = 'N'
        ("PN3", "Congelado", "S", "Y", "Y", None, None),           # frozenFor = 'Y'
        ("C1", "Cliente", "C", "Y", "N", "cta-c1", None),
    ])
    con.executemany('INSERT INTO "OCRB" VALUES (?, ?, ?, ?, ?)', [
        (1, "EM1", "B1", "cta-em1", None),
        (2, "EM1", "B2", "cta-em1-b", None),                       # EM1 tiene dos
        (3, "PN1", "B1", "", "cifrado-pn1"),                        # número vacío, cifrado lleno
        (4, "PE1", "B3", "   ", None),                              # número en blanco
        (5, "PI1", "B1", "cta-pi1", None),
        (6, "PN2", "B1", "cta-pn2", None),
        (7, "C1", "B2", "cta-c1", None),                            # cliente
        (8, "ZZ9", "B2", "cta-zz9", None),                          # código sin socio en OCRD
    ])
    return con


def test_cuentas_bancarias_en_sqlite_cuentan_por_grupo_del_socio():
    con = _sap_de_cuentas_en_sqlite()
    filas = con.execute(SQL_CUENTAS_BANCARIAS.read_text(encoding="utf-8")).fetchall()
    # grupo, socios, con cuenta, varias cuentas, cuentas, con número, con defecto, defecto cifrada
    assert filas == [
        ("EM", 2, 1, 1, 2, 2, 1, 0),
        ("INACTIVO", 2, 1, 0, 1, 1, 1, 0),
        ("NO_PROVEEDOR", 2, 2, 0, 2, 2, 1, 0),
        ("OTRO", 1, 1, 0, 1, 1, 0, 0),
        ("PE", 1, 1, 0, 1, 0, 0, 0),
        ("PN", 1, 1, 0, 1, 0, 0, 1),
    ]
    # Todas las filas de OCRB caen en algún grupo.
    assert sum(f[4] for f in filas) == 8


def test_cuentas_bancarias_cifradas_en_sqlite_cuentan_por_grupo_del_socio():
    con = _sap_de_cuentas_en_sqlite()
    filas = con.execute(SQL_CUENTAS_CIFRADAS.read_text(encoding="utf-8")).fetchall()
    assert filas == [
        ("EM", 2, 0), ("INACTIVO", 1, 0), ("NO_PROVEEDOR", 2, 0), ("OTRO", 1, 0), ("PE", 1, 0), ("PN", 1, 1),
    ]


def test_respuesta_inesperada_de_cuentas_queda_en_su_parte_y_produccion_sigue(escenario, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    # cuentas_bancarias responde con otro nombre de columna; la cifrada, con un conteo que no es número.
    columnas_reales = fake_hana.columnas_select
    texto_cuentas = e.hana.otras[CUENTAS_BANCARIAS]

    def columnas_cambiadas(sql: str) -> list[str]:
        columnas = columnas_reales(sql)
        return ["filas_ocrb" if c == "cuentas" else c for c in columnas] if sql == texto_cuentas else columnas

    monkeypatch.setattr(fake_hana, "columnas_select", columnas_cambiadas)
    for f in e.hana.archivo["SGX"][CUENTAS_CIFRADAS]:
        f["cuentas_cifradas"] = "no-es-numero"
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [
        ("DIAGNOSTICO", "SGX cuentas_bancarias"), ("DIAGNOSTICO", "SGX cuentas_bancarias_cifradas"),
    ]
    resumen = _resumen(e)
    for parte in ("cuentas_bancarias", "cuentas_bancarias_cifradas"):
        assert _fila(resumen, "SGX", parte)["error"] != ""
    # Lo que viene después en la misma empresa igual corre y sale bien.
    for parte in ("produccion_fechas", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert e.hana.de("SGX", parte=FECHAS) and e.hana.de("SGX", parte=FECHA_REAL)
    assert not _lineas_cuentas(caplog)


# --- cuentas_empleados: cómo están las cuentas de los empleados en OHEM, solo conteos
# (pedido 20261203-tesoreria-008, orden 20261204-bases-sap-031). Las dos empresas.

CUENTAS_EMPLEADOS = "diagnostico/cuentas_empleados"
SQL_CUENTAS_EMPLEADOS = CONSULTAS / "cuentas_empleados.sql"
COLUMNAS_EMPLEADOS = [
    "empleados", "activos", "retirados", "con_cuenta", "con_cuenta_cifrada", "con_banco",
    "con_bplink", "bplink_proveedor_em", "bplink_otro_socio", "bplink_sin_socio",
    "con_codigo_hbt", "codigo_hbt_proveedor_em", "codigo_hbt_otro_socio", "codigo_hbt_sin_socio",
    "proveedores_em_activos", "proveedores_em_sin_empleado",
]
# Datos personales de OHEM que la consulta no nombra ni para unir.
PROHIBIDAS_EMPLEADOS = ("govID", "EnGovID", "passportNo", "salary", "firstName", "middleName", "lastName",
                        "homeTel", "mobile", "email", "birthDate", "homeStreet", "CardName")


def _lineas_empleados(caplog) -> list[str]:
    return [t for t in _textos_del_log(caplog) if t.startswith("Cuentas de empleados")]


def test_cuentas_empleados_en_las_dos_empresas_con_su_csv_resumen_y_conteos_en_el_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=CUENTAS_EMPLEADOS)] == ["todo"]
        datos = e.csv_dir / "_DIAGNOSTICO" / empresa / "cuentas_empleados" / "2026-10-26_0200.csv"
        assert datos.read_text(encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_EMPLEADOS), "120;95;25;90;0;88;30;28;1;1;40;35;3;2;60;20",
        ]
        f = _fila(_resumen(e), empresa, "cuentas_empleados")
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "1", "", "")
    assert _lineas_empleados(caplog) == [
        f"Cuentas de empleados {empresa} (OHEM, solo conteos): empleados=120, activos=95, retirados=25, "
        "con_cuenta=90, con_cuenta_cifrada=0, con_banco=88, con_bplink=30, bplink_proveedor_em=28, "
        "bplink_otro_socio=1, bplink_sin_socio=1, con_codigo_hbt=40, codigo_hbt_proveedor_em=35, "
        "codigo_hbt_otro_socio=3, codigo_hbt_sin_socio=2, proveedores_em_activos=60, "
        "proveedores_em_sin_empleado=20."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_cuentas_empleados_que_fallan_quedan_en_el_resumen_y_produccion_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", CUENTAS_EMPLEADOS))
    e.hana.texto_de_falla = "invalid column name 'EnBnkAcct'"
    _, fallos = _correr(e, ("SGX",))
    assert fallos == [("DIAGNOSTICO", "SGX cuentas_empleados: Error ejecutando la consulta "
                                      "'SGX cuentas_empleados'; revisa robot/logs/robot.log.")]
    resumen = _resumen(e)
    assert _fila(resumen, "SGX", "cuentas_empleados")["error"].startswith("Error ejecutando la consulta")
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "cuentas_empleados").exists()
    for parte in ("cuentas_bancarias", "produccion_fechas", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_empleados(caplog)


def test_cuentas_empleados_inesperada_queda_en_su_parte(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SGX"][CUENTAS_EMPLEADOS][0]["empleados"] = "no-es-numero"
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SGX cuentas_empleados")]
    assert _fila(_resumen(e), "SGX", "produccion_fecha_real")["error"] == ""
    assert not _lineas_empleados(caplog)


def test_cuentas_empleados_solo_cuentan_y_no_nombran_datos_personales():
    texto = SQL_CUENTAS_EMPLEADOS.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado
    codigo = _sin_comentarios(texto)
    afuera = re.search(r"\bSELECT\b(.*?)\bFROM\b", codigo, flags=re.DOTALL)
    assert afuera
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera.group(1)) == COLUMNAS_EMPLEADOS
    assert not re.search(r"SELECT\s+\*", codigo)
    # Ni para unir: la cédula y su versión cifrada no aparecen en ninguna parte del archivo.
    assert not re.search(r"govID", texto, re.IGNORECASE)
    for prohibida in PROHIBIDAS_EMPLEADOS:
        assert not re.search(rf"\b{prohibida}\b", codigo), prohibida
    for columna in ('"bankAcount"', '"bankCode"', '"EnBnkAcct"', '"BPLink"', '"U_HBT_CardCode"', '"CardCode"'):
        assert columna not in afuera.group(1), columna


def test_cuentas_empleados_en_sqlite_cuentan_sin_sacar_valores():
    """Empleados y socios inventados: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE "OCRD" ("CardCode" TEXT, "CardType" TEXT, "validFor" TEXT, "frozenFor" TEXT);
        CREATE TABLE "OHEM" ("empID" INT, "Active" TEXT, "termDate" TEXT, "bankCode" TEXT,
            "bankBranch" TEXT, "bankAcount" TEXT, "EnBnkAcct" TEXT, "BPLink" TEXT, "U_HBT_CardCode" TEXT);
    """)
    con.executemany('INSERT INTO "OCRD" VALUES (?, ?, ?, ?)', [
        ("EM1", "S", "Y", "N"), ("EM2", "S", "Y", "N"), ("EM3", "S", "Y", "N"),  # EM3: sin empleado
        ("EM4", "S", "N", "N"),                                                  # inactivo: no cuenta
        ("PN1", "S", "Y", "N"), ("EMC", "C", "Y", "N"),                          # otro socio
    ])
    con.executemany('INSERT INTO "OHEM" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', [
        (1, "Y", None, "B1", "S1", "cta-1", None, "EM1", "EM1"),
        (2, "Y", None, "", None, "  ", "cifrado-2", "PN1", None),     # cuenta en blanco, cifrada llena
        (3, "N", "2026-01-31", "B2", None, "cta-3", None, None, "EM2"),
        (4, "Y", None, None, None, None, None, "ZZ9", "EMC"),          # BPLink sin socio; código a un cliente
        (5, "N", None, "B1", None, "cta-5", None, "", "  "),           # inactivo sin fecha de retiro
    ])
    filas = con.execute(SQL_CUENTAS_EMPLEADOS.read_text(encoding="utf-8")).fetchall()
    assert filas == [(5, 3, 1, 3, 1, 3, 3, 1, 1, 1, 3, 2, 1, 0, 3, 1)]


# --- ventas_vs_reporte y ciudad_envio (orden 20261204-bases-sap-036, pedidos panel-004 y 005)

VENTAS_VS_REPORTE = "diagnostico/ventas_vs_reporte"
CIUDAD_ENVIO = "diagnostico/ciudad_envio"
SQL_VENTAS_VS_REPORTE = CONSULTAS / "ventas_vs_reporte.sql"
SQL_CIUDAD_ENVIO = CONSULTAS / "ciudad_envio.sql"
COLUMNAS_VENTAS_VS_REPORTE = [
    "mes", "canal", "lineas", "total_robot", "lineas_sin_fila_en_reporte", "total_robot_sin_fila_en_reporte",
    "lineas_repetidas_en_reporte", "total_extra_por_repeticion", "total_formula_reporte", "filas_reporte",
    "total_reporte", "lineas_solo_impuesto", "total_formula_solo_impuesto", "lineas_sin_fila_servicio",
    "total_robot_sin_fila_servicio",
]
COLUMNAS_CIUDAD_ENVIO = [
    "tipo", "documentos", "con_fila_direccion", "con_citys", "con_municipio", "municipio_con_nombre",
    "citys_igual_municipio",
]
# Datos de clientes, documentos o artículos que nunca salen de estas dos consultas.
PROHIBIDAS_VENTAS = ('"CardName"', '"LicTradNum"', '"DocNum"', '"NumAtCard"', '"Address2"', '"Comments"',
                     '"Dscription"')


def _lineas_con(caplog, inicio: str) -> list[str]:
    return [t for t in _textos_del_log(caplog) if t.startswith(inicio)]


def test_ventas_vs_reporte_y_ciudad_envio_en_las_dos_empresas_con_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        for clave in (VENTAS_VS_REPORTE, CIUDAD_ENVIO):
            assert [x.tipo for x in e.hana.de(empresa, parte=clave)] == ["todo"]
        base = e.csv_dir / "_DIAGNOSTICO" / empresa
        assert (base / "ventas_vs_reporte" / "2026-10-26_0200.csv").read_text(encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_VENTAS_VS_REPORTE),
            "2026-10;CONS. INSTITUCIONAL;120;887000.00;3;1000.00;15;460000.00;887000.00;132;1346000.00;"
            "2;300.00;1;-800.00",
            "2026-10;DISTRIBUCION;900;1626000.00;10;500.00;40;136500.00;1626000.00;930;1762000.00;"
            "0;0.00;4;-200.00",
        ]
        assert (base / "ciudad_envio" / "2026-10-26_0200.csv").read_text(encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_CIUDAD_ENVIO), "factura;500;480;0;470;465;0", "nota_credito;40;38;0;30;30;0",
        ]
        resumen = _resumen(e)
        for parte in ("ventas_vs_reporte", "ciudad_envio"):
            f = _fila(resumen, empresa, parte)
            assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "2", "", "")
    assert _lineas_con(caplog, "Ventas frente al reporte") == [
        f"Ventas frente al reporte VENTAS_DETALLADAS {empresa} (por mes de DocDate y canal): 1 meses; "
        "robot=2513000.00; reporte=3108000.00; fuera del reporte=1500.00; extra por filas repetidas=596500.00; "
        "solo impuesto (fórmula del reporte)=300.00; fuera del reporte de documentos de servicio=-1000.00."
        for empresa in ("SGX", "SDC")
    ]
    assert _lineas_con(caplog, "Ciudad de envío") == [
        texto for empresa in ("SGX", "SDC") for texto in (
            f"Ciudad de envío {empresa}, factura: documentos=500, con_fila_direccion=480, con_citys=0, "
            "con_municipio=470, municipio_con_nombre=465, citys_igual_municipio=0.",
            f"Ciudad de envío {empresa}, nota_credito: documentos=40, con_fila_direccion=38, con_citys=0, "
            "con_municipio=30, municipio_con_nombre=30, citys_igual_municipio=0.",
        )
    ]
    revisar_fases(e.linea)


def test_ventas_vs_reporte_que_falla_queda_en_su_parte_y_lo_demas_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", VENTAS_VS_REPORTE))
    e.hana.archivo["SGX"][CIUDAD_ENVIO][0]["documentos"] = "no-es-numero"
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [
        ("DIAGNOSTICO", "SGX ventas_vs_reporte"), ("DIAGNOSTICO", "SGX ciudad_envio"),
    ]
    resumen = _resumen(e)
    for parte in ("produccion_fechas", "produccion_fecha_real", "cuentas_empleados"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_con(caplog, "Ventas frente al reporte")
    assert not _lineas_con(caplog, "Ciudad de envío")


def _afuera(ruta: Path) -> tuple[str, str]:
    texto = ruta.read_text(encoding="utf-8")
    codigo = _sin_comentarios(texto)
    afuera = re.search(r"\bSELECT\b(.*?)\bFROM\b", codigo, flags=re.DOTALL)
    assert afuera
    return codigo, afuera.group(1)


def test_ventas_vs_reporte_solo_suma_por_mes_y_canal():
    texto = SQL_VENTAS_VS_REPORTE.read_text(encoding="utf-8")
    assert "VALIDAR CON DATOS REALES" in texto.split("SELECT")[0]
    assert "VENTAS_DETALLADAS" in texto.split("SELECT")[0]
    codigo, afuera = _afuera(SQL_VENTAS_VS_REPORTE)
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == COLUMNAS_VENTAS_VS_REPORTE
    assert not re.search(r"SELECT\s+\*", codigo)
    for prohibida in PROHIBIDAS_VENTAS:
        assert prohibida not in codigo, prohibida
    # Fuera del mes y el canal, cada columna es una suma o un conteo.
    elementos = _elementos(afuera)
    assert elementos[:2] == ['R."mes" AS "mes"', 'R."canal" AS "canal"']
    assert all(e.startswith(("COUNT(", "SUM(", "ROUND(SUM(")) for e in elementos[2:])
    # Las mismas uniones que repiten o quitan filas en el reporte: direcciones de envío y lista pública.
    lineas = _lineas_sql(codigo)
    assert "WHERE C.\"AdresType\" = 'S'" in lineas
    assert "WHERE O.\"ListName\" = 'LISTA PUBLICO'" in lineas
    assert 'GROUP BY R."mes", R."canal"' in lineas


def test_ciudad_envio_solo_cuenta_por_tipo_de_documento():
    texto = SQL_CIUDAD_ENVIO.read_text(encoding="utf-8")
    assert "VALIDAR CON DATOS REALES" in texto.split("SELECT")[0]
    codigo, afuera = _afuera(SQL_CIUDAD_ENVIO)
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == COLUMNAS_CIUDAD_ENVIO
    assert not re.search(r"SELECT\s+\*", codigo)
    for prohibida in PROHIBIDAS_VENTAS:
        assert prohibida not in codigo, prohibida
    # Fuera del tipo de documento, cada columna es un conteo: ninguna ciudad sale como valor.
    assert all(e.startswith(("COUNT(", "SUM(")) for e in _elementos(afuera)[1:])
    assert _elementos(afuera)[0] == 'D."tipo" AS "tipo"'


def _elementos(select: str) -> list[str]:
    """Los elementos de un SELECT, separados por las comas de afuera de los paréntesis."""
    elementos, actual, nivel = [], "", 0
    for caracter in select:
        nivel += {"(": 1, ")": -1}.get(caracter, 0)
        if caracter == "," and nivel == 0:
            elementos.append(re.sub(r"\s+", " ", actual).strip())
            actual = ""
        else:
            actual += caracter
    return [*elementos, re.sub(r"\s+", " ", actual).strip()]


def _sqlite_con_fechas() -> tuple[sqlite3.Connection, date]:
    con = sqlite3.connect(":memory:")
    con.create_function("ADD_DAYS", 2, lambda d, n: (date.fromisoformat(d) + timedelta(days=n)).isoformat())
    con.create_function("DAYOFMONTH", 1, lambda d: date.fromisoformat(d).day)

    def mas_meses(d: str, n: int) -> str:
        dia = date.fromisoformat(d)
        meses = dia.year * 12 + dia.month - 1 + n
        return date(meses // 12, meses % 12 + 1, 1).isoformat() if dia.day == 1 else dia.isoformat()

    con.create_function("ADD_MONTHS", 2, mas_meses)
    con.create_function("TO_VARCHAR", 2, lambda d, formato: d[:7])
    hoy = date.fromisoformat(con.execute("SELECT CURRENT_DATE").fetchone()[0])
    return con, hoy


def test_ventas_vs_reporte_en_sqlite_explica_la_diferencia_por_filas_repetidas_y_excluidas():
    """Clientes, artículos y documentos inventados: ningún valor viene de SAP."""
    con, hoy = _sqlite_con_fechas()
    viejo = (hoy - timedelta(days=500)).isoformat()
    con.executescript("""
        CREATE TABLE "OCRG" ("GroupCode" INT, "GroupName" TEXT);
        CREATE TABLE "OCRD" ("CardCode" TEXT, "CardName" TEXT, "GroupCode" INT);
        CREATE TABLE "CRD1" ("CardCode" TEXT, "Address" TEXT, "AdresType" TEXT);
        CREATE TABLE "OSLP" ("SlpCode" INT, "SlpName" TEXT);
        CREATE TABLE "OITM" ("ItemCode" TEXT);
        CREATE TABLE "OPLN" ("ListNum" INT, "ListName" TEXT);
        CREATE TABLE "ITM1" ("ItemCode" TEXT, "PriceList" INT, "Price" REAL);
        INSERT INTO "OCRG" VALUES (1, 'INSTITUCIONAL'), (2, 'DISTRIBUCION');
        INSERT INTO "OCRD" VALUES ('C1', 'Obra', 1), ('C2', 'Dist', 2), ('C3', 'Sin envio', 2);
        INSERT INTO "CRD1" VALUES ('C1', 'Obra 1', 'S'), ('C1', 'Obra 2', 'S'), ('C1', 'Fact', 'B'),
            ('C2', 'Bodega', 'S'), ('C3', 'Fact', 'B');
        INSERT INTO "OSLP" VALUES (1, 'V1');
        INSERT INTO "OITM" VALUES ('A1'), ('A2');
        INSERT INTO "OPLN" VALUES (1, 'LISTA PUBLICO'), (2, 'OTRA');
        INSERT INTO "ITM1" VALUES ('A1', 1, 100), ('A1', 2, 90), ('A2', 2, 30);
    """)
    for doc, lin in (("OINV", "INV1"), ("ORIN", "RIN1")):
        con.execute(f'CREATE TABLE "{doc}" ("DocEntry" INT, "DocNum" INT, "DocDate" TEXT, "CardCode" TEXT, '
                    '"SlpCode" INT, "DiscPrcnt" REAL, "DocCur" TEXT, "DocRate" REAL, "DocType" TEXT)')
        con.execute(f'CREATE TABLE "{lin}" ("DocEntry" INT, "LineNum" INT, "ItemCode" TEXT, "Quantity" REAL, '
                    '"Price" REAL, "PriceBefDi" REAL, "DiscPrcnt" REAL, "LineTotal" REAL, "TaxOnly" TEXT)')
    h = hoy.isoformat()
    con.executemany('INSERT INTO "OINV" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', [
        (1, 101, h, "C1", 1, 10, "COP", 1, "I"),    # cliente con dos direcciones de envío: sale dos veces
        (2, 102, h, "C2", 1, 0, "COP", 1, "I"),
        (3, 103, h, "C3", 1, 0, "COP", 1, "I"),     # cliente sin dirección de envío: no sale
        (4, 104, viejo, "C2", 1, 0, "COP", 1, "I"),  # fuera de la ventana
    ])
    con.executemany('INSERT INTO "INV1" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', [
        (1, 0, "A1", 2, 90, 100, 10, 180, "N"),
        (2, 0, "A1", 1, 50, 50, 0, 50, "N"),
        (2, 1, "A2", 1, 30, 30, 0, 30, "N"),    # artículo sin precio en la lista pública: no sale
        (2, 2, None, 1, 20, 20, 0, 20, "N"),    # sin artículo: no sale
        (2, 3, "A1", 1, 5, 5, 0, 5, "Y"),       # solo impuesto: VENTAS 0, el reporte 5
        (3, 0, "A1", 1, 40, 40, 0, 40, "N"),
        (4, 0, "A1", 1, 999, 999, 0, 999, "N"),
    ])
    con.executemany('INSERT INTO "ORIN" VALUES (?, ?, ?, \'C2\', 1, 0, \'COP\', 1, ?)', [
        (1, 201, h, "I"),
        (2, 202, h, "S"),  # nota crédito de servicio: sin artículo ni cantidad, no sale en el reporte
    ])
    con.executemany('INSERT INTO "RIN1" VALUES (?, 0, ?, ?, ?, ?, 0, ?, \'N\')', [
        (1, "A1", 1, 10, 10, 10),
        (2, None, 0, 50, 50, 50),
    ])
    filas = con.execute(SQL_VENTAS_VS_REPORTE.read_text(encoding="utf-8")).fetchall()
    mes = h[:7]
    assert filas == [
        (mes, "DISTRIBUCION", 7, 80.0, 4, 40.0, 0, 0.0, 135.0, 3, 45.0, 1, 5.0, 1, -50.0),
        (mes, "INSTITUCIONAL", 1, 162.0, 0, 0.0, 1, 162.0, 162.0, 2, 324.0, 0, 0.0, 0, 0.0),
    ]
    # Aquí las líneas de artículo sin fila valen lo mismo con las dos fórmulas y las de servicio
    # valen 0 en el reporte: total_reporte = fórmula - (fuera del reporte - fuera de servicio)
    # + extra por repetición.
    for f in filas:
        assert f[10] == f[8] - (f[5] - f[14]) + f[7]


def test_ciudad_envio_en_sqlite_cuenta_citys_y_municipio():
    con, hoy = _sqlite_con_fechas()
    h, viejo = hoy.isoformat(), (hoy - timedelta(days=500)).isoformat()
    con.executescript("""
        CREATE TABLE "OINV" ("DocEntry" INT, "DocDate" TEXT, "CardCode" TEXT);
        CREATE TABLE "ORIN" ("DocEntry" INT, "DocDate" TEXT, "CardCode" TEXT);
        CREATE TABLE "INV12" ("DocEntry" INT, "CityS" TEXT, "U_HBT_MunMedS" TEXT);
        CREATE TABLE "RIN12" ("DocEntry" INT, "CityS" TEXT, "U_HBT_MunMedS" TEXT);
        CREATE TABLE "@HBT_MUNICIPIO" ("Code" TEXT, "Name" TEXT);
        INSERT INTO "@HBT_MUNICIPIO" VALUES ('05001', 'MEDELLIN'), ('11001', 'BOGOTA');
        INSERT INTO "INV12" VALUES (1, 'Medellin ', '05001'), (2, '', '05001');
        INSERT INTO "RIN12" VALUES (1, 'Bogota', 'XX');
    """)
    con.executemany('INSERT INTO "OINV" VALUES (?, ?, ?)', [(1, h, "C1"), (2, h, "C2"), (3, h, "C3"), (4, viejo, "C1")])
    con.execute('INSERT INTO "ORIN" VALUES (1, ?, \'C1\')', (h,))
    filas = con.execute(SQL_CIUDAD_ENVIO.read_text(encoding="utf-8")).fetchall()
    assert filas == [("factura", 3, 2, 1, 2, 2, 1), ("nota_credito", 1, 1, 1, 1, 0, 0)]


# --- Configuración de pagos para el DTW de Tesorería (pedido 20261204-tesoreria-008, orden
# 20261204-bases-sap-037): series del pago efectuado (NNM1 y su serie por defecto en ONNM) y
# bancos propios con su cuenta de mayor (DSC1), sin el número de cuenta. Las dos empresas.

SERIES_PAGO = "diagnostico/series_pago_efectuado"
SERIES_DEFECTO = "diagnostico/series_pago_efectuado_defecto"
BANCOS_PROPIOS = "diagnostico/bancos_propios"
SQL_SERIES_PAGO = CONSULTAS / "series_pago_efectuado.sql"
SQL_SERIES_DEFECTO = CONSULTAS / "series_pago_efectuado_defecto.sql"
SQL_BANCOS_PROPIOS = CONSULTAS / "bancos_propios.sql"
COLUMNAS_SERIES_PAGO = ["serie", "nombre_serie", "indicador", "bloqueada"]
COLUMNAS_SERIES_DEFECTO = ["serie_por_defecto"]
COLUMNAS_BANCOS_PROPIOS = ["banco", "nombre_banco", "cuenta_mayor", "nombre_cuenta_mayor", "cuentas"]
# Números de cuenta (en claro, cifrados o IBAN) que no se nombran en ninguna parte del archivo.
PROHIBIDAS_BANCOS = ("Account", "EnAccount", "IBAN", "DfltAcct", "EnDfltAcct", "EncryptIV", "SwiftNum",
                     "Branch", "UsrNumber1")


def _lineas_pagos(caplog) -> list[str]:
    return [t for t in _textos_del_log(caplog)
            if t.startswith(("Series de pago efectuado", "Serie por defecto", "Bancos propios"))]


def test_configuracion_de_pagos_en_las_dos_empresas_con_sus_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        for parte in (SERIES_PAGO, SERIES_DEFECTO, BANCOS_PROPIOS):
            assert [x.tipo for x in e.hana.de(empresa, parte=parte)] == ["todo"]
        base = e.csv_dir / "_DIAGNOSTICO" / empresa
        assert (base / "series_pago_efectuado" / "2026-10-26_0200.csv").read_text(
            encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_SERIES_PAGO), "101;Primaria;2026;N", "102;Manual;Default;Y",
        ]
        assert (base / "series_pago_efectuado_defecto" / "2026-10-26_0200.csv").read_text(
            encoding="utf-8-sig").splitlines() == ["serie_por_defecto", "101"]
        assert (base / "bancos_propios" / "2026-10-26_0200.csv").read_text(
            encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_BANCOS_PROPIOS),
            "BCO1;Banco Uno;11100501;Banco Uno corriente;1",
            "BCO2;Banco Dos;11100502;Banco Dos ahorros;2",
        ]
        resumen = _resumen(e)
        for parte, filas in (("series_pago_efectuado", "2"), ("series_pago_efectuado_defecto", "1"),
                             ("bancos_propios", "2")):
            f = _fila(resumen, empresa, parte)
            assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", filas, "", "")
    assert _lineas_pagos(caplog) == [
        texto for empresa in ("SGX", "SDC") for texto in (
            f"Series de pago efectuado {empresa} (NNM1, objeto 46): 101 Primaria (indicador 2026, "
            "bloqueada N), 102 Manual (indicador Default, bloqueada Y).",
            f"Serie por defecto de pago efectuado {empresa} (ONNM, objeto 46): 101.",
            f"Bancos propios {empresa} (DSC1, sin número de cuenta): 3 cuentas; banco y cuenta de mayor: "
            "BCO1=11100501, BCO2=11100502.",
        )
    ]
    revisar_fases(e.linea)


def test_serie_por_defecto_que_falla_no_tumba_las_series_ni_los_bancos(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", SERIES_DEFECTO))
    e.hana.texto_de_falla = "invalid column name 'DfltSeries'"
    _, fallos = _correr(e, ("SGX",))
    assert fallos == [("DIAGNOSTICO", "SGX series_pago_efectuado_defecto: Error ejecutando la consulta "
                                      "'SGX series_pago_efectuado_defecto'; revisa robot/logs/robot.log.")]
    resumen = _resumen(e)
    assert _fila(resumen, "SGX", "series_pago_efectuado_defecto")["error"].startswith("Error ejecutando")
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "series_pago_efectuado_defecto").exists()
    for parte in ("series_pago_efectuado", "bancos_propios", "produccion_fechas", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert [t.split(" (")[0] for t in _lineas_pagos(caplog)] == [
        "Series de pago efectuado SGX", "Bancos propios SGX",
    ]


def test_bancos_propios_inesperados_quedan_en_su_parte(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SGX"][BANCOS_PROPIOS][0]["cuentas"] = "no-es-numero"
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SGX bancos_propios")]
    assert _fila(_resumen(e), "SGX", "produccion_fecha_real")["error"] == ""
    assert not [t for t in _lineas_pagos(caplog) if t.startswith("Bancos propios")]


def _revisar_columnas(ruta: Path, columnas: list[str]) -> tuple[str, str]:
    texto = ruta.read_text(encoding="utf-8")
    codigo = _sin_comentarios(texto)
    afuera = re.search(r"\bSELECT\b(.*?)\bFROM\b", codigo, flags=re.DOTALL)
    assert afuera
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera.group(1)) == columnas
    assert not re.search(r"SELECT\s+\*", codigo)
    return texto, codigo


def test_series_de_pago_solo_traen_serie_nombre_indicador_y_bloqueo_del_objeto_46():
    _, codigo = _revisar_columnas(SQL_SERIES_PAGO, COLUMNAS_SERIES_PAGO)
    assert re.search(r'"ObjectCode"\s*=\s*\'46\'', codigo)
    assert re.findall(r'\bFROM\s+"(\w+)"', codigo) == ["NNM1"]
    texto, codigo = _revisar_columnas(SQL_SERIES_DEFECTO, COLUMNAS_SERIES_DEFECTO)
    assert re.search(r'"ObjectCode"\s*=\s*\'46\'', codigo)
    assert re.findall(r'\bFROM\s+"(\w+)"', codigo) == ["ONNM"]
    # ONNM no está en el catálogo de columnas (el robot no la leía): su columna se valida.
    assert "VALIDAR CON DATOS REALES" in texto.split("SELECT")[0]


def test_bancos_propios_no_nombran_el_numero_de_cuenta():
    texto, codigo = _revisar_columnas(SQL_BANCOS_PROPIOS, COLUMNAS_BANCOS_PROPIOS)
    for prohibida in PROHIBIDAS_BANCOS:
        assert not re.search(rf"\b{prohibida}\b", codigo), prohibida
    # Ni en los comentarios se nombra la columna del número, salvo para decir que no se lee.
    assert not re.search(r'"Account"', texto)


def test_series_de_pago_en_sqlite():
    """Series inventadas: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE "NNM1" ("ObjectCode" TEXT, "Series" INT, "SeriesName" TEXT, "Indicator" TEXT,
            "Locked" TEXT, "NextNumber" INT);
        CREATE TABLE "ONNM" ("ObjectCode" TEXT, "DfltSeries" INT, "AutoKey" INT);
    """)
    con.executemany('INSERT INTO "NNM1" VALUES (?, ?, ?, ?, ?, ?)', [
        ("46", 202, "Manual", "Default", "Y", 1), ("13", 7, "Factura", "2026", "N", 900),
        ("46", 201, "Primaria", "2026", "N", 55), ("24", 9, "PagoRec", "2026", "N", 10),
    ])
    con.executemany('INSERT INTO "ONNM" VALUES (?, ?, ?)', [("46", 201, 56), ("13", 7, 901)])
    assert con.execute(SQL_SERIES_PAGO.read_text(encoding="utf-8")).fetchall() == [
        (201, "Primaria", "2026", "N"), (202, "Manual", "Default", "Y"),
    ]
    assert con.execute(SQL_SERIES_DEFECTO.read_text(encoding="utf-8")).fetchall() == [(201,)]


def test_bancos_propios_en_sqlite_agrupan_sin_sacar_el_numero():
    """Bancos y cuentas inventados: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE "DSC1" ("BankCode" TEXT, "Account" TEXT, "GLAccount" TEXT, "Country" TEXT);
        CREATE TABLE "ODSC" ("BankCode" TEXT, "BankName" TEXT, "CountryCod" TEXT);
        CREATE TABLE "OACT" ("AcctCode" TEXT, "AcctName" TEXT);
    """)
    con.executemany('INSERT INTO "DSC1" VALUES (?, ?, ?, ?)', [
        ("B1", "num-1", "1110", "CO"), ("B1", "num-2", "1110", "CO"),   # dos cuentas, una de mayor
        ("B2", "num-3", "1120", "CO"),
        ("B3", "num-4", None, "CO"),                                     # sin cuenta de mayor
    ])
    con.executemany('INSERT INTO "ODSC" VALUES (?, ?, ?)', [
        ("B1", "Banco Uno", "CO"), ("B1", "Banco Uno de afuera", "US"),  # mismo código, otro país
        ("B2", "Banco Dos", "CO"),                                       # B3 sin fila en ODSC
    ])
    con.executemany('INSERT INTO "OACT" VALUES (?, ?)', [("1110", "Bancos uno"), ("1120", "Bancos dos")])
    filas = con.execute(SQL_BANCOS_PROPIOS.read_text(encoding="utf-8")).fetchall()
    assert filas == [
        ("B1", "Banco Uno", "1110", "Bancos uno", 2),
        ("B2", "Banco Dos", "1120", "Bancos dos", 1),
        ("B3", None, None, None, 1),
    ]
    assert not any(str(v).startswith("num-") for f in filas for v in f)



# --- ventas_vs_contabilidad: VENTAS neta frente al libro mayor (orden 20261204-bases-sap-037,
# punto A.5). Las dos empresas, solo sumas por mes y cuenta de ingreso.

VENTAS_VS_CONTABILIDAD = "diagnostico/ventas_vs_contabilidad"
SQL_VENTAS_VS_CONTABILIDAD = CONSULTAS / "ventas_vs_contabilidad.sql"
COLUMNAS_VENTAS_VS_CONTABILIDAD = [
    "mes", "cuenta", "nombre_cuenta", "clase", "neto", "neto_factura", "neto_nota_credito",
    "neto_asiento_manual", "neto_otros", "neto_por_fecha_documento", "ventas_neta_mes",
]
CONTEXTO_CONTABILIDAD = (
    "Crédito - Débito por RefDate de las cuentas de venta, devoluciones y otros ingresos operacionales; "
    "VENTAS neta por DocDate"
)
# Socios, documentos y terceros: ni se nombran en el código de la consulta.
PROHIBIDAS_CONTABILIDAD = ('"CardCode"', '"CardName"', '"LicTradNum"', '"DocNum"', '"ShortName"',
                           '"ContraAct"', '"LineMemo"', '"Ref1"', '"Ref2"', '"BaseRef"', '"Comments"')


def test_ventas_vs_contabilidad_en_las_dos_empresas_con_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=VENTAS_VS_CONTABILIDAD)] == ["todo"]
        datos = e.csv_dir / "_DIAGNOSTICO" / empresa / "ventas_vs_contabilidad" / "2026-10-26_0200.csv"
        assert datos.read_text(encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_VENTAS_VS_CONTABILIDAD),
            "2026-09;41350501;VENTAS;venta;1000.00;1000.00;0.00;0.00;0.00;1000.00;1000.00",
            "2026-10;41350501;VENTAS;venta;2000.00;2000.00;0.00;0.00;0.00;2000.00;1950.00",
            "2026-10;41750501;DEVOLUCIONES;devolucion;-100.00;0.00;-100.00;0.00;0.00;-100.00;1950.00",
            "2026-10;42100501;FINANCIEROS;no_operacional;7.00;0.00;0.00;0.00;7.00;7.00;1950.00",
        ]
        f = _fila(_resumen(e), empresa, "ventas_vs_contabilidad")
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "4", "", "")
    # Por empresa: totales de la ventana y los meses que se apartan más de 0,5 %; la cuenta
    # no operacional no entra en la comparación.
    assert _lineas_con(caplog, "Ventas frente a contabilidad") == [
        f"Ventas frente a contabilidad {empresa} ({CONTEXTO_CONTABILIDAD}): 2 meses; contabilidad=2900.00; "
        "ventas=2950.00; meses con más de 0,5 % de diferencia: 2026-10 (+2.63 %)."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_ventas_vs_contabilidad_que_falla_queda_en_su_parte_y_lo_demas_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", VENTAS_VS_CONTABILIDAD))
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [
        ("DIAGNOSTICO", "SGX ventas_vs_contabilidad"),
    ]
    resumen = _resumen(e)
    for parte in ("ventas_vs_reporte", "ciudad_envio", "bancos_propios", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_con(caplog, "Ventas frente a contabilidad")


def test_ventas_vs_contabilidad_sin_diferencias_lo_dice(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    for fila in e.hana.archivo["SGX"][VENTAS_VS_CONTABILIDAD]:
        if fila["mes"] == "2026-10":
            fila["ventas_neta_mes"] = Decimal("1902.00")  # +0,11 %: dentro del margen
    _, fallos = _correr(e, ("SGX",))
    assert fallos == []
    [linea] = _lineas_con(caplog, "Ventas frente a contabilidad")
    assert linea.endswith("contabilidad=2900.00; ventas=2902.00; meses con más de 0,5 % de diferencia: ninguno.")


def test_ventas_vs_contabilidad_solo_suma_por_mes_y_cuenta():
    texto = SQL_VENTAS_VS_CONTABILIDAD.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado
    for cuenta in ("4120", "4135", "4175", "4195", "4150"):
        assert cuenta in encabezado, cuenta
    codigo, afuera = _afuera(SQL_VENTAS_VS_CONTABILIDAD)
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == COLUMNAS_VENTAS_VS_CONTABILIDAD
    assert not re.search(r"SELECT\s+\*", codigo)
    for prohibida in PROHIBIDAS_CONTABILIDAD:
        assert prohibida not in codigo, prohibida
    # Fuera del mes y la cuenta (código, nombre y clase), cada columna es una suma.
    elementos = _elementos(afuera)
    assert all(e.startswith(("ROUND(SUM(", "ROUND(MAX(")) for e in elementos[4:]), elementos[4:]
    # Solo cuentas de ingreso (clase 4 del PUC) y el Total de ventas.sql para VENTAS neta.
    assert "LIKE '4%'" in codigo
    assert 'CASE WHEN X."TaxOnly" = \'Y\' THEN 0' in codigo


def test_ventas_vs_contabilidad_en_sqlite_suma_el_mayor_por_mes_cuenta_y_tipo():
    """Cuentas, documentos y asientos inventados: ningún valor viene de SAP."""
    con, hoy = _sqlite_con_fechas()
    h = hoy.isoformat()
    antes = (hoy.replace(day=1) - timedelta(days=1)).isoformat()  # último día del mes anterior
    viejo = (hoy - timedelta(days=500)).isoformat()
    con.executescript("""
        CREATE TABLE "OACT" ("AcctCode" TEXT, "AcctName" TEXT);
        CREATE TABLE "OINV" ("DocEntry" INT, "DocDate" TEXT, "DiscPrcnt" REAL);
        CREATE TABLE "ORIN" ("DocEntry" INT, "DocDate" TEXT, "DiscPrcnt" REAL);
        CREATE TABLE "INV1" ("DocEntry" INT, "LineTotal" REAL, "TaxOnly" TEXT);
        CREATE TABLE "RIN1" ("DocEntry" INT, "LineTotal" REAL, "TaxOnly" TEXT);
        CREATE TABLE "JDT1" ("TransId" INT, "Line_ID" INT, "Account" TEXT, "Debit" REAL, "Credit" REAL,
            "TransType" TEXT, "RefDate" TEXT, "CreatedBy" INT);
        INSERT INTO "OACT" VALUES ('41350501', 'VENTAS'), ('41750501', 'DEVOLUCIONES'),
            ('41950501', 'OTROS'), ('42100501', 'FINANCIEROS'), ('11050501', 'CAJA');
    """)
    con.executemany('INSERT INTO "OINV" VALUES (?, ?, ?)', [(1, h, 10), (2, antes, 0), (3, viejo, 0)])
    con.executemany('INSERT INTO "INV1" VALUES (?, ?, ?)', [
        (1, 1000, "N"), (1, 50, "Y"),  # la de solo impuesto vale 0 en VENTAS
        (2, 200, "N"), (3, 999, "N"),
    ])
    con.execute('INSERT INTO "ORIN" VALUES (1, ?, 0)', (antes,))  # mismo DocEntry que la factura 1
    con.execute('INSERT INTO "RIN1" VALUES (1, 100, \'N\')')
    con.executemany('INSERT INTO "JDT1" VALUES (?, ?, ?, ?, ?, ?, ?, ?)', [
        (1, 0, "41350501", 0, 900, "13", h, 1),
        (1, 1, "11050501", 900, 0, "13", h, 1),        # no es de ingreso: no sale
        (2, 0, "41350501", 0, 200, "13", h, 2),        # factura del mes anterior contabilizada este mes
        (3, 0, "41750501", 100, 0, "14", h, 1),        # nota crédito: su DocDate sale de ORIN, no de OINV
        (4, 0, "41950501", 0, 30, "30", h, None),      # asiento manual
        (5, 0, "42100501", 0, 5, "24", h, None),       # otro tipo
        (6, 0, "41350501", 0, 999, "13", viejo, 3),    # fuera de la ventana
    ])
    filas = con.execute(SQL_VENTAS_VS_CONTABILIDAD.read_text(encoding="utf-8")).fetchall()
    mes, mes_antes = h[:7], antes[:7]
    # mes, cuenta, nombre, clase, neto, factura, nota crédito, manual, otros, por fecha del documento,
    # VENTAS neta del mes
    assert filas == [
        (mes_antes, "41350501", "VENTAS", "venta", 0.0, 0.0, 0.0, 0.0, 0.0, 200.0, 100.0),
        (mes_antes, "41750501", "DEVOLUCIONES", "devolucion", 0.0, 0.0, 0.0, 0.0, 0.0, -100.0, 100.0),
        (mes, "41350501", "VENTAS", "venta", 1100.0, 1100.0, 0.0, 0.0, 0.0, 900.0, 900.0),
        (mes, "41750501", "DEVOLUCIONES", "devolucion", -100.0, 0.0, -100.0, 0.0, 0.0, 0.0, 900.0),
        (mes, "41950501", "OTROS", "otro_operacional", 30.0, 0.0, 0.0, 30.0, 0.0, 30.0, 900.0),
        (mes, "42100501", "FINANCIEROS", "no_operacional", 5.0, 0.0, 0.0, 0.0, 5.0, 5.0, 900.0),
    ]


# --- País de origen de los artículos (orden 20261209-bases-sap-044, pedido panel-003) -------
# Cuántos artículos activos de OITM tienen país de origen (CountryOrg) y cuántos países distintos
# hay. Solo conteos, en las dos empresas: ningún código ni nombre de artículo.

PAIS_ORIGEN = "diagnostico/pais_origen"
SQL_PAIS_ORIGEN = CONSULTAS / "pais_origen.sql"
COLUMNAS_PAIS_ORIGEN = ["articulos_activos", "con_pais", "sin_pais", "paises_distintos"]


def test_pais_origen_en_las_dos_empresas_con_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=PAIS_ORIGEN)] == ["todo"]
        datos = e.csv_dir / "_DIAGNOSTICO" / empresa / "pais_origen" / "2026-10-26_0200.csv"
        assert datos.read_text(encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_PAIS_ORIGEN), "120;90;30;7"]
        f = _fila(_resumen(e), empresa, "pais_origen")
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "1", "", "")
    assert _lineas_con(caplog, "País de origen") == [
        f"País de origen {empresa} (artículos activos de OITM, CountryOrg): articulos_activos=120, "
        "con_pais=90, sin_pais=30, paises_distintos=7."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_pais_origen_que_falla_queda_en_su_parte_y_lo_demas_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SGX"][PAIS_ORIGEN][0]["con_pais"] = "no-es-numero"
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SGX pais_origen")]
    resumen = _resumen(e)
    for parte in ("bancos_propios", "ciudad_envio", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_con(caplog, "País de origen")


def test_pais_origen_solo_cuenta_articulos_activos():
    texto = SQL_PAIS_ORIGEN.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado and "CountryOrg" in encabezado
    codigo, afuera = _afuera(SQL_PAIS_ORIGEN)
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == COLUMNAS_PAIS_ORIGEN
    assert not re.search(r"SELECT\s+\*", codigo)
    # Cada columna es un conteo: ningún código, nombre ni país sale como valor.
    assert all(e.startswith("COUNT(") for e in _elementos(afuera)), _elementos(afuera)
    for prohibida in ('"ItemCode"', '"ItemName"', '"FrgnName"', "GROUP BY"):
        assert prohibida not in codigo, prohibida
    # Activo como en MAESTROS (articulos.sql): ni validFor = 'N' ni frozenFor = 'Y'.
    assert '"validFor"' in codigo and '"frozenFor"' in codigo


def test_pais_origen_en_sqlite_cuenta_con_y_sin_pais_y_los_distintos():
    """Artículos inventados: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.execute('CREATE TABLE "OITM" ("ItemCode" TEXT, "validFor" TEXT, "frozenFor" TEXT, "CountryOrg" TEXT)')
    con.executemany('INSERT INTO "OITM" VALUES (?, ?, ?, ?)', [
        ("A1", "Y", "N", "CO"),
        ("A2", "Y", "N", "CN"),
        ("A3", "Y", "N", " CO "),   # el mismo país con espacios
        ("A4", "Y", "N", "  "),     # vacío: sin país
        ("A5", "Y", "N", None),     # sin país
        ("A6", None, None, "US"),   # sin marcas: activo, como en articulos.sql
        ("A7", "N", "N", "DE"),     # inactivo: no cuenta
        ("A8", "Y", "Y", "IT"),     # congelado: no cuenta
    ])
    filas = con.execute(SQL_PAIS_ORIGEN.read_text(encoding="utf-8")).fetchall()
    assert filas == [(6, 4, 2, 3)]  # CO, CN y US


def test_pais_origen_en_sqlite_sin_articulos_da_ceros():
    con = sqlite3.connect(":memory:")
    con.execute('CREATE TABLE "OITM" ("ItemCode" TEXT, "validFor" TEXT, "frozenFor" TEXT, "CountryOrg" TEXT)')
    assert con.execute(SQL_PAIS_ORIGEN.read_text(encoding="utf-8")).fetchall() == [(0, 0, 0, 0)]


# --- Entregas y unidades de D1 (orden 20261211-bases-sap-050, pregunta panel-002) -------------
# Las series de las entregas de Derivados desde 2025-01, cuántas son base de facturas de D1 y
# cuántos números de entrega se repiten entre series; y los textos de unitMsr de las líneas de D1.
# Solo conteos, textos de unidad y nombres de serie: ningún número de documento ni monto.

ENTREGAS_SERIES = "diagnostico/entregas_series"
ENTREGAS_REPETIDAS = "diagnostico/entregas_repetidas"
UNIDADES_D1 = "diagnostico/unidades_d1"
SQL_ENTREGAS_SERIES = CONSULTAS / "entregas_series.sql"
SQL_ENTREGAS_REPETIDAS = CONSULTAS / "entregas_repetidas.sql"
SQL_UNIDADES_D1 = CONSULTAS / "unidades_d1.sql"
SQL_D1 = (SQL_ENTREGAS_SERIES, SQL_ENTREGAS_REPETIDAS, SQL_UNIDADES_D1)


def _csv_d1(e, empresa: str, parte: str) -> list[str]:
    ruta = e.csv_dir / "_DIAGNOSTICO" / empresa / parte / "2026-10-26_0200.csv"
    return ruta.read_text(encoding="utf-8-sig").splitlines()


def test_entregas_solo_en_sdc_y_unidades_en_las_dos_con_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    assert _csv_d1(e, "SDC", "entregas_series") == [
        "serie;nombre_serie;entregas;entregas_d1", "25;Primaria;340;30", "77;;12;2"]
    assert _csv_d1(e, "SDC", "entregas_repetidas") == ["alcance;numeros_repetidos", "todas;5", "d1;1"]
    for empresa in ("SGX", "SDC"):
        assert _csv_d1(e, empresa, "unidades_d1") == ["unidad_medida;lineas", "Caja;80", "UND;15", ";2"]
        assert [x.tipo for x in e.hana.de(empresa, parte=UNIDADES_D1)] == ["todo"]
        f = _fila(_resumen(e), empresa, "unidades_d1")
        assert (f["conjunto"], f["filas"], f["error"]) == ("DIAGNOSTICO", "3", "")
    # Las «mulas» de D1 son de Derivados: Segurex no consulta las entregas.
    assert not e.hana.de("SGX", parte=ENTREGAS_SERIES) and not e.hana.de("SGX", parte=ENTREGAS_REPETIDAS)
    assert not (e.csv_dir / "_DIAGNOSTICO" / "SGX" / "entregas_series").exists()
    assert _lineas_con(caplog, "Entregas") == [
        "Entregas SDC (ODLN no canceladas; por serie, entregas desde 2025-01-01 por su fecha / de D1 = CN1046AS, "
        "base de sus facturas desde 2025-01-01): 2 series, 352 entregas, 32 de D1 "
        "(serie 25 Primaria=340/30, serie 77 sin nombre=12/2); "
        "números repetidos entre series: todas=5, d1=1."
    ]
    assert _lineas_con(caplog, "Unidades de medida de D1") == [
        f"Unidades de medida de D1 {empresa} (CN1046AS, unitMsr de facturas y notas crédito desde 2025-01-01): "
        "3 textos, 97 líneas ('Caja'=80, 'UND'=15, ''=2)."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_las_consultas_de_d1_corren_con_el_socio_y_la_fecha_de_diagnostico(escenario, monkeypatch):
    e = escenario
    _, fallos = _correr(e, ("SDC",))
    assert fallos == []
    for parte, veces in ((ENTREGAS_SERIES, 1), (ENTREGAS_REPETIDAS, 1), (UNIDADES_D1, 2)):
        [x] = e.hana.de("SDC", parte=parte)
        assert x.params == ()
        assert x.sql.count("'CN1046AS'  -- @socio_d1") == veces
        assert "'2025-01-01'  -- @desde_d1" in x.sql


def test_sql_d1_cambia_los_literales_marcados_por_las_constantes(monkeypatch):
    monkeypatch.setattr(diagnostico, "SOCIO_D1", "CN9999XX")
    monkeypatch.setattr(diagnostico, "DESDE_D1", date(2026, 3, 1))
    for ruta in SQL_D1:
        texto = ruta.read_text(encoding="utf-8")
        cambiado = diagnostico.sql_d1(texto)
        assert "CN1046AS" not in cambiado and "'2025-01-01'" not in cambiado
        marcados = {m: len(re.findall(rf"'[^'\n]*'[ \t]*--[ \t]*@{m}", texto)) for m in ("socio_d1", "desde_d1")}
        assert cambiado.count("'CN9999XX'") == marcados["socio_d1"] > 0
        assert cambiado.count("'2026-03-01'") == marcados["desde_d1"] > 0


def test_sql_d1_sin_marcadores_falla(monkeypatch):
    with pytest.raises(ValueError, match="marcadores"):
        diagnostico.sql_d1('SELECT 1 AS "x" FROM "OINV" WHERE "CardCode" = \'CN1046AS\'')
    monkeypatch.setattr(diagnostico, "SOCIO_D1", "CN' OR '1'='1")
    with pytest.raises(ValueError, match="código de socio"):
        diagnostico.sql_d1(SQL_UNIDADES_D1.read_text(encoding="utf-8"))


def test_las_consultas_de_d1_traen_los_valores_de_diagnostico():
    # Para el Query Manager el SQL trae los literales; deben ser los mismos de diagnostico.py.
    for ruta in SQL_D1:
        texto = ruta.read_text(encoding="utf-8")
        socios = re.findall(r"'([^'\n]*)'[ \t]*--[ \t]*@socio_d1", texto)
        fechas = re.findall(r"'([^'\n]*)'[ \t]*--[ \t]*@desde_d1", texto)
        assert socios and set(socios) == {diagnostico.SOCIO_D1}, ruta.name
        assert fechas and set(fechas) == {diagnostico.DESDE_D1.isoformat()}, ruta.name


def test_sin_lineas_de_d1_escribe_el_csv_vacio_y_lo_dice(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SGX"][UNIDADES_D1] = []
    _, fallos = _correr(e, ("SGX",))
    assert fallos == []
    assert _csv_d1(e, "SGX", "unidades_d1") == ["unidad_medida;lineas"]
    assert _fila(_resumen(e), "SGX", "unidades_d1")["filas"] == "0"
    assert _lineas_con(caplog, "Unidades de medida de D1") == [
        "Unidades de medida de D1 SGX (CN1046AS, facturas y notas crédito desde 2025-01-01): sin líneas de D1."
    ]


def test_sin_fila_de_un_alcance_lo_muestra_en_cero(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SDC"][ENTREGAS_REPETIDAS] = [{"alcance": "todas", "numeros_repetidos": 3}]
    _, fallos = _correr(e, ("SDC",))
    assert fallos == []
    [linea] = _lineas_con(caplog, "Entregas")
    assert linea.endswith("números repetidos entre series: todas=3, d1=0.")


def test_entregas_que_fallan_quedan_en_su_parte_y_lo_demas_sigue(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SDC"][ENTREGAS_SERIES][0]["entregas"] = "no-es-numero"
    _, fallos = _correr(e, ("SDC",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SDC entregas_series")]
    resumen = _resumen(e)
    for parte in ("entregas_repetidas", "unidades_d1", "pais_origen"):
        assert _fila(resumen, "SDC", parte)["error"] == ""
    # La línea del log sale solo con lo que sí se leyó.
    [linea] = _lineas_con(caplog, "Entregas")
    assert "series," not in linea and "todas=5, d1=1" in linea


@pytest.mark.parametrize("ruta", SQL_D1, ids=lambda r: r.name)
def test_las_consultas_de_d1_solo_traen_conteos_textos_de_unidad_y_series(ruta):
    texto = ruta.read_text(encoding="utf-8")
    codigo, afuera = _afuera(ruta)
    assert not re.search(r"SELECT\s+(\w+\s*\.\s*)?\*", codigo)
    columnas = {
        "entregas_series.sql": ["serie", "nombre_serie", "entregas", "entregas_d1"],
        "entregas_repetidas.sql": ["alcance", "numeros_repetidos"],
        "unidades_d1.sql": ["unidad_medida", "lineas"],
    }[ruta.name]
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == columnas
    # Ni montos, ni artículos, ni nombres de socio: el SELECT de afuera no los trae.
    for prohibida in ('"LineTotal"', '"DocTotal"', '"Price"', '"ItemCode"', '"Dscription"', '"CardName"',
                      '"Quantity"', '"BaseRef"'):
        assert prohibida not in codigo, prohibida
    # El número de entrega solo agrupa: nunca sale en el SELECT de afuera.
    assert '"DocNum"' not in afuera
    assert "-- @socio_d1" in texto and "-- @desde_d1" in texto


# Tablas mínimas para correr las consultas de D1 en SQLite, con datos inventados.
_TABLAS_D1 = {
    "ODLN": ('"DocEntry" INTEGER', '"DocNum" INTEGER', '"Series" INTEGER', '"DocDate" TEXT', '"CANCELED" TEXT'),
    "NNM1": ('"Series" INTEGER', '"SeriesName" TEXT', '"ObjectCode" TEXT'),
    "OINV": ('"DocEntry" INTEGER', '"CardCode" TEXT', '"DocDate" TEXT', '"CANCELED" TEXT'),
    "INV1": ('"DocEntry" INTEGER', '"BaseType" INTEGER', '"BaseEntry" INTEGER', '"unitMsr" TEXT'),
    "ORIN": ('"DocEntry" INTEGER', '"CardCode" TEXT', '"DocDate" TEXT', '"CANCELED" TEXT'),
    "RIN1": ('"DocEntry" INTEGER', '"unitMsr" TEXT'),
}


def _sqlite_d1() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    for tabla, columnas in _TABLAS_D1.items():
        con.execute(f'CREATE TABLE "{tabla}" ({", ".join(columnas)})')
    con.executemany('INSERT INTO "NNM1" VALUES (?, ?, ?)', [
        (10, "Primaria", "15"), (20, "Bodega 2", "15"), (10, "Facturas", "13"),  # la 13 no es de entregas
    ])
    con.executemany('INSERT INTO "ODLN" VALUES (?, ?, ?, ?, ?)', [
        (1, 100, 10, "2025-02-01", "N"),  # D1
        (2, 100, 20, "2025-02-02", "N"),  # D1, mismo DocNum en otra serie
        (3, 101, 10, "2025-03-01", "N"),  # de otro cliente
        (4, 101, 20, "2025-03-02", "N"),  # de otro cliente, 101 repetido solo en 'todas'
        (5, 102, 30, "2025-04-01", "N"),  # serie sin nombre en NNM1, D1
        (6, 103, 10, "2025-05-01", "Y"),  # cancelada: no cuenta
        (7, 100, 30, "2024-12-31", "N"),  # antes de la ventana y no es de D1: no cuenta
        (8, 102, 10, "2024-12-20", "N"),  # antes de la ventana, pero facturada por D1 en 2025
    ])
    con.executemany('INSERT INTO "OINV" VALUES (?, ?, ?, ?)', [
        (50, "CN1046AS", "2025-02-05", "N"),
        (51, "CN1046AS", "2025-04-05", "N"),
        (52, "C0001", "2025-03-05", "N"),
        (53, "CN1046AS", "2025-05-05", "Y"),  # cancelada
        (54, "CN1046AS", "2024-12-30", "N"),  # antes de la ventana
        (55, "CN1046AS", "2025-01-10", "N"),  # en la ventana: factura la entrega 8, de 2024
    ])
    con.executemany('INSERT INTO "INV1" VALUES (?, ?, ?, ?)', [
        (50, 15, 1, "Caja"), (50, 15, 2, "Caja"), (50, 15, 2, "UND"),  # dos líneas de la entrega 2
        (51, 15, 5, None),
        (52, 15, 3, "Caja"), (52, 15, 4, "Caja"),
        (53, 15, 3, "Caja"),  # factura cancelada: la entrega 3 no es de D1
        (54, 15, 4, "Bulto"),  # factura de D1 de 2024: la entrega 4 no es de D1
        (55, 15, 8, "Caja"),
    ])
    con.executemany('INSERT INTO "ORIN" VALUES (?, ?, ?, ?)', [
        (70, "CN1046AS", "2025-06-01", "N"), (71, "C0001", "2025-06-01", "N"),
    ])
    con.executemany('INSERT INTO "RIN1" VALUES (?, ?)', [(70, "UND"), (71, "Caja")])
    return con


def _correr_sqlite(con: sqlite3.Connection, ruta: Path) -> list[tuple]:
    return con.execute(diagnostico.sql_d1(ruta.read_text(encoding="utf-8"))).fetchall()


def test_entregas_series_en_sqlite_cuenta_por_serie_y_las_de_d1():
    filas = _correr_sqlite(_sqlite_d1(), SQL_ENTREGAS_SERIES)
    # La serie 10 tiene 2 entregas de la ventana (1 y 3) y 2 de D1 (1 y la 8, de 2024 facturada en 2025).


def test_entregas_repetidas_en_sqlite_cuenta_los_numeros_en_mas_de_una_serie():
    filas = _correr_sqlite(_sqlite_d1(), SQL_ENTREGAS_REPETIDAS)
    # Todas (por fecha de la entrega): 100 y 101. De D1 (por fecha de la factura): 100 y 102 (la 8).


def test_unidades_d1_en_sqlite_cuenta_las_lineas_por_texto_con_las_notas_credito():
    filas = _correr_sqlite(_sqlite_d1(), SQL_UNIDADES_D1)
    assert filas == [("Caja", 3), ("UND", 2), (None, 1)]


def test_unidades_d1_en_sqlite_sin_lineas_de_d1_no_trae_filas():
    con = _sqlite_d1()
    con.execute('DELETE FROM "OINV" WHERE "CardCode" = \'CN1046AS\'')
    con.execute('DELETE FROM "ORIN" WHERE "CardCode" = \'CN1046AS\'')
    assert _correr_sqlite(con, SQL_UNIDADES_D1) == []


# --- Correos de los proveedores (orden 20261211-bases-sap-052, tarea TB-01) -------------------
# Cuántos proveedores tienen correo en OCRD.E_Mail o en el contacto por defecto (OCPR.E_MailL),
# para el maestro de beneficiarios de Tesorería. Solo conteos, en las dos empresas.

CORREOS = "diagnostico/correos_proveedores"
SQL_CORREOS = CONSULTAS / "correos_proveedores.sql"
COLUMNAS_CORREOS = ["alcance", "proveedores", "con_correo", "con_correo_valido", "con_varios",
                    "solo_contacto", "con_correo_fe", "sin_ninguno"]
CONTEXTO_CORREOS = ("proveedores sin EM; OCRD.E_Mail y, si está vacío, el E_MailL del contacto por defecto; "
                    "con_correo_fe = U_HBT_MailRecep_FE, solo para comparar")


def test_correos_proveedores_en_las_dos_empresas_con_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=CORREOS)] == ["todo"]
        datos = e.csv_dir / "_DIAGNOSTICO" / empresa / "correos_proveedores" / "2026-10-26_0200.csv"
        assert datos.read_text(encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_CORREOS), "todos;40;30;27;3;4;25;6", "activos;32;26;24;2;3;22;3"]
        f = _fila(_resumen(e), empresa, "correos_proveedores")
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "2", "", "")
    assert _lineas_con(caplog, "Correos de proveedores") == [
        f"Correos de proveedores {empresa} ({CONTEXTO_CORREOS}): "
        "todos: proveedores=40, con_correo=30, con_correo_valido=27, con_varios=3, solo_contacto=4, "
        "con_correo_fe=25, sin_ninguno=6; "
        "activos: proveedores=32, con_correo=26, con_correo_valido=24, con_varios=2, solo_contacto=3, "
        "con_correo_fe=22, sin_ninguno=3."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_correos_proveedores_sin_el_campo_de_fe_sale_con_null_y_lo_dice_el_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.campos_que_faltan[("SGX", CORREOS)] = {"U_HBT_MailRecep_FE"}
    _, fallos = _correr(e)
    assert fallos == []
    # SGX: la consulta tal cual falla y se repite sin el campo; SDC lo tiene y corre una vez.
    sgx = e.hana.de("SGX", parte=CORREOS)
    assert len(sgx) == 2
    assert '"U_HBT_MailRecep_FE"' in sgx[0].sql
    assert '"U_HBT_MailRecep_FE"' not in re.sub(r"--[^\n]*", "", sgx[1].sql)
    assert len(e.hana.de("SDC", parte=CORREOS)) == 1
    datos = e.csv_dir / "_DIAGNOSTICO" / "SGX" / "correos_proveedores" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines() == [
        ";".join(COLUMNAS_CORREOS), "todos;40;30;27;3;4;;6", "activos;32;26;24;2;3;;3"]
    assert _fila(_resumen(e), "SGX", "correos_proveedores")["error"] == ""
    [sgx_linea, sdc_linea] = [t for t in _lineas_con(caplog, "Correos de proveedores") if "(proveedores sin EM;" in t]
    assert "con_correo_fe=null" in sgx_linea and "con_correo_fe=null" not in sdc_linea
    [aviso] = _lineas_con(caplog, "Correos de proveedores SGX: no se pudo leer U_HBT_MailRecep_FE")
    assert "con_correo_fe=null" in aviso and "invalid column name" in aviso
    revisar_fases(e.linea)


def test_correos_proveedores_que_falla_tambien_sin_el_campo_queda_en_su_parte(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", CORREOS))
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SGX correos_proveedores")]
    assert len(e.hana.de("SGX", parte=CORREOS)) == 2
    resumen = _resumen(e)
    assert _fila(resumen, "SGX", "correos_proveedores")["filas"] == ""
    for parte in ("pais_origen", "unidades_d1", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_con(caplog, "Correos de proveedores")


def test_correos_proveedores_con_un_conteo_que_no_es_numero_queda_en_su_parte(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SDC"][CORREOS][0]["con_varios"] = "no-es-numero"
    _, fallos = _correr(e, ("SDC",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SDC correos_proveedores")]
    # Un dato malo no es un campo que falta: no se repite la consulta.
    assert len(e.hana.de("SDC", parte=CORREOS)) == 1
    assert not _lineas_con(caplog, "Correos de proveedores")


def test_correos_proveedores_solo_trae_conteos():
    texto = SQL_CORREOS.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado
    for nombre in ("E_Mail", "E_MailL", "CntctPrsn", "U_HBT_MailRecep_FE", "activos"):
        assert nombre in encabezado, nombre
    codigo, afuera = _afuera(SQL_CORREOS)
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == COLUMNAS_CORREOS
    assert not re.search(r"SELECT\s+(\w+\s*\.\s*)?\*", codigo)
    # Salvo el alcance, cada columna es un conteo: ningún correo, nombre ni código sale como valor.
    [alcance, *conteos] = _elementos(afuera)
    assert alcance == 'A."alcance" AS "alcance"'
    assert all(c.startswith("COUNT(") for c in conteos), conteos
    # Proveedores sin los empleados (EM), y el contacto por defecto por CardCode y CntctPrsn.
    assert "\"CardType\" = 'S'" in codigo and "NOT LIKE 'EM%'" in codigo
    assert '"OCPR"' in codigo and '"CntctPrsn"' in codigo
    for prohibida in ('"CardName"', '"Phone1"', '"LicTradNum"'):
        assert prohibida not in codigo, prohibida
    # Una sola línea marcada, la de con_correo_fe, y es la única que nombra el campo de FE.
    marcadas = [linea for linea in texto.splitlines() if re.search(r"--\s*@correo_fe\b", linea)]
    assert len(marcadas) == 1 and 'AS "con_correo_fe"' in marcadas[0]
    assert [linea for linea in codigo.splitlines() if "U_HBT_MailRecep_FE" in linea] == [
        re.sub(r"--[^\n]*", "", marcadas[0])]


def test_sql_sin_correo_fe_cambia_la_columna_marcada_por_null():
    texto = SQL_CORREOS.read_text(encoding="utf-8")
    sin_fe = diagnostico.sql_sin_correo_fe(texto)
    assert "U_HBT_MailRecep_FE" not in re.sub(r"--[^\n]*", "", sin_fe)
    assert re.search(r'^\s*NULL\s+AS\s+"con_correo_fe",\s*--\s*@correo_fe\b', sin_fe, re.M)
    # Lo demás queda igual.
    assert [l for l in sin_fe.splitlines() if "@correo_fe" not in l] == [
        l for l in texto.splitlines() if "@correo_fe" not in l]


def test_sql_sin_correo_fe_falla_sin_la_marca():
    with pytest.raises(ValueError):
        diagnostico.sql_sin_correo_fe('SELECT COUNT(*) AS "proveedores" FROM "OCRD" T0')


def _sqlite_correos(con_campo_fe: bool = True) -> sqlite3.Connection:
    """Proveedores, correos y contactos inventados: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.execute('CREATE TABLE "DUMMY" ("DUMMY" TEXT)')
    con.execute("INSERT INTO \"DUMMY\" VALUES ('X')")
    fe = ', "U_HBT_MailRecep_FE" TEXT' if con_campo_fe else ""
    con.execute(f'CREATE TABLE "OCRD" ("CardCode" TEXT, "CardType" TEXT, "validFor" TEXT, "frozenFor" TEXT, '
                f'"E_Mail" TEXT, "CntctPrsn" TEXT{fe})')
    con.execute('CREATE TABLE "OCPR" ("CardCode" TEXT, "Name" TEXT, "E_MailL" TEXT)')
    proveedores = [
        # CardCode, CardType, validFor, frozenFor, E_Mail, CntctPrsn, FE
        ("PN1", "S", "Y", "N", "a@b.co", "Ana", "fe@b.co"),         # válido
        ("PN2", "S", "Y", "N", " x@y.com ", None, None),            # válido con espacios
        ("PN3", "S", "Y", "N", "a@b.co;c@d.co", "Luis", "  "),      # varios: no válido
        ("PN4", "S", "Y", "N", "a@b.co, c@d.co", None, None),       # varios con coma
        ("PN5", "S", "Y", "N", "sin-arroba", None, "fe@x.co"),      # con correo, no válido
        ("PN6", "S", "Y", "N", "a@bco", None, None),                # sin punto después de la @
        ("PN7", "S", "Y", "N", "   ", "Eva", None),                 # vacío: solo contacto
        ("PN8", "S", "Y", "N", None, "Eva", None),                  # contacto con correo vacío: ninguno
        ("PI1", "S", "N", "N", None, "Pía", "fe@z.co"),              # inactivo, solo contacto
        ("PI2", "S", "Y", "Y", None, "Otro", None),                 # congelado, contacto que no existe
        ("PI3", "S", None, None, None, None, None),                 # sin marcas: activo, ninguno
        ("EM1", "S", "Y", "N", "e@m.co", None, None),               # empleado: no cuenta
        ("C1", "C", "Y", "N", "c@l.co", None, None),                # cliente: no cuenta
    ]
    columnas = 7 if con_campo_fe else 6
    con.executemany(f'INSERT INTO "OCRD" VALUES ({", ".join("?" * columnas)})',
                    [p[:columnas] for p in proveedores])
    con.executemany('INSERT INTO "OCPR" VALUES (?, ?, ?)', [
        ("PN1", "Ana", "ana@b.co"),
        ("PN7", "Eva", "eva@b.co"),
        ("PN7", "Eva", "eva2@b.co"),   # nombre repetido: el proveedor cuenta una vez
        ("PN7", "Otra", "otra@b.co"),  # no es el contacto por defecto
        ("PN8", "Eva", "  "),
        ("PN8", "Otra", "otra@b.co"),  # no es el contacto por defecto
        ("PI1", "Pía", "pia@b.co"),
        ("PN2", "Ana", "ana@b.co"),    # PN2 no tiene contacto por defecto
    ])
    return con


def test_correos_proveedores_en_sqlite_cuenta_cada_caso_por_alcance():
    filas = _sqlite_correos().execute(SQL_CORREOS.read_text(encoding="utf-8")).fetchall()
    assert filas == [
        # alcance, proveedores, con_correo, valido, varios, solo_contacto, fe, sin_ninguno
        ("todos", 11, 6, 2, 2, 2, 3, 3),
        ("activos", 9, 6, 2, 2, 1, 2, 2),
    ]


def test_correos_proveedores_en_sqlite_sin_el_campo_de_fe_da_null():
    sql = diagnostico.sql_sin_correo_fe(SQL_CORREOS.read_text(encoding="utf-8"))
    filas = _sqlite_correos(con_campo_fe=False).execute(sql).fetchall()
    assert filas == [("todos", 11, 6, 2, 2, 2, None, 3), ("activos", 9, 6, 2, 2, 1, None, 2)]


def test_correos_proveedores_en_sqlite_sin_proveedores_da_las_dos_filas_en_cero():
    con = _sqlite_correos()
    con.execute('DELETE FROM "OCRD"')
    assert con.execute(SQL_CORREOS.read_text(encoding="utf-8")).fetchall() == [
        ("todos", 0, 0, 0, 0, 0, 0, 0), ("activos", 0, 0, 0, 0, 0, 0, 0)]


# --- Pagos efectuados (orden 20261214-bases-sap-053, pregunta tesoreria-013) ------------------
# Cómo se registran los pagos efectuados de los últimos 182 días: por DocType, cruce con facturas,
# medio de pago y cuenta de mayor de la transferencia, con una muestra sin datos del tercero.

PAGOS = "diagnostico/pagos_efectuados"
SQL_PAGOS = CONSULTAS / "pagos_efectuados.sql"
COLUMNAS_PAGOS = ["seccion", "clave", "pagos", "total"]
CSV_PAGOS = [
    "seccion;clave;pagos;total",
    "doc_type;A;4;2000000", "doc_type;C;1;50000", "doc_type;S;20;90000000",
    "cruce;a_cuenta;3;1500000", "cruce;con_facturas;16;87000000", "cruce;solo_otras_lineas;1;1500000",
    "cruce;mixto;2;8000000",
    "medio;cheque;1;500000", "medio;transferencia;24;91550000",
    "cuenta_transferencia;11100505|A;4;2000000", "cuenta_transferencia;11100505|S;15;80000000",
    "cuenta_transferencia;11200510|S;5;9550000",
    "muestra;a_cuenta|1201|2026-10-20|S|N;1;", "muestra;con_facturas|1205|2026-10-25|S|Y;1;",
]


def test_pagos_efectuados_en_las_dos_empresas_con_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=PAGOS)] == ["todo"]
        datos = e.csv_dir / "_DIAGNOSTICO" / empresa / "pagos_efectuados" / "2026-10-26_0200.csv"
        assert datos.read_text(encoding="utf-8-sig").splitlines() == CSV_PAGOS
        f = _fila(_resumen(e), empresa, "pagos_efectuados")
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "14", "", "")
    # Solo conteos: ni sumas, ni cuentas de mayor, ni la muestra.
    assert _lineas_con(caplog, "Pagos efectuados") == [
        f"Pagos efectuados {empresa} (OVPM no cancelados con DocDate de los últimos 182 días; solo conteos, "
        "las sumas quedan en el CSV): por DocType: A=4, C=1, S=20; cruce de los S: con_facturas=16, "
        "solo_otras_lineas=1, a_cuenta=3, mixto=2; por medio: transferencia=24, efectivo=0, cheque=1, "
        "tarjeta=0; cuentas de transferencia: 3; muestra: 2 pagos."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_pagos_efectuados_sin_pagos_escribe_el_csv_vacio_y_lo_dice(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SDC"][PAGOS] = []
    _, fallos = _correr(e, ("SDC",))
    assert fallos == []
    datos = e.csv_dir / "_DIAGNOSTICO" / "SDC" / "pagos_efectuados" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines() == ["seccion;clave;pagos;total"]
    assert _lineas_con(caplog, "Pagos efectuados") == [
        "Pagos efectuados SDC (OVPM no cancelados con DocDate de los últimos 182 días; solo conteos, las sumas "
        "quedan en el CSV): por DocType: ninguno; cruce de los S: con_facturas=0, solo_otras_lineas=0, "
        "a_cuenta=0, mixto=0; por medio: transferencia=0, efectivo=0, cheque=0, tarjeta=0; cuentas de "
        "transferencia: 0; muestra: 0 pagos."]


@pytest.mark.parametrize("columna, valor", [("pagos", "no-es-numero"), ("total", "no-es-numero"),
                                            ("seccion", "otra")])
def test_pagos_efectuados_inesperados_quedan_en_su_parte_y_lo_demas_sigue(escenario, caplog, columna, valor):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SGX"][PAGOS][0][columna] = valor
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SGX pagos_efectuados")]
    resumen = _resumen(e)
    for parte in ("correos_proveedores", "unidades_d1", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_con(caplog, "Pagos efectuados")


def test_pagos_efectuados_que_falla_queda_en_su_parte(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SDC", PAGOS))
    _, fallos = _correr(e, ("SDC",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SDC pagos_efectuados")]
    assert _fila(_resumen(e), "SDC", "pagos_efectuados")["filas"] == ""
    assert not _lineas_con(caplog, "Pagos efectuados")


def test_pagos_efectuados_solo_trae_conteos_sumas_y_la_muestra_sin_datos_del_tercero():
    texto = SQL_PAGOS.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON EL CATÁLOGO" in encabezado and "VPM2" in encabezado
    assert "VALIDAR CON DATOS REALES" in encabezado and "DocTotal" in encabezado
    codigo, afuera = _afuera(SQL_PAGOS)
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == COLUMNAS_PAGOS
    assert _elementos(afuera) == [
        'X."seccion" AS "seccion"', 'X."clave" AS "clave"', 'COUNT(X."DocEntry") AS "pagos"',
        'CAST(ROUND(SUM(X."importe"), 0) AS BIGINT) AS "total"']
    assert not re.search(r"SELECT\s+(\w+\s*\.\s*)?\*", codigo)
    assert "?" not in codigo
    # Solo las columnas de OVPM de la orden (las del catálogo) y DocNum e InvType de VPM2.
    assert set(re.findall(r'T0\."(\w+)"', codigo)) == {
        "DocEntry", "DocNum", "DocType", "Canceled", "DocDate", "CashSum", "CreditSum", "CheckSum",
        "TrsfrAcct", "TrsfrSum", "PayNoDoc", "NoDocSum"}
    assert set(re.findall(r'\bV\."(\w+)"', codigo)) == {"DocNum", "InvType"}
    for prohibida in ('"CardCode"', '"CardName"', '"LicTradNum"', '"Comments"', '"CounterRef"', '"Ref1"',
                      '"Ref2"', '"JrnlMemo"', '"Address"', '"BankAcct"', '"BnkAccount"', '"CheckAcct"'):
        assert prohibida not in codigo, prohibida
    # La ventana: no cancelados, de los últimos DIAS_PAGOS días hasta hoy.
    assert "T0.\"Canceled\" = 'N'" in codigo
    assert f"ADD_DAYS(CURRENT_DATE, -{diagnostico.DIAS_PAGOS})" in codigo
    assert 'T0."DocDate" <= CURRENT_DATE' in codigo


def _sqlite_pagos() -> tuple[sqlite3.Connection, date]:
    """Pagos y líneas inventados: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.create_function("ADD_DAYS", 2, lambda d, n: (date.fromisoformat(d) + timedelta(days=n)).isoformat())
    con.create_function("TO_VARCHAR", 2, lambda d, formato: d[:10])
    con.execute('CREATE TABLE "DUMMY" ("DUMMY" TEXT)')
    con.execute("INSERT INTO \"DUMMY\" VALUES ('X')")
    con.execute('CREATE TABLE "OVPM" ("DocEntry" INT, "DocNum" INT, "DocType" TEXT, "Canceled" TEXT, '
                '"DocDate" TEXT, "CashSum" NUMERIC, "CreditSum" NUMERIC, "CheckSum" NUMERIC, '
                '"TrsfrAcct" TEXT, "TrsfrSum" NUMERIC, "PayNoDoc" TEXT, "NoDocSum" NUMERIC)')
    con.execute('CREATE TABLE "VPM2" ("DocNum" INT, "InvType" TEXT)')
    hoy = date.fromisoformat(con.execute("SELECT CURRENT_DATE").fetchone()[0])
    return con, hoy


def _dia(hoy: date, dias: int) -> str:
    return (hoy - timedelta(days=dias)).isoformat()


def _pagos_de_prueba(con: sqlite3.Connection, hoy: date) -> None:
    con.executemany('INSERT INTO "OVPM" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', [
        # DocEntry, DocNum, DocType, Canceled, DocDate, Cash, Credit, Check, TrsfrAcct, Trsfr, PayNoDoc, NoDocSum
        (1, 101, "S", "N", _dia(hoy, 1), 0, 0, 0, "1110", 1000.4, "N", 0),       # una factura
        (2, 102, "S", "N", _dia(hoy, 2), 0, 0, 0, "1110", 500, "N", 200),        # factura y a cuenta: mixto
        (3, 103, "S", "N", _dia(hoy, 3), 0, 0, 300, None, 0, "N", 0),            # solo otras líneas, cheque
        (4, 104, "S", "N", _dia(hoy, 4), 100, 0, 0, None, 0, "N", 0),            # sin líneas: a cuenta
        (5, 105, "S", "N", _dia(hoy, 5), 0, 0, 0, "1120", 700, "Y", 700),        # otra línea y PayNoDoc
        (6, 106, "C", "N", _dia(hoy, 6), 0, 50, 0, None, 0, "N", 0),             # cliente con tarjeta
        (7, 107, "A", "N", _dia(hoy, 7), 0, 0, 0, "1110", 80, "N", 0),           # a una cuenta
        (8, 108, "S", "N", _dia(hoy, 182), 0, 0, 0, "1110", 10, "N", 0),         # primer día de la ventana
        (9, 109, "S", "N", _dia(hoy, 183), 0, 0, 0, "1110", 9999, "N", 0),       # fuera de la ventana
        (10, 110, "S", "Y", _dia(hoy, 1), 0, 0, 0, "1110", 9999, "N", 0),        # cancelado
        (11, 111, "S", "N", _dia(hoy, -1), 0, 0, 0, "1110", 9999, "N", 0),       # mañana
        (12, 112, "S", "N", _dia(hoy, 8), 20, 0, 0, "1110", 30, "N", 0),         # dos medios, a cuenta
    ])
    con.executemany('INSERT INTO "VPM2" VALUES (?, ?)', [
        (1, "18"), (1, "18"),   # dos líneas de factura: el pago cuenta una vez
        (2, "18"),
        (3, "30"),              # un asiento
        (5, "19"),
        (8, "18"),
        (9, "18"), (10, "18"),
    ])


def test_pagos_efectuados_en_sqlite_cuenta_cada_seccion():
    con, hoy = _sqlite_pagos()
    _pagos_de_prueba(con, hoy)
    filas = con.execute(SQL_PAGOS.read_text(encoding="utf-8")).fetchall()
    muestra = [
        # a_cuenta|S: 104, 105 y 112, del más reciente al más antiguo.
        ("muestra", f"a_cuenta|104|{_dia(hoy, 4)}|S|N", 1, None),
        ("muestra", f"a_cuenta|105|{_dia(hoy, 5)}|S|N", 1, None),
        ("muestra", f"a_cuenta|112|{_dia(hoy, 8)}|S|N", 1, None),
    ]
    assert filas == [
        ("doc_type", "A", 1, 80),
        ("doc_type", "C", 1, 50),
        ("doc_type", "S", 7, 2660),
        ("cruce", "a_cuenta", 3, 850),
        ("cruce", "con_facturas", 3, 1510),
        ("cruce", "solo_otras_lineas", 1, 300),
        ("cruce", "mixto", 1, 500),
        ("medio", "cheque", 1, 300),
        ("medio", "efectivo", 2, 120),
        ("medio", "tarjeta", 1, 50),
        ("medio", "transferencia", 6, 2320),
        ("cuenta_transferencia", "1110|A", 1, 80),
        ("cuenta_transferencia", "1110|S", 4, 1540),
        ("cuenta_transferencia", "1120|S", 1, 700),
        ("muestra", f"a_cuenta|107|{_dia(hoy, 7)}|A|N", 1, None),
        ("muestra", f"a_cuenta|106|{_dia(hoy, 6)}|C|N", 1, None),
        *muestra,
        ("muestra", f"con_facturas|101|{_dia(hoy, 1)}|S|Y", 1, None),
        ("muestra", f"con_facturas|102|{_dia(hoy, 2)}|S|Y", 1, None),
        ("muestra", f"con_facturas|108|{_dia(hoy, 182)}|S|Y", 1, None),
        ("muestra", f"solo_otras_lineas|103|{_dia(hoy, 3)}|S|N", 1, None),
    ]


def test_pagos_efectuados_en_sqlite_la_muestra_trae_los_3_mas_recientes_por_caso_y_tipo():
    con, hoy = _sqlite_pagos()
    con.executemany('INSERT INTO "OVPM" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', [
        (n, 200 + n, "S", "N", _dia(hoy, 10 - n), 0, 0, 0, "1110", 1, "N", 0) for n in range(1, 6)
    ])
    muestra = [f[1] for f in con.execute(SQL_PAGOS.read_text(encoding="utf-8")) if f[0] == "muestra"]
    assert muestra == [f"a_cuenta|{200 + n}|{_dia(hoy, 10 - n)}|S|N" for n in (5, 4, 3)]


def test_pagos_efectuados_en_sqlite_sin_pagos_no_trae_filas():
    con, _ = _sqlite_pagos()
    assert con.execute(SQL_PAGOS.read_text(encoding="utf-8")).fetchall() == []


# --- NIT de los proveedores y campos de las órdenes de compra (tarea BC-01 de bases-compras) ----
# Cómo está escrito el NIT (OCRD.LicTradNum) de los proveedores y cuántos hay por U_HBT_TipDoc,
# por grupo (EM o resto) y alcance (activos o todos); y si las órdenes de compra (OPOR) usan
# U_SGX_IdPedidoApp y U_hbt_NumPedidoInterno. Solo conteos, en las dos empresas.

NIT = "diagnostico/nit_proveedores"
OPOR = "diagnostico/opor_campos"
SQL_NIT = CONSULTAS / "nit_proveedores.sql"
SQL_OPOR = CONSULTAS / "opor_campos.sql"
COLUMNAS_NIT = ["seccion", "clave", "cantidad"]
COLUMNAS_OPOR = ["ordenes", "id_pedido_app_lleno", "id_pedido_app_vacio", "pedido_interno_lleno",
                 "pedido_interno_vacio"]
CSV_NIT = [
    "seccion;clave;cantidad",
    "tipo_documento;EM|activos|CC;24", "tipo_documento;EM|activos|CE;1", "tipo_documento;EM|todos|CC;29",
    "tipo_documento;EM|todos|CE;1", "tipo_documento;resto|activos|(vacio);2", "tipo_documento;resto|activos|CE;3",
    "tipo_documento;resto|activos|NIT;90", "tipo_documento;resto|activos|PA;5",
    "tipo_documento;resto|todos|(vacio);4", "tipo_documento;resto|todos|CE;3", "tipo_documento;resto|todos|NIT;106",
    "tipo_documento;resto|todos|PA;7",
    "patron_nit;EM|activos|solo_digitos;25", "patron_nit;EM|todos|solo_digitos;29", "patron_nit;EM|todos|vacio_o_na;1",
    "patron_nit;resto|activos|digitos_guion_dv;80", "patron_nit;resto|activos|guion_no_ascii;2",
    "patron_nit;resto|activos|letras_o_prefijo;4", "patron_nit;resto|activos|otra_puntuacion;3",
    "patron_nit;resto|activos|puntos_miles;2",
    "patron_nit;resto|activos|solo_digitos;7", "patron_nit;resto|activos|vacio_o_na;2",
    "patron_nit;resto|todos|digitos_guion_dv;92", "patron_nit;resto|todos|guion_no_ascii;2",
    "patron_nit;resto|todos|letras_o_prefijo;6", "patron_nit;resto|todos|otra_puntuacion;5",
    "patron_nit;resto|todos|puntos_miles;3",
    "patron_nit;resto|todos|solo_digitos;8", "patron_nit;resto|todos|vacio_o_na;4",
    "patron_por_tipo;resto|activos|digitos_guion_dv|NIT;80", "patron_por_tipo;resto|activos|letras_o_prefijo|PA;5",
    "patron_por_tipo;resto|todos|vacio_o_na|(vacio);4",
]
CONTEXTO_NIT = ("OCRD con CardType S; activos: ni validFor = 'N' ni frozenFor = 'Y'; solo conteos, el detalle "
                "queda en el CSV")
CONTEXTO_OPOR = "OPOR, todas las órdenes; solo conteos"


def _linea_nit(empresa: str) -> str:
    return (f"NIT de proveedores {empresa} ({CONTEXTO_NIT}): resto: activos=100, todos=120; EM: activos=25, "
            "todos=30; patrón del NIT de resto activos: vacio_o_na=2, digitos_guion_dv=80, solo_digitos=7, "
            "guion_no_ascii=2, puntos_miles=2, letras_o_prefijo=4, otra_puntuacion=3; tipo de documento de resto "
            "activos: (vacio)=2, CE=3, NIT=90, PA=5.")


def test_nit_proveedores_y_opor_campos_en_las_dos_empresas_con_csv_resumen_y_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    _, fallos = _correr(e)
    assert fallos == []
    for empresa in ("SGX", "SDC"):
        assert [x.tipo for x in e.hana.de(empresa, parte=NIT)] == ["todo"]
        assert [x.tipo for x in e.hana.de(empresa, parte=OPOR)] == ["todo"]
        base = e.csv_dir / "_DIAGNOSTICO" / empresa
        nit = base / "nit_proveedores" / "2026-10-26_0200.csv"
        assert nit.read_text(encoding="utf-8-sig").splitlines() == CSV_NIT
        assert (base / "opor_campos" / "2026-10-26_0200.csv").read_text(encoding="utf-8-sig").splitlines() == [
            ";".join(COLUMNAS_OPOR), "500;0;500;120;380"]
        resumen = _resumen(e)
        f = _fila(resumen, empresa, "nit_proveedores")
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "32", "", "")
        f = _fila(resumen, empresa, "opor_campos")
        assert (f["conjunto"], f["filas"], f["conteo_sap"], f["error"]) == ("DIAGNOSTICO", "1", "", "")
    assert _lineas_con(caplog, "NIT de proveedores") == [_linea_nit(empresa) for empresa in ("SGX", "SDC")]
    assert _lineas_con(caplog, "Campos de órdenes de compra") == [
        f"Campos de órdenes de compra {empresa} ({CONTEXTO_OPOR}): ordenes=500; U_SGX_IdPedidoApp: lleno=0, "
        "vacio=500; U_hbt_NumPedidoInterno: lleno=120, vacio=380."
        for empresa in ("SGX", "SDC")
    ]
    revisar_fases(e.linea)


def test_nit_proveedores_sin_proveedores_escribe_el_csv_vacio_y_lo_dice(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SDC"][NIT] = []
    _, fallos = _correr(e, ("SDC",))
    assert fallos == []
    datos = e.csv_dir / "_DIAGNOSTICO" / "SDC" / "nit_proveedores" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines() == ["seccion;clave;cantidad"]
    assert _lineas_con(caplog, "NIT de proveedores") == [f"NIT de proveedores SDC ({CONTEXTO_NIT}): sin proveedores."]


@pytest.mark.parametrize("indice, columna, valor", [
    (0, "cantidad", "no-es-numero"),
    (0, "seccion", "otra"),
    (0, "clave", "OTRO|activos|CC"),        # grupo que no es EM ni resto
    (0, "clave", "EM|inactivos|CC"),        # alcance que no es activos ni todos
    (0, "clave", "EM"),                     # sin alcance ni tipo
    (0, "clave", None),
    (12, "clave", "EM|activos|raro"),       # patrón que no es de PATRONES_NIT
    (29, "clave", "resto|todos|raro|NIT"),
])
def test_nit_proveedores_inesperados_quedan_en_su_parte_y_lo_demas_sigue(escenario, caplog, indice, columna, valor):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SGX"][NIT][indice][columna] = valor
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SGX nit_proveedores")]
    resumen = _resumen(e)
    for parte in ("opor_campos", "pagos_efectuados", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_con(caplog, "NIT de proveedores")
    assert _lineas_con(caplog, "Campos de órdenes de compra SGX (")


def test_nit_proveedores_que_falla_queda_en_su_parte(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SDC", NIT))
    _, fallos = _correr(e, ("SDC",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SDC nit_proveedores")]
    assert _fila(_resumen(e), "SDC", "nit_proveedores")["filas"] == ""
    assert _fila(_resumen(e), "SDC", "opor_campos")["error"] == ""
    assert not _lineas_con(caplog, "NIT de proveedores")


def test_opor_campos_sin_un_campo_se_repite_con_null_y_lo_dice_el_log(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.campos_que_faltan[("SDC", OPOR)] = {"U_SGX_IdPedidoApp"}
    _, fallos = _correr(e)
    assert fallos == []
    # SDC: la consulta tal cual falla y se repite sin el campo; SGX lo tiene y corre una vez.
    sdc = e.hana.de("SDC", parte=OPOR)
    assert len(sdc) == 2
    assert '"U_SGX_IdPedidoApp"' in sdc[0].sql
    assert '"U_SGX_IdPedidoApp"' not in _sin_comentarios(sdc[1].sql)
    assert '"U_hbt_NumPedidoInterno"' in _sin_comentarios(sdc[1].sql)
    assert len(e.hana.de("SGX", parte=OPOR)) == 1
    datos = e.csv_dir / "_DIAGNOSTICO" / "SDC" / "opor_campos" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines() == [";".join(COLUMNAS_OPOR), "500;;;120;380"]
    assert _fila(_resumen(e), "SDC", "opor_campos")["error"] == ""
    assert [t for t in _lineas_con(caplog, "Campos de órdenes de compra") if f"({CONTEXTO_OPOR})" in t] == [
        f"Campos de órdenes de compra SGX ({CONTEXTO_OPOR}): ordenes=500; U_SGX_IdPedidoApp: lleno=0, vacio=500; "
        "U_hbt_NumPedidoInterno: lleno=120, vacio=380.",
        f"Campos de órdenes de compra SDC ({CONTEXTO_OPOR}): ordenes=500; U_SGX_IdPedidoApp: no existe en la "
        "empresa; U_hbt_NumPedidoInterno: lleno=120, vacio=380.",
    ]
    [aviso] = _lineas_con(caplog, "Campos de órdenes de compra SDC: no se pudo leer U_SGX_IdPedidoApp ")
    assert "invalid column name" in aviso
    revisar_fases(e.linea)


@pytest.mark.parametrize("faltan, consultas_sdc, fila_csv, texto", [
    ({"U_hbt_NumPedidoInterno"}, 3, "500;0;500;;",
     "U_SGX_IdPedidoApp: lleno=0, vacio=500; U_hbt_NumPedidoInterno: no existe en la empresa."),
    ({"U_SGX_IdPedidoApp", "U_hbt_NumPedidoInterno"}, 4, "500;;;;",
     "U_SGX_IdPedidoApp: no existe en la empresa; U_hbt_NumPedidoInterno: no existe en la empresa."),
])
def test_opor_campos_prueba_sin_cada_campo_y_sin_los_dos(escenario, caplog, faltan, consultas_sdc, fila_csv, texto):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.campos_que_faltan[("SDC", OPOR)] = set(faltan)
    _, fallos = _correr(e, ("SDC",))
    assert fallos == []
    assert len(e.hana.de("SDC", parte=OPOR)) == consultas_sdc
    datos = e.csv_dir / "_DIAGNOSTICO" / "SDC" / "opor_campos" / "2026-10-26_0200.csv"
    assert datos.read_text(encoding="utf-8-sig").splitlines() == [";".join(COLUMNAS_OPOR), fila_csv]
    assert _lineas_con(caplog, f"Campos de órdenes de compra SDC ({CONTEXTO_OPOR}): ordenes=500; ") == [
        f"Campos de órdenes de compra SDC ({CONTEXTO_OPOR}): ordenes=500; {texto}"]
    [aviso] = _lineas_con(caplog, "Campos de órdenes de compra SDC: no se pudo leer ")
    assert all(campo in aviso for campo in faltan)


def test_opor_campos_que_falla_tambien_sin_los_campos_queda_en_su_parte(escenario, caplog):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", OPOR))
    _, fallos = _correr(e, ("SGX",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SGX opor_campos")]
    # Tal cual, sin cada campo y sin los dos.
    assert len(e.hana.de("SGX", parte=OPOR)) == 4
    resumen = _resumen(e)
    assert _fila(resumen, "SGX", "opor_campos")["filas"] == ""
    for parte in ("nit_proveedores", "pagos_efectuados", "produccion_fecha_real"):
        assert _fila(resumen, "SGX", parte)["error"] == ""
    assert not _lineas_con(caplog, "Campos de órdenes de compra")


@pytest.mark.parametrize("columna, valor", [("ordenes", "no-es-numero"), ("pedido_interno_lleno", None)])
def test_opor_campos_con_un_conteo_que_no_es_numero_queda_en_su_parte(escenario, caplog, columna, valor):
    caplog.set_level(logging.INFO, logger="bases_sap")
    e = escenario
    e.hana.archivo["SDC"][OPOR][0][columna] = valor
    _, fallos = _correr(e, ("SDC",))
    assert [(etapa, texto.split(":")[0]) for etapa, texto in fallos] == [("DIAGNOSTICO", "SDC opor_campos")]
    # Un dato malo no es un campo que falta: no se repite la consulta.
    assert len(e.hana.de("SDC", parte=OPOR)) == 1
    assert _fila(_resumen(e), "SDC", "nit_proveedores")["error"] == ""
    assert not _lineas_con(caplog, "Campos de órdenes de compra")


def test_nit_proveedores_solo_trae_conteos_y_clasifica_el_nit_dentro_de_hana():
    texto = SQL_NIT.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON DATOS REALES" in encabezado
    for nombre in ("LicTradNum", "U_HBT_TipDoc", "validFor", "frozenFor", "EM", "(vacio)",
                   *diagnostico.SECCIONES_NIT, *diagnostico.PATRONES_NIT):
        assert nombre in encabezado, nombre
    codigo, afuera = _afuera(SQL_NIT)
    assert _elementos(afuera) == ['X."seccion" AS "seccion"', 'X."clave" AS "clave"',
                                  'COUNT(X."seccion") AS "cantidad"']
    assert not re.search(r"SELECT\s+(\w+\s*\.\s*)?\*", codigo)
    assert "?" not in texto and " WITH " not in codigo.upper()
    # Solo estas columnas de OCRD, y ninguna de nombre, correo o teléfono.
    assert set(re.findall(r'T0\."(\w+)"', codigo)) == {
        "CardCode", "CardType", "validFor", "frozenFor", "U_HBT_TipDoc", "LicTradNum"}
    for prohibida in ('"CardName"', '"CardFName"', '"E_Mail"', '"E_MailL"', '"Phone1"', '"Cellular"',
                      '"U_HBT_MailRecep_FE"', '"OCPR"', '"OCRB"'):
        assert prohibida not in codigo, prohibida
    # CardCode y LicTradNum solo dentro de las expresiones que clasifican (CASE ... WHEN).
    lineas = _lineas_sql(codigo)
    assert [x for x in lineas if '"CardCode"' in x] == [
        "CASE WHEN T0.\"CardCode\" LIKE 'EM%' THEN 'EM' ELSE 'resto' END AS \"grupo\","]
    nit = [x for x in lineas if '"LicTradNum"' in x]
    assert len(nit) == 13 and all(x.startswith(("WHEN ", "OR ")) for x in nit), nit
    # Los patrones van en el orden de PATRONES_NIT: puntos_miles antes de letras_o_prefijo.
    assert diagnostico.PATRONES_NIT == ("vacio_o_na", "digitos_guion_dv", "solo_digitos", "guion_no_ascii",
                                        "puntos_miles", "letras_o_prefijo", "otra_puntuacion")
    entonces = [codigo.index(f"THEN '{p}'") for p in diagnostico.PATRONES_NIT[:-1]]
    assert entonces == sorted(entonces)
    assert "LIKE_REGEXPR '^[0-9]{1,3}(\\.[0-9]{3})+(-[0-9]){0,1}$'" in codigo
    # Los guiones no ASCII se buscan con LOCATE y NCHAR, sin clases de PCRE (\x{...}).
    for numero in (8208, 8209, 8210, 8211, 8212, 8213, 8722):
        assert f'LOCATE(T0."LicTradNum", NCHAR({numero})) > 0' in codigo, numero
    assert "\\x{" not in texto and "PCRE" not in encabezado
    assert "T0.\"CardType\" = 'S'" in codigo
    for valor in ("'EM'", "'resto'", "'todos'", "'activos'", "'(vacio)'",
                  *(f"'{s}'" for s in diagnostico.SECCIONES_NIT), *(f"'{p}'" for p in diagnostico.PATRONES_NIT)):
        assert valor in codigo, valor


def test_opor_campos_solo_cuenta_y_marca_cada_campo():
    texto = SQL_OPOR.read_text(encoding="utf-8")
    encabezado = texto.split("SELECT")[0]
    assert "VALIDAR CON EL CATÁLOGO" in encabezado
    for nombre in ("U_SGX_IdPedidoApp", "U_hbt_NumPedidoInterno", "@opor_id_pedido_app", "@opor_pedido_interno"):
        assert nombre in encabezado, nombre
    codigo, afuera = _afuera(SQL_OPOR)
    assert re.findall(r'\bAS\s+"([^"]+)"', afuera) == COLUMNAS_OPOR
    assert all(x.startswith("COUNT(") for x in _elementos(afuera))
    assert not re.search(r"SELECT\s+(\w+\s*\.\s*)?\*", codigo)
    assert "?" not in texto
    assert set(re.findall(r'T0\."(\w+)"', codigo)) == {"DocEntry", "U_SGX_IdPedidoApp", "U_hbt_NumPedidoInterno"}
    assert re.search(r'FROM\s+"OPOR"\s+T0\s*$', codigo)
    # Cada campo solo en sus dos columnas, marcadas con su marca.
    for campo, marca in diagnostico.CAMPOS_OPOR.items():
        marcadas = [x for x in texto.splitlines() if re.search(rf"--\s*@{marca}\b", x)]
        assert len(marcadas) == 2, marca
        assert [x for x in codigo.splitlines() if campo in x] == [_sin_comentarios(x) for x in marcadas]


def test_sql_sin_campo_cambia_las_columnas_marcadas_por_null():
    texto = SQL_OPOR.read_text(encoding="utf-8")
    sin_id = diagnostico.sql_sin_campo(texto, "U_SGX_IdPedidoApp", "opor_id_pedido_app")
    assert "U_SGX_IdPedidoApp" not in _sin_comentarios(sin_id)
    assert "U_hbt_NumPedidoInterno" in _sin_comentarios(sin_id)
    for etiqueta in ("id_pedido_app_lleno", "id_pedido_app_vacio"):
        assert re.search(rf'^\s*NULL\s+AS\s+"{etiqueta}",\s*--\s*@opor_id_pedido_app\b', sin_id, re.M)
    # Lo demás queda igual.
    assert [x for x in sin_id.splitlines() if "@opor_id_pedido_app" not in x] == [
        x for x in texto.splitlines() if "@opor_id_pedido_app" not in x]
    # Y sql_sin_correo_fe es el mismo cambio con su campo y su marca.
    correos = SQL_CORREOS.read_text(encoding="utf-8")
    assert diagnostico.sql_sin_correo_fe(correos) == diagnostico.sql_sin_campo(
        correos, "U_HBT_MailRecep_FE", "correo_fe")


@pytest.mark.parametrize("sql", [
    'SELECT COUNT(T0."DocEntry") AS "ordenes" FROM "OPOR" T0',
    # Marcada, pero el campo también sale en otra línea sin la marca.
    'SELECT\n    COUNT(T0."U_SGX_IdPedidoApp") AS "a",  -- @opor_id_pedido_app\n'
    '    COUNT(T0."U_SGX_IdPedidoApp") AS "b"\nFROM "OPOR" T0',
])
def test_sql_sin_campo_falla_si_el_campo_no_va_solo_en_columnas_marcadas(sql):
    with pytest.raises(ValueError):
        diagnostico.sql_sin_campo(sql, "U_SGX_IdPedidoApp", "opor_id_pedido_app")


def _regexp(patron: str, valor: str | None) -> bool | None:
    """LIKE_REGEXPR de HANA en SQLite (X REGEXP Y llama regexp(Y, X)): busca el patrón en el valor."""
    if valor is None:
        return None
    return re.search(patron, valor) is not None


def _locate(texto: str | None, buscado: str | None) -> int | None:
    """LOCATE(texto, buscado) de HANA: la posición (desde 1) de buscado en texto, 0 si no está."""
    if texto is None or buscado is None:
        return None
    return texto.find(buscado) + 1


def _sqlite_nit() -> sqlite3.Connection:
    """Proveedores inventados: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    con.create_function("regexp", 2, _regexp)
    con.create_function("LOCATE", 2, _locate)
    con.create_function("NCHAR", 1, chr)  # NCHAR(n) de HANA: el carácter Unicode n
    con.execute('CREATE TABLE "DUMMY" ("DUMMY" TEXT)')
    con.execute("INSERT INTO \"DUMMY\" VALUES ('X')")
    con.execute('CREATE TABLE "OCRD" ("CardCode" TEXT, "CardType" TEXT, "validFor" TEXT, "frozenFor" TEXT, '
                '"LicTradNum" TEXT, "U_HBT_TipDoc" TEXT, "CardName" TEXT)')
    con.executemany('INSERT INTO "OCRD" VALUES (?, ?, ?, ?, ?, ?, ?)', [
        # CardCode, CardType, validFor, frozenFor, LicTradNum, U_HBT_TipDoc, CardName
        ("PN000000001", "S", "Y", "N", "900000001-1", "NIT", "Uno"),          # digitos_guion_dv
        ("PN000000002", "S", "Y", "N", "900000002", "NIT", "Dos"),            # solo_digitos
        ("PN000000003", "S", "Y", "N", "900000003\u20104", "NIT", "Tres"),    # guion_no_ascii (U+2010)
        ("PN000000004", "S", "Y", "N", "900000004\u22125", "CE", "Cuatro"),   # guion_no_ascii (U+2212)
        ("PN000000005", "S", "Y", "N", "NIT900000005-6", "PA", "Cinco"),      # letras_o_prefijo: letras
        ("PN000000006", "S", "Y", "N", "900.000.006-7", "NIT", "Seis"),       # puntos_miles con dígito de verificación
        ("PN000000007", "S", "Y", "N", "900000007 8", None, "Siete"),         # otra_puntuacion; tipo (vacio)
        ("PN000000008", "S", "Y", "N", "900000008-12", "  ", "Ocho"),         # otra_puntuacion: dos dígitos al final
        ("PN000000009", "S", "N", "N", " n/a ", "CE", "Nueve"),               # vacio_o_na; inactivo
        ("PN000000010", "S", "Y", "Y", None, "PA", "Diez"),                   # vacio_o_na; congelado
        ("PN000000011", "S", None, None, "   ", " CE ", "Once"),              # vacio_o_na; sin marcas: activo
        ("PN000000012", "S", "Y", "N", "900000012-3 ", "NIT", "Doce"),        # otra_puntuacion: espacio al final
        ("PN000000013", "S", "Y", "N", "900.000.013", "NIT", "Trece"),        # puntos_miles sin dígito de verificación
        ("PN000000014", "S", "Y", "N", "9000.000.014-1", "NIT", "Catorce"),   # letras_o_prefijo: miles mal agrupados
        ("PN000000015", "S", "Y", "N", "900000015\u20136", "CE", "Quince"),   # guion_no_ascii (U+2013, raya corta)
        ("PN000000016", "S", "Y", "N", "900.000.016\u20151", "PA", "Dieciséis"),  # guion_no_ascii antes que puntos_miles
        ("EM000000001", "S", "Y", "N", "1000000001", "CC", "Empleado uno"),   # EM activo
        ("EM000000002", "S", "N", "N", "1000000002", "CC", "Empleado dos"),   # EM inactivo
        ("CN000000001", "C", "Y", "N", "900000099-9", "NIT", "Cliente"),      # cliente: no cuenta
    ])
    return con


def _correr_nit(con: sqlite3.Connection) -> list[tuple]:
    return con.execute(SQL_NIT.read_text(encoding="utf-8").replace("LIKE_REGEXPR", "REGEXP")).fetchall()


def test_nit_proveedores_en_sqlite_cuenta_cada_patron_tipo_grupo_y_alcance():
    con = _sqlite_nit()
    filas = _correr_nit(con)
    por_seccion: dict[str, list[tuple[str, int]]] = {}
    for seccion, clave, cantidad in filas:
        por_seccion.setdefault(seccion, []).append((clave, cantidad))
    assert list(por_seccion) == ["tipo_documento", "patron_nit", "patron_por_tipo"]
    assert por_seccion["tipo_documento"] == [
        ("EM|activos|CC", 1), ("EM|todos|CC", 2),
        ("resto|activos|(vacio)", 2), ("resto|activos|CE", 3), ("resto|activos|NIT", 7), ("resto|activos|PA", 2),
        ("resto|todos|(vacio)", 2), ("resto|todos|CE", 4), ("resto|todos|NIT", 7), ("resto|todos|PA", 3),
    ]
    assert por_seccion["patron_nit"] == [
        ("EM|activos|solo_digitos", 1), ("EM|todos|solo_digitos", 2),
        ("resto|activos|digitos_guion_dv", 1), ("resto|activos|guion_no_ascii", 4),
        ("resto|activos|letras_o_prefijo", 2), ("resto|activos|otra_puntuacion", 3),
        ("resto|activos|puntos_miles", 2), ("resto|activos|solo_digitos", 1), ("resto|activos|vacio_o_na", 1),
        ("resto|todos|digitos_guion_dv", 1), ("resto|todos|guion_no_ascii", 4),
        ("resto|todos|letras_o_prefijo", 2), ("resto|todos|otra_puntuacion", 3),
        ("resto|todos|puntos_miles", 2), ("resto|todos|solo_digitos", 1), ("resto|todos|vacio_o_na", 3),
    ]
    assert por_seccion["patron_por_tipo"] == [
        ("EM|activos|solo_digitos|CC", 1), ("EM|todos|solo_digitos|CC", 2),
        ("resto|activos|digitos_guion_dv|NIT", 1), ("resto|activos|guion_no_ascii|CE", 2),
        ("resto|activos|guion_no_ascii|NIT", 1), ("resto|activos|guion_no_ascii|PA", 1),
        ("resto|activos|letras_o_prefijo|NIT", 1), ("resto|activos|letras_o_prefijo|PA", 1),
        ("resto|activos|otra_puntuacion|(vacio)", 2), ("resto|activos|otra_puntuacion|NIT", 1),
        ("resto|activos|puntos_miles|NIT", 2), ("resto|activos|solo_digitos|NIT", 1),
        ("resto|activos|vacio_o_na|CE", 1),
        ("resto|todos|digitos_guion_dv|NIT", 1), ("resto|todos|guion_no_ascii|CE", 2),
        ("resto|todos|guion_no_ascii|NIT", 1), ("resto|todos|guion_no_ascii|PA", 1),
        ("resto|todos|letras_o_prefijo|NIT", 1), ("resto|todos|letras_o_prefijo|PA", 1),
        ("resto|todos|otra_puntuacion|(vacio)", 2), ("resto|todos|otra_puntuacion|NIT", 1),
        ("resto|todos|puntos_miles|NIT", 2), ("resto|todos|solo_digitos|NIT", 1),
        ("resto|todos|vacio_o_na|CE", 2), ("resto|todos|vacio_o_na|PA", 1),
    ]
    # Ningún código, nombre ni NIT sale de la consulta.
    salida = " ".join(str(v) for f in filas for v in f)
    for codigo, nombre, nit in con.execute('SELECT "CardCode", "CardName", "LicTradNum" FROM "OCRD"'):
        assert codigo not in salida and nombre not in salida
        assert not nit or not nit.strip() or nit.strip().upper() == "N/A" or nit not in salida
    assert not re.search(r"\d{5}", salida)


def test_nit_proveedores_en_sqlite_sin_proveedores_no_trae_filas():
    con = _sqlite_nit()
    con.execute("DELETE FROM \"OCRD\" WHERE \"CardType\" = 'S'")
    assert _correr_nit(con) == []


def _sqlite_opor(*, con_id: bool = True, con_interno: bool = True) -> sqlite3.Connection:
    """Órdenes de compra inventadas: ningún valor viene de SAP."""
    con = sqlite3.connect(":memory:")
    columnas = ['"DocEntry" INTEGER', '"CardCode" TEXT']
    if con_id:
        columnas.append('"U_SGX_IdPedidoApp" INTEGER')
    if con_interno:
        columnas.append('"U_hbt_NumPedidoInterno" TEXT')
    con.execute(f'CREATE TABLE "OPOR" ({", ".join(columnas)})')
    ordenes = [
        # DocEntry, CardCode, U_SGX_IdPedidoApp, U_hbt_NumPedidoInterno
        (1, "PN000000001", 123456, "PI-000001"),  # los dos llenos
        (2, "PN000000001", 0, ""),                # 0 y texto vacío: vacíos
        (3, "PN000000002", None, "   "),          # NULL y espacios: vacíos
        (4, "PN000000002", None, None),
        (5, "PN000000003", 7, None),
    ]
    for orden in ordenes:
        valores = [orden[0], orden[1]] + ([orden[2]] if con_id else []) + ([orden[3]] if con_interno else [])
        con.execute(f'INSERT INTO "OPOR" VALUES ({", ".join("?" * len(valores))})', valores)
    return con


def test_opor_campos_en_sqlite_cuenta_llenos_y_vacios():
    filas = _sqlite_opor().execute(SQL_OPOR.read_text(encoding="utf-8")).fetchall()
    assert filas == [(5, 2, 3, 1, 4)]


def test_opor_campos_en_sqlite_sin_un_campo_o_sin_los_dos_da_null():
    texto = SQL_OPOR.read_text(encoding="utf-8")
    sin_id = diagnostico.sql_sin_campo(texto, "U_SGX_IdPedidoApp", "opor_id_pedido_app")
    assert _sqlite_opor(con_id=False).execute(sin_id).fetchall() == [(5, None, None, 1, 4)]
    sin_los_dos = diagnostico.sql_sin_campo(sin_id, "U_hbt_NumPedidoInterno", "opor_pedido_interno")
    assert _sqlite_opor(con_id=False, con_interno=False).execute(sin_los_dos).fetchall() == [
        (5, None, None, None, None)]


def test_opor_campos_en_sqlite_sin_ordenes_da_ceros():
    con = _sqlite_opor()
    con.execute('DELETE FROM "OPOR"')
    assert con.execute(SQL_OPOR.read_text(encoding="utf-8")).fetchall() == [(0, 0, 0, 0, 0)]
