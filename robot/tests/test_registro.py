from __future__ import annotations

import io
import logging
import sys
from pathlib import Path

import registro


def _registro(mensaje: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord("bases_sap.prueba", logging.INFO, __file__, 1, mensaje, args, None)


def test_un_secreto_registrado_no_sale_en_el_log() -> None:
    registro.registrar_secreto("secreto-robot-de-prueba")
    record = _registro("Firmando con %s", "secreto-robot-de-prueba")

    registro._RedactarSecretos().filter(record)

    assert record.getMessage() == "Firmando con ***"


def test_secretos_muy_cortos_no_se_registran() -> None:
    registro.registrar_secreto("abc")
    registro.registrar_secreto(None)

    assert registro._SECRETOS == []


def test_la_opcion_p_de_la_linea_de_comandos_se_oculta() -> None:
    record = _registro("Ejecutando: sccli enable -n vpn -u yo -p clave123 --password otra")

    registro._RedactarSecretos().filter(record)

    mensaje = record.getMessage()
    assert "clave123" not in mensaje
    assert "otra" not in mensaje
    assert "-p ***" in mensaje


def test_configurar_escribe_robot_log_sin_secretos(tmp_path: Path) -> None:
    logger = registro.configurar()
    try:
        registro.registrar_secreto("clave-hana-prueba")
        registro.obtener("prueba").info("Conectando con clave-hana-prueba")
        for handler in logger.handlers:
            handler.flush()

        assert logger.name == "bases_sap"
        contenido = (tmp_path / "logs" / "robot.log").read_text(encoding="utf-8")
        assert "Conectando con ***" in contenido
        assert "clave-hana-prueba" not in contenido
    finally:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def test_la_traza_de_una_excepcion_tampoco_lleva_secretos() -> None:
    registro.registrar_secreto("secreto-en-la-traza")
    try:
        raise RuntimeError("falló con secreto-en-la-traza")
    except RuntimeError:
        record = logging.LogRecord(
            "bases_sap.prueba", logging.ERROR, __file__, 1, "fallo", (), sys.exc_info()
        )

    registro._RedactarSecretos().filter(record)
    texto = logging.Formatter().format(record)

    assert "secreto-en-la-traza" not in texto
    assert "RuntimeError" in texto


def test_los_secretos_del_env_se_registran_al_cargar(entorno_completo, monkeypatch) -> None:
    import config

    monkeypatch.setenv("ALERTA_SMTP_PASSWORD", "clave-smtp-prueba")
    cfg = config.cargar_config()

    registro.registrar_secretos(cfg)

    secretos = ["clave-vpn-prueba", "clave-sgx-prueba", "clave-sdc-prueba",
                "secreto-robot-de-prueba", "clave-smtp-prueba"]
    record = _registro("Valores: %s", " ".join(secretos))
    registro._RedactarSecretos().filter(record)
    mensaje = record.getMessage()
    for secreto in secretos:
        assert secreto not in mensaje
    assert mensaje == "Valores: " + " ".join(["***"] * len(secretos))


def test_la_consola_cp1252_no_falla_con_caracteres_fuera_de_su_juego(monkeypatch) -> None:
    # The Windows console is cp1252: an arrow there used to raise UnicodeEncodeError.
    crudo = io.BytesIO()
    consola = io.TextIOWrapper(crudo, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", consola)
    errores: list[logging.LogRecord] = []
    monkeypatch.setattr(logging.Handler, "handleError", lambda self, record: errores.append(record))
    logger = registro.configurar()
    try:
        registro.obtener("prueba").info("POST /corridas → 201 en 0,4 s (año)")
        for handler in logger.handlers:
            handler.flush()

        assert errores == []
        salida = crudo.getvalue().decode("cp1252")
        assert "POST /corridas ? 201 en 0,4 s (año)" in salida
    finally:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def test_sin_consola_pythonw_solo_escribe_el_archivo(tmp_path: Path, monkeypatch) -> None:
    # pythonw.exe (the scheduled tasks) has no sys.stdout.
    monkeypatch.setattr(sys, "stdout", None)
    logger = registro.configurar()
    try:
        registro.obtener("prueba").info("Sin consola → solo archivo")
        for handler in logger.handlers:
            handler.flush()

        assert [type(h) for h in logger.handlers] == [registro.RotatingFileHandler]
        contenido = (tmp_path / "logs" / "robot.log").read_text(encoding="utf-8")
        assert "Sin consola → solo archivo" in contenido
    finally:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def test_configurar_manda_los_cierres_nativos_a_su_archivo(tmp_path: Path) -> None:
    # pythonw no tiene consola: sin esto, un cierre nativo (robot.log 2026-11-30 13:23) no deja rastro.
    logger = registro.configurar()
    try:
        [(archivo, todos)] = registro.faulthandler.activado
        assert Path(archivo.name) == tmp_path / "logs" / registro.ARCHIVO_FALLOS_NATIVOS
        assert todos is True and not archivo.closed
    finally:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def test_un_cierre_nativo_deja_la_pila_en_el_archivo(tmp_path: Path) -> None:
    import subprocess
    import textwrap

    etl = Path(registro.__file__).resolve().parent
    codigo = textwrap.dedent(f"""
        import faulthandler, os, sys
        from pathlib import Path
        sys.path.insert(0, {str(etl)!r})
        if os.name == "nt":  # sin la ventana de «dejó de funcionar»
            import ctypes
            ctypes.windll.kernel32.SetErrorMode(0x0002)
        import config, registro
        config.LOGS_DIR = Path({str(tmp_path / "logs")!r})
        registro.configurar()
        def conectar_a_hana():
            faulthandler._sigsegv()
        conectar_a_hana()
    """)
    hijo = subprocess.run([sys.executable, "-c", codigo], capture_output=True, timeout=120)
    assert hijo.returncode != 0
    texto = (tmp_path / "logs" / registro.ARCHIVO_FALLOS_NATIVOS).read_text(encoding="utf-8", errors="replace")
    assert "Fatal Python error" in texto
    assert "conectar_a_hana" in texto
