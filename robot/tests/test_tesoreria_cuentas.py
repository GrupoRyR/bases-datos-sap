"""TESORERIA (contract §15.4), part cuentas_bancarias, with fakes: the three key files and the
pinned public key, the part and its query, the bytes the robot fingerprints, seals and signs
(known-answer test), the number rules, the extraction and the leak test of §15.9: the invented
number never reaches a file, a log, a state file, a request or an e-mail.

Every key here is made of fixed INVENTED bytes (conftest.SEMILLA_DE_PRUEBA, HUELLA_DE_PRUEBA) or
generated fresh in the test (Tesorería's key pair); every value is invented.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import logging
import pickle
import sqlite3
import traceback
from datetime import datetime, timezone

import pytest
from nacl.public import PrivateKey, SealedBox

import config
import esquema
import extraccion
import notificar
import registro
import tesoreria
import tesoreria_llaves
from conftest import AHORA, HUELLA_DE_PRUEBA, SEMILLA_DE_PRUEBA, escribir_llave
from fake_hana import NUMEROS_DE_PRUEBA, QUERIES, columnas_select, cuenta, revisar_fases
from tesoreria_llaves import VARIABLE_FIRMA, VARIABLE_HUELLA, VARIABLE_PUBLICA, ErrorLlaves
from test_run_robot import _main
from trabajos import Trabajo

CONJUNTO = "TESORERIA"
PARTE = "cuentas_bancarias"
SQL = QUERIES / "tesoreria" / "cuentas_bancarias.sql"
# Contract §15.4, in the order of its table; the required ones in bold there.
COLUMNAS = ["codigo_socio", "id_cuenta", "banco_codigo", "banco_nombre", "tipo_cuenta", "por_defecto",
            "ultimos4", "huella", "cifrado", "firma", "version_llave", "firmado_en", "activo"]
OBLIGATORIAS = set(COLUMNAS) - {"banco_nombre", "tipo_cuenta"}
# The invented number of §15.9.
SECRETO = "000012345678"
FIRMADO = datetime(2026, 12, 14, 7, 2, 15, tzinfo=timezone.utc)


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


# --- Part and query (§15.4) ------------------------------------------------------------------------


def test_la_parte_tiene_las_columnas_del_contrato_y_ninguna_es_el_numero():
    parte = esquema.PARTES[PARTE]
    assert (parte.conjunto, parte.consulta, parte.llave, parte.modo_solicitud, parte.incremental) == (
        CONJUNTO, "tesoreria/cuentas_bancarias.sql", ("codigo_socio", "id_cuenta"), "todo", False)
    assert parte.nombres == COLUMNAS
    assert {c.nombre for c in parte.columnas if c.requerida} == OBLIGATORIAS
    assert not {"numero", "cuenta_defecto", "banco_defecto"} & set(parte.nombres)
    assert esquema.PARTES_POR_CONJUNTO[CONJUNTO] == tesoreria.PARTES == ("beneficiarios", PARTE)
    assert tesoreria.partes_que_faltan() == []


def _codigo(sql: str) -> str:
    return "\n".join(linea.split("--")[0] for linea in sql.splitlines())


def test_la_consulta_lista_sus_columnas_sin_parametros_ni_with():
    sql = SQL.read_text(encoding="utf-8")
    assert columnas_select(sql) == [c.hana for c in tesoreria.COLUMNAS_CUENTAS]
    codigo = _codigo(sql)
    assert "*" not in codigo and "?" not in codigo
    assert not codigo.lstrip().upper().startswith("WITH")
    assert "SEGUREX" not in codigo and "HBT_SDERIVADOS" not in codigo
    assert 'FROM "OCRB" R0' in codigo and 'INNER JOIN "OCRD" T0 ON T0."CardCode" = R0."CardCode"' in codigo
    assert """WHERE T0."CardType" = 'S'""" in codigo
    assert 'MIN(D."BankName")' in codigo and 'GROUP BY D."BankCode"' in codigo
    assert 'CAST(NULL AS NVARCHAR(50))                      AS "tipo_cuenta"' in codigo
    assert '\'Y\'                                             AS "activo"' in codigo
    # Only the number and the partner's default account: no IBAN or encrypted columns.
    for columna in ("IBAN", "EnAccount", "EnDflAccnt", "EncryptIV"):
        assert columna not in codigo
    # Each unknown of §15.9 carries its mark: key, number, type, active flag and the ODSC join.
    assert sql.count("VALIDAR CON EL CATÁLOGO") >= 6
    assert "the coordinator confirms the real column (§15.9)" in sql.replace("\n    -- ", " ")


def _sqlite() -> sqlite3.Connection:
    """Invented partners, banks and accounts: nothing comes from SAP."""
    con = sqlite3.connect(":memory:")
    con.execute('CREATE TABLE "OCRD" ("CardCode" TEXT, "CardType" TEXT, "BankCode" TEXT, "DflAccount" TEXT)')
    con.execute('CREATE TABLE "OCRB" ("AbsEntry" INT, "CardCode" TEXT, "BankCode" TEXT, "Account" TEXT)')
    con.execute('CREATE TABLE "ODSC" ("BankCode" TEXT, "BankName" TEXT, "CountryCod" TEXT)')
    con.executemany('INSERT INTO "OCRD" VALUES (?, ?, ?, ?)', [
        ("PN000000001", "S", "07", "0000-1234-5678"),
        ("PN000000002", "S", None, None),
        ("CL000000001", "C", "07", "000099998888"),
    ])
    con.executemany('INSERT INTO "OCRB" VALUES (?, ?, ?, ?)', [
        (7, "PN000000001", "07", "0000 1234 5678"),
        (8, "PN000000001", "51", "000087654321"),
        (9, "PN000000002", "99", "111122223333"),
        (10, "CL000000001", "07", "000099998888"),  # a customer's account: never
        (11, "XX000000001", "07", "000077776666"),  # a code that is not in OCRD: never
    ])
    con.executemany('INSERT INTO "ODSC" VALUES (?, ?, ?)', [
        ("07", "Banco siete", "CO"),
        ("07", "Banco siete exterior", "US"),  # the same code in two countries: one name
        ("51", "Banco cincuenta y uno", "CO"),
    ])
    return con


def test_la_consulta_en_sqlite_trae_una_fila_por_cuenta_de_proveedor():
    filas = _sqlite().execute(SQL.read_text(encoding="utf-8")).fetchall()
    assert filas == [
        ("PN000000001", 7, "07", "Banco siete", None, "0000 1234 5678", "07", "0000-1234-5678", "Y"),
        ("PN000000001", 8, "51", "Banco cincuenta y uno", None, "000087654321", "07", "0000-1234-5678", "Y"),
        ("PN000000002", 9, "99", None, None, "111122223333", None, None, "Y"),
    ]


# --- Known answer: fingerprint, envelope and signature (§15.4) ---------------------------------------


def _contexto(llaves=None, empresa: str = "SGX") -> tesoreria.Contexto:
    return tesoreria.Contexto(empresa, llaves or tesoreria_llaves.cargar(), lambda: FIRMADO)


def _preparar(filas, contexto=None) -> list[list]:
    columnas = [c.hana for c in tesoreria.COLUMNAS_CUENTAS]
    return tesoreria.preparar(esquema.PARTES[PARTE], columnas, [tuple(f.values()) for f in filas],
                              contexto or _contexto())


def _fila(preparada: list) -> dict:
    return dict(zip(COLUMNAS, preparada))


def test_respuesta_conocida_de_una_fila(llaves_tesoreria):
    [preparada] = _preparar([cuenta("PN000000001", 7, banco="07", tipo_cuenta="ahorros",
                                    numero="0000-1234-5678", banco_defecto="07", cuenta_defecto="000012345678",
                                    banco_nombre="Banco de prueba")])
    fila = _fila(preparada)
    huella = hmac.new(HUELLA_DE_PRUEBA, b"TESORERIA-v1|07|ahorros|000012345678", hashlib.sha256).hexdigest()
    assert {k: v for k, v in fila.items() if k not in ("cifrado", "firma")} == {
        "codigo_socio": "PN000000001", "id_cuenta": 7, "banco_codigo": "07", "banco_nombre": "Banco de prueba",
        "tipo_cuenta": "ahorros", "por_defecto": True, "ultimos4": "5678", "huella": huella,
        "version_llave": 1, "firmado_en": "2026-12-14T07:02:15Z", "activo": True,
    }
    sellado = base64.b64decode(fila["cifrado"], validate=True)
    # Tesorería's private key opens exactly the JSON of §15.4 (the contract's own example).
    assert SealedBox(llaves_tesoreria.privada).decrypt(sellado) == (
        b'{"empresa":"SGX","codigo_socio":"PN000000001","id_cuenta":7,"banco_codigo":"07",'
        b'"tipo_cuenta":"ahorros","numero":"000012345678","firmado_en":"2026-12-14T07:02:15Z"}')
    # The signed bytes: the fields, a final |, then the sealed bytes. Never the number.
    firmado = (b"TESORERIA-v1|SGX|PN000000001|7|1|07|ahorros|true|true|5678|" + huella.encode()
               + b"|2026-12-14T07:02:15Z|" + sellado)
    firma = base64.b64decode(fila["firma"], validate=True)
    assert len(firma) == 64
    llaves_tesoreria.verificacion.verify(firmado, firma)
    assert SECRETO.encode() not in firmado.split(sellado)[0]
    assert len(sellado) == 48 + len(SealedBox(llaves_tesoreria.privada).decrypt(sellado))


def test_respuesta_conocida_sin_tipo_ni_banco_y_en_otra_empresa(llaves_tesoreria):
    [preparada] = _preparar([cuenta("PN000000002", 123, banco="51", banco_nombre=None, tipo_cuenta=None,
                                    numero="ab-12.34 5678", activo="Y")], _contexto(empresa="SDC"))
    fila = _fila(preparada)
    huella = hmac.new(HUELLA_DE_PRUEBA, b"TESORERIA-v1|51||AB12345678", hashlib.sha256).hexdigest()
    assert (fila["tipo_cuenta"], fila["banco_nombre"], fila["por_defecto"], fila["ultimos4"], fila["huella"]) == (
        None, None, False, "5678", huella)
    sellado = base64.b64decode(fila["cifrado"])
    assert SealedBox(llaves_tesoreria.privada).decrypt(sellado) == (
        b'{"empresa":"SDC","codigo_socio":"PN000000002","id_cuenta":123,"banco_codigo":"51",'
        b'"tipo_cuenta":null,"numero":"AB12345678","firmado_en":"2026-12-14T07:02:15Z"}')
    llaves_tesoreria.verificacion.verify(
        b"TESORERIA-v1|SDC|PN000000002|123|1|51||false|true|5678|" + huella.encode() + b"|2026-12-14T07:02:15Z|"
        + sellado, base64.b64decode(fila["firma"]))


def test_el_sobre_es_utf8_sin_escapes():
    sobre = tesoreria.sobre("SGX", "PNÑ01", 7, "07", "ahorros", "000012345678", "2026-12-14T07:02:15Z")
    assert sobre == ('{"empresa":"SGX","codigo_socio":"PNÑ01","id_cuenta":7,"banco_codigo":"07",'
                     '"tipo_cuenta":"ahorros","numero":"000012345678","firmado_en":"2026-12-14T07:02:15Z"}'
                     ).encode("utf-8")


def test_cada_fila_se_firma_con_la_hora_utc_de_su_reloj(llaves_tesoreria):
    horas = iter([AHORA, AHORA.replace(microsecond=999_999)])
    contexto = tesoreria.Contexto("SGX", tesoreria_llaves.cargar(), lambda: next(horas))
    filas = _preparar([cuenta("PN1", 1), cuenta("PN1", 2)], contexto)
    # AHORA is 02:00:05 in Bogotá (UTC-5); the microseconds are dropped, not rounded.
    assert [_fila(f)["firmado_en"] for f in filas] == ["2026-10-26T07:00:05Z", "2026-10-26T07:00:05Z"]
    with pytest.raises(ValueError, match="zona horaria"):
        tesoreria.hora_firma(lambda: datetime(2026, 12, 14))


# --- Number rules (§15.4) ---------------------------------------------------------------------------


@pytest.mark.parametrize("crudo, normalizado", [
    ("000012345678", "000012345678"),
    ("0000 1234 5678", "000012345678"),
    ("0000-1234-5678", "000012345678"),
    ("0000.1234.5678", "000012345678"),
    (" 00-00.12 34-5678 ", "000012345678"),
    ("co12ab345678", "CO12AB345678"),
    ("1234", "1234"),
])
def test_normalizar_el_numero(crudo, normalizado):
    assert tesoreria.normalizar_numero(crudo) == normalizado
    assert tesoreria.normalizar_numero(crudo)[-4:] == normalizado[-4:]


@pytest.mark.parametrize("crudo", ["", "   ", "123", "0000-1234-567X", "00001234567８", None])
def test_un_numero_que_no_termina_en_4_digitos_falla(crudo):
    with pytest.raises(tesoreria.NumeroInvalido):
        tesoreria.normalizar_numero(crudo)


def test_un_numero_que_no_es_texto_falla_sin_convertirlo():
    with pytest.raises(TypeError):
        tesoreria.normalizar_numero(12345678)


@pytest.mark.parametrize("banco_defecto, cuenta_defecto, esperado", [
    ("07", "0000 1234 5678", True),
    ("07", "000012345678", True),
    ("07", "0000-1234-5679", False),
    ("51", "000012345678", False),
    (None, "000012345678", False),
    ("07", None, False),
    ("07", "", False),
])
def test_por_defecto_compara_banco_y_numero_normalizado(llaves_tesoreria, banco_defecto, cuenta_defecto, esperado):
    [fila] = _preparar([cuenta("PN1", 1, banco="07", numero="0000-1234-5678", banco_defecto=banco_defecto,
                               cuenta_defecto=cuenta_defecto)])
    assert _fila(fila)["por_defecto"] is esperado


def _error_de(filas) -> tesoreria.ErrorTesoreria:
    with pytest.raises(tesoreria.ErrorTesoreria) as exc:
        _preparar(filas)
    return exc.value


@pytest.mark.parametrize("cambio, clase", [
    ({"codigo_socio": "PN|1"}, "CampoConSeparador"),
    ({"banco": "0|7"}, "CampoConSeparador"),
    ({"tipo_cuenta": "aho|rros"}, "CampoConSeparador"),
    ({"numero": f"{SECRETO}-X"}, "NumeroInvalido"),
    ({"numero": None}, "NumeroInvalido"),
    ({"numero": 12345678}, "TypeError"),
    ({"codigo_socio": None}, "ValorInvalido"),
    ({"banco": None}, "ValorInvalido"),
    ({"id_cuenta": 0}, "ValorInvalido"),
    ({"id_cuenta": f"x{SECRETO}"}, "ValorInvalido"),
    ({"activo": f"quizas {SECRETO}"}, "ValorInvalido"),
])
def test_una_fila_invalida_falla_con_solo_la_clase_la_parte_y_la_fila(llaves_tesoreria, cambio, clase):
    mala = cuenta("PN2", 2, **{k: v for k, v in cambio.items() if k not in ("codigo_socio", "id_cuenta")})
    mala.update({k: v for k, v in cambio.items() if k in ("codigo_socio", "id_cuenta")})
    exc = _error_de([cuenta("PN1", 1), mala, cuenta("PN3", 3)])
    assert str(exc) == f"Parte cuentas_bancarias, fila 2: {clase}."
    assert (exc.clase, exc.parte, exc.fila) == (clase, PARTE, 2)
    assert exc.etapa == ("EXTRACCION" if clase == "TypeError" else "VALIDACION")
    assert exc.__cause__ is None and exc.__context__ is None


def test_una_llave_repetida_falla_sin_fila_ni_codigo(llaves_tesoreria):
    exc = _error_de([cuenta("PN1", 1), cuenta("PN1", 1, numero="000087654321")])
    assert str(exc) == "Parte cuentas_bancarias: LlaveRepetida."


def test_sin_llaves_falla_antes_de_preparar():
    with pytest.raises(tesoreria.ErrorTesoreria) as exc:
        tesoreria.preparar(esquema.PARTES[PARTE], [], [], tesoreria.Contexto("SGX"))
    assert (str(exc.value), exc.value.etapa) == ("Parte cuentas_bancarias: SinLlaves.", "CONFIGURACION")


def _sin_numeros(texto: str) -> bool:
    return not [n for n in NUMEROS_DE_PRUEBA if n in texto]


def test_un_fallo_no_deja_la_fila_cruda_en_la_traza(llaves_tesoreria):
    filas = [tuple(cuenta("PN1", 1).values()), tuple(cuenta("PN2", 2, numero=f"{SECRETO}-X").values())]
    with pytest.raises(tesoreria.ErrorTesoreria) as exc:
        tesoreria.preparar(esquema.PARTES[PARTE], [c.hana for c in tesoreria.COLUMNAS_CUENTAS], filas,
                           _contexto())
    filas.clear()  # what extraccion._parte_de_tesoreria does right after
    locales = []
    tb = exc.value.__traceback__
    while tb is not None:
        locales.append(repr(tb.tb_frame.f_locals))
        tb = tb.tb_next
    assert locales and all(SECRETO not in texto for texto in locales)
    assert _sin_numeros("".join(traceback.format_exception(exc.value)))


# --- Extraction: keys once before the VPN, raw rows dropped (§15.2 and §15.4) --------------------


def _trabajo(empresa: str = "SGX", tipo: str = "completa") -> Trabajo:
    return Trabajo(empresa=empresa, conjunto=CONJUNTO, tipo=tipo,
                   partes={"beneficiarios": "todo", PARTE: "todo"})


def _espiar_cargas(monkeypatch, linea: list) -> list:
    cargas: list = []
    original = tesoreria_llaves.cargar

    def espia(*args, **kwargs):
        cargas.append(len(linea))
        linea.append(("llaves", "cargar"))
        return original(*args, **kwargs)

    monkeypatch.setattr(tesoreria_llaves, "cargar", espia)
    return cargas


def test_extrae_las_cuentas_selladas_con_su_conteo_y_vacia_las_filas_crudas(escenario, llaves_tesoreria, monkeypatch):
    e = escenario
    cargas = _espiar_cargas(monkeypatch, e.linea)
    crudas: list = []
    leer = extraccion._leer

    def espia(*args, **kwargs):
        columnas, datos = leer(*args, **kwargs)
        crudas.append(datos)
        return columnas, datos

    monkeypatch.setattr(extraccion, "_leer", espia)
    [r] = extraccion.extraer(e.cfg, [_trabajo()], robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)
    assert r.error is None
    assert r.columnas[PARTE] == COLUMNAS
    filas = [_fila(f) for f in r.filas[PARTE]]
    assert [(f["codigo_socio"], f["id_cuenta"], f["banco_codigo"], f["por_defecto"], f["ultimos4"]) for f in filas] == [
        ("PNSGX001", 11, "07", True, "5678"), ("PNSGX001", 12, "51", False, "4321"),
        ("PNSGX002", 13, "07", False, "3333")]
    assert r.conteo_sap == {"beneficiarios": 3, PARTE: 3}
    # The keys were read once, before the VPN went up.
    assert cargas == [0] and e.linea.index(("llaves", "cargar")) < e.linea.index(("vpn", "conectar"))
    # The raw rows of both parts (the numbers among them) were emptied right after preparing them.
    assert len(crudas) == 2 and all(datos == [] for datos in crudas)
    assert _sin_numeros(repr(r))
    # Each envelope opens to its normalized number.
    numeros = [json.loads(SealedBox(llaves_tesoreria.privada).decrypt(base64.b64decode(f["cifrado"])))["numero"]
               for f in filas]
    assert numeros == ["000012345678", "000087654321", "111122223333"]


def test_sin_cuentas_bancarias_no_se_leen_llaves(escenario, monkeypatch):
    monkeypatch.setattr(tesoreria_llaves, "cargar", lambda *a, **k: pytest.fail("no debía leer llaves"))
    e = escenario
    [r] = extraccion.extraer(e.cfg, [Trabajo(empresa="SGX", conjunto=CONJUNTO, tipo="completa",
                                             partes={"beneficiarios": "todo"})],
                             robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)
    assert r.error is None


def test_sin_llaves_solo_falla_tesoreria_sin_tocar_sap(escenario):
    e = escenario
    otro = Trabajo(empresa="SGX", conjunto="CARTERA", tipo="completa", partes={"cartera": "todo"},
                   fecha_corte="2026-10-25")
    tes, cartera = extraccion.extraer(e.cfg, [_trabajo(), otro], robot_vpn=e.vpn, conectar=e.hana.conectar,
                                      ahora=e.ahora)
    assert (tes.etapa, tes.error) == ("CONFIGURACION", "Llaves de TESORERIA: BASES_SAP_TESORERIA_LLAVE_FIRMA no "
                                                       "está definida (va la ruta del archivo de la llave, fuera del repo).")
    assert cartera.error is None and cartera.filas["cartera"]
    assert not [x for x in e.hana.ejecutadas if x.parte in tesoreria.PARTES]


def test_un_error_inesperado_al_leer_las_llaves_solo_deja_su_clase(escenario, monkeypatch):
    def cargar(*args, **kwargs):
        raise OSError(f"falló con {_b64(SEMILLA_DE_PRUEBA)}")

    monkeypatch.setattr(tesoreria_llaves, "cargar", cargar)
    e = escenario
    [r] = extraccion.extraer(e.cfg, [_trabajo()], robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)
    assert (r.etapa, r.error) == ("CONFIGURACION", "Llaves de TESORERIA: error inesperado al leerlas (OSError).")


def test_solo_tesoreria_sin_llaves_no_sube_la_vpn(escenario):
    e = escenario
    [r] = extraccion.extraer(e.cfg, [_trabajo()], robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)
    assert r.etapa == "CONFIGURACION"
    assert e.vpn.conexiones == 0 and e.hana.ejecutadas == []


def test_la_parte_sin_llaves_falla_antes_de_leer_hana(escenario):
    e = escenario
    r = extraccion.Resultado(_trabajo())
    extraccion.extraer_resultados(_conexion(e), e.cfg.hana.empresas["SGX"], [r], e.ahora)
    assert (r.etapa, r.error) == ("CONFIGURACION", "Parte cuentas_bancarias: SinLlaves.")
    assert not [x for x in e.hana.ejecutadas if x.parte == PARTE]


def _conexion(e):
    from fake_hana import ConexionFalsa

    e.vpn.arriba = True
    return ConexionFalsa(e.hana, "SGX", e.cfg.hana.empresas["SGX"].esquema)


# --- Leak test of §15.9 (TB-05): a whole robot cycle through the fakes ------------------------------


class _SmtpFalso:
    """Records every e-mail the robot sends, with its full text."""

    enviados: list[str] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None

    def starttls(self, context=None) -> None:
        pass

    def login(self, usuario, clave) -> None:
        pass

    def send_message(self, msg) -> None:
        # Decoded too: quoted-printable could split a number across a soft line break.
        _SmtpFalso.enviados.append(f"{msg.as_string()}\n{msg['Subject']}\n{msg.get_content()}")


@pytest.fixture
def ciclo(entorno, llaves_tesoreria, comparacion_diaria, monkeypatch):
    """TESORERIA on with its keys, the daily comparison on, real e-mails to a fake SMTP and the
    fake API checking each signature with the robot's verification key."""
    monkeypatch.setenv("BASES_SAP_TESORERIA", "true")
    monkeypatch.setenv("ALERTA_SMTP_HOST", "smtp.prueba.test")
    monkeypatch.setenv("ALERTA_DESTINATARIOS", "ti@prueba.test")
    _SmtpFalso.enviados = []
    monkeypatch.setattr(notificar.smtplib, "SMTP", _SmtpFalso)
    entorno.servidor.llave_verificacion = bytes(llaves_tesoreria.verificacion)
    return entorno


def _todo_lo_que_salio(e, tmp_path, caplog, capsys) -> list[str]:
    """Every file the robot left in tmp (CSV dir, logs, state), every request body and header,
    every e-mail, every log record (with its traceback) and the console."""
    textos: list[str] = []
    for ruta in tmp_path.rglob("*"):
        if ruta.is_file() and "llaves" not in ruta.parts:
            textos.append(ruta.read_bytes().decode("utf-8", "replace"))
    assert (config.LOGS_DIR / "robot.log").is_file() and (config.STATE_DIR / "ultima_ejecucion.json").is_file()
    for peticion in e.servidor.peticiones:
        textos += [json.dumps(peticion.datos, ensure_ascii=False), json.dumps(peticion.headers),
                   peticion.cuerpo.decode("latin-1")]
    textos += _SmtpFalso.enviados
    textos += [rec.getMessage() for rec in caplog.records] + [rec.exc_text or "" for rec in caplog.records]
    salida = capsys.readouterr()
    textos += [salida.out, salida.err]
    return textos


def _corridas_tesoreria(e) -> list:
    return [c for c in e.servidor.corridas.values() if c.conjunto == CONJUNTO]


def test_el_numero_no_sale_del_robot_en_un_ciclo_bueno(ciclo, tmp_path, caplog, capsys, monkeypatch, llaves_tesoreria):
    e = ciclo
    cargas = _espiar_cargas(monkeypatch, e.linea)
    with caplog.at_level(logging.DEBUG, logger="bases_sap"):
        assert _main(e, "--completa") == 0
        # A log record with a full traceback (exc_info) is written to robot.log too (§15.2).
        registro.obtener("prueba").exception("Traza de prueba.", exc_info=tesoreria.ErrorTesoreria(
            "NumeroInvalido", PARTE, 2, "VALIDACION"))
    revisar_fases(e.linea)
    tes = _corridas_tesoreria(e)
    assert [(c.empresa, c.tipo, c.estado) for c in tes] == [("SGX", "completa", "cerrada"), ("SDC", "completa", "cerrada")]
    for corrida in tes:
        assert corrida.conteo_sap == {"beneficiarios": 3, PARTE: 3} == corrida.total_filas()
        # The run really carried the numbers: sealed, each opening to its normalized number.
        assert sorted(json.loads(SealedBox(llaves_tesoreria.privada).decrypt(base64.b64decode(f["cifrado"])))["numero"]
                      for f in corrida.filas(PARTE)) == ["000012345678", "000087654321", "111122223333"]
    # The daily comparison read TESORERIA again, with its own key load before its own VPN.
    assert [(c["conjunto"], c["empresa"], c["cuadra"]) for c in
            (p.datos for p in e.servidor.peticiones_a("comparaciones")) if c["conjunto"] == CONJUNTO] == [
        (CONJUNTO, "SGX", True), (CONJUNTO, "SDC", True)]
    conexiones = [i for i, x in enumerate(e.linea) if x == ("vpn", "conectar")]
    assert len(cargas) == 2 and cargas[0] < conexiones[0] < cargas[1] < conexiones[1]
    assert _SmtpFalso.enviados == []
    textos = _todo_lo_que_salio(e, tmp_path, caplog, capsys)
    assert any("Traza de prueba." in t for t in textos)
    assert [t[:80] for t in textos if not _sin_numeros(t)] == []


def _ciclo_que_falla(e, tmp_path, caplog, capsys) -> list[str]:
    with caplog.at_level(logging.DEBUG, logger="bases_sap"):
        assert _main(e, "--completa") == 1
    tes = _corridas_tesoreria(e)
    assert [(c.empresa, c.estado) for c in tes] == [("SGX", "fallida"), ("SDC", "fallida")]
    otras = [c for c in e.servidor.corridas.values() if c.conjunto != CONJUNTO]
    assert otras and all(c.estado == "cerrada" for c in otras)  # the other datasets went on
    assert len(_SmtpFalso.enviados) == 1
    return [c.error for c in tes] + _todo_lo_que_salio(e, tmp_path, caplog, capsys)


def test_el_numero_no_sale_si_una_fila_falla(ciclo, tmp_path, caplog, capsys):
    e = ciclo
    for empresa in ("SGX", "SDC"):
        e.hana.datos[empresa][PARTE][1]["numero"] = f"{SECRETO}-X"  # normalized, it holds the number
    textos = _ciclo_que_falla(e, tmp_path, caplog, capsys)
    assert textos[:2] == ["Parte cuentas_bancarias, fila 2: NumeroInvalido."] * 2
    assert "Parte cuentas_bancarias, fila 2: NumeroInvalido." in _SmtpFalso.enviados[0]
    assert [t[:80] for t in textos if not _sin_numeros(t)] == []


def test_el_numero_no_sale_si_el_cifrado_falla_con_el_numero_en_su_texto(ciclo, tmp_path, caplog, capsys, monkeypatch):
    e = ciclo

    def sellar(self, contenido: bytes) -> bytes:
        raise RuntimeError(f"no se pudo sellar {contenido.decode('utf-8')}")  # the number in the text

    monkeypatch.setattr(tesoreria_llaves.Llaves, "sellar", sellar)
    textos = _ciclo_que_falla(e, tmp_path, caplog, capsys)
    assert textos[:2] == ["Parte cuentas_bancarias, fila 1: RuntimeError."] * 2
    assert [t[:80] for t in textos if not _sin_numeros(t)] == []


def test_sin_llaves_la_nocturna_falla_tesoreria_con_la_variable_y_sigue(ciclo, tmp_path, caplog, capsys, monkeypatch):
    e = ciclo
    monkeypatch.delenv(VARIABLE_HUELLA)
    textos = _ciclo_que_falla(e, tmp_path, caplog, capsys)
    mensaje = ("Llaves de TESORERIA: BASES_SAP_TESORERIA_LLAVE_HUELLA no está definida (va la ruta del archivo "
               "de la llave, fuera del repo).")
    assert textos[:2] == [mensaje] * 2
    assert not [x for x in e.hana.ejecutadas if x.parte in tesoreria.PARTES]
    assert [t for t in textos if _b64(SEMILLA_DE_PRUEBA) in t] == []


def test_comparar_sin_llaves_falla_solo_tesoreria_sin_vpn(ciclo, monkeypatch):
    from test_historico import _no_dormir

    e = ciclo
    monkeypatch.setattr(tesoreria_llaves, "SHA256_LLAVE_PUBLICA", None)
    assert _main(e, "--comparar", "--conjunto", CONJUNTO, dormir=_no_dormir) == 1
    assert e.vpn.conexiones == 0 and e.hana.ejecutadas == []
    assert e.servidor.peticiones_a("totales") == []


# --- Comparison: the aggregate of the fingerprints (§15.8) ------------------------------------------

_LINEAS = [("PN000000002", 3, "b" * 64), ("PN000000001", 10, "a" * 64), ("PN000000001", 9, "c" * 64)]
_COLUMNAS_AGREGADO = ["codigo_socio", "id_cuenta", "huella", "activo"]


def test_el_agregado_ordena_por_bytes_y_da_32_hexadecimales():
    filas = [[c, i, h, True] for c, i, h in _LINEAS]
    # Sorted by bytes, "PN000000001|10|..." goes before "PN000000001|9|...", not as numbers.
    assert tesoreria.agregado_cuentas(_COLUMNAS_AGREGADO, filas) == "fb1fdcf38113c8c0bef8902d9165b054"
    esperado = hashlib.sha256(
        f"PN000000001|10|{'a' * 64}\nPN000000001|9|{'c' * 64}\nPN000000002|3|{'b' * 64}".encode()).hexdigest()[:32]
    assert esperado == "fb1fdcf38113c8c0bef8902d9165b054"
    # The order of the rows does not matter.
    assert tesoreria.agregado_cuentas(_COLUMNAS_AGREGADO, filas[::-1]) == esperado


def test_el_agregado_deja_fuera_las_inactivas_y_sin_cuentas_es_el_del_vacio():
    filas = [[c, i, h, True] for c, i, h in _LINEAS] + [["PN000000003", 4, "d" * 64, False]]
    assert tesoreria.agregado_cuentas(_COLUMNAS_AGREGADO, filas) == "fb1fdcf38113c8c0bef8902d9165b054"
    assert tesoreria.agregado_cuentas(_COLUMNAS_AGREGADO, []) == "e3b0c44298fc1c149afbf4c8996fb924"
    assert tesoreria.agregado_cuentas(_COLUMNAS_AGREGADO, [["PN1", 1, "d" * 64, False]]) == \
        tesoreria.AGREGADO_SIN_CUENTAS == "e3b0c44298fc1c149afbf4c8996fb924"


def test_comparar_da_las_cuentas_activas_y_su_agregado(escenario, llaves_tesoreria, monkeypatch):
    import comparar

    e = escenario
    e.hana.datos["SGX"][PARTE].append(cuenta("PNSGX003", 14, numero="000055554444", activo="N"))
    comparaciones, fallos = comparar.leer_sap(e.cfg, ["SGX"], AHORA.date(), robot_vpn=e.vpn,
                                              conectar=e.hana.conectar, ahora=e.ahora, conjuntos=[CONJUNTO])
    assert fallos == []
    [c] = comparaciones
    # One query of the accounts, without its COUNT(*): the comparison does not count.
    assert [x.tipo for x in e.hana.ejecutadas if x.parte == PARTE] == ["todo"]
    # The same fingerprints the extraction computes, from the same single accounts query.
    [r] = extraccion.extraer(e.cfg, [_trabajo()], robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)
    huellas = {(f[0], f[1]): f[COLUMNAS.index("huella")] for f in r.filas[PARTE]}
    lineas = sorted(f"{codigo}|{id_}|{h}".encode() for (codigo, id_), h in huellas.items() if id_ != 14)
    agregado = hashlib.sha256(b"\n".join(lineas)).hexdigest()[:32]
    assert c.sap == {"beneficiarios": comparar.Grupo(2, {}, {}, {}),
                     PARTE: comparar.Grupo(3, {}, {}, {"cuentas": agregado})}


def test_un_agregado_distinto_no_cuadra_y_solo_viaja_el_agregado(ciclo):
    e = ciclo
    assert _main(e, "--completa") == 0
    corrida = _corridas_tesoreria(e)[0]
    sueltas = {f["huella"] for c in _corridas_tesoreria(e) for f in c.filas(PARTE)}
    totales = [p for p in e.servidor.peticiones if p.nombre in ("totales", "comparaciones")]
    assert totales and not [p for p in totales if any(h in json.dumps(p.datos) for h in sueltas)]
    # Change one fingerprint in what the API holds: only huellas.cuentas differs.
    corrida.lotes[max(n for n, lote in corrida.lotes.items() if lote.parte == PARTE)].rows[0][
        COLUMNAS.index("huella")] = "f" * 64
    from test_historico import _no_dormir

    assert _main(e, "--comparar", "--conjunto", CONJUNTO, "--empresa", corrida.empresa, dormir=_no_dormir) == 1
    [ultima] = [p.datos for p in e.servidor.peticiones_a("comparaciones")][-1:]
    assert ultima["conjunto"] == CONJUNTO and ultima["cuadra"] is False
    assert [d["campo"] for d in ultima["diferencias"]] == ["huellas.cuentas"]


# --- Key generation script (scripts/generar_llaves_tesoreria.py) -------------------------------------


def _script():
    import importlib.util

    ruta = config.ROBOT_DIR / "scripts" / "generar_llaves_tesoreria.py"
    spec = importlib.util.spec_from_file_location("generar_llaves_tesoreria", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_el_script_crea_las_tres_llaves_y_solo_muestra_lo_publico(tmp_path, capsys, monkeypatch):
    from nacl.signing import SigningKey

    script = _script()
    carpeta = tmp_path / "llaves"
    carpeta.mkdir()
    assert script.main([str(carpeta)]) == 0
    salida = capsys.readouterr()
    archivos = {ruta.name: ruta.read_bytes() for ruta in carpeta.iterdir()}
    assert sorted(archivos) == ["tesoreria_firma.key", "tesoreria_firma.pub", "tesoreria_huella.key"]
    for contenido in archivos.values():  # one line of base64, LF
        assert contenido.endswith(b"\n") and contenido.count(b"\n") == 1 and b"\r" not in contenido
    semilla = base64.b64decode(archivos["tesoreria_firma.key"].strip(), validate=True)
    huella = base64.b64decode(archivos["tesoreria_huella.key"].strip(), validate=True)
    verificacion = base64.b64decode(archivos["tesoreria_firma.pub"].strip(), validate=True)
    assert len(semilla) == len(huella) == len(verificacion) == 32
    assert bytes(SigningKey(semilla).verify_key) == verificacion
    # Only public values on the console: the names, the verification key and its SHA-256.
    texto = salida.out + salida.err
    assert _b64(verificacion) in texto and hashlib.sha256(verificacion).hexdigest() in texto
    assert _sin_bytes(texto, semilla, huella)
    assert str(carpeta) not in texto
    # The robot reads what the script wrote.
    tesoreria_privada = PrivateKey.generate()
    escribir_llave(carpeta / "tesoreria_publica.pub", bytes(tesoreria_privada.public_key))
    monkeypatch.setenv(VARIABLE_FIRMA, str(carpeta / "tesoreria_firma.key"))
    monkeypatch.setenv(VARIABLE_HUELLA, str(carpeta / "tesoreria_huella.key"))
    monkeypatch.setenv(VARIABLE_PUBLICA, str(carpeta / "tesoreria_publica.pub"))
    monkeypatch.setattr(tesoreria_llaves, "SHA256_LLAVE_PUBLICA",
                        hashlib.sha256(bytes(tesoreria_privada.public_key)).hexdigest())
    assert tesoreria_llaves.cargar().verificacion == verificacion


def test_el_script_crea_llaves_distintas_cada_vez(tmp_path):
    script = _script()
    contenidos = []
    for nombre in ("a", "b"):
        (tmp_path / nombre).mkdir()
        assert script.main([str(tmp_path / nombre)]) == 0
        contenidos += [(tmp_path / nombre / n).read_bytes() for n in ("tesoreria_firma.key", "tesoreria_huella.key")]
    assert len(set(contenidos)) == 4


@pytest.mark.parametrize("existente", ["tesoreria_firma.key", "tesoreria_firma.pub", "tesoreria_huella.key"])
def test_el_script_nunca_sobrescribe(tmp_path, capsys, existente):
    script = _script()
    (tmp_path / existente).write_text("llave de antes\n", encoding="ascii")
    assert script.main([str(tmp_path)]) == 2
    assert f"ya existe {existente}" in capsys.readouterr().err
    assert [r.name for r in tmp_path.iterdir()] == [existente]
    assert (tmp_path / existente).read_text(encoding="ascii") == "llave de antes\n"


def test_el_script_se_niega_dentro_del_repo_o_sin_carpeta(tmp_path, capsys):
    script = _script()
    adentro = config.ROBOT_DIR / "tests"
    antes = sorted(r.name for r in adentro.iterdir())
    assert script.main([str(adentro)]) == 2
    assert "dentro del repo" in capsys.readouterr().err
    assert sorted(r.name for r in adentro.iterdir()) == antes
    assert script.main([str(tmp_path / "no-existe")]) == 2
    assert "la carpeta no existe" in capsys.readouterr().err
    assert not (tmp_path / "no-existe").exists()
