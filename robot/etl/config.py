"""Carga y validación de la configuración del robot (archivo robot/.env)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ROBOT_DIR = BASE_DIR.parent
ENV_PATH = ROBOT_DIR / ".env"
QUERIES_DIR = ROBOT_DIR / "queries"
LOGS_DIR = ROBOT_DIR / "logs"
STATE_DIR = ROBOT_DIR / "state"

# Bogotá no tiene horario de verano, así que basta un desfase fijo UTC-05:00.
# zoneinfo("America/Bogota") necesitaría el paquete tzdata en Windows.
BOGOTA = timezone(timedelta(hours=-5), "America/Bogota")

EMPRESAS = ("SGX", "SDC")
ESQUEMAS_POR_DEFECTO = {"SGX": "SEGUREX", "SDC": "HBT_SDERIVADOS"}
# Número (OPLN.ListNum) de la lista de precios pública de cada empresa. Segurex:
# la 1, «LISTA PUBLICO». Derivados todavía no tiene una definida.
LISTAS_PRECIOS_POR_DEFECTO: dict[str, int | None] = {"SGX": 1, "SDC": None}
# Cuentas contables de cartera (JDT1.Account) de cada empresa: la consulta de cartera
# es una sola y el robot se queda con estas cuentas.
CUENTAS_CARTERA_POR_DEFECTO: dict[str, tuple[str, ...]] = {
    # Segurex incluye 13050510 («Deudores comerciales difícil cobro»): con ella cuadra
    # con el informe de cartera por edades de SAP.
    "SGX": ("13050505", "13050510", "13051005"),
    "SDC": ("13050501", "13051005"),
}
# CUENTAS_POR_PAGAR (contrato §14.1): cuentas de proveedores (JDT1.Account) de cada empresa y
# asientos (JDT1.TransId) que no se traen. Segurex excluye 143851 por decisión de tesorería.
CUENTAS_CXP_POR_DEFECTO: dict[str, tuple[str, ...]] = {
    "SGX": ("22050505", "22100505"),  # proveedores nacionales y del exterior
    # Proveedor nacional y extranjero, y los anticipos a proveedores (saldo a favor: van a
    # saldos_favor). Las 2370xxxx (aportes y retenciones de nómina) no entran a propósito.
    "SDC": ("22050550", "22100505", "13300504", "13301505"),
}
CXP_EXCLUIR_ASIENTOS_POR_DEFECTO: dict[str, tuple[str, ...]] = {"SGX": ("143851",), "SDC": ()}
# Prefijos del código del socio (OCRD.CardCode) que entran a CUENTAS_POR_PAGAR. Segurex, los de
# CxPWeb (PN nacionales, PI internacionales); Derivados además PE, sus proveedores del exterior.
CXP_PREFIJOS_POR_DEFECTO: dict[str, tuple[str, ...]] = {"SGX": ("PN", "PI"), "SDC": ("PN", "PI", "PE")}
# Valor de HANA_<EMP>_CXP_EXCLUIR_ASIENTOS para no excluir ningún asiento.
NINGUNO = "ninguno"
# Conjuntos con interruptor y su variable. Apagado, el robot no manda el conjunto en la
# nocturna ni lo compara por defecto. CUENTAS_POR_PAGAR: una solicitud del conjunto o un
# --comparar --conjunto explícito sí corren aunque esté apagado (si llega una solicitud, el
# servidor ya lo admite). TESORERIA (contrato §15.1): apagado, el robot no lo conoce (ver
# trabajos.CONJUNTOS_SOLO_ENCENDIDOS).
INTERRUPTORES: dict[str, str] = {
    "CUENTAS_POR_PAGAR": "BASES_SAP_CUENTAS_POR_PAGAR",
    "TESORERIA": "BASES_SAP_TESORERIA",
}
# Valor de cada interruptor cuando su variable falta o está vacía (contrato §9).
# CUENTAS_POR_PAGAR va encendido; TESORERIA, al revés, apagado hasta que el usuario lo encienda.
ENCENDIDO_POR_DEFECTO: dict[str, bool] = {"CUENTAS_POR_PAGAR": True, "TESORERIA": False}
# Carpeta real del PC de TI, fuera del repo. En otro PC se pone BASES_SAP_CSV_DIR (LEEME).
CSV_DIR_POR_DEFECTO = r"C:\Users\Claude\Documents\CEREBRO\SAP\BASES_DE_DATOS"
FRANJAS_POR_DEFECTO = "00:00,05:00,06:00,12:00,12:30"
SOPHOS_CLI_POR_DEFECTO = r"C:\Program Files (x86)\Sophos\Connect\sccli.exe"

_RE_FRANJA = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_RE_CUENTA = re.compile(r"[0-9]+")
_RE_PREFIJO = re.compile(r"[A-Z0-9]+")
_VERDADEROS = frozenset({"1", "true", "si", "sí", "yes", "y"})


def ahora() -> datetime:
    """Hora actual de Bogotá, con zona horaria."""
    return datetime.now(BOGOTA)


class ConfigError(RuntimeError):
    """Falta configuración obligatoria o tiene un valor inválido."""


def _bool(valor: str | None, por_defecto: bool = False) -> bool:
    if valor is None or valor.strip() == "":
        return por_defecto
    return valor.strip().lower() in _VERDADEROS


def _bool_seguro(valor: str | None, por_defecto: bool) -> bool:
    """Como _bool, pero un valor que no se reconoce deja el valor por defecto:
    para banderas de seguridad, donde un error de tipeo (HANA_ENCRYPT=ture) no
    debe apagar la protección sin querer."""
    texto = (valor or "").strip().lower()
    if texto in _VERDADEROS:
        return True
    if texto in {"0", "false", "no", "n"}:
        return False
    return por_defecto


def _int(nombre: str, por_defecto: int, invalidos: list[str]) -> int:
    """Entero de la variable; si falta, el valor por defecto.

    Un valor que no es número también usa el valor por defecto, pero queda en
    `invalidos` para que validar() lo reporte en vez de ignorarlo en silencio.
    """
    valor = (os.getenv(nombre) or "").strip()
    if not valor:
        return por_defecto
    try:
        return int(valor)
    except ValueError:
        invalidos.append(f"{nombre}={valor}")
        return por_defecto


def _int_o_nada(nombre: str, por_defecto: int | None, invalidos: list[str]) -> int | None:
    """Como `_int`, pero el valor por defecto puede ser None (la variable es opcional)."""
    valor = (os.getenv(nombre) or "").strip()
    if not valor:
        return por_defecto
    try:
        return int(valor)
    except ValueError:
        invalidos.append(f"{nombre}={valor}")
        return por_defecto


def _cuentas(
    nombre: str, por_defecto: tuple[str, ...], invalidos: list[str], admite_ninguno: bool = False
) -> tuple[str, ...]:
    """Cuentas separadas por coma; si la variable falta o está vacía, las de por defecto.

    Una cuenta que no sea solo dígitos usa las de por defecto, pero queda en `invalidos`:
    el robot pone estas cuentas dentro de la consulta, así que no admite otra cosa. Con
    `admite_ninguno` (los asientos excluidos), `ninguno` deja la lista vacía: vacía, la
    variable ya quiere decir «las de por defecto».
    """
    valor = (os.getenv(nombre) or "").strip()
    if not valor:
        return por_defecto
    if admite_ninguno and valor.lower() == NINGUNO:
        return ()
    cuentas = tuple(c.strip() for c in valor.split(",") if c.strip())
    if not cuentas or not all(_RE_CUENTA.fullmatch(c) for c in cuentas):
        invalidos.append(f"{nombre}={valor}")
        return por_defecto
    return cuentas


def _prefijos(nombre: str, por_defecto: tuple[str, ...], invalidos: list[str]) -> tuple[str, ...]:
    """Prefijos del código del socio separados por coma; si la variable falta o está vacía, los
    de por defecto. Como en _cuentas, un valor que no sean solo mayúsculas y dígitos usa los de
    por defecto y queda en `invalidos`: el robot los pone dentro de la consulta."""
    valor = (os.getenv(nombre) or "").strip()
    if not valor:
        return por_defecto
    prefijos = tuple(p.strip() for p in valor.split(",") if p.strip())
    if not prefijos or not all(_RE_PREFIJO.fullmatch(p) for p in prefijos):
        invalidos.append(f"{nombre}={valor}")
        return por_defecto
    return prefijos


def variable_lista_precios(empresa: str) -> str:
    """Nombre de la variable con el número de la lista de precios pública de la empresa."""
    return f"HANA_{empresa}_LISTA_PRECIOS"


def variable_cuentas_cartera(empresa: str) -> str:
    """Nombre de la variable con las cuentas de cartera de la empresa."""
    return f"HANA_{empresa}_CUENTAS_CARTERA"


def variable_cuentas_cxp(empresa: str) -> str:
    """Nombre de la variable con las cuentas de proveedores de CUENTAS_POR_PAGAR de la empresa."""
    return f"HANA_{empresa}_CUENTAS_CXP"


def variable_cxp_excluir_asientos(empresa: str) -> str:
    """Nombre de la variable con los asientos (TransId) que CUENTAS_POR_PAGAR no trae."""
    return f"HANA_{empresa}_CXP_EXCLUIR_ASIENTOS"


def variable_cxp_prefijos(empresa: str) -> str:
    """Nombre de la variable con los prefijos del código del socio de CUENTAS_POR_PAGAR."""
    return f"HANA_{empresa}_CXP_PREFIJOS"


def _encendidos() -> frozenset[str]:
    """Conjuntos de INTERRUPTORES encendidos. Con la variable ausente o vacía vale
    ENCENDIDO_POR_DEFECTO del conjunto; con un valor, solo true (1, si, yes...) lo enciende y
    cualquier otro (false, 0, no...) lo apaga."""
    return frozenset(
        c for c, nombre in INTERRUPTORES.items() if _bool(os.getenv(nombre), ENCENDIDO_POR_DEFECTO[c])
    )


def _texto(nombre: str, por_defecto: str = "") -> str:
    """Valor sin espacios; si la variable falta o está vacía, el valor por defecto."""
    return (os.getenv(nombre) or "").strip() or por_defecto


def _hora(nombre: str) -> str:
    """Hora HH:MM de la variable, con dos dígitos ("5:30" -> "05:30"); tal cual si no es una
    hora (Config.validar lo dice), o "" si falta."""
    valor = _texto(nombre)
    m = _RE_FRANJA.match(valor)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else valor


def _ruta_o_nada(nombre: str) -> Path | None:
    """Ruta de la variable, o None si falta o está vacía."""
    valor = _texto(nombre)
    return Path(valor) if valor else None


def _franjas(valor: str) -> list[str]:
    """Convierte "6:00, 12:30" en ["06:00", "12:30"].

    Las entradas inválidas se conservan tal cual para que validar() las reporte.
    """
    franjas: list[str] = []
    for parte in valor.split(","):
        parte = parte.strip()
        if not parte:
            continue
        m = _RE_FRANJA.match(parte)
        franjas.append(f"{int(m.group(1)):02d}:{m.group(2)}" if m else parte)
    return franjas


@dataclass(frozen=True)
class VpnConfig:
    cli: Path
    conexion: str
    usuario: str
    password: str
    timeout: int
    desconectar_al_final: bool


@dataclass(frozen=True)
class EmpresaHana:
    codigo: str
    usuario: str
    password: str
    esquema: str
    # Número de la lista de precios pública (OPLN.ListNum); None: la empresa no tiene.
    lista_precios: int | None = None
    # Cuentas de cartera de la empresa (JDT1.Account); cargar_config() siempre las llena.
    cuentas_cartera: tuple[str, ...] = ()
    # CUENTAS_POR_PAGAR (contrato §14.1): cuentas de proveedores (JDT1.Account), asientos
    # (JDT1.TransId) que no se traen y prefijos del código del socio (OCRD.CardCode) que sí;
    # cargar_config() siempre las llena.
    cuentas_cxp: tuple[str, ...] = ()
    cxp_excluir_asientos: tuple[str, ...] = ()
    cxp_prefijos: tuple[str, ...] = ()

    @property
    def variable_lista_precios(self) -> str:
        return variable_lista_precios(self.codigo)

    @property
    def variable_cuentas_cartera(self) -> str:
        return variable_cuentas_cartera(self.codigo)

    @property
    def variable_cuentas_cxp(self) -> str:
        return variable_cuentas_cxp(self.codigo)

    @property
    def variable_cxp_prefijos(self) -> str:
        return variable_cxp_prefijos(self.codigo)

    @property
    def sin_precios(self) -> bool:
        """Sin lista pública no se piden precios: su MAESTROS va sin la parte precios (contrato §4.1)."""
        return self.lista_precios is None

    def error_sin_precios(self) -> ConfigError:
        """Lo que falla cuando, aun así, alguien pide los precios de esta empresa."""
        return ConfigError(
            f"{self.codigo} no tiene lista de precios pública definida: pon su número en "
            f"{self.variable_lista_precios} (robot/.env). El número sale de "
            f"_DIAGNOSTICO\\{self.codigo}\\listas_precios."
        )


@dataclass(frozen=True)
class HanaConfig:
    host: str
    port: int
    timeout: int
    empresas: dict[str, EmpresaHana] = field(default_factory=dict)
    # TLS hacia HANA. Se apaga desde robot/.env solo si el servidor no lo soporta.
    encrypt: bool = True
    validar_certificado: bool = True

    def sin_precios(self) -> frozenset[str]:
        """Códigos de las empresas sin lista de precios pública."""
        return frozenset(c for c, e in self.empresas.items() if e.sin_precios)


@dataclass(frozen=True)
class ApiConfig:
    url: str  # base de la app, sin barra final (contrato §2)
    key_id: str
    secret: str


@dataclass(frozen=True)
class AlertaConfig:
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    destinatarios: list[str] = field(default_factory=list)

    @property
    def habilitada(self) -> bool:
        return bool(self.smtp_host and self.destinatarios)


@dataclass(frozen=True)
class VigilanteConfig:
    # Base del panel (sin barra final). Opcional: si está, el vigilante también prueba
    # que responda antes de dar por buena la salida a internet.
    panel_url: str = ""
    # Si no hay salida a internet y la VPN Sophos sigue conectada (túnel completo pegado
    # tras una desconexión sucia), la baja con sccli y vuelve a probar. Apagado por defecto.
    reiniciar_vpn: bool = False
    # Cadena de los otros robots (apagada mientras no se configure). Un robot de la cadena
    # cuenta solo con las dos variables: la ruta con que se mide si está al día y el nombre
    # de su tarea programada.
    # Cada uno lleva también su hora (HH:MM): desde ella ya debería estar el archivo de hoy.
    # Antes, el de ayer todavía está al día (su robot no ha corrido hoy).
    # «SAP HANA - todo»: carpeta de sus archivos ia_*.
    ia_carpeta: Path | None = None
    ia_tarea: str = ""
    ia_hora: str = ""
    # Publicador del panel: archivo que toca en cada corrida (su log o su estado).
    publicador_archivo: Path | None = None
    publicador_tarea: str = ""
    publicador_hora: str = ""
    # Minutos que se espera a que termine cada tarea lanzada.
    limite_tarea_min: int = 60

    @property
    def ia_configurado(self) -> bool:
        return self.ia_carpeta is not None and bool(self.ia_tarea)

    @property
    def publicador_configurado(self) -> bool:
        return self.publicador_archivo is not None and bool(self.publicador_tarea)

    @property
    def cadena_configurada(self) -> bool:
        return self.ia_configurado or self.publicador_configurado


@dataclass(frozen=True)
class Config:
    vpn: VpnConfig
    hana: HanaConfig
    api: ApiConfig
    csv_dir: Path
    franjas: list[str]
    margen_franja_min: int
    historial_documentos: bool
    alertas: AlertaConfig
    numeros_invalidos: tuple[str, ...] = ()
    # HANA_<EMP>_CXP_PREFIJOS con un valor que no son mayúsculas y dígitos (`variable=valor`).
    prefijos_invalidos: tuple[str, ...] = ()
    # Conjuntos de INTERRUPTORES encendidos (van en la nocturna y en la comparación por defecto).
    conjuntos_encendidos: frozenset[str] = frozenset()
    vigilante: VigilanteConfig = field(default_factory=VigilanteConfig)

    def validar(
        self,
        *,
        requiere_vpn: bool = True,
        requiere_api: bool = True,
        requiere_vigilante: bool = False,
        empresas: Iterable[str] = EMPRESAS,
    ) -> None:
        """Lanza ConfigError con un mensaje accionable si falta algo."""
        faltantes: list[str] = []
        empresas = tuple(empresas)

        if requiere_vpn:
            if not self.vpn.conexion:
                faltantes.append("SOPHOS_CONNECTION (perfil de la VPN Sophos, ej: 20.186.106.194)")
            if not self.vpn.usuario:
                faltantes.append("SOPHOS_USER (usuario de la VPN Sophos)")
            if not self.vpn.password:
                faltantes.append("SOPHOS_PASSWORD (contraseña de la VPN Sophos)")
            if not self.vpn.cli.exists():
                faltantes.append(f"SOPHOS_CLI apunta a un archivo inexistente: {self.vpn.cli}")

        if empresas and not self.hana.host:
            faltantes.append("HANA_HOST (IP o nombre del servidor SAP HANA)")
        for codigo in empresas:
            empresa = self.hana.empresas.get(codigo)
            if empresa is None:
                faltantes.append(
                    f"Empresa desconocida: {codigo} (las válidas son {', '.join(EMPRESAS)})"
                )
                continue
            if not empresa.usuario:
                faltantes.append(f"HANA_{codigo}_USER (usuario de HANA de {codigo})")
            if not empresa.password:
                faltantes.append(f"HANA_{codigo}_PASSWORD (contraseña de HANA de {codigo})")
            if not empresa.esquema:
                faltantes.append(f"HANA_{codigo}_SCHEMA (esquema de SAP B1 de {codigo})")

        if requiere_api:
            if not self.api.url:
                faltantes.append("BASES_SAP_API_URL (base de la app, ej: https://<subdominio>)")
            elif not self.api.url.lower().startswith("https://"):
                faltantes.append(
                    f"BASES_SAP_API_URL debe empezar por https:// (solo HTTPS): {self.api.url}"
                )
            if not self.api.key_id:
                faltantes.append("BASES_SAP_ROBOT_KEY_ID (id de la llave del robot)")
            if not self.api.secret:
                faltantes.append("BASES_SAP_ROBOT_SECRET (secreto de la llave del robot)")

        if requiere_vigilante:
            panel = self.vigilante.panel_url
            if panel and not panel.lower().startswith("https://"):
                faltantes.append(f"VIGILANTE_PANEL_URL debe empezar por https:// (solo HTTPS): {panel}")
            vig = self.vigilante
            for ruta, tarea, hora, var_ruta, var_tarea, var_hora, robot in (
                (vig.ia_carpeta, vig.ia_tarea, vig.ia_hora, "VIGILANTE_IA_CARPETA", "VIGILANTE_IA_TAREA",
                 "VIGILANTE_IA_HORA", "«SAP HANA - todo»"),
                (vig.publicador_archivo, vig.publicador_tarea, vig.publicador_hora,
                 "VIGILANTE_PUBLICADOR_ARCHIVO", "VIGILANTE_PUBLICADOR_TAREA", "VIGILANTE_PUBLICADOR_HORA",
                 "el publicador del panel"),
            ):
                if (ruta is None) != (not tarea):
                    falta = var_tarea if ruta is not None else var_ruta
                    faltantes.append(
                        f"{var_ruta} y {var_tarea} van juntas (cadena del vigilante, {robot}): "
                        f"falta {falta}"
                    )
                elif ruta is not None and not hora:
                    faltantes.append(
                        f"{var_hora} (cadena del vigilante, {robot}): la hora HH:MM desde la que ya "
                        "debería estar su archivo de hoy"
                    )
                if hora and not _RE_FRANJA.match(hora):
                    faltantes.append(f"{var_hora} debe ser una hora HH:MM: {hora}")
            if vig.limite_tarea_min <= 0:
                faltantes.append(
                    f"VIGILANTE_LIMITE_TAREA_MIN debe ser mayor que cero: {vig.limite_tarea_min}"
                )

        invalidas = [f for f in self.franjas if not _RE_FRANJA.match(f)]
        if invalidas:
            faltantes.append(
                "BASES_SAP_FRANJAS_BLOQUEADAS tiene horas inválidas (usa HH:MM separadas "
                f"por comas): {', '.join(invalidas)}"
            )

        if self.numeros_invalidos:
            faltantes.append(
                "Estas variables deben ser números enteros: "
                + ", ".join(self.numeros_invalidos)
            )

        if self.prefijos_invalidos:
            faltantes.append(
                "Estas variables deben ser prefijos del código del socio, en mayúsculas y dígitos, "
                "separados por comas (ej: PN,PI,PE): " + ", ".join(self.prefijos_invalidos)
            )

        if faltantes:
            detalle = "\n  - ".join(faltantes)
            raise ConfigError(
                f"Faltan datos obligatorios en {ENV_PATH}:\n  - {detalle}\n\n"
                "Edita ese archivo y vuelve a ejecutar."
            )


def cargar_config(env_path: Path | None = None) -> Config:
    ruta = env_path or ENV_PATH
    if ruta.exists():
        load_dotenv(ruta, override=True)
    for carpeta in (LOGS_DIR, STATE_DIR):
        carpeta.mkdir(parents=True, exist_ok=True)

    invalidos: list[str] = []
    prefijos_invalidos: list[str] = []
    destinatarios = [
        c.strip()
        for c in os.getenv("ALERTA_DESTINATARIOS", "").split(",")
        if c.strip()
    ]

    vigilante = VigilanteConfig(
        panel_url=_texto("VIGILANTE_PANEL_URL").rstrip("/"),
        reiniciar_vpn=_bool(os.getenv("VIGILANTE_REINICIAR_VPN"), False),
        ia_carpeta=_ruta_o_nada("VIGILANTE_IA_CARPETA"),
        ia_tarea=_texto("VIGILANTE_IA_TAREA"),
        ia_hora=_hora("VIGILANTE_IA_HORA"),
        publicador_archivo=_ruta_o_nada("VIGILANTE_PUBLICADOR_ARCHIVO"),
        publicador_tarea=_texto("VIGILANTE_PUBLICADOR_TAREA"),
        publicador_hora=_hora("VIGILANTE_PUBLICADOR_HORA"),
        limite_tarea_min=_int("VIGILANTE_LIMITE_TAREA_MIN", 60, invalidos),
    )

    # Los secretos los registra registro.registrar_secretos(cfg) en cada punto de entrada
    # (run_robot.py, revisar_solicitudes.py) apenas carga la configuración, y cada módulo
    # donde los usa (vpn, hana, notificar, api): registro importa config, no al revés.
    return Config(
        vpn=VpnConfig(
            cli=Path(_texto("SOPHOS_CLI", SOPHOS_CLI_POR_DEFECTO)),
            conexion=_texto("SOPHOS_CONNECTION"),
            usuario=_texto("SOPHOS_USER"),
            password=os.getenv("SOPHOS_PASSWORD", ""),
            timeout=_int("SOPHOS_TIMEOUT", 90, invalidos),
            desconectar_al_final=_bool(os.getenv("SOPHOS_DISCONNECT_AL_FINAL"), True),
        ),
        hana=HanaConfig(
            host=_texto("HANA_HOST"),
            port=_int("HANA_PORT", 30015, invalidos),
            timeout=_int("HANA_TIMEOUT", 600, invalidos),
            empresas={
                codigo: EmpresaHana(
                    codigo=codigo,
                    usuario=_texto(f"HANA_{codigo}_USER"),
                    password=os.getenv(f"HANA_{codigo}_PASSWORD", ""),
                    esquema=_texto(f"HANA_{codigo}_SCHEMA", ESQUEMAS_POR_DEFECTO[codigo]),
                    lista_precios=_int_o_nada(
                        variable_lista_precios(codigo), LISTAS_PRECIOS_POR_DEFECTO[codigo], invalidos
                    ),
                    cuentas_cartera=_cuentas(
                        variable_cuentas_cartera(codigo), CUENTAS_CARTERA_POR_DEFECTO[codigo], invalidos
                    ),
                    cuentas_cxp=_cuentas(
                        variable_cuentas_cxp(codigo), CUENTAS_CXP_POR_DEFECTO[codigo], invalidos
                    ),
                    cxp_excluir_asientos=_cuentas(
                        variable_cxp_excluir_asientos(codigo), CXP_EXCLUIR_ASIENTOS_POR_DEFECTO[codigo],
                        invalidos, admite_ninguno=True,
                    ),
                    cxp_prefijos=_prefijos(
                        variable_cxp_prefijos(codigo), CXP_PREFIJOS_POR_DEFECTO[codigo], prefijos_invalidos
                    ),
                )
                for codigo in EMPRESAS
            },
            encrypt=_bool_seguro(os.getenv("HANA_ENCRYPT"), True),
            validar_certificado=_bool_seguro(os.getenv("HANA_SSL_VALIDATE"), True),
        ),
        api=ApiConfig(
            url=_texto("BASES_SAP_API_URL").rstrip("/"),
            key_id=_texto("BASES_SAP_ROBOT_KEY_ID"),
            secret=os.getenv("BASES_SAP_ROBOT_SECRET", ""),
        ),
        csv_dir=Path(_texto("BASES_SAP_CSV_DIR", CSV_DIR_POR_DEFECTO)),
        franjas=_franjas(_texto("BASES_SAP_FRANJAS_BLOQUEADAS", FRANJAS_POR_DEFECTO)),
        margen_franja_min=15,
        historial_documentos=_bool(os.getenv("BASES_SAP_ARCHIVO_HISTORIAL_DOCUMENTOS"), False),
        alertas=AlertaConfig(
            smtp_host=_texto("ALERTA_SMTP_HOST"),
            smtp_port=_int("ALERTA_SMTP_PORT", 587, invalidos),
            smtp_user=_texto("ALERTA_SMTP_USER"),
            smtp_password=os.getenv("ALERTA_SMTP_PASSWORD", ""),
            destinatarios=destinatarios,
        ),
        conjuntos_encendidos=_encendidos(),
        # Después de leer todas las variables numéricas (el vigilante también tiene una).
        numeros_invalidos=tuple(invalidos),
        prefijos_invalidos=tuple(prefijos_invalidos),
        vigilante=vigilante,
    )


def leer_query(nombre: str) -> str:
    """Lee una consulta relativa a robot/queries (ej: "maestros/clientes.sql")."""
    ruta = QUERIES_DIR / nombre
    if not ruta.exists():
        raise ConfigError(f"No existe la consulta {ruta}")
    return ruta.read_text(encoding="utf-8")
