"""Llaves de TESORERIA (docs/contrato-robot.md §15.4) y lo único que el robot hace con ellas.

- **Tres archivos fuera del repo.** Cada variable de entorno trae solo la RUTA de su archivo,
  nunca la llave en texto. Cada archivo es una sola línea de base64 estándar:
    BASES_SAP_TESORERIA_LLAVE_FIRMA    la semilla Ed25519 con que el robot firma (32 bytes);
    BASES_SAP_TESORERIA_LLAVE_HUELLA   la llave HMAC de la huella (al menos 32 bytes al azar);
    BASES_SAP_TESORERIA_LLAVE_PUBLICA  la llave pública X25519 de Tesorería (32 bytes).
  Las dos del robot las crea scripts/generar_llaves_tesoreria.py. Nunca van al repo, a un `.env`,
  a un respaldo sin cifrar ni a una carpeta sincronizada; el robot se niega a leer una que esté
  dentro del repo.
- **La pública de Tesorería va fijada.** SHA256_LLAVE_PUBLICA es el SHA-256 de sus 32 bytes. Si
  el archivo no coincide, el robot no sella. Mientras sea None (la llave real todavía no existe),
  tampoco: el coordinador fija el valor real, en un commit, antes de encender TESORERIA.
- **Cuándo se leen.** cargar() lee los tres archivos una vez por sesión de SAP, antes de subir la
  VPN y solo si algún trabajo trae cuentas_bancarias (extraccion.extraer, comparar.leer_sap);
  nunca al importar. Un problema es ErrorLlaves, un ConfigError (etapa CONFIGURACION) que nombra
  la variable y el problema, nunca la ruta ni un byte de la llave, y solo hace fallar TESORERIA.
- **Sin bytes a la vista.** Ninguna llave va al log, a un mensaje de error, a un repr ni a un
  archivo de estado. Llaves oculta sus bytes en repr() y no se deja copiar ni serializar.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
from pathlib import Path
from typing import Mapping, NoReturn

from nacl.public import PublicKey, SealedBox
from nacl.signing import SigningKey

import config
import registro
from config import ConfigError

VARIABLE_FIRMA = "BASES_SAP_TESORERIA_LLAVE_FIRMA"
VARIABLE_HUELLA = "BASES_SAP_TESORERIA_LLAVE_HUELLA"
VARIABLE_PUBLICA = "BASES_SAP_TESORERIA_LLAVE_PUBLICA"
VARIABLES = (VARIABLE_FIRMA, VARIABLE_HUELLA, VARIABLE_PUBLICA)

# SHA-256, en hexadecimal minúscula, de los 32 bytes de la llave pública de Tesorería (§15.4).
# None: todavía no está fijada y el robot no sella. Lo cambia el coordinador, en un commit, con
# la llave real que entregue Tesorería, antes de encender BASES_SAP_TESORERIA.
SHA256_LLAVE_PUBLICA: str | None = None
# version_llave (§15.4): la versión del juego de llaves (la pública de Tesorería fijada arriba y
# la de firma del robot). Sube en 1 al rotar cualquiera de las dos, junto con el hash de arriba.
VERSION_LLAVE = 1

# Prefijo de los bytes de la huella y de la firma (§15.4).
PREFIJO = "TESORERIA-v1"
LARGO_SEMILLA = 32
LARGO_PUBLICA = 32
MINIMO_HUELLA = 32


class ErrorLlaves(ConfigError):
    """Una llave de TESORERIA no se pudo usar: la variable y el problema, sin ruta ni bytes."""

    def __init__(self, variable: str, problema: str) -> None:
        super().__init__(f"Llaves de TESORERIA: {variable} {problema}.")
        self.variable = variable


class Llaves:
    """Las tres llaves ya leídas, para una sesión de SAP. Sus bytes nunca salen de aquí: solo
    las operaciones del contrato (huella, sellar y firmar) y la llave pública de verificación."""

    __slots__ = ("_firma", "_huella", "_publica", "version")

    def __init__(self, semilla: bytes, huella: bytes, publica: bytes, version: int = VERSION_LLAVE) -> None:
        self._firma = SigningKey(bytes(semilla))
        self._huella = bytes(huella)
        self._publica = PublicKey(bytes(publica))
        self.version = version

    def __repr__(self) -> str:
        return f"Llaves(version_llave={self.version}, bytes ocultos)"

    __str__ = __repr__

    def __reduce_ex__(self, protocolo: object) -> NoReturn:
        raise TypeError("Las llaves de TESORERIA no se copian ni se serializan.")

    @property
    def verificacion(self) -> bytes:
        """La llave pública de verificación del robot (32 bytes; pública, no es un secreto)."""
        return bytes(self._firma.verify_key)

    def huella(self, mensaje: bytes) -> str:
        """HMAC-SHA256 con la llave de huella, en hexadecimal minúscula."""
        return hmac.new(self._huella, mensaje, hashlib.sha256).hexdigest()

    def sellar(self, contenido: bytes) -> bytes:
        """crypto_box_seal hacia la llave pública de Tesorería: solo Tesorería lo abre."""
        return SealedBox(self._publica).encrypt(contenido)

    def firmar(self, mensaje: bytes) -> bytes:
        """La firma Ed25519 separada (64 bytes) del robot."""
        return self._firma.sign(mensaje).signature


def _fallar(variable: str, problema: str) -> NoReturn:
    raise ErrorLlaves(variable, problema)


def _dentro_del_repo(ruta: Path) -> bool:
    return ruta.resolve().is_relative_to(config.ROBOT_DIR.parent.resolve())


def _leer(entorno: Mapping[str, str], variable: str, largo: int, *, exacto: bool = True) -> bytes:
    """Los bytes de la llave del archivo que nombra `variable`. Cada problema se lanza fuera de
    su `except`: la traza no encadena el error original, que trae la ruta."""
    texto_ruta = (entorno.get(variable) or "").strip()
    if not texto_ruta:
        _fallar(variable, "no está definida (va la ruta del archivo de la llave, fuera del repo)")
    ruta = Path(texto_ruta)
    if _dentro_del_repo(ruta):
        _fallar(variable, "apunta a un archivo dentro del repo; la llave va en un archivo fuera de él")
    crudo: bytes | None = None
    try:
        crudo = ruta.read_bytes()
    except OSError:
        pass
    if crudo is None:
        _fallar(variable, "apunta a un archivo que no existe o no se puede leer")
    texto: str | None = None
    try:
        texto = crudo.decode("ascii").strip()
    except UnicodeDecodeError:
        pass
    if not texto or any(c.isspace() for c in texto):
        _fallar(variable, "no trae una sola línea de base64")
    llave: bytes | None = None
    try:
        llave = base64.b64decode(texto, validate=True)
    except (binascii.Error, ValueError):
        pass
    if llave is None:
        _fallar(variable, "no trae base64 válido")
    if exacto and len(llave) != largo:
        _fallar(variable, f"no trae una llave de {largo} bytes")
    if not exacto and len(llave) < largo:
        _fallar(variable, f"trae una llave de menos de {largo} bytes")
    return llave


def revisar_fijada(publica: bytes) -> None:
    """Falla si la llave pública de Tesorería no es la fijada en SHA256_LLAVE_PUBLICA."""
    if SHA256_LLAVE_PUBLICA is None:
        _fallar(VARIABLE_PUBLICA, "no se puede usar: el robot todavía no tiene fijado el SHA-256 de la "
                                  "llave pública de Tesorería (tesoreria_llaves.SHA256_LLAVE_PUBLICA); el "
                                  "coordinador lo fija antes de encender TESORERIA")
    if not hmac.compare_digest(hashlib.sha256(publica).hexdigest(), SHA256_LLAVE_PUBLICA.strip().lower()):
        _fallar(VARIABLE_PUBLICA, "no es la llave pública de Tesorería fijada en el robot (otro SHA-256)")


def cargar(entorno: Mapping[str, str] | None = None) -> Llaves:
    """Lee las tres llaves de sus archivos (contrato §15.4) y revisa la pública fijada.

    Lanza ErrorLlaves con la primera variable que falla. El base64 de las dos llaves privadas
    queda marcado como secreto del log (registro.registrar_secreto), por si acaso.
    """
    entorno = os.environ if entorno is None else entorno
    semilla = _leer(entorno, VARIABLE_FIRMA, LARGO_SEMILLA)
    huella = _leer(entorno, VARIABLE_HUELLA, MINIMO_HUELLA, exacto=False)
    publica = _leer(entorno, VARIABLE_PUBLICA, LARGO_PUBLICA)
    revisar_fijada(publica)
    for privada in (semilla, huella):
        registro.registrar_secreto(base64.b64encode(privada).decode("ascii"))
    return Llaves(semilla, huella, publica)
