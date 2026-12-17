"""TESORERIA (contract §15.4), part cuentas_bancarias, with fakes: the three key files and the
pinned public key.

Every key here is made of fixed INVENTED bytes (conftest.SEMILLA_DE_PRUEBA, HUELLA_DE_PRUEBA) or
generated fresh in the test (Tesorería's key pair); every value is invented.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import pickle

import pytest
from nacl.public import PrivateKey, SealedBox

import config
import registro
import tesoreria_llaves
from conftest import HUELLA_DE_PRUEBA, SEMILLA_DE_PRUEBA, escribir_llave
from tesoreria_llaves import VARIABLE_FIRMA, VARIABLE_HUELLA, VARIABLE_PUBLICA, ErrorLlaves


def _b64(datos: bytes) -> str:
    return base64.b64encode(datos).decode("ascii")


def _sin_bytes(texto: str, *llaves: bytes) -> bool:
    """True if no key shows up in the text, in base64 or in hexadecimal."""
    return not any(marca in texto for llave in llaves for marca in (_b64(llave), llave.hex()))


# --- Keys (§15.4 «Llaves») -------------------------------------------------------------------------


def test_carga_las_tres_llaves_y_hace_lo_del_contrato(llaves_tesoreria):
    llaves = tesoreria_llaves.cargar()
    assert llaves.version == tesoreria_llaves.VERSION_LLAVE == 1
    assert llaves.verificacion == bytes(llaves_tesoreria.verificacion)
    # The fingerprint is an HMAC-SHA256 with the fingerprint key, lowercase hex.
    assert llaves.huella(b"TESORERIA-v1|07||000012345678") == hmac.new(
        HUELLA_DE_PRUEBA, b"TESORERIA-v1|07||000012345678", hashlib.sha256).hexdigest()
    # Only Tesorería's private key opens what the robot sealed.
    sellado = llaves.sellar(b'{"a":1}')
    assert SealedBox(llaves_tesoreria.privada).decrypt(sellado) == b'{"a":1}'
    with pytest.raises(Exception):
        SealedBox(PrivateKey.generate()).decrypt(sellado)
    # The detached Ed25519 signature checks with the robot's public verification key.
    firma = llaves.firmar(b"mensaje")
    assert len(firma) == 64
    llaves_tesoreria.verificacion.verify(b"mensaje", firma)


def test_las_llaves_no_muestran_sus_bytes_ni_se_copian(llaves_tesoreria):
    llaves = tesoreria_llaves.cargar()
    for texto in (repr(llaves), str(llaves), f"{llaves}", repr([llaves])):
        assert texto == "Llaves(version_llave=1, bytes ocultos)" or "bytes ocultos" in texto
        assert _sin_bytes(texto, SEMILLA_DE_PRUEBA, HUELLA_DE_PRUEBA, llaves_tesoreria.publica)
    for copiar in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError, match="no se copian ni se serializan"):
            copiar(llaves)
    assert not hasattr(llaves, "__dict__")


def test_las_llaves_privadas_quedan_como_secretos_del_log(llaves_tesoreria):
    tesoreria_llaves.cargar()
    assert {_b64(SEMILLA_DE_PRUEBA), _b64(HUELLA_DE_PRUEBA)} <= set(registro._SECRETOS)
    assert _b64(llaves_tesoreria.publica) not in registro._SECRETOS


def _error() -> ErrorLlaves:
    with pytest.raises(ErrorLlaves) as exc:
        tesoreria_llaves.cargar()
    return exc.value


@pytest.mark.parametrize("variable", [VARIABLE_FIRMA, VARIABLE_HUELLA, VARIABLE_PUBLICA])
@pytest.mark.parametrize("valor", [None, "", "   "])
def test_sin_la_variable_falla_nombrandola(llaves_tesoreria, monkeypatch, variable, valor):
    if valor is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, valor)
    exc = _error()
    assert exc.variable == variable
    assert str(exc) == (f"Llaves de TESORERIA: {variable} no está definida (va la ruta del archivo de la "
                        "llave, fuera del repo).")


def _problema(variable: str, problema: str) -> str:
    return f"Llaves de TESORERIA: {variable} {problema}."


@pytest.mark.parametrize("variable", [VARIABLE_FIRMA, VARIABLE_HUELLA, VARIABLE_PUBLICA])
def test_un_archivo_que_no_existe_o_es_una_carpeta_falla(llaves_tesoreria, monkeypatch, variable):
    for ruta in (llaves_tesoreria.carpeta / "no-existe.key", llaves_tesoreria.carpeta):
        monkeypatch.setenv(variable, str(ruta))
        exc = _error()
        assert str(exc) == _problema(variable, "apunta a un archivo que no existe o no se puede leer")
        assert str(llaves_tesoreria.carpeta) not in str(exc)


@pytest.mark.parametrize("variable, contenido, problema", [
    (VARIABLE_FIRMA, _b64(bytes(31)), "no trae una llave de 32 bytes"),
    (VARIABLE_FIRMA, _b64(bytes(33)), "no trae una llave de 32 bytes"),
    (VARIABLE_PUBLICA, _b64(bytes(31)), "no trae una llave de 32 bytes"),
    (VARIABLE_HUELLA, _b64(bytes(31)), "trae una llave de menos de 32 bytes"),
    (VARIABLE_FIRMA, "esto no es base64!", "no trae una sola línea de base64"),
    (VARIABLE_FIRMA, "no-es-base64", "no trae base64 válido"),
    (VARIABLE_FIRMA, _b64(bytes(32))[:-1], "no trae base64 válido"),  # without its padding
    (VARIABLE_HUELLA, _b64(bytes(32)) + "\n" + _b64(bytes(32)), "no trae una sola línea de base64"),
    (VARIABLE_PUBLICA, "", "no trae una sola línea de base64"),
    (VARIABLE_PUBLICA, "ñ", "no trae una sola línea de base64"),
])
def test_un_archivo_con_otro_contenido_falla_sin_mostrarlo(llaves_tesoreria, variable, contenido, problema):
    llaves_tesoreria.rutas[variable].write_text(contenido, encoding="utf-8", newline="")
    exc = _error()
    assert str(exc) == _problema(variable, problema)
    assert contenido.strip() == "" or contenido.strip() not in str(exc)
    assert exc.__cause__ is None and exc.__context__ is None


def test_la_llave_de_huella_puede_ser_mas_larga(llaves_tesoreria):
    escribir_llave(llaves_tesoreria.rutas[VARIABLE_HUELLA], bytes(range(64)))
    llaves = tesoreria_llaves.cargar()
    assert llaves.huella(b"x") == hmac.new(bytes(range(64)), b"x", hashlib.sha256).hexdigest()


def test_una_llave_dentro_del_repo_se_rechaza_sin_leerla(llaves_tesoreria, monkeypatch):
    # The file does not exist: the robot refuses the path before trying to read it.
    adentro = config.ROBOT_DIR / "tesoreria_firma.key"
    monkeypatch.setenv(VARIABLE_FIRMA, str(adentro))
    assert str(_error()) == _problema(
        VARIABLE_FIRMA, "apunta a un archivo dentro del repo; la llave va en un archivo fuera de él")
    monkeypatch.setenv(VARIABLE_FIRMA, str(config.ROBOT_DIR.parent / "docs" / ".." / "x.key"))
    assert _error().variable == VARIABLE_FIRMA


def test_sin_la_publica_fijada_no_sella(llaves_tesoreria, monkeypatch):
    monkeypatch.setattr(tesoreria_llaves, "SHA256_LLAVE_PUBLICA", None)
    exc = _error()
    assert exc.variable == VARIABLE_PUBLICA
    assert "todavía no tiene fijado el SHA-256" in str(exc)
    assert "tesoreria_llaves.SHA256_LLAVE_PUBLICA" in str(exc)


def test_la_publica_fijada_en_el_codigo_es_none_hasta_que_exista_la_real():
    # The coordinator commits the real hash before switching TESORERIA on (§15.9).
    assert tesoreria_llaves.SHA256_LLAVE_PUBLICA is None


def test_otra_llave_publica_no_coincide_con_la_fijada(llaves_tesoreria):
    otra = bytes(PrivateKey.generate().public_key)
    escribir_llave(llaves_tesoreria.rutas[VARIABLE_PUBLICA], otra)
    exc = _error()
    assert str(exc) == _problema(VARIABLE_PUBLICA,
                                 "no es la llave pública de Tesorería fijada en el robot (otro SHA-256)")
    assert _sin_bytes(str(exc), otra, llaves_tesoreria.publica)
    assert hashlib.sha256(otra).hexdigest() not in str(exc)


def test_la_publica_fijada_acepta_mayusculas(llaves_tesoreria, monkeypatch):
    monkeypatch.setattr(tesoreria_llaves, "SHA256_LLAVE_PUBLICA",
                        hashlib.sha256(llaves_tesoreria.publica).hexdigest().upper())
    assert tesoreria_llaves.cargar().version == 1


def test_ningun_error_de_llaves_muestra_bytes_ni_rutas(llaves_tesoreria, monkeypatch):
    corta = bytes(range(100, 131))  # 31 bytes: too short for every key
    errores = []
    for variable in (VARIABLE_FIRMA, VARIABLE_HUELLA, VARIABLE_PUBLICA):
        llaves_tesoreria.rutas[variable].write_text(_b64(corta), encoding="ascii")
        errores.append(str(_error()))
        escribir_llave(llaves_tesoreria.rutas[variable], {
            VARIABLE_FIRMA: SEMILLA_DE_PRUEBA, VARIABLE_HUELLA: HUELLA_DE_PRUEBA,
            VARIABLE_PUBLICA: llaves_tesoreria.publica}[variable])
    monkeypatch.setattr(tesoreria_llaves, "SHA256_LLAVE_PUBLICA", "0" * 64)
    errores.append(str(_error()))
    for texto in errores:
        assert _sin_bytes(texto, SEMILLA_DE_PRUEBA, HUELLA_DE_PRUEBA, llaves_tesoreria.publica, corta)
        assert str(llaves_tesoreria.carpeta) not in texto and "tesoreria_firma.key" not in texto
