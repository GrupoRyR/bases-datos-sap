"""Aislamiento de las pruebas: nunca se lee el robot/.env real ni se escribe en robot/logs."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import autoactualizar
import bloqueo
import config
import hana
import registro
import run_robot

PREFIJOS = ("SOPHOS_", "HANA_", "BASES_SAP_", "ALERTA_", "VIGILANTE_")
# The daily full comparison after a good --completa (run_robot._comparacion_diaria): off in
# every test unless it asks for the `comparacion_diaria` fixture, so the completa tests keep
# seeing only the load (one VPN session, no /totales).
_COMPARACION_DIARIA = getattr(run_robot, "_comparacion_diaria", None)


def _limpiar_variables() -> None:
    for nombre in list(os.environ):
        if nombre.startswith(PREFIJOS):
            del os.environ[nombre]


def _real_prohibido(que: str):
    def prohibido(*args, **kwargs):
        raise AssertionError(f"las pruebas nunca corren {que} de verdad: pasa uno falso")

    return prohibido


class _VolcadoFalso:
    """Stands in for the faulthandler module inside registro: records each enable()."""

    def __init__(self) -> None:
        self.activado: list[tuple] = []

    def enable(self, file, all_threads: bool = True) -> None:
        self.activado.append((file, all_threads))


@pytest.fixture(autouse=True)
def aislar_entorno(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Apunta el .env a un archivo inexistente y las carpetas a tmp_path.

    load_dotenv escribe en os.environ, así que las variables del robot se
    borran antes y después de cada prueba.
    """
    _limpiar_variables()
    monkeypatch.setattr(config, "ENV_PATH", tmp_path / "no-existe.env")
    monkeypatch.setattr(config, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(config, "QUERIES_DIR", tmp_path / "queries")
    monkeypatch.setattr(registro, "_SECRETOS", [])
    # El modo TLS de HANA se anuncia una vez por proceso: cada prueba es una ejecución nueva.
    monkeypatch.setattr(hana, "_modo_tls_avisado", False, raising=False)
    # Self-update (autoactualizar.py): no test runs the real git or a new process, and
    # robot/complementos.toml is a file in tmp (missing unless the test writes it).
    monkeypatch.setattr(autoactualizar, "git_por_defecto", _real_prohibido("git"))
    monkeypatch.setattr(autoactualizar, "lanzador_por_defecto", _real_prohibido("el proceso nuevo"))
    monkeypatch.setattr(autoactualizar, "RUTA_COMPLEMENTOS", tmp_path / "complementos.toml")
    monkeypatch.setattr(run_robot, "_comparacion_diaria", lambda *args, **kwargs: None, raising=False)
    # The lock files of the tests carry made-up pids (4242, 999): by default their owner is
    # alive, so only the 3-hour rule applies. A test of a dead owner patches this.
    monkeypatch.setattr(bloqueo, "proceso_vivo", lambda pid, desde: True, raising=False)
    # Native crashes (registro.configurar): recorded here, never redirected away from pytest's own.
    monkeypatch.setattr(registro, "faulthandler", _VolcadoFalso(), raising=False)
    monkeypatch.setattr(registro, "_VOLCADO", None, raising=False)
    yield
    if getattr(registro, "_VOLCADO", None) is not None:
        registro._VOLCADO.close()
    _limpiar_variables()
    # registro.configurar() no vuelve a configurar un logger con handlers: los de una prueba
    # que corrió el robot apuntarían al robot.log de otra carpeta temporal.
    logger = logging.getLogger("bases_sap")
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


class RelojFalso:
    """Reemplaza time.monotonic y time.sleep: dormir solo avanza el reloj."""

    def __init__(self) -> None:
        self.ahora = 1000.0
        self.esperas: list[float] = []

    def monotonic(self) -> float:
        return self.ahora

    def sleep(self, segundos: float) -> None:
        self.esperas.append(segundos)
        self.ahora += segundos


@pytest.fixture
def reloj() -> RelojFalso:
    return RelojFalso()


@pytest.fixture
def entorno_completo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Variables mínimas para que Config.validar() pase. Devuelve la ruta del CLI falso.

    CUENTAS_POR_PAGAR va encendido por defecto; aquí se apaga explícitamente para que las
    pruebas de los demás conjuntos vean solo los suyos. Las de cuentas por pagar lo encienden
    (o borran la variable para probar el valor por defecto).
    """
    cli = tmp_path / "sccli.exe"
    cli.write_text("", encoding="utf-8")
    valores = {
        "SOPHOS_CLI": str(cli),
        "SOPHOS_CONNECTION": "vpn-de-prueba",
        "SOPHOS_USER": "usuario-vpn",
        "SOPHOS_PASSWORD": "clave-vpn-prueba",
        "HANA_HOST": "hana.prueba.local",
        "HANA_SGX_USER": "usuario-sgx",
        "HANA_SGX_PASSWORD": "clave-sgx-prueba",
        "HANA_SDC_USER": "usuario-sdc",
        "HANA_SDC_PASSWORD": "clave-sdc-prueba",
        "HANA_SDC_LISTA_PRECIOS": "1",
        "BASES_SAP_API_URL": "https://bases.prueba.test/",
        "BASES_SAP_ROBOT_KEY_ID": "r2026a",
        "BASES_SAP_ROBOT_SECRET": "secreto-robot-de-prueba",
        "BASES_SAP_CUENTAS_POR_PAGAR": "false",
    }
    for nombre, valor in valores.items():
        monkeypatch.setenv(nombre, valor)
    return cli


AHORA = datetime(2026, 10, 26, 2, 0, 5, tzinfo=config.BOGOTA)


@pytest.fixture
def candado_ajeno():
    """Deja robot/state/robot.lock tomado por otro proceso (vigente a la hora AHORA)."""
    def poner(tomado_en: datetime = AHORA, pid: int = 4242) -> Path:
        ruta = config.STATE_DIR / "robot.lock"
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(json.dumps({"pid": pid, "tomado_en": tomado_en.isoformat()}), encoding="utf-8")
        return ruta

    return poner


@pytest.fixture
def correos(monkeypatch) -> list:
    """Cada llamada a notificar.avisar_fallos queda como la lista de sus fallos."""
    import notificar

    enviados: list = []
    monkeypatch.setattr(
        notificar, "avisar_fallos", lambda cfg, fallos, detalle="": enviados.append(list(fallos))
    )
    return enviados


@pytest.fixture
def escenario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """VPN, HANA y API falsas que comparten una línea de tiempo, y la carpeta en tmp.

    Las consultas son las reales de robot/queries. Cada CSV escrito o ampliado
    queda en la línea como ("csv", ruta) para revisar las dos fases con revisar_fases().
    """
    import carpeta
    import esquema
    from api import ApiCliente
    from fake_api import ApiFalsa
    from fake_hana import QUERIES, HanaFalsa, VpnFalsa, config_de_prueba, datos_archivo, datos_empresa

    monkeypatch.setattr(config, "QUERIES_DIR", QUERIES)
    linea: list = []
    vpn = VpnFalsa(linea)
    hana = HanaFalsa(
        {e: datos_empresa(e) for e in config.EMPRESAS}, linea=linea, vpn=vpn,
        archivo={e: datos_archivo(e) for e in config.EMPRESAS},
    )
    servidor = ApiFalsa(
        linea=linea, columnas_por_parte={n: p.nombres for n, p in esquema.PARTES.items()}
    )
    cfg = config_de_prueba(tmp_path / "csv")

    def nuevo_cliente(cfg_api=cfg.api) -> ApiCliente:
        return ApiCliente(cfg_api, transporte=servidor, reloj=servidor.reloj, dormir=lambda s: None)

    escribir = carpeta.escribir_csv
    anexar = carpeta.anexar_csv

    def espia(ruta, columnas, filas):
        linea.append(("csv", Path(ruta)))
        return escribir(ruta, columnas, filas)

    def espia_anexar(ruta, columnas, filas):
        linea.append(("csv", Path(ruta)))
        return anexar(ruta, columnas, filas)

    monkeypatch.setattr(carpeta, "escribir_csv", espia)
    monkeypatch.setattr(carpeta, "anexar_csv", espia_anexar)
    return SimpleNamespace(
        linea=linea,
        vpn=vpn,
        hana=hana,
        servidor=servidor,
        cliente=nuevo_cliente(),
        nuevo_cliente=nuevo_cliente,
        cfg=cfg,
        carpeta=carpeta.Carpeta(cfg.csv_dir),
        csv_dir=cfg.csv_dir,
        ahora=lambda: AHORA,
    )


@pytest.fixture
def entorno(escenario, entorno_completo, monkeypatch) -> SimpleNamespace:
    """El escenario con un .env completo (en variables) que apunta la carpeta al tmp."""
    monkeypatch.setenv("BASES_SAP_CSV_DIR", str(escenario.csv_dir))
    return escenario


@pytest.fixture
def comparacion_diaria(monkeypatch):
    """Turns the daily full comparison after a good --completa back on (see aislar_entorno)."""
    monkeypatch.setattr(run_robot, "_comparacion_diaria", _COMPARACION_DIARIA)


# TESORERIA keys of the tests (contract §15.4): fixed INVENTED bytes, never a real key.
SEMILLA_DE_PRUEBA = bytes(range(32))
HUELLA_DE_PRUEBA = bytes(range(32, 64))


def escribir_llave(ruta: Path, datos: bytes) -> Path:
    """One line of standard base64, LF, like scripts/generar_llaves_tesoreria.py writes it."""
    import base64

    ruta.write_text(base64.b64encode(datos).decode("ascii") + "\n", encoding="ascii", newline="")
    return ruta


@pytest.fixture
def llaves_tesoreria(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The three TESORERIA key files in tmp (outside the repo), their path variables set and the
    public key pinned. Tesorería's key pair is fresh in every test; `privada` opens what the
    robot sealed and `verificacion` checks what it signed."""
    import hashlib

    from nacl.public import PrivateKey
    from nacl.signing import SigningKey

    import tesoreria_llaves

    carpeta = tmp_path / "llaves"
    carpeta.mkdir()
    privada = PrivateKey.generate()
    publica = bytes(privada.public_key)
    rutas = {
        tesoreria_llaves.VARIABLE_FIRMA: escribir_llave(carpeta / "tesoreria_firma.key", SEMILLA_DE_PRUEBA),
        tesoreria_llaves.VARIABLE_HUELLA: escribir_llave(carpeta / "tesoreria_huella.key", HUELLA_DE_PRUEBA),
        tesoreria_llaves.VARIABLE_PUBLICA: escribir_llave(carpeta / "tesoreria_publica.pub", publica),
    }
    for variable, ruta in rutas.items():
        monkeypatch.setenv(variable, str(ruta))
    monkeypatch.setattr(tesoreria_llaves, "SHA256_LLAVE_PUBLICA", hashlib.sha256(publica).hexdigest())
    return SimpleNamespace(
        carpeta=carpeta, rutas=rutas, privada=privada, publica=publica,
        semilla=SEMILLA_DE_PRUEBA, huella=HUELLA_DE_PRUEBA,
        verificacion=SigningKey(SEMILLA_DE_PRUEBA).verify_key,
    )
