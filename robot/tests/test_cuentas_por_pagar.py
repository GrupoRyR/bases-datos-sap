"""CUENTAS_POR_PAGAR (contract §14), with fakes: the two parts, the per-company filter, the
switch (on by default; false keeps the dataset out of the nightly run), the CSV folder, the
empty-part rule and --comparar.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

import comparar
import config
import consultas
import esquema
from carpeta import Carpeta
from conftest import AHORA
from config import EmpresaHana
from fake_hana import QUERIES, fila
from test_historico import _no_dormir
from test_run_robot import _main
from trabajos import trabajos_completos, trabajos_de_solicitudes

CONJUNTO = "CUENTAS_POR_PAGAR"
PARTES = ("cuentas_por_pagar", "saldos_favor")
HOY = date(2026, 11, 30)
# Contract §14.2, in order.
COLUMNAS = [
    "codigo_sn", "nombre_sn", "nit", "grupo", "municipio", "cuenta", "tipo_doc", "documento",
    "documento_base", "referencia_1", "no_referencia", "comprador", "total_plazos", "no_plazo",
    "condicion_pago", "fecha_contabilizacion", "fecha_vencimiento", "fecha_documento", "dias",
    "limite_credito", "importe_original", "saldo_vencido", "valor_abonado", "sin_vencer",
    "valor_cheques", "d_0_30", "d_31_60", "d_61_90", "d_91_120", "d_121_150", "d_151_180",
    "d_mas_180", "saldo", "rango", "por_pagar", "documento_original", "trans_id",
]
OBLIGATORIAS = {"codigo_sn", "cuenta", "no_plazo", "fecha_contabilizacion", "saldo", "por_pagar", "trans_id"}


# --- Parts and columns (§14.2 and §7.1) --------------------------------------------------------


def test_las_dos_partes_tienen_las_columnas_del_contrato_en_su_orden():
    for nombre in PARTES:
        parte = esquema.PARTES[nombre]
        assert parte.conjunto == CONJUNTO
        assert parte.consulta == f"cuentas_por_pagar/{nombre}.sql"
        assert parte.nombres == COLUMNAS
        assert {c.nombre for c in parte.columnas if c.requerida} == OBLIGATORIAS
        assert parte.llave == ("trans_id", "no_plazo")
        assert (parte.modo_solicitud, parte.incremental, parte.columna_ventana) == ("todo", False, "")
    assert esquema.PARTES_POR_CONJUNTO[CONJUNTO] == PARTES
    assert esquema.PARTES_POR_SOLICITUD[(CONJUNTO, None)] == PARTES
    assert esquema.es_de_la_empresa(CONJUNTO, "SGX") and esquema.es_de_la_empresa(CONJUNTO, "SDC")


def test_tipos_de_las_columnas():
    tipos = {c.nombre: c.tipo for c in esquema.PARTES["cuentas_por_pagar"].columnas}
    montos = COLUMNAS[COLUMNAS.index("limite_credito"):COLUMNAS.index("d_mas_180") + 1] + ["saldo", "por_pagar"]
    assert {n for n, t in tipos.items() if t == esquema.ENTERO} == {"total_plazos", "no_plazo", "dias", "trans_id"}
    assert {n for n, t in tipos.items() if t == esquema.FECHA} == {
        "fecha_contabilizacion", "fecha_vencimiento", "fecha_documento"}
    assert {n for n, t in tipos.items() if t == esquema.MONTO} == set(montos)
    assert {n for n, t in tipos.items() if t == esquema.TEXTO} == set(COLUMNAS) - set(montos) - {
        "total_plazos", "no_plazo", "dias", "trans_id",
        "fecha_contabilizacion", "fecha_vencimiento", "fecha_documento"}


def test_la_llave_trans_id_y_no_plazo_no_puede_repetirse():
    parte = esquema.PARTES["cuentas_por_pagar"]
    alias = [c.hana for c in parte.columnas]
    repetidas = [tuple(fila("cuentas_por_pagar", 1, cuenta="22050505").get(a) for a in alias)] * 2
    with pytest.raises(esquema.LlaveRepetida):
        esquema.preparar_filas(parte, alias, repetidas)


# --- Accounts and excluded entries per company (§14.1 and §9) ---------------------------------


def test_cuentas_y_asientos_excluidos_por_defecto(entorno_completo):
    cfg = config.cargar_config()
    sgx, sdc = cfg.hana.empresas["SGX"], cfg.hana.empresas["SDC"]
    assert (sgx.cuentas_cxp, sgx.cxp_excluir_asientos) == (("22050505", "22100505"), ("143851",))
    assert (sdc.cuentas_cxp, sdc.cxp_excluir_asientos) == (
        ("22050550", "22100505", "13300504", "13301505"), ())
    cfg.validar()


def test_prefijos_de_socio_por_defecto(entorno_completo):
    # SDC's foreign vendors are PE (decision of 2026-12-02); SGX stays as CxPWeb.
    cfg = config.cargar_config()
    assert cfg.hana.empresas["SGX"].cxp_prefijos == ("PN", "PI")
    assert cfg.hana.empresas["SDC"].cxp_prefijos == ("PN", "PI", "PE")
    assert cfg.hana.empresas["SDC"].variable_cxp_prefijos == "HANA_SDC_CXP_PREFIJOS"
    cfg.validar()


def test_las_cuentas_de_nomina_2370_no_estan_por_defecto():
    for cuentas in config.CUENTAS_CXP_POR_DEFECTO.values():
        assert not [c for c in cuentas if c.startswith("2370")]


def test_la_variable_cambia_los_prefijos(entorno_completo, monkeypatch):
    monkeypatch.setenv("HANA_SGX_CXP_PREFIJOS", " PN , PI, PX9 ")
    cfg = config.cargar_config()
    assert cfg.hana.empresas["SGX"].cxp_prefijos == ("PN", "PI", "PX9")
    assert cfg.hana.empresas["SDC"].cxp_prefijos == ("PN", "PI", "PE")
    cfg.validar()


@pytest.mark.parametrize("valor", ["pe", "PN,pi", "P-E", "PN;PI", "PN%", "PN'", "ninguno", " , "])
def test_un_prefijo_invalido_no_se_usa_y_validar_lo_reporta(entorno_completo, monkeypatch, valor):
    monkeypatch.setenv("HANA_SDC_CXP_PREFIJOS", valor)
    cfg = config.cargar_config()
    assert cfg.hana.empresas["SDC"].cxp_prefijos == ("PN", "PI", "PE")
    with pytest.raises(config.ConfigError) as exc:
        cfg.validar()
    assert f"HANA_SDC_CXP_PREFIJOS={valor.strip()}" in str(exc.value)
    assert "prefijos" in str(exc.value)


def test_las_variables_cambian_las_cuentas_y_los_asientos(entorno_completo, monkeypatch):
    monkeypatch.setenv("HANA_SDC_CUENTAS_CXP", " 22050550 , 22050599 ")
    monkeypatch.setenv("HANA_SDC_CXP_EXCLUIR_ASIENTOS", "77,88")
    monkeypatch.setenv("HANA_SGX_CXP_EXCLUIR_ASIENTOS", "143851, 99")
    cfg = config.cargar_config()
    sdc = cfg.hana.empresas["SDC"]
    assert (sdc.cuentas_cxp, sdc.cxp_excluir_asientos) == (("22050550", "22050599"), ("77", "88"))
    assert cfg.hana.empresas["SGX"].cxp_excluir_asientos == ("143851", "99")
    cfg.validar()


@pytest.mark.parametrize("variable, valor", [
    ("HANA_SGX_CUENTAS_CXP", "2205-0505"),
    ("HANA_SGX_CXP_EXCLUIR_ASIENTOS", "143851;1"),
    ("HANA_SDC_CXP_EXCLUIR_ASIENTOS", "uno"),
])
def test_un_valor_que_no_son_digitos_no_se_usa_y_validar_lo_reporta(entorno_completo, monkeypatch, variable, valor):
    monkeypatch.setenv(variable, valor)
    cfg = config.cargar_config()
    assert cfg.hana.empresas["SGX"].cuentas_cxp == ("22050505", "22100505")
    assert cfg.hana.empresas["SGX"].cxp_excluir_asientos == ("143851",)
    assert cfg.hana.empresas["SDC"].cxp_excluir_asientos == ()
    with pytest.raises(config.ConfigError) as exc:
        cfg.validar()
    assert f"{variable}={valor}" in str(exc.value)


def _empresa(codigo: str, cuentas: tuple[str, ...], excluir: tuple[str, ...],
             prefijos: tuple[str, ...] = ("PN", "PI")) -> EmpresaHana:
    return EmpresaHana(codigo, "u", "p", config.ESQUEMAS_POR_DEFECTO[codigo],
                       cuentas_cxp=cuentas, cxp_excluir_asientos=excluir, cxp_prefijos=prefijos)


# The file's partner filter, as CxPWeb has it: SGX's defaults leave it untouched.
FILTRO_PN_PI = """(T1."CardCode" LIKE 'PN%' OR T1."CardCode" LIKE 'PI%')"""
FILTRO_PN_PI_PE = """(T1."CardCode" LIKE 'PN%' OR T1."CardCode" LIKE 'PI%' OR T1."CardCode" LIKE 'PE%')"""


@pytest.mark.parametrize("nombre", PARTES)
def test_cada_empresa_filtra_sus_cuentas_y_sus_asientos_afuera_del_archivo(monkeypatch, nombre):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    parte = esquema.PARTES[nombre]
    archivo = consultas.leer(parte.consulta, "SEGUREX")

    sgx = consultas.leer_parte(parte, _empresa("SGX", ("22050505", "22100505"), ("143851",)))
    sdc = consultas.leer_parte(parte, _empresa("SDC", ("22050550", "22100505"), ()))

    assert archivo in sgx and archivo in sdc
    assert sgx.endswith(
        """\n) X WHERE X."Cuenta visible" IN ('22050505', '22100505') AND X."trans_id" NOT IN (143851)""")
    assert sdc.endswith("""\n) X WHERE X."Cuenta visible" IN ('22050550', '22100505')""")


@pytest.mark.parametrize("nombre", PARTES)
def test_segurex_corre_byte_por_byte_la_misma_consulta_de_antes(monkeypatch, nombre):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    parte = esquema.PARTES[nombre]
    archivo = consultas.leer(parte.consulta, "SEGUREX")
    assert archivo.count(FILTRO_PN_PI) == 1

    sgx = consultas.leer_parte(parte, _empresa(
        "SGX", config.CUENTAS_CXP_POR_DEFECTO["SGX"], config.CXP_EXCLUIR_ASIENTOS_POR_DEFECTO["SGX"],
        config.CXP_PREFIJOS_POR_DEFECTO["SGX"]))

    # What the robot sent before the partner prefixes were configurable.
    assert sgx == (f"SELECT X.* FROM (\n{archivo}\n) X WHERE "
                   """X."Cuenta visible" IN ('22050505', '22100505') AND X."trans_id" NOT IN (143851)""")


@pytest.mark.parametrize("nombre", PARTES)
def test_derivados_agrega_sus_prefijos_dentro_de_la_consulta(monkeypatch, nombre):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    parte = esquema.PARTES[nombre]
    archivo = consultas.leer(parte.consulta, "HBT_SDERIVADOS")

    sdc = consultas.leer_parte(parte, _empresa(
        "SDC", config.CUENTAS_CXP_POR_DEFECTO["SDC"], (), config.CXP_PREFIJOS_POR_DEFECTO["SDC"]))

    adentro = archivo.replace(FILTRO_PN_PI, FILTRO_PN_PI_PE)
    assert adentro != archivo
    assert sdc == (f"SELECT X.* FROM (\n{adentro}\n) X WHERE "
                   """X."Cuenta visible" IN ('22050550', '22100505', '13300504', '13301505')""")


def test_los_prefijos_cambian_solo_el_filtro_del_codigo_del_socio():
    sql = ("SELECT 1 FROM T1\n-- (T1.\"CardCode\" LIKE 'PN%') en un comentario no cuenta\n"
           f"WHERE T1.\"CardType\" = 'S'\n  AND {FILTRO_PN_PI}  -- socios\n")
    assert consultas.sql_prefijos_cxp(sql, ("PN", "PI")) == sql
    assert consultas.sql_prefijos_cxp(sql, ("PE",)) == sql.replace(
        FILTRO_PN_PI, """(T1."CardCode" LIKE 'PE%')""")


@pytest.mark.parametrize("sql", [
    "SELECT 1 FROM T1 WHERE 1 = 1",
    f"SELECT 1 FROM T1 WHERE {FILTRO_PN_PI} AND {FILTRO_PN_PI}",
    f"SELECT 1 FROM T1\n-- {FILTRO_PN_PI}\nWHERE 1 = 1",
])
def test_sin_un_solo_filtro_de_prefijos_no_corre(sql):
    with pytest.raises(config.ConfigError, match="prefijos"):
        consultas.sql_prefijos_cxp(sql, ("PN", "PI", "PE"))


@pytest.mark.parametrize("prefijos", [(), ("pe",), ("P'E",), ("PE%",), ("",)])
def test_un_prefijo_invalido_nunca_llega_al_sql(prefijos):
    with pytest.raises(config.ConfigError, match="prefijos"):
        consultas.sql_prefijos_cxp(f"SELECT 1 FROM T1 WHERE {FILTRO_PN_PI}", prefijos)


def test_sin_cuentas_no_corre(monkeypatch):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    with pytest.raises(config.ConfigError) as exc:
        consultas.leer_parte(esquema.PARTES["cuentas_por_pagar"], _empresa("SDC", (), ()))
    assert "HANA_SDC_CUENTAS_CXP" in str(exc.value)


def test_sin_prefijos_no_corre(monkeypatch):
    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    with pytest.raises(config.ConfigError) as exc:
        consultas.leer_parte(esquema.PARTES["saldos_favor"], _empresa("SDC", ("22050550",), (), ()))
    assert "HANA_SDC_CXP_PREFIJOS" in str(exc.value)


# --- The switch (gate) and the runs (§14.3) --------------------------------------------------------


def _apagar(monkeypatch) -> None:
    """Turns the switch off explicitly: it is on when the variable is missing or empty."""
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", "false")


def _sin_variable(monkeypatch) -> None:
    """Removes the switch's variable (entorno_completo sets it to false) to test the default."""
    monkeypatch.delenv("BASES_SAP_CUENTAS_POR_PAGAR", raising=False)
    assert "BASES_SAP_CUENTAS_POR_PAGAR" not in os.environ


def test_el_interruptor_esta_encendido_por_defecto(entorno_completo, monkeypatch):
    _sin_variable(monkeypatch)
    assert config.cargar_config().conjuntos_encendidos == frozenset({CONJUNTO})


@pytest.mark.parametrize("valor", ["", "  ", "true", "1", "si", " TRUE "])
def test_el_interruptor_enciende_cuentas_por_pagar(entorno_completo, monkeypatch, valor):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", valor)
    assert config.cargar_config().conjuntos_encendidos == frozenset({CONJUNTO})


@pytest.mark.parametrize("valor", ["false", "0", "no", "n", " False "])
def test_en_false_el_interruptor_apaga_cuentas_por_pagar(entorno_completo, monkeypatch, valor):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", valor)
    assert config.cargar_config().conjuntos_encendidos == frozenset()


def test_la_nocturna_no_trae_cuentas_por_pagar_sin_el_interruptor():
    assert CONJUNTO not in {t.conjunto for t in trabajos_completos(["SGX", "SDC"], HOY, [])}


def test_con_el_interruptor_la_nocturna_trae_las_dos_partes_de_las_dos_empresas():
    trabajos = trabajos_completos(["SGX", "SDC"], HOY, [], encendidos={CONJUNTO})
    assert [(t.empresa, t.tipo, t.partes, t.fecha_corte) for t in trabajos if t.conjunto == CONJUNTO] == [
        (empresa, "completa", {"cuentas_por_pagar": "todo", "saldos_favor": "todo"}, "2026-11-29")
        for empresa in ("SGX", "SDC")]
    sin = trabajos_completos(["SGX", "SDC"], HOY, [])
    assert [t.nombre for t in trabajos if t.conjunto != CONJUNTO] == [t.nombre for t in sin]


def test_una_solicitud_trae_las_dos_partes_con_el_corte_de_hoy():
    [t] = trabajos_de_solicitudes([{"id": 9, "empresa": "SDC", "conjunto": CONJUNTO, "parte": None}], HOY)
    assert (t.conjunto, t.tipo, t.partes, t.fecha_corte, t.solicitudes) == (
        CONJUNTO, "solicitud", {"cuentas_por_pagar": "todo", "saldos_favor": "todo"}, "2026-11-30", [9])


# --- CSV folder (§14.4) ------------------------------------------------------------------------


def test_el_csv_va_en_la_carpeta_de_la_empresa_con_la_parte_en_el_nombre(tmp_path):
    c = Carpeta(tmp_path)
    momento = datetime(2026, 11, 30, 2, 5, tzinfo=config.BOGOTA)
    rutas = [c.guardar_corrida(CONJUNTO, "SGX", parte, ["a"], [[1]], momento)
             for parte in ("cuentas_por_pagar", "saldos_favor", "saldos_favor")]
    base = tmp_path / CONJUNTO / "SGX"
    assert rutas == [base / "2026-11-30_0205_cuentas_por_pagar.csv", base / "2026-11-30_0205_saldos_favor.csv",
                     base / "2026-11-30_0205_saldos_favor-2.csv"]


def test_sus_csv_se_borran_a_los_90_dias(tmp_path):
    c = Carpeta(tmp_path)
    carpeta = tmp_path / CONJUNTO / "SDC"
    carpeta.mkdir(parents=True)
    viejos = ["2026-08-01_0200_cuentas_por_pagar.csv", "2026-08-01_0200_saldos_favor-2.csv"]
    se_quedan = ["2026-09-01_0200_cuentas_por_pagar.csv", "notas.csv"]
    for nombre in viejos + se_quedan:
        (carpeta / nombre).write_text("x", encoding="utf-8")

    borrados = c.purgar_corridas(HOY)

    assert sorted(r.name for r in borrados) == sorted(viejos)
    assert sorted(r.name for r in carpeta.iterdir()) == sorted(se_quedan)


# --- End to end with the fake HANA and API -----------------------------------------------------


def _cxp(parte: str, i: int, cuenta: str, saldo: Decimal, **valores) -> dict:
    datos = {"codigo_sn": f"PN{i}", "cuenta": cuenta, "saldo": saldo, "por_pagar": -saldo,
             "trans_id": 1000 + i, "no_plazo": 1}
    return fila(parte, i, **{**datos, **valores})


def _iniciadas(e) -> list[dict]:
    return [p.datos for p in e.servidor.peticiones_a("iniciar") if p.datos and p.datos["conjunto"] == CONJUNTO]


def test_con_el_interruptor_apagado_nada_toca_cuentas_por_pagar(entorno, correos, monkeypatch):
    _apagar(monkeypatch)
    e = entorno
    assert _main(e, "--completa") == 0
    assert _main(e, "--comparar", dormir=_no_dormir) == 0
    assert _iniciadas(e) == []
    assert {x.parte for x in e.hana.ejecutadas} & set(PARTES) == set()
    assert CONJUNTO not in {p.datos["conjunto"] for p in e.servidor.peticiones_a("totales")}
    assert not (e.csv_dir / CONJUNTO).exists()


def test_con_el_interruptor_la_nocturna_envia_las_dos_empresas_y_luego_cuadra(entorno, correos, monkeypatch):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", "true")
    e = entorno
    assert _main(e, "--completa") == 0
    ayer = (AHORA.date() - timedelta(days=1)).isoformat()
    assert [(c["empresa"], c["tipo"], c["partes"], c["fecha_corte"]) for c in _iniciadas(e)] == [
        (empresa, "completa", {"cuentas_por_pagar": "todo", "saldos_favor": "todo"}, ayer)
        for empresa in ("SGX", "SDC")]
    corridas = [c for c in e.servidor.corridas.values() if c.conjunto == CONJUNTO]
    assert {(c.empresa, c.estado) for c in corridas} == {("SGX", "cerrada"), ("SDC", "cerrada")}
    for c in corridas:
        assert set(c.conteo_sap) == set(PARTES)
    for empresa in ("SGX", "SDC"):
        nombres = sorted(r.name for r in (e.csv_dir / CONJUNTO / empresa).iterdir())
        assert [n.split("_", 2)[2] for n in nombres] == ["cuentas_por_pagar.csv", "saldos_favor.csv"]

    assert _main(e, "--comparar", dormir=_no_dormir) == 0
    enviadas = [p.datos for p in e.servidor.peticiones_a("comparaciones") if p.status == 201]
    assert [(c["empresa"], c["cuadra"], c["diferencias"]) for c in enviadas if c["conjunto"] == CONJUNTO] == [
        ("SGX", True, []), ("SDC", True, [])]
    assert correos == []


def test_el_filtro_de_cada_empresa_llega_a_sap(entorno, correos, monkeypatch):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", "true")
    e = entorno
    e.hana.datos["SGX"]["cuentas_por_pagar"] = [
        _cxp("cuentas_por_pagar", 1, "22050505", Decimal("-10")),
        _cxp("cuentas_por_pagar", 2, "22100505", Decimal("-20"), trans_id=143851),  # excluded in SGX
        _cxp("cuentas_por_pagar", 3, "22050550", Decimal("-30")),  # SDC's account
        _cxp("cuentas_por_pagar", 7, "22100505", Decimal("-70"), codigo_sn="PE7"),  # PE is not SGX's
        _cxp("cuentas_por_pagar", 8, "22100505", Decimal("-80"), codigo_sn="PI8"),
    ]
    e.hana.datos["SDC"]["cuentas_por_pagar"] = [
        _cxp("cuentas_por_pagar", 4, "22050550", Decimal("-40")),
        _cxp("cuentas_por_pagar", 5, "22100505", Decimal("-50"), trans_id=143851),  # SDC excludes nothing
        _cxp("cuentas_por_pagar", 6, "22050505", Decimal("-60")),  # SGX's account
        _cxp("cuentas_por_pagar", 9, "22100505", Decimal("-90"), codigo_sn="PE9"),  # SDC's foreign vendor
        _cxp("cuentas_por_pagar", 10, "22100505", Decimal("-100"), codigo_sn="EM10"),  # no prefix of SDC
    ]
    e.hana.datos["SDC"]["saldos_favor"] = [
        _cxp("saldos_favor", 11, "13300504", Decimal("110"), codigo_sn="PE11"),  # advance to a vendor
        _cxp("saldos_favor", 12, "13301505", Decimal("120")),
        _cxp("saldos_favor", 13, "23700505", Decimal("130")),  # payroll: never
    ]
    assert _main(e, "--completa") == 0
    [sgx] = [c for c in e.servidor.corridas.values() if (c.conjunto, c.empresa) == (CONJUNTO, "SGX")]
    [sdc] = [c for c in e.servidor.corridas.values() if (c.conjunto, c.empresa) == (CONJUNTO, "SDC")]
    assert [(f["cuenta"], f["trans_id"]) for f in sgx.filas("cuentas_por_pagar")] == [
        ("22050505", 1001), ("22100505", 1008)]
    assert [(f["codigo_sn"], f["cuenta"], f["trans_id"]) for f in sdc.filas("cuentas_por_pagar")] == [
        ("PN4", "22050550", 1004), ("PN5", "22100505", 143851), ("PE9", "22100505", 1009)]
    assert [(f["codigo_sn"], f["cuenta"]) for f in sdc.filas("saldos_favor")] == [
        ("PE11", "13300504"), ("PN12", "13301505")]


def test_ninguno_deja_a_una_empresa_sin_asientos_excluidos(entorno_completo, monkeypatch):
    monkeypatch.setenv("HANA_SGX_CXP_EXCLUIR_ASIENTOS", " Ninguno ")
    cfg = config.cargar_config()
    assert cfg.hana.empresas["SGX"].cxp_excluir_asientos == ()
    cfg.validar()


def test_las_cuentas_no_aceptan_ninguno(entorno_completo, monkeypatch):
    monkeypatch.setenv("HANA_SGX_CUENTAS_CXP", "ninguno")
    cfg = config.cargar_config()
    assert cfg.hana.empresas["SGX"].cuentas_cxp == ("22050505", "22100505")
    with pytest.raises(config.ConfigError, match="HANA_SGX_CUENTAS_CXP=ninguno"):
        cfg.validar()


def test_con_el_interruptor_apagado_una_solicitud_tomada_en_la_nocturna_falla_con_el_motivo(
        entorno, correos, monkeypatch):
    # Before, it got no run and expired in silence (review of #108).
    _apagar(monkeypatch)
    e = entorno
    e.servidor.encolar_solicitud({"id": 70, "empresa": "SDC", "conjunto": CONJUNTO, "parte": None, "desde": {}})
    assert _main(e, "--completa") == 1
    assert [(c.empresa, c.tipo, c.estado, c.solicitudes) for c in e.servidor.corridas.values()
            if c.conjunto == CONJUNTO] == [("SDC", "solicitud", "fallida", [70])]
    assert e.servidor.estado_solicitudes[70] == "fallida"
    [mensaje] = [m for fallos in correos for _, m in fallos]
    assert "apagado en la nocturna" in mensaje and "BASES_SAP_CUENTAS_POR_PAGAR" in mensaje
    assert {x.parte for x in e.hana.ejecutadas} & set(PARTES) == set()


def test_con_el_interruptor_una_solicitud_tomada_en_la_nocturna_va_en_su_corrida(entorno, correos, monkeypatch):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", "true")
    e = entorno
    e.servidor.encolar_solicitud({"id": 71, "empresa": "SDC", "conjunto": CONJUNTO, "parte": None, "desde": {}})
    assert _main(e, "--completa") == 0
    assert [(c.empresa, c.tipo, c.estado, c.solicitudes) for c in e.servidor.corridas.values()
            if c.conjunto == CONJUNTO] == [("SGX", "completa", "cerrada", []), ("SDC", "completa", "cerrada", [71])]
    assert e.servidor.estado_solicitudes[71] == "terminada"


def test_sin_la_variable_la_nocturna_y_la_comparacion_llevan_cuentas_por_pagar(entorno, correos, monkeypatch):
    _sin_variable(monkeypatch)
    e = entorno
    assert _main(e, "--completa") == 0
    assert [(c["empresa"], c["tipo"]) for c in _iniciadas(e)] == [("SGX", "completa"), ("SDC", "completa")]
    assert _main(e, "--comparar", dormir=_no_dormir) == 0
    assert [p.datos["empresa"] for p in e.servidor.peticiones_a("totales") if p.datos["conjunto"] == CONJUNTO] == [
        "SGX", "SDC"]
    assert comparar.conjuntos_por_defecto(config.cargar_config()) == tuple(c for c in comparar.CONJUNTOS if c != "TESORERIA")


def test_la_lista_de_interruptores_esta_en_un_solo_lugar():
    import trabajos

    assert trabajos.CONJUNTOS_CON_INTERRUPTOR == tuple(config.INTERRUPTORES)


def test_comparar_agrupa_por_parte_y_cuenta(escenario):
    e = escenario
    e.hana.datos["SGX"]["cuentas_por_pagar"] = [
        _cxp("cuentas_por_pagar", 1, "22100505", Decimal("-100.005"), fecha_vencimiento=None),  # -> -100.01
        _cxp("cuentas_por_pagar", 2, "22050505", Decimal("-50")),
        _cxp("cuentas_por_pagar", 3, "22050505", Decimal("-0.004")),  # -> 0.00
    ]
    e.hana.datos["SGX"]["saldos_favor"] = [_cxp("saldos_favor", 4, "22050505", Decimal("25.5"))]

    comparaciones, fallos = comparar.leer_sap(e.cfg, ["SGX"], AHORA.date(), robot_vpn=e.vpn,
                                              conectar=e.hana.conectar, ahora=e.ahora, conjuntos=[CONJUNTO])

    assert fallos == []
    [c] = comparaciones
    assert (c.conjunto, c.empresa, c.desde, c.hasta) == (CONJUNTO, "SGX", None, None)
    assert {k: (g.filas, g.sumas, g.nulos) for k, g in c.sap.items()} == {
        "cxp-22050505": (2, {"saldo": "-50.00"}, {"fecha_vencimiento": 0}),
        "cxp-22100505": (1, {"saldo": "-100.01"}, {"fecha_vencimiento": 1}),
        "sf-22050505": (1, {"saldo": "25.50"}, {"fecha_vencimiento": 0}),
    }
    assert list(c.sap) == sorted(c.sap)


def test_saldos_favor_puede_llegar_vacia(entorno, correos, monkeypatch):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", "true")
    e = entorno
    e.hana.datos["SDC"]["saldos_favor"] = []
    assert _main(e, "--completa") == 0
    [sdc] = [c for c in e.servidor.corridas.values() if (c.conjunto, c.empresa) == (CONJUNTO, "SDC")]
    assert sdc.estado == "cerrada" and sdc.filas("saldos_favor") == [] and sdc.conteo_sap["saldos_favor"] == 0
    assert correos == []


def test_cuentas_por_pagar_vacia_no_se_envia(entorno, correos, monkeypatch):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", "true")
    e = entorno
    e.hana.datos["SDC"]["cuentas_por_pagar"] = []
    assert _main(e, "--completa") == 1
    # The run is only opened to report the failure (envio._abrir_y_fallar): no batch, never closed.
    [sdc] = [c for c in e.servidor.corridas.values() if (c.conjunto, c.empresa) == (CONJUNTO, "SDC")]
    assert sdc.estado == "fallida" and sdc.lotes == {}
    assert any("cuentas_por_pagar llegó con 0 filas" in m for fallos in correos for _, m in fallos)


def test_comparar_con_conjunto_explicito_compara_aunque_el_interruptor_este_apagado(entorno, correos,
                                                                                  monkeypatch):
    _apagar(monkeypatch)
    e = entorno
    _main(e, "--comparar", "--conjunto", CONJUNTO, dormir=_no_dormir)
    assert [(p.datos["conjunto"], p.datos["empresa"]) for p in e.servidor.peticiones_a("totales")] == [
        (CONJUNTO, "SGX"), (CONJUNTO, "SDC")]


def test_con_el_interruptor_la_comparacion_diaria_tambien_la_compara(entorno, correos, comparacion_diaria,
                                                                    monkeypatch):
    monkeypatch.setenv("BASES_SAP_CUENTAS_POR_PAGAR", "true")
    e = entorno
    assert _main(e, "--completa") == 0
    enviadas = [p.datos for p in e.servidor.peticiones_a("comparaciones") if p.status == 201]
    assert [(c["conjunto"], c["empresa"], c["cuadra"]) for c in enviadas] == [
        (conjunto, empresa, True) for empresa in ("SGX", "SDC")
        for conjunto in ("MAESTROS", "CARTERA", "VENTAS", CONJUNTO)]


def test_la_duracion_estimada_cuenta_cuentas_por_pagar_como_un_conjunto_mas():
    sin = comparar.duracion_estimada(2, HOY, ("MAESTROS", "CARTERA"))
    con = comparar.duracion_estimada(2, HOY, ("MAESTROS", "CARTERA", CONJUNTO))
    assert con - sin == timedelta(seconds=2 * comparar.SEGUNDOS_POR_CONJUNTO)
