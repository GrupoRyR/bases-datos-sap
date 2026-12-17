"""Crea las dos llaves de TESORERIA del robot (docs/contrato-robot.md §15.4) en una carpeta.

Uso, desde robot\\ (una vez, en el PC de TI, con una carpeta que ya exista FUERA del repo):

    .venv\\Scripts\\python.exe scripts\\generar_llaves_tesoreria.py D:\\llaves-robot

Crea tres archivos, cada uno con una línea de base64 estándar:
    tesoreria_firma.key   la semilla Ed25519 con que el robot firma (32 bytes). PRIVADA.
    tesoreria_firma.pub   la llave pública de verificación de esa firma (32 bytes). Pública:
                          la reciben la API y Tesorería.
    tesoreria_huella.key  la llave HMAC de la huella (32 bytes al azar). PRIVADA.

- Nunca sobrescribe: si alguno de los tres ya existe, no crea ninguno.
- Se niega a escribir dentro del repo. Tampoco van a un `.env`, a un respaldo sin cifrar ni a
  una carpeta sincronizada.
- Nunca muestra una llave privada: solo los nombres de los archivos, la llave pública de
  verificación y su SHA-256 (los dos son públicos; con el SHA-256 Tesorería la fija).
- La llave pública de Tesorería no sale de aquí: la entrega Tesorería.

Después, las rutas de tesoreria_firma.key y tesoreria_huella.key van en
BASES_SAP_TESORERIA_LLAVE_FIRMA y BASES_SAP_TESORERIA_LLAVE_HUELLA (robot/LEEME.md, punto 10).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import secrets
import sys
from pathlib import Path

from nacl.signing import SigningKey

FIRMA = "tesoreria_firma.key"
VERIFICACION = "tesoreria_firma.pub"
HUELLA = "tesoreria_huella.key"
ARCHIVOS = (FIRMA, VERIFICACION, HUELLA)
LARGO_HUELLA = 32
REPO_DIR = Path(__file__).resolve().parents[2]


def _linea(datos: bytes) -> str:
    return base64.b64encode(datos).decode("ascii") + "\n"


def _escribir(ruta: Path, texto: str) -> None:
    # "x": falla si el archivo ya existe, así nunca se pisa una llave.
    with open(ruta, "x", encoding="ascii", newline="") as archivo:
        archivo.write(texto)


def _error(mensaje: str) -> int:
    print(f"No se crearon las llaves: {mensaje}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Crea las llaves de firma y de huella de TESORERIA del robot (contrato §15.4).")
    parser.add_argument("carpeta", help="Carpeta que ya existe, fuera del repo, donde quedan los tres archivos.")
    args = parser.parse_args(argv)

    carpeta = Path(args.carpeta)
    if not carpeta.is_dir():
        return _error("la carpeta no existe (créala antes, fuera del repo).")
    if carpeta.resolve().is_relative_to(REPO_DIR.resolve()):
        return _error("la carpeta está dentro del repo; las llaves van fuera de él.")
    existentes = [nombre for nombre in ARCHIVOS if (carpeta / nombre).exists()]
    if existentes:
        return _error(f"ya existe {', '.join(existentes)} en la carpeta; nunca se sobrescribe una llave.")

    firma = SigningKey.generate()
    verificacion = bytes(firma.verify_key)
    try:
        _escribir(carpeta / FIRMA, _linea(bytes(firma)))
        _escribir(carpeta / HUELLA, _linea(secrets.token_bytes(LARGO_HUELLA)))
        _escribir(carpeta / VERIFICACION, _linea(verificacion))
    except OSError as exc:
        return _error(f"no se pudo escribir un archivo ({type(exc).__name__}); revisa la carpeta.")

    print(f"Llaves creadas en la carpeta indicada: {FIRMA} (privada), {HUELLA} (privada) y {VERIFICACION}.")
    print(f"Llave pública de verificación (base64): {base64.b64encode(verificacion).decode('ascii')}")
    print(f"SHA-256 de la llave pública de verificación: {hashlib.sha256(verificacion).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
