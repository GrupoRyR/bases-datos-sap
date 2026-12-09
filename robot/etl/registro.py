"""Logging del robot: consola + archivo rotativo, con redacción de secretos."""
from __future__ import annotations

import faulthandler
import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from typing import IO

import config

_SECRETOS: list[str] = []
# A native crash (an access violation inside a C extension such as hdbcli) kills the process
# before any Python handler runs: robot.log ends mid-step. faulthandler writes the Python
# stack of every thread to this file in robot/logs when that happens.
ARCHIVO_FALLOS_NATIVOS = "fallos_nativos.log"
_VOLCADO: IO[str] | None = None


class _RedactarSecretos(logging.Filter):
    """Evita que una contraseña o el secreto HMAC terminen escritos en el log."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            mensaje = record.getMessage()
        except Exception:
            return True
        record.msg = _redactar(mensaje)
        record.args = ()
        # La traza de log.exception() se formatea después del filtro; se arma aquí
        # para redactarla, y el Formatter reutiliza exc_text en vez de rehacerla.
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = _redactar(record.exc_text)
        return True


def _redactar(texto: str) -> str:
    # Cualquier secreto registrado: claves de VPN, HANA y SMTP, y el secreto
    # de la llave del robot (BASES_SAP_ROBOT_SECRET).
    for secreto in _SECRETOS:
        if secreto and secreto in texto:
            texto = texto.replace(secreto, "***")
    # Cubre también el patrón  -p <algo>  de la línea de comandos
    return re.sub(r"(-p|--password)\s+\S+", r"\1 ***", texto)


def registrar_secreto(valor: str | None) -> None:
    """Marca un valor para que nunca aparezca en los logs."""
    if valor and len(valor) >= 4 and valor not in _SECRETOS:
        _SECRETOS.append(valor)


def registrar_secretos(cfg: config.Config) -> None:
    """Marca todos los secretos del robot/.env apenas carga la configuración.

    Cada módulo vuelve a registrar el suyo donde lo usa (vpn, hana, notificar,
    api); esto cubre lo que se escriba en el log antes de llegar ahí.
    """
    registrar_secreto(cfg.vpn.password)
    for empresa in cfg.hana.empresas.values():
        registrar_secreto(empresa.password)
    registrar_secreto(cfg.api.secret)
    registrar_secreto(cfg.alertas.smtp_password)


class _ConsolaSegura(logging.StreamHandler):
    """Console handler that never fails on characters the console cannot encode.

    The Windows console is usually cp1252: a message with "→" would raise
    UnicodeEncodeError there. Those characters are written as "?" instead; the
    log file keeps them, since it is UTF-8.
    """

    def format(self, record: logging.LogRecord) -> str:
        texto = super().format(record)
        codificacion = getattr(self.stream, "encoding", None) or "utf-8"
        try:
            return texto.encode(codificacion, "replace").decode(codificacion)
        except LookupError:
            return texto


def configurar(nivel: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger("bases_sap")
    if logger.handlers:
        return logger

    logger.setLevel(nivel)
    formato = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    filtro = _RedactarSecretos()

    # pythonw.exe (the scheduled tasks) has no console: only the file is written.
    if sys.stdout is not None:
        consola = _ConsolaSegura(sys.stdout)
        consola.setFormatter(formato)
        consola.addFilter(filtro)
        logger.addHandler(consola)

    # config.LOGS_DIR se lee aquí (no al importar) para que las pruebas lo cambien.
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    archivo = RotatingFileHandler(
        config.LOGS_DIR / "robot.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=10,
        encoding="utf-8",
    )
    archivo.setFormatter(formato)
    archivo.addFilter(filtro)
    logger.addHandler(archivo)

    _volcado_nativo()
    return logger


def _volcado_nativo() -> None:
    """Sends the stack of a native crash to logs/fallos_nativos.log (pythonw has no stderr).

    The file only gets text when the process crashes; its time is the file's modification
    time. Failing to open it never stops the robot.
    """
    global _VOLCADO
    try:
        if _VOLCADO is None or _VOLCADO.closed:
            _VOLCADO = open(config.LOGS_DIR / ARCHIVO_FALLOS_NATIVOS, "a", encoding="utf-8")
        faulthandler.enable(file=_VOLCADO, all_threads=True)
    except (OSError, ValueError, RuntimeError):
        logging.getLogger("bases_sap").warning("No se pudo activar el registro de cierres nativos.",
                                               exc_info=True)


def obtener(nombre: str) -> logging.Logger:
    return logging.getLogger(f"bases_sap.{nombre}")
