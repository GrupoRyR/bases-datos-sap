"""Partes del contrato, sus columnas y la conversión de valores (docs/contrato-robot.md).

Este archivo replica §5 (MAESTROS), §6 (CARTERA), §10 (VENTAS), §11 (PEDIDOS),
§12 (PRODUCCION), §14 (CUENTAS_POR_PAGAR), §15 (TESORERIA), §16 (Compras) y §7.1 (qué
trae cada solicitud) del contrato. El contrato manda: si cambia, se cambia aquí también.

- En MAESTROS, PEDIDOS y PRODUCCION los alias del SQL ya son los nombres del contrato
  (`hana == nombre`).
- En CARTERA y VENTAS la consulta es la del gestor de cartera, con sus etiquetas
  ("Código SN", "Tipo objeto"...), y `hana` es esa etiqueta. En CUENTAS_POR_PAGAR es la
  de CxPWeb, con las mismas etiquetas más `trans_id`.
- En TESORERIA las columnas son las del contrato, pero la consulta trae otras (los correos
  crudos, sin `tipo`): las filas las prepara tesoreria.py, no preparar_filas().
- `indices()` falla ruidosamente si alguien edita el SQL y desaparece una
  columna (regla 7 del skill robot-sap-hana).
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable, Literal, Sequence

from config import BOGOTA
from registro import obtener

log = obtener("esquema")

TEXTO, ENTERO, MONTO, FECHA, HORA, BOOL = "texto", "entero", "monto", "fecha", "hora", "bool"
# Cantidades y tasas de VENTAS y PEDIDOS (contrato §4.2, §10 y §11): como un monto, con hasta 6 decimales.
CANTIDAD = "cantidad"

MAX_TEXTO = 4000  # contrato §4.2
MAX_LLAVES_EN_ERROR = 5
_CENTAVOS = Decimal("0.01")
_SEIS_DECIMALES = Decimal("0.000001")
_VERDADEROS = {"y", "1", "true", "t"}
_FALSOS = {"n", "0", "false", "f"}

Modo = Literal["cambios", "todo", "socio"]


@dataclass(frozen=True)
class Columna:
    hana: str       # alias exacto en la consulta HANA
    nombre: str     # columna del contrato (§5.2 y §6)
    tipo: str
    # Obligatoria: no puede llegar nula ni vacía (contrato §4.2).
    requerida: bool = False
    # Si llega vacía, se usa el valor de esta otra columna del contrato (y se avisa en el log).
    respaldo: str = ""


@dataclass(frozen=True)
class Parte:
    nombre: str
    conjunto: str                   # MAESTROS, CARTERA, VENTAS, PEDIDOS, PRODUCCION o CUENTAS_POR_PAGAR
    consulta: str                   # archivo relativo a robot/queries
    columnas: tuple[Columna, ...]   # el ORDEN define el orden del CSV y del lote
    llave: tuple[str, ...]          # nombres del contrato; vacía = sin llave (cartera)
    # Modo en una solicitud (contrato §5.1): "cambios" usa actualizado_en_sap,
    # "socio" sigue a los socios enviados en la corrida, "todo" trae todo.
    modo_solicitud: Modo
    incremental: bool               # la consulta trae actualizado_en_sap
    # Columna de fecha que filtra la ventana (contrato §10.1 y §12); vacía = sin ventana.
    columna_ventana: str = ""
    # La consulta filtra la ventana por más de una columna (COMPRAS, contrato §16.3: DocDate o
    # UpdateDate desde ventana_desde): lleva la expresión de la ventana, pero una fila con su
    # fecha anterior a ventana_desde vale, así que no hay columna que revisar.
    ventana_sin_columna: bool = False

    @property
    def nombres(self) -> list[str]:
        return [c.nombre for c in self.columnas]

    @property
    def con_ventana(self) -> bool:
        """La consulta lleva la expresión de la ventana (la carga inicial la cambia por una fecha)."""
        return bool(self.columna_ventana) or self.ventana_sin_columna


def _m(nombre: str, tipo: str = TEXTO, requerida: bool = False, respaldo: str = "") -> Columna:
    """Columna de MAESTROS: el alias del SQL es el nombre del contrato."""
    return Columna(nombre, nombre, tipo, requerida, respaldo)


# Un socio sin nombre en SAP (pasó con un proveedor de Derivados) no frena la corrida:
# se envía con su código como nombre y preparar_filas() lo anota como aviso.
_SOCIO = (
    _m("codigo", requerida=True),
    _m("nombre", requerida=True, respaldo="codigo"),
    _m("nombre_extranjero"),
    _m("nit"),
    _m("grupo_codigo", ENTERO),
    _m("vendedor_codigo", ENTERO),
    _m("condicion_pago_codigo", ENTERO),
    _m("lista_precios_codigo", ENTERO),
    _m("telefono"),
    _m("telefono_2"),
    _m("celular"),
    _m("correo"),
    _m("ciudad"),
    _m("limite_credito", MONTO),
    _m("socio_vinculado"),
    _m("activo", BOOL, requerida=True),
    _m("actualizado_en_sap", HORA, requerida=True),
    _m("creado_en_sap", FECHA),
    _m("contacto_principal"),  # al final (§5.2)
    _m("tipo_documento"),  # U_HBT_TipDoc, al final (§5.2)
)

# Contrato §16.2: proveedores lleva además, al final, bloqueado (frozenFor = 'Y') y el correo del
# contacto por defecto tal como llega de SAP. clientes no las lleva. correo_contacto es un dato
# personal: nunca va al log.
_PROVEEDORES = (
    *_SOCIO,
    _m("bloqueado", BOOL),
    _m("correo_contacto"),
)

_DIRECCIONES = (
    _m("codigo_socio", requerida=True),
    _m("tipo", requerida=True),
    _m("nombre", requerida=True),
    _m("calle"),
    _m("barrio"),
    _m("ciudad"),
    _m("municipio_codigo"),
    _m("departamento"),
    _m("pais"),
    _m("codigo_postal"),
)

_CONTACTOS = (
    _m("contacto_id", ENTERO, requerida=True),
    _m("codigo_socio", requerida=True),
    _m("nombre", requerida=True),
    _m("nombres"),
    _m("apellidos"),
    _m("cargo"),
    _m("telefono"),
    _m("celular"),
    _m("correo"),
    _m("activo", BOOL, requerida=True),
    _m("telefono_2"),  # al final (§5.2)
)

_ARTICULOS = (
    _m("codigo", requerida=True),
    _m("nombre", requerida=True),
    _m("nombre_extranjero"),
    _m("grupo_codigo", ENTERO),
    _m("marca_codigo", ENTERO),
    _m("unidad_venta"),
    _m("codigo_barras"),
    _m("inventariable", BOOL),
    _m("de_venta", BOOL),
    _m("de_compra", BOOL),
    _m("activo", BOOL, requerida=True),
    _m("actualizado_en_sap", HORA, requerida=True),
    _m("creado_en_sap", FECHA),
)


def _catalogo(tipo_codigo: str = ENTERO, *extra: Columna) -> tuple[Columna, ...]:
    return (
        _m("codigo", tipo_codigo, requerida=True),
        _m("nombre", requerida=True),
        *extra,
        _m("activo", BOOL, requerida=True),
    )


# Catálogos de Compras (contrato §5.2 y §16.1). Los códigos son texto en los tres.
_CUENTAS_CONTABLES = _catalogo(
    TEXTO,
    _m("codigo_formato"),
    _m("imputable", BOOL, requerida=True),
    _m("nivel", ENTERO),
    _m("cuenta_padre"),
)
_CENTROS_COSTO = _catalogo(
    TEXTO,
    _m("dimension", ENTERO),
    _m("valido_desde", FECHA),
    _m("valido_hasta", FECHA),
)
_UNIDADES_MEDIDA = _catalogo(TEXTO, _m("numero_interno", ENTERO, requerida=True))

_PRECIOS = (
    _m("articulo_codigo", requerida=True),
    _m("lista_codigo", ENTERO, requerida=True),
    _m("lista_nombre", requerida=True),
    _m("precio", MONTO),
    _m("moneda"),
    _m("activo", BOOL, requerida=True),
)

_VENDEDORES = (
    _m("codigo", ENTERO, requerida=True),
    _m("nombre", requerida=True),
    _m("correo"),
    _m("celular"),
    _m("activo", BOOL, requerida=True),
)

# Orden del contrato §6; `hana` es la etiqueta de la consulta del gestor.
_CARTERA = (
    Columna("Código SN", "codigo_sn", TEXTO, requerida=True),
    Columna("SlpCode", "slp_code", ENTERO),
    Columna("Email asesor", "email_asesor", TEXTO),
    Columna("Nombre SN", "nombre_sn", TEXTO),
    Columna("Nit", "nit", TEXTO),
    Columna("Grupo", "grupo", TEXTO),
    Columna("Municipio", "municipio", TEXTO),
    Columna("Cuenta visible", "cuenta_visible", TEXTO),
    Columna("Tipo doc", "tipo_doc", TEXTO),
    Columna("Documento", "documento", TEXTO, requerida=True),
    Columna("Documento base", "documento_base", TEXTO),
    Columna("Referencia 1", "referencia_1", TEXTO),
    Columna("No. referencia", "no_referencia", TEXTO),
    Columna("Empleado ventas / compras", "asesor", TEXTO),
    Columna("Total plazos", "total_plazos", ENTERO),
    Columna("No. plazo", "no_plazo", ENTERO),
    Columna("Condicion pago documento", "condicion_pago", TEXTO),
    Columna("Fecha contabilización", "fecha_contabilizacion", FECHA),
    Columna("Fecha vencimiento", "fecha_vencimiento", FECHA, requerida=True),
    Columna("Fecha documento", "fecha_documento", FECHA),
    Columna("Días", "dias", ENTERO, requerida=True),
    Columna("Límite crédito", "limite_credito", MONTO),
    Columna("Importe original", "importe_original", MONTO),
    Columna("Base gravable", "base_gravable", MONTO),
    Columna("Saldo base", "saldo_base", MONTO),
    Columna("Saldo vencido", "saldo_vencido", MONTO),
    Columna("Valor abonado", "valor_abonado", MONTO),
    Columna("Sin vencer", "sin_vencer", MONTO),
    Columna("Valor cheques aplicados", "valor_cheques", MONTO),
    Columna("0-30", "d_0_30", MONTO),
    Columna("31-60", "d_31_60", MONTO),
    Columna("61-90", "d_61_90", MONTO),
    Columna("91-120", "d_91_120", MONTO),
    Columna("121-150", "d_121_150", MONTO),
    Columna("151-180", "d_151_180", MONTO),
    Columna("> 180", "d_mas_180", MONTO),
    Columna("Saldo", "saldo", MONTO, requerida=True),
    Columna("Rango", "rango", TEXTO),
)

# CUENTAS_POR_PAGAR (contrato §14.2): las dos partes tienen estas columnas, en este orden.
# `hana` es la etiqueta de la consulta de CxPWeb; el nombre, el de su etl/esquema.py, más
# trans_id (JDT1.TransId) al final, con su alias ya en el nombre del contrato.
_CXP = (
    Columna("Código SN", "codigo_sn", TEXTO, requerida=True),
    Columna("Nombre SN", "nombre_sn", TEXTO),
    Columna("Nit", "nit", TEXTO),
    Columna("Grupo", "grupo", TEXTO),
    Columna("Municipio", "municipio", TEXTO),
    Columna("Cuenta visible", "cuenta", TEXTO, requerida=True),
    Columna("Tipo doc", "tipo_doc", TEXTO),
    Columna("Documento", "documento", TEXTO),
    Columna("Documento base", "documento_base", TEXTO),
    Columna("Referencia 1", "referencia_1", TEXTO),
    Columna("No. referencia", "no_referencia", TEXTO),
    Columna("Empleado ventas / compras", "comprador", TEXTO),
    Columna("Total plazos", "total_plazos", ENTERO),
    Columna("No. plazo", "no_plazo", ENTERO, requerida=True),
    Columna("Condicion pago documento", "condicion_pago", TEXTO),
    Columna("Fecha contabilización", "fecha_contabilizacion", FECHA, requerida=True),
    Columna("Fecha vencimiento", "fecha_vencimiento", FECHA),
    Columna("Fecha documento", "fecha_documento", FECHA),
    Columna("Días", "dias", ENTERO),
    Columna("Límite crédito", "limite_credito", MONTO),
    Columna("Importe original", "importe_original", MONTO),
    Columna("Saldo vencido", "saldo_vencido", MONTO),
    Columna("Valor abonado", "valor_abonado", MONTO),
    Columna("Sin vencer", "sin_vencer", MONTO),
    Columna("Valor cheques aplicados", "valor_cheques", MONTO),
    Columna("0-30", "d_0_30", MONTO),
    Columna("31-60", "d_31_60", MONTO),
    Columna("61-90", "d_61_90", MONTO),
    Columna("91-120", "d_91_120", MONTO),
    Columna("121-150", "d_121_150", MONTO),
    Columna("151-180", "d_151_180", MONTO),
    Columna("> 180", "d_mas_180", MONTO),
    Columna("Saldo", "saldo", MONTO, requerida=True),
    Columna("Rango", "rango", TEXTO),
    Columna("Por pagar", "por_pagar", MONTO, requerida=True),
    Columna("Documento original", "documento_original", TEXTO),
    Columna("trans_id", "trans_id", ENTERO, requerida=True),
)


def _cxp(nombre: str) -> Parte:
    return Parte(nombre, "CUENTAS_POR_PAGAR", f"cuentas_por_pagar/{nombre}.sql", _CXP,
                 ("trans_id", "no_plazo"), "todo", False)


# TESORERIA, parte beneficiarios (contrato §15.3), en este orden. `tipo` y `correo` no salen
# tal cual de la consulta: los calcula tesoreria.py. documento, tipo_documento y correo son
# datos personales (Ley 1581): nunca van al log ni a un mensaje de error.
_BENEFICIARIOS = (
    _m("codigo", requerida=True),
    _m("nombre", requerida=True),
    _m("tipo", requerida=True),
    _m("documento"),
    _m("tipo_documento"),
    _m("correo"),
    _m("activo", BOOL, requerida=True),
)


# Orden del contrato §10; `hana` es la etiqueta de la consulta del gestor (lote `ventas`).
_VENTAS = (
    Columna("Tipo objeto", "tipo_objeto", ENTERO, requerida=True),
    Columna("DocEntry", "doc_entry", ENTERO, requerida=True),
    Columna("Número documento", "numero_documento", ENTERO, requerida=True),
    Columna("Línea", "linea", ENTERO, requerida=True),
    Columna("Clase documento", "clase_documento", TEXTO, requerida=True),
    Columna("Estado documento", "estado_documento", TEXTO, requerida=True),
    Columna("Fecha documento", "fecha_documento", FECHA, requerida=True),
    Columna("Fecha contabilización", "fecha_contabilizacion", FECHA, requerida=True),
    Columna("SlpCode", "slp_code", ENTERO, requerida=True),
    Columna("Vendedor", "vendedor", TEXTO),
    Columna("Canal", "canal", TEXTO),
    Columna("Código cliente", "codigo_cliente", TEXTO, requerida=True),
    Columna("Cliente", "cliente", TEXTO),
    Columna("Nit", "nit", TEXTO),
    Columna("Ciudad", "ciudad", TEXTO),
    Columna("Pedido", "pedido", TEXTO),
    Columna("Id pedido app", "id_pedido_app", TEXTO),
    Columna("OC cliente", "oc_cliente", TEXTO),
    Columna("Ciudad envío", "ciudad_envio", TEXTO),
    Columna("Dirección envío", "direccion_envio", TEXTO),
    Columna("Marca", "marca", TEXTO),
    Columna("Familia", "familia", TEXTO),
    Columna("Código artículo", "codigo_articulo", TEXTO),
    Columna("Descripción", "descripcion", TEXTO),
    Columna("Cantidad", "cantidad", CANTIDAD, requerida=True),
    Columna("Costo unitario", "costo_unitario", MONTO),
    Columna("Costo total", "costo_total", MONTO),
    Columna("Precio lista", "precio_lista", MONTO),
    Columna("Precio unitario", "precio_unitario", MONTO),
    Columna("Total", "total", MONTO, requerida=True),
    Columna("IVA", "iva", MONTO),
    Columna("Ganancia bruta", "ganancia_bruta", MONTO),
    Columna("Moneda", "moneda", TEXTO),
    Columna("TRM", "trm", CANTIDAD),
    Columna("Comentarios", "comentarios", TEXTO),
    # Peso de la línea con el signo de cantidad (orden 016). Opcional: en Segurex la consulta
    # lo trae en NULL, y en Derivados una línea sin artículo o sin NumInSale también.
    Columna("Kilos", "kilos", CANTIDAD),
    # Código de la dirección de envío del documento (ShipToCode; en Derivados, el CEDI), en las
    # dos empresas. Opcional: un documento sin dirección de envío lo trae vacío. La API lo
    # corta a 50 caracteres (contrato §10).
    Columna("Código envío", "codigo_envio", TEXTO),
    # Orden 20261209-bases-sap-044 (contrato §10, 2026-12-09), las tres al final y opcionales:
    # - familia_gsp: OITM.U_GSP_FAMILIA, solo en Segurex; Derivados la trae en NULL, nunca ''.
    # - entrega: BaseRef de la línea de factura que sale de una entrega (BaseType 15); NULL en
    #   las demás líneas y en las notas crédito. La API la corta a 50 caracteres.
    # - unidad_medida: unitMsr de INV1/RIN1. La API la corta a 100 caracteres.
    Columna("Familia GSP", "familia_gsp", TEXTO),
    Columna("Entrega", "entrega", TEXTO),
    Columna("Unidad medida", "unidad_medida", TEXTO),
)

# Orden del contrato §11.2; el alias del SQL es el nombre del contrato (consulta propia).
_PEDIDOS = (
    _m("doc_entry", ENTERO, requerida=True),
    _m("numero_pedido", ENTERO, requerida=True),
    _m("linea", ENTERO, requerida=True),
    _m("fecha_pedido", FECHA, requerida=True),
    _m("fecha_compromiso", FECHA, requerida=True),
    _m("fecha_entrega_linea", FECHA),
    _m("dias", ENTERO, requerida=True),
    _m("rango", requerida=True),
    _m("dias_atraso", ENTERO, requerida=True),
    _m("slp_code", ENTERO, requerida=True),
    _m("vendedor"),
    _m("canal"),
    _m("codigo_cliente", requerida=True),
    _m("cliente"),
    _m("nit"),
    _m("ciudad"),
    _m("id_pedido_app"),
    _m("oc_cliente"),
    _m("direccion_envio"),
    _m("comentarios"),
    _m("codigo_articulo", requerida=True),
    _m("descripcion"),
    _m("linea_articulo"),
    _m("familia"),
    _m("marca"),
    _m("bodega"),
    _m("unidad"),
    _m("cantidad_pedida", CANTIDAD, requerida=True),
    _m("cantidad_pendiente", CANTIDAD, requerida=True),
    _m("precio_lista", MONTO),
    _m("precio_unitario", MONTO),
    _m("descuento_documento", CANTIDAD),
    _m("total_pendiente", MONTO, requerida=True),
    _m("ganancia_bruta_pendiente", MONTO),
    _m("moneda"),
    _m("trm", CANTIDAD),
)

# PRODUCCION (contrato §12), solo de Segurex. Orden del contrato; el alias del SQL es el
# nombre del contrato (consultas propias, copiadas del tablero "Produccion mes a mes").
_PRODUCCION_TERMINADO = (
    _m("doc_entry", ENTERO, requerida=True),
    _m("numero_documento", ENTERO, requerida=True),
    _m("linea", ENTERO, requerida=True),
    _m("fecha", FECHA, requerida=True),
    _m("grupo", requerida=True),
    _m("familia", requerida=True),
    _m("codigo_articulo", requerida=True),
    _m("articulo"),
    _m("nro_ot", ENTERO),
    _m("posicion", ENTERO),
    _m("cantidad", CANTIDAD, requerida=True),
    _m("valor", MONTO, requerida=True),
)

_PRODUCCION_CARGA_PLANTA = (
    _m("fecha", FECHA, requerida=True),
    _m("area", requerida=True),
    _m("linea_producto", requerida=True),
    _m("linea_negocio", requerida=True),
    _m("etapa", requerida=True),
    _m("puesto_trabajo"),
    _m("nro_ot", ENTERO, requerida=True),
    _m("posicion", ENTERO, requerida=True),
    _m("operacion", ENTERO, requerida=True),
    _m("codigo_articulo", requerida=True),
    _m("nombre_articulo"),
    _m("unidad"),
    _m("unidades", CANTIDAD, requerida=True),
    _m("unidades_no_conformes", CANTIDAD),
    _m("horas", CANTIDAD),
    _m("almacen"),
    _m("estado_ot"),
)

_PRODUCCION_COSTOS = (
    _m("fecha", FECHA, requerida=True),
    _m("concepto", requerida=True),
    _m("area", requerida=True),
    _m("linea_producto", requerida=True),
    _m("linea_negocio", requerida=True),
    _m("etapa", requerida=True),
    _m("material_consumido"),
    _m("grupo_material"),
    _m("codigo_material"),
    _m("nro_ot", ENTERO, requerida=True),
    _m("posicion", ENTERO, requerida=True),
    _m("codigo_articulo", requerida=True),
    _m("nombre_articulo"),
    _m("puesto_trabajo"),
    _m("costo", MONTO, requerida=True),
)

_PRODUCCION_DESPIECE = (
    _m("padre", requerida=True),
    _m("hijo", requerida=True),
    _m("cantidad", CANTIDAD, requerida=True),
    _m("merma", CANTIDAD),
)

_PRODUCCION_RUTAS = (
    _m("codigo_articulo", requerida=True),
    _m("operacion", ENTERO, requerida=True),
    _m("area"),
    _m("puesto"),
    _m("tiempo", CANTIDAD),
    _m("cantidad_base", CANTIDAD),
    _m("factor_merma", CANTIDAD),
)

_PRODUCCION_COSTEO_TEORICO = (
    _m("codigo_articulo", requerida=True),
    _m("articulo"),
    _m("familia", requerida=True),
    _m("posiciones", ENTERO, requerida=True),
    _m("cantidad", CANTIDAD, requerida=True),
    _m("material_soll", MONTO),
    _m("fabricacion_soll", MONTO),
    _m("total_soll", MONTO),
    _m("total_ist", MONTO),
)


# COMPRAS (contrato §16.3): una fila por orden de compra (encabezado de OPOR), en este orden.
# El alias del SQL es el nombre del contrato. referencia_app llega null hasta que exista su campo
# en SAP.
_ORDENES_COMPRA = (
    _m("doc_entry", ENTERO, requerida=True),
    _m("numero_documento", ENTERO, requerida=True),
    _m("fecha", FECHA, requerida=True),
    _m("codigo_proveedor", requerida=True),
    _m("estado", requerida=True),  # abierto | cerrado
    _m("cancelada", BOOL, requerida=True),
    _m("referencia_app"),
    _m("actualizado_en_sap", HORA, requerida=True),
)


def _produccion(
    nombre: str, columnas: tuple[Columna, ...], llave: tuple[str, ...] = (), ventana: str = ""
) -> Parte:
    return Parte(nombre, "PRODUCCION", f"produccion/{nombre}.sql", columnas, llave, "todo", False, ventana)


def _maestro(
    nombre: str,
    columnas: tuple[Columna, ...],
    llave: tuple[str, ...] = ("codigo",),
    modo: Modo = "todo",
    incremental: bool = False,
) -> Parte:
    return Parte(nombre, "MAESTROS", f"maestros/{nombre}.sql", columnas, llave, modo, incremental)


PRECIOS = "precios"

# Orden de las partes: el del contrato §1. `precios` trae todas las listas y
# consultas.leer_parte() deja solo la pública de la empresa, por número. `cartera` trae
# todas las cuentas por cobrar y deja solo las de la empresa, en el mismo lugar. `ventas`
# es la consulta del gestor y en Derivados cambia el id del pedido de la app por un NULL;
# `pedidos` cambia ahí el id del pedido de la app y la familia.
PARTES: dict[str, Parte] = {
    parte.nombre: parte
    for parte in (
        _maestro("clientes", _SOCIO, modo="cambios", incremental=True),
        _maestro("proveedores", _PROVEEDORES, modo="cambios", incremental=True),
        _maestro("direcciones", _DIRECCIONES, ("codigo_socio", "tipo", "nombre"), "socio"),
        _maestro("contactos", _CONTACTOS, ("contacto_id",), "socio"),
        _maestro("articulos", _ARTICULOS, modo="cambios", incremental=True),
        _maestro("grupos_articulos", _catalogo()),
        _maestro("marcas", _catalogo()),
        _maestro(PRECIOS, _PRECIOS, ("articulo_codigo",)),
        _maestro("vendedores", _VENDEDORES),
        _maestro("grupos_clientes", _catalogo()),
        _maestro("condiciones_pago", _catalogo(
            ENTERO, _m("dias_extra", ENTERO), _m("meses_extra", ENTERO))),
        _maestro("municipios", _catalogo(TEXTO)),
        # Para la app de Compras (contrato §16.1): siempre en modo todo, en la nocturna y en la
        # solicitud de catalogos.
        _maestro("cuentas_contables", _CUENTAS_CONTABLES),
        _maestro("centros_costo", _CENTROS_COSTO),
        # Keyed by UomEntry: SAP codes can differ only in case (KG and Kg in SDC), and the
        # case-insensitive key would reject them.
        _maestro("unidades_medida", _UNIDADES_MEDIDA, llave=("numero_interno",)),
        Parte("cartera", "CARTERA", "cartera/cartera.sql", _CARTERA, (), "todo", False),
        Parte("ventas", "VENTAS", "ventas/ventas.sql", _VENTAS,
              ("tipo_objeto", "doc_entry", "linea"), "todo", False, "fecha_contabilizacion"),
        Parte("pedidos", "PEDIDOS", "pedidos/pedidos.sql", _PEDIDOS,
              ("doc_entry", "linea"), "todo", False),
        # Movimiento por ventana; maestros completos. Despiece y rutas van sin llave
        # hasta validarla con SAP (contrato §12).
        _produccion("produccion_terminado", _PRODUCCION_TERMINADO, ("doc_entry", "linea"), "fecha"),
        _produccion("produccion_carga_planta", _PRODUCCION_CARGA_PLANTA, ventana="fecha"),
        _produccion("produccion_costos", _PRODUCCION_COSTOS, ventana="fecha"),
        _produccion("produccion_despiece", _PRODUCCION_DESPIECE),
        _produccion("produccion_rutas", _PRODUCCION_RUTAS),
        _produccion("produccion_costeo_teorico", _PRODUCCION_COSTEO_TEORICO, ("codigo_articulo",)),
        # Lo que se debe a los proveedores y sus saldos a favor (contrato §14): una foto completa.
        _cxp("cuentas_por_pagar"),
        _cxp("saldos_favor"),
        # Beneficiarios de los pagos de Tesorería (contrato §15.3): proveedores y empleados de
        # OCRD. Siempre completa, en modo todo; nunca a la carpeta (CONJUNTOS_SIN_CSV).
        Parte("beneficiarios", "TESORERIA", "tesoreria/beneficiarios.sql", _BENEFICIARIOS,
              ("codigo",), "todo", False),
        # Órdenes de compra de las dos empresas (contrato §16.3): siempre en modo todo, con la
        # ventana por DocDate o UpdateDate; la API actualiza por llave y nunca borra.
        Parte("ordenes_compra", "COMPRAS", "compras/ordenes_compra.sql", _ORDENES_COMPRA,
              ("doc_entry",), "todo", False, ventana_sin_columna=True),
    )
}

PARTES_POR_CONJUNTO: dict[str, tuple[str, ...]] = {
    conjunto: tuple(p.nombre for p in PARTES.values() if p.conjunto == conjunto)
    for conjunto in (
        "MAESTROS", "CARTERA", "VENTAS", "PEDIDOS", "PRODUCCION", "CUENTAS_POR_PAGAR", "TESORERIA", "COMPRAS",
    )
}

# Partes en modo `todo` que pueden llegar sin filas: saldos_favor (contrato §14.3) y
# ordenes_compra (§16.3, una ventana sin órdenes nuevas ni cambiadas). En las demás, 0 filas de
# SAP es un error y no se envía, para no vaciar la tabla.
PARTES_QUE_PUEDEN_LLEGAR_VACIAS = ("saldos_favor", "ordenes_compra")

# Conjuntos con ventana_desde, calculada en HANA antes y después de extraer (§10.1, §12 y §16.3).
CONJUNTOS_CON_VENTANA = ("VENTAS", "PRODUCCION", "COMPRAS")

# Conjuntos que nunca escriben CSV ni dejan nada en BASES_SAP_CSV_DIR (contrato §15.2): ni la
# corrida (envio.py, carpeta.Carpeta.guardar_corrida) ni el diagnóstico (diagnostico.py).
CONJUNTOS_SIN_CSV = ("TESORERIA",)

# Conjuntos que no son de todas las empresas: PRODUCCION sale de las tablas BEAS, que solo
# tiene Segurex (contrato §12). Los demás son de todas.
EMPRESAS_POR_CONJUNTO: dict[str, tuple[str, ...]] = {"PRODUCCION": ("SGX",)}


def es_de_la_empresa(conjunto: str, empresa: str) -> bool:
    """Si la empresa tiene ese conjunto (la nocturna, las solicitudes y el diagnóstico)."""
    return empresa in EMPRESAS_POR_CONJUNTO.get(conjunto, (empresa,))


SOCIOS = ("clientes", "proveedores")
HIJAS_DE_SOCIO = ("direcciones", "contactos")

# Contrato §7.1: (conjunto, parte pedida o None) -> partes que trae la corrida.
PARTES_POR_SOLICITUD: dict[tuple[str, str | None], tuple[str, ...]] = {
    ("CARTERA", None): ("cartera",),
    ("VENTAS", None): ("ventas",),
    ("PEDIDOS", None): ("pedidos",),
    ("PRODUCCION", None): PARTES_POR_CONJUNTO["PRODUCCION"],
    ("CUENTAS_POR_PAGAR", None): PARTES_POR_CONJUNTO["CUENTAS_POR_PAGAR"],
    # Contrato §15.1: siempre el conjunto entero; una parte distinta de None no existe.
    ("TESORERIA", None): PARTES_POR_CONJUNTO["TESORERIA"],
    # Contrato §16.3: de SGX o SDC, siempre el conjunto entero.
    ("COMPRAS", None): PARTES_POR_CONJUNTO["COMPRAS"],
    ("MAESTROS", None): PARTES_POR_CONJUNTO["MAESTROS"],
    ("MAESTROS", "clientes"): ("clientes", *HIJAS_DE_SOCIO),
    ("MAESTROS", "proveedores"): ("proveedores", *HIJAS_DE_SOCIO),
    ("MAESTROS", "articulos"): ("articulos", "grupos_articulos", "marcas"),
    ("MAESTROS", "precios"): ("precios",),
    ("MAESTROS", "vendedores"): ("vendedores",),
    ("MAESTROS", "catalogos"): (
        "grupos_clientes", "condiciones_pago", "municipios",
        "cuentas_contables", "centros_costo", "unidades_medida",
    ),
}


class ColumnasInesperadas(RuntimeError):
    """La consulta HANA no devolvió las columnas que el robot espera."""


class ValorInvalido(ValueError):
    """Un valor no se puede convertir al tipo del contrato o falta siendo obligatorio."""


class LlaveRepetida(ValueError):
    """La llave de una parte se repite: la API respondería 422 (contrato §4.2)."""

    def __init__(self, mensaje: str, llaves: list[tuple]) -> None:
        super().__init__(mensaje)
        self.llaves = llaves


def indices(columnas_hana: Sequence[str], columnas: Iterable[Columna]) -> list[int]:
    """Posición de cada columna esperada dentro del resultado de HANA.

    Falla ruidosamente si alguien edita el SQL y rompe el contrato: es
    preferible a enviar datos desalineados.
    """
    columnas = list(columnas)
    recibidas = list(columnas_hana)
    faltantes = [c.hana for c in columnas if c.hana not in recibidas]
    if faltantes:
        raise ColumnasInesperadas(
            "La consulta no devolvió estas columnas esperadas: "
            + ", ".join(faltantes)
            + "\nColumnas recibidas: "
            + ", ".join(recibidas)
            + "\nRevisa el archivo .sql o actualiza robot/etl/esquema.py."
        )
    return [recibidas.index(c.hana) for c in columnas]


# --- Conversión de valores (contrato §4.2) ----------------------------------


def _invalido(columna: str, valor: Any, que: str) -> ValorInvalido:
    """The error names the column, the reason and the value's type, never the value: the
    message reaches robot.log, and a value can be an e-mail, a NIT or a document number."""
    donde = f"columna {columna}: " if columna else ""
    return ValorInvalido(f"{donde}{que} ({type(valor).__name__})")


def _decimal(valor: Any, columna: str, que: str) -> Decimal:
    if isinstance(valor, bool):
        raise _invalido(columna, valor, que)
    try:
        if isinstance(valor, float):
            # str() da la representación corta: 2.675 -> "2.675", no 2.67499...
            numero = Decimal(str(valor))
        elif isinstance(valor, str):
            numero = Decimal(valor.strip())
        else:
            numero = Decimal(valor)
    except (InvalidOperation, TypeError, ValueError):
        raise _invalido(columna, valor, que) from None
    if not numero.is_finite():
        raise _invalido(columna, valor, que)
    return numero


def _entero(valor: Any, columna: str) -> int:
    if isinstance(valor, int) and not isinstance(valor, bool):
        return valor
    numero = _decimal(valor, columna, "se esperaba un entero")
    if numero != numero.to_integral_value():
        raise _invalido(columna, valor, "se esperaba un entero")
    return int(numero)


def _monto(valor: Any, columna: str) -> str:
    numero = _decimal(valor, columna, "se esperaba un monto")
    redondeado = numero.quantize(_CENTAVOS, rounding=ROUND_HALF_UP)
    if redondeado == 0:
        redondeado = Decimal("0.00")  # sin "-0.00"
    return f"{redondeado:f}"


def _cantidad(valor: Any, columna: str) -> str:
    """Cantidad o tasa (VENTAS): texto decimal con hasta 6 decimales, mitad hacia arriba."""
    numero = _decimal(valor, columna, "se esperaba una cantidad")
    redondeado = numero.quantize(_SEIS_DECIMALES, rounding=ROUND_HALF_UP)
    if redondeado == 0:
        redondeado = Decimal("0.000000")  # sin "-0.000000"
    return f"{redondeado:f}"


def _fecha(valor: Any, columna: str) -> str:
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, str):
        texto = valor.strip()
        try:
            return date.fromisoformat(texto).isoformat()
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(texto).date().isoformat()
        except ValueError:
            pass
    raise _invalido(columna, valor, "se esperaba una fecha AAAA-MM-DD")


def _hora(valor: Any, columna: str) -> str:
    momento: datetime | None = None
    if isinstance(valor, datetime):
        momento = valor
    elif isinstance(valor, date):
        momento = datetime(valor.year, valor.month, valor.day)
    elif isinstance(valor, str):
        try:
            momento = datetime.fromisoformat(valor.strip())
        except ValueError:
            momento = None
    if momento is None:
        raise _invalido(columna, valor, "se esperaba una fecha y hora")
    # HANA devuelve TIMESTAMP sin zona: es hora local de Bogotá.
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=BOGOTA)
    else:
        momento = momento.astimezone(BOGOTA)
    return momento.isoformat(timespec="seconds")


def _bool(valor: Any, columna: str) -> bool:
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, int) and valor in (0, 1):
        return valor == 1
    if isinstance(valor, str):
        texto = valor.strip().lower()
        if texto in _VERDADEROS:
            return True
        if texto in _FALSOS:
            return False
    raise _invalido(columna, valor, "se esperaba Y/N, 1/0 o True/False")


def _texto(valor: Any) -> str | None:
    if isinstance(valor, Decimal) and valor.is_finite() and valor == valor.to_integral_value():
        texto = str(int(valor))
    elif isinstance(valor, float) and math.isfinite(valor) and valor.is_integer():
        texto = str(int(valor))
    elif isinstance(valor, Decimal):
        texto = f"{valor:f}"
    else:
        texto = str(valor)
    texto = texto.strip()[:MAX_TEXTO].strip()
    return texto or None


def serializar(valor: Any, tipo: str, columna: str = "") -> Any:
    """Convierte un valor de HANA al formato JSON del contrato (§4.2).

    None y el texto vacío quedan en None. Lanza ValorInvalido con el nombre de
    la columna si el valor no sirve para su tipo.
    """
    if valor is None:
        return None
    if isinstance(valor, str) and not valor.strip():
        return None
    if tipo == TEXTO:
        return _texto(valor)
    if tipo == ENTERO:
        return _entero(valor, columna)
    if tipo == MONTO:
        return _monto(valor, columna)
    if tipo == CANTIDAD:
        return _cantidad(valor, columna)
    if tipo == FECHA:
        return _fecha(valor, columna)
    if tipo == HORA:
        return _hora(valor, columna)
    if tipo == BOOL:
        return _bool(valor, columna)
    raise ValueError(f"Tipo desconocido: {tipo}")


def preparar_filas(
    parte: Parte, columnas_hana: Sequence[str], filas: Iterable[Sequence[Any]]
) -> list[list[Any]]:
    """Filas de HANA -> filas del lote, en el orden de `parte.columnas`.

    Falla antes de enviar nada si un valor no sirve, si una columna obligatoria
    llega vacía o si la llave se repite: la API respondería 422.
    """
    posiciones = indices(columnas_hana, parte.columnas)
    salida: list[list[Any]] = []
    for numero, fila in enumerate(filas, start=1):
        valores: list[Any] = []
        for columna, posicion in zip(parte.columnas, posiciones):
            try:
                valor = serializar(fila[posicion], columna.tipo, columna.nombre)
                if valor is None and columna.respaldo:
                    valor = _con_respaldo(parte, columna, numero, fila, posiciones)
            except ValorInvalido as exc:
                raise ValorInvalido(f"Parte {parte.nombre}, fila {numero}: {exc}") from exc
            if valor is None and columna.requerida:
                raise ValorInvalido(
                    f"Parte {parte.nombre}, fila {numero}: la columna obligatoria "
                    f"{columna.nombre} llegó vacía."
                )
            valores.append(valor)
        salida.append(valores)

    if parte.llave:
        revisar_llave(parte, salida)
    return salida


def _con_respaldo(
    parte: Parte, columna: Columna, numero: int, fila: Sequence[Any], posiciones: list[int]
) -> Any:
    """Valor de la columna de respaldo, con un aviso en el log; None si también viene vacía."""
    nombres = parte.nombres
    i = nombres.index(columna.respaldo)
    valor = serializar(fila[posiciones[i]], parte.columnas[i].tipo, columna.respaldo)
    if valor is not None:
        # El código no es un secreto y el log es local: TI necesita saber cuál socio es.
        log.warning(
            "Parte %s, fila %d: %s llegó sin %s; se usa %s como %s.",
            parte.nombre, numero, valor, columna.nombre, columna.respaldo, columna.nombre,
        )
    return valor


def revisar_llave(parte: Parte, filas: list[list[Any]]) -> None:
    """Lanza LlaveRepetida si la llave de la parte se repite en las filas ya preparadas."""
    nombres = parte.nombres
    posiciones = [nombres.index(n) for n in parte.llave]
    # La llave única de MySQL no distingue mayúsculas (collation *_ci): "C001" y
    # "c001" son distintas en HANA pero chocarían allá, así que se comparan igual.
    def normal(valor: Any) -> Any:
        return valor.casefold() if isinstance(valor, str) else valor

    conteo: Counter[tuple[Any, ...]] = Counter()
    original: dict[tuple[Any, ...], tuple[Any, ...]] = {}  # para el mensaje, tal como vino
    for fila in filas:
        llave = tuple(fila[p] for p in posiciones)
        clave = tuple(normal(v) for v in llave)
        conteo[clave] += 1
        original.setdefault(clave, llave)
    repetidas = [original[clave] for clave, veces in conteo.items() if veces > 1]
    if not repetidas:
        return
    muestra = repetidas[:MAX_LLAVES_EN_ERROR]
    raise LlaveRepetida(
        f"Parte {parte.nombre}: {len(repetidas)} llaves repetidas "
        f"({', '.join(parte.llave)}), por ejemplo: "
        + "; ".join(str(llave) for llave in muestra),
        muestra,
    )
