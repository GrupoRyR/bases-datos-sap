from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

import config
from config import ConfigError, cargar_config


def test_valores_por_defecto(tmp_path: Path) -> None:
    cfg = cargar_config()

    assert cfg.csv_dir == Path(r"C:\Users\Claude\Documents\CEREBRO\SAP\BASES_DE_DATOS")
    assert cfg.franjas == ["00:00", "05:00", "06:00", "12:00", "12:30"]
    assert cfg.margen_franja_min == 15
    assert cfg.historial_documentos is False
    assert cfg.hana.port == 30015
    assert cfg.hana.timeout == 600
    assert cfg.hana.empresas["SGX"].esquema == "SEGUREX"
    assert cfg.hana.empresas["SDC"].esquema == "HBT_SDERIVADOS"
    assert cfg.vpn.timeout == 90
    assert cfg.vpn.desconectar_al_final is True
    assert cfg.api.url == ""
    assert cfg.alertas.habilitada is False
    assert (tmp_path / "logs").is_dir()
    assert (tmp_path / "state").is_dir()


def test_rutas_del_robot() -> None:
    etl = Path(config.__file__).resolve().parent
    assert config.BASE_DIR == etl
    assert config.ROBOT_DIR == etl.parent
    assert config.EMPRESAS == ("SGX", "SDC")


def test_ahora_usa_la_hora_de_bogota() -> None:
    hora = config.ahora()
    assert hora.utcoffset() == timedelta(hours=-5)


def test_cada_empresa_tiene_su_usuario_y_esquema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANA_SGX_USER", "usuario-sgx")
    monkeypatch.setenv("HANA_SGX_PASSWORD", "clave-sgx")
    monkeypatch.setenv("HANA_SDC_USER", "usuario-sdc")
    monkeypatch.setenv("HANA_SDC_PASSWORD", "clave-sdc")
    monkeypatch.setenv("HANA_SDC_SCHEMA", "OTRO_ESQUEMA")

    cfg = cargar_config()

    sgx = cfg.hana.empresas["SGX"]
    sdc = cfg.hana.empresas["SDC"]
    assert (sgx.codigo, sgx.usuario, sgx.password, sgx.esquema) == (
        "SGX", "usuario-sgx", "clave-sgx", "SEGUREX",
    )
    assert (sdc.codigo, sdc.usuario, sdc.password, sdc.esquema) == (
        "SDC", "usuario-sdc", "clave-sdc", "OTRO_ESQUEMA",
    )


def test_carga_el_archivo_env_indicado(tmp_path: Path) -> None:
    env = tmp_path / "robot.env"
    env.write_text("HANA_HOST=10.0.0.9\nBASES_SAP_ROBOT_KEY_ID=r2026b\n", encoding="utf-8")

    cfg = cargar_config(env)

    assert cfg.hana.host == "10.0.0.9"
    assert cfg.api.key_id == "r2026b"


def test_url_de_la_api_sin_barra_final(entorno_completo: Path) -> None:
    cfg = cargar_config()
    assert cfg.api.url == "https://bases.prueba.test"


def test_configuracion_completa_es_valida(entorno_completo: Path) -> None:
    cargar_config().validar()


def test_validar_lista_todo_lo_que_falta(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOPHOS_CLI", "/no/existe/sccli.exe")

    with pytest.raises(ConfigError) as error:
        cargar_config().validar()

    mensaje = str(error.value)
    for esperado in (
        "SOPHOS_CONNECTION",
        "SOPHOS_USER",
        "SOPHOS_PASSWORD",
        "SOPHOS_CLI",
        "HANA_HOST",
        "HANA_SGX_USER",
        "HANA_SGX_PASSWORD",
        "HANA_SDC_USER",
        "HANA_SDC_PASSWORD",
        "BASES_SAP_API_URL",
        "BASES_SAP_ROBOT_KEY_ID",
        "BASES_SAP_ROBOT_SECRET",
    ):
        assert esperado in mensaje


def test_validar_solo_revisa_lo_pedido(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANA_HOST", "hana.prueba.local")
    monkeypatch.setenv("HANA_SGX_USER", "usuario-sgx")
    monkeypatch.setenv("HANA_SGX_PASSWORD", "clave-sgx")

    cargar_config().validar(requiere_vpn=False, requiere_api=False, empresas=("SGX",))


def test_validar_sin_empresas_no_pide_hana(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASES_SAP_API_URL", "https://bases.prueba.test")
    monkeypatch.setenv("BASES_SAP_ROBOT_KEY_ID", "r2026a")
    monkeypatch.setenv("BASES_SAP_ROBOT_SECRET", "secreto")

    cargar_config().validar(requiere_vpn=False, empresas=())


def test_validar_rechaza_empresa_desconocida(entorno_completo: Path) -> None:
    with pytest.raises(ConfigError, match="XYZ"):
        cargar_config().validar(empresas=("XYZ",))


def test_la_api_debe_ser_https(entorno_completo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASES_SAP_API_URL", "http://bases.prueba.test")

    with pytest.raises(ConfigError, match="https://"):
        cargar_config().validar()


def test_franjas_se_normalizan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BASES_SAP_FRANJAS_BLOQUEADAS", " 6:00, 12:30 ,,23:45")

    assert cargar_config().franjas == ["06:00", "12:30", "23:45"]


def test_franja_invalida_falla_al_validar(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BASES_SAP_FRANJAS_BLOQUEADAS", "06:00,25:00,mediodia")

    with pytest.raises(ConfigError) as error:
        cargar_config().validar()

    mensaje = str(error.value)
    assert "BASES_SAP_FRANJAS_BLOQUEADAS" in mensaje
    assert "25:00" in mensaje
    assert "mediodia" in mensaje


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [("true", True), ("1", True), ("sí", True), ("Y", True),
     ("false", False), ("no", False), ("0", False), ("", False)],
)
def test_valores_booleanos(monkeypatch: pytest.MonkeyPatch, valor: str, esperado: bool) -> None:
    monkeypatch.setenv("BASES_SAP_ARCHIVO_HISTORIAL_DOCUMENTOS", valor)

    assert cargar_config().historial_documentos is esperado


def test_desconectar_vpn_al_final_se_puede_apagar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOPHOS_DISCONNECT_AL_FINAL", "false")

    assert cargar_config().vpn.desconectar_al_final is False


def test_numero_invalido_falla_al_validar(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HANA_PORT", "3OO15")

    with pytest.raises(ConfigError, match="HANA_PORT"):
        cargar_config().validar()


def test_lista_de_precios_por_defecto_solo_segurex() -> None:
    cfg = cargar_config()

    assert cfg.hana.empresas["SGX"].lista_precios == 1  # «LISTA PUBLICO»
    assert cfg.hana.empresas["SDC"].lista_precios is None  # Derivados aún no define una


def test_lista_de_precios_se_configura_por_empresa(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANA_SGX_LISTA_PRECIOS", " 3 ")
    monkeypatch.setenv("HANA_SDC_LISTA_PRECIOS", "12")

    cfg = cargar_config()

    assert cfg.hana.empresas["SGX"].lista_precios == 3
    assert cfg.hana.empresas["SDC"].lista_precios == 12


def test_lista_de_precios_invalida_falla_al_validar(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HANA_SDC_LISTA_PRECIOS", "publica")

    cfg = cargar_config()

    assert cfg.hana.empresas["SDC"].lista_precios is None
    with pytest.raises(ConfigError, match="HANA_SDC_LISTA_PRECIOS=publica"):
        cfg.validar()


def test_cuentas_de_cartera_por_defecto_son_las_de_cada_empresa() -> None:
    cfg = cargar_config()

    assert cfg.hana.empresas["SGX"].cuentas_cartera == ("13050505", "13050510", "13051005")
    assert cfg.hana.empresas["SDC"].cuentas_cartera == ("13050501", "13051005")


def test_cuentas_de_cartera_se_configuran_por_empresa(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANA_SDC_CUENTAS_CARTERA", " 13050501 , 13051005,13059999 ")

    cfg = cargar_config()

    assert cfg.hana.empresas["SDC"].cuentas_cartera == ("13050501", "13051005", "13059999")
    assert cfg.hana.empresas["SGX"].cuentas_cartera == ("13050505", "13050510", "13051005")


@pytest.mark.parametrize("valor", ["13050501;", "13050501') OR ('1'='1", "cartera", ","])
def test_cuentas_de_cartera_invalidas_fallan_al_validar(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch, valor: str
) -> None:
    monkeypatch.setenv("HANA_SDC_CUENTAS_CARTERA", valor)

    cfg = cargar_config()

    assert cfg.hana.empresas["SDC"].cuentas_cartera == ("13050501", "13051005")
    with pytest.raises(ConfigError, match="HANA_SDC_CUENTAS_CARTERA="):
        cfg.validar()


def test_alertas_habilitadas_con_host_y_destinatarios(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALERTA_SMTP_HOST", "smtp.prueba.test")
    monkeypatch.setenv("ALERTA_DESTINATARIOS", "ti@prueba.test, otro@prueba.test,")

    alertas = cargar_config().alertas

    assert alertas.habilitada is True
    assert alertas.destinatarios == ["ti@prueba.test", "otro@prueba.test"]


def test_leer_query(tmp_path: Path) -> None:
    carpeta = tmp_path / "queries" / "maestros"
    carpeta.mkdir(parents=True)
    (carpeta / "clientes.sql").write_text("SELECT 1 FROM DUMMY", encoding="utf-8")

    assert config.leer_query("maestros/clientes.sql") == "SELECT 1 FROM DUMMY"
    with pytest.raises(ConfigError, match="no_existe.sql"):
        config.leer_query("no_existe.sql")


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [("true", True), ("1", True), ("yes", True),
     ("false", False), ("0", False), ("no", False), ("NO", False), (" no ", False), ("n", False),
     ("ture", True), ("apagado", True), ("", True), (None, True)],
)
def test_bool_seguro_solo_se_apaga_con_un_no_explicito(valor: str | None, esperado: bool) -> None:
    # Un error de tipeo (HANA_ENCRYPT=ture) no debe apagar la protección sin querer.
    assert config._bool_seguro(valor, True) is esperado


def test_por_defecto_hana_cifra_y_valida_el_certificado() -> None:
    hana = cargar_config().hana

    assert hana.encrypt is True
    assert hana.validar_certificado is True


def test_el_cifrado_y_la_validacion_se_pueden_apagar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANA_ENCRYPT", "false")
    monkeypatch.setenv("HANA_SSL_VALIDATE", " No ")

    hana = cargar_config().hana

    assert hana.encrypt is False
    assert hana.validar_certificado is False


def test_un_valor_raro_deja_el_cifrado_encendido(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANA_ENCRYPT", "flase")
    monkeypatch.setenv("HANA_SSL_VALIDATE", "off?")

    hana = cargar_config().hana

    assert hana.encrypt is True
    assert hana.validar_certificado is True


# --- Vigilante ------------------------------------------------------------------------


def test_el_vigilante_sin_panel_por_defecto() -> None:
    assert cargar_config().vigilante.panel_url == ""


def test_url_del_panel_del_vigilante_sin_barra_final(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIGILANTE_PANEL_URL", " https://panel.prueba.test/ ")

    assert cargar_config().vigilante.panel_url == "https://panel.prueba.test"


def test_el_panel_del_vigilante_debe_ser_https(entorno_completo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIGILANTE_PANEL_URL", "http://panel.prueba.test")
    cfg = cargar_config()

    cfg.validar()  # solo el vigilante lo usa
    with pytest.raises(ConfigError, match="VIGILANTE_PANEL_URL debe empezar por https://"):
        cfg.validar(requiere_vigilante=True)


def test_el_vigilante_sin_panel_es_valido(entorno_completo: Path) -> None:
    cargar_config().validar(requiere_vigilante=True)


def test_el_vigilante_no_reinicia_la_vpn_por_defecto() -> None:
    assert cargar_config().vigilante.reiniciar_vpn is False


def test_la_cadena_del_vigilante_esta_apagada_por_defecto() -> None:
    vigilante = cargar_config().vigilante

    assert (vigilante.ia_carpeta, vigilante.ia_tarea) == (None, "")
    assert (vigilante.publicador_archivo, vigilante.publicador_tarea) == (None, "")
    assert vigilante.limite_tarea_min == 60
    assert vigilante.ia_configurado is False
    assert vigilante.publicador_configurado is False
    assert vigilante.cadena_configurada is False


def test_la_cadena_del_vigilante_se_lee_del_env(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VIGILANTE_IA_CARPETA", f" {tmp_path / 'ia'} ")
    monkeypatch.setenv("VIGILANTE_IA_TAREA", " SAP HANA - todo ")
    monkeypatch.setenv("VIGILANTE_PUBLICADOR_ARCHIVO", str(tmp_path / "publicador.log"))
    monkeypatch.setenv("VIGILANTE_PUBLICADOR_TAREA", "Publicador panel")
    monkeypatch.setenv("VIGILANTE_IA_HORA", " 5:30 ")
    monkeypatch.setenv("VIGILANTE_PUBLICADOR_HORA", "12:45")
    monkeypatch.setenv("VIGILANTE_LIMITE_TAREA_MIN", "45")
    cfg = cargar_config()

    vigilante = cfg.vigilante
    assert (vigilante.ia_carpeta, vigilante.ia_tarea, vigilante.ia_hora) == (
        tmp_path / "ia", "SAP HANA - todo", "05:30")
    assert (vigilante.publicador_archivo, vigilante.publicador_tarea, vigilante.publicador_hora) == (
        tmp_path / "publicador.log", "Publicador panel", "12:45",
    )
    assert vigilante.limite_tarea_min == 45
    assert vigilante.ia_configurado and vigilante.publicador_configurado and vigilante.cadena_configurada
    cfg.validar(requiere_vigilante=True)


@pytest.mark.parametrize("variable, falta", [
    ("VIGILANTE_IA_CARPETA", "VIGILANTE_IA_TAREA"),
    ("VIGILANTE_IA_TAREA", "VIGILANTE_IA_CARPETA"),
    ("VIGILANTE_PUBLICADOR_ARCHIVO", "VIGILANTE_PUBLICADOR_TAREA"),
    ("VIGILANTE_PUBLICADOR_TAREA", "VIGILANTE_PUBLICADOR_ARCHIVO"),
])
def test_un_robot_de_la_cadena_a_medias_es_error(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch, variable: str, falta: str
) -> None:
    monkeypatch.setenv(variable, "algo")
    cfg = cargar_config()

    cfg.validar()  # solo el vigilante la usa
    with pytest.raises(ConfigError, match=f"falta {falta}"):
        cfg.validar(requiere_vigilante=True)


@pytest.mark.parametrize("valor, mensaje", [
    ("0", "VIGILANTE_LIMITE_TAREA_MIN debe ser mayor que cero"),
    ("una hora", "VIGILANTE_LIMITE_TAREA_MIN=una hora"),
])
def test_limite_de_las_tareas_invalido(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch, valor: str, mensaje: str
) -> None:
    monkeypatch.setenv("VIGILANTE_LIMITE_TAREA_MIN", valor)

    with pytest.raises(ConfigError, match=mensaje):
        cargar_config().validar(requiere_vigilante=True)


@pytest.mark.parametrize("valor, esperado", [("true", True), ("1", True), ("false", False), ("", False)])
def test_reiniciar_vpn_del_vigilante(monkeypatch: pytest.MonkeyPatch, valor: str, esperado: bool) -> None:
    monkeypatch.setenv("VIGILANTE_REINICIAR_VPN", valor)

    assert cargar_config().vigilante.reiniciar_vpn is esperado


@pytest.mark.parametrize("prefijo, robot", [("VIGILANTE_IA", "IA"), ("VIGILANTE_PUBLICADOR", "PUBLICADOR")])
def test_un_robot_de_la_cadena_sin_hora_es_error(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, prefijo: str, robot: str
) -> None:
    ruta = "VIGILANTE_IA_CARPETA" if robot == "IA" else "VIGILANTE_PUBLICADOR_ARCHIVO"
    monkeypatch.setenv(ruta, str(tmp_path / "algo"))
    monkeypatch.setenv(f"{prefijo}_TAREA", "Tarea")
    cfg = cargar_config()

    with pytest.raises(ConfigError, match=f"{prefijo}_HORA"):
        cfg.validar(requiere_vigilante=True)
    monkeypatch.setenv(f"{prefijo}_HORA", "06:00")
    cargar_config().validar(requiere_vigilante=True)


@pytest.mark.parametrize("valor", ["25:00", "seis", "6h"])
def test_la_hora_de_un_robot_de_la_cadena_invalida_es_error(
    entorno_completo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, valor: str
) -> None:
    monkeypatch.setenv("VIGILANTE_IA_CARPETA", str(tmp_path / "ia"))
    monkeypatch.setenv("VIGILANTE_IA_TAREA", "SAP HANA - todo")
    monkeypatch.setenv("VIGILANTE_IA_HORA", valor)

    with pytest.raises(ConfigError, match=f"VIGILANTE_IA_HORA debe ser una hora HH:MM: {valor}"):
        cargar_config().validar(requiere_vigilante=True)
