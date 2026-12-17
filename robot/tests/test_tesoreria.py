"""TESORERIA (contract §15), part beneficiarios, with fakes: the switch (off by default), the
"incomplete" refusal while a part is missing, the e-mail rule, the extraction without CSV, the
error barrier (no value in any log, message or request) and the comparison. The part
cuentas_bancarias, its keys and its leak test are in test_tesoreria_cuentas.py.

Every value here is invented.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import traceback
from datetime import date
from pathlib import Path

import pytest

import comparar
import config
import envio
import esquema
import extraccion
import registro
import revisar_solicitudes
import tesoreria
from conftest import AHORA
from fake_hana import QUERIES, beneficiario, columnas_select
from test_historico import _no_dormir
from test_run_robot import _main
from trabajos import Trabajo, TrabajoInvalido, trabajos_completos, trabajos_de_solicitudes

CONJUNTO = "TESORERIA"
VARIABLE = "BASES_SAP_TESORERIA"
HOY = date(2026, 12, 17)
SQL = QUERIES / "tesoreria" / "beneficiarios.sql"
# Contract §15.3, in order; the required ones in bold there.
COLUMNAS = ["codigo", "nombre", "tipo", "documento", "tipo_documento", "correo", "activo"]
OBLIGATORIAS = {"codigo", "nombre", "tipo", "activo"}
# An invented number that must never leave the robot (like the account test of §15.9).
SECRETO = "000012345678"
INCOMPLETO = "TESORERIA incompleto: falta cuentas_bancarias"


def _incompleto(monkeypatch) -> None:
    """Makes TESORERIA incomplete again, as it was before cuentas_bancarias existed: the refusal
    stays covered for any part that may be missing."""
    monkeypatch.delitem(esquema.PARTES, "cuentas_bancarias")


def _prohibida(*args, **kwargs):
    raise AssertionError("no debía llamarse")


# --- Part, columns and requests (§15.1 and §15.3) -----------------------------------------------


def test_la_parte_beneficiarios_tiene_las_columnas_del_contrato():
    parte = esquema.PARTES["beneficiarios"]
    assert (parte.conjunto, parte.consulta, parte.llave, parte.modo_solicitud, parte.incremental) == (
        CONJUNTO, "tesoreria/beneficiarios.sql", ("codigo",), "todo", False)
    assert parte.nombres == COLUMNAS
    assert {c.nombre for c in parte.columnas if c.requerida} == OBLIGATORIAS
    assert {c.nombre: c.tipo for c in parte.columnas}["activo"] == esquema.BOOL
    assert esquema.PARTES_POR_CONJUNTO[CONJUNTO] == ("beneficiarios", "cuentas_bancarias")
    assert esquema.PARTES_POR_SOLICITUD[(CONJUNTO, None)] == ("beneficiarios", "cuentas_bancarias")
    assert not [k for k in esquema.PARTES_POR_SOLICITUD if k[0] == CONJUNTO and k[1] is not None]
    assert CONJUNTO in esquema.CONJUNTOS_SIN_CSV
    assert tesoreria.PARTES == ("beneficiarios", "cuentas_bancarias")
    assert tesoreria.partes_que_faltan() == []


# --- Switch (§9 and §15.1) -----------------------------------------------------------------------


@pytest.mark.parametrize("valor", [None, "", "  ", "false", "0", "no", "ture"])
def test_el_interruptor_esta_apagado_por_defecto_y_con_cualquier_valor_que_no_sea_verdadero(
        entorno_completo, monkeypatch, valor):
    if valor is None:
        monkeypatch.delenv(VARIABLE, raising=False)
    else:
        monkeypatch.setenv(VARIABLE, valor)
    assert CONJUNTO not in config._encendidos()
    assert CONJUNTO not in config.cargar_config().conjuntos_encendidos


@pytest.mark.parametrize("valor", ["true", "1", "si", " TRUE "])
def test_un_valor_verdadero_enciende_tesoreria(entorno_completo, monkeypatch, valor):
    monkeypatch.setenv(VARIABLE, valor)
    assert CONJUNTO in config._encendidos()
    assert CONJUNTO in tesoreria.revisar_completo(config.cargar_config()).conjuntos_encendidos


def test_cuentas_por_pagar_sigue_encendido_por_defecto(entorno_completo, monkeypatch):
    monkeypatch.delenv("BASES_SAP_CUENTAS_POR_PAGAR", raising=False)
    assert config.ENCENDIDO_POR_DEFECTO == {"CUENTAS_POR_PAGAR": True, CONJUNTO: False}
    assert config.cargar_config().conjuntos_encendidos == frozenset({"CUENTAS_POR_PAGAR"})


# --- Off: exactly as today (§15.1) ---------------------------------------------------------------


def test_apagado_la_nocturna_no_trae_tesoreria():
    todos = trabajos_completos(["SGX", "SDC"], HOY, [], encendidos={"CUENTAS_POR_PAGAR"})
    assert CONJUNTO not in {t.conjunto for t in todos}


def test_apagado_una_solicitud_es_como_la_de_un_conjunto_desconocido():
    def error(conjunto: str, **kwargs) -> str:
        with pytest.raises(TrabajoInvalido) as exc:
            trabajos_de_solicitudes([{"id": 5, "empresa": "SGX", "conjunto": conjunto, "parte": None}], HOY,
                                    **kwargs)
        return str(exc.value).replace(repr(conjunto), "<conjunto>")

    desconocido = error("INVENTARIO")
    assert error(CONJUNTO) == desconocido
    assert error(CONJUNTO, encendidos={"CUENTAS_POR_PAGAR"}) == desconocido


def test_apagado_la_nocturna_no_toca_tesoreria_y_su_solicitud_falla_como_desconocida(entorno, correos):
    e = entorno
    e.servidor.encolar_solicitud({"id": 80, "empresa": "SGX", "conjunto": CONJUNTO, "parte": None, "desde": {}})
    assert _main(e, "--completa") == 1
    assert CONJUNTO not in {c.conjunto for c in e.servidor.corridas.values()}
    assert not e.hana.de("SGX", parte="beneficiarios") and not e.hana.de("SDC", parte="beneficiarios")
    [(etapa, mensaje)] = [f for fallos in correos for f in fallos]
    assert etapa == "SOLICITUDES" and "Solicitud 80" in mensaje and "no existe en el contrato" in mensaje


def test_apagado_la_revision_de_solicitudes_la_rechaza_como_desconocida(entorno, correos):
    e = entorno
    e.servidor.encolar_solicitud({"id": 81, "empresa": "SDC", "conjunto": CONJUNTO, "parte": None, "desde": {}})
    assert revisar_solicitudes.main([], fabrica_api=lambda c: e.nuevo_cliente(c), fabrica_vpn=_prohibida,
                                    conectar=e.hana.conectar, ahora=e.ahora) == 1
    assert e.servidor.corridas == {}
    assert [etapa for etapa, _ in correos[0]] == ["SOLICITUDES"]
    assert "81" in correos[0][0][1]


@pytest.mark.parametrize("valor", [None, "true"])  # off, and on but incomplete
def test_comparar_tesoreria_apagado_o_incompleto_se_niega_sin_sap_ni_api(entorno, monkeypatch, caplog, valor):
    if valor is not None:
        monkeypatch.setenv(VARIABLE, valor)
        _incompleto(monkeypatch)
    e = entorno
    with caplog.at_level(logging.INFO):
        assert _main(e, "--comparar", "--conjunto", CONJUNTO, fabrica_vpn=_prohibida, conectar=_prohibida,
                     dormir=_no_dormir) == 2
    assert e.servidor.peticiones == [] and e.hana.ejecutadas == []
    negadas = [r.getMessage() for r in caplog.records if "No se compara" in r.getMessage()]
    assert negadas == ["No se compara TESORERIA: está apagado o incompleto (BASES_SAP_TESORERIA); "
                       "no se consultó SAP ni la API."]


def test_comparar_sin_conjunto_no_compara_tesoreria_apagado(entorno_completo):
    assert CONJUNTO not in comparar.conjuntos_por_defecto(config.cargar_config())


# --- On but incomplete (a part of tesoreria.PARTES missing from esquema.PARTES) -------------------


def test_encendido_e_incompleto_es_una_linea_en_el_log_y_nada_mas(entorno, correos, monkeypatch, caplog):
    monkeypatch.setenv(VARIABLE, "true")
    _incompleto(monkeypatch)
    e = entorno
    with caplog.at_level(logging.INFO):
        assert _main(e, "--completa") == 0
    assert [r.getMessage() for r in caplog.records if "TESORERIA" in r.getMessage()] == [INCOMPLETO]
    assert CONJUNTO not in {c.conjunto for c in e.servidor.corridas.values()}
    assert not [x for x in e.hana.ejecutadas if x.parte == "beneficiarios"]
    assert correos == []


def test_encendido_e_incompleto_la_revision_lo_deja_en_debug(entorno, monkeypatch, caplog):
    # The per-minute check writes nothing when it has no work: the line goes to DEBUG.
    monkeypatch.setenv(VARIABLE, "true")
    _incompleto(monkeypatch)
    e = entorno
    niveles: list[int] = []
    original = tesoreria.revisar_completo

    def espia(cfg, nivel=logging.WARNING):
        niveles.append(nivel)
        return original(cfg, nivel)

    monkeypatch.setattr(tesoreria, "revisar_completo", espia)
    with caplog.at_level(logging.INFO):
        assert revisar_solicitudes.main([], fabrica_api=lambda c: e.nuevo_cliente(c), fabrica_vpn=_prohibida,
                                        conectar=e.hana.conectar, ahora=e.ahora) == 0
    assert niveles == [logging.DEBUG]
    assert not [r for r in caplog.records if "TESORERIA" in r.getMessage()]


def test_revisar_completo_escribe_la_linea_en_el_nivel_pedido(entorno_completo, monkeypatch, caplog):
    monkeypatch.setenv(VARIABLE, "true")
    _incompleto(monkeypatch)
    with caplog.at_level(logging.DEBUG, logger="bases_sap"):
        cfg = tesoreria.revisar_completo(config.cargar_config(), logging.DEBUG)
    assert CONJUNTO not in cfg.conjuntos_encendidos
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [(logging.DEBUG, INCOMPLETO)]


def test_encendido_y_completo_la_nocturna_lo_lleva_entero_en_modo_todo(monkeypatch):
    todos = trabajos_completos(["SGX", "SDC"], HOY, [], encendidos={CONJUNTO})
    ambas = {"beneficiarios": "todo", "cuentas_bancarias": "todo"}
    assert [(t.empresa, t.tipo, t.partes, t.fecha_corte, t.ventana_fija) for t in todos if t.conjunto == CONJUNTO] == [
        (empresa, "completa", ambas, None, None) for empresa in ("SGX", "SDC")]
    [t] = trabajos_de_solicitudes([{"id": 9, "empresa": "SDC", "conjunto": CONJUNTO, "parte": None}], HOY,
                                  encendidos={CONJUNTO})
    assert (t.tipo, t.partes, t.fecha_corte, t.solicitudes) == ("solicitud", ambas, None, [9])
    with pytest.raises(TrabajoInvalido):
        trabajos_de_solicitudes([{"id": 10, "empresa": "SDC", "conjunto": CONJUNTO, "parte": "beneficiarios"}],
                                HOY, encendidos={CONJUNTO})


# --- E-mail (§15.3) ------------------------------------------------------------------------------


@pytest.mark.parametrize("socio, contacto, esperado", [
    ("proveedor@example.com", None, "proveedor@example.com"),
    ("  proveedor@example.com  ", None, "proveedor@example.com"),
    ("proveedor@example.com;otro@example.com", None, "proveedor@example.com"),
    ("proveedor@example.com, otro@example.com", None, "proveedor@example.com"),
    (" ; otro@example.com", "contacto@example.com", "contacto@example.com"),  # the first is empty
    (None, "contacto@example.com;otro@example.com", "contacto@example.com"),
    ("sin-arroba.example.com", "contacto@example.com", "contacto@example.com"),
    ("dos@@example.com", None, None),
    ("a@b@example.com", None, None),
    ("proveedor@examplecom", None, None),
    ("@example.com", None, None),
    ("pro veedor@example.com", None, None),
    ("proveedor@exam\tple.com", None, None),
    ("", "", None),
    ("   ", None, None),
    (None, None, None),
    ("p" * 242 + "@example.com", None, "p" * 242 + "@example.com"),  # 254 characters
    ("p" * 243 + "@example.com", None, None),  # 255
])
def test_regla_del_correo(socio, contacto, esperado):
    assert tesoreria.correo_de(tesoreria.PROVEEDOR, socio, contacto) == esperado


def test_un_empleado_nunca_lleva_correo():
    assert tesoreria.tipo_de("EM000000001") == tesoreria.EMPLEADO
    assert tesoreria.tipo_de("PN000000001") == tesoreria.PROVEEDOR
    assert tesoreria.correo_de(tesoreria.EMPLEADO, "empleado@example.com", "contacto@example.com") is None


# --- Extraction without CSV (§15.1 and §15.2) ----------------------------------------------------


def _trabajo(empresa: str = "SGX", tipo: str = "completa") -> Trabajo:
    return Trabajo(empresa=empresa, conjunto=CONJUNTO, tipo=tipo, partes={"beneficiarios": "todo"})


def _extraer(e, trabajo: Trabajo) -> extraccion.Resultado:
    [r] = extraccion.extraer(e.cfg, [trabajo], robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)
    return r


def test_extrae_en_el_orden_del_contrato_con_su_conteo_y_sin_csv(escenario):
    e = escenario
    r = _extraer(e, _trabajo())
    assert r.error is None
    assert r.columnas == {"beneficiarios": COLUMNAS}
    assert r.filas["beneficiarios"] == [
        ["PNSGX001", "Proveedor uno", "proveedor", "000000001", "31", "proveedor@example.com", True],
        ["PNSGX002", "Proveedor dos", "proveedor", "000000001", "31", "contacto@example.com", False],
        ["EMSGX003", "Empleado tres", "empleado", "000000001", "31", None, True],
    ]
    # COUNT(*) of the same query in the same connection (§15.1).
    assert r.conteo_sap == {"beneficiarios": 3}
    [lectura] = e.hana.de("SGX", tipo="todo", parte="beneficiarios")
    [conteo] = e.hana.de("SGX", tipo="contar", parte="beneficiarios")
    assert lectura.conexion == conteo.conexion
    # Phase 2: no CSV at all, before or after the API (which refuses a completa without
    # cuentas_bancarias).
    fallos = envio.enviar(e.cliente, e.carpeta, [r], momento=AHORA, ahora=e.ahora)
    assert [etapa for etapa, _ in fallos] == ["API"]
    assert not [x for x in e.linea if x[0] == "csv"]
    assert not [p for p in Path(e.csv_dir).rglob("*") if p.is_file()]


def test_la_carpeta_se_niega_a_guardar_tesoreria(tmp_path):
    from carpeta import Carpeta

    with pytest.raises(ValueError, match="TESORERIA no escribe CSV"):
        Carpeta(tmp_path).guardar_corrida(CONJUNTO, "SGX", "beneficiarios", ["codigo"], [["x"]], AHORA)
    assert not list(tmp_path.rglob("*"))


def test_una_solicitud_no_cuenta(escenario):
    e = escenario
    r = _extraer(e, _trabajo(tipo="solicitud"))
    assert (r.error, r.conteo_sap) == (None, None)
    assert not e.hana.de("SGX", tipo="contar")


def test_sin_filas_falla_sin_enviar(escenario):
    e = escenario
    e.hana.datos["SGX"]["beneficiarios"] = []
    r = _extraer(e, _trabajo())
    assert (r.etapa, r.error) == (
        "VALIDACION", "La parte beneficiarios llegó con 0 filas de SAP; no se envía para no vaciar la tabla.")


# --- Barrier (§15.2) -------------------------------------------------------------------------------


class _ValorQueFalla:
    """A value whose conversion fails with the value in the error text, like a driver could."""

    def __str__(self) -> str:
        raise ValueError(f"no se puede convertir {SECRETO}")


@pytest.mark.parametrize("columna, valor, clase", [
    ("documento", _ValorQueFalla(), "ValueError"),
    ("correo_socio", _ValorQueFalla(), "ValueError"),
    ("activo", f"quizas {SECRETO}", "ValorInvalido"),  # esquema.ValorInvalido quotes the value
])
def test_la_barrera_no_deja_salir_ningun_valor(escenario, caplog, columna, valor, clase):
    e = escenario
    registro.configurar()  # the file log, with tracebacks (exc_info)
    e.hana.datos["SGX"]["beneficiarios"][1][columna] = valor
    with caplog.at_level(logging.DEBUG):
        r = _extraer(e, _trabajo())
        fallos = envio.enviar(e.cliente, e.carpeta, [r], momento=AHORA, ahora=e.ahora)
    assert r.error == f"Parte beneficiarios, fila 2: {clase}."
    assert r.etapa == ("VALIDACION" if clase == "ValorInvalido" else "EXTRACCION")
    assert r.filas == {} and r.conteo_sap is None

    with pytest.raises(tesoreria.ErrorTesoreria) as exc:
        tesoreria.preparar(esquema.PARTES["beneficiarios"], list(beneficiario("x", "y")),
                           [tuple(f.values()) for f in e.hana.datos["SGX"]["beneficiarios"]])
    assert exc.value.__cause__ is None and exc.value.__context__ is None
    assert (exc.value.parte, exc.value.fila, exc.value.clase) == ("beneficiarios", 2, clase)
    registro.obtener("prueba").error("Falló TESORERIA.", exc_info=exc.value)
    traza = "".join(traceback.format_exception(exc.value))

    textos = [rec.getMessage() for rec in caplog.records] + [traza, *(m for _, m in fallos)]
    textos += [rec.exc_text or "" for rec in caplog.records]
    textos += [json.dumps(p.datos, ensure_ascii=False) for p in e.servidor.peticiones]
    textos.append((config.LOGS_DIR / "robot.log").read_text(encoding="utf-8"))
    assert any("Parte beneficiarios, fila 2" in t for t in textos)
    assert not [t for t in textos if SECRETO in t]


def test_una_llave_repetida_falla_sin_numero_de_fila_ni_codigo(escenario):
    e = escenario
    e.hana.datos["SGX"]["beneficiarios"].append(beneficiario("PNSGX001", "Otro"))
    r = _extraer(e, _trabajo())
    assert (r.etapa, r.error) == ("VALIDACION", "Parte beneficiarios: LlaveRepetida.")


def test_un_error_de_hana_tambien_pasa_por_la_barrera(escenario):
    e = escenario
    e.hana.partes_que_fallan.add(("SGX", "beneficiarios"))
    e.hana.texto_de_falla = f"invalid number: {SECRETO}"
    r = _extraer(e, _trabajo())
    assert (r.etapa, r.error) == ("HANA", "Parte beneficiarios: HanaError.")


def test_proteger_devuelve_el_valor_sin_tocarlo():
    assert tesoreria.proteger("beneficiarios", lambda: [1, 2]) == [1, 2]


# --- Query (§15.3): static rules and SQLite --------------------------------------------------------


def test_la_consulta_lista_sus_columnas_sin_parametros_ni_with():
    sql = SQL.read_text(encoding="utf-8")
    assert columnas_select(sql) == [c.hana for c in tesoreria.COLUMNAS_BENEFICIARIOS]
    codigo = "\n".join(linea.split("--")[0] for linea in sql.splitlines())
    assert "*" not in codigo and "?" not in codigo
    assert not codigo.lstrip().upper().startswith("WITH")
    assert "SEGUREX" not in codigo and "HBT_SDERIVADOS" not in codigo
    assert "OCRB" not in codigo.upper()
    assert """WHERE T0."CardType" = 'S'""" in codigo
    assert """C."CardCode" = T0."CardCode" AND C."Name" = T0."CntctPrsn\"""" in codigo


def _sqlite() -> sqlite3.Connection:
    """Invented partners and contacts: nothing comes from SAP."""
    con = sqlite3.connect(":memory:")
    con.execute('CREATE TABLE "OCRD" ("CardCode" TEXT, "CardName" TEXT, "CardType" TEXT, "LicTradNum" TEXT, '
                '"U_HBT_TipDoc" TEXT, "E_Mail" TEXT, "CntctPrsn" TEXT, "validFor" TEXT, "frozenFor" TEXT)')
    con.execute('CREATE TABLE "OCPR" ("CardCode" TEXT, "Name" TEXT, "E_MailL" TEXT)')
    con.executemany('INSERT INTO "OCRD" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', [
        ("PN000000001", "Proveedor", "S", "000000001", "31", "proveedor@example.com", "Ana", "Y", "N"),
        ("PN000000002", "Congelado", "S", "000000002", "31", None, "Eva", "Y", "Y"),
        ("PN000000003", "Inactivo", "S", None, None, "", None, "N", "N"),
        ("EM000000001", "Empleado", "S", "000000003", "13", "empleado@example.com", None, None, None),
        ("CL000000001", "Cliente", "C", "000000004", "31", "cliente@example.com", None, "Y", "N"),
    ])
    con.executemany('INSERT INTO "OCPR" VALUES (?, ?, ?)', [
        ("PN000000001", "Ana", "ana@example.com"),
        ("PN000000002", "Eva", "  "),
        ("PN000000002", "Eva", "eva@example.com"),  # same name twice: one row only
        ("PN000000002", "Otra", "otra@example.com"),  # not the default contact
    ])
    return con


def test_la_consulta_en_sqlite_trae_cada_socio_una_vez_con_su_contacto_por_defecto():
    filas = _sqlite().execute(SQL.read_text(encoding="utf-8")).fetchall()
    assert filas == [
        ("EM000000001", "Empleado", "000000003", "13", "empleado@example.com", None, "Y"),
        ("PN000000001", "Proveedor", "000000001", "31", "proveedor@example.com", "ana@example.com", "Y"),
        ("PN000000002", "Congelado", "000000002", "31", None, "eva@example.com", "N"),
        ("PN000000003", "Inactivo", None, None, "", None, "N"),
    ]
    columnas = [c.hana for c in tesoreria.COLUMNAS_BENEFICIARIOS]
    preparadas = tesoreria.preparar(esquema.PARTES["beneficiarios"], columnas, filas)
    assert [(f[0], f[2], f[5], f[6]) for f in preparadas] == [
        ("EM000000001", "empleado", None, True),
        ("PN000000001", "proveedor", "proveedor@example.com", True),
        ("PN000000002", "proveedor", "eva@example.com", False),
        ("PN000000003", "proveedor", None, False),
    ]


# --- Comparison (§15.8) ----------------------------------------------------------------------------


def test_comparar_da_el_grupo_beneficiarios_con_las_filas_activas(escenario, llaves_tesoreria):
    e = escenario
    comparaciones, fallos = comparar.leer_sap(e.cfg, ["SGX"], AHORA.date(), robot_vpn=e.vpn,
                                              conectar=e.hana.conectar, ahora=e.ahora, conjuntos=[CONJUNTO])
    assert fallos == []
    [c] = comparaciones
    assert c.sap["beneficiarios"] == comparar.Grupo(2, {}, {}, {})
    assert list(c.sap) == ["beneficiarios", "cuentas_bancarias"]
    assert not e.hana.de("SGX", tipo="contar")  # the comparison does not count


def test_una_huella_distinta_es_una_diferencia_en_huellas():
    sap = {"cuentas_bancarias": comparar.Grupo(3, huellas={"cuentas": "a" * 32})}
    mysql = {"cuentas_bancarias": comparar.Grupo(3, huellas={"cuentas": "b" * 32})}
    assert comparar.diferencias(sap, mysql) == [
        {"clave": "cuentas_bancarias", "campo": "huellas.cuentas", "sap": "a" * 32, "mysql": "b" * 32}]
    assert comparar.diferencias(sap, {"cuentas_bancarias": comparar.Grupo(3, huellas={})}) == [
        {"clave": "cuentas_bancarias", "campo": "huellas.cuentas", "sap": "a" * 32, "mysql": None}]
    assert comparar.diferencias(sap, sap) == []


def test_las_huellas_de_totales_llegan_y_se_comparan(escenario):
    e = escenario
    e.servidor.totales[(CONJUNTO, "SGX")] = [
        {"clave": "beneficiarios", "filas": 2, "sumas": {}, "nulos": {}, "huellas": {}},
    ]
    c = comparar.Comparacion(CONJUNTO, "SGX", sap={"beneficiarios": comparar.Grupo(2, huellas={"x": "1"})})
    assert comparar.comparar_con_api(e.cliente, [c], e.ahora) != []
    assert c.mysql == {"beneficiarios": comparar.Grupo(2, {}, {}, {})}
    assert c.diferencias == [{"clave": "beneficiarios", "campo": "huellas.x", "sap": "1", "mysql": None}]
    [guardada] = e.servidor.comparaciones
    assert guardada["conjunto"] == CONJUNTO and guardada["cuadra"] is False


def test_la_api_rechaza_huellas_que_no_son_texto(escenario):
    from api import ApiError

    e = escenario
    e.servidor.totales[(CONJUNTO, "SGX")] = [{"clave": "beneficiarios", "filas": 2, "huellas": {"x": 1}}]
    with pytest.raises(ApiError, match="huellas que no son texto"):
        e.cliente.totales(CONJUNTO, "SGX")
